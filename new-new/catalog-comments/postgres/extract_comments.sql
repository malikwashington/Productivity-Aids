-- NOT EXECUTED here: written to the documented catalog, run it with your approved client.
-- PostgreSQL: columns.csv with a comment column, in the catalog-harvest column order.
-- psql -v ON_ERROR_STOP=1 --csv -f extract_comments.sql > columns.csv   (edit the schema list)
select c.table_schema, c.table_name, c.column_name, c.ordinal_position, c.data_type,
       c.character_maximum_length, c.numeric_precision, c.numeric_scale, c.is_nullable,
       col_description(format('%I.%I', c.table_schema, c.table_name)::regclass, c.ordinal_position) as comment
from information_schema.columns c
where c.table_schema in ('<schema>')
order by 1, 2, 4;

-- tables.csv with the table comment
select t.table_schema, t.table_name, t.table_type,
       obj_description(format('%I.%I', t.table_schema, t.table_name)::regclass, 'pg_class') as comment
from information_schema.tables t
where t.table_schema in ('<schema>')
order by 1, 2;
