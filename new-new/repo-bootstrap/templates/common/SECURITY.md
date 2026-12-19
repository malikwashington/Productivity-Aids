# Security policy

## Reporting a vulnerability

Do **not** open a public issue. Report privately to {{security_contact}}. Include what you found, how
to reproduce it, and the impact as you understand it. You will get an acknowledgement within
{{security_ack_days}} business days.

## Scope

This policy covers the code and configuration in this repository ({{project_name}}). Issues in
third-party dependencies should also be reported upstream.

## Handling

- Reports are triaged by the security owner role listed in CODEOWNERS.
- Fixes are developed in private and released with a CHANGELOG entry that does not disclose details
  until the fix is deployed.
- Secrets found in history are treated as compromised: they are rotated first and removed second.
