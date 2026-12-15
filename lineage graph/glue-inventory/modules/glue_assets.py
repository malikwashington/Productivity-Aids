"""
Fetch and persist individual Glue assets: job scripts, triggers, crawlers,
and workflow metadata.
"""
import json
import logging
import os
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from botocore.exceptions import ClientError

logger = logging.getLogger("glue_docs")


class GlueAccessError(RuntimeError):
    """AWS could not be asked (expired login, no permission, wrong region, throttling): not the same as "not found"."""


def save_trigger_definition(trigger_name: str, local_path: str, session, region: str = "us-east-1") -> bool:
    """
    Fetch trigger definition from AWS Glue and save as JSON file
    Returns True if saved, False on any error (an existing file is overwritten)
    """
    try:
        glue_client = session.client("glue", region_name=region)

        file_path = os.path.join(local_path, f"trigger_{trigger_name}.json")

        # Overwrite if exists
        if os.path.exists(file_path):
            logger.info(f'  trigger_{trigger_name}.json exists, overwriting')

        trigger_info = glue_client.get_trigger(Name=trigger_name)
        trigger_def = trigger_info.get("Trigger", {})

        if not trigger_def:
            logger.error(f'Trigger "{trigger_name}" not found')
            return False

        if not os.path.exists(local_path):
            os.makedirs(local_path, exist_ok=True)

        # Convert datetime objects for JSON serialization
        from datetime import datetime
        def json_serial(obj):
            if isinstance(obj, datetime):
                return obj.isoformat()
            raise TypeError(f"Type {type(obj)} not serializable")

        with open(file_path, "w") as f:
            json.dump(trigger_def, f, indent=2, default=json_serial)

        logger.info(f'  Written trigger_{trigger_name}.json to {file_path}')
        return True

    except ClientError as e:
        logger.error(f"  AWS Error downloading trigger {trigger_name}: {e}")
        return False
    except Exception as e:
        logger.error(f"  Unexpected error downloading trigger {trigger_name}: {e}")
        return False


def save_crawler_definition(crawler_name: str, local_path: str, session, region: str = "us-east-1") -> bool:
    """
    Fetch crawler definition from AWS Glue and save as JSON file
    Returns True if saved, False on any error (an existing file is overwritten)
    """
    try:
        glue_client = session.client("glue", region_name=region)

        file_path = os.path.join(local_path, f"crawler_{crawler_name}.json")

        # Overwrite if exists
        if os.path.exists(file_path):
            logger.info(f'  crawler_{crawler_name}.json exists, overwriting')

        crawler_info = glue_client.get_crawler(Name=crawler_name)
        crawler_def = crawler_info.get("Crawler", {})

        if not crawler_def:
            logger.error(f'Crawler "{crawler_name}" not found')
            return False

        if not os.path.exists(local_path):
            os.makedirs(local_path, exist_ok=True)

        # Convert datetime objects for JSON serialization
        from datetime import datetime
        def json_serial(obj):
            if isinstance(obj, datetime):
                return obj.isoformat()
            raise TypeError(f"Type {type(obj)} not serializable")

        with open(file_path, "w") as f:
            json.dump(crawler_def, f, indent=2, default=json_serial)

        logger.info(f'  Written crawler_{crawler_name}.json to {file_path}')
        return True

    except ClientError as e:
        logger.error(f"  AWS Error downloading crawler {crawler_name}: {e}")
        return False
    except Exception as e:
        logger.error(f"  Unexpected error downloading crawler {crawler_name}: {e}")
        return False


def dl_job_script(job_name: str, local_path: str, session, region: str = "us-east-1") -> bool:
    """
    Download a glue job script to local directory
    Returns True if downloaded, False on any error (an existing file is overwritten)
    """
    try:
        glue_client = session.client("glue", region_name=region)
        job_info = glue_client.get_job(JobName=job_name)
        job_def = job_info.get("Job", {})

        if not job_def:
            logger.error(f'Job "{job_name}" not found')
            return False

        script_location = job_def["Command"].get("ScriptLocation")

        if not script_location:
            logger.error(f'No script location for {job_name}')
            return False

        s3_uri = urlparse(script_location)
        bucket_name = s3_uri.netloc
        s3_key = s3_uri.path.lstrip("/")

        if not os.path.exists(local_path):
            os.makedirs(local_path, exist_ok=True)

        file_path = os.path.join(local_path, job_name + ".py")

        # Overwrite if exists
        if os.path.exists(file_path):
            logger.info(f'  {job_name}.py exists, overwriting')

        s3_client = session.client("s3", region_name=region)
        response = s3_client.get_object(Bucket=bucket_name, Key=s3_key)
        script_text = response['Body'].read().decode('utf-8')

        with open(file_path, "w", encoding='utf-8', newline='') as f:
            f.write(script_text)

        logger.info(f'  Written {job_name}.py to {file_path}')
        return True

    except ClientError as e:
        logger.error(f"  AWS Error downloading {job_name}: {e}")
        return False
    except Exception as e:
        logger.error(f"  Unexpected error downloading {job_name}: {e}")
        return False


def get_workflow_details(workflow_name: str, session, region: str = "us-east-1") -> Optional[Dict[str, Any]]:
    """
    Fetch full workflow metadata from AWS Glue including triggers, jobs, crawlers, and dependencies.
    Returns None only when AWS says the workflow does not exist; raises GlueAccessError for any other failure.
    """
    try:
        glue_client = session.client("glue", region_name=region)

        workflow_info = glue_client.get_workflow(Name=workflow_name, IncludeGraph=True)
        workflow = workflow_info.get("Workflow", {})

        workflow_graph = workflow.get("Graph", {})
        nodes = workflow_graph.get("Nodes", []) if workflow_graph else []
        edges = workflow_graph.get("Edges", []) if workflow_graph else []

        logger.info(f"Found {len(nodes)} nodes and {len(edges)} edges in workflow graph")

        triggers = []
        jobs = []
        crawlers = []

        # Also check LastRun graph for job run details
        last_run_graph = workflow.get("LastRun", {}).get("Graph", {})
        last_run_nodes = last_run_graph.get("Nodes", [])

        # Create a lookup for job run states from LastRun
        job_run_states = {}
        for lr_node in last_run_nodes:
            if lr_node.get("Type") == "JOB" and "JobDetails" in lr_node:
                job_details = lr_node.get("JobDetails", {})
                job_runs = job_details.get("JobRuns", [])
                if job_runs:
                    job_run = job_runs[0]
                    job_run_states[lr_node["Name"]] = job_run.get("JobRunState", "UNKNOWN")

        for node in nodes:
            if "TriggerDetails" in node:
                trigger = node["TriggerDetails"]["Trigger"]
                trigger_info = {
                    "name": trigger.get("Name"),
                    "type": trigger.get("Type"),
                    "state": trigger.get("State"),
                    "description": trigger.get("Description"),
                    "schedule": trigger.get("Schedule"),
                    "predicate": trigger.get("Predicate"),
                    "event_batching_condition": trigger.get("EventBatchingCondition")
                }

                # Extract job names from trigger actions
                if "Actions" in trigger:
                    trigger_info["actions"] = []
                    for action in trigger["Actions"]:
                        trigger_info["actions"].append({
                            "job_name": action.get("JobName"),
                            "arguments": action.get("Arguments", {})
                        })

                triggers.append(trigger_info)

            if node.get("Type") == "JOB":
                job_name = node.get("Name")
                jobs.append({
                    "name": job_name,
                    "last_state": job_run_states.get(job_name, "N/A")
                })

            if "CrawlerDetails" in node:
                crawls = node["CrawlerDetails"]["Crawls"]
                if crawls:
                    crawl = crawls[0]
                    crawlers.append({
                        "name": crawl.get("CrawlerName"),
                        "state": crawl.get("State")
                    })

        dependencies = []
        for edge in edges:
            dependencies.append({
                "source": edge.get("SourceId"),
                "destination": edge.get("DestinationId")
            })

        return {
            "workflow_name": workflow_name,
            "state": workflow.get("LastRun", {}).get("Status") if workflow.get("LastRun") else "N/A",
            "created": workflow.get("CreatedOn").isoformat() if workflow.get("CreatedOn") else None,
            "last_modified": workflow.get("LastModifiedOn").isoformat() if workflow.get("LastModifiedOn") else None,
            "triggers": triggers,
            "jobs": jobs,
            "crawlers": crawlers,
            "dependencies": dependencies,
            "description": workflow.get("Description", "")
        }

    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code", "")
        if error_code == "EntityNotFoundException":
            logger.warning(f"Workflow '{workflow_name}' not found in AWS Glue")
            return None
        else:
            logger.error(f"AWS Error fetching workflow '{workflow_name}': {e}")
            raise GlueAccessError(f"{workflow_name}: {e}") from e

    except Exception as e:
        logger.error(f"Unexpected error fetching workflow '{workflow_name}': {e}")
        raise GlueAccessError(f"{workflow_name}: {e}") from e
