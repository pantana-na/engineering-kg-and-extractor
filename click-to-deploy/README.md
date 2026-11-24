# Argolis Click-to-Deploy — Demo 2403 (Plant Engineering Knowledge Graph Workbench)

Turnkey Terraform deployment for **go/demos Demo 2403** (*Plant Engineering Knowledge Graph: Turning Raw P&IDs & Engineering Docs into Graph-RAG and Knowledge Catalog with Agents*).

Deploys in **~10–15 minutes** into any fresh **Argolis** or Google Cloud project with:
- **Zero Public Internet Exposure (IAP Required):** Cloud Run Native IAP (`iap_enabled = true`, `IAP_JWT_ENFORCEMENT = true`, zero `allUsers`), automatically granting `roles/iap.httpsResourceAccessor` to the **deploying project's own Argolis organization domain** (`domain:<ce-ldap>.altostrat.com`) to comply with `constraints/iam.allowedPolicyMemberDomains`.
- **Pre-Extracted OKF `.md` Bundle (`335` files) + Pre-Cached Vision Sheets (`67` sheets):** Bundled directly under `click-to-deploy/seed_data/` (`okf_bundle.tar.gz`, `vision_cache.tar.gz`) — zero cross-project GCS permissions and zero 5-hour LLM extraction wait.
- **Pre-Populated Cloud Spanner Knowledge Graph + Dataplex Universal Catalog:** Automatically creates Spanner Enterprise (`100 PU`), applies `schema.sql` + `OkfTextEmbeddingModel` + `idx_okf_chunks_vec` ANN Vector Index, and executes `okf-pipeline-job` (`JOB_MODE=sync`, `SYNC_MODE=FULL_MIRROR`, ~2.5 min) so **323 concepts, 1,492 entities, 1,267 piping edges, 1,272 instrument loops, 2,273 768-d vectors, and 5,215 lineage edges** are ready to query immediately!

---

## Prerequisites
- Authenticated `gcloud` CLI targeting your Argolis project (`gcloud auth login` & `gcloud auth application-default login`)
- Terraform `>= 1.5.0`
- Billing enabled on the target GCP project

## Quick Start (1-Command Deploy)

```bash
cd click-to-deploy

terraform init

terraform apply \
  -var="project_id=YOUR_ARGOLIS_PROJECT_ID" \
  -var="region=asia-southeast1"
```

When `terraform apply` finishes, open the printed **`workbench_iap_url`** in your Argolis Chrome profile!

### Optional Overrides
- **Grant IAP to specific Google group / users (e.g., Shared Hosted Demo org where `google.com` is allowed):**
  ```bash
  terraform apply \
    -var="project_id=YOUR_PROJECT_ID" \
    -var='iap_access_members=["group:everyone@google.com"]'
  ```
- **Skip pre-extracted seeding (start with empty Spanner DB for live extraction testing):**
  ```bash
  terraform apply \
    -var="project_id=YOUR_PROJECT_ID" \
    -var="seed_preextracted_data=false"
  ```

## Tear Down / Cleanup
```bash
terraform destroy -var="project_id=YOUR_ARGOLIS_PROJECT_ID"
```
