-- Example DB policy proof for a T3 (shared data plane) cell: row-level security keyed on tenant.
-- Export the deployed policies (e.g. pg_policies) to a file like this and point db_policy_evidence at it.
ALTER TABLE app.orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.orders FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON app.orders
  USING (tenant_id = current_setting('app.tenant_id'));
