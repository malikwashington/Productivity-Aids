output "deploy_client_ids" {
  value       = { for env, id in azurerm_user_assigned_identity.deploy : env => id.client_id }
  description = "AZURE_CLIENT_ID per environment (not secret; store as an environment variable)."
}

output "plan_client_id" {
  value = azurerm_user_assigned_identity.plan.client_id
}

output "tenant_id" {
  value = azurerm_user_assigned_identity.plan.tenant_id
}
