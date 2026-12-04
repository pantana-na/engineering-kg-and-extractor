# ==============================================================================
# Argolis Click-to-Deploy Terraform Automation — Demo 2403
# Plant Engineering Knowledge Graph: P&IDs & Engineering Docs -> Graph-RAG & Catalog
#
# Complies with:
#   - SPEC-20261124-GO-DEMOS-CLICK-TO-DEPLOY
#   - Google Cloud WAF (6 Pillars) & SAIF 2.0
#   - Rule 10 (Zero allUsers, Pattern 1B Direct Cloud Run Native IAP)
#   - Argolis Domain Restricted Sharing (constraints/iam.allowedPolicyMemberDomains):
#     Dynamically grants IAP access to `domain:<deployer-argolis-org-domain>`
#     unless explicitly overridden via `var.iap_access_members`.
# ==============================================================================

data "google_project" "current" {
  project_id = var.project_id
}

locals {
  repo_root      = abspath("${path.module}/../../..")
  scripts_dir    = abspath("${path.module}/terraform-modules/scripts")
  seed_data_dir  = abspath("${path.module}/terraform-modules/scripts/seed_data")
  bucket_name    = var.bucket_name != "" ? var.bucket_name : "${var.project_id}-okf-knowledge"
  image_uri      = "${var.region}-docker.pkg.dev/${var.project_id}/${var.artifact_registry_repo}/${var.unified_web_service_name}:latest"
  project_number = var.project_number != "" ? var.project_number : data.google_project.current.number

  common_labels = {
    env         = "demo"
    demo_id     = "2403"
    service     = "okf-engineering-workbench"
    owner       = "cloud-gtm-demo"
    cost_center = var.cost_center
    managed_by  = "click-to-deploy-terraform"
  }
}

# 1. Dedicated VPC, Subnet (Private Google Access) & Cloud NAT for Direct Egress
module "vpc" {
  source                   = "./terraform-modules/vpc"
  project_id               = var.project_id
  region                   = var.region
  enable_vpc_direct_egress = var.enable_vpc_direct_egress
  vpc_network_name         = var.vpc_network_name
  vpc_subnet_name          = var.vpc_subnet_name
  vpc_subnet_cidr          = var.vpc_subnet_cidr
}

# 2. Service Identities (IAP, Spanner), Least-Privilege Runtime & Cloud Build SAs
module "iam" {
  source     = "./terraform-modules/iam"
  project_id = var.project_id
}

# 3. GCS Knowledge Bucket & Bucket-Level IAM Bindings
module "gcs" {
  source                = "./terraform-modules/gcs"
  project_id            = var.project_id
  region                = var.region
  bucket_name           = local.bucket_name
  common_labels         = local.common_labels
  runtime_sa_email      = module.iam.runtime_sa_email
  cloudbuild_sa_email   = module.iam.cloudbuild_sa_email
  iam_propagation_ready = module.iam.iam_propagation_ready
}

# 4. Cloud Spanner Enterprise Instance & Knowledge Graph Database
module "databases" {
  source                   = "./terraform-modules/databases"
  project_id               = var.project_id
  region                   = var.region
  spanner_instance_id      = var.spanner_instance_id
  spanner_database_id      = var.spanner_database_id
  spanner_processing_units = var.spanner_processing_units
  common_labels            = local.common_labels
  runtime_sa_email         = module.iam.runtime_sa_email
  iam_propagation_ready    = module.iam.iam_propagation_ready
}

# 5. Artifact Registry, Container Image Build, Cloud Run Pipeline Job & Seeding
module "custom_scripts" {
  source                      = "./terraform-modules/custom_scripts"
  project_id                  = var.project_id
  region                      = var.region
  repo_root                   = local.repo_root
  scripts_dir                 = local.scripts_dir
  seed_data_dir               = local.seed_data_dir
  artifact_registry_repo      = var.artifact_registry_repo
  image_uri                   = local.image_uri
  pipeline_job_name           = var.pipeline_job_name
  extracter_default_model     = var.extracter_default_model
  spanner_twin_anomaly_model  = var.spanner_twin_anomaly_model
  gcs_bucket_name             = module.gcs.bucket_name
  gcs_okf_prefix              = var.gcs_okf_prefix
  spanner_instance_name       = module.databases.spanner_instance_name
  spanner_database_name       = module.databases.spanner_database_name
  enable_vpc_direct_egress    = var.enable_vpc_direct_egress
  vpc_network_name            = module.vpc.network_name
  vpc_subnet_name             = module.vpc.subnet_name
  runtime_sa_email            = module.iam.runtime_sa_email
  cloudbuild_sa_email         = module.iam.cloudbuild_sa_email
  seed_preextracted_data      = var.seed_preextracted_data
  common_labels               = local.common_labels
  iam_propagation_ready       = module.iam.iam_propagation_ready
  cloudbuild_bucket_iam_ready = module.gcs.cloudbuild_bucket_iam_ready
  runtime_bucket_iam_ready    = module.gcs.runtime_bucket_iam_ready
  runtime_spanner_iam_ready   = module.databases.runtime_spanner_iam_ready
}

# 6. IAP-Protected Unified Cloud Run Workbench (`okf-engineering-workbench`)
module "serverless" {
  source                     = "./terraform-modules/serverless"
  project_id                 = var.project_id
  project_number             = local.project_number
  org_id                     = var.org_id
  gcp_account_name           = var.gcp_account_name
  region                     = var.region
  scripts_dir                = local.scripts_dir
  unified_web_service_name   = var.unified_web_service_name
  image_uri                  = local.image_uri
  pipeline_job_name          = module.custom_scripts.pipeline_job_name
  gcs_bucket_name            = module.gcs.bucket_name
  gcs_okf_prefix             = var.gcs_okf_prefix
  spanner_instance_name      = module.databases.spanner_instance_name
  spanner_database_name      = module.databases.spanner_database_name
  enable_vpc_direct_egress   = var.enable_vpc_direct_egress
  vpc_network_name           = module.vpc.network_name
  vpc_subnet_name            = module.vpc.subnet_name
  runtime_sa_email           = module.iam.runtime_sa_email
  iap_sa_email               = module.iam.iap_sa_email
  iap_access_members         = var.iap_access_members
  extracter_default_model    = var.extracter_default_model
  query_default_model        = var.query_default_model
  twin_default_model         = var.twin_default_model
  twin_thinking_level        = var.twin_thinking_level
  spanner_twin_anomaly_model = var.spanner_twin_anomaly_model
  allowed_gemini_models      = var.allowed_gemini_models
  common_labels              = local.common_labels
  seeding_complete_id        = module.custom_scripts.seeding_complete_id
}
