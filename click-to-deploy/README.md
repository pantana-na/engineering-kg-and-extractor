# Argolis Click-to-Deploy — Demo 2403 (Plant Engineering Knowledge Graph Workbench)

Turnkey Click-to-Deploy Terraform automation for **go/demos Demo 2403** (*Plant Engineering Knowledge Graph: Turning Raw P&IDs & Engineering Docs into Graph-RAG and Knowledge Catalog with Agents*).

Deploys in **~10–15 minutes** into any fresh **Argolis** or Google Cloud project with:
- **Zero Public Internet Exposure (IAP Required):** Cloud Run Native IAP (`iap_enabled = true`, `IAP_JWT_ENFORCEMENT = true`, zero `allUsers`), automatically granting `roles/iap.httpsResourceAccessor` to the **deploying project's own Argolis organization domain** (`domain:<ce-ldap>.altostrat.com`) to comply with `constraints/iam.allowedPolicyMemberDomains`.
- **Pre-Extracted OKF `.md` Bundle (`335` files) + Pre-Cached Vision Sheets (`67` sheets):** Bundled directly under `click-to-deploy/demo/terraform/terraform-modules/scripts/seed_data/` (`okf_bundle.tar.gz`, `vision_cache.tar.gz`) — zero cross-project GCS permissions and zero 5-hour LLM extraction wait.
- **Pre-Populated Cloud Spanner Knowledge Graph + Live Digital Twin + Dataplex Universal Catalog:** Automatically creates Spanner Enterprise (`100 PU`), applies `schema.sql` (including 4 TTL-governed Live Digital Twin tables) + `OkfTextEmbeddingModel` + `OkfTwinAnomalyModel` + `idx_okf_chunks_vec` ANN Vector Index, and executes `okf-pipeline-job` (`JOB_MODE=sync`, `SYNC_MODE=FULL_MIRROR`, ~2.5 min) so **323 concepts, 1,492 entities, 1,267 piping edges, 1,272 instrument loops, 2,273 768-d vectors, 5,215 lineage edges, 4 governed Dataplex catalog entries, and the Live Digital Twin tab** are ready immediately!

---

## Directory Structure (C2D Standard)

```text
click-to-deploy/
├── tools.md
├── org_policy/
│   ├── project_config.json         # Required Google Cloud APIs & org policy overrides
│   └── project_resource.tf         # Immutable C2D policy & API enabler
└── demo/
    └── terraform/
        ├── base_variables.tf       # Immutable C2D baseline inputs
        ├── versions.tf             # Immutable C2D Terraform & provider constraints
        ├── providers.tf            # Google & Google-Beta provider configurations
        ├── variables.tf            # Demo-specific variables (all defaulted)
        ├── main.tf                 # Root orchestration calling terraform-modules/*
        ├── outputs.tf              # Deployed endpoints & resource identifiers
        └── terraform-modules/
            ├── vpc/                # Dedicated VPC, Private Google Access subnet, Cloud NAT
            ├── iam/                # Service identities (IAP, Spanner), Runtime & Cloud Build SAs
            ├── gcs/                # OKF knowledge GCS bucket & IAM bindings
            ├── databases/          # Cloud Spanner Enterprise instance & graph database
            ├── custom_scripts/     # Artifact Registry, Cloud Build image, pipeline job & seeder
            ├── serverless/         # IAP-protected Cloud Run workbench & IAP IAM bindings
            └── scripts/            # resolve_org_domain.sh, seed_gcs_and_spanner.sh, seed_data/
```

## Prerequisites
- Authenticated `gcloud` CLI targeting your Argolis project (`gcloud auth login` & `gcloud auth application-default login`)
- Terraform `>= 1.3.0`
- Billing enabled on the target GCP project

## Manual Deployment (Two-Step C2D Flow)

### 1. Apply Prerequisites & Enable APIs
```bash
cd click-to-deploy/org_policy
terraform init
terraform apply -var="project_id=YOUR_ARGOLIS_PROJECT_ID"
```

### 2. Deploy Demo Resources
```bash
cd ../demo/terraform
terraform init
terraform apply \
  -var="project_id=YOUR_ARGOLIS_PROJECT_ID" \
  -var="project_name=YOUR_PROJECT_NAME" \
  -var="project_number=YOUR_PROJECT_NUMBER" \
  -var="org_id=YOUR_ORG_ID" \
  -var="gcp_account_name=admin@YOUR_ORG.altostrat.com" \
  -var="deployment_service_account_name=" \
  -var="data_location=" \
  -var="secret_stored_project="
```

When `terraform apply` finishes, open the printed **`workbench_iap_url`** in your Argolis Chrome profile!

### Optional Overrides
- **Grant IAP to specific Google group / users (e.g., Shared Hosted Demo org where `google.com` is allowed):**
  `-var='iap_access_members=["group:everyone@google.com"]'`
- **Skip pre-extracted seeding (start with empty Spanner DB for live extraction testing):**
  `-var="seed_preextracted_data=false"`

## Tear Down / Cleanup
```bash
cd click-to-deploy/demo/terraform
terraform destroy -var="project_id=YOUR_ARGOLIS_PROJECT_ID" ...
```
