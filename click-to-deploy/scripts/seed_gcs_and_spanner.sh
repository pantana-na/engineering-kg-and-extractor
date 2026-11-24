#!/usr/bin/env bash
# ==============================================================================
# Idempotent Click-to-Deploy Seeder:
#   1. Uploads reference/raw/ engineering PDFs to the target GCS bucket
#   2. Unpacks & uploads pre-extracted OKF v0.2 .md bundle (335 files) and
#      cached Gemini Vision transcriptions (67 sheets) when SEED_PREEXTRACTED_DATA=true
#   3. Applies Cloud Spanner schema.sql + DDL v2 (OkfTextEmbeddingModel + ANN Vector Index)
#   4. Executes okf-pipeline-job (JOB_MODE=sync, SYNC_MODE=FULL_MIRROR) to populate
#      Cloud Spanner Knowledge Graph + Dataplex Universal Catalog (~2-3 min, zero Vision LLM calls)
# ==============================================================================
set -euo pipefail

: "${PROJECT_ID:?PROJECT_ID is required}"
: "${REGION:?REGION is required}"
: "${GCS_BUCKET:?GCS_BUCKET is required}"
: "${RAW_PREFIX:=reference/raw}"
: "${OKF_PREFIX:=okf-bundles/engineering-kg-demo}"
: "${SPANNER_INSTANCE_ID:?SPANNER_INSTANCE_ID is required}"
: "${SPANNER_DATABASE_ID:?SPANNER_DATABASE_ID is required}"
: "${PIPELINE_JOB_NAME:?PIPELINE_JOB_NAME is required}"
: "${SEED_PREEXTRACTED_DATA:=true}"
: "${REPO_ROOT:?REPO_ROOT is required}"
: "${SEED_DATA_DIR:?SEED_DATA_DIR is required}"

echo "=============================================================================="
echo "[Click-to-Deploy Seeder] Starting idempotent GCS + Spanner + Dataplex seed"
echo "  Project:          ${PROJECT_ID} (${REGION})"
echo "  GCS Bucket:       gs://${GCS_BUCKET}"
echo "  Spanner:          ${SPANNER_INSTANCE_ID} / ${SPANNER_DATABASE_ID}"
echo "  Pipeline Job:     ${PIPELINE_JOB_NAME}"
echo "  Seed Pre-Extracted: ${SEED_PREEXTRACTED_DATA}"
echo "=============================================================================="

# 1. Sync immutable raw engineering documents (reference/raw/)
if [[ -d "${REPO_ROOT}/reference/raw" ]]; then
  echo "[1/4] Syncing reference/raw/ source engineering documents to gs://${GCS_BUCKET}/${RAW_PREFIX}..."
  gcloud storage rsync "${REPO_ROOT}/reference/raw" "gs://${GCS_BUCKET}/${RAW_PREFIX}" \
    --project="${PROJECT_ID}" \
    --recursive \
    --exclude='(^|.*/)README\.md$' \
    --quiet
fi

# 2. Unpack & upload pre-extracted OKF .md bundle + vision cache
if [[ "${SEED_PREEXTRACTED_DATA}" == "true" ]]; then
  TMP_WORK="$(mktemp -d)"
  trap 'rm -rf "${TMP_WORK}"' EXIT

  if [[ -f "${SEED_DATA_DIR}/okf_bundle.tar.gz" ]]; then
    echo "[2A/4] Unpacking & uploading pre-extracted OKF .md bundle to gs://${GCS_BUCKET}/${OKF_PREFIX}..."
    mkdir -p "${TMP_WORK}/okf_bundle"
    tar -xzf "${SEED_DATA_DIR}/okf_bundle.tar.gz" -C "${TMP_WORK}/okf_bundle"
    gcloud storage rsync "${TMP_WORK}/okf_bundle" "gs://${GCS_BUCKET}/${OKF_PREFIX}" \
      --project="${PROJECT_ID}" \
      --recursive \
      --quiet
  fi

  if [[ -f "${SEED_DATA_DIR}/vision_cache.tar.gz" ]]; then
    echo "[2B/4] Unpacking & uploading cached 300-DPI vision sheets to gs://${GCS_BUCKET}/cache/multimodal_v8..."
    mkdir -p "${TMP_WORK}/vision_cache"
    tar -xzf "${SEED_DATA_DIR}/vision_cache.tar.gz" -C "${TMP_WORK}/vision_cache"
    gcloud storage rsync "${TMP_WORK}/vision_cache" "gs://${GCS_BUCKET}/cache/multimodal_v8" \
      --project="${PROJECT_ID}" \
      --recursive \
      --quiet
  fi
fi

# 3. Ensure Cloud Spanner schema.sql + DDL v2 (OkfTextEmbeddingModel + ANN Vector Index)
# Fail-fast on fresh DB (zero `|| true` error masking); idempotent skip only when base tables already exist.
echo "[3/4] Applying fail-fast idempotent Cloud Spanner schema & DDL v2 (OkfTextEmbeddingModel + ANN Vector Index)..."
SCHEMA_FILE="${REPO_ROOT}/query_agent/spanner/schema.sql"
if [[ ! -f "${SCHEMA_FILE}" ]]; then
  echo "ERROR: Missing Spanner schema file at ${SCHEMA_FILE}" >&2
  exit 1
fi

EXISTING_BASE_TABLES="$(gcloud spanner databases execute-sql "${SPANNER_DATABASE_ID}" \
  --instance="${SPANNER_INSTANCE_ID}" \
  --project="${PROJECT_ID}" \
  --sql="SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = '' AND TABLE_NAME IN ('RawSourceDocuments', 'OkfConcepts', 'OkfSectionChunks', 'EngineeringEntities', 'FactAssertions')" \
  --format="json" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(int(d["rows"][0][0]))')"

if [[ "${EXISTING_BASE_TABLES}" -eq 0 ]]; then
  echo "  -> Fresh Spanner database detected (0 base tables); applying full schema.sql (fail-fast)..."
  gcloud spanner databases ddl update "${SPANNER_DATABASE_ID}" \
    --instance="${SPANNER_INSTANCE_ID}" \
    --project="${PROJECT_ID}" \
    --ddl-file="${SCHEMA_FILE}" \
    --quiet
elif [[ "${EXISTING_BASE_TABLES}" -lt 5 ]]; then
  echo "ERROR: Partial Spanner schema detected (${EXISTING_BASE_TABLES}/5 base tables present). Refusing to continue silently." >&2
  exit 1
else
  echo "  -> Existing Spanner base schema verified (${EXISTING_BASE_TABLES}/5 base tables present); skipping initial CREATE TABLE statements."
fi

# Post-DDL verification gate: confirm core graph tables exist before proceeding
VERIFIED_TABLES="$(gcloud spanner databases execute-sql "${SPANNER_DATABASE_ID}" \
  --instance="${SPANNER_INSTANCE_ID}" \
  --project="${PROJECT_ID}" \
  --sql="SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = '' AND TABLE_NAME IN ('RawSourceDocuments', 'OkfConcepts', 'OkfSectionChunks', 'EngineeringEntities', 'FactAssertions')" \
  --format="json" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(int(d["rows"][0][0]))')"

if [[ "${VERIFIED_TABLES}" -ne 5 ]]; then
  echo "ERROR: Spanner DDL verification failed (expected 5 core tables, found ${VERIFIED_TABLES})." >&2
  exit 1
fi

MODEL_DDL_FILE="$(mktemp)"
cat > "${MODEL_DDL_FILE}" <<EOF
CREATE OR REPLACE MODEL OkfTextEmbeddingModel
INPUT(
  content STRING(MAX)
)
OUTPUT(
  embeddings STRUCT<
    statistics STRUCT<truncated BOOL, token_count FLOAT64>,
    values ARRAY<FLOAT64>
  >
)
REMOTE OPTIONS (
  endpoint = '//aiplatform.googleapis.com/projects/${PROJECT_ID}/locations/${REGION}/publishers/google/models/text-embedding-005'
);
EOF

gcloud spanner databases ddl update "${SPANNER_DATABASE_ID}" \
  --instance="${SPANNER_INSTANCE_ID}" \
  --project="${PROJECT_ID}" \
  --ddl-file="${MODEL_DDL_FILE}" \
  --quiet
rm -f "${MODEL_DDL_FILE}"

# 4. Run deterministic Cloud Run Job (`JOB_MODE=sync`) to populate Spanner & Dataplex
if [[ "${SEED_PREEXTRACTED_DATA}" == "true" ]]; then
  echo "[4/4] Executing ${PIPELINE_JOB_NAME} (JOB_MODE=sync, SYNC_MODE=FULL_MIRROR) to populate Cloud Spanner & Dataplex..."
  gcloud run jobs execute "${PIPELINE_JOB_NAME}" \
    --project="${PROJECT_ID}" \
    --region="${REGION}" \
    --update-env-vars="JOB_MODE=sync,SYNC_MODE=FULL_MIRROR,SPANNER_NATIVE_EMBEDDING_MODE=native_ml_predict,BUNDLE_VERSION=v2-click-to-deploy" \
    --wait \
    --quiet
else
  echo "[4/4] Skipping pre-extracted Spanner sync (SEED_PREEXTRACTED_DATA=${SEED_PREEXTRACTED_DATA})."
fi

echo "=============================================================================="
echo "[Click-to-Deploy Seeder] Completed successfully!"
echo "=============================================================================="
