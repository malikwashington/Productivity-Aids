variable "region" {
  type        = string
  description = "Region for the provider (IAM is global; this only satisfies the provider)."
}

variable "name_prefix" {
  type        = string
  description = "Prefix for role and policy names, e.g. <project>-<env>."
}

variable "oidc_issuer_host" {
  type        = string
  default     = "token.actions.githubusercontent.com"
  description = "Issuer host without scheme. GitLab: <gitlab-host>; self-hosted GitHub: the enterprise token host."
}

variable "oidc_audience" {
  type        = string
  default     = "sts.amazonaws.com"
  description = "Audience the CI job requests its token for."
}

variable "oidc_thumbprints" {
  type        = list(string)
  default     = []
  description = "Issuer TLS thumbprints. Optional for issuers AWS validates natively; required by some private issuers."
}

variable "create_oidc_provider" {
  type        = bool
  default     = true
  description = "False when the account already has a provider for this issuer (one per issuer per account)."
}

variable "existing_oidc_provider_arn" {
  type        = string
  default     = ""
  description = "ARN of the existing provider when create_oidc_provider is false."
}

variable "repository" {
  type        = string
  description = "<org>/<repo> that may assume the roles. Exact; no wildcards."
}

variable "plan_subjects" {
  type        = list(string)
  default     = []
  description = "Exact sub claims for the plan role. Empty = pull_request and the main branch of var.repository."
}

variable "apply_environment" {
  type        = string
  default     = "prod"
  description = "Protected CI environment (required reviewers, no self-review) bound to the apply role."
}

variable "state_bucket_arn" {
  type        = string
  description = "ARN of the Terraform state bucket (from tf-bootstrap). The plan role may read it."
}

variable "state_kms_key_arn" {
  type        = string
  description = "ARN of the KMS key that encrypts state."
}

variable "apply_managed_policy_arns" {
  type        = list(string)
  default     = []
  description = "Policies granting what the apply role deploys. The permission boundary caps them regardless."
}

variable "boundary_allowed_services" {
  type        = list(string)
  default     = ["s3:*", "ec2:*", "rds:*", "lambda:*", "logs:*", "cloudwatch:*", "kms:*", "iam:Get*", "iam:List*", "iam:PassRole", "iam:TagRole"]
  description = "Ceiling of what anything the apply role does (or creates) can ever do."
}

variable "max_session_seconds" {
  type        = number
  default     = 3600
  description = "Maximum role session length."
}

variable "tags" {
  type        = map(string)
  description = "Tags applied to every resource (owner, environment, cost-center at minimum)."
}
