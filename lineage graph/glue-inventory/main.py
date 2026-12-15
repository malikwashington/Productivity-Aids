"""
AWS Glue inventory: download workflows, job scripts, triggers and crawlers per environment and
derive table lineage (static script analysis + last-run arguments + job classification).

Answers: "what does this Glue workflow / job do, which tables does it read and write, and what runs it?"

Setup:
    pip install -r requirements.txt
    copy env.example to .env and set PROFILE_DEV / PROFILE_UAT / PROFILE_PROD (one AWS profile per account),
    optionally AWS_REGION and SECONDARY_SCRIPTS_PATH
    copy workflows.example.csv to workflows.csv: column A = workflow names, column E = standalone job names
    (header of column E = folder name for standalone jobs). Names containing the source env (e.g. "prod")
    are rewritten for each environment processed.

Outputs (under --out, default ./scripts/ in the current directory):
    <env>/<workflow>/<job>.py, trigger_*.json, crawler_*.json, dependency_graph.json
    <env>/master_dependency_graph.json   all jobs, table_lineage (read_by / written_by), procedure and view lineage

Next steps:
    python view_table_lineage.py <env> [<out>]                     text report: producers, consumers, source / sink tables
    python glue_to_lineage.py --dag <out>/<env>/master_dependency_graph.json --out <lineage input folder>
        -> nodes.csv / edges.csv for "../build_lineage.py"
"""
import logging
import os
import sys

import boto3

from modules import (
    ENV,
    ENV_PROFILES,
    PROFILE,
    PROFILE_DEV,
    PROFILE_PROD,
    PROFILE_UAT,
    USERNAME,
    classify_job_type,
    create_master_dag,
    dl_job_script,
    extract_table_lineage,
    get_complete_job_lineage,
    get_runtime_table_lineage,
    get_workflow_details,
    process_standalone_jobs,
    process_workflows,
    read_workflows_from_csv,
    save_crawler_definition,
    save_trigger_definition,
    set_verbosity,
)

from modules.config import REGION

logger = logging.getLogger("glue_docs")

# Run logs are written here; created on demand
LOG_DIR = "logs"


def env_status(stats) -> str:
    """Summary status of one processed environment."""
    if stats['errors'] > 0 or stats.get('failed_downloads', 0) > 0:
        return "COMPLETED WITH ERRORS"
    if stats['not_found'] > 0:
        return "COMPLETED (some not found)"
    if stats['successful'] > 0:
        return "SUCCESS"
    return "NO WORKFLOWS PROCESSED"


def exit_code(env_stats) -> int:
    """1 when any processed environment had errors or failed downloads, else 0."""
    return int(any(not isinstance(s.get("status"), str) and env_status(s) == "COMPLETED WITH ERRORS"
                   for s in env_stats.values()))


if __name__ == "__main__":
    import sys
    import argparse

    # Parse command line arguments
    parser = argparse.ArgumentParser(
        description='Download and document AWS Glue workflows across environments',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Process all workflows in all environments (default: skip missing)
  python main.py

  # Process only UAT environment
  python main.py --env uat
  python main.py -e uat

  # Process only DEV and PROD environments
  python main.py --env dev --env prod

  # Process single workflow in UAT
  python main.py --workflow workflow-name-uat --env uat
  python main.py -w workflow-name-uat -e uat

  # Process all workflows with interactive prompt for missing workflows
  python main.py -i

  # Process only prod environment, create placeholders for missing ones
  python main.py -e prod -cp

  # Process UAT with list-only for missing workflows
  python main.py -e uat -lo

  # Verbose mode (show all details)
  python main.py -v

  # Quiet mode (only errors)
  python main.py -q

  # Normal mode (summaries + errors, default)
  python main.py
        """
    )

    parser.add_argument('-w', '--workflow', type=str, default=None,
                        help='Specific workflow name to process (optional)')
    parser.add_argument('-e', '--env', '--environment', type=str, action='append', dest='environments',
                        help='Specific environment(s): dev, uat, or prod (can specify multiple times)')
    parser.add_argument('--input', default='./workflows.csv',
                        help='CSV listing workflows (column A) and standalone jobs (column E)')
    parser.add_argument('--out', default='./scripts/', help='Output folder (default: ./scripts/)')

    # Verbosity control
    verbosity_group = parser.add_mutually_exclusive_group()
    verbosity_group.add_argument('-v', '--verbose', action='store_true',
                                help='Verbose mode: show all processing details (old default behavior)')
    verbosity_group.add_argument('-q', '--quiet', action='store_true',
                                help='Quiet mode: only show errors')

    # Mutually exclusive group for missing workflow handling
    missing_group = parser.add_mutually_exclusive_group()
    missing_group.add_argument('-i', '--interactive', action='store_true',
                              help='Interactive mode: prompt for action on missing workflows')
    missing_group.add_argument('-cp', '--create-placeholder', action='store_true',
                              help='Automatically create placeholders for missing workflows')
    missing_group.add_argument('-lo', '--list-only', action='store_true',
                              help='List missing workflows but take no action')

    args = parser.parse_args()

    # Configure logging based on verbosity level
    if args.verbose:
        # Verbose: show everything (INFO level to console, DEBUG to file)
        console_level = logging.INFO
        log_format = "%(asctime)s [%(levelname)s] %(message)s"
    elif args.quiet:
        # Quiet: only errors
        console_level = logging.ERROR
        log_format = "%(asctime)s [%(levelname)s] %(message)s"
    else:
        # Normal: summaries + errors (WARNING level includes ERROR)
        console_level = logging.WARNING
        log_format = "%(asctime)s [%(levelname)s] %(message)s"

    # Name the log after the environment(s) being processed, so parallel runs
    # (one process per environment) don't interleave into a single file.
    if args.environments:
        log_suffix = "-".join(sorted(set(e.lower() for e in args.environments)))
    else:
        log_suffix = "all"

    # Set up handlers
    os.makedirs(LOG_DIR, exist_ok=True)
    logging.basicConfig(
        level=logging.DEBUG,  # File always gets everything
        format=log_format,
        handlers=[
            logging.FileHandler(
                os.path.join(LOG_DIR, f"workflow_analysis_{log_suffix}.log"),
                encoding='utf-8',
            ),
        ]
    )

    # Add console handler with appropriate level
    console_handler = logging.StreamHandler()
    console_handler.setLevel(console_level)
    console_handler.setFormatter(logging.Formatter(log_format))
    logger.addHandler(console_handler)
    logger.setLevel(logging.DEBUG)

    # Set module-level verbosity mode for progress bars
    # No 'global' needed here since we're already at module level in __main__
    if args.verbose:
        set_verbosity('verbose')
    elif args.quiet:
        set_verbosity('quiet')
    else:
        set_verbosity('normal')

    # Determine missing workflow action
    if args.interactive:
        missing_action = "interactive"
    elif args.create_placeholder:
        missing_action = "create-placeholder"
    elif args.list_only:
        missing_action = "list-only"
    else:
        missing_action = "skip"

    logger.info("Starting workflow dependency graph generation...")
    logger.info(f"Missing workflow action: {missing_action}")

    target_workflow = args.workflow

    # Determine which environments to process
    if args.environments:
        # Validate environments
        invalid_envs = [e for e in args.environments if e not in ENV]
        if invalid_envs:
            logger.error(f"Invalid environment(s): {', '.join(invalid_envs)}")
            logger.error(f"Valid environments are: {', '.join(ENV)}")
            sys.exit(1)
        environments_to_process = args.environments
    else:
        # If single workflow specified without environment, default to 'uat'
        if target_workflow:
            environments_to_process = ['uat']
        else:
            # Default: process all environments
            environments_to_process = ENV

    logger.info(f"Environments to process: {', '.join(environments_to_process)}")

    # Track statistics per environment
    env_stats = {}

    if target_workflow:
        # Single workflow mode
        env = environments_to_process[0]  # Use first (or only) environment specified
        profile = ENV_PROFILES.get(env)

        if not profile:
            logger.error(f"No AWS profile configured for environment: {env}")
            logger.error(f"Please set PROFILE_{env.upper()} in your .env file")
            sys.exit(1)

        session = boto3.Session(profile_name=profile)
        logger.info(f"Running on single workflow: {target_workflow} in environment: {env}")
        logger.info(f"AWS Profile: {profile}")
        stats = process_workflows(session, env=env, scripts_path=args.out, region=REGION, target_workflow=target_workflow, missing_workflow_action=missing_action)
        env_stats[env] = stats
    else:
        # Process multiple environments

        for env in environments_to_process:
            logger.warning("\n" + "="*60)
            logger.warning(f"PROCESSING ENVIRONMENT: {env.upper()}")
            logger.warning("="*60)

            # Get the AWS profile for this environment
            profile = ENV_PROFILES.get(env)
            if not profile:
                logger.warning(f"No AWS profile configured for environment: {env}")
                logger.warning(f"Set PROFILE_{env.upper()} in .env to process this environment")
                logger.warning(f"Skipping environment: {env}")
                env_stats[env] = {"status": "skipped", "reason": "No profile configured"}
                continue

            # Create a new session for this environment's AWS account
            session = boto3.Session(profile_name=profile)
            logger.info(f"AWS Profile: {profile}")

            # Read workflows and standalone jobs from CSV for this environment
            workflows, standalone_jobs, standalone_folder = read_workflows_from_csv(args.input, env=env)

            # Process standalone jobs first
            standalone_count = 0
            standalone_result = {"failed_downloads": 0, "written": False}
            if standalone_jobs:
                logger.info("\n" + "-"*60)
                logger.info(f"Processing Standalone Jobs for {env}")
                logger.info("-"*60)
                standalone_result = process_standalone_jobs(session, standalone_jobs, standalone_folder, env=env, scripts_path=args.out, region=REGION)
                standalone_count = len(standalone_jobs)

            # Process workflows from CSV
            if workflows:
                logger.info("\n" + "-"*60)
                logger.info(f"Processing Workflows for {env}")
                logger.info("-"*60)
                stats = process_workflows(session, env=env, scripts_path=args.out, region=REGION, workflow_list=workflows, missing_workflow_action=missing_action)
                stats["standalone_jobs"] = standalone_count
                env_stats[env] = stats
            else:
                env_stats[env] = {
                    "total": 0,
                    "successful": 0,
                    "not_found": 0,
                    "errors": 0,
                    "failed_downloads": 0,
                    "written_folders": [],
                    "standalone_jobs": standalone_count
                }
            env_stats[env]["failed_downloads"] = env_stats[env].get("failed_downloads", 0) + standalone_result["failed_downloads"]
            if standalone_jobs and not standalone_result["written"]:
                env_stats[env]["errors"] += 1

            # Create master DAG for this environment
            logger.info("\n" + "-"*60)
            logger.info(f"Creating Master DAG for {env}")
            logger.info("-"*60)
            # Only what this run wrote: folders from earlier runs or dropped from the CSV stay out
            this_run = env_stats[env]["written_folders"] + ([standalone_folder] if standalone_result["written"] else [])
            create_master_dag(env, scripts_path=args.out, folders=this_run)

    # Print final summary
    print("\n")
    print("="*70)
    print("FINAL SUMMARY - WORKFLOW PROCESSING STATUS")
    print("="*70)

    for env in ENV:
        if env not in env_stats:
            continue

        stats = env_stats[env]
        print(f"\n{env.upper()} Environment:")
        print("-" * 40)

        if isinstance(stats.get("status"), str):
            # Environment was skipped
            print(f"  Status: {stats['status'].upper()}")
            print(f"  Reason: {stats.get('reason', 'Unknown')}")
        else:
            # Normal processing
            print(f"  Total Workflows:      {stats['total']}")
            print(f"  Successfully Written: {stats['successful']}")
            print(f"  Not Found in AWS:     {stats['not_found']}")
            print(f"  Errors:               {stats['errors']}")
            print(f"  Failed downloads:     {stats.get('failed_downloads', 0)}")
            if "standalone_jobs" in stats:
                print(f"  Standalone Jobs:      {stats['standalone_jobs']}")

            print(f"  Status: {env_status(stats)}")

    print("\n" + "="*70)
    print("DONE")
    print("="*70)
    sys.exit(exit_code(env_stats))
