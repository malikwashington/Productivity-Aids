"""
Static table lineage extraction from Glue job scripts.
"""
import ast
import re
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger("glue_docs")


def string_literals(script_content: str) -> Optional[List[str]]:
    """Text of every string literal in a Python script except docstrings; None when the script does not parse."""
    try:
        tree = ast.parse(script_content)
    except (SyntaxError, ValueError):
        return None
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docstrings.add(id(first.value))
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings]


def extract_table_lineage(script_path: str) -> Dict[str, Any]:
    """
    Extract source and target tables from a Glue job script.

    Returns a dict with four sorted lists:
      sources           - tables the job reads
      targets           - tables the job writes directly
      procedures_called - stored procedures invoked via CALL; the tables their
                          bodies write are NOT resolved here (bodies live in the
                          database, outside this tool's AWS-only reach)
      refreshed_views   - materialized views the job refreshes; not tables

    VACUUM / ANALYZE statements are deliberately not captured: they are
    maintenance, not writes.
    """
    try:
        with open(script_path, 'r', encoding='utf-8') as f:
            script_content = f.read()

        sources = set()
        targets = set()
        procedures_called = set()
        refreshed_views = set()

        # Blacklist of generic terms to exclude
        blacklist = {
            'table_name', 'table', 'name', 'the', 'data', 'df', 'dataframe',
            'test', 'temp', 'tmp', 'string', 'str', 'true', 'false', 'none'
        }

        def is_valid_table_name(name: str) -> bool:
            """Check if a name looks like a valid table name"""
            if not name or len(name) < 3:
                return False
            if name.lower() in blacklist:
                return False
            if name.startswith(('$', '_')) or name.endswith('_'):
                return False
            # Must contain at least one underscore or be clearly a table-like name
            if '_' not in name and not any(prefix in name.lower() for prefix in ['dim', 'fact', 'vw', 'tbl']):
                return False
            return True

        # Step 1: Build a mapping of variables to table names from environment variables
        # Pattern: table_name = str(environment_variable['table_name'])
        # Also capture getResolvedOptions parameters
        var_to_table = {}
        env_var_patterns = [
            r'(\w+)\s*=\s*str\(environment_variable\[["\']([^"\']+)["\']\]\)',
            r'(\w+)\s*=\s*environment_variable\[["\']([^"\']+)["\']\]',
            r'(\w+)\s*=\s*str\(environment_variable\.get\(["\']([^"\']+)["\']\)',
            r'(\w+)\s*=\s*args\[["\']([^"\']+)["\']\]',  # From getResolvedOptions
        ]

        for pattern in env_var_patterns:
            matches = re.finditer(pattern, script_content, re.IGNORECASE)
            for match in matches:
                var_name = match.group(1)
                table_name = match.group(2)
                var_to_table[var_name] = table_name

        # Also capture parameter names from getResolvedOptions that look like table-related
        resolved_opts_match = re.search(r'getResolvedOptions\([^,]+,\s*\[(.*?)\]', script_content, re.DOTALL)
        if resolved_opts_match:
            params_str = resolved_opts_match.group(1)
            # Extract table-like parameter names
            table_params = re.findall(r'["\']([a-z_]*(?:table|database|db|schema)[a-z0-9_]*)["\']', params_str, re.IGNORECASE)
            for param in table_params:
                # Assume the parameter name IS the table identifier for now
                var_to_table[param] = param

        # Step 1b: Find variable-to-variable assignments to resolve chains
        # Pattern: tbl_dim_customer = dim_customer
        var_assignment_pattern = r'(\w+)\s*=\s*(\w+)(?:\s*\+\s*["\']([^"\']*)["\'])?'
        matches = re.finditer(var_assignment_pattern, script_content)
        for match in matches:
            target_var = match.group(1)
            source_var = match.group(2)
            suffix = match.group(3) if match.group(3) else ''

            # If source_var is a known table, propagate it
            if source_var in var_to_table and target_var not in var_to_table:
                if suffix:
                    var_to_table[target_var] = var_to_table[source_var] + suffix
                else:
                    var_to_table[target_var] = var_to_table[source_var]

        # Step 2: Find direct string literals in read operations
        # S3 read operations
        s3_read_patterns = [
            r'read_the_files_from_bucket\(["\']([^"\']+)["\']',
            r'spark\.read\.(?:parquet|csv|format)\(["\'](?:parquet|csv)["\']\)\.(?:option\([^)]+\)\.)*load\(["\']([^"\']+)["\']',
            r'spark\.read\.load\(["\']([^"\']+)["\']',
        ]

        for pattern in s3_read_patterns:
            matches = re.finditer(pattern, script_content, re.IGNORECASE)
            for match in matches:
                # Get the last captured group (the path)
                table_path = match.group(match.lastindex).strip()
                # Extract table name from S3 path
                if 's3://' in table_path:
                    # Remove s3:// prefix and extract meaningful path
                    clean_path = table_path.replace('s3://', '').strip('/')
                    parts = clean_path.split('/')
                    # Get the deepest non-empty part as table identifier
                    table_name = next((p for p in reversed(parts) if p and p not in ['parquet', 'csv']), None)
                    if table_name and is_valid_table_name(table_name):
                        sources.add(table_name)
                elif table_path and is_valid_table_name(table_path):
                    # Already a clean table name
                    sources.add(table_path)

        # Database table reads (Redshift, Glue Catalog, JDBC)
        db_read_patterns = [
            r'option\(["\']dbtable["\']\s*,\s*["\']([^"\']+)["\']\)\.load\(\)',
            r'option\(["\']query["\']\s*,\s*["\'].*?FROM\s+([a-z_][a-z0-9_]*)',  # SQL FROM clause
            r'spark\.table\(["\']([^"\']+)["\']\)',
            r'spark\.sql\(["\'].*?FROM\s+([a-z_][a-z0-9_.]*)',  # SQL in spark.sql()
        ]

        for pattern in db_read_patterns:
            matches = re.finditer(pattern, script_content, re.IGNORECASE | re.DOTALL)
            for match in matches:
                table_name = match.group(1).strip()
                if table_name and is_valid_table_name(table_name):
                    sources.add(table_name)

        # Glue Catalog reads - from_catalog patterns
        # Pattern: glueContext.create_dynamic_frame.from_catalog(database="db", table_name="table")
        # Pattern: from_catalog(database=db_var, table_name=table_var)
        # Pattern: from_catalog(table_name=self.glue_table)
        catalog_patterns = [
            r'from_catalog\([^)]*table_name\s*=\s*["\']([^"\']+)["\']',  # Direct string
            r'from_catalog\([^)]*table_name\s*=\s*(?:self\.)?(\w+)',  # Variable or self.variable reference
            r'getCatalogSource\([^)]*table_name\s*=\s*["\']([^"\']+)["\']',
            r'getCatalogSource\([^)]*table_name\s*=\s*(?:self\.)?(\w+)',
        ]

        for pattern in catalog_patterns:
            matches = re.finditer(pattern, script_content, re.IGNORECASE)
            for match in matches:
                table_ref = match.group(1).strip()
                # Remove 'self.' prefix if present
                table_ref = table_ref.replace('self.', '')

                # Check if it's a variable reference
                if table_ref in var_to_table:
                    table_name = var_to_table[table_ref]
                    if is_valid_table_name(table_name):
                        sources.add(table_name)
                elif is_valid_table_name(table_ref):
                    sources.add(table_ref)

        # Also check for self.variable = args['parameter'] patterns
        self_assignment_pattern = r'self\.(\w+)\s*=\s*args\[["\']([^"\']+)["\']\]'
        matches = re.finditer(self_assignment_pattern, script_content)
        for match in matches:
            var_name = match.group(1)
            param_name = match.group(2)
            # Add to var_to_table mapping
            var_to_table[var_name] = param_name
            # If param looks table-like, map it to itself
            if any(x in param_name.lower() for x in ['table', 'database', 'db', 'schema']):
                var_to_table[param_name] = param_name

        # SQL embedded in strings - extract table names from SQL
        # Pattern: SELECT ... FROM table_name or INSERT INTO table_name
        # Searched inside each string literal, so code such as "from x_y import z" after a
        # docstring is not read as SQL. A script that does not parse falls back to the whole text.
        literals = string_literals(script_content)
        if literals is None:
            logger.warning(f"{script_path} does not parse as Python; embedded SQL searched in the whole text")
            sql_texts, start = [script_content], r'["\'].*?'
        else:
            sql_texts, start = literals, r'\b'
        sql_read_pattern = start + r'(?:FROM|JOIN)\s+([a-z_][a-z0-9_.]*)'
        sql_write_pattern = start + r'(?:INSERT\s+INTO|UPDATE|MERGE\s+INTO)\s+([a-z_][a-z0-9_.]*)'
        for text in sql_texts:
            for match in re.finditer(sql_read_pattern, text, re.IGNORECASE | re.DOTALL):
                table_name = match.group(1).strip()
                if is_valid_table_name(table_name):
                    sources.add(table_name)
            for match in re.finditer(sql_write_pattern, text, re.IGNORECASE | re.DOTALL):
                table_name = match.group(1).strip()
                if is_valid_table_name(table_name):
                    targets.add(table_name)

        # Stored procedure calls: CALL schema.sp_name()
        # Recorded by name only. A procedure is not a table, and what its body
        # writes cannot be seen from the Glue script, so it goes in its own list
        # and consumers must resolve it elsewhere.
        # No leading ["\'] here (unlike the patterns above) because these statements
        # live inside a JSON-escaped dml_config string, not at the start of a literal.
        sql_proc_pattern = r'CALL\s+([a-z_][a-z0-9_]*\.sp_[a-z0-9_]+)'
        matches = re.finditer(sql_proc_pattern, script_content, re.IGNORECASE)
        for match in matches:
            proc_name = match.group(1).strip()
            if is_valid_table_name(proc_name):
                procedures_called.add(proc_name)

        # Materialized view refresh: REFRESH MATERIALIZED VIEW [CONCURRENTLY] schema.mv_name
        # A refreshed view is not a written table either; keep it separate.
        sql_mv_pattern = r'REFRESH\s+MATERIALIZED\s+VIEW\s+(?:CONCURRENTLY\s+)?([a-z_][a-z0-9_]*\.[a-z0-9_]+)'
        matches = re.finditer(sql_mv_pattern, script_content, re.IGNORECASE)
        for match in matches:
            view_name = match.group(1).strip()
            if is_valid_table_name(view_name):
                refreshed_views.add(view_name)

        # Step 3: Look for variables used in read functions and resolve them
        # Pattern: read_table(variable_name, ...) where variable_name maps to a table
        read_var_patterns = [
            r'read_the_files_from_bucket\((\w+)(?:\s*,|\s*\))',
            r'spark\.read\.[^(]*\((\w+)(?:\s*,|\s*\))',
        ]

        for pattern in read_var_patterns:
            matches = re.finditer(pattern, script_content)
            for match in matches:
                var_ref = match.group(1).strip()
                if var_ref in var_to_table:
                    table_name = var_to_table[var_ref]
                    if is_valid_table_name(table_name):
                        sources.add(table_name)

        # Step 4: Find write operations with variable references
        # Pattern: write_redshift_table(df, variable_name, ...)
        write_var_pattern = r'write_redshift(?:_table)?(?:_audit)?\([^,]+,\s*(\w+)(?:\s*,|\s*\))'
        matches = re.finditer(write_var_pattern, script_content)
        for match in matches:
            var_ref = match.group(1).strip()
            # Check if this variable is in our mapping
            if var_ref in var_to_table:
                table_name = var_to_table[var_ref]
                if is_valid_table_name(table_name):
                    targets.add(table_name)

        # Find direct string literals in write operations
        db_write_patterns = [
            r'write_redshift(?:_table)?(?:_audit)?\([^,]+,\s*["\']([^"\']+)["\']',
            r'option\(["\']dbtable["\']\s*,\s*["\']([^"\']+)["\']\)\.(?:save|write)\(',
            r'\.saveAsTable\(["\']([^"\']+)["\']\)',
            r'insertInto\(["\']([^"\']+)["\']\)',
            r'preactions["\']\s*:\s*["\']truncate\s+([a-z_][a-z0-9_.]*)',
            r'truncate\s+table\s+([a-z_][a-z0-9_.]*)',
        ]

        for pattern in db_write_patterns:
            matches = re.finditer(pattern, script_content, re.IGNORECASE)
            for match in matches:
                table_name = match.group(1).strip().strip('"\'').strip(';')
                if table_name and is_valid_table_name(table_name):
                    targets.add(table_name)

        # Dynamic frame write patterns with connection_options
        # Pattern: write_dynamic_frame.from_jdbc_conf(..., connection_options={"dbtable": "table_name"})
        # Pattern: connection_options = {"dbtable": "table_name"}
        connection_options_pattern = r'connection_options\s*[=:]\s*\{[^}]*["\']dbtable["\']\s*:\s*["\']([^"\']+)["\']'
        matches = re.finditer(connection_options_pattern, script_content, re.IGNORECASE)
        for match in matches:
            table_name = match.group(1).strip()
            if is_valid_table_name(table_name):
                # Could be read or write, check context
                # If near write_dynamic_frame, it's a target
                match_pos = match.start()
                context = script_content[max(0, match_pos-200):match_pos+200]
                if 'write_dynamic_frame' in context:
                    targets.add(table_name)
                else:
                    sources.add(table_name)

        # Pattern for connection_options with variable references
        conn_opts_var_pattern = r'connection_options\s*[=:]\s*\{[^}]*["\']dbtable["\']\s*:\s*(\w+)'
        matches = re.finditer(conn_opts_var_pattern, script_content, re.IGNORECASE)
        for match in matches:
            var_ref = match.group(1).strip()
            if var_ref in var_to_table:
                table_name = var_to_table[var_ref]
                if is_valid_table_name(table_name):
                    match_pos = match.start()
                    context = script_content[max(0, match_pos-200):match_pos+200]
                    if 'write_dynamic_frame' in context:
                        targets.add(table_name)
                    else:
                        sources.add(table_name)

        return {
            "sources": sorted(sources),
            "targets": sorted(targets),
            "procedures_called": sorted(procedures_called),
            "refreshed_views": sorted(refreshed_views),
        }

    except Exception as e:
        logger.error(f"Error extracting table lineage from {script_path}: {e}")
        return {"sources": [], "targets": [], "procedures_called": [], "refreshed_views": []}
