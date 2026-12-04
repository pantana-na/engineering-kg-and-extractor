#!/usr/bin/env bash
# ==============================================================================
# Terraform External Data Source: Dynamically resolve target project's GCP
# Organization domain (e.g., `domain:<ce-ldap>.altostrat.com`) for Cloud Run IAP
# without hardcoding any user/org name and respecting Domain Restricted Sharing
# (`constraints/iam.allowedPolicyMemberDomains`).
# ==============================================================================
set -euo pipefail

# Read JSON input from stdin: {"project_id": "...", "org_id": "...", "gcp_account_name": "..."}
INPUT_JSON="$(cat)"
PROJECT_ID="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("project_id","").strip())' "${INPUT_JSON}")"
INPUT_ORG_ID="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("org_id","").strip())' "${INPUT_JSON}")"
GCP_ACCOUNT_NAME="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("gcp_account_name","").strip())' "${INPUT_JSON}")"

if [[ -z "${PROJECT_ID}" ]]; then
  echo '{"org_id":"","org_domain":"","iap_member":""}'
  exit 0
fi

ORG_ID="$(gcloud projects get-ancestors "${PROJECT_ID}" --format='value(id,type)' 2>/dev/null | awk '$2=="organization"{print $1; exit}' || true)"
if [[ -z "${ORG_ID}" && -n "${INPUT_ORG_ID}" ]]; then
  ORG_ID="${INPUT_ORG_ID#organizations/}"
fi

ORG_DOMAIN=""
if [[ -n "${ORG_ID}" ]]; then
  ORG_DOMAIN="$(gcloud organizations describe "${ORG_ID}" --format='value(displayName)' 2>/dev/null | tr '[:upper:]' '[:lower:]' | xargs || true)"
fi

if [[ -z "${ORG_DOMAIN}" && -n "${GCP_ACCOUNT_NAME}" && "${GCP_ACCOUNT_NAME}" == *"@"* && "${GCP_ACCOUNT_NAME}" != *"gserviceaccount.com" ]]; then
  ORG_DOMAIN="$(echo "${GCP_ACCOUNT_NAME#*@}" | tr '[:upper:]' '[:lower:]' | xargs)"
fi

IAP_MEMBER=""
if [[ -n "${ORG_DOMAIN}" ]]; then
  IAP_MEMBER="domain:${ORG_DOMAIN}"
else
  # Fallback for standalone projects without a GCP Organization: active human gcloud account
  ACTIVE_ACCT="$(gcloud config get-value account 2>/dev/null | xargs || true)"
  if [[ -n "${ACTIVE_ACCT}" && "${ACTIVE_ACCT}" != *"gserviceaccount.com" ]]; then
    IAP_MEMBER="user:${ACTIVE_ACCT}"
  fi
fi

python3 -c 'import json,sys; print(json.dumps({"org_id": sys.argv[1], "org_domain": sys.argv[2], "iap_member": sys.argv[3]}))' \
  "${ORG_ID}" "${ORG_DOMAIN}" "${IAP_MEMBER}"
