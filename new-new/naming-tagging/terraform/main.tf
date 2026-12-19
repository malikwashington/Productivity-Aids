terraform {
  required_version = ">= 1.3"
}

locals {
  is_prod     = contains(var.prod_environments, var.env)
  region_code = lookup(var.region_codes, var.region, var.region)
  nn          = format("%02d", var.nn)

  parts        = [var.org, var.app, var.env, local.region_code, var.component, local.nn]
  name         = join("-", local.parts) # most resources
  name_compact = join("", local.parts)  # kinds that forbid separators (e.g. storage accounts, registries)
  name_snake   = join("_", local.parts) # kinds that want underscores (e.g. datasets)

  required_tags = merge(
    {
      owner       = var.owner
      env         = var.env
      tenant      = var.tenant
      cost_center = var.cost_center
      data_class  = var.data_class
      managed_by  = var.managed_by
    },
    var.expires == null ? {} : { expires = var.expires },
  )

  # Required tags win over extra_tags, so a caller cannot blank out owner or data_class.
  default_tags = merge(var.extra_tags, local.required_tags)

  # GCP labels: lowercase, [a-z0-9_-], 63 chars max for keys and values.
  labels = {
    for k, v in local.default_tags :
    substr(replace(lower(k), "/[^a-z0-9_-]/", "_"), 0, 63) => substr(replace(lower(v), "/[^a-z0-9_-]/", "_"), 0, 63)
  }
}
