SELECT category, COUNT(*) AS item_count
FROM items
GROUP BY category
ORDER BY category;
