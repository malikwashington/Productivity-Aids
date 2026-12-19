# WORM ledger store: GCS bucket with a LOCKED retention policy. NOT executed in this repo.
# is_locked = true is irreversible: the bucket cannot be deleted, nor retention shortened, until
# every object has aged out. Apply with is_locked = false first, validate, then flip it.
terraform {
  required_version = ">= 1.5"
  required_providers {
    google = { source = "hashicorp/google", version = ">= 5.0" }
  }
}

variable "project_id"      { type = string }
variable "bucket_name"     { type = string }
variable "location"        { type = string }
variable "retention_days" {
  type    = number
  default = 2555
}
variable "kms_key_name"    { type = string }
variable "writer_member"   { type = string }   # "serviceAccount:<ci-deployer>@<project>.iam.gserviceaccount.com"
variable "lock_retention" {
  type    = bool
  default = false
}

resource "google_storage_bucket" "ledger" {
  project                     = var.project_id
  name                        = var.bucket_name
  location                    = var.location
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  retention_policy {
    retention_period = var.retention_days * 86400
    is_locked        = var.lock_retention
  }

  encryption {
    default_kms_key_name = var.kms_key_name
  }
}

resource "google_storage_bucket_iam_member" "writer" {
  bucket = google_storage_bucket.ledger.name
  role   = "roles/storage.objectCreator"   # create only; no overwrite, no delete
  member = var.writer_member
}

output "bucket" { value = google_storage_bucket.ledger.name }
