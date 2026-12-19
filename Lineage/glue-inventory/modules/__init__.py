"""
AWS Glue job documentation package.

Concerns are split one per module; main.py holds only the CLI. The names
re-exported here are the ones main.py and any helper scripts rely on.
"""
from .classification import (
    classify_job_type,
    get_complete_job_lineage,
    get_runtime_table_lineage,
)
from .config import (
    ENV,
    ENV_PROFILES,
    PROFILE,
    PROFILE_DEV,
    PROFILE_PROD,
    PROFILE_UAT,
    USERNAME,
    set_verbosity,
    show_progress,
)
from .csv_input import read_workflows_from_csv
from .glue_assets import (
    dl_job_script,
    get_workflow_details,
    save_crawler_definition,
    save_trigger_definition,
)
from .lineage import extract_table_lineage
from .master_dag import create_master_dag
from .processing import process_workflows
from .standalone import process_standalone_jobs

__all__ = [
    "ENV",
    "ENV_PROFILES",
    "PROFILE",
    "PROFILE_DEV",
    "PROFILE_PROD",
    "PROFILE_UAT",
    "USERNAME",
    "classify_job_type",
    "create_master_dag",
    "dl_job_script",
    "extract_table_lineage",
    "get_complete_job_lineage",
    "get_runtime_table_lineage",
    "get_workflow_details",
    "process_standalone_jobs",
    "process_workflows",
    "read_workflows_from_csv",
    "save_crawler_definition",
    "save_trigger_definition",
    "set_verbosity",
    "show_progress",
]
