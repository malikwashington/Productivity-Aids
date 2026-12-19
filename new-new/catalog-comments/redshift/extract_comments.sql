-- NOT EXECUTED here: written to the documented catalog, run it with your approved client.
-- Redshift: svv_columns / svv_tables expose comments as `remarks`, which catalog_comments.py reads.
-- Covers local, external (Spectrum) and late-binding objects, unlike information_schema.
select table_schema, table_name, column_name, ordinal_position, data_type,
       character_maximum_length, numeric_precision, numeric_scale, is_nullable, remarks
from svv_columns
where table_schema in ('<schema>')
order by 1, 2, 4;

select table_schema, table_name, table_type, remarks
from svv_tables
where table_schema in ('<schema>')
order by 1, 2;
-- Note: Redshift COMMENT ON is transactional, so the generated BEGIN/COMMIT wrapper is safe.
