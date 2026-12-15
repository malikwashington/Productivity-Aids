"""
Process standalone Glue jobs - jobs that belong to no workflow.

These have no trigger graph, so the dependency graph written here carries table
lineage only, flagged with is_standalone so the master DAG can keep them out of
workflow-level counts.
"""
import json
import logging
import os
from typing import List

from tqdm import tqdm

from . import config
from .classification import get_complete_job_lineage
from .glue_assets import dl_job_script
from .lineage import extract_table_lineage

logger = logging.getLogger("glue_docs")


def process_standalone_jobs(session, job_names: List[str], folder_name: str, env: str, scripts_path: str = "./scripts/", region: str = "us-east-1"):
    """
    Write standalone jobs (not part of any workflow) to a dedicated folder
    Also extracts table lineage and writes a dependency_graph.json so these jobs
    are picked up by the master DAG

    Returns {"failed_downloads": int, "written": bool (dependency_graph.json written to every output path)}
    """
    if not job_names:
        logger.info("No standalone jobs to process")
        return {"failed_downloads": 0, "written": False}

    # Build list of output paths (primary + secondary if configured)
    output_paths = [scripts_path]
    if hasattr(config, 'SECONDARY_SCRIPTS_PATH') and config.SECONDARY_SCRIPTS_PATH:
        output_paths.append(config.SECONDARY_SCRIPTS_PATH)

    # Include environment in path: scripts/env/folder_name
    folder_paths = []
    for base_path in output_paths:
        folder_path = os.path.join(base_path, env, folder_name)
        if not os.path.exists(folder_path):
            os.makedirs(folder_path, exist_ok=True)
            logger.info(f"Created folder: {folder_path}")
        folder_paths.append(folder_path)

    # The CSV lists a job once per schedule, so the same job can appear several times
    unique_job_names = list(dict.fromkeys(job_names))
    if len(unique_job_names) != len(job_names):
        logger.info(f"Deduplicated standalone jobs: {len(job_names)} -> {len(unique_job_names)}")

    logger.info(f"Processing {len(unique_job_names)} standalone jobs into '{folder_name}' for environment '{env}'")

    written_count = 0
    failed_count = 0
    jobs = []

    # Progress bar for standalone jobs (only in normal mode)
    if config.show_progress():
        job_iterator = tqdm(unique_job_names, desc=f"Standalone jobs ({env.upper()})", unit="job", leave=False)
    else:
        job_iterator = unique_job_names

    for job_name in job_iterator:
        # Write to all output paths
        downloaded = [dl_job_script(job_name, folder_path, session, region) for folder_path in folder_paths]
        written_count += downloaded.count(True)
        failed_count += downloaded.count(False)

        job = {"name": job_name, "last_state": "N/A"}

        # Extract complete lineage (static + runtime + classification)
        # Use the first folder path for reading back the script, and only a copy downloaded
        # in this run: after a failed download the file on disk is from an earlier run
        script_path = os.path.join(folder_paths[0], job_name + ".py")
        if downloaded[0]:
            try:
                complete_lineage = get_complete_job_lineage(session, job_name, script_path, region)
                job["source_tables"] = complete_lineage["source_tables"]
                job["target_tables"] = complete_lineage["target_tables"]
                job["procedures_called"] = complete_lineage.get("procedures_called", [])
                job["refreshed_views"] = complete_lineage.get("refreshed_views", [])
                job["argument_tables"] = complete_lineage.get("argument_tables", [])
                job["has_unresolved_writes"] = complete_lineage.get("has_unresolved_writes", False)
                job["job_type"] = complete_lineage["job_type"]
                job["job_classification"] = complete_lineage["job_classification"]
                if "lineage_note" in complete_lineage:
                    job["lineage_note"] = complete_lineage["lineage_note"]
                if "runtime_info" in complete_lineage:
                    job["last_state"] = complete_lineage["runtime_info"].get("status", "N/A")
                    job["last_run_info"] = {
                        "status": complete_lineage["runtime_info"].get("status"),
                        "completed_on": complete_lineage["runtime_info"].get("completed_on"),
                        "runtime_arguments": complete_lineage["runtime_info"].get("arguments", {})
                    }
                logger.debug(f"  Complete lineage for {job_name}: {len(complete_lineage['source_tables'])} sources, {len(complete_lineage['target_tables'])} targets, type: {complete_lineage['job_type']}")
            except Exception as e:
                logger.warning(f"  Error getting complete lineage for {job_name}: {e}")
                # Fallback to basic extraction
                lineage = extract_table_lineage(script_path)
                job["source_tables"] = lineage["sources"]
                job["target_tables"] = lineage["targets"]
                job["procedures_called"] = lineage["procedures_called"]
                job["refreshed_views"] = lineage["refreshed_views"]
                job["has_unresolved_writes"] = bool(lineage["procedures_called"])
                job["job_type"] = "unknown"
        else:
            job["source_tables"] = []
            job["target_tables"] = []
            job["procedures_called"] = []
            job["refreshed_views"] = []
            job["has_unresolved_writes"] = False
            job["job_type"] = "unknown"
            job["lineage_note"] = "Job script could not be downloaded in this run; lineage not extracted"

        jobs.append(job)

    logger.info(f"Written {written_count} standalone job script(s)")
    if failed_count:
        logger.error(f"{failed_count} standalone job script download(s) failed")

    # Write a dependency graph so create_master_dag() can aggregate these jobs.
    # Standalone jobs have no orchestration, so there are no triggers, crawlers,
    # or edges to record - only the jobs themselves and their table lineage.
    metadata = {
        "workflow_name": folder_name,
        "is_standalone": True,
        "state": "N/A",
        "created": None,
        "last_modified": None,
        "triggers": [],
        "jobs": jobs,
        "crawlers": [],
        "dependencies": [],
        "description": "Standalone Glue jobs that are not part of any workflow"
    }

    # Write dependency graph to all output paths
    written = True
    for folder_path in folder_paths:
        output_file = os.path.join(folder_path, "dependency_graph.json")

        try:
            with open(output_file, "w") as f:
                json.dump(metadata, f, indent=2)
            logger.info(f"Written standalone dependency graph to: {output_file}")
        except Exception as e:
            logger.error(f"Failed to write standalone dependency graph to {output_file}: {e}")
            written = False
    return {"failed_downloads": failed_count, "written": written}
