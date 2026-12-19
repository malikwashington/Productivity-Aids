variable "project_id" {
  type        = string
  description = "Project that holds the pool and the deploy service accounts."
}

variable "pool_id" {
  type        = string
  default     = "ci"
  description = "Workload identity pool id."
}

variable "provider_id" {
  type        = string
  default     = "github"
  description = "Workload identity pool provider id."
}

variable "issuer_uri" {
  type        = string
  default     = "https://token.actions.githubusercontent.com"
  description = "OIDC issuer of the CI system."
}

variable "repository" {
  type        = string
  description = "<org>/<repo>. Exact; pinned in the provider attribute_condition."
}

variable "repository_owner_id" {
  type        = string
  description = "Numeric owner id from the token (repository_owner_id). Survives an org rename that a name check would not."
}

variable "apply_environment" {
  type        = string
  default     = "prod"
  description = "Protected CI environment whose exact subject may impersonate the apply service account."
}

variable "plan_roles" {
  type        = list(string)
  default     = ["roles/viewer"]
  description = "Project roles for the plan service account."
}

variable "apply_roles" {
  type        = list(string)
  default     = []
  description = "Project roles for the apply service account. Keep narrow; prefer predefined service roles over editor."
}

variable "state_bucket" {
  type        = string
  description = "State bucket name (from tf-bootstrap)."
}
