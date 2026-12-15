"""
Job type classification and combined (static + runtime) lineage.
"""
import logging
import os
import re
from typing import Any, Dict

from .lineage import extract_table_lineage

logger = logging.getLogger("glue_docs")

# Words of a job-argument key (split on "_", "-" and camelCase) that make its value a table name
TABLE_WORDS = {'table', 'tables', 'tbl', 'dbtable', 'tablename'}
SOURCE_WORDS = {'source', 'src', 'input', 'read', 'from'}
TARGET_WORDS = {'target', 'tgt', 'output', 'write', 'to', 'dest', 'destination'}


def classify_job_type(script_path: str, job_name: str) -> Dict[str, Any]:
    """
    Classify job by analyzing script content
    """
    if not os.path.exists(script_path):
        return {'type': 'unknown', 'details': {'reason': 'script_not_found'}}

    try:
        with open(script_path, 'r', encoding='utf-8') as f:
            content = f.read()

        classification = {
            'type': 'unknown',
            'details': {},
            'characteristics': []
        }

        # Check for orchestration/trigger patterns
        orchestration_patterns = [
            (r'get_job_run|get_workflow_run|start_job_run', 'starts_other_jobs'),
            (r'wait.*job|wait.*workflow|poll.*status', 'waits_for_completion'),
            (r'check.*status|trigger.*check', 'status_checker'),
            (r'sys\.exit\(1\).*status', 'conditional_trigger'),
        ]

        for pattern, characteristic in orchestration_patterns:
            if re.search(pattern, content, re.IGNORECASE):
                classification['characteristics'].append(characteristic)

        if classification['characteristics']:
            classification['type'] = 'orchestration'
            classification['details']['orchestration_type'] = ', '.join(classification['characteristics'])
            return classification

        # Check for file operations
        file_ops_patterns = [
            (r'copy.*s3|s3.*copy|copyObject', 's3_copy'),
            (r'move.*file|rename.*file', 'file_move'),
            (r'boto3.*s3|s3_client|S3FileSystem', 's3_operations'),
        ]

        s3_operations = []
        for pattern, operation in file_ops_patterns:
            if re.search(pattern, content, re.IGNORECASE):
                s3_operations.append(operation)

        if s3_operations:
            classification['type'] = 'file_operations'
            classification['details']['operations'] = s3_operations
            return classification

        # Check for external API/service integrations
        external_services = []
        api_patterns = [
            (r'requests\.(?:get|post|put)', 'http_api'),
            (r'redshift-data|execute_statement', 'redshift_data_api'),
            (r'secrets.*manager|get_secret_value', 'secrets_manager'),
        ]

        for pattern, service in api_patterns:
            if re.search(pattern, content, re.IGNORECASE):
                external_services.append(service)

        if external_services:
            classification['type'] = 'external_api'
            classification['details']['services'] = external_services
            return classification

        # Check for data processing indicators
        data_processing_indicators = [
            'spark.read',
            'DynamicFrame',
            'from_catalog',
            'write_dynamic_frame',
        ]

        if any(indicator in content for indicator in data_processing_indicators):
            classification['type'] = 'data_processing'
            return classification

        if len(content) < 300:
            classification['type'] = 'minimal'
            classification['details']['reason'] = 'script_too_short'

        return classification

    except Exception as e:
        return {'type': 'error', 'details': {'error': str(e)}}


def get_runtime_table_lineage(session, job_name: str, region: str = "us-east-1") -> Dict[str, Any]:
    """
    Get actual table names from the last job run arguments
    """
    try:
        glue_client = session.client("glue", region_name=region)
        response = glue_client.get_job_runs(JobName=job_name, MaxResults=1)

        if not response.get('JobRuns'):
            return {'status': 'no_runs', 'tables': {'sources': [], 'targets': []}}

        last_run = response['JobRuns'][0]

        runtime_info = {
            'status': last_run.get('JobRunState', 'UNKNOWN'),
            'execution_time': last_run.get('ExecutionTime'),
            'completed_on': last_run.get('CompletedOn').isoformat() if last_run.get('CompletedOn') else None,
            'tables': {'sources': [], 'targets': []},
            'arguments': {}
        }

        arguments = last_run.get('Arguments', {})
        runtime_info['table_arguments'] = []

        for arg_key, arg_value in arguments.items():
            clean_key = arg_key.lstrip('-')
            # Whole words of the key, not substrings: "custom_table" must not read as "to"
            words = set(re.split(r'[^a-z0-9]+', re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', clean_key).lower()))
            if words & TABLE_WORDS:
                role = 'targets' if words & TARGET_WORDS and not words & SOURCE_WORDS else 'sources'
            elif words & {'database', 'db', 'schema'}:
                role = None  # recorded, but a database or schema name is not a table
            else:
                continue
            runtime_info['arguments'][clean_key] = arg_value
            if role:
                runtime_info['tables'][role].append(arg_value)
                runtime_info['table_arguments'].append(
                    {'table': arg_value, 'role': role, 'argument': f'--{clean_key}={arg_value}'})

        return runtime_info

    except Exception as e:
        return {
            'status': 'error',
            'error': str(e),
            'tables': {'sources': [], 'targets': []}
        }


def get_complete_job_lineage(session, job_name: str, script_path: str, region: str = "us-east-1") -> Dict[str, Any]:
    """
    Combine static analysis, runtime data, and classification for complete lineage
    """
    # 1. Static analysis
    static_lineage = extract_table_lineage(script_path)

    # 2. Job classification
    classification = classify_job_type(script_path, job_name)

    # 3. Runtime table names
    runtime_lineage = get_runtime_table_lineage(session, job_name, region)

    # 4. Merge everything
    complete_lineage = {
        'job_type': classification['type'],
        'job_classification': classification,
        'source_tables': list(set(static_lineage['sources'] + runtime_lineage['tables']['sources'])),
        'target_tables': list(set(static_lineage['targets'] + runtime_lineage['tables']['targets'])),
        'procedures_called': static_lineage.get('procedures_called', []),
        'refreshed_views': static_lineage.get('refreshed_views', []),
        # Names found only in the last run's arguments, kept apart so they are not labelled as read from the script
        'argument_tables': [a for a in runtime_lineage.get('table_arguments', [])
                            if a['table'] not in static_lineage[a['role']]],
        'runtime_info': runtime_lineage,
        'has_complete_lineage': True
    }
    # A called procedure writes tables we cannot see from the Glue script, so
    # target_tables is known to be incomplete whenever procedures_called is non-empty.
    complete_lineage['has_unresolved_writes'] = bool(complete_lineage['procedures_called'])

    # Add explanatory notes
    if classification['type'] == 'orchestration':
        complete_lineage['lineage_note'] = 'Orchestration job - manages workflow execution, does not process data directly'
    elif classification['type'] == 'file_operations':
        complete_lineage['lineage_note'] = 'File operations job - manages S3 files, not database tables'
    elif classification['type'] == 'external_api':
        complete_lineage['lineage_note'] = f"External service integration: {', '.join(classification['details'].get('services', []))}"
    elif not complete_lineage['source_tables'] and not complete_lineage['target_tables']:
        if complete_lineage['procedures_called'] or complete_lineage['refreshed_views']:
            complete_lineage['lineage_note'] = (
                'All writes occur via stored procedures and/or materialized view refreshes; '
                'the underlying tables are not resolvable from the Glue script'
            )
        else:
            complete_lineage['has_complete_lineage'] = False
            complete_lineage['lineage_note'] = 'Unable to determine table lineage - may use fully dynamic table references'
    elif complete_lineage['has_unresolved_writes']:
        complete_lineage['lineage_note'] = (
            'target_tables is incomplete: some writes occur inside stored procedures '
            'whose bodies are not resolvable from the Glue script'
        )

    return complete_lineage
