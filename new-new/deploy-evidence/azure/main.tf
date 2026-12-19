# WORM ledger store: Azure Blob container with a time-based immutability policy that allows
# protected appends only. NOT executed in this repo (no terraform here).
# Lock the policy (az storage container immutability-policy lock) once validated; a locked
# policy cannot be shortened or removed.
terraform {
  required_version = ">= 1.5"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = ">= 3.110" }
  }
}

provider "azurerm" {
  features {}
}

variable "resource_group_name"  { type = string }
variable "location"             { type = string }
variable "storage_account_name" { type = string }          # 3-24 lowercase letters/digits
variable "retention_days" {
  type    = number
  default = 2555
}

resource "azurerm_storage_account" "ledger" {
  name                            = var.storage_account_name
  resource_group_name             = var.resource_group_name
  location                        = var.location
  account_tier                    = "Standard"
  account_replication_type        = "ZRS"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  shared_access_key_enabled       = false   # Entra ID auth only
  public_network_access_enabled   = false   # reach it via a private endpoint

  blob_properties {
    versioning_enabled = true
  }
}

resource "azurerm_storage_container" "ledger" {
  name                  = "deploy-evidence"
  storage_account_id    = azurerm_storage_account.ledger.id
  container_access_type = "private"
}

resource "azurerm_storage_container_immutability_policy" "ledger" {
  storage_container_resource_manager_id = azurerm_storage_container.ledger.resource_manager_id
  immutability_period_in_days           = var.retention_days
  protected_append_writes_all_enabled   = true   # append blobs may grow; nothing may be rewritten
}

output "container_id" { value = azurerm_storage_container.ledger.id }
