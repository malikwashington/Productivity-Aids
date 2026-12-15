"""Entry point of the Claude Desktop extension.

On first launch installs requirements.txt (binary wheels only, from the pip index configured on the laptop) into a
per-user folder, %LOCALAPPDATA%\\report-registry\\lib-<python> on Windows or
~/.local/share/report-registry/lib-<python> elsewhere, records a marker, then starts the MCP server.
Later launches reuse the folder. Logs go to stderr (Claude Desktop's extension log).
"""
import hashlib
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
REQ = os.path.join(ROOT, 'requirements.txt')


def log(msg):
    print(f'[report-registry] {msg}', file=sys.stderr, flush=True)


def target():
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~/.local/share')
    tag = f'py{sys.version_info[0]}{sys.version_info[1]}'
    return os.path.join(base, 'report-registry', f'lib-{tag}')


def provision():
    reqs = open(REQ, encoding='utf-8').read()
    sha = hashlib.sha256(reqs.encode()).hexdigest()
    tgt = target()
    marker = os.path.join(tgt, '.provisioned.json')
    try:
        if json.load(open(marker, encoding='utf-8')).get('sha') == sha:
            return tgt
    except (OSError, ValueError):
        pass
    os.makedirs(tgt, exist_ok=True)
    log(f'first start: installing packages into {tgt} (one-time, a minute or two)')
    cmd = [sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--only-binary', ':all:',
           '--upgrade', '--target', tgt, '-r', REQ]
    r = subprocess.run(cmd, stdout=sys.stderr, stderr=sys.stderr, timeout=900)
    if r.returncode != 0:
        log('package install failed; check that Python can reach the pip index (PyPI or your internal mirror)')
        sys.exit(1)
    json.dump({'sha': sha, 'python': sys.version.split()[0]}, open(marker, 'w', encoding='utf-8'))
    return tgt


def main():
    sys.path.insert(0, provision())
    sys.path.insert(0, ROOT)
    import server
    server.main()


if __name__ == '__main__':
    main()
