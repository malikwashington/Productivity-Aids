-- Consumer query for {{name}}: order totals per segment, for one tenant at a time.
SELECT segment, SUM(order_count) AS order_count, SUM(total_amount) AS total_amount
FROM serve_orders_by_customer
WHERE tenant_key = :tenant_key
GROUP BY segment
ORDER BY segment;
