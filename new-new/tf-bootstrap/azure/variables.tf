variable "subscription_id" {
  type        = string
  description = "Subscription being bootstrapped (one per env tier per tenant)."
}

variable "location" {
  type        = string
  description = "Region for state and logs."
}

variable "name_prefix" {
  type        = string
  description = "Short lowercase prefix, e.g. <project><tier>. Storage names allow 3-24 lowercase letters and digits."
}

variable "tier" {
  type        = string
  description = "prod or nonprod."
  validation {
    condition     = contains(["prod", "nonprod"], var.tier)
    error_message = "tier must be prod or nonprod."
  }
}

variable "state_contributor_principal_ids" {
  type        = list(string)
  description = "Object ids of the deploy identities (ci-oidc-federation) - Storage Blob Data Contributor on the state container."
}

variable "allowed_ip_ranges" {
  type        = list(string)
  default     = []
  description = "Public CIDRs (e.g. CI egress) allowed to reach the state account. Empty = private endpoint only."
}

variable "soft_delete_days" {
  type        = number
  default     = 30
  description = "Blob and container soft-delete retention."
}

variable "log_retention_days" {
  type        = number
  default     = 365
  description = "Log Analytics retention for the Activity Log."
}

variable "monthly_budget" {
  type        = number
  description = "Monthly budget in the billing currency."
}

variable "budget_start_date" {
  type        = string
  description = "First day of a month, RFC3339, e.g. 2027-01-01T00:00:00Z. Must not be in the past at create."
}

variable "budget_contact_emails" {
  type        = list(string)
  description = "Role mailboxes notified at 80% forecast and 100% actual."
}

variable "tags" {
  type        = map(string)
  description = "owner, environment, cost-center at minimum."
}
