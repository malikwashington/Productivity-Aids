# CI -> Azure federation with user-assigned managed identities (no client secrets anywhere).
# NOT EXECUTED in the authoring environment: run terraform validate / plan before relying on it.

provider "azurerm" {
  features {}
  subscription_id = var.subscription_id
}

locals {
  role_assignments = merge([
    for env, cfg in var.environments : {
      for role in cfg.roles : "${env}/${role}" => { env = env, scope = cfg.scope, role = role }
    }
  ]...)
}

# --- one identity per environment, one credential per identity ------------------------------
resource "azurerm_user_assigned_identity" "deploy" {
  for_each            = var.environments
  name                = "${var.name_prefix}-deploy-${each.key}"
  location            = var.location
  resource_group_name = var.resource_group_name
  tags                = var.tags
}

resource "azurerm_federated_identity_credential" "deploy" {
  for_each            = var.environments
  name                = "ci-environment-${each.key}"
  resource_group_name = var.resource_group_name
  parent_id           = azurerm_user_assigned_identity.deploy[each.key].id
  issuer              = var.issuer
  audience            = [var.audience]
  subject             = "repo:${var.repository}:environment:${each.key}"
}

resource "azurerm_role_assignment" "deploy" {
  for_each             = local.role_assignments
  scope                = each.value.scope
  role_definition_name = each.value.role
  principal_id         = azurerm_user_assigned_identity.deploy[each.value.env].principal_id
  principal_type       = "ServicePrincipal"
}

# --- read-only plan identity for pull requests ----------------------------------------------
resource "azurerm_user_assigned_identity" "plan" {
  name                = "${var.name_prefix}-deploy-plan"
  location            = var.location
  resource_group_name = var.resource_group_name
  tags                = var.tags
}

resource "azurerm_federated_identity_credential" "plan_pr" {
  name                = "ci-pull-request"
  resource_group_name = var.resource_group_name
  parent_id           = azurerm_user_assigned_identity.plan.id
  issuer              = var.issuer
  audience            = [var.audience]
  subject             = "repo:${var.repository}:pull_request"
}

resource "azurerm_role_assignment" "plan_reader" {
  for_each             = toset(var.plan_scopes)
  scope                = each.value
  role_definition_name = "Reader"
  principal_id         = azurerm_user_assigned_identity.plan.principal_id
  principal_type       = "ServicePrincipal"
}

# --- state access with Entra ID auth (shared keys are disabled on the state account) ----------
resource "azurerm_role_assignment" "plan_state" {
  count                = var.state_container_scope == "" ? 0 : 1
  scope                = var.state_container_scope
  role_definition_name = "Storage Blob Data Reader"
  principal_id         = azurerm_user_assigned_identity.plan.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "deploy_state" {
  for_each             = var.state_container_scope == "" ? {} : var.environments
  scope                = var.state_container_scope
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.deploy[each.key].principal_id
  principal_type       = "ServicePrincipal"
}
