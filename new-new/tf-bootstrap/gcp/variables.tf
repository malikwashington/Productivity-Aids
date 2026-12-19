variable "project_id" {
  type        = string
  description = "Project being bootstrapped (one per env tier per tenant)."
}

variable "location" {
  type        = string
  description = "Bucket location (region or dual-region)."
}

variable "name_prefix" {
  type        = string
  description = "Prefix for names, e.g. <project>-<tier>."
}

variable "tier" {
  type        = string
  description = "prod or nonprod."
  validation {
    condition     = contains(["prod", "nonprod"], var.tier)
    error_message = "tier must be prod or nonprod."
  }
}

variable "state_kms_key" {
  type        = string
  default     = ""
  description = "Optional CMEK (projects/.../cryptoKeys/...) for the state bucket. The GCS service agent needs encrypter/decrypter on it."
}

variable "state_object_users" {
  type        = list(string)
  description = "Members (serviceAccount:...) that read/write state - the deploy service accounts."
}

variable "noncurrent_versions_kept" {
  type        = number
  default     = 20
  description = "Old state versions kept per object."
}

variable "billing_account" {
  type        = string
  description = "Billing account id (XXXXXX-XXXXXX-XXXXXX) for the budget."
}

variable "monthly_budget_units" {
  type        = number
  description = "Monthly budget in whole units of the billing currency."
}

variable "budget_currency" {
  type        = string
  default     = "USD"
  description = "Must match the billing account currency."
}

variable "budget_notification_channels" {
  type        = list(string)
  default     = []
  description = "Monitoring notification channel ids. Empty = billing admins get the default emails."
}

variable "labels" {
  type        = map(string)
  description = "owner, environment, cost-center at minimum (lowercase)."
}
