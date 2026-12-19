output "backend_hcl" {
  description = "Paste into tf-bootstrap.json state.<tier>."
  value       = <<-EOT
    bucket = "${google_storage_bucket.state.name}"
  EOT
}

output "state_bucket" {
  value = google_storage_bucket.state.name
}
