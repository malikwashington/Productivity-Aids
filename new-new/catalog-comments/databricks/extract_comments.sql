-- NOT EXECUTED here: written to the documented catalog, run it in a SQL warehouse or notebook.
-- Databricks Unity Catalog: <catalog>.information_schema.
select table_schema, table_name, column_name, ordinal_position, data_type,
       character_maximum_length, numeric_precision, numeric_scale, is_nullable, comment
from <catalog>.information_schema.columns
where table_schema in ('<schema>')
order by 1, 2, 4;

select table_schema, table_name, table_type, comment
from <catalog>.information_schema.tables
where table_schema in ('<schema>')
order by 1, 2;
-- Generated column comments default to ALTER TABLE ... ALTER COLUMN ... COMMENT, which works on
-- every Delta runtime; --databricks-style comment-on emits COMMENT ON COLUMN (newer runtimes only).
-- Use catalog.schema.table objects in the dictionary to address Unity Catalog three-level names.
