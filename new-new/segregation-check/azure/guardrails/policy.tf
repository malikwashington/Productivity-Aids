# Preventive guardrails for segregation: Azure Policy. NOT executed here (no terraform).
# Assign at the management group that holds one tenant (or one env). allowed_subscription_ids is
# the set of subscriptions under that management group: Azure Policy cannot look up the remote
# vnet's management group, so the boundary is expressed as an explicit subscription list.
terraform {
  required_version = ">= 1.5"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = ">= 3.80" }
  }
}

provider "azurerm" {
  features {}
}

variable "management_group_id" {
  type = string    # "/providers/Microsoft.Management/managementGroups/<mg>"
}
variable "allowed_subscription_ids" {
  type = list(string)
}
variable "required_tags" {
  type    = list(string)
  default = ["tenant", "env", "data_class"]
}

resource "azurerm_policy_definition" "deny_cross_boundary_peering" {
  name                = "segregation-deny-cross-boundary-peering"
  policy_type         = "Custom"
  mode                = "All"
  display_name        = "Deny vnet peering to vnets outside the allowed subscriptions"
  management_group_id = var.management_group_id
  parameters = jsonencode({
    allowedSubscriptionIds = { type = "Array", metadata = { displayName = "Allowed subscription ids" } }
  })
  policy_rule = jsonencode({
    if = {
      allOf = [
        { field = "type", equals = "Microsoft.Network/virtualNetworks/virtualNetworkPeerings" },
        {
          count = {
            value = "[parameters('allowedSubscriptionIds')]"
            name  = "sub"
            where = {
              field    = "Microsoft.Network/virtualNetworks/virtualNetworkPeerings/remoteVirtualNetwork.id"
              contains = "[concat('/subscriptions/', current('sub'), '/')]"
            }
          }
          equals = 0
        }
      ]
    }
    then = { effect = "deny" }
  })
}

resource "azurerm_policy_definition" "require_tag" {
  for_each            = toset(var.required_tags)
  name                = "segregation-require-tag-${each.value}"
  policy_type         = "Custom"
  mode                = "Indexed"
  display_name        = "Require the ${each.value} tag"
  management_group_id = var.management_group_id
  policy_rule = jsonencode({
    if   = { field = "tags['${each.value}']", exists = "false" }
    then = { effect = "deny" }
  })
}

resource "azurerm_management_group_policy_assignment" "peering" {
  name                 = "seg-deny-peering"
  management_group_id  = var.management_group_id
  policy_definition_id = azurerm_policy_definition.deny_cross_boundary_peering.id
  parameters = jsonencode({
    allowedSubscriptionIds = { value = var.allowed_subscription_ids }
  })
}

resource "azurerm_management_group_policy_assignment" "tags" {
  for_each             = azurerm_policy_definition.require_tag
  name                 = "seg-tag-${substr(each.key, 0, 16)}"
  management_group_id  = var.management_group_id
  policy_definition_id = each.value.id
}
