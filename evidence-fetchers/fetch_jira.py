#!/usr/bin/env python3
"""
Fetch JIRA ticket data via REST API (not MCP).
Returns structured JSON for RCA workflow.

Usage:
    python fetch_jira.py PROJ-2899 --evidence-root <dir> --run-stamp <stamp>
    python fetch_jira.py PROJ-2899                 # metadata to stdout, no bytes on disk

Config: evidence-config.json (copy evidence-config.json.example; or set $EVIDENCE_CONFIG)
    jira.baseUrl      JIRA base URL ($JIRA_URL overrides)
    jira.projectKeys  keys allowed in the linked-ticket scan
    jira.tokenEnv     env var holding the bearer token (default JIRA_PERSONAL_TOKEN)
    $JIRA_SSL_VERIFY=false disables TLS verification.
Requires: pip install requests  (extract-msg and beautifulsoup4 for .msg attachments)

Output: a JSON status line to stdout when a destination is given (the document itself
goes to <evidence-root>/<TICKET>-<run-stamp>/issue.json), the whole document to stdout
otherwise. See main() for the layout and for why --run-stamp is not optional.
"""

import os
import re
import sys
import json
import requests
from datetime import datetime, timezone
from pathlib import Path

# CWD is usually not this directory, so anchor sibling imports on __file__.
sys.path.insert(0, str(Path(__file__).resolve().parent))

# project_keys() is the allow-list that makes the linked-ticket scan mean something - see
# _ticket_pattern() below.
from evidence_config import ConfigError, jira_credentials, project_keys  # noqa: E402

class CredentialsError(RuntimeError):
    """Credentials could not be loaded, carrying the reason that actually occurred."""


def load_credentials():
    """
    JIRA URL from evidence-config.json (or $JIRA_URL); token from the env var the config names
    (default $JIRA_PERSONAL_TOKEN). Raises CredentialsError naming the fault.
    """
    try:
        creds = jira_credentials()
    except ConfigError as exc:
        raise CredentialsError(str(exc)) from exc
    if not creds['url']:
        raise CredentialsError('no JIRA URL: set jira.baseUrl in evidence-config.json or $JIRA_URL')
    if not creds['token']:
        raise CredentialsError(f"no JIRA token: set ${creds['token_env']}")
    return creds

# Attachment download policy.
#
# Images and data files ARE evidence: a ticket that says "see below highlighted
# information" with three PNGs is unanalysable from metadata alone. But an
# unbounded download from a ticket is a hazard, so two gates apply.
#
# MIME allowlist - only types an agent can actually read. Deliberately excludes
# text/html: on these tickets an .html attachment is a PRIOR RCA REPORT, and
# feeding a previous conclusion back in as evidence is circular.
ATTACHMENT_MIME_ALLOW = (
    'image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/bmp',
    'text/plain', 'text/csv', 'application/json', 'application/pdf',
)

# Extension allowlist, consulted WHATEVER MIME JIRA reports.
#
# The clarification thread on a ticket is frequently the only place the requirement is
# stated, and evidence that is never examined cannot be judged untrustworthy; it is simply
# absent while the run reads as complete. An Outlook export arrives labelled
# `application/octet-stream` from one client and `application/vnd.ms-outlook` from another,
# and WHICH label arrives is a property of the uploading client rather than of the
# evidence - so neither a MIME allowlist nor an "uninformative MIME" test can decide this,
# and the extension is consulted unconditionally.
#
# Extension is trusted ONLY to decide whether to download. What makes this safe is
# that the bytes are then handed to a PARSER (extract_msg_evidence for .msg) or to the
# agent's Read tool, which renders an image or PDF and never executes it; an office
# document is stored for a human to open and is reported by phase 1 as not
# machine-readable. A file that is not really what its name says fails to parse or render
# and is reported as such. The size cap and stream cap below still apply, and
# ATTACHMENT_MIME_DENY still overrules the extension.
#
# WHY THE LIST IS THIS WIDE (2026-09-03): a run must examine ALL of a ticket's evidence -
# a screenshot labelled application/octet-stream by one client, a PDF export, a CSV of the
# rows in question - and an attachment that is never fetched is evidence that is missing
# while the run reads as complete. What is not fetched is recorded per attachment in
# skip_reason, and phase 1 lists it as not examinable.
#
# MATCHED AGAINST THE SANITISED NAME, not the raw JIRA filename - download_attachments()
# derives the extension from the very string it writes to disk, so an entry here is a
# statement about the file that will exist. Lower-case with the dot, because that is what
# Path(...).suffix.lower() produces.
ATTACHMENT_EXT_ALLOW = (
    '.msg',
    '.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp',
    '.pdf', '.txt', '.csv', '.json', '.log', '.md',
    '.xlsx', '.xls', '.docx', '.doc', '.pptx',
)

# MIME types that NO extension may re-admit. Not a mirror of the allowlist's absences -
# these are the types whose exclusion is a decision rather than an omission.
#
# text/html is here because on these tickets an .html attachment is a PRIOR RCA REPORT,
# and feeding a previous conclusion back in as evidence is circular. Widening the
# extension gate above must not reach it, so a file named `thread.msg` served as
# text/html is still skipped: the deny check runs first and does not care what the name
# claims.
ATTACHMENT_MIME_DENY = ('text/html',)

# ---------------------------------------------------------------------------
# LINKED-TICKET SCAN
# ---------------------------------------------------------------------------
#
# WHY THE SCAN EXISTS: a ticket whose only comment reads "once ticket PROJ-2816 is completed,
# will take up this ticket" carries the ONE fact that decides whether the issue is actionable
# in a reference to ANOTHER ticket. Without this scan that fact is reachable only through a
# JIRA MCP tool an investigation agent would have to hold and no gate could bound.
#
# _ticket_pattern() matches ONLY registry-declared project keys and returns None
# when none are declared. This is constrained to avoid matching version numbers.
#
# CONSTRAINED TO DECLARED PROJECT KEYS, BECAUSE THE SHAPE ALONE IS NOT ENOUGH. Two-to-ten
# letters, a hyphen, digits is the shape of a JIRA key and also of `UTF-8`, `ISO-8601`,
# `SHA-256`, `TLS-1`, `SQL-92` and `COVID-19`. Measured against one realistic sentence -
# "Encoding is UTF-8, dates ISO-8601, hash SHA-256, cipher TLS-1, spec SQL-92. Blocked by
# PROJ-2776." - a shape-only scan fills every slot of LINKED_ISSUE_MAX with junk, pushes the one
# real reference into `linked_issues_skipped`, and fires a live `GET /rest/api/2/issue/UTF-8`
# per junk match. The first-seen ordering the docstring below relies on is worthless when the
# competitors are version numbers.
#
# ANCHORING ON A DECLARED PREFIX IS ALSO WHAT MAKES CASE-INSENSITIVITY SAFE: `proj-2776` is
# found and `utf-8` still is not.
#
# THE KEYS COME FROM THE REGISTRY, resolved at runtime rather than written here.
# evidence_config.project_keys() reads jira.projectKeys from evidence-config.json.
def _ticket_pattern():
    """
    The compiled ticket pattern, or None when the registry declares no project keys.

    None is NOT a signal to fall back to matching by shape. Absence of an allow-list means the
    scan cannot distinguish a ticket from a version number, and re-admitting `UTF-8` as a ticket
    is a defect while losing the linked-ticket scan is a degradation. Callers report the
    degradation; see `linked_issues_note`.
    """
    global _TICKET_PATTERN_CACHE
    if _TICKET_PATTERN_CACHE is not _UNSET:
        return _TICKET_PATTERN_CACHE

    pattern = None
    try:
        keys = project_keys()
        if keys:
            alternation = '|'.join(re.escape(k) for k in keys)
            pattern = re.compile(rf'\b(?:{alternation})-\d+\b', re.IGNORECASE)
    except Exception:
        # An unreadable registry must not stop a fetch: the PRIMARY ticket was named on the
        # command line and needs no pattern. Only the linked-ticket scan degrades.
        pattern = None

    _TICKET_PATTERN_CACHE = pattern
    return pattern


_UNSET = object()
_TICKET_PATTERN_CACHE = _UNSET

# ONE HOP ONLY, AND CAPPED.
#
# One hop: a linked ticket's own text is NOT rescanned. A comment thread that name-drops
# five tickets, each naming five more, is a breadth-first crawl of the tracker - and the
# second hop is almost never evidence about THIS issue.
#
# The cap is the bound on the first hop. It is deliberately small: the references that
# matter are the ones a human wrote into the description or a comment of the ticket under
# investigation, and there are rarely more than a handful. Anything past the cap is
# RECORDED in `linked_issues_skipped`, never silently dropped - the same
# no-silent-truncation rule `comments_truncated` follows.
LINKED_ISSUE_MAX = 5

# Cap on the response body quoted into an error message. An HTML error page can be large.
ERROR_BODY_MAX_CHARS = 500

# Per-file size cap. JIRA reports `size` before download, so an oversized file is
# skipped without ever being fetched.
ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024   # 10 MB


# Cap on the written filename. Long enough for a real Outlook subject line, short
# enough to stay clear of MAX_PATH once the run directory is prefixed.
ATTACHMENT_NAME_MAX = 120

# Longest trailing '.xxx' still treated as an extension when truncating. A "suffix"
# longer than this is part of the name, not a type - an email subject containing
# '. clarifications needed on allocation' must not be preserved at the stem's expense.
_MAX_EXT_LEN = 12


def _safe_attachment_name(filename, attachment_id):
    """
    Make a JIRA filename safe to write, PRESERVING ITS EXTENSION.

    JIRA filenames are user-supplied and may contain path separators, drive
    letters, or '..'. Keep only the basename, strip anything that is not
    conservatively safe, and prefix the attachment id so two files with the same
    name cannot collide.

    THE STEM IS TRUNCATED, NEVER THE SUFFIX, and that is the whole reason this function has
    more than one line. Truncating the prefixed name (`f"{id}_{base}"[:120]`) costs the
    extension of any original filename past roughly 114 characters, and Outlook exports
    routinely exceed that - JIRA names them from the subject, e.g. "Re_ PROJ-2776 _ Example -
    clarifications needed on the resource allocation figures for Q3 planning ....msg".

    A LOST EXTENSION FAILS SILENTLY, which is what makes it expensive. Nothing rejects a
    file whose extension was cut off - the bytes download and are recorded as
    `downloaded: True` - but extract_downloaded_messages() selects work with
    `local.lower().endswith('.msg')`, so the email is never parsed, no `msg_error` is set,
    and the run reports an attachment it collected and never read.
    """
    base = str(filename or 'unnamed').replace('\\', '/').split('/')[-1]
    base = re.sub(r'[^A-Za-z0-9._-]', '_', base).lstrip('.') or 'unnamed'

    stem, dot, ext = base.rpartition('.')
    if not dot or len(ext) + 1 > _MAX_EXT_LEN or not stem:
        stem, ext = base, ''         # no extension to protect
    else:
        ext = '.' + ext

    prefix = f"{attachment_id}_"
    keep = ATTACHMENT_NAME_MAX - len(prefix) - len(ext)
    if keep < 1:
        # The id and the extension alone fill the budget - only reachable with an
        # absurdly long attachment id, since JIRA's are short numerics. Both must survive:
        # the id is what makes the name unique and the extension is what makes the file
        # parseable, so the stem goes entirely and the result is allowed to exceed
        # ATTACHMENT_NAME_MAX rather than either of those being clipped.
        return f"{prefix}{ext}"
    return f"{prefix}{stem[:keep]}{ext}"


def download_attachments(attachments, creds, dest_dir):
    """
    Download allowlisted attachments to dest_dir, in place.

    Adds to each attachment dict:
      downloaded    - True/False
      local_path    - absolute path when the hook passes an absolute root
      bytes_written - size written (when downloaded)
      skip_reason   - why it was not downloaded (only when skipped)

    Never raises: a failed download degrades that one attachment and leaves the
    rest of the evidence intact.
    """
    dest = Path(dest_dir)
    headers = {'Authorization': f"Bearer {creds['token']}"}

    for att in attachments:
        mime = (att.get('mimeType') or '').lower()
        size = att.get('size') or 0
        url = att.get('content')

        if not url:
            att['downloaded'] = False
            att['skip_reason'] = 'no content URL in JIRA response'
            continue
        # An allowlisted EXTENSION is sufficient on its own, whatever MIME JIRA reports -
        # a .msg arrives labelled application/octet-stream from one client and
        # application/vnd.ms-outlook from another, and neither says anything about
        # whether the email is evidence. ATTACHMENT_MIME_DENY is checked FIRST so
        # text/html cannot be re-admitted by a filename.
        #
        # ONE NAME, DERIVED ONCE, USED BY BOTH THE GATE AND THE WRITE BELOW. Judging the RAW
        # JIRA filename while the file on disk takes its suffix from the SANITISED basename
        # (_safe_attachment_name replaces anything outside [A-Za-z0-9._-]) lets the two
        # disagree about what the attachment even is, in both directions:
        #
        #   'thread.msg '  raw ext '.msg ' misses ATTACHMENT_EXT_ALLOW over a TRAILING SPACE,
        #                  and the skip reads as a MIME problem - sending the reader to check
        #                  the content type of the one file that usually carries the
        #                  requirement.
        #   '.msg'         raw ext '.msg' passes, while the sanitised name has no suffix at
        #                  all (lstrip('.') leaves 'msg'), so the bytes land as '<id>_msg' and
        #                  extract_downloaded_messages() - which selects on
        #                  `local.lower().endswith('.msg')` - never parses them: downloaded
        #                  True, no msg_error, never read.
        #
        # Deriving both from the same string makes the disagreement unrepresentable: the
        # extension the gate judges IS the extension the file gets.
        safe_name = _safe_attachment_name(att.get('filename'), att.get('id'))
        ext = Path(safe_name).suffix.lower()
        ext_allowed = (ext in ATTACHMENT_EXT_ALLOW and mime not in ATTACHMENT_MIME_DENY)

        if mime in ATTACHMENT_MIME_DENY or (
                mime not in ATTACHMENT_MIME_ALLOW and not ext_allowed):
            att['downloaded'] = False
            # NAMES BOTH GATES, because either can be the one that refused and the reader
            # has to know which: a MIME-only sentence is accurate for an unreadable type and
            # actively misleading for a filename fault.
            reason = (f'not allowlisted: mimeType {mime or "unknown"}, '
                      f'extension {ext or "(none)"}')
            raw_name = str(att.get('filename') or '')
            raw_tail = ('.' + raw_name.rsplit('.', 1)[-1]) if '.' in raw_name else ''
            if raw_tail.lower() != ext:
                # THE POINT AT WHICH THE FILENAME, NOT THE MIME, IS THE FAULT. Said out
                # loud with both spellings, so 'thread.msg ' vs 'thread.msg_' is visible
                # rather than something the reader has to know this function does.
                reason += (
                    f' - JIRA filename {raw_name!r} ends {raw_tail!r}, which is written as '
                    f'{safe_name!r} (characters outside [A-Za-z0-9._-] are replaced), so '
                    f'the extension checked against ATTACHMENT_EXT_ALLOW is {ext or "(none)"}'
                )
            att['skip_reason'] = (
                'prior RCA report - excluded to avoid circular evidence'
                if mime == 'text/html' else reason
            )
            continue
        if size > ATTACHMENT_MAX_BYTES:
            att['downloaded'] = False
            att['skip_reason'] = f'size {size} exceeds cap {ATTACHMENT_MAX_BYTES}'
            continue

        try:
            dest.mkdir(parents=True, exist_ok=True)
            # The SAME name the gate judged, not a second call - see `safe_name` above.
            target = dest / safe_name
            resp = requests.get(url, headers=headers, verify=creds['verify_ssl'],
                                timeout=60, stream=True)
            if resp.status_code != 200:
                resp.close()
                att['downloaded'] = False
                att['skip_reason'] = f'HTTP {resp.status_code}'
                continue

            # Enforce the cap on the STREAM too, not just JIRA's reported size:
            # a wrong or absent `size` must not let an unbounded body through.
            written = 0
            over_cap = False
            with open(target, 'wb') as fh:          # binary: no newline translation
                for chunk in resp.iter_content(chunk_size=65536):
                    written += len(chunk)
                    if written > ATTACHMENT_MAX_BYTES:
                        over_cap = True
                        break
                    fh.write(chunk)
            resp.close()                            # also after a break at the cap

            if over_cap:
                target.unlink(missing_ok=True)
                att['downloaded'] = False
                att['skip_reason'] = (
                    f'stream exceeded cap {ATTACHMENT_MAX_BYTES} '
                    f'(JIRA reported {size})'
                )
            else:
                att['downloaded'] = True
                att['bytes_written'] = written
                att['local_path'] = target.as_posix()
        except Exception as exc:
            att['downloaded'] = False
            att['skip_reason'] = f'{type(exc).__name__}: {exc}'

    return attachments


def extract_downloaded_messages(attachments, dest_dir):
    """
    Parse every downloaded .msg into text an agent can read.

    WHY THIS IS NOT OPTIONAL: a .msg is an OLE compound document. Downloading the
    bytes is necessary but useless on its own - no agent can open one with Read. So
    the bytes are parsed here and the result is attached to the attachment record as
    `msg_evidence` (structured) and `msg_text` (the rendered form that goes into the
    prompt). Embedded files and inline images are written to
    <dest_dir>/<attachment>_extracted/ so a table or screenshot inside the email is
    reachable by path like any other attachment.

    Adds to each .msg attachment dict:
      msg_evidence      - the full structured extraction (metadata, chain, tables, ...)
      msg_text          - rendered text for prompt injection
      msg_extracted_dir - path to the extracted attachments directory (on success)
      msg_error         - why extraction failed (only on failure)

    Never raises: an unparseable email degrades that one attachment and leaves the
    rest of the evidence intact.
    """
    try:
        from extract_msg_evidence import extract_msg_file, render_for_agent
    except ImportError as exc:
        for att in attachments:
            if att.get('downloaded') and str(att.get('local_path', '')).lower().endswith('.msg'):
                att['msg_error'] = f'extract_msg_evidence unavailable: {exc}'
        return attachments

    for att in attachments:
        if not att.get('downloaded'):
            continue
        local = str(att.get('local_path') or '')
        if not local.lower().endswith('.msg'):
            continue

        try:
            inner_dir = Path(dest_dir) / (Path(local).stem + '_extracted')
            extracted = extract_msg_file(local, attachments_dir=inner_dir)
            if extracted.get('success'):
                att['msg_evidence'] = extracted
                att['msg_text'] = render_for_agent(extracted)
                att['msg_extracted_dir'] = inner_dir.as_posix()
            else:
                att['msg_error'] = extracted.get('error')
        except Exception as exc:
            att['msg_error'] = f'{type(exc).__name__}: {exc}'

    return attachments


# ---------------------------------------------------------------------------
# CHANGE TYPE (a JIRA CUSTOM FIELD)
# ---------------------------------------------------------------------------
#
# WHY IT IS CAPTURED: a generic /rca entry point has to decide WHICH workspace owns an
# issue, and Change Type is the field a human already fills in to say so. The value arrives
# in the issue response for free (there is no `fields=` parameter on that request), so
# capturing it costs no round trip - it only has to survive the explicit key whitelist in
# fetch_jira_issue.
#
# WHY IT IS RESOLVED BY NAME AND NEVER HARDCODED: a custom field is addressed as
# `customfield_NNNNN`, and that number is assigned PER JIRA INSTANCE. Writing the number
# into this file would make it an instance-specific constant.
# /rest/api/2/field is the instance's own name -> id map, so the NAME is the constant here
# and the id is data fetched at runtime.
CHANGE_TYPE_FIELD_NAME = 'Change Type'

# ONE LOOKUP PER PROCESS, not per ticket. fetch_jira_issue() runs once for the primary
# and once per linked ticket (up to LINKED_ISSUE_MAX + 1 calls), and the id cannot change
# mid-run. Keyed by base URL so a differently-configured instance is never served another
# one's id. A FAILED lookup is cached too: retrying it six times would multiply one
# outage into six round trips, for a field that is a routing hint and nothing more.
_CHANGE_TYPE_FIELD_CACHE = {}


def resolve_change_type_field_id(base_url, headers, verify_ssl):
    """
    Map the field NAME "Change Type" to this instance's customfield id.

    Returns (ids, error). `ids` is every field whose name matches, in the order the
    instance lists them - JIRA permits the same display name in more than one context,
    so this is a list rather than a single value. `error` is a human-readable reason
    when no id could be determined.

    NEVER RAISES. A routing hint is not worth failing an investigation over, so every
    failure path returns ([], reason) and the caller records the field as unresolved.
    """
    if base_url in _CHANGE_TYPE_FIELD_CACHE:
        return _CHANGE_TYPE_FIELD_CACHE[base_url]

    try:
        resp = requests.get(f'{base_url}/rest/api/2/field', headers=headers,
                            verify=verify_ssl, timeout=30)
        if resp.status_code != 200:
            outcome = ([], f'field catalogue returned HTTP {resp.status_code}')
        else:
            wanted = CHANGE_TYPE_FIELD_NAME.strip().casefold()
            ids = [f.get('id') for f in resp.json()
                   if isinstance(f, dict) and f.get('id')
                   and str(f.get('name') or '').strip().casefold() == wanted]
            outcome = (ids, None if ids else
                       f'no field named "{CHANGE_TYPE_FIELD_NAME}" exists on this instance')
    except Exception as exc:
        outcome = ([], f'field catalogue lookup failed: {type(exc).__name__}: {exc}')

    _CHANGE_TYPE_FIELD_CACHE[base_url] = outcome
    return outcome


def coerce_option_value(raw):
    """
    Flatten whatever a JIRA field holds into a plain string, or None.

    Change Type is a single-select today, which arrives as
    {"self": ..., "value": "Example App", "id": "10001", ...}. Handled
    alongside it: plain strings, cascading selects ({"value":..,"child":{"value":..}})
    and multi-selects (a list). Anything else yields None rather than a str() of a dict,
    so a report can never print '{"self": "...' as a change type.

    BLANK COLLAPSES TO None. An empty or whitespace-only string in a report reads as a
    value that was checked and found blank; the caller marks it as absent instead.
    """
    if isinstance(raw, str):
        return raw.strip() or None
    if isinstance(raw, dict):
        parts = []
        node = raw
        for _ in range(4):                      # bound the cascade walk
            if not isinstance(node, dict):
                break
            label = node.get('value') or node.get('name')
            if isinstance(label, str) and label.strip():
                parts.append(label.strip())
            node = node.get('child')
        return ' - '.join(parts) or None
    if isinstance(raw, (list, tuple)):
        return ', '.join(v for v in (coerce_option_value(i) for i in raw) if v) or None
    return None


def extract_change_type(fields, base_url, headers, verify_ssl):
    """
    Read Change Type off an already-fetched issue's `fields` map.

    Returns the keys to merge into result['issue']. ABSENCE IS EXPLICIT: `changeType` is
    None and never '', and `changeTypeStatus` says which kind of nothing it is, so a
    report cannot imply a value was present when it was not:

      present    - a real value, in changeType
      not_set    - the field is known, but this ticket carries no value for it
      unresolved - the id could not be determined at all; changeTypeNote says why

    `changeTypeNote` is set only when the status is not `present`, following the same
    convention as comments_truncation_note above.
    """
    ids, error = resolve_change_type_field_id(base_url, headers, verify_ssl)
    if not ids:
        return {
            'changeType': None,
            'changeTypeStatus': 'unresolved',
            'changeTypeFieldId': None,
            'changeTypeNote': (
                f'Could not resolve custom field "{CHANGE_TYPE_FIELD_NAME}": '
                f'{error or "unknown reason"}. No routing signal is available from this '
                f'ticket; the rest of the evidence is unaffected.'
            ),
        }

    # First id that actually carries a value wins, so a duplicate display name whose
    # other context is empty on this ticket cannot mask the populated one.
    for fid in ids:
        value = coerce_option_value(fields.get(fid))
        if value is not None:
            return {'changeType': value, 'changeTypeStatus': 'present',
                    'changeTypeFieldId': fid}

    return {
        'changeType': None,
        'changeTypeStatus': 'not_set',
        'changeTypeFieldId': ids[0],
        'changeTypeNote': (
            f'"{CHANGE_TYPE_FIELD_NAME}" ({", ".join(ids)}) is not populated on this '
            f'ticket. This is an ABSENT value, not an empty one - do not report it as '
            f'a change type of "".'
        ),
    }


# The per-request read timeout for the issue fetch, and the number in the timeout
# message. One constant, so the two cannot disagree about what was waited for.
ISSUE_TIMEOUT_SECONDS = 30


def _named(node, key='name'):
    """
    `node[key]` when node is a dict, else None. Never raises.

    WHY THIS IS NOT `fields.get('status', {}).get('name')`. That idiom's `{}` default
    applies ONLY WHEN THE KEY IS ABSENT. JIRA sends the key PRESENT AND null in ordinary
    situations - `status` on a rare workflow state, `issuetype` on a deleted scheme, and
    `author` on a comment written by a since-deleted user - and `None.get` raises
    AttributeError.

    THE COST OF THAT AttributeError IS THE WHOLE TICKET, NOT THE FIELD: it is caught by the
    broad `except Exception` at the end of fetch_jira_issue(), which sets
    success: False / 'Unexpected error: ...', so the hook proceeds with NO ticket evidence at
    all because one comment's author was null. Guarded here, in one place, rather than by a
    fourth copy of the `if fields.get(...)` idiom.
    """
    return node.get(key) if isinstance(node, dict) else None


def fetch_jira_issue(ticket_id, creds, retry_timeout=False):
    """
    Fetch JIRA issue, comments, and attachments via REST API.

    retry_timeout - retry the ISSUE request once if it times out. Off by default and
    passed only for the PRIMARY ticket; see the retry loop below for why linked tickets
    and attachments deliberately do not get it.
    """

    result = {
        'success': False,
        'ticket_id': ticket_id,
        # GENUINELY UTC, not local time wearing a 'Z'. Everything else in this pipeline is
        # UTC (run stamps, state directory names, the Glue windows evidence is correlated
        # against), so a `datetime.now().isoformat() + 'Z'` here puts this document's own
        # timestamp out by the machine's offset from the run directory it is written into -
        # four hours, on this machine. timezone.utc rather than the deprecated utcnow(),
        # which returns a NAIVE datetime and is the same trap.
        'fetched_at': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
        'issue': None,
        'comments': [],
        'attachments': [],
        'error': None
    }

    if not creds or not creds['url'] or not creds['token']:
        result['error'] = 'Missing JIRA credentials (see evidence-config.json / $JIRA_PERSONAL_TOKEN)'
        return result

    base_url = creds['url'].rstrip('/')
    headers = {
        'Authorization': f"Bearer {creds['token']}",
        'Content-Type': 'application/json'
    }
    verify_ssl = creds['verify_ssl']

    # Step 1: Fetch main issue
    try:
        issue_url = f"{base_url}/rest/api/2/issue/{ticket_id}"

        # ONE RETRY, ON TIMEOUT, FOR THE PRIMARY ISSUE ONLY.
        #
        # WHY AT ALL: a timeout is not a block. When this request times out the hook prints
        # "Proceeding WITHOUT ticket evidence" and the investigation runs on no ticket -
        # the most expensive possible outcome for the cheapest possible fault, and JIRA
        # answering in 31 seconds once is not a reason to lose the evidence the whole run
        # turns on.
        #
        # WHY ONLY HERE, AND ONLY ONCE. Retries are per-request, and this is the one request
        # nothing else can substitute for. Attachments already degrade per file with a
        # skip_reason and the metadata survives; linked tickets already record a failure
        # per ticket, and retrying each of up to LINKED_ISSUE_MAX of them would turn ONE
        # outage into ten round trips against an instance that is already slow. Only a
        # TIMEOUT is retried - an HTTP status, a connection refusal or a bad JSON body are
        # answers, and repeating the request cannot change them.
        attempts = 2 if retry_timeout else 1
        issue_resp = None
        for attempt in range(1, attempts + 1):
            try:
                issue_resp = requests.get(issue_url, headers=headers, verify=verify_ssl,
                                          timeout=ISSUE_TIMEOUT_SECONDS)
                break
            except requests.exceptions.Timeout:
                if attempt >= attempts:
                    raise
                # Recorded, not silent: a fetch that needed a second attempt is a fact
                # about the instance, and a report citing this evidence should be able to
                # see that the run nearly had none.
                result['issue_fetch_retried'] = (
                    f'attempt {attempt} timed out after {ISSUE_TIMEOUT_SECONDS}s; retried'
                )

        if issue_resp.status_code != 200:
            body = issue_resp.text
            if len(body) > ERROR_BODY_MAX_CHARS:
                body = body[:ERROR_BODY_MAX_CHARS] + f'... [{len(body)} chars, truncated]'
            result['error'] = f"JIRA API error: {issue_resp.status_code} - {body}"
            return result

        issue_data = issue_resp.json()

        # Extract issue fields
        fields = issue_data.get('fields', {})
        result['issue'] = {
            'key': issue_data.get('key'),
            'summary': clean_text(fields.get('summary')),
            'description': clean_text(fields.get('description')),
            # _named() rather than .get('status', {}).get('name'): a PRESENT-BUT-null status
            # raises AttributeError through that idiom and costs the entire ticket. Same for
            # issueType below and for each comment's author.
            'status': _named(fields.get('status')),
            'priority': fields.get('priority', {}).get('name') if fields.get('priority') else None,
            'created': fields.get('created'),
            'updated': fields.get('updated'),
            'reporter': {
                'name': fields.get('reporter', {}).get('name'),
                'displayName': fields.get('reporter', {}).get('displayName')
            } if fields.get('reporter') else None,
            'assignee': {
                'name': fields.get('assignee', {}).get('name'),
                'displayName': fields.get('assignee', {}).get('displayName')
            } if fields.get('assignee') else None,
            'labels': fields.get('labels', []),
            'issueType': _named(fields.get('issuetype'))
        }

        # Step 1b: Change Type - the routing signal for a generic /rca entry point.
        # ADDITIVE ONLY: this merges new keys alongside the whitelist above and renames
        # nothing, so consumers keep
        # reading key/summary/description/status/priority exactly as before.
        #
        # extract_change_type() cannot raise, so a JIRA that will not name its own custom
        # fields costs this fetch nothing: `success` stays True and the field is marked
        # explicitly unresolved.
        result['issue'].update(
            extract_change_type(fields, base_url, headers, verify_ssl)
        )

        # Step 2: Extract comments (already in issue response).
        # `or {}` / `or []` for the same reason as _named(): the key can be present and
        # null, and `.get` on None loses the ticket.
        comments_data = (fields.get('comment') or {}).get('comments') or []
        for comment in comments_data:
            result['comments'].append({
                'id': comment.get('id'),
                # A comment from a DELETED JIRA user arrives with author present and null.
                # Unguarded, that one comment loses the whole ticket - see _named().
                'author': _named(comment.get('author'), 'displayName'),
                'created': comment.get('created'),
                'body': clean_text(comment.get('body'))
            })

        # Step 3: Extract attachments (already in issue response)
        attachments_data = fields.get('attachment') or []
        for attachment in attachments_data:
            result['attachments'].append({
                'id': attachment.get('id'),
                'filename': attachment.get('filename'),
                'mimeType': attachment.get('mimeType'),
                'size': attachment.get('size'),
                'created': attachment.get('created'),
                # Same present-but-null shape as the comment author above: an attachment
                # uploaded by a since-deleted user. Rarer than a deleted commenter and no
                # less fatal - see _named().
                'author': _named(attachment.get('author'), 'displayName'),
                # `content` is the authenticated download URL. Needed by
                # download_attachments(); harmless to keep for provenance.
                'content': attachment.get('content')
            })

        # Step 3b: Record whether the API truncated comments. JIRA caps the inline
        # comment array (maxResults); without this check a ticket with more
        # comments than the cap would silently lose the tail, and the report would
        # look complete. Surfaced rather than paginated so the gap is visible.
        comment_block = fields.get('comment') or {}
        total = comment_block.get('total')
        returned = len(result['comments'])
        result['comments_total'] = total
        result['comments_truncated'] = bool(
            isinstance(total, int) and total > returned
        )
        if result['comments_truncated']:
            result['comments_truncation_note'] = (
                f'JIRA returned {returned} of {total} comments '
                f'(maxResults={comment_block.get("maxResults")}). '
                f'The remainder was NOT fetched.'
            )

        result['success'] = True

    except requests.exceptions.Timeout:
        attempted = 2 if retry_timeout else 1
        result['error'] = (
            f'JIRA API timeout ({ISSUE_TIMEOUT_SECONDS}s'
            + (f' x {attempted} attempts)' if attempted > 1 else ')')
        )
    except requests.exceptions.ConnectionError as e:
        result['error'] = f'Connection error: {str(e)}'
    except requests.exceptions.RequestException as e:
        result['error'] = f'Request failed: {str(e)}'
    except json.JSONDecodeError as e:
        result['error'] = f'Invalid JSON response: {str(e)}'
    except Exception as e:
        result['error'] = f'Unexpected error: {str(e)}'

    return result

def find_linked_ticket_ids(result, primary_id=None, limit=LINKED_ISSUE_MAX):
    """
    Ticket IDs referenced by the PRIMARY ticket's own human-written text.

    PURE: takes the fetched payload, returns (to_fetch, skipped). No network, no
    ordering surprises - first-seen order is preserved so the reference nearest the top
    of the description wins a contested cap slot, which is where a human puts the one
    that matters.

    SCOPE IS DELIBERATELY NARROW - description and comment bodies only:
      - Attachment FILENAMES are excluded. "Re_ PROJ-2776 _ Example - clarifications
        needed.msg" names a ticket in an email SUBJECT, which is about a thread, not a
        dependency of this issue.
      - .msg BODY text is excluded. A forwarded chain cites every ticket anyone mentioned
        over a month (one attachment can cite tickets from several projects), so scanning it turns a
        one-hop lookup into a crawl of the tracker. The exclusion is RECORDED in
        `linked_issues_note` rather than left implicit.

    Returns (to_fetch, skipped) where skipped are the over-cap ids - reported, never
    silently dropped.
    """
    texts = [(result.get('issue') or {}).get('description') or '']
    texts += [c.get('body') or '' for c in result.get('comments') or []]

    pattern = _ticket_pattern()
    if pattern is None:
        # No declared project keys, so nothing can be recognised as a ticket without falling back
        # to matching by shape - which is what admitted UTF-8 and ISO-8601 as tickets. Report the
        # degradation (fetch_linked_issues writes it into linked_issues_note) rather than guessing.
        return [], []

    primary = (primary_id or result.get('ticket_id') or '').upper()
    seen = []
    for text in texts:
        for tid in pattern.findall(text):
            # UPPERCASED FOR COMPARISON AND FOR THE RETURN. The pattern is case-insensitive, so
            # 'proj-2776' and 'PROJ-2776' both match and must dedupe against each other - and the
            # value returned here becomes a REST path segment and an evidence directory name, so
            # one canonical spelling is what stops the same ticket being fetched twice.
            up = tid.upper()
            if up == primary or up in seen:
                continue
            seen.append(up)

    return seen[:limit], seen[limit:]


def fetch_linked_issues(result, creds, dest_dir=None, limit=LINKED_ISSUE_MAX):
    """
    Fetch the tickets referenced by the primary ticket, ONE HOP, in place.

    Sets on `result`:
      linked_issues          - one record per fetched ticket, each the full fetch_jira_issue()
                               result plus linked_from and attachments_dir or attachments_error
      linked_issues_skipped  - ids found but NOT fetched (over the cap)
      linked_issues_note     - what was scanned, what was not, and why

    FAIL-OPEN PER TICKET. A reference may be a typo, a ticket in a project this token
    cannot see, or a deleted issue. Each of those is recorded as an unsuccessful entry
    with its error and the loop continues: a bad link must never cost the primary
    evidence, which is the evidence the investigation actually turns on.

    Attachment handling is REUSED, not reimplemented - download_attachments() applies
    ATTACHMENT_MIME_DENY, ATTACHMENT_MIME_ALLOW, ATTACHMENT_EXT_ALLOW and the size cap;
    extract_downloaded_messages() parses .msg files. A linked ticket's clarification email is
    exactly as much evidence as the primary's. Bytes land under <dest_dir>/linked-<KEY>/ so
    provenance is visible in the path and nothing can collide with the primary's files.
    """
    to_fetch, skipped = find_linked_ticket_ids(result, result.get('ticket_id'), limit)

    result['linked_issues'] = []
    result['linked_issues_skipped'] = skipped
    _pattern = _ticket_pattern()
    if _pattern is None:
        _scanned = (
            'NOT SCANNED: the registry declares no JIRA project keys, so a reference cannot be '
            'distinguished from a version number - UTF-8, ISO-8601 and SHA-256 all have the shape '
            'of a ticket key. No linked tickets were looked for. '
        )
    else:
        _scanned = (
            f'Scanned the description and {len(result.get("comments") or [])} comment '
            f'body/bodies of {result.get("ticket_id")} for {_pattern.pattern} - case-insensitive '
            f'and constrained to the project keys the registry declares. '
        )

    if skipped:
        _cap = (f'CAP {limit} REACHED - {len(skipped)} reference(s) found but NOT fetched: '
                f'{", ".join(skipped)}.')
    else:
        _cap = f'{len(to_fetch)} reference(s) found, all fetched (cap {limit}).'

    result['linked_issues_note'] = (
        _scanned
        + 'ONE HOP only - linked tickets are not themselves rescanned. '
        + 'NOT scanned: attachment filenames, and .msg body text (a forwarded email '
          'chain cites unrelated tickets). '
        + _cap
    )

    for tid in to_fetch:
        try:
            linked = fetch_jira_issue(tid, creds)
        except Exception as exc:
            # fetch_jira_issue() catches its own exceptions, so reaching here means
            # something outside its net. Still per-ticket, still non-fatal.
            result['linked_issues'].append({
                'ticket_id': tid, 'success': False,
                'error': f'{type(exc).__name__}: {exc}',
                'issue': None, 'comments': [], 'attachments': [],
            })
            continue

        if linked.get('success') and linked.get('attachments') and dest_dir:
            att_dir = Path(dest_dir) / f'linked-{tid}'
            try:
                download_attachments(linked['attachments'], creds, att_dir)
                extract_downloaded_messages(linked['attachments'], att_dir)
                linked['attachments_dir'] = att_dir.as_posix()
            except Exception as exc:
                # Metadata is still evidence; degrade this ticket's bytes only.
                linked['attachments_error'] = f'{type(exc).__name__}: {exc}'

        elif linked.get('success') and not dest_dir:
            # Said per attachment, as main() does for the primary ticket.
            for a in linked.get('attachments') or []:
                a['downloaded'] = False
                a['skip_reason'] = ('no attachment directory: --no-attachments was passed, '
                                    'or no output location was given')

        linked['linked_from'] = result.get('ticket_id')
        result['linked_issues'].append(linked)

    return result


def clean_text(value):
    """
    Normalize JIRA rich text so it is safe for every downstream consumer.

    WHY THIS EXISTS: JIRA stores descriptions and comment bodies with Windows
    line endings, so raw values contain CR (0x0D). Those survive as `\\r\\n`
    escapes in JSON - valid, and json.load reads them back fine - but the moment
    an agent inlines that text into a generated script or a tool argument, the
    escapes become REAL control characters. Claude Code's permission layer then
    rejects the call with "script contains control characters that would be
    hidden in the approval dialog", which is opaque and hard to trace back here.

    Fix it once, at the point of capture:
      - CRLF and lone CR   -> LF   (keeps paragraph structure, drops 0x0D)
      - other C0 controls  -> dropped, EXCEPT tab and newline
      - NBSP (U+00A0)      -> plain space

    NOT an encoding fix. JIRA returns UTF-8 and requests decodes it correctly;
    characters like U+2013 (en dash) are real content and are preserved as-is. If
    they render as "?" in a terminal that is the console codepage, not the data.

    NBSP is different: it is INVISIBLE but is not a space, so a table cell that
    reads "dw_activity\\xa0" fails a string comparison against "dw_activity". JIRA
    rich text is full of them. Folding NBSP to a space keeps table/column names
    matchable downstream.
    """
    if not isinstance(value, str):
        return value
    text = value.replace('\r\n', '\n').replace('\r', '\n').replace(' ', ' ')
    return ''.join(ch for ch in text if ch in '\t\n' or ord(ch) >= 0x20)


USAGE = ('Usage: fetch_jira.py <TICKET-ID> --evidence-root <dir> --run-stamp <stamp> '
         '[--no-attachments]\n'
         '   or: fetch_jira.py <TICKET-ID> [--out <path>] [--no-attachments]')


def inline_image_refs(result):
    """
    ({name: local_path}, {name: [local_path, ...]}) for the !name! references in the
    description and comments. A name two downloaded attachments share goes in the second map
    with every candidate, because the reference alone does not say which file it means.
    """
    by_name = {}
    for a in result.get('attachments') or []:
        if a.get('downloaded'):
            by_name.setdefault(a.get('filename'), []).append(a.get('local_path'))
    refs, ambiguous = {}, {}
    for text in [(result.get('issue') or {}).get('description') or ''] + \
                [c.get('body') or '' for c in result.get('comments') or []]:
        for name in re.findall(r'!([^!|\n]+?)(?:\|[^!\n]*)?!', text):
            paths = by_name.get(name)
            if paths and len(paths) == 1:
                refs[name] = paths[0]
            elif paths:
                ambiguous[name] = paths
    return refs, ambiguous


def _fail(error):
    """
    Refuse the invocation: one JSON object on STDOUT, exit 1. Never returns.

    STDOUT, not stderr, and shaped like every other result this script prints. A calling hook parses stdout with ConvertFrom-Json and reports
    `.error`; anything written only to stderr reaches a reader as "FAILED (exit 1)" with
    no reason attached.
    """
    print(json.dumps({'success': False, 'error': error}))
    sys.exit(1)


def _attachment_dest(ticket_dir, out_path, ticket_id):
    """
    Where this ticket's attachment bytes go, or None when there is nowhere to put them.

    Called once by main() and reused for primary attachments and as the linked tickets' dest_dir
    (via _attachment_dest), so the two cannot drift into filing a primary's bytes and its linked
    tickets' bytes under different roots.

    THERE IS NO CWD-RELATIVE FALLBACK, DELIBERATELY. The caller names the evidence
    root. Downloading bytes into a directory no phase and no gate looks in is
    not a degradation, it is a run that reports itself complete with its evidence filed where
    nobody will find it - so when there is no caller-supplied location, None is the answer.

    Returning None means METADATA ONLY, said out loud by the caller in skip_reason.
    """
    if ticket_dir:
        return Path(ticket_dir) / 'attachments'
    if out_path:
        return Path(out_path).parent / ticket_id / 'attachments'
    return None


def main():
    """
    Usage: fetch_jira.py <TICKET-ID> --evidence-root <dir> --run-stamp <stamp>
                                     [--no-attachments]
           fetch_jira.py <TICKET-ID> [--out <path>] [--no-attachments]

    OUTPUT LAYOUT (--evidence-root, preferred)

        <evidence-root>/<TICKET-ID>-<run-stamp>/
            issue.json                          the fetched evidence
            attachments/<id>_<name>             downloaded bytes
            attachments/linked-<KEY>/<id>_<n>   a LINKED ticket's bytes (one hop)

    THE ROOT IS CALLER-SUPPLIED AND IS NOT SPELLED HERE. The workflow passes its own
    per-workspace evidence directory.

    ONE DIRECTORY PER INVESTIGATION RUN, AND --run-stamp IS REQUIRED WITH
    --evidence-root. It is the timestamp of the RUN that invoked the workflow, so every
    piece of evidence gathered for that investigation lands together and the folder name
    ties evidence to the run that used it. There is no fallback to "now" and no
    'unstamped' substitute: the run's evidence directory is `<ticket>-<runStamp>` from the
    run record, so ANY other stamp produces a directory the run cannot find, and phase 1
    then investigates without evidence that exists on disk. An error names the fault; a
    guess hides it behind a missing-evidence verdict two phases later.

    This script unlinks over-cap partial downloads and opens targets with 'wb' for writing, so a
    fresh --run-stamp is what prevents overwrites. A per-run directory means an attachment that JIRA
    no longer has cannot survive beside fresh metadata and be cited as current evidence. Stamps are
    zero-padded UTC, so a lexical sort is chronological.

    --out remains supported for a single explicit file path (no run directory).

    With --out, the JSON document is written to <path> directly by Python, with
    LF newlines and UTF-8. Do NOT pipe stdout through PowerShell's Out-File to
    create the file: PowerShell captures stdout as an ARRAY OF LINES and Out-File
    terminates each element with CRLF, silently re-joining this LF document with
    CRLF inside JSON string values.

    Attachment bytes are downloaded by default, gated by ATTACHMENT_MIME_DENY (text/html refused
    first), then by ATTACHMENT_MIME_ALLOW or ATTACHMENT_EXT_ALLOW (the extension admits .msg
    regardless of MIME), and capped per file by ATTACHMENT_MAX_BYTES.
    --no-attachments fetches metadata only - and so does passing
    NEITHER --evidence-root nor --out, because bytes written to a location no phase reads
    are not evidence; each attachment then carries a skip_reason saying so.
    """
    args = [a for a in sys.argv[1:]]
    out_path = None
    evidence_root = None
    run_stamp = None
    no_attachments = False
    if '--no-attachments' in args:
        args.remove('--no-attachments')
        no_attachments = True
    for flag, setter in (('--out', 'out'), ('--evidence-root', 'root'),
                         ('--run-stamp', 'stamp')):
        if flag in args:
            i = args.index(flag)
            if i + 1 >= len(args):
                _fail(f'{flag} requires a value')
            if setter == 'out':
                out_path = args[i + 1]
            elif setter == 'root':
                evidence_root = args[i + 1]
            else:
                run_stamp = args[i + 1]
            del args[i:i + 2]

    if not args:
        _fail(USAGE)

    # UPPERCASED AT ENTRY, ONCE, because this value is a directory NAME as well as a REST
    # path segment. `python fetch_jira.py proj-2938` would otherwise create
    # `proj-2938-<stamp>/` while the run record names `PROJ-2938-*` (the hook's detection
    # pattern is [A-Z]{2,10}-\d+), so the evidence exists and the run reports it
    # absent. JIRA itself resolves either spelling. Same
    # canonicalisation find_linked_ticket_ids() applies to every id it returns, and for the
    # same reason - one ticket, one spelling, one directory.
    ticket_id = args[0].strip().upper()

    # Refused, not cleaned, like --run-stamp below: the id becomes a directory name and a REST
    # path segment, so '/', '..' or '?' would reach both.
    if not re.fullmatch(r'[A-Z][A-Z0-9_]*-\d+', ticket_id):
        _fail(f'ticket id {args[0]!r} is not a JIRA key (letters, digits or _, a hyphen, '
              f'then digits, e.g. PROJ-2899).\n' + USAGE)

    # --out AND --evidence-root ARE MUTUALLY EXCLUSIVE, not ranked.
    #
    # Ranking them (`if evidence_root and not out_path`) silently prefers --out: the caller
    # gets a single file, NO run directory, and attachment bytes filed beside it, having asked
    # for the run layout and been given the other one without a word. The two flags describe
    # two different output contracts; a caller that names both has not decided which, and this
    # cannot decide for them.
    if out_path and evidence_root:
        _fail('--out and --evidence-root are mutually exclusive: --out writes ONE file at '
              'a path you name, --evidence-root writes a per-run directory '
              '<root>/<TICKET>-<run-stamp>/. Pass exactly one.\n' + USAGE)

    # --run-stamp IS MANDATORY WITH --evidence-root, AND IS NEVER SANITISED INTO
    # SOMETHING ELSE.
    #
    # A fallback to utcnow(), or sanitising the value down to a placeholder, both produce
    # `<TICKET>-<something-that-is-not-the-run-stamp>` - and the run's evidence directory
    # is `<ticket>-<runStamp>` from the run record. So the fetch succeeds, the bytes land,
    # and the run proceeds without evidence it is standing next to. THE STAMP IS NOT THIS SCRIPT'S TO INVENT: it identifies the RUN, which this
    # process knows nothing about. Rejecting the call is the only answer that cannot be
    # silently wrong.
    if evidence_root and not (run_stamp or '').strip():
        _fail('--evidence-root requires --run-stamp: the run directory is named '
              '<TICKET>-<run-stamp> and the run composes that same name from its run '
              'record. A stamp invented here (or an "unstamped" placeholder) writes '
              'evidence to a directory no phase can find. Pass the '
              'run stamp the workflow established, e.g. --run-stamp 20260814T040404Z.')

    # A stamp that would have to be ALTERED to be a legal directory name is refused
    # rather than repaired, for the same reason: the repaired name is not the run's.
    if evidence_root and not re.fullmatch(r'[A-Za-z0-9._-]+', run_stamp.strip()):
        _fail(f'--run-stamp {run_stamp!r} contains characters that cannot appear in a '
              f'directory name (allowed: letters, digits, dot, underscore, hyphen). It is '
              f'not sanitised, because a stamp this script had to edit no longer matches '
              f'the one the run composes from its run record.')

    if run_stamp and not evidence_root:
        _fail('--run-stamp only names the per-run directory that --evidence-root creates. '
              'With --out there is no run directory, so the stamp would be accepted and '
              'ignored - which reads as having set the layout. Pass --evidence-root, or '
              'drop --run-stamp.\n' + USAGE)

    # One directory per INVESTIGATION RUN:
    #   <evidence-root>/<TICKET-ID>-<run-stamp>/issue.json
    #   <evidence-root>/<TICKET-ID>-<run-stamp>/attachments/<id>_<name>
    #
    # The stamp identifies the RUN, not this fetch, so it is passed in with
    # --run-stamp by whoever invoked the workflow. That way every piece of evidence
    # gathered for one investigation lands in the same folder, and the folder name
    # ties the evidence to the run that used it.
    #
    # Files ARE overwritten: 'wb'/'w' opens, target.unlink() on over-cap, exist_ok=True. No-overwrite
    # holds only via a fresh --run-stamp per run. A fresh directory per run means a stale
    # attachment that JIRA no longer has cannot survive beside fresh metadata and be
    # cited as current evidence.
    #
    # The caller's stamps are UTC and ':'-free (local time reorders across a DST change,
    # and ':' is illegal in a Windows path), which is what makes a lexical sort of these
    # directories chronological .
    ticket_dir = None
    if evidence_root:
        ticket_dir = Path(evidence_root) / f'{ticket_id}-{run_stamp.strip()}'
        out_path = str(ticket_dir / 'issue.json')

    # Load credentials. CredentialsError carries the fault that actually occurred - a
    # missing file, a malformed one, a missing env block, or an unusable
    # JIRA_SSL_VERIFY - because the hook prints this object and nothing else.
    try:
        creds = load_credentials()
    except CredentialsError as exc:
        _fail(str(exc))

    # Fetch JIRA data. retry_timeout: the primary issue request is the one nothing else
    # can substitute for, so it gets ONE retry on timeout. See fetch_jira_issue().
    result = fetch_jira_issue(ticket_id, creds, retry_timeout=True)

    # Download attachment bytes unless told not to. Images and data files are
    # evidence: a description that reads "see below highlighted information"
    # followed by !image11.png! cannot be analysed from metadata alone.
    if ticket_dir:
        result['ticket_dir'] = ticket_dir.as_posix()

    # Attachments sit beside issue.json. With --evidence-root, the directory is new per run;
    # with --out, _attachment_dest() returns <out parent>/<TICKET>/attachments, reused on re-runs.
    # None means the caller named no output location at all, in which case there is nowhere
    # the bytes could be read from again.
    att_dir = _attachment_dest(ticket_dir, out_path, ticket_id)

    if result.get('success') and result.get('attachments') and not no_attachments and att_dir:
        download_attachments(result['attachments'], creds, att_dir)
        result['attachments_dir'] = att_dir.as_posix()

        # Parse any downloaded .msg into readable text. Bytes alone are useless for an
        # OLE document - without this the agent sees a path it cannot open.
        extract_downloaded_messages(result['attachments'], att_dir)

        # Resolve inline !image.png! refs to the files actually on disk, so an
        # agent reading the description can open what it is looking at instead of
        # seeing a bare filename.
        refs, ambiguous = inline_image_refs(result)
        if refs:
            result['inline_image_paths'] = refs
        if ambiguous:
            result['inline_image_ambiguous'] = ambiguous
    elif no_attachments or not att_dir:
        # SAID OUT LOUD, per attachment, rather than left as an absent key. A reader of
        # this document must be able to tell "this ticket has no attachments" from "its
        # attachments were never downloaded", and the second is not evidence about the
        # issue. The stdout-only invocation reaches the second branch: with neither
        # --evidence-root nor --out there is no directory to write bytes into that any phase
        # or gate reads - see _attachment_dest().
        result['attachments_dir'] = None
        reason = ('--no-attachments' if no_attachments else
                  'no output location: pass --evidence-root <dir> --run-stamp <stamp> '
                  '(or --out <path>) to download attachment bytes')
        for a in result.get('attachments') or []:
            a['downloaded'] = False
            a['skip_reason'] = reason

    # LINKED TICKETS - one hop, after the primary is complete.
    #
    # AFTER, not before: the scan reads the primary's description and comments, which
    # only exist once fetch_jira_issue() has returned. And it is gated on the primary
    # having succeeded - a reference mined from a failed fetch's empty text is nothing,
    # and fanning out from a failure would multiply one error into six.
    #
    # --no-attachments suppresses linked attachment bytes too, so the flag means the
    # same thing everywhere: metadata only.
    #
    # THE SAME att_dir the primary used, from the one helper - fetch_linked_issues() puts
    # each linked ticket's bytes under <att_dir>/linked-<KEY>/, so a second expression of
    # this path would file a ticket's own attachments and its linked tickets' under
    # different roots. None here means metadata only, which is also what a caller who
    # named no output location gets.
    if result.get('success'):
        fetch_linked_issues(result, creds,
                            dest_dir=None if no_attachments else att_dir)

    payload = json.dumps(result, indent=2)

    if out_path:
        # newline='' keeps '\n' exactly as written (no platform translation).
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, 'w', encoding='utf-8', newline='') as f:
            f.write(payload + '\n')

        # Keep stdout terse so the caller logs a status, not a 3 KB document.
        summary = (result.get('issue') or {}).get('summary') or ''
        print(json.dumps({
            'success': result['success'],
            'ticket_id': result.get('ticket_id'),
            'written_to': out_path,
            'summary': summary,
            # Recorded in issue.json for routing; the hook prints summary, the comment and
            # attachment counts and written_to. null here means absent (see changeTypeStatus in
            # issue.json for which kind of absent).
            'change_type': (result.get('issue') or {}).get('changeType'),
            'comments': len(result.get('comments') or []),
            'attachments': len(result.get('attachments') or []),
            # Recorded in issue.json; the hook prints only Comments/Attachments counts.
            # A cap that truncates invisibly is the failure this repo's no-silent-truncation
            # convention exists to prevent (see comments_truncated above).
            'linked_issues': [l.get('ticket_id') for l in result.get('linked_issues') or []],
            'linked_failed': [l.get('ticket_id') for l in result.get('linked_issues') or []
                              if not l.get('success')],
            'linked_skipped': result.get('linked_issues_skipped') or [],
            'error': result.get('error'),
        }))
    else:
        print(payload)

    # Exit code based on success
    sys.exit(0 if result['success'] else 1)

if __name__ == '__main__':
    main()
