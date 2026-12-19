# Naming + tagging module: locals only, no resources, no providers.
# Mirrors naming_tagging.py so names built here pass `naming_tagging.py check --plan`.

variable "org" {
  type        = string
  description = "Short organisation code (2-6 lowercase alphanumerics)."
  validation {
    condition     = can(regex("^[a-z0-9]{2,6}$", var.org))
    error_message = "org must be 2-6 lowercase letters or digits."
  }
}

variable "app" {
  type        = string
  description = "Application code (2-10 lowercase alphanumerics)."
  validation {
    condition     = can(regex("^[a-z0-9]{2,10}$", var.app))
    error_message = "app must be 2-10 lowercase letters or digits."
  }
}

variable "env" {
  type        = string
  description = "Environment."
  validation {
    condition     = contains(["dev", "test", "stage", "prod"], var.env)
    error_message = "env must be one of dev, test, stage, prod."
  }
}

variable "prod_environments" {
  type        = list(string)
  default     = ["prod"]
  description = "Environments treated as production (no expires tag required)."
}

variable "region" {
  type        = string
  description = "Vendor region name (e.g. us-east-1, eastus, us-central1); mapped to a short code."
}

variable "region_codes" {
  type = map(string)
  default = {
    "us-east-1"    = "use1"
    "us-west-2"    = "usw2"
    "eu-west-1"    = "euw1"
    "eastus"       = "eus"
    "westeurope"   = "weu"
    "us-central1"  = "usc1"
    "europe-west4" = "euw4"
  }
  description = "Region name to short code. Keep in step with naming-tagging.json region_codes."
}

variable "component" {
  type        = string
  description = "Component code (2-12 lowercase alphanumerics), e.g. api, raw, kv."
  validation {
    condition     = can(regex("^[a-z0-9]{2,12}$", var.component))
    error_message = "component must be 2-12 lowercase letters or digits."
  }
}

variable "nn" {
  type        = number
  default     = 1
  description = "Instance number, rendered as two digits."
  validation {
    condition     = var.nn >= 0 && var.nn <= 99 && floor(var.nn) == var.nn
    error_message = "nn must be a whole number 0-99."
  }
}

variable "owner" {
  type        = string
  description = "Owning team or role (not a person). For GCP labels use lowercase letters, digits, _ and -."
}

variable "tenant" {
  type = string
}

variable "cost_center" {
  type = string
}

variable "data_class" {
  type = string
  validation {
    condition     = contains(["public", "internal", "confidential", "restricted"], var.data_class)
    error_message = "data_class must be public, internal, confidential or restricted."
  }
}

variable "managed_by" {
  type    = string
  default = "terraform"
}

variable "expires" {
  type        = string
  default     = null
  description = "YYYY-MM-DD. Required outside production (checked by an output precondition)."
  validation {
    condition     = var.expires == null || can(regex("^[0-9]{4}-[0-9]{2}-[0-9]{2}$", var.expires))
    error_message = "expires must be YYYY-MM-DD."
  }
}

variable "extra_tags" {
  type        = map(string)
  default     = {}
  description = "Additional tags. Cannot override the required ones."
}
