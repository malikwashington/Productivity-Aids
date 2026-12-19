variable "region" {
  type        = string
  description = "Home region for state, trail and analyzer."
}

variable "name_prefix" {
  type        = string
  description = "Prefix for every name, e.g. <project>-<tier> (tier = prod | nonprod; one bootstrap per tier per tenant)."
}

variable "tier" {
  type        = string
  description = "prod or nonprod. Prod and non-prod state never share a bucket or account."
  validation {
    condition     = contains(["prod", "nonprod"], var.tier)
    error_message = "tier must be prod or nonprod."
  }
}

variable "state_admin_role_arns" {
  type        = list(string)
  description = "Roles allowed to administer the state key (break-glass / platform admin)."
}

variable "state_user_role_arns" {
  type        = list(string)
  description = "Roles that read/write state (the CI plan and apply roles from ci-oidc-federation)."
}

variable "noncurrent_state_days" {
  type        = number
  default     = 90
  description = "How long old state versions are kept. Old versions are your undo button."
}

variable "log_retention_days" {
  type        = number
  default     = 365
  description = "CloudTrail log retention in the log bucket."
}

variable "monthly_budget_usd" {
  type        = number
  description = "Monthly cost budget for this account."
}

variable "budget_alert_emails" {
  type        = list(string)
  description = "Role mailboxes (not people) notified at 80% forecast and 100% actual."
}

variable "tags" {
  type        = map(string)
  description = "owner, environment, cost-center at minimum."
}
