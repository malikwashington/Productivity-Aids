"""
Aggregate every per-workflow dependency graph into one environment-level master DAG.
"""
import json
import logging
import os
from . import config

logger = logging.getLogger("glue_docs")


def create_master_dag(env: str, scripts_path: str = "./scripts/", folders=None) -> bool:
    """
    Create a master DAG file that consolidates all workflows for an environment

    Args:
        env: Environment name (dev, uat, prod)
        scripts_path: Base scripts directory
        folders: workflow folders to aggregate, normally the ones this run wrote. None = every folder
            under <scripts_path>/<env>, which also picks up folders left by earlier runs.

    Returns:
        True if successful, False otherwise
    """
    try:
        # Build list of output paths (primary + secondary if configured)
        output_paths = [scripts_path]
        if hasattr(config, 'SECONDARY_SCRIPTS_PATH') and config.SECONDARY_SCRIPTS_PATH:
            output_paths.append(config.SECONDARY_SCRIPTS_PATH)

        # Use the primary path for reading workflow data
        env_scripts_path = os.path.join(scripts_path, env)

        if not os.path.exists(env_scripts_path):
            logger.warning(f"No directory found for environment: {env}")
            return False

        # Collect all workflow dependency graphs
        workflows = []
        all_jobs = []
        all_triggers = []
        all_crawlers = []
        workflow_names = []
        standalone_job_count = 0

        for folder in (os.listdir(env_scripts_path) if folders is None else list(dict.fromkeys(folders))):
            folder_path = os.path.join(env_scripts_path, folder)

            if not os.path.isdir(folder_path):
                continue

            dep_graph_file = os.path.join(folder_path, "dependency_graph.json")

            if os.path.exists(dep_graph_file):
                try:
                    with open(dep_graph_file, "r") as f:
                        workflow_data = json.load(f)

                    # Standalone jobs belong to no workflow. Label them with the
                    # folder name so the label always points at a real directory,
                    # and keep them out of the workflow-level lists below.
                    is_standalone = workflow_data.get("is_standalone", False)
                    workflow_label = workflow_data.get("workflow_name", folder)

                    if is_standalone:
                        standalone_job_count += len(workflow_data.get("jobs", []))
                    else:
                        workflow_names.append(workflow_data.get("workflow_name", folder))
                        workflows.append({
                            "name": workflow_data.get("workflow_name", folder),
                            "state": workflow_data.get("state", "UNKNOWN"),
                            "description": workflow_data.get("description", ""),
                            "job_count": len(workflow_data.get("jobs", [])),
                            "trigger_count": len(workflow_data.get("triggers", [])),
                            "crawler_count": len(workflow_data.get("crawlers", [])),
                            "created": workflow_data.get("created"),
                            "last_modified": workflow_data.get("last_modified")
                        })

                    # Aggregate jobs, triggers, crawlers
                    for job in workflow_data.get("jobs", []):
                        job_entry = {
                            "name": job.get("name"),
                            "workflow": workflow_label,
                            "last_state": job.get("last_state", "N/A"),
                            "source_tables": job.get("source_tables", []),
                            "target_tables": job.get("target_tables", []),
                            "procedures_called": job.get("procedures_called", []),
                            "refreshed_views": job.get("refreshed_views", []),
                            "argument_tables": job.get("argument_tables", []),
                            "has_unresolved_writes": job.get("has_unresolved_writes", False),
                            "job_type": job.get("job_type", "unknown")
                        }
                        # Add optional fields if present
                        if "job_classification" in job:
                            job_entry["job_classification"] = job["job_classification"]
                        if "lineage_note" in job:
                            job_entry["lineage_note"] = job["lineage_note"]
                        if "last_run_info" in job:
                            job_entry["last_run_info"] = job["last_run_info"]

                        all_jobs.append(job_entry)

                    for trigger in workflow_data.get("triggers", []):
                        all_triggers.append({
                            "name": trigger.get("name"),
                            "workflow": workflow_label,
                            "type": trigger.get("type"),
                            "state": trigger.get("state")
                        })

                    for crawler in workflow_data.get("crawlers", []):
                        all_crawlers.append({
                            "name": crawler.get("name"),
                            "workflow": workflow_label,
                            "state": crawler.get("state")
                        })

                except Exception as e:
                    logger.warning(f"Could not read dependency graph for {folder}: {e}")
                    continue

        # Collect all unique source and target tables across all jobs
        all_source_tables = set()
        all_target_tables = set()
        all_procedures = set()
        all_refreshed_views = set()
        jobs_with_lineage = 0
        jobs_with_unresolved_writes = 0

        # Count jobs by type
        job_type_counts = {}
        jobs_by_type = {}

        for job in all_jobs:
            sources = job.get("source_tables", [])
            targets = job.get("target_tables", [])
            procedures = job.get("procedures_called", [])
            views = job.get("refreshed_views", [])
            if sources or targets or procedures or views:
                jobs_with_lineage += 1
            if job.get("has_unresolved_writes"):
                jobs_with_unresolved_writes += 1
            all_source_tables.update(sources)
            all_target_tables.update(targets)
            all_procedures.update(procedures)
            all_refreshed_views.update(views)

            # Count by job type
            job_type = job.get("job_type", "unknown")
            job_type_counts[job_type] = job_type_counts.get(job_type, 0) + 1
            if job_type not in jobs_by_type:
                jobs_by_type[job_type] = []
            jobs_by_type[job_type].append(job["name"])

        # Build table lineage summary: which jobs read/write each table
        table_lineage = {}

        # Map tables to jobs that read them (sources)
        for job in all_jobs:
            for src_table in job.get("source_tables", []):
                if src_table not in table_lineage:
                    table_lineage[src_table] = {"read_by": [], "written_by": []}
                table_lineage[src_table]["read_by"].append({
                    "job": job["name"],
                    "workflow": job["workflow"]
                })

        # Map tables to jobs that write them (targets)
        for job in all_jobs:
            for tgt_table in job.get("target_tables", []):
                if tgt_table not in table_lineage:
                    table_lineage[tgt_table] = {"read_by": [], "written_by": []}
                table_lineage[tgt_table]["written_by"].append({
                    "job": job["name"],
                    "workflow": job["workflow"]
                })

        # Procedures and refreshed views get their own maps. They are not tables,
        # so they stay out of table_lineage; consumers that can read procedure
        # bodies (outside this tool's AWS-only scope) resolve them from here.
        procedure_lineage = {}
        view_lineage = {}
        for job in all_jobs:
            ref = {"job": job["name"], "workflow": job["workflow"]}
            for proc in job.get("procedures_called", []):
                procedure_lineage.setdefault(proc, {"called_by": []})["called_by"].append(ref)
            for view in job.get("refreshed_views", []):
                view_lineage.setdefault(view, {"refreshed_by": []})["refreshed_by"].append(ref)

        # Create master DAG
        master_dag = {
            "environment": env.upper(),
            "generated_at": None,  # Will be set below
            "summary": {
                "total_workflows": len(workflows),
                "total_jobs": len(all_jobs),
                "standalone_jobs": standalone_job_count,
                "total_triggers": len(all_triggers),
                "total_crawlers": len(all_crawlers),
                "jobs_with_table_lineage": jobs_with_lineage,
                "unique_source_tables": len(all_source_tables),
                "unique_target_tables": len(all_target_tables),
                "total_unique_tables": len(set(all_source_tables) | set(all_target_tables)),
                "unique_procedures_called": len(all_procedures),
                "unique_refreshed_views": len(all_refreshed_views),
                "jobs_with_unresolved_writes": jobs_with_unresolved_writes,
                "job_type_counts": job_type_counts,
                "lineage_coverage_percent": round(100 * jobs_with_lineage / len(all_jobs), 1) if all_jobs else 0
            },
            "workflows": workflows,
            "all_jobs": sorted(all_jobs, key=lambda x: x["name"]),
            "all_triggers": sorted(all_triggers, key=lambda x: x["name"]),
            "all_crawlers": sorted(all_crawlers, key=lambda x: x["name"]),
            "workflow_list": sorted(workflow_names),
            "table_lineage": {k: table_lineage[k] for k in sorted(table_lineage.keys())},
            "procedure_lineage": {k: procedure_lineage[k] for k in sorted(procedure_lineage)},
            "view_lineage": {k: view_lineage[k] for k in sorted(view_lineage)},
            "jobs_by_type": {k: sorted(v) for k, v in jobs_by_type.items()}
        }

        # Set timestamp
        from datetime import datetime
        master_dag["generated_at"] = datetime.now().isoformat()

        # Write master DAG file to all output paths
        for base_path in output_paths:
            env_path = os.path.join(base_path, env)
            # Ensure the environment directory exists (in case secondary path doesn't have it yet)
            if not os.path.exists(env_path):
                os.makedirs(env_path, exist_ok=True)

            master_dag_file = os.path.join(env_path, "master_dependency_graph.json")

            with open(master_dag_file, "w") as f:
                json.dump(master_dag, f, indent=2)

            logger.warning(f"Created master DAG for {env.upper()}: {master_dag_file}")

        # Log statistics once (not per path)
        logger.warning(f"  Total workflows: {len(workflows)}")
        logger.warning(f"  Total jobs: {len(all_jobs)}")
        logger.warning(f"  Standalone jobs: {standalone_job_count}")
        logger.warning(f"  Total triggers: {len(all_triggers)}")
        logger.warning(f"  Total crawlers: {len(all_crawlers)}")
        logger.warning(f"  Jobs with table lineage: {jobs_with_lineage}")
        logger.warning(f"  Lineage coverage: {round(100 * jobs_with_lineage / len(all_jobs), 1) if all_jobs else 0}%")
        logger.warning(f"  Unique source tables: {len(all_source_tables)}")
        logger.warning(f"  Unique target tables: {len(all_target_tables)}")
        logger.warning(f"  Total unique tables: {len(set(all_source_tables) | set(all_target_tables))}")
        logger.warning(f"  Unique procedures called: {len(all_procedures)}")
        logger.warning(f"  Unique materialized views refreshed: {len(all_refreshed_views)}")
        logger.warning(f"  Jobs with unresolved writes (via procedures): {jobs_with_unresolved_writes}")
        logger.warning(f"  Job type breakdown:")
        for job_type, count in sorted(job_type_counts.items(), key=lambda x: x[1], reverse=True):
            logger.warning(f"    - {job_type}: {count}")

        return True

    except Exception as e:
        logger.error(f"Error creating master DAG for {env}: {e}")
        return False
