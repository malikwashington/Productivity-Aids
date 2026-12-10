"""
View table lineage from master_dependency_graph.json: which jobs read / write each table,
intermediate tables, source-only tables and sink-only tables.

Usage: python view_table_lineage.py [env] [scripts folder]   (defaults: uat ./scripts)
"""
import json
import sys
from collections import defaultdict

env = sys.argv[1] if len(sys.argv) > 1 else 'uat'
scripts_dir = sys.argv[2] if len(sys.argv) > 2 else './scripts'
master_dag_file = f"{scripts_dir}/{env}/master_dependency_graph.json"

try:
    with open(master_dag_file, 'r') as f:
        data = json.load(f)
except FileNotFoundError:
    print(f"Master DAG file not found: {master_dag_file}")
    sys.exit(1)

print("="*80)
print(f"TABLE LINEAGE - {data['environment']} ENVIRONMENT")
print("="*80)

summary = data.get('summary', {})
print(f"\nSummary:")
print(f"  Total Jobs: {summary.get('total_jobs', 0)}")
print(f"  Jobs with Table Lineage: {summary.get('jobs_with_table_lineage', 0)}")
print(f"  Unique Source Tables: {summary.get('unique_source_tables', 0)}")
print(f"  Unique Target Tables: {summary.get('unique_target_tables', 0)}")
print(f"  Total Unique Tables: {summary.get('total_unique_tables', 0)}")

# Show table lineage details
table_lineage = data.get('table_lineage', {})

if not table_lineage:
    print("\nNo table lineage information found.")
    sys.exit(0)

print(f"\n{'='*80}")
print("TABLE-LEVEL LINEAGE (Source -> Target)")
print("="*80)

for table_name in sorted(table_lineage.keys()):
    lineage = table_lineage[table_name]
    readers = lineage.get('read_by', [])
    writers = lineage.get('written_by', [])

    print(f"\nTable: {table_name}")

    if writers:
        print(f"  Written by ({len(writers)}):")
        for writer in writers:
            print(f"    -> {writer['job']}")
            print(f"      (workflow: {writer['workflow']})")

    if readers:
        print(f"  Read by ({len(readers)}):")
        for reader in readers:
            print(f"    <- {reader['job']}")
            print(f"      (workflow: {reader['workflow']})")

    if not writers and not readers:
        print("  [No lineage information]")

# Find tables that are both read and written (intermediate tables)
print(f"\n{'='*80}")
print("INTERMEDIATE TABLES (Read AND Written)")
print("="*80)

intermediate_count = 0
for table_name, lineage in table_lineage.items():
    if lineage.get('read_by') and lineage.get('written_by'):
        intermediate_count += 1
        print(f"\n{table_name}:")
        print(f"  Producers: {len(lineage['written_by'])}")
        print(f"  Consumers: {len(lineage['read_by'])}")

print(f"\nTotal intermediate tables: {intermediate_count}")

# Find source tables (only read, never written)
print(f"\n{'='*80}")
print("SOURCE TABLES (Read Only)")
print("="*80)

source_only = []
for table_name, lineage in table_lineage.items():
    if lineage.get('read_by') and not lineage.get('written_by'):
        source_only.append(table_name)

for table in sorted(source_only):
    print(f"  - {table}")

print(f"\nTotal source-only tables: {len(source_only)}")

# Find sink tables (only written, never read)
print(f"\n{'='*80}")
print("SINK TABLES (Written Only)")
print("="*80)

sink_only = []
for table_name, lineage in table_lineage.items():
    if lineage.get('written_by') and not lineage.get('read_by'):
        sink_only.append(table_name)

for table in sorted(sink_only):
    print(f"  - {table}")

print(f"\nTotal sink-only tables: {len(sink_only)}")
