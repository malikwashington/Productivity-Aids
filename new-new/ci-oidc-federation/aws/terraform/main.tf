# CI -> AWS federation: one OIDC provider, a read-only plan role, a boundary-capped apply role.
# NOT EXECUTED in the authoring environment: run terraform validate / plan before relying on it.

provider "aws" {
  region = var.region
  default_tags {
    tags = var.tags
  }
}

data "aws_partition" "current" {}
data "aws_caller_identity" "current" {}

locals {
  provider_arn = var.create_oidc_provider ? aws_iam_openid_connect_provider.ci[0].arn : var.existing_oidc_provider_arn
  plan_subjects = length(var.plan_subjects) > 0 ? var.plan_subjects : [
    "repo:${var.repository}:pull_request",
    "repo:${var.repository}:ref:refs/heads/main",
  ]
  apply_subjects = ["repo:${var.repository}:environment:${var.apply_environment}"]
  boundary_name  = "${var.name_prefix}-deploy-boundary"
}

resource "aws_iam_openid_connect_provider" "ci" {
  count           = var.create_oidc_provider ? 1 : 0
  url             = "https://${var.oidc_issuer_host}"
  client_id_list  = [var.oidc_audience]
  thumbprint_list = var.oidc_thumbprints
}

# --- trust: StringEquals on both aud and sub, never StringLike -------------------------------
data "aws_iam_policy_document" "trust_plan" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.provider_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${var.oidc_issuer_host}:aud"
      values   = [var.oidc_audience]
    }
    condition {
      test     = "StringEquals"
      variable = "${var.oidc_issuer_host}:sub"
      values   = local.plan_subjects
    }
  }
}

data "aws_iam_policy_document" "trust_apply" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.provider_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${var.oidc_issuer_host}:aud"
      values   = [var.oidc_audience]
    }
    condition {
      test     = "StringEquals"
      variable = "${var.oidc_issuer_host}:sub"
      values   = local.apply_subjects
    }
  }
}

# --- plan role: read-only, plus state read (plans run with -lock=false) ----------------------
resource "aws_iam_role" "plan" {
  name                 = "${var.name_prefix}-deploy-plan"
  assume_role_policy   = data.aws_iam_policy_document.trust_plan.json
  max_session_duration = var.max_session_seconds
}

resource "aws_iam_role_policy_attachment" "plan_readonly" {
  role       = aws_iam_role.plan.name
  policy_arn = "arn:${data.aws_partition.current.partition}:iam::aws:policy/ReadOnlyAccess"
}

data "aws_iam_policy_document" "plan_state" {
  statement {
    sid       = "ReadState"
    actions   = ["s3:GetObject", "s3:ListBucket"]
    resources = [var.state_bucket_arn, "${var.state_bucket_arn}/*"]
  }
  statement {
    sid       = "DecryptState"
    actions   = ["kms:Decrypt"]
    resources = [var.state_kms_key_arn]
  }
  statement {
    sid       = "NoSecretValues"
    effect    = "Deny"
    actions   = ["secretsmanager:GetSecretValue", "ssm:GetParameter*", "kms:Encrypt", "s3:PutObject", "s3:DeleteObject"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "plan_state" {
  name   = "state-read"
  role   = aws_iam_role.plan.id
  policy = data.aws_iam_policy_document.plan_state.json
}

# --- permission boundary: the ceiling for the apply role and anything it creates -------------
data "aws_iam_policy_document" "boundary" {
  statement {
    sid       = "Ceiling"
    actions   = var.boundary_allowed_services
    resources = ["*"]
  }
  statement {
    sid       = "StateReadWrite"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket", "kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey"]
    resources = [var.state_bucket_arn, "${var.state_bucket_arn}/*", var.state_kms_key_arn]
  }
  statement {
    sid    = "CreateRolesOnlyWithThisBoundary"
    effect = "Allow"
    actions = ["iam:CreateRole", "iam:PutRolePermissionsBoundary", "iam:AttachRolePolicy",
    "iam:DetachRolePolicy", "iam:PutRolePolicy", "iam:DeleteRolePolicy"]
    resources = ["arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:role/${var.name_prefix}-*"]
    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = ["arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:policy/${local.boundary_name}"]
    }
  }
  statement {
    sid    = "NoEscape"
    effect = "Deny"
    actions = ["iam:DeleteRolePermissionsBoundary", "iam:CreatePolicyVersion", "iam:SetDefaultPolicyVersion",
    "iam:DeletePolicy", "iam:CreateUser", "iam:CreateAccessKey", "iam:UpdateAssumeRolePolicy",
    "organizations:*", "account:*"]
    resources = ["*"]
  }
  statement {
    sid       = "ProtectOwnBoundary"
    effect    = "Deny"
    actions   = ["iam:*"]
    resources = ["arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:policy/${local.boundary_name}"]
  }
}

resource "aws_iam_policy" "boundary" {
  name   = local.boundary_name
  policy = data.aws_iam_policy_document.boundary.json
}

# --- apply role: bound to the protected environment, capped by the boundary ------------------
resource "aws_iam_role" "apply" {
  name                 = "${var.name_prefix}-deploy-apply"
  assume_role_policy   = data.aws_iam_policy_document.trust_apply.json
  permissions_boundary = aws_iam_policy.boundary.arn
  max_session_duration = var.max_session_seconds
}

resource "aws_iam_role_policy_attachment" "apply" {
  for_each   = toset(var.apply_managed_policy_arns)
  role       = aws_iam_role.apply.name
  policy_arn = each.value
}
