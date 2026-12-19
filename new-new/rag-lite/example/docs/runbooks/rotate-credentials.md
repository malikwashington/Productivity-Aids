# Rotate a service credential

## When

Rotate on schedule every 90 days, or immediately when a credential may have been exposed.

## Steps

1. Create the new credential in the secret store; do not delete the old one yet.
2. Update the consumer configuration to the new secret reference.
3. Run the smoke probe against every consumer.
4. Revoke the old credential and record the rotation in the change log.

```bash
# a heading-looking line inside a fence is not a heading
# Step 2 helper
echo "update <secret-reference>"
```
