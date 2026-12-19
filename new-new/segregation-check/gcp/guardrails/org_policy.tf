# Preventive guardrails for segregation: GCP organization policies. NOT executed here (no terraform).
# Apply at the folder that holds one tenant (parent = "folders/<id>") or at the organization.
terraform {
  required_version = ">= 1.5"
  required_providers {
    google = { source = "hashicorp/google", version = ">= 5.0" }
  }
}

variable "parent" {
  type = string                  # "organizations/<id>" or "folders/<id>"
}
variable "allowed_customer_ids" {
  type = list(string)            # Cloud Identity customer ids, e.g. "C0xxxxxxx"
}
variable "allowed_shared_vpc_hosts" {
  type = list(string)            # e.g. ["projects/<tenant-host-project>"] or ["under:folders/<id>"]
}

resource "google_org_policy_policy" "allowed_member_domains" {
  name   = "${var.parent}/policies/iam.allowedPolicyMemberDomains"
  parent = var.parent
  spec {
    rules {
      values {
        allowed_values = var.allowed_customer_ids
      }
    }
  }
}

resource "google_org_policy_policy" "restrict_shared_vpc_hosts" {
  name   = "${var.parent}/policies/compute.restrictSharedVpcHostProjects"
  parent = var.parent
  spec {
    rules {
      values {
        allowed_values = var.allowed_shared_vpc_hosts
      }
    }
  }
}

resource "google_org_policy_policy" "public_access_prevention" {
  name   = "${var.parent}/policies/storage.publicAccessPrevention"
  parent = var.parent
  spec {
    rules {
      enforce = "TRUE"
    }
  }
}
