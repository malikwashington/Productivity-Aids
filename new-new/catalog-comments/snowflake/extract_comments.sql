-- NOT EXECUTED here: written to the documented catalog, run it with your approved client.
-- Snowflake: information_schema of the current database. Object names are stored upper case;
-- catalog_comments.py leaves simple names unquoted so they resolve case-insensitively.
select table_schema, table_name, column_name, ordinal_position, data_type,
       character_maximum_length, numeric_precision, numeric_scale, is_nullable, comment
from information_schema.columns
where table_schema in ('<SCHEMA>')
order by 1, 2, 4;

select table_schema, table_name, table_type, comment
from information_schema.tables
where table_schema in ('<SCHEMA>')
order by 1, 2;
-- Note: ALTER ... COMMENT is DDL and autocommits; the generated file is not wrapped in a transaction.
