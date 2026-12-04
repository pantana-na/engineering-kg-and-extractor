# Click-To-Deploy Tool & Dependency Manifest

## System Dependencies
- `gcloud` (version: >= 460.0.0) - Required by `local-exec` provisioners and external data source (`gcloud builds submit`, `gcloud storage rsync`, `gcloud spanner databases ddl update`, `gcloud spanner databases execute-sql`, `gcloud run jobs execute`, `gcloud projects get-ancestors`, `gcloud organizations describe`).
- `bash` (version: >= 4.0) - Runs `resolve_org_domain.sh` and `seed_gcs_and_spanner.sh`.
- `tar` (version: any) - Unpacks pre-extracted OKF `.md` bundle (`okf_bundle.tar.gz`) and vision cache (`vision_cache.tar.gz`).

## Language Runtimes
- `python3` (version: >= 3.9) - Used by `resolve_org_domain.sh` and `seed_gcs_and_spanner.sh` for JSON parsing (`json` standard library only).

## Package Dependencies
- None required on the deployment host (application Python dependencies are installed inside the container image built via `gcloud builds submit`).

## Environment Variables & Secrets
- No static secrets or API keys required; all GCP services authenticate via Workload Identity / least-privilege service accounts (`okf-workbench` and `okf-cloudbuild`) and Cloud Run Native IAP.
