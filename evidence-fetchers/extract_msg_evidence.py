#!/usr/bin/env python3
"""
Extract evidence from an Outlook .msg file so an agent can read it.

WHY THIS EXISTS

A .msg is an OLE compound document, not text, so downloading the bytes is necessary and
useless on its own - no agent can open one with Read. The email chain inside is often the
clarification thread that explains what a ticket actually means, and evidence that is never
examined cannot be judged untrustworthy; it is simply missing while the run reads as
complete. So the bytes are parsed here into text an agent can consume, plus embedded
attachments written out beside it.

HOW IT IS CONSUMED, AND WHY A FILENAME GREP CALLS IT UNUSED

fetch_jira.py IMPORTS it - `from extract_msg_evidence import extract_msg_file,
render_for_agent` - rather than invoking it as a command. An import carries no `.py`
suffix, so a scan for `extract_msg_evidence.py` finds only prose and reports this file as
dead code. Deleting it removes .msg attachment parsing from fetch_jira.py.

SECURITY POSTURE

A .msg is untrusted input from a ticket, parsed by extract_msg.
Bounds:
  - total extracted bytes are capped (EXTRACT_MAX_TOTAL_BYTES)
  - embedded attachment filenames are sanitized (_safe_name differs from fetch_jira in extension
    handling: truncates whole name, not just stem)
  - embedded .msg recursion is bounded by MAX_NEST_DEPTH

Nothing here executes content: no OLE macro is run, no link is followed, no HTML is
rendered. Body text is preferred from the plain-text stream; HTML is converted to text
only as a fallback.

USAGE

    python extract_msg_evidence.py <file.msg> [--attachments-dir <dir>] [--json]

Importable as `extract_msg_file(path, attachments_dir=None)`.
"""
import json
import os
import re
import sys
from pathlib import Path

# extract-msg is the parser. Imported lazily in extract_msg_file() so that merely
# importing this module (e.g. from fetch_jira.py) cannot fail on a machine that has
# not installed it. ImportError is reported via result['error'] with success=False.

# Cap on total bytes written from embedded attachments, across the whole extraction.
EXTRACT_MAX_TOTAL_BYTES = 10 * 1024 * 1024   # 10 MB

# How deep to follow .msg-inside-.msg. A forwarded thread nests; a malicious file
# nests without bound.
MAX_NEST_DEPTH = 3

# Body text cap. An email chain can be enormous; the agent needs the substance, and an
# unbounded body would dominate its context. Truncation is reported in `notes`, at every level.
BODY_MAX_CHARS = 200_000

IMAGE_EXTS = ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp')


def _safe_name(filename, index):
    """
    Make an embedded attachment filename safe to write.

    Truncates the stem to keep the result under 120 chars while preserving the extension.
    Basename only, conservative character set, no leading dot, index-prefixed so duplicates
    cannot collide.
    """
    base = str(filename or 'unnamed').replace('\\', '/').split('/')[-1]
    base = re.sub(r'[^A-Za-z0-9._-]', '_', base).lstrip('.') or 'unnamed'

    stem, ext = os.path.splitext(base)
    prefix = f"{index}_"
    keep = 120 - len(prefix) - len(ext)
    name = f"{prefix}{ext}"[:120] if keep < 1 else f"{prefix}{stem[:keep]}{ext}"
    return name.rstrip('.') or f"{prefix}unnamed"


def clean_text(value):
    """
    Normalize extracted text the same way fetch_jira.clean_text does.

    Kept identical in behavior deliberately: .msg bodies carry CRLF and NBSP for the
    same reasons JIRA rich text does, and a table cell reading "dw_activity\\xa0"
    fails a string comparison against "dw_activity". Folding here means downstream
    consumers see one text convention regardless of which source produced it.
    """
    if not isinstance(value, str):
        return value
    text = value.replace('\r\n', '\n').replace('\r', '\n').replace(' ', ' ')
    return ''.join(ch for ch in text if ch in '\t\n' or ord(ch) >= 0x20)


def _html_to_text(html):
    """
    Convert an HTML body to plain text, preferring BeautifulSoup when present.

    Tables are the reason this matters: clarification emails carry the mapping tables
    an RCA needs, and a regex tag-strip runs the cells together into one unreadable
    line. BeautifulSoup with a newline separator keeps row structure. The regex path
    is a degraded fallback, and says so in the returned note.
    """
    if not html:
        return '', None
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, 'html.parser')
        for tag in soup(['script', 'style']):
            tag.decompose()
        return soup.get_text('\n', strip=True), None
    except ImportError:
        stripped = re.sub(r'(?is)<(script|style).*?</\1>', ' ', html)
        stripped = re.sub(r'(?i)<br\s*/?>|</p>|</tr>|</div>', '\n', stripped)
        stripped = re.sub(r'(?i)</t[dh]>', '\t', stripped)
        stripped = re.sub(r'<[^>]+>', '', stripped)
        return stripped, 'bs4 not installed - HTML converted by regex; table structure may be degraded'


def _extract_html_tables(html):
    """
    Pull tables out of an HTML body as row/cell lists.

    Structured separately from body text because a table is the most citable thing an
    email carries - "the mapping says X maps to Y" - and flattening it into prose
    makes it uncitable. Returns [] when bs4 is absent rather than guessing with regex,
    since a mis-parsed table is worse than an absent one.
    """
    if not html:
        return []
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return []

    tables = []
    soup = BeautifulSoup(html, 'html.parser')
    for t_index, table in enumerate(soup.find_all('table')):
        rows = []
        for tr in table.find_all('tr'):
            cells = [clean_text(td.get_text(' ', strip=True))
                     for td in tr.find_all(['td', 'th'])]
            if any(c for c in cells):
                rows.append(cells)
        if rows:
            tables.append({'index': t_index, 'row_count': len(rows), 'rows': rows})
    return tables


def _header_metadata(msg):
    """
    Collect envelope metadata.

    Every field is wrapped: extract-msg raises on some malformed properties, and one
    bad header must not lose the body. Dates are stringified rather than parsed - the
    raw header is what a report should cite.
    """
    def get(attr):
        try:
            value = getattr(msg, attr, None)
        except Exception:
            return None
        if value is None:
            return None
        return clean_text(value) if isinstance(value, str) else str(value)

    return {
        'subject': get('subject'),
        'sender': get('sender'),
        'to': get('to'),
        'cc': get('cc'),
        'bcc': get('bcc'),
        'date': get('date'),
        'message_id': get('messageId'),
        'in_reply_to': get('inReplyTo'),
        'conversation_topic': get('conversationTopic'),
        'importance': get('importance'),
    }


def _split_email_chain(body):
    """
    Split a reply chain into segments at Outlook's quoted-header boundaries.

    An RCA cares WHEN something was said - "the requirement changed on the 4th" is a
    finding, and a flattened chain hides the order. This is a best-effort split on the
    common English Outlook separators. Returns only the segment list; the caller preserves
    the full body in result['body'] separately.
    """
    if not body:
        return []
    pattern = re.compile(
        r'(?im)^\s*(?:-{2,}\s*Original Message\s*-{2,}'
        r'|_{5,}'
        r'|From:\s*.+$)'
    )
    marks = [m.start() for m in pattern.finditer(body)]
    if not marks:
        return [{'index': 0, 'text': body}]

    bounds = [0] + marks + [len(body)]
    segments = []
    for i in range(len(bounds) - 1):
        chunk = body[bounds[i]:bounds[i + 1]].strip()
        if chunk:
            segments.append({'index': len(segments), 'text': chunk})
    return segments


def extract_msg_file(path, attachments_dir=None, _depth=0, _budget=None):
    """
    Extract body, chain, tables, metadata, and embedded attachments from a .msg.

    Returns a dict with `success`, and on success: metadata, body, body_source,
    email_chain, tables, attachments, images, notes. Never raises - a parse failure
    returns success=False with `error`, because one unreadable attachment must not
    abort a JIRA fetch that otherwise succeeded.

    attachments_dir: where embedded files are written. When None, embedded
    attachments are LISTED but not written - metadata is still evidence.
    """
    result = {
        'success': False,
        'source_path': str(path),
        'metadata': {},
        'body': '',
        'body_source': None,
        'email_chain': [],
        'tables': [],
        'attachments': [],
        'images': [],
        'notes': [],
        'error': None,
    }

    if _budget is None:
        _budget = {'written': 0}

    try:
        import extract_msg
    except ImportError as exc:
        result['error'] = (
            f'extract-msg not installed ({exc}). Install with: '
            f'pip install extract-msg'
        )
        return result

    src = Path(path)
    if not src.exists():
        result['error'] = f'file not found: {src}'
        return result

    msg = None
    try:
        msg = extract_msg.Message(str(src))
        result['metadata'] = _header_metadata(msg)

        # Prefer the plain-text stream: it is what the sender actually typed, with no
        # markup to misparse. Fall back to HTML; no RTF fallback.
        body = None
        try:
            body = msg.body
        except Exception:
            body = None
        if body:
            result['body_source'] = 'plain'
        else:
            html = None
            try:
                html = msg.htmlBody
                if isinstance(html, bytes):
                    html = html.decode('utf-8', errors='replace')
            except Exception:
                html = None
            if html:
                body, note = _html_to_text(html)
                result['body_source'] = 'html'
                if note:
                    result['notes'].append(note)
                result['tables'] = _extract_html_tables(html)
            else:
                result['notes'].append('no plain-text or HTML body found in .msg')
                body = ''

        # Tables live in the HTML part even when a plain-text body exists, so look
        # there too rather than losing the most citable content to a format
        # preference.
        if result['body_source'] == 'plain' and not result['tables']:
            try:
                html = msg.htmlBody
                if isinstance(html, bytes):
                    html = html.decode('utf-8', errors='replace')
                if html:
                    result['tables'] = _extract_html_tables(html)
            except Exception:
                pass

        body = clean_text(body or '')
        if len(body) > BODY_MAX_CHARS:
            result['notes'].append(
                f'body truncated from {len(body)} to {BODY_MAX_CHARS} chars'
            )
            body = body[:BODY_MAX_CHARS]
        result['body'] = body
        result['email_chain'] = _split_email_chain(body)

        dest = Path(attachments_dir) if attachments_dir else None
        for index, att in enumerate(getattr(msg, 'attachments', []) or []):
            entry = {'index': index, 'filename': None, 'written': False}
            try:
                raw_name = (getattr(att, 'longFilename', None)
                            or getattr(att, 'shortFilename', None))
                entry['filename'] = str(raw_name) if raw_name else None

                inner = getattr(att, 'data', None)

                # An embedded .msg surfaces as a Message, not bytes. Recurse so a
                # forwarded thread is not a dead end, bounded by MAX_NEST_DEPTH.
                if hasattr(inner, 'attachments') or hasattr(inner, 'body'):
                    if _depth >= MAX_NEST_DEPTH:
                        entry['skip_reason'] = f'nested .msg beyond depth {MAX_NEST_DEPTH}'
                    else:
                        entry['type'] = 'nested_msg'
                        entry['nested'] = _extract_nested(
                            inner, dest, index, _depth + 1, _budget, result['images'])
                    result['attachments'].append(entry)
                    continue

                if not isinstance(inner, (bytes, bytearray)):
                    entry['skip_reason'] = f'unsupported attachment payload: {type(inner).__name__}'
                    result['attachments'].append(entry)
                    continue

                entry['size'] = len(inner)
                if _budget['written'] + len(inner) > EXTRACT_MAX_TOTAL_BYTES:
                    entry['skip_reason'] = (
                        f'would exceed total extraction cap '
                        f'{EXTRACT_MAX_TOTAL_BYTES} bytes'
                    )
                    result['attachments'].append(entry)
                    continue

                if dest is None:
                    entry['skip_reason'] = 'no attachments-dir given - listed only'
                    result['attachments'].append(entry)
                    continue

                dest.mkdir(parents=True, exist_ok=True)
                target = dest / _safe_name(entry['filename'], index)
                with open(target, 'wb') as fh:
                    fh.write(inner)
                _budget['written'] += len(inner)
                entry['written'] = True
                entry['local_path'] = target.as_posix()

                if target.suffix.lower() in IMAGE_EXTS:
                    entry['type'] = 'image'
                    result['images'].append(target.as_posix())
            except Exception as exc:
                entry['skip_reason'] = f'{type(exc).__name__}: {exc}'
            result['attachments'].append(entry)

        result['success'] = True
    except Exception as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        if msg is not None:
            try:
                msg.close()
            except Exception:
                pass

    return result


def _extract_nested(inner_msg, dest, parent_index, depth, budget, images):
    """
    Extract a .msg embedded inside another .msg.

    Takes an already-open Message object (extract-msg hands us the object, not bytes),
    so it cannot reuse extract_msg_file's path-based open. `parent_index` is this message's
    path of indexes (3, 3n0, 3n0n1), so files at different depths get different names.
    Images written at any depth are appended to `images`, the top-level list.
    """
    nested = {
        'metadata': _header_metadata(inner_msg),
        'body': '',
        'attachments': [],
        'notes': [],
    }
    try:
        body = getattr(inner_msg, 'body', None)
        if not body:
            html = getattr(inner_msg, 'htmlBody', None)
            if isinstance(html, bytes):
                html = html.decode('utf-8', errors='replace')
            body, note = _html_to_text(html or '')
            if note:
                nested['notes'].append(note)
        body = clean_text(body or '')
        if len(body) > BODY_MAX_CHARS:
            nested['notes'].append(f'body truncated from {len(body)} to {BODY_MAX_CHARS} chars')
        nested['body'] = body[:BODY_MAX_CHARS]

        for j, att in enumerate(getattr(inner_msg, 'attachments', []) or []):
            entry = {'index': j, 'written': False}
            try:
                raw_name = (getattr(att, 'longFilename', None)
                            or getattr(att, 'shortFilename', None))
                entry['filename'] = str(raw_name) if raw_name else None
                data = getattr(att, 'data', None)

                if hasattr(data, 'attachments') or hasattr(data, 'body'):
                    if depth >= MAX_NEST_DEPTH:
                        entry['skip_reason'] = f'nested .msg beyond depth {MAX_NEST_DEPTH}'
                    else:
                        entry['type'] = 'nested_msg'
                        entry['nested'] = _extract_nested(
                            data, dest, f'{parent_index}n{j}', depth + 1, budget, images)
                    nested['attachments'].append(entry)
                    continue

                if not isinstance(data, (bytes, bytearray)):
                    entry['skip_reason'] = 'unsupported attachment payload'
                elif budget['written'] + len(data) > EXTRACT_MAX_TOTAL_BYTES:
                    entry['skip_reason'] = 'would exceed total extraction cap'
                elif dest is None:
                    entry['skip_reason'] = 'no attachments-dir given - listed only'
                else:
                    dest.mkdir(parents=True, exist_ok=True)
                    target = dest / _safe_name(entry['filename'], f'{parent_index}n{j}')
                    with open(target, 'wb') as fh:
                        fh.write(data)
                    budget['written'] += len(data)
                    entry['written'] = True
                    entry['local_path'] = target.as_posix()
                    if target.suffix.lower() in IMAGE_EXTS:
                        entry['type'] = 'image'
                        images.append(target.as_posix())
            except Exception as exc:
                entry['skip_reason'] = f'{type(exc).__name__}: {exc}'
            nested['attachments'].append(entry)
    except Exception as exc:
        nested['notes'].append(f'nested extraction failed: {type(exc).__name__}: {exc}')
    return nested


def render_for_agent(extracted):
    """
    Render an extraction as the text an agent reads.

    The JSON is the record; this is the readable form that goes into the evidence
    payload. Tables are rendered as pipe rows so column alignment survives, because
    the mapping tables in a clarification thread are usually the point.
    """
    if not extracted.get('success'):
        return f"[.msg extraction FAILED: {extracted.get('error')}]"

    md = extracted.get('metadata') or {}
    lines = ['=== EMAIL (.msg) EVIDENCE ===']
    for label, key in (('Subject', 'subject'), ('From', 'sender'), ('To', 'to'),
                       ('Cc', 'cc'), ('Date', 'date')):
        if md.get(key):
            lines.append(f'{label}: {md[key]}')

    for note in extracted.get('notes') or []:
        lines.append(f'[note] {note}')

    tables = extracted.get('tables') or []
    if tables:
        lines.append(f'\n--- TABLES ({len(tables)}) ---')
        for t in tables:
            lines.append(f"\nTable {t['index']} ({t['row_count']} rows):")
            for row in t['rows']:
                lines.append('  | ' + ' | '.join(row) + ' |')

    atts = extracted.get('attachments') or []
    if atts:
        lines.append(f'\n--- EMBEDDED ATTACHMENTS ({len(atts)}) ---')
        for a in atts:
            if a.get('written'):
                lines.append(f"- {a.get('filename')} -> {a.get('local_path')}")
            elif a.get('type') == 'nested_msg':
                nested_md = (a.get('nested') or {}).get('metadata') or {}
                lines.append(f"- [nested email] {nested_md.get('subject') or a.get('filename')}")
            else:
                lines.append(f"- {a.get('filename')} (NOT extracted: {a.get('skip_reason')})")

    lines.append('\n--- BODY ---')
    lines.append(extracted.get('body') or '(empty)')

    for a in atts:
        if a.get('type') == 'nested_msg':
            nested = a.get('nested') or {}
            nested_md = nested.get('metadata') or {}
            lines.append('\n--- NESTED EMAIL ---')
            for label, key in (('Subject', 'subject'), ('From', 'sender'), ('Date', 'date')):
                if nested_md.get(key):
                    lines.append(f'{label}: {nested_md[key]}')
            lines.append(nested.get('body') or '(empty)')

    return '\n'.join(lines)


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 2

    path = args[0]
    attachments_dir = None
    as_json = '--json' in args
    if '--attachments-dir' in args:
        i = args.index('--attachments-dir')
        if i + 1 < len(args):
            attachments_dir = args[i + 1]

    extracted = extract_msg_file(path, attachments_dir)
    if as_json:
        print(json.dumps(extracted, indent=2, default=str))
    else:
        print(render_for_agent(extracted))
    return 0 if extracted.get('success') else 1


if __name__ == '__main__':
    sys.exit(main())
