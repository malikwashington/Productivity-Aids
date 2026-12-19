output "backend_hcl" {
  description = "Paste into tf-bootstrap.json state.<tier>."
  value       = <<-EOT
    resource_group_name  = "${azurerm_resource_group.state.name}"
    storage_account_name = "${azurerm_storage_account.state.name}"
    container_name       = "${azurerm_storage_container.state.name}"
    use_azuread_auth     = true
  EOT
}

output "state_container_scope" {
  value       = azurerm_storage_container.state.id
  description = "Feed to ci-oidc-federation azure/terraform state_container_scope."
}
