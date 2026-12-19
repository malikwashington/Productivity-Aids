# Preventive guardrails for segregation: AWS Organizations SCPs. NOT executed here (no terraform).
# Apply to the OUs that hold tenant accounts. SCPs never grant; they cap what IAM can allow.
terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = { source = "hashicorp/aws", version = ">= 5.0" }
  }
}

variable "org_account_ids" {
  type = list(string)      # every account in the org that may be a KMS grantee
}
variable "target_ids" {
  type = list(string)      # OU ids / account ids to attach to
}
variable "exempt_role_arns" {
  type    = list(string)   # e.g. a reviewed data-pipeline role, the break-glass role
  default = []
}
variable "required_tags" {
  type    = list(string)
  default = ["tenant", "env", "data_class"]
}

locals {
  # Omit Condition entirely when there are no exemptions (an empty Condition block is invalid).
  # (A for-expression filter avoids the inconsistent-types error a ternary of {..} : {} raises.)
  exempt = {
    for k, v in { Condition = { ArnNotLike = { "aws:PrincipalArn" = var.exempt_role_arns } } } :
    k => v if length(var.exempt_role_arns) > 0
  }
}

resource "aws_organizations_policy" "deny_external_sharing" {
  name        = "segregation-deny-external-sharing"
  description = "No RAM shares outside the org; no snapshot sharing except by exempt roles"
  type        = "SERVICE_CONTROL_POLICY"
  content = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyRamExternalPrincipals"
        Effect    = "Deny"
        Action    = ["ram:CreateResourceShare", "ram:UpdateResourceShare"]
        Resource  = "*"
        Condition = { Bool = { "ram:RequestedAllowsExternalPrincipals" = "true" } }
      },
      # Snapshot-sharing APIs have no target-account condition key, so deny outright for
      # everyone except reviewed roles. Prod->lower must go through the redaction pipeline.
      merge({
        Sid      = "DenySnapshotSharing"
        Effect   = "Deny"
        Action   = ["ec2:ModifySnapshotAttribute", "rds:ModifyDBSnapshotAttribute", "rds:ModifyDBClusterSnapshotAttribute"]
        Resource = "*"
      }, local.exempt)
    ]
  })
}

resource "aws_organizations_policy" "deny_foreign_kms_grants" {
  name        = "segregation-deny-foreign-kms-grants"
  description = "kms:CreateGrant only to principals inside the org's accounts, or for AWS-service resources"
  type        = "SERVICE_CONTROL_POLICY"
  content = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "DenyKmsGrantToForeignAccounts"
      Effect   = "Deny"
      Action   = ["kms:CreateGrant"]
      Resource = "*"
      Condition = {
        StringNotLike = { "kms:GranteePrincipal" = [for a in var.org_account_ids : "arn:aws:iam::${a}:*"] }
        Bool          = { "kms:GrantIsForAWSResource" = "false" }
      }
    }]
  })
}

resource "aws_organizations_policy" "require_tags" {
  name        = "segregation-require-tags"
  description = "Creating tagged-resource types requires tenant / env / data_class tags"
  type        = "SERVICE_CONTROL_POLICY"
  content = jsonencode({
    Version = "2012-10-17"
    # Resource-scoped: RunInstances also touches subnets / security groups, which carry no request
    # tags, so a "*" resource here would block every launch.
    Statement = flatten([for t in var.required_tags : [
      {
        Sid      = "RequireTagCompute${replace(title(replace(t, "_", " ")), " ", "")}"
        Effect   = "Deny"
        Action   = ["ec2:RunInstances", "ec2:CreateVolume", "rds:CreateDBInstance", "rds:CreateDBCluster"]
        Resource = ["arn:aws:ec2:*:*:instance/*", "arn:aws:ec2:*:*:volume/*", "arn:aws:rds:*:*:db:*", "arn:aws:rds:*:*:cluster:*"]
        Condition = { Null = { "aws:RequestTag/${t}" = "true" } }
      },
      {
        Sid       = "RequireTagKey${replace(title(replace(t, "_", " ")), " ", "")}"
        Effect    = "Deny"
        Action    = ["kms:CreateKey"]
        Resource  = "*"
        Condition = { Null = { "aws:RequestTag/${t}" = "true" } }
      }
    ]])
  })
}

resource "aws_organizations_policy_attachment" "all" {
  for_each = {
    for pair in setproduct(
      [aws_organizations_policy.deny_external_sharing.id, aws_organizations_policy.deny_foreign_kms_grants.id, aws_organizations_policy.require_tags.id],
      var.target_ids
    ) : "${pair[0]}-${pair[1]}" => pair
  }
  policy_id = each.value[0]
  target_id = each.value[1]
}
