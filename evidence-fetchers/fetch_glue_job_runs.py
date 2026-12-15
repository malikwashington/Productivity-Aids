#!/usr/bin/env python3
"""
Fetch Glue job run history and CloudWatch logs directly from AWS Glue API.

Returns the runs UP TO AND INCLUDING THE LAST SUCCESSFUL RUN - not a calendar
day. The question an investigator actually has is "when did this job last work,
and what has happened since", and for a job sitting at STOPPED or FAILED that
window is the whole failure sequence.

Usage:
    python fetch_glue_job_runs.py <job-name> <date-range> [--out PATH]
    python fetch_glue_job_runs.py example-mv-refresh-job 2026-08-04
    python fetch_glue_job_runs.py --selftest        # no AWS calls, synthetic histories

Output: JSON to stdout, and to --out PATH verbatim when given.

WHY --out EXISTS
----------------
The caller is an AGENT, so without a citable artifact the workflow can only classify the step
from that agent's PROSE - making whether a Glue fetch counted as evidence a matter of how the
reporting model phrased it. `--out` writes the result verbatim (the same contract
glue_lookup_enhanced.py has), and the workflow classifies from `success` / `fault_class` /
`selection.reason` / `log_fetch_summary.log_visibility` relayed as STRUCTURED fields.

Exit codes (see EXIT_* below): 0 data returned, 1 no data, 2 config/environment fault.

WHY THE WINDOW IS "THROUGH THE LAST SUCCESS" AND THE REQUESTED DATE IS ONLY CONTEXT
----------------------------------------------------------------------------------
Filtering to [date, date+1day) discards the run history for exactly the jobs worth
investigating. A job whose last run predates the ticket - the normal case for one that has been
broken or STOPPED for a while - yields zero runs inside the requested day, so the fetch reports
`success: false` / "No job runs found" while get_job_runs had the failure sequence in hand.

DOWNSTREAM THAT ANSWER IS WORSE THAN USELESS, because the absence does not stay an absence: it
is paraphrased into the writer's record, and that paraphrase is quoted into the report as a
finding. "No job runs found" reads as a writer with nothing wrong in the window, when in fact
its failure sequence was never looked at - a false negative presented as evidence. The script is
called once per writer job from fetchWriterRuns and graded by classifyGlueRunsResult. So the
requested date TAGS runs and filters nothing, and the classification of this step reads this
payload's structured fields rather than a paraphrase of them.

THE CASE THIS IS SIZED FOR: a refresh job that bridges warehouse materialized views into a
serving database and whose last_state is STOPPED. A stopped refresh is a plausible root cause for
stale downstream data - and whether the investigation can see WHY it stopped depends on this file.

AWS region: $AWS_REGION, else aws.region in evidence-config.json, else us-east-1. Credentials come
from the standard boto3 chain (AWS_PROFILE, SSO, keys).
"""

import sys
import json
import os
from pathlib import Path
from datetime import datetime, timedelta, timezone

try:
    import boto3
    from botocore.exceptions import ClientError, NoCredentialsError
except ImportError:
    # On stdout as well, like the CLI-error path, so a caller reading only stdout gets an answer.
    _payload = json.dumps({
        'success': False,
        'error': 'boto3 not installed. Run: pip install boto3',
        'fault_class': 'CONFIG'
    })
    print(_payload)
    print(_payload, file=sys.stderr)
    sys.exit(2)  # environment fault, not "no data" - see EXIT_* below

def _region():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from evidence_config import aws_region
    return aws_region()


# ---------------------------------------------------------------------------
# BOUNDS
#
# get_job_runs paginates and a job could have thousands of runs, so the walk back
# to the last success MUST be capped. Two independent caps, because either one
# alone has a pathological case:
#
#   MAX_RUNS_EXAMINED  - 40 runs. For a daily job that is ~6 weeks of history,
#                        which comfortably covers "it broke sometime last month".
#                        For an hourly job it is under two days, which is the
#                        right answer for an hourly job: if it has failed 40
#                        consecutive times, the 41st failure adds nothing.
#   MAX_LOOKBACK_DAYS  - 90 days, ANCHORED ON THE NEWEST RUN, not on today.
#                        Anchoring on today returns zero runs for a job dead for
#                        six months, which is the false absence this file exists
#                        to prevent. Anchored on the newest run it means "walk
#                        back at most a quarter of run history from wherever this
#                        job last ran". For a monthly job, 40 runs would be 3+
#                        years of irrelevant history; this stops it.
#
# Whichever cap trips first stops the walk, and WHICH one tripped is reported.
# Hitting a cap before finding a success is a FINDING ("no successful run in the
# last N runs"), never "no runs" - see SELECTION_* below.
# ---------------------------------------------------------------------------
MAX_RUNS_EXAMINED = 40
MAX_LOOKBACK_DAYS = 90
GLUE_PAGE_SIZE = 100          # API max for GetJobRuns is 200 (OrchestrationPageSize200)
MAX_GLUE_PAGES = 5            # hard stop on pagination; a no-op while
                              # MAX_RUNS_EXAMINED <= GLUE_PAGE_SIZE, but the cap
                              # is the knob people will turn, so the loop is real.

# ---------------------------------------------------------------------------
# LOG-FETCH BUDGET
#
# We do NOT fetch logs for every returned run. 50 events x 2 streams x 40 runs is
# tens of thousands of lines for one agent to hold, and most of it is the same
# stack trace repeated. What an investigator needs is the failure sequence and one
# baseline:
#
#   - the non-SUCCEEDED terminal runs, newest first (what is going wrong now), and
#   - the trailing SUCCEEDED run (what a working run looked like, which is how you
#     tell "it stopped being fed" from "it never worked").
#
# Fetch order is deliberately newest-failure, then the success baseline, then older
# failures, so if the global event budget runs out it drops the LEAST informative
# logs rather than the baseline.
#
# Runs we deliberately do not fetch are marked SKIPPED_BUDGET - not left with an
# empty cloudwatch_logs that reads as "this run had no logs".
# ---------------------------------------------------------------------------
MAX_LOG_FETCH_RUNS = 6        # 5 failures + 1 success baseline
MAX_STREAMS_PER_GROUP = 2     # the most recently active streams by lastEventTimestamp, this many
STREAM_PAGE_SIZE = 50         # describe_log_streams maximum
MAX_STREAM_PAGES = 10         # with a name prefix the API orders by NAME, so every page is read
                              # (up to this many) before the newest streams are picked
MAX_EVENTS_PER_STREAM = 50    # tail only - the failure is at the end
LOG_EVENT_FETCH_LIMIT = 100   # ask for 100, keep the last MAX_EVENTS_PER_STREAM
MAX_EVENTS_PER_RUN = 100      # per-run share of the global budget. Without it one
                              # chatty run (2 groups x 2 streams x 50 = 200 events)
                              # eats half the global budget and the rest of the
                              # failure sequence gets no log text at all.
MAX_TOTAL_EVENTS = 400        # global ceiling. Unbounded arithmetic would be
                              # 6 runs x 2 groups x 2 streams x 50 = 1200 events;
                              # hard-limited to 400 (~80KB) for one agent to hold.

# Requested-date context. jira.created is offset-bearing and the workflow slices it
# to a JIRA-LOCAL date (issueDateForLogs), while Glue StartedOn is UTC - so the
# requested "day" can be off by up to a day. That skew is PRESERVED, not silently
# corrected (correcting it would need the JIRA offset, which is not passed in), and it
# is harmless because the date filters nothing. Each run reports both a strict UTC-day
# hit and a +/-24h tolerance hit, so a consumer can see the boundary case instead of
# being victim to it.
SKEW_TOLERANCE_HOURS = 24

# Glue JobRunState enum (2017-03-31): STARTING, RUNNING, STOPPING, STOPPED,
# SUCCEEDED, FAILED, TIMEOUT, ERROR, WAITING, EXPIRED. The whole enum matters: the
# summary counters below name ERROR and EXPIRED rather than folding them into
# `other`, and STOPPING belongs in NON_TERMINAL_STATES - a stopping run has no
# complete log yet, so treating it as terminal reports an empty log as an absence.
NON_TERMINAL_STATES = ('STARTING', 'RUNNING', 'STOPPING', 'WAITING')
SUCCESS_STATE = 'SUCCEEDED'

# Selection outcomes. Machine-readable identifiers (never regex-matched into
# something else) plus a prose summary the reporting agent can quote.
SELECTION_SUCCESS_FOUND = 'SUCCESS_FOUND'
SELECTION_NO_SUCCESS_IN_HISTORY = 'NO_SUCCESS_IN_HISTORY'
SELECTION_NO_SUCCESS_WITHIN_RUN_CAP = 'NO_SUCCESS_WITHIN_RUN_CAP'
SELECTION_NO_SUCCESS_WITHIN_AGE_CAP = 'NO_SUCCESS_WITHIN_AGE_CAP'
SELECTION_NO_RUN_HISTORY = 'NO_RUN_HISTORY'

# Per-run log-fetch outcomes. THE POINT OF THESE: without a per-run status,
# `success: true, cloudwatch_logs: []` is byte-identical for "this run wrote no logs"
# and "we were denied permission to read them" - a ResourceNotFoundException that is
# merely `continue`d, and an AccessDeniedException reported only to stderr, both land
# there. A check that reports success because it could not see what it was checking is
# the defect class this repo keeps re-growing.
LOG_OK = 'OK'                       # streams read, events returned
LOG_NO_STREAMS = 'NO_STREAMS'       # queried both groups, genuinely nothing to read
LOG_ACCESS_DENIED = 'ACCESS_DENIED' # IAM said no - NOT an absence of logs
LOG_FETCH_ERROR = 'FETCH_ERROR'     # anything else, incl. absent/expired credentials
LOG_SKIPPED_BUDGET = 'SKIPPED_BUDGET'  # deliberately not fetched (budget), not empty
LOG_NOT_TERMINAL = 'NOT_TERMINAL'   # run still in flight; no complete log exists yet

# Run-level status precedence when the two log groups disagree. A denial outranks
# data: if /output was readable but /error was denied, the honest headline is
# ACCESS_DENIED, because the events we are MISSING are exactly the ones the
# investigation wanted. NO_STREAMS is LAST on purpose - it is the only value that
# asserts a real absence, so it may only be the answer when every group agreed
# there was nothing there. In particular a budget-skipped run must not fall through
# to it: that would report "nothing was written" about logs nobody asked for.
_LOG_STATUS_PRECEDENCE = (LOG_ACCESS_DENIED, LOG_FETCH_ERROR, LOG_OK,
                          LOG_SKIPPED_BUDGET, LOG_NO_STREAMS)

# Exit codes, SEPARATED so a caller reading only the status can tell "your date argument
# is malformed" / "no credentials" from "this job has no runs". A single non-zero code
# collapses a configuration fault into a finding about the job. 1 is the no-data case, so
# a caller that only tests `!= 0` is unaffected by the split.
EXIT_OK = 0
EXIT_NO_DATA = 1        # the call worked; there is nothing to return
EXIT_CONFIG_FAULT = 2   # bad argument, missing dependency, credentials, IAM, API error

FAULT_CONFIG = 'CONFIG'
FAULT_DATA = 'DATA'


def parse_cli_args(argv):
    """Parse the command line into (job_name, date_range, out_path, error).

    A PURE FUNCTION over argv so the parsing is verified by the selftest rather than only by
    running the script - the failure mode it guards is a workflow interpolating a flag this
    script silently swallows as a positional argument.

    argparse is deliberately NOT used. Its default failure exit code is 2, which is also
    EXIT_CONFIG_FAULT here, but it exits by itself before anything can emit the structured
    `{success:false, fault_class, error}` payload every other failure path in this file
    produces - so a mistyped flag would be the ONE fault the caller could not read as JSON.

    UNKNOWN FLAGS ARE REFUSED, not ignored: a `--outt` typo silently dropping the artifact is
    the same class of invisible degradation as the empty cloudwatch_logs this file exists to
    remove.
    """
    positional = []
    out_path = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == '--out':
            if i + 1 >= len(argv):
                return None, None, None, '--out requires a PATH argument'
            out_path = argv[i + 1]
            if not out_path or out_path.startswith('--'):
                return None, None, None, f'--out requires a PATH argument, got {out_path!r}'
            i += 2
            continue
        if arg.startswith('--out='):
            out_path = arg[len('--out='):]
            if not out_path:
                return None, None, None, '--out= requires a PATH'
            i += 1
            continue
        if arg.startswith('--'):
            return None, None, None, f'unknown flag {arg!r}'
        positional.append(arg)
        i += 1

    if len(positional) < 2:
        return None, None, None, (
            'Usage: python fetch_glue_job_runs.py <job-name> <date-range YYYY-MM-DD> [--out PATH]'
        )
    if len(positional) > 2:
        return None, None, None, (
            'too many positional arguments {0!r} - expected exactly <job-name> <date-range>'
            .format(positional[2:])
        )
    return positional[0], positional[1], out_path, None


def write_out(result, out_path):
    """Write `result` verbatim to out_path, creating parent directories.

    Returns None on success or an error STRING on failure, which the caller records in the
    payload as `out_write_error`. It deliberately does NOT change `success`: the run history WAS
    read, and downgrading a successful fetch because a cache write failed would turn a wasted
    write into a false statement about the job. The converse - a silent write failure - is what
    the returned string prevents.
    """
    try:
        parent = os.path.dirname(os.path.abspath(out_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(out_path, 'w', encoding='utf-8') as fh:
            json.dump(result, fh, indent=2)
        return None
    except Exception as e:  # noqa: BLE001 - a cache write must never abort the fetch
        return f'{type(e).__name__}: {e}'


def parse_date_range(date_str):
    """Parse date string into the requested-date CONTEXT window [date, date+1day).

    The requested date matters for correlating a symptom with a run, and it is NOT a
    filter. Nothing is dropped for falling outside this window; runs are only TAGGED
    with it.
    """
    try:
        start_date = datetime.strptime(date_str, '%Y-%m-%d')
        end_date = start_date + timedelta(days=1)
        return start_date, end_date
    except ValueError:
        return None, None


def _naive_utc(value):
    """Normalize a boto3 datetime (tz-aware UTC) to naive UTC for comparison."""
    if value is None:
        return None
    if getattr(value, 'tzinfo', None) is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def select_runs_through_last_success(job_runs,
                                    max_runs=MAX_RUNS_EXAMINED,
                                    max_lookback_days=MAX_LOOKBACK_DAYS,
                                    history_complete=True):
    """Return every run from the most recent back to and INCLUDING the last SUCCEEDED run.

    Pure function over raw GetJobRuns dicts, so it is unit-testable against
    synthetic histories with no AWS call (see _selftest).

    `history_complete` is True when the caller reached the end of the job's run
    history (no NextToken left). It is what distinguishes "this job has never
    succeeded" from "we stopped looking".

    Returns a dict: runs (raw dicts, newest first), reason, summary, counters.
    """
    ordered = []
    skipped_no_start_time = 0
    for run in job_runs or []:
        started = _naive_utc(run.get('StartedOn'))
        if started is None:
            # A queued/pending run can have no StartedOn. Counted, never dropped in
            # silence - the count is reported as skipped_no_start_time.
            skipped_no_start_time += 1
            continue
        ordered.append((started, run))

    # GetJobRuns is documented to return newest-first, but sort defensively rather
    # than trust ordering we do not control - a mis-ordered page would otherwise
    # make "the last success" mean nothing.
    ordered.sort(key=lambda pair: pair[0], reverse=True)

    selection = {
        'runs': [],
        'reason': SELECTION_NO_RUN_HISTORY,
        'summary': '',
        'runs_returned': 0,
        'runs_examined': 0,
        'history_complete': bool(history_complete),
        'runs_since_last_success': None,
        'last_success': None,
        'skipped_no_start_time': skipped_no_start_time,
        'caps': {
            'max_runs_examined': max_runs,
            'max_lookback_days': max_lookback_days,
            'cap_hit': None,
            'age_floor': None
        }
    }

    if not ordered:
        if history_complete:
            # NB: this sentence must not contain the word "resolved". It once matched a
            # `patterns.alreadyFixed` regex in the workflow; evaluateInvestigationResult now
            # states there is no already-fixed classification and its patterns object has no
            # alreadyFixed entry, but this prose is still quoted into the report and read by the
            # reviewer, where "resolved" claims the TICKET is fixed rather than the job having no
            # run history. Assume nothing about which words are safe; _selftest CASE 10 checks.
            selection['summary'] = (
                'Glue holds zero run history for this job. Glue accepted the job name, so '
                'the job definition is present, but Glue has no record of it ever being '
                'invoked, so there is no run state and no log to read.'
            )
        else:
            # AWS can return an empty page with a continuation token. Claiming "zero
            # run history" here would be asserting something we stopped short of
            # checking - the same false absence this whole file exists to remove.
            selection['summary'] = (
                'INCONCLUSIVE: the run-history pages that were read contained zero runs, '
                'but pagination stopped before the end of history, so whether this job '
                'has ever run was NOT established.'
            )
        if skipped_no_start_time:
            selection['summary'] += (
                ' {0} run record(s) carried no StartedOn and were excluded from ordering.'
                .format(skipped_no_start_time)
            )
        return selection

    newest_started = ordered[0][0]
    age_floor = newest_started - timedelta(days=max_lookback_days)
    selection['caps']['age_floor'] = age_floor.isoformat()

    selected = []
    examined = 0
    cap_hit = None
    found_success = False

    for started, run in ordered:
        if examined >= max_runs:
            cap_hit = 'RUN_COUNT'
            break
        if started < age_floor:
            cap_hit = 'AGE'
            break
        selected.append(run)
        examined += 1
        if run.get('JobRunState') == SUCCESS_STATE:
            found_success = True
            break

    selection['runs'] = selected
    selection['runs_returned'] = len(selected)
    selection['runs_examined'] = examined
    selection['caps']['cap_hit'] = cap_hit

    newest_state = selected[0].get('JobRunState', 'UNKNOWN') if selected else 'UNKNOWN'
    newest_iso = ordered[0][0].isoformat()

    if found_success:
        success_run = selected[-1]
        success_started = _naive_utc(success_run.get('StartedOn'))
        selection['reason'] = SELECTION_SUCCESS_FOUND
        selection['runs_since_last_success'] = len(selected) - 1
        selection['last_success'] = {
            'run_id': success_run.get('Id'),
            'started_on': success_started.isoformat() if success_started else None,
            'completed_on': (_naive_utc(success_run.get('CompletedOn')).isoformat()
                             if success_run.get('CompletedOn') else None)
        }
        if len(selected) == 1:
            selection['summary'] = (
                'The most recent run of this job SUCCEEDED ({0}). Returned that one '
                'run; there is no failure sequence to show.'.format(newest_iso)
            )
        else:
            selection['summary'] = (
                'Returned {0} run(s): the most recent run ({1}, {2}) back through and '
                'including the last SUCCEEDED run ({3}). {4} run(s) have reached a '
                'non-success state since this job last worked.'.format(
                    len(selected), newest_state, newest_iso,
                    selection['last_success']['started_on'],
                    selection['runs_since_last_success'])
            )
        return selection

    # No success in what we looked at. Every branch below states that explicitly -
    # it is a finding about the job, and must never be reported as "no runs".
    selection['runs_since_last_success'] = None

    if cap_hit == 'RUN_COUNT':
        selection['reason'] = SELECTION_NO_SUCCESS_WITHIN_RUN_CAP
        selection['summary'] = (
            'FINDING: this job has no SUCCEEDED run within its {0} most recent runs. '
            'The run-count cap ({0}) stopped the walk before a success was reached, so '
            'an older success may exist. Newest run is {1} at {2}. This is a statement '
            'about the job, NOT an absence of data - {0} runs were read.'.format(
                max_runs, newest_state, newest_iso)
        )
    elif cap_hit == 'AGE':
        selection['reason'] = SELECTION_NO_SUCCESS_WITHIN_AGE_CAP
        selection['summary'] = (
            'FINDING: this job has no SUCCEEDED run in the {0} days of run history '
            'before its most recent run ({1} at {2}). The age cap stopped the walk at '
            '{3}, so an older success may exist. {4} run(s) were read - this is a '
            'statement about the job, NOT an absence of data.'.format(
                max_lookback_days, newest_state, newest_iso,
                selection['caps']['age_floor'], len(selected))
        )
    elif history_complete:
        selection['reason'] = SELECTION_NO_SUCCESS_IN_HISTORY
        selection['summary'] = (
            'FINDING: this job has never completed successfully in the run history Glue '
            'retains. All {0} retained run(s) were read and none reached SUCCEEDED; '
            'newest is {1} at {2}. No cap was hit - the history itself ends here.'.format(
                len(selected), newest_state, newest_iso)
        )
    else:
        # Pagination stopped us (MAX_GLUE_PAGES) without either cap tripping.
        # Unreachable while GLUE_PAGE_SIZE * MAX_GLUE_PAGES > MAX_RUNS_EXAMINED (the
        # run cap trips first); reachable if someone raises the run cap past 500.
        # Shares the RUN_CAP identifier because the consequence is identical - "we
        # stopped looking", not "there is no success" - and the summary says which.
        selection['reason'] = SELECTION_NO_SUCCESS_WITHIN_RUN_CAP
        selection['summary'] = (
            'FINDING: no SUCCEEDED run among the {0} run(s) read. Pagination stopped '
            'before the end of history, so an older success may exist. Newest run is '
            '{1} at {2}.'.format(len(selected), newest_state, newest_iso)
        )
    return selection


def plan_log_fetch(selected_runs, max_log_runs=MAX_LOG_FETCH_RUNS):
    """Decide which selected runs get their CloudWatch logs pulled.

    Pure function; returns (fetch_order, statuses) where fetch_order is a list of
    indices into selected_runs in the order they should be fetched, and statuses is
    an index -> LOG_* dict pre-seeded for the runs we will NOT fetch (so absence is
    always labelled, never inferred from an empty list).

    Priority: newest failure first, then the trailing success baseline, then the
    remaining failures newest-first. The budget therefore drops the least
    informative logs, not the baseline.
    """
    statuses = {}
    failures = []
    success_idx = None

    for i, run in enumerate(selected_runs):
        state = run.get('JobRunState', 'UNKNOWN')
        if state in NON_TERMINAL_STATES:
            statuses[i] = LOG_NOT_TERMINAL
        elif state == SUCCESS_STATE:
            # By construction only the LAST selected run can be SUCCEEDED, but
            # don't rely on it: keep the newest success as the baseline.
            if success_idx is None:
                success_idx = i
            else:
                failures.append(i)
        else:
            failures.append(i)

    order = []
    if failures:
        order.append(failures[0])
    if success_idx is not None:
        order.append(success_idx)
    for i in failures[1:]:
        order.append(i)

    kept = order[:max_log_runs]
    for i in order[max_log_runs:]:
        statuses[i] = LOG_SKIPPED_BUDGET
    return kept, statuses


def _worst_status(statuses):
    for candidate in _LOG_STATUS_PRECEDENCE:
        if candidate in statuses:
            return candidate
    # No outcome recorded at all: an internal fault, not an absence of logs.
    # Defaulting to NO_STREAMS here would assert something we never checked.
    return LOG_FETCH_ERROR


def fetch_run_logs(logs_client, run_id, base_group, events_budget, log_fetch_errors):
    """Fetch CloudWatch logs for one run. Returns (logs, status, detail, events_used).

    THE LOG GROUP IS <base>/error AND <base>/output - NEVER <base> ITSELF. LogGroupName from
    the Glue API is the BASE path ("/aws-glue/jobs"), which is not a log group: querying it
    raises ResourceNotFoundException on every call, which without a per-group status reads as
    an empty cloudwatch_logs, so a failing job's actual error text never reaches the
    investigation. Verified against this account: describe_log_groups(prefix='/aws-glue')
    returns /aws-glue/jobs/error and /aws-glue/jobs/output, and nothing named /aws-glue/jobs.

    Streams are named by run_id (plus a "<run_id>_g-<hash>" driver/executor variant), so the
    run id is a stream PREFIX - the correct lookup, and far cheaper than listing recent
    streams and filtering client-side.
    """
    log_groups = [f'{base_group}/error', f'{base_group}/output']
    logs = []
    detail = []
    group_statuses = []
    events_used = 0

    for log_group in log_groups:
        if events_budget - events_used <= 0:
            group_statuses.append(LOG_SKIPPED_BUDGET)
            detail.append({'log_group': log_group, 'outcome': LOG_SKIPPED_BUDGET,
                           'note': 'event budget exhausted before this group was read'})
            continue

        listing_capped = False
        try:
            streams = []
            token = None
            for _page in range(MAX_STREAM_PAGES):
                kwargs = {'logGroupName': log_group, 'logStreamNamePrefix': run_id,
                          'limit': STREAM_PAGE_SIZE}
                if token:
                    kwargs['nextToken'] = token
                page = logs_client.describe_log_streams(**kwargs)
                streams.extend(page.get('logStreams', []))
                token = page.get('nextToken')
                if not token:
                    break
            else:
                listing_capped = True
        except ClientError as log_err:
            code = log_err.response.get('Error', {}).get('Code')
            if code == 'ResourceNotFoundException':
                # The log GROUP is absent. Normal in principle, and still RECORDED: treating
                # it as unremarkable is what makes every other failure on this path invisible.
                group_statuses.append(LOG_NO_STREAMS)
                detail.append({'log_group': log_group, 'outcome': LOG_NO_STREAMS,
                               'note': 'log group absent'})
                continue
            status = LOG_ACCESS_DENIED if code in ('AccessDeniedException', 'AccessDenied') \
                else LOG_FETCH_ERROR
            group_statuses.append(status)
            detail.append({'log_group': log_group, 'outcome': status, 'code': code,
                           'note': str(log_err)})
            log_fetch_errors.append({
                'run_id': run_id, 'log_group': log_group, 'log_stream': None,
                'operation': 'describe_log_streams', 'status': status,
                'code': code, 'message': str(log_err)
            })
            print(f"Log fetch {status} on {log_group}: {log_err}", file=sys.stderr)
            continue
        except NoCredentialsError as cred_err:
            group_statuses.append(LOG_FETCH_ERROR)
            detail.append({'log_group': log_group, 'outcome': LOG_FETCH_ERROR,
                           'code': 'NoCredentialsError', 'note': str(cred_err)})
            log_fetch_errors.append({
                'run_id': run_id, 'log_group': log_group, 'log_stream': None,
                'operation': 'describe_log_streams', 'status': LOG_FETCH_ERROR,
                'code': 'NoCredentialsError', 'message': str(cred_err)
            })
            continue
        except Exception as other_err:  # noqa: BLE001 - never silence, never crash
            group_statuses.append(LOG_FETCH_ERROR)
            detail.append({'log_group': log_group, 'outcome': LOG_FETCH_ERROR,
                           'code': type(other_err).__name__, 'note': str(other_err)})
            log_fetch_errors.append({
                'run_id': run_id, 'log_group': log_group, 'log_stream': None,
                'operation': 'describe_log_streams', 'status': LOG_FETCH_ERROR,
                'code': type(other_err).__name__, 'message': str(other_err)
            })
            continue

        if not streams:
            group_statuses.append(LOG_NO_STREAMS)
            detail.append({'log_group': log_group, 'outcome': LOG_NO_STREAMS,
                           'note': f'no stream with prefix {run_id}'})
            continue

        # A run can expose ~10 streams (driver + executors), so fetching events for all of
        # them is 20 streams x 50 events per run - the bulk of the text explosion these caps
        # exist for. Prefer the most recently active streams, MAX_STREAMS_PER_GROUP of them.
        # describe_log_streams cannot sort by LastEventTime while a logStreamNamePrefix is given
        # (the API rejects the combination), so sort client-side over the cheap metadata we already
        # have.
        if listing_capped:
            detail.append({'log_group': log_group, 'outcome': LOG_SKIPPED_BUDGET,
                           'note': (f'more than {MAX_STREAM_PAGES * STREAM_PAGE_SIZE} streams '
                                    f'match {run_id}; the newest were picked from the first '
                                    f'{len(streams)} by name, and the rest were not listed')})
        streams = sorted(streams, key=lambda s: s.get('lastEventTimestamp') or 0,
                         reverse=True)[:MAX_STREAMS_PER_GROUP]

        for stream in streams:
            if events_budget - events_used <= 0:
                group_statuses.append(LOG_SKIPPED_BUDGET)
                detail.append({'log_group': log_group, 'log_stream': stream.get('logStreamName'),
                               'outcome': LOG_SKIPPED_BUDGET,
                               'note': 'event budget exhausted before this stream was read'})
                break

            stream_name = stream['logStreamName']
            try:
                events = logs_client.get_log_events(
                    logGroupName=log_group,
                    logStreamName=stream_name,
                    limit=LOG_EVENT_FETCH_LIMIT,
                    startFromHead=False  # most recent - the failure tail
                ).get('events', [])
            except ClientError as log_err:
                code = log_err.response.get('Error', {}).get('Code')
                status = LOG_ACCESS_DENIED if code in ('AccessDeniedException', 'AccessDenied') \
                    else LOG_FETCH_ERROR
                group_statuses.append(status)
                detail.append({'log_group': log_group, 'log_stream': stream_name,
                               'outcome': status, 'code': code, 'note': str(log_err)})
                log_fetch_errors.append({
                    'run_id': run_id, 'log_group': log_group, 'log_stream': stream_name,
                    'operation': 'get_log_events', 'status': status,
                    'code': code, 'message': str(log_err)
                })
                print(f"Log fetch {status} on {log_group}/{stream_name}: {log_err}",
                      file=sys.stderr)
                continue
            except Exception as other_err:  # noqa: BLE001
                group_statuses.append(LOG_FETCH_ERROR)
                detail.append({'log_group': log_group, 'log_stream': stream_name,
                               'outcome': LOG_FETCH_ERROR,
                               'code': type(other_err).__name__, 'note': str(other_err)})
                log_fetch_errors.append({
                    'run_id': run_id, 'log_group': log_group, 'log_stream': stream_name,
                    'operation': 'get_log_events', 'status': LOG_FETCH_ERROR,
                    'code': type(other_err).__name__, 'message': str(other_err)
                })
                continue

            if not events:
                group_statuses.append(LOG_NO_STREAMS)
                detail.append({'log_group': log_group, 'log_stream': stream_name,
                               'outcome': LOG_NO_STREAMS, 'note': 'stream exists but is empty'})
                continue

            allowance = min(MAX_EVENTS_PER_STREAM, events_budget - events_used)
            tail = events[-allowance:]
            events_used += len(tail)
            group_statuses.append(LOG_OK)
            logs.append({
                'log_group': log_group,
                # Distinguishes a genuine job error from ordinary stdout, so a
                # consumer need not guess from content.
                'stream_type': 'error' if log_group.endswith('/error') else 'output',
                'log_stream': stream_name,
                'event_count': len(tail),
                'events_available_in_page': len(events),
                'truncated_to_budget': len(tail) < min(MAX_EVENTS_PER_STREAM, len(events)),
                'events': [
                    {
                        # Naive UTC, matching started_on/completed_on. fromtimestamp() with
                        # no tz is machine-local, which puts run times and log times on
                        # different clocks in the same payload.
                        'timestamp': datetime.fromtimestamp(
                            e['timestamp'] / 1000, tz=timezone.utc
                        ).replace(tzinfo=None).isoformat(),
                        'message': e['message']
                    }
                    for e in tail
                ]
            })
            detail.append({'log_group': log_group, 'log_stream': stream_name,
                           'outcome': LOG_OK, 'event_count': len(tail)})

    status = _worst_status(group_statuses)
    return logs, status, detail, events_used


def fetch_glue_job_runs(job_name, date_range_str, glue_client=None, logs_client=None):
    """Fetch the runs up to and including the last successful run, plus their logs.

    Clients are injectable so the whole path can be exercised against stubs with no
    AWS call (see _selftest); production callers pass neither.
    """
    result = {
        'success': False,
        'job_name': job_name,
        'date_range': date_range_str,          # echoed for callers that key on it
        'requested_date': date_range_str,
        'window_mode': 'through_last_success',
        'fetched_at': datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + 'Z',
        'selection': None,
        'runs': [],
        'log_fetch_errors': [],
        'log_fetch_summary': {},
        'data_source_refresh': None,   # Coverage Layer 5: last SUCCEEDED completed_on OR started_on
        'error': None,
        'fault_class': None,
        'summary': {
            'total_runs': 0,
            'succeeded': 0,
            'failed': 0,
            'timeout': 0,
            'stopped': 0,
            'running': 0,
            'error_state': 0,
            'expired': 0,
            'other': 0,
            'runs_in_requested_window': 0
        }
    }

    # The requested date is CONTEXT now. A malformed one is still a caller fault
    # worth refusing, because silently ignoring it would hide a broken step param.
    start_date, end_date = parse_date_range(date_range_str)
    if not start_date:
        result['error'] = (
            f'Unable to run the Glue run-history fetch: invalid date format '
            f'{date_range_str!r}, expected YYYY-MM-DD. The step parameter is malformed; '
            'no Glue call was made and nothing about the job was read.'
        )
        result['fault_class'] = FAULT_CONFIG
        return result

    result['requested_window'] = {
        'start_utc': start_date.isoformat(),
        'end_utc': end_date.isoformat(),
        'is_filter': False,
        'note': ('Context only - no run is excluded for falling outside it. Compared as '
                 'naive UTC, while the caller may have derived this date from an '
                 'offset-bearing jira.created in JIRA-local time, so the boundary can be '
                 'off by up to a day; each run also reports '
                 f'within_skew_tolerance (+/-{SKEW_TOLERANCE_HOURS}h).')
    }

    try:
        if glue_client is None:
            glue_client = boto3.client('glue', region_name=_region())
        if logs_client is None:
            logs_client = boto3.client('logs', region_name=_region())

        print(f"Fetching Glue runs for {job_name} back to its last SUCCEEDED run "
              f"(caps: {MAX_RUNS_EXAMINED} runs / {MAX_LOOKBACK_DAYS}d)...", file=sys.stderr)

        # Page until we have a success, or enough runs to hit the count cap, or the
        # history ends. history_complete tells the selector whether "no success" means
        # "never succeeded" or "we stopped looking".
        job_runs = []
        next_token = None
        pages = 0
        history_complete = False
        while True:
            kwargs = {'JobName': job_name, 'MaxResults': GLUE_PAGE_SIZE}
            if next_token:
                kwargs['NextToken'] = next_token
            try:
                response = glue_client.get_job_runs(**kwargs)
            except ClientError as e:
                code = e.response.get('Error', {}).get('Code')
                if code == 'EntityNotFoundException':
                    # A real fact about the world: no such job definition. Classed as
                    # DATA so it stays a finding, not an environment fault.
                    result['error'] = f'Glue job not found: {job_name}'
                    result['fault_class'] = FAULT_DATA
                    return result
                if code in ('AccessDeniedException', 'AccessDenied'):
                    # IAM, not data.
                    #
                    # THIS SENTENCE IS QUOTED INTO THE REPORT, AND IT IS ALSO REGEX-READ.
                    # The caller is fetchWriterRuns, whose trace-<tag>-writer-runs-<n> spawns are
                    # graded by classifyGlueRunsResult; that function routes IAM by its own regex
                    # over `error`, and evaluateInvestigationResult sees the result only when it
                    # comes back dead or empty. The wording has to land on the `iamDenied` branch
                    # rather than on `permissionDenied`, which routes to recreate_blocked_objects:
                    # a sub-workflow that rebuilds DATABASE objects and can do nothing about an IAM
                    # grant on Glue.
                    #
                    # So it is written to be TRUE AND ACTIONABLE first, and _selftest
                    # CASE 10b asserts it trips iamDenied and NOT the generic database
                    # branch. That assertion, not this paragraph, is what keeps it true.
                    result['error'] = (
                        f'Unable to fetch the Glue run history for {job_name}: IAM refused '
                        'glue:GetJobRuns. This is an environment permissions fault, not a '
                        'statement about the job - the run history was NOT read, so nothing '
                        "about the job's state or its ETL output follows from this result. "
                        'Requires an IAM grant for glue:GetJobRuns.'
                    )
                    result['fault_class'] = FAULT_CONFIG
                    return result
                result['error'] = (
                    f'Unable to fetch the Glue run history for {job_name}: Glue API error '
                    f'({code}): {str(e)}. Nothing was read; no conclusion about the job '
                    'follows from this result.'
                )
                result['fault_class'] = FAULT_CONFIG
                return result

            job_runs.extend(response.get('JobRuns', []) or [])
            next_token = response.get('NextToken')
            pages += 1

            if not next_token:
                history_complete = True
                break
            if len(job_runs) >= MAX_RUNS_EXAMINED:
                break
            if pages >= MAX_GLUE_PAGES:
                break
            if any(r.get('JobRunState') == SUCCESS_STATE for r in job_runs):
                break

        selection = select_runs_through_last_success(job_runs, history_complete=history_complete)
        selected = selection.pop('runs')
        result['selection'] = selection

        if not selected:
            # Zero runs is a finding in its own right, but there is no run data to
            # return, so it is NOT reported as success - that would be the same
            # "success because we saw nothing" failure the log statuses fix.
            result['error'] = selection['summary']
            result['fault_class'] = FAULT_DATA
            return result

        fetch_order, preset_statuses = plan_log_fetch(selected)
        events_budget = MAX_TOTAL_EVENTS

        run_details_by_index = {}
        for i, run in enumerate(selected):
            started_on = _naive_utc(run.get('StartedOn'))
            completed_on = _naive_utc(run.get('CompletedOn'))
            job_run_state = run.get('JobRunState', 'UNKNOWN')

            result['summary']['total_runs'] += 1
            counter = {
                'SUCCEEDED': 'succeeded', 'FAILED': 'failed', 'TIMEOUT': 'timeout',
                'STOPPED': 'stopped', 'RUNNING': 'running', 'ERROR': 'error_state',
                'EXPIRED': 'expired'
            }.get(job_run_state, 'other')
            result['summary'][counter] += 1

            execution_time = None
            if started_on and completed_on:
                execution_time = (completed_on - started_on).total_seconds()

            in_window = bool(started_on and start_date <= started_on < end_date)
            within_skew = bool(started_on and
                               (start_date - timedelta(hours=SKEW_TOLERANCE_HOURS))
                               <= started_on <
                               (end_date + timedelta(hours=SKEW_TOLERANCE_HOURS)))
            if in_window:
                result['summary']['runs_in_requested_window'] += 1

            run_details_by_index[i] = {
                'run_id': run.get('Id', 'unknown'),
                'job_run_state': job_run_state,
                'state_detail': run.get('StateDetail'),   # why a STOPPED run stopped
                'is_last_success': (job_run_state == SUCCESS_STATE and i == len(selected) - 1),
                'started_on': started_on.isoformat() if started_on else None,
                'completed_on': completed_on.isoformat() if completed_on else None,
                'in_requested_window': in_window,
                'within_skew_tolerance': within_skew,
                'execution_time_seconds': execution_time,
                'error_message': run.get('ErrorMessage'),
                'log_group_name': run.get('LogGroupName'),
                'attempts': run.get('Attempt', 1),
                'previous_run_id': run.get('PreviousRunId'),
                'trigger_name': run.get('TriggerName'),
                'allocated_capacity': run.get('AllocatedCapacity'),
                'max_capacity': run.get('MaxCapacity'),
                'worker_type': run.get('WorkerType'),
                'number_of_workers': run.get('NumberOfWorkers'),
                'timeout': run.get('Timeout'),
                'glue_version': run.get('GlueVersion'),
                'log_fetch_status': preset_statuses.get(i, LOG_SKIPPED_BUDGET),
                'log_fetch_detail': [],
                'log_fetch_partial': False,
                'cloudwatch_logs': []
            }

            if i in preset_statuses and preset_statuses[i] == LOG_NOT_TERMINAL:
                run_details_by_index[i]['log_fetch_detail'] = [{
                    'outcome': LOG_NOT_TERMINAL,
                    'note': f'run is {job_run_state}; no complete log exists yet'
                }]
            elif i in preset_statuses and preset_statuses[i] == LOG_SKIPPED_BUDGET:
                run_details_by_index[i]['log_fetch_detail'] = [{
                    'outcome': LOG_SKIPPED_BUDGET,
                    'note': (f'outside the {MAX_LOG_FETCH_RUNS}-run log budget; run state '
                             'and timing above are complete, only its log text was not '
                             'requested')
                }]

        for i in fetch_order:
            run = selected[i]
            run_id = run.get('Id', 'unknown')
            base_group = run.get('LogGroupName') or '/aws-glue/jobs'

            if events_budget <= 0:
                # Say so, and do not spend API calls confirming it. Crucially this is
                # SKIPPED_BUDGET, never an empty cloudwatch_logs that reads as absence.
                run_details_by_index[i]['log_fetch_status'] = LOG_SKIPPED_BUDGET
                run_details_by_index[i]['log_fetch_detail'] = [{
                    'outcome': LOG_SKIPPED_BUDGET,
                    'note': (f'global event budget ({MAX_TOTAL_EVENTS}) was spent on newer '
                             'runs; this run\'s logs were NOT read and nothing about them '
                             'is implied')
                }]
                continue

            # Each run gets a bounded share so the newest failure cannot starve the
            # rest of the failure sequence.
            run_budget = min(MAX_EVENTS_PER_RUN, events_budget)
            logs, status, detail, used = fetch_run_logs(
                logs_client, run_id, base_group, run_budget, result['log_fetch_errors'])
            events_budget -= used
            run_details_by_index[i]['cloudwatch_logs'] = logs
            run_details_by_index[i]['log_fetch_status'] = status
            run_details_by_index[i]['log_fetch_detail'] = detail
            # OK outranks SKIPPED_BUDGET in the status, so say separately that some group or
            # stream of this run was left unread.
            run_details_by_index[i]['log_fetch_partial'] = any(
                d.get('outcome') == LOG_SKIPPED_BUDGET for d in detail)

        result['runs'] = [run_details_by_index[i] for i in range(len(selected))]

        tally = {}
        for run_details in result['runs']:
            tally[run_details['log_fetch_status']] = tally.get(run_details['log_fetch_status'], 0) + 1
        result['log_fetch_summary'] = {
            'by_status': tally,
            'runs_with_logs_requested': len(fetch_order),
            'event_budget': MAX_TOTAL_EVENTS,
            'events_remaining': events_budget,
            'errors': len(result['log_fetch_errors']),
            # Says plainly whether an empty cloudwatch_logs means "nothing was
            # written" or "we could not read it". Without this the two are identical.
            'log_visibility': (
                'DEGRADED - at least one log read was denied or failed; see '
                'log_fetch_errors[] and per-run log_fetch_status'
                if result['log_fetch_errors'] else 'INTACT - no log read was denied or errored'
            )
        }

        if selection['last_success']:
            result['data_source_refresh'] = (selection['last_success']['completed_on']
                                             or selection['last_success']['started_on'])

        result['success'] = True
        print(f"Returned {len(result['runs'])} run(s) - {selection['reason']}", file=sys.stderr)
        return result

    except NoCredentialsError:
        # Whether credentials resolve in this environment is UNESTABLISHED - no gate
        # checks it and no preflight probes glue:GetJobRuns. So this path is expected
        # to be reachable, and it must say "we could not look", never "there is
        # nothing there". Phrasing follows the same rule as the IAM branch above:
        # "Unable to fetch" (hardError), no "logs", no "not found", no "access denied".
        result['error'] = (
            'Unable to fetch the Glue run history: no usable credentials were obtained from '
            'the default boto3 chain, so no Glue API call was made. This is an environment '
            'fault - nothing was read, and no conclusion about the job follows from this '
            'result. Configure the CLI profile or set the standard key environment '
            'variables.'
            # Do NOT describe the wording rule inside the string - the text is quoted into the
            # report, where a parenthetical about which phrasings are forbidden reads as a
            # finding. The rule belongs in a comment, and _selftest CASE 10 is the check.
        )
        result['fault_class'] = FAULT_CONFIG
        return result
    except Exception as e:
        result['error'] = f'Unexpected error: {str(e)}'
        result['fault_class'] = FAULT_CONFIG
        import traceback
        result['traceback'] = traceback.format_exc()
        return result


# ---------------------------------------------------------------------------
# SELFTEST - no AWS call, no credential read.
#
# The selection rule is the whole point of this file, so it is verified against
# synthetic histories rather than against a live account (which cannot be a test:
# its history changes, and a broken environment would look like a passing test).
# Stub clients exercise the full path including the IAM-denial classification.
# ---------------------------------------------------------------------------
def _mk(run_id, state, days_ago, base=None, log_group='/aws-glue/jobs'):
    base = base or datetime(2026, 8, 13, 6, 0, 0)
    started = base - timedelta(days=days_ago)
    return {
        'Id': run_id, 'JobRunState': state, 'LogGroupName': log_group,
        'StartedOn': started.replace(tzinfo=timezone.utc),
        'CompletedOn': (started + timedelta(minutes=7)).replace(tzinfo=timezone.utc),
        'ErrorMessage': None if state == 'SUCCEEDED' else f'{state} run {run_id}'
    }


class _StubGlue:
    def __init__(self, pages):
        self.pages = pages
        self.calls = 0

    def get_job_runs(self, **kwargs):
        self.calls += 1
        idx = int(kwargs.get('NextToken') or 0)
        runs = self.pages[idx]
        out = {'JobRuns': runs}
        if idx + 1 < len(self.pages):
            out['NextToken'] = str(idx + 1)
        return out


class _StubLogs:
    """Log client whose behaviour per group is scripted: 'ok', 'denied', 'missing',
    'empty', or 'boom'."""

    def __init__(self, behaviour='ok'):
        self.behaviour = behaviour

    def _err(self, code, op):
        return ClientError({'Error': {'Code': code, 'Message': f'{code} on {op}'}}, op)

    def describe_log_streams(self, **kwargs):
        if self.behaviour == 'denied':
            raise self._err('AccessDeniedException', 'DescribeLogStreams')
        if self.behaviour == 'missing':
            raise self._err('ResourceNotFoundException', 'DescribeLogStreams')
        if self.behaviour == 'boom':
            raise RuntimeError('socket closed')
        if self.behaviour == 'empty':
            return {'logStreams': []}
        prefix = kwargs['logStreamNamePrefix']
        return {'logStreams': [
            {'logStreamName': prefix, 'lastEventTimestamp': 1000},
            {'logStreamName': f'{prefix}_g-abc', 'lastEventTimestamp': 2000},
            {'logStreamName': f'{prefix}_g-def', 'lastEventTimestamp': 500},
        ]}

    def get_log_events(self, **kwargs):
        return {'events': [{'timestamp': 1786000000000 + i, 'message': f"line {i}"}
                           for i in range(80)]}


def _selftest():
    failures = []

    def check(label, condition, detail=''):
        print(f"  {'PASS' if condition else 'FAIL'}  {label}"
              + (f"  <- {detail}" if detail and not condition else ''))
        if not condition:
            failures.append(label)

    print('\n=== CASE 1: STOPPED now, SUCCEEDED three runs back ===')
    hist = [_mk('r5', 'STOPPED', 1), _mk('r4', 'FAILED', 2), _mk('r3', 'FAILED', 3),
            _mk('r2', 'SUCCEEDED', 4), _mk('r1', 'SUCCEEDED', 5)]
    res = fetch_glue_job_runs('job-a', '2026-08-12',
                              glue_client=_StubGlue([hist]), logs_client=_StubLogs('ok'))
    sel = res['selection']
    print('  returned:', [(r['run_id'], r['job_run_state'], r['log_fetch_status'])
                          for r in res['runs']])
    print('  reason  :', sel['reason'])
    print('  summary :', sel['summary'])
    print('  refresh :', res['data_source_refresh'], '| visibility:',
          res['log_fetch_summary']['log_visibility'])
    check('C1 returns exactly r5..r2', [r['run_id'] for r in res['runs']] == ['r5', 'r4', 'r3', 'r2'])
    check('C1 reason SUCCESS_FOUND', sel['reason'] == SELECTION_SUCCESS_FOUND)
    check('C1 counts 3 runs since success', sel['runs_since_last_success'] == 3)
    check('C1 marks last success', res['runs'][-1]['is_last_success'] is True)
    check('C1 exposes data_source_refresh', res['data_source_refresh'] is not None)
    check('C1 stops before older success r1', 'r1' not in [r['run_id'] for r in res['runs']])
    print('  streams :', [(c['stream_type'], c['log_stream'], c['event_count'])
                          for c in res['runs'][0]['cloudwatch_logs']])
    print('  budget  :', res['log_fetch_summary'])
    check('C1 logs fetched for all 4 - per-run share stops one run eating the budget',
          all(r['log_fetch_status'] == LOG_OK for r in res['runs']),
          str([(r['run_id'], r['log_fetch_status']) for r in res['runs']]))
    check('C1 caps streams per group at 2 (stub offers 3)',
          len(res['runs'][0]['cloudwatch_logs']) == MAX_STREAMS_PER_GROUP,
          str(len(res['runs'][0]['cloudwatch_logs'])))
    check('C1 prefers the most recently active stream',
          res['runs'][0]['cloudwatch_logs'][0]['log_stream'].endswith('_g-abc'))
    check('C1 keeps only the 50-event tail',
          all(c['event_count'] == MAX_EVENTS_PER_STREAM
              for c in res['runs'][0]['cloudwatch_logs']))
    check('C1 respects the global event budget',
          res['log_fetch_summary']['events_remaining'] >= 0
          and res['log_fetch_summary']['events_remaining'] <= MAX_TOTAL_EVENTS)
    check('C1 requested-day tagging is context only',
          res['summary']['runs_in_requested_window'] == 1 and res['success'] is True)

    print('\n=== CASE 2: no success in the window (cap hit) ===')
    hist2 = [_mk(f'f{i}', 'FAILED', i) for i in range(1, 61)]
    res2 = fetch_glue_job_runs('job-b', '2026-08-12',
                               glue_client=_StubGlue([hist2]), logs_client=_StubLogs('ok'))
    sel2 = res2['selection']
    print('  returned:', len(res2['runs']), 'runs; examined:', sel2['runs_examined'],
          '; cap_hit:', sel2['caps']['cap_hit'])
    print('  reason  :', sel2['reason'])
    print('  summary :', sel2['summary'])
    print('  statuses:', {r['run_id']: r['log_fetch_status'] for r in res2['runs']
                          if r['log_fetch_status'] != LOG_OK})
    check('C2 success=true (runs WERE read)', res2['success'] is True)
    check('C2 returns exactly the cap', len(res2['runs']) == MAX_RUNS_EXAMINED)
    check('C2 reason NO_SUCCESS_WITHIN_RUN_CAP',
          sel2['reason'] == SELECTION_NO_SUCCESS_WITHIN_RUN_CAP)
    check('C2 says cap hit, not "no runs"',
          'no SUCCEEDED run within' in sel2['summary'] and 'NOT an absence' in sel2['summary'])
    tally2 = res2['log_fetch_summary']['by_status']
    print('  tally   :', tally2)
    check('C2 every unfetched run is labelled SKIPPED_BUDGET',
          tally2.get(LOG_OK, 0) + tally2.get(LOG_SKIPPED_BUDGET, 0) == MAX_RUNS_EXAMINED,
          str(tally2))
    check('C2 a budget skip is NEVER reported as NO_STREAMS',
          LOG_NO_STREAMS not in tally2, str(tally2))
    check('C2 at least the newest failures got log text', tally2.get(LOG_OK, 0) >= 1)
    check('C2 no run is silently empty',
          all(r['cloudwatch_logs'] or r['log_fetch_status'] != LOG_OK for r in res2['runs']))

    print('\n=== CASE 2b: no success ever, history complete ===')
    res2b = fetch_glue_job_runs('job-b2', '2026-08-12',
                                glue_client=_StubGlue([[_mk('x2', 'FAILED', 1),
                                                        _mk('x1', 'TIMEOUT', 2)]]),
                                logs_client=_StubLogs('empty'))
    print('  reason  :', res2b['selection']['reason'])
    print('  summary :', res2b['selection']['summary'])
    print('  statuses:', [r['log_fetch_status'] for r in res2b['runs']])
    check('C2b reason NO_SUCCESS_IN_HISTORY',
          res2b['selection']['reason'] == SELECTION_NO_SUCCESS_IN_HISTORY)
    check('C2b says never succeeded', 'never completed successfully' in res2b['selection']['summary'])
    check('C2b empty streams are NO_STREAMS, not OK',
          all(r['log_fetch_status'] == LOG_NO_STREAMS for r in res2b['runs']))
    check('C2b visibility INTACT (absence is real)',
          res2b['log_fetch_summary']['log_visibility'].startswith('INTACT'))

    print('\n=== CASE 3: only runs predate the ticket by weeks ===')
    hist3 = [_mk('o3', 'STOPPED', 40), _mk('o2', 'SUCCEEDED', 41)]
    res3 = fetch_glue_job_runs('job-c', '2026-08-12',
                               glue_client=_StubGlue([hist3]), logs_client=_StubLogs('ok'))
    print('  returned:', [(r['run_id'], r['started_on'], r['in_requested_window'],
                           r['within_skew_tolerance']) for r in res3['runs']])
    print('  reason  :', res3['selection']['reason'])
    print('  summary :', res3['selection']['summary'])
    check('C3 returns the old runs anyway',
          res3['success'] is True and [r['run_id'] for r in res3['runs']] == ['o3', 'o2'])
    check('C3 reports zero runs in the requested day',
          res3['summary']['runs_in_requested_window'] == 0)
    check('C3 skew tolerance also false at 40 days',
          all(r['within_skew_tolerance'] is False for r in res3['runs']))
    check('C3 age cap anchors on newest run, not today',
          res3['selection']['caps']['cap_hit'] is None)

    print('\n=== CASE 3b: age cap trips before the success ===')
    hist3b = [_mk('a3', 'FAILED', 0), _mk('a2', 'FAILED', 10), _mk('a1', 'SUCCEEDED', 400)]
    res3b = fetch_glue_job_runs('job-c2', '2026-08-13',
                                glue_client=_StubGlue([hist3b]), logs_client=_StubLogs('ok'))
    print('  returned:', [r['run_id'] for r in res3b['runs']], '| cap_hit:',
          res3b['selection']['caps']['cap_hit'])
    print('  summary :', res3b['selection']['summary'])
    check('C3b reason NO_SUCCESS_WITHIN_AGE_CAP',
          res3b['selection']['reason'] == SELECTION_NO_SUCCESS_WITHIN_AGE_CAP)
    check('C3b stops at the age floor', [r['run_id'] for r in res3b['runs']] == ['a3', 'a2'])

    print('\n=== CASE 4: empty history ===')
    res4 = fetch_glue_job_runs('job-d', '2026-08-12',
                               glue_client=_StubGlue([[]]), logs_client=_StubLogs('ok'))
    print('  success :', res4['success'], '| fault_class:', res4['fault_class'])
    print('  error   :', res4['error'])
    print('  reason  :', res4['selection']['reason'])
    check('C4 reason NO_RUN_HISTORY',
          res4['selection']['reason'] == SELECTION_NO_RUN_HISTORY)
    check('C4 is DATA, not CONFIG', res4['fault_class'] == FAULT_DATA)
    check('C4 wording avoids the false-absence regexes',
          'not found' not in res4['error'].lower()
          and 'does not exist' not in res4['error'].lower()
          and 'no logs' not in res4['error'].lower())

    print('\n=== CASE 5: log reads DENIED (must not read as "no logs") ===')
    res5 = fetch_glue_job_runs('job-e', '2026-08-12',
                               glue_client=_StubGlue([[_mk('d2', 'FAILED', 1),
                                                       _mk('d1', 'SUCCEEDED', 2)]]),
                               logs_client=_StubLogs('denied'))
    print('  statuses:', [(r['run_id'], r['log_fetch_status']) for r in res5['runs']])
    print('  errors  :', [(e['code'], e['operation']) for e in res5['log_fetch_errors']])
    print('  visibility:', res5['log_fetch_summary']['log_visibility'])
    check('C5 per-run ACCESS_DENIED',
          all(r['log_fetch_status'] == LOG_ACCESS_DENIED for r in res5['runs']))
    check('C5 top-level log_fetch_errors populated', len(res5['log_fetch_errors']) == 4)
    check('C5 visibility DEGRADED',
          res5['log_fetch_summary']['log_visibility'].startswith('DEGRADED'))
    check('C5 run facts still returned', res5['success'] is True and len(res5['runs']) == 2)

    print('\n=== CASE 6: unexpected log exception -> FETCH_ERROR, never silence ===')
    res6 = fetch_glue_job_runs('job-f', '2026-08-12',
                               glue_client=_StubGlue([[_mk('e1', 'FAILED', 1)]]),
                               logs_client=_StubLogs('boom'))
    print('  statuses:', [(r['run_id'], r['log_fetch_status']) for r in res6['runs']])
    print('  errors  :', [(e['code'], e['message']) for e in res6['log_fetch_errors']])
    check('C6 FETCH_ERROR', res6['runs'][0]['log_fetch_status'] == LOG_FETCH_ERROR)
    check('C6 error carries the cause',
          res6['log_fetch_errors'] and res6['log_fetch_errors'][0]['code'] == 'RuntimeError')

    print('\n=== CASE 7: IAM denial on GetJobRuns is CONFIG, not a finding ===')
    class _DeniedGlue:
        def get_job_runs(self, **kwargs):
            raise ClientError({'Error': {'Code': 'AccessDeniedException',
                                         'Message': 'no'}}, 'GetJobRuns')
    res7 = fetch_glue_job_runs('job-g', '2026-08-12',
                               glue_client=_DeniedGlue(), logs_client=_StubLogs('ok'))
    print('  error   :', res7['error'])
    check('C7 fault_class CONFIG', res7['fault_class'] == FAULT_CONFIG)
    check('C7 avoids "not found"/"no logs" phrasing',
          'not found' not in res7['error'].lower() and 'no logs' not in res7['error'].lower())

    class _NoCredsGlue:
        def get_job_runs(self, **kwargs):
            raise NoCredentialsError()
    res7b = fetch_glue_job_runs('job-g2', '2026-08-12',
                                glue_client=_NoCredsGlue(), logs_client=_StubLogs('ok'))
    print('  no-creds:', res7b['error'])
    check('C7b absent credentials are a CONFIG fault, not a finding',
          res7b['fault_class'] == FAULT_CONFIG and res7b['success'] is False)

    class _ThrottledGlue:
        def get_job_runs(self, **kwargs):
            raise ClientError({'Error': {'Code': 'ThrottlingException',
                                         'Message': 'slow down'}}, 'GetJobRuns')
    res7c = fetch_glue_job_runs('job-g3', '2026-08-12',
                                glue_client=_ThrottledGlue(), logs_client=_StubLogs('ok'))
    check('C7c other Glue API errors are CONFIG faults',
          res7c['fault_class'] == FAULT_CONFIG)

    print('\n=== CASE 8: pagination + non-terminal run + bad date ===')
    pages = [[_mk('p3', 'RUNNING', 0), _mk('p2', 'FAILED', 1)], [_mk('p1', 'SUCCEEDED', 2)]]
    stub = _StubGlue(pages)
    res8 = fetch_glue_job_runs('job-h', '2026-08-12', glue_client=stub,
                               logs_client=_StubLogs('ok'))
    print('  pages   :', stub.calls, '| returned:',
          [(r['run_id'], r['log_fetch_status']) for r in res8['runs']])
    check('C8 paginated to reach the success', stub.calls == 2)
    check('C8 spans both pages', [r['run_id'] for r in res8['runs']] == ['p3', 'p2', 'p1'])
    check('C8 RUNNING run is NOT_TERMINAL',
          res8['runs'][0]['log_fetch_status'] == LOG_NOT_TERMINAL)
    res9 = fetch_glue_job_runs('job-h', 'not-a-date', glue_client=_StubGlue([[]]),
                               logs_client=_StubLogs('ok'))
    check('C8 malformed date is CONFIG fault', res9['fault_class'] == FAULT_CONFIG)

    print('\n=== CASE 9: pure selector edge cases ===')
    s = select_runs_through_last_success([])
    check('C9 empty list -> NO_RUN_HISTORY', s['reason'] == SELECTION_NO_RUN_HISTORY)
    unordered = [_mk('u1', 'SUCCEEDED', 5), _mk('u3', 'FAILED', 1), _mk('u2', 'FAILED', 3)]
    s2 = select_runs_through_last_success(unordered)
    check('C9 sorts defensively newest-first',
          [r['Id'] for r in s2['runs']] == ['u3', 'u2', 'u1'])
    no_start = [{'Id': 'q1', 'JobRunState': 'WAITING'}, _mk('u9', 'SUCCEEDED', 1)]
    s3 = select_runs_through_last_success(no_start)
    check('C9 counts runs lacking StartedOn instead of dropping them silently',
          s3['skipped_no_start_time'] == 1)
    s4 = select_runs_through_last_success([_mk('n1', 'SUCCEEDED', 0)])
    check('C9 newest-run-succeeded -> 0 since success', s4['runs_since_last_success'] == 0)

    print('\n=== CASE 10: emitted prose vs the workflow evaluator ===')
    # The consumer of this script is an agent, and rca-phase1-investigation-loop.js runs
    # regexes over emitted prose. A sentence here can therefore silently retire a step or,
    # worse, declare the ticket fixed. This mirror of those patterns is a WORDING GUARD, not a
    # spec. Its noLogsFound and notFound entries mirror evaluateInvestigationResult's patterns and
    # must be re-synced if those change. alreadyFixed has no workflow counterpart - that function
    # states there is no already-fixed classification - so the list as a whole is not verbatim and
    # that entry is not re-synced against anything; it is kept because the same prose is quoted
    # into the report, where declaring the ticket fixed is the worse failure.
    #
    # LOAD-BEARING EVEN THOUGH trace-<tag>-writer-runs-<n> IS CLASSIFIED FROM THIS SCRIPT'S JSON.
    # That step reads the relayed `success` / `fault_class` / `selection.reason` / `log_visibility`
    # fields through classifyGlueRunsResult, so a paraphrase cannot decide its outcome - but these
    # same sentences are quoted into the report, and the evaluator still runs over every other step
    # type's prose.
    import re as _re
    workflow_patterns = [
        ('noLogsFound', r'no logs? (found|available|exist)|s3.*returned zero|'
                        r'no job directories|log.*not available'),
        ('alreadyFixed', r'already fixed|resolved|deployed|issue.*complete'),
        ('notFound', r'not found|does not exist|cannot find|table.*not exist'),
    ]
    # Verbatim from the workflow. NOT in the "must not trip" list above: this one is the
    # CORRECT destination for the IAM sentences below, so it is asserted positively instead.
    IAM_DENIED_PATTERN = (
        r'\baccessdeniedexception\b|\bnot authorized to perform\b|'
        r'\biam\b[^.\n]{0,60}\b(refus\w*|den(y|ies|ied)|grant\b)|'
        r'\b(access|permission)\s+denied\b[^.\n]{0,60}\b(glue|cloudwatch|s3|athena|sts|aws|iam)\b|'
        r'\b(glue|cloudwatch|logs|s3|sts|iam):[A-Za-z]+\b[^.\n]{0,60}'
        r'\b(den(y|ied)|refus\w*|not authorized)\b'
    )
    PERMISSION_DENIED_PATTERN = (
        r'permission denied|access denied|insufficient privileges|does not have .* privilege'
    )

    def offending(text):
        return [name for name, pat in workflow_patterns if _re.search(pat, text, _re.I)]

    emitted = []
    for res_obj in (res, res2, res2b, res3, res3b, res4, res5, res6,
                    res7, res7b, res7c, res8, res9):
        sel_obj = res_obj.get('selection') or {}
        for text in (res_obj.get('error'), sel_obj.get('summary'),
                     (res_obj.get('log_fetch_summary') or {}).get('log_visibility')):
            if text:
                emitted.append(text)
    for text in emitted:
        hits = offending(text)
        if hits:
            print(f'    OFFENDS {hits}: {text[:120]}')
    check('C10 no emitted sentence trips noLogsFound / alreadyFixed / notFound',
          not any(offending(t) for t in emitted),
          f'{sum(1 for t in emitted if offending(t))} of {len(emitted)} strings')
    print(f'  checked {len(emitted)} emitted string(s)')

    # THE IAM SENTENCE HAS A CORRECT DESTINATION, so it is asserted POSITIVELY rather than
    # merely kept clear of the wrong buckets: `iamDenied` is the branch that says "requires an
    # IAM grant", and it is the most actionable fault this script can report.
    check('C10b the IAM refusal sentence trips iamDenied',
          bool(_re.search(IAM_DENIED_PATTERN, res7['error'], _re.I)), res7['error'][:120])
    check('C10b the IAM refusal sentence does NOT trip generic permissionDenied '
          '(which routes to recreate_blocked_objects)',
          not _re.search(PERMISSION_DENIED_PATTERN, res7['error'], _re.I), res7['error'][:120])
    check('C10b the no-credentials sentence is not an IAM denial (it is an absent credential)',
          not _re.search(IAM_DENIED_PATTERN, res7b['error'], _re.I), res7b['error'][:120])
    # The per-run log denial travels as a STATUS, not as prose - but the visibility sentence is
    # quoted, so it must not read as an absence of logs.
    check('C10b DEGRADED visibility does not read as an absence of logs',
          not offending(res5['log_fetch_summary']['log_visibility']),
          res5['log_fetch_summary']['log_visibility'])

    print('\n=== CASE 11: --out and the CLI contract ===')
    job, date, out, err = parse_cli_args(['job-x', '2026-08-12'])
    check('C11 two positionals parse with no --out',
          (job, date, out, err) == ('job-x', '2026-08-12', None, None), str((job, date, out, err)))
    job, date, out, err = parse_cli_args(['job-x', '2026-08-12', '--out', 'a/b/c.json'])
    check('C11 --out PATH parses', (out, err) == ('a/b/c.json', None), str((out, err)))
    job, date, out, err = parse_cli_args(['--out=a/b.json', 'job-x', '2026-08-12'])
    check('C11 --out=PATH parses in any position',
          (job, date, out, err) == ('job-x', '2026-08-12', 'a/b.json', None), str((job, date, out, err)))
    check('C11 --out with no value is refused, not swallowed',
          parse_cli_args(['job-x', '2026-08-12', '--out'])[3] is not None)
    check('C11 --out followed by another flag is refused',
          parse_cli_args(['job-x', '2026-08-12', '--out', '--force'])[3] is not None)
    check('C11 an unknown flag is REFUSED rather than taken as a positional',
          parse_cli_args(['job-x', '2026-08-12', '--outt', 'a.json'])[3] is not None)
    check('C11 a missing date is refused', parse_cli_args(['job-x'])[3] is not None)
    check('C11 a third positional is refused (a flag typo eaten as an argument)',
          parse_cli_args(['job-x', '2026-08-12', 'extra'])[3] is not None)

    import tempfile as _tempfile
    with _tempfile.TemporaryDirectory() as _tmp:
        target = os.path.join(_tmp, 'nested', 'deeper', 'glue-runs-job-a-2026-08-12.json')
        werr = write_out(res, target)
        check('C11 write_out creates parent directories and succeeds', werr is None, str(werr))
        with open(target, encoding='utf-8') as fh:
            round_trip = json.load(fh)
        check('C11 the artifact round-trips the fields the workflow classifies from',
              round_trip['success'] is True
              and round_trip['selection']['reason'] == SELECTION_SUCCESS_FOUND
              and round_trip['log_fetch_summary']['log_visibility'].startswith('INTACT'),
              str(round_trip.get('selection', {}).get('reason')))
        # A write failure must be REPORTED, never silent - and must not be raised, because the
        # run history was read and a failed cache write is waste, not a wrong finding.
        bad = write_out(res, os.path.join(target, 'cannot', 'nest', 'under', 'a', 'file.json'))
        check('C11 an unwritable path returns an error string instead of raising',
              isinstance(bad, str) and bad, str(bad))

    print('\n=== CASE 12: stream listing pages by name; partial reads are flagged ===')

    class _PagedLogs(_StubLogs):
        """15 streams, returned in NAME order a page at a time, as the API does with a
        prefix. The newest stream sorts last by name."""

        def describe_log_streams(self, **kwargs):
            prefix = kwargs['logStreamNamePrefix']
            names = [f'{prefix}_g-{n:02d}' for n in range(15)]
            start = int(kwargs.get('nextToken') or 0)
            limit = kwargs.get('limit') or 50
            page = [{'logStreamName': n, 'lastEventTimestamp': 100 + k}
                    for k, n in enumerate(names)][start:start + limit]
            out = {'logStreams': page}
            if start + limit < len(names):
                out['nextToken'] = str(start + limit)
            return out

    logs12, status12, detail12, _ = fetch_run_logs(_PagedLogs(), 'jr_x', '/aws-glue/jobs', 100, [])
    read12 = [entry['log_stream'] for entry in logs12]
    check('C12 the newest stream is read even when it sorts past the first page',
          'jr_x_g-14' in read12, str(read12))

    class _ManyPages(_StubLogs):
        def describe_log_streams(self, **kwargs):
            start = int(kwargs.get('nextToken') or 0)
            return {'logStreams': [{'logStreamName': f'jr_y_{start}', 'lastEventTimestamp': start}],
                    'nextToken': str(start + 1)}

    _, _, detail12b, _ = fetch_run_logs(_ManyPages(), 'jr_y', '/aws-glue/jobs', 100, [])
    check('C12 a listing cut at MAX_STREAM_PAGES is recorded, not silent',
          any(d.get('outcome') == LOG_SKIPPED_BUDGET and 'were not listed' in d.get('note', '')
              for d in detail12b), str(detail12b[:2]))
    first = res['runs'][0]
    check('C12 a run whose /output group was budget-skipped is OK but flagged partial',
          first['log_fetch_status'] == LOG_OK and first.get('log_fetch_partial') is True,
          str((first['log_fetch_status'], first.get('log_fetch_partial'))))

    print('\n' + ('ALL SELFTESTS PASSED' if not failures
                  else f'{len(failures)} FAILED: {failures}'))
    return 0 if not failures else 1


if __name__ == '__main__':
    if len(sys.argv) >= 2 and sys.argv[1] == '--selftest':
        sys.exit(_selftest())

    job_name, date_range, out_path, cli_error = parse_cli_args(sys.argv[1:])
    if cli_error:
        # Emitted as the SAME structured shape every other fault uses, on stdout as well as
        # stderr, so a caller that only reads stdout still gets a machine-readable answer
        # instead of an empty document it has to guess about.
        payload = {
            'success': False,
            'error': f'Unable to run the Glue run-history fetch: {cli_error}',
            'fault_class': FAULT_CONFIG
        }
        print(json.dumps(payload, indent=2))
        print(json.dumps(payload), file=sys.stderr)
        sys.exit(EXIT_CONFIG_FAULT)

    result = fetch_glue_job_runs(job_name, date_range)

    if out_path:
        result['out_path'] = out_path
        write_error = write_out(result, out_path)
        if write_error:
            result['out_write_error'] = write_error
            print(f'Unable to write the run-history artifact to {out_path}: {write_error}',
                  file=sys.stderr)
            # Re-written into the file is impossible here (the write is what failed), so the
            # error only travels on stdout - which is what the agent relays.

    # Output JSON to stdout
    print(json.dumps(result, indent=2))

    if result['success']:
        sys.exit(EXIT_OK)
    sys.exit(EXIT_CONFIG_FAULT if result.get('fault_class') == FAULT_CONFIG else EXIT_NO_DATA)
