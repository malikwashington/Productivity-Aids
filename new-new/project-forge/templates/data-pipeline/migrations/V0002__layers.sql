-- Layer views for {{name}}: raw -> staging -> curated -> serve. Raw tables are written by ingestion.
-- risk: low
CREATE VIEW stg_orders AS
SELECT tenant_key, order_id, customer_id, LOWER(status) AS status, quantity, amount, ordered_at
FROM raw_orders
WHERE order_id IS NOT NULL;

CREATE VIEW cur_customer_orders AS
SELECT o.tenant_key, o.order_id, o.customer_id, c.segment, o.status, o.quantity, o.amount, o.ordered_at
FROM stg_orders AS o
INNER JOIN raw_customer AS c
    ON c.customer_id = o.customer_id
   AND c.tenant_key = o.tenant_key;

CREATE VIEW serve_orders_by_customer AS
SELECT tenant_key, customer_id, segment, COUNT(*) AS order_count, SUM(amount) AS total_amount
FROM cur_customer_orders
GROUP BY tenant_key, customer_id, segment;
