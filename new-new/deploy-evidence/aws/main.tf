# WORM ledger store: S3 with Object Lock in COMPLIANCE mode. NOT executed in this repo (no terraform here).
# Upload each sealed ledger snapshot / packet as a NEW key; Object Lock forbids overwrite or delete
# until retention expires, even for the account root.
terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = { source = "hashicorp/aws", version = ">= 5.0" }
  }
}

variable "bucket_name"     { type = string }               # e.g. "<prefix>-deploy-evidence"
variable "retention_days" { # ~7 years; set to your records policy
  type    = number
  default = 2555
}
variable "kms_key_arn"     { type = string }
variable "writer_role_arn" { type = string }                # the CI deploy role that uploads evidence

resource "aws_s3_bucket" "ledger" {
  bucket              = var.bucket_name
  object_lock_enabled = true
}

resource "aws_s3_bucket_versioning" "ledger" {
  bucket = aws_s3_bucket.ledger.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_object_lock_configuration" "ledger" {
  bucket = aws_s3_bucket.ledger.id
  rule {
    default_retention {
      mode = "COMPLIANCE"
      days = var.retention_days
    }
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "ledger" {
  bucket = aws_s3_bucket.ledger.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = var.kms_key_arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "ledger" {
  bucket                  = aws_s3_bucket.ledger.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_policy" "ledger" {
  bucket = aws_s3_bucket.ledger.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [aws_s3_bucket.ledger.arn, "${aws_s3_bucket.ledger.arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        Sid       = "WriterMayOnlyPut"
        Effect    = "Allow"
        Principal = { AWS = var.writer_role_arn }
        Action    = ["s3:PutObject"]
        Resource  = "${aws_s3_bucket.ledger.arn}/*"
      }
    ]
  })
}

output "bucket" { value = aws_s3_bucket.ledger.id }
