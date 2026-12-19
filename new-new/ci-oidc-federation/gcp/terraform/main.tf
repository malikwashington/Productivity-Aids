# CI -> GCP federation: workload identity pool + provider with an attribute_condition, and
# subject-scoped impersonation of two service accounts.
# NOT EXECUTED in the authoring environment: run terraform validate / plan before relying on it.

provider "google" {
  project = var.project_id
}

data "google_project" "this" {
  project_id = var.project_id
}

locals {
  pool_path      = "projects/${data.google_project.this.number}/locations/global/workloadIdentityPools/${var.pool_id}"
  plan_subjects  = ["repo:${var.repository}:pull_request", "repo:${var.repository}:ref:refs/heads/main"]
  apply_subjects = ["repo:${var.repository}:environment:${var.apply_environment}"]
}

resource "google_iam_workload_identity_pool" "ci" {
  workload_identity_pool_id = var.pool_id
  display_name              = "CI federation"
  description               = "Short-lived CI credentials; no service account keys."
}

resource "google_iam_workload_identity_pool_provider" "ci" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.ci.workload_identity_pool_id
  workload_identity_pool_provider_id = var.provider_id
  display_name                       = "CI OIDC"

  attribute_mapping = {
    "google.subject"                = "assertion.sub"
    "attribute.repository"          = "assertion.repository"
    "attribute.repository_owner_id" = "assertion.repository_owner_id"
    "attribute.ref"                 = "assertion.ref"
    "attribute.environment"         = "assertion.environment"
  }

  # The pool admits only this repository; the bindings below narrow to exact subjects.
  attribute_condition = "assertion.repository == '${var.repository}' && assertion.repository_owner_id == '${var.repository_owner_id}'"

  oidc {
    issuer_uri        = var.issuer_uri
    allowed_audiences = ["https://iam.googleapis.com/${local.pool_path}/providers/${var.provider_id}"]
  }
}

resource "google_service_account" "plan" {
  account_id   = "deploy-plan"
  display_name = "CI plan (read-only)"
}

resource "google_service_account" "apply" {
  account_id   = "deploy-apply"
  display_name = "CI apply (protected environment only)"
}

# --- impersonation: exact subjects, never principalSet over the whole repository -------------
resource "google_service_account_iam_member" "plan_wif" {
  for_each           = toset(local.plan_subjects)
  service_account_id = google_service_account.plan.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principal://iam.googleapis.com/${local.pool_path}/subject/${each.value}"
}

resource "google_service_account_iam_member" "apply_wif" {
  for_each           = toset(local.apply_subjects)
  service_account_id = google_service_account.apply.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principal://iam.googleapis.com/${local.pool_path}/subject/${each.value}"
}

# --- what each identity may do ---------------------------------------------------------------
resource "google_project_iam_member" "plan" {
  for_each = toset(var.plan_roles)
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.plan.email}"
}

resource "google_project_iam_member" "apply" {
  for_each = toset(var.apply_roles)
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.apply.email}"
}

resource "google_storage_bucket_iam_member" "plan_state" {
  bucket = var.state_bucket
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.plan.email}"
}

resource "google_storage_bucket_iam_member" "apply_state" {
  bucket = var.state_bucket
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.apply.email}"
}
