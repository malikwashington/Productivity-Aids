"""
Process AWS Glue workflows: download assets and write per-workflow dependency graphs.
"""
import json
import logging
import os
from typing import Dict, List, Optional

from tqdm import tqdm

from . import config
from .classification import get_complete_job_lineage
from .glue_assets import (
    GlueAccessError,
    dl_job_script,
    get_workflow_details,
    save_crawler_definition,
    save_trigger_definition,
)
from .lineage import extract_table_lineage

logger = logging.getLogger("glue_docs")


def process_workflows(session, env: str, scripts_path: str = "./scripts/", region: str = "us-east-1", target_workflow: Optional[str] = None, workflow_list: Optional[List[str]] = None, missing_workflow_action: str = "skip") -> Dict[str, int]:
    """
    Process all workflow directories (or single workflow) and write dependency_graph.json to each
    Also writes job scripts, triggers, and crawlers to local files

    Args:
        missing_workflow_action: What to do with workflows not found in AWS
            - "skip": Skip missing workflows (default)
            - "create-placeholder": Create placeholder dependency_graph.json
            - "list-only": Just log missing workflows
            - "interactive": Ask user what to do

    Returns:
        Dict with statistics: {"total": int, "successful": int, "not_found": int, "errors": int,
        "failed_downloads": int, "written_folders": [folders whose dependency_graph.json this run wrote]}
        A workflow AWS says does not exist counts as not_found; any other failure to read it counts as an error.
    """
    # Build list of output paths (primary + secondary if configured)
    output_paths = [scripts_path]
    if hasattr(config, 'SECONDARY_SCRIPTS_PATH') and config.SECONDARY_SCRIPTS_PATH:
        output_paths.append(config.SECONDARY_SCRIPTS_PATH)

    # Include environment in the base path: scripts/env/
    env_scripts_paths = []
    for base_path in output_paths:
        env_path = os.path.join(base_path, env)
        if not os.path.exists(env_path):
            os.makedirs(env_path, exist_ok=True)
            logger.info(f"Created scripts directory: {env_path}")
        env_scripts_paths.append(env_path)

    # Use the primary path for discovering existing workflows
    env_scripts_path = env_scripts_paths[0]

    if target_workflow:
        workflow_folders = [target_workflow]
    elif workflow_list:
        workflow_folders = workflow_list
    else:
        workflow_folders = [f for f in os.listdir(env_scripts_path)
                           if os.path.isdir(os.path.join(env_scripts_path, f))]

    total_workflows = len(workflow_folders)
    successful = 0
    not_found = 0
    errors = 0
    failed_downloads = 0

    not_found_workflows = []
    error_workflows = []
    written_folders = []  # this run's dependency graphs, for create_master_dag

    # Create progress bar for workflows (only in normal mode)
    if config.show_progress():
        workflow_iterator = tqdm(workflow_folders, desc=f"Processing {env.upper()} workflows", unit="workflow", leave=True)
    else:
        workflow_iterator = workflow_folders

    for folder in workflow_iterator:
        # Skip standalone job folders (they don't have workflows in AWS)
        if "standalone" in folder.lower() or folder.startswith("stand "):
            logger.info(f"Skipping standalone jobs folder: '{folder}'")
            continue

        # Create folder paths for all output locations
        folder_paths = [os.path.join(env_path, folder) for env_path in env_scripts_paths]
        workflow_name = folder

        logger.info(f"Processing workflow: {workflow_name}")

        try:
            metadata = get_workflow_details(workflow_name, session, region)
        except GlueAccessError:
            # Not a finding about the workflow (expired login, wrong region, throttling): no placeholder
            errors += 1
            error_workflows.append(workflow_name)
            continue

        if metadata is None:
            not_found += 1
            not_found_workflows.append(workflow_name)
            continue

        # Write job scripts to local files and extract table lineage
        if metadata.get("jobs"):
            logger.info(f"Writing job scripts and extracting table lineage...")
            written_count = 0
            failed_count = 0

            # Progress bar for jobs (only in normal mode)
            if config.show_progress():
                job_iterator = tqdm(metadata["jobs"], desc=f"  Jobs for {workflow_name[:40]}", unit="job", leave=False)
            else:
                job_iterator = metadata["jobs"]

            for job in job_iterator:
                job_name = job["name"]
                # Write to all output paths
                downloaded = [dl_job_script(job_name, folder_path, session, region) for folder_path in folder_paths]
                written_count += downloaded.count(True)
                failed_count += downloaded.count(False)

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

            if written_count > 0:
                logger.info(f"  Written {written_count} job script(s)")
            if failed_count > 0:
                logger.error(f"  {failed_count} job script download(s) failed for {workflow_name}")
                failed_downloads += failed_count

        # Write trigger definitions to local files
        if metadata.get("triggers"):
            logger.info(f"Writing trigger definitions...")
            written_count = 0
            failed_count = 0

            # Progress bar for triggers (only in normal mode)
            if config.show_progress():
                trigger_iterator = tqdm(metadata["triggers"], desc=f"  Triggers for {workflow_name[:40]}", unit="trigger", leave=False)
            else:
                trigger_iterator = metadata["triggers"]

            for trigger in trigger_iterator:
                trigger_name = trigger["name"]
                # Write to all output paths
                for folder_path in folder_paths:
                    if save_trigger_definition(trigger_name, folder_path, session, region):
                        written_count += 1
                    else:
                        failed_count += 1

            if written_count > 0:
                logger.info(f"  Written {written_count} trigger definition(s)")
            if failed_count > 0:
                logger.error(f"  {failed_count} trigger definition download(s) failed for {workflow_name}")
                failed_downloads += failed_count

        # Write crawler definitions to local files
        if metadata.get("crawlers"):
            logger.info(f"Writing crawler definitions...")
            written_count = 0
            failed_count = 0

            # Progress bar for crawlers (only in normal mode)
            if config.show_progress():
                crawler_iterator = tqdm(metadata["crawlers"], desc=f"  Crawlers for {workflow_name[:40]}", unit="crawler", leave=False)
            else:
                crawler_iterator = metadata["crawlers"]

            for crawler in crawler_iterator:
                crawler_name = crawler["name"]
                # Write to all output paths
                for folder_path in folder_paths:
                    if save_crawler_definition(crawler_name, folder_path, session, region):
                        written_count += 1
                    else:
                        failed_count += 1

            if written_count > 0:
                logger.info(f"  Written {written_count} crawler definition(s)")
            if failed_count > 0:
                logger.error(f"  {failed_count} crawler definition download(s) failed for {workflow_name}")
                failed_downloads += failed_count

        # Write dependency_graph.json to all output paths; the workflow counts once, as written or as an error
        write_failed = False
        for folder_path in folder_paths:
            output_file = os.path.join(folder_path, "dependency_graph.json")

            try:
                with open(output_file, "w") as f:
                    json.dump(metadata, f, indent=2)

                logger.info(f"Written dependency graph to: {output_file}")

            except Exception as e:
                logger.error(f"Failed to write file for '{workflow_name}' to {output_file}: {e}")
                write_failed = True
        if write_failed:
            errors += 1
        else:
            successful += 1
            written_folders.append(folder)

    logger.warning("\n" + "="*60)
    logger.warning(f"Processing Complete!")
    logger.warning(f"Total workflow folders: {total_workflows}")
    logger.warning(f"Successfully processed: {successful}")
    logger.warning(f"Not found in AWS: {not_found}")
    logger.warning(f"Errors: {errors}")
    logger.warning(f"Failed downloads: {failed_downloads}")
    logger.warning("="*60)

    if error_workflows:
        logger.error(f"\nWorkflows that could not be read from AWS Glue (an error, not 'not found'; see above):")
        for wf in error_workflows:
            logger.error(f"  - {wf}")

    if not_found_workflows:
        logger.warning(f"\nWorkflows not found in AWS Glue:")
        for wf in not_found_workflows:
            logger.warning(f"  - {wf}")

        # Determine action based on parameter
        if missing_workflow_action == "interactive":
            user_input = input("\nWhat should I do with workflows not found in AWS? (skip/create-placeholder/list-only): ").strip().lower()
        else:
            user_input = missing_workflow_action
            logger.info(f"Missing workflow action: {user_input}")

        if user_input == "create-placeholder":
            for wf in not_found_workflows:
                # Create placeholder in all output paths
                for env_path in env_scripts_paths:
                    folder_path = os.path.join(env_path, wf)
                    if not os.path.exists(folder_path):
                        os.makedirs(folder_path, exist_ok=True)

                    output_file = os.path.join(folder_path, "dependency_graph.json")

                    placeholder = {
                        "workflow_name": wf,
                        "error": "Workflow not found in AWS Glue",
                        "note": "This workflow folder exists locally but was not found in AWS. It may have been deleted, renamed, or not yet deployed.",
                        "state": "UNKNOWN",
                        "created": None,
                        "last_modified": None,
                        "triggers": [],
                        "jobs": [],
                        "crawlers": [],
                        "dependencies": [],
                        "description": ""
                    }

                    with open(output_file, "w") as f:
                        json.dump(placeholder, f, indent=2)

                    logger.info(f"Created placeholder for: {wf} at {output_file}")
                written_folders.append(wf)

        elif user_input == "list-only":
            logger.info("No action taken. Only listed missing workflows.")

        else:
            logger.info("Skipped missing workflows.")

    # Return statistics
    return {
        "total": total_workflows,
        "successful": successful,
        "not_found": not_found,
        "errors": errors,
        "failed_downloads": failed_downloads,
        "written_folders": written_folders,
    }
