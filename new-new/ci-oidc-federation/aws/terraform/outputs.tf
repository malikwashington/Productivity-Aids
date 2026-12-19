output "plan_role_arn" {
  value       = aws_iam_role.plan.arn
  description = "Role for pull-request / main-branch plans (read-only)."
}

output "apply_role_arn" {
  value       = aws_iam_role.apply.arn
  description = "Role for the protected apply environment."
}

output "oidc_provider_arn" {
  value = local.provider_arn
}

output "trust_policies" {
  value       = { plan = data.aws_iam_policy_document.trust_plan.json, apply = data.aws_iam_policy_document.trust_apply.json }
  description = "Feed to trust_lint.py as part of the PR that changes them."
}
