-- Items whose name contains :term. Read-only: one SELECT, bound parameter, no string building.
SELECT item_id, name, category, unit_price
FROM items
WHERE name LIKE '%' || :term || '%'
ORDER BY item_id;
