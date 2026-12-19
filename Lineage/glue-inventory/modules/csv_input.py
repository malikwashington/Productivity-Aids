"""
Read workflow and standalone job names from the input CSV.
"""
import logging
import pandas as pd
from typing import List, Tuple

from .config import ENV

logger = logging.getLogger("glue_docs")


def read_workflows_from_csv(csv_path: str = "./workflows.csv", env: str = "prod") -> Tuple[List[str], List[str], str]:
    """
    Read workflows and standalone jobs from CSV file
    Returns: (list of workflows from column A, list of standalone jobs from column E, folder name from E1 header)
    """
    try:
        df = pd.read_csv(csv_path)

        # Get workflows from column A (skip header and empty rows)
        workflows = df.iloc[:, 0].dropna().tolist()
        workflows = [w for w in workflows if w and w != "Workflow Name" and w != "Standalone (No Workflow)"]

        # Get standalone jobs from column E (index 4)
        standalone_jobs = df.iloc[:, 4].dropna().tolist()
        standalone_jobs = [j for j in standalone_jobs if j and j != "stand alone workflows"]

        # Get folder name from E1 header (column E, row 0)
        standalone_folder = df.columns[4] if len(df.columns) > 4 else "Standalone (No Workflow)"

        # Replace environment strings in workflows and jobs
        # Find which environment is in the source data (usually 'prod')
        source_env = None
        for e in ENV:
            if any(e in w for w in workflows):
                source_env = e
                break

        if source_env and source_env != env:
            workflows = [w.replace(source_env, env) for w in workflows]
            standalone_jobs = [j.replace(source_env, env) for j in standalone_jobs]

        logger.info(f"Read {len(workflows)} workflows and {len(standalone_jobs)} standalone jobs from CSV for environment: {env}")
        logger.info(f"Standalone folder name: {standalone_folder}")

        return workflows, standalone_jobs, standalone_folder

    except FileNotFoundError:
        logger.error(f"CSV file not found: {csv_path}")
        return [], [], "Standalone (No Workflow)"
    except Exception as e:
        logger.error(f"Error reading CSV: {e}")
        return [], [], "Standalone (No Workflow)"
