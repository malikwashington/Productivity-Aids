terraform {
  required_version = ">= 1.5"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 5.0"
    }
    azurerm = {
      source = "hashicorp/azurerm"
    }
    legacy = "~> 1.0"
  }
}
