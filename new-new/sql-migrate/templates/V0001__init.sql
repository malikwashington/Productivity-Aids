-- First migration for {{project_name}}. One change per file; never edit a file once it has run anywhere.
-- risk: low
CREATE TABLE IF NOT EXISTS app_setting (
    setting_key   VARCHAR(100) NOT NULL PRIMARY KEY,
    setting_value VARCHAR(1000)
);
