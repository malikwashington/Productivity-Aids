"""
Single config source for the Python evidence fetchers.

Non-secret settings live in evidence-config.json (found via $EVIDENCE_CONFIG, else by walking
up from this directory, then the current directory). Secrets are never in the file: the file
names the ENVIRONMENT VARIABLES that hold them.
"""
import json
import os
from pathlib import Path

CONFIG_NAME = 'evidence-config.json'
CONFIG_ENV_VAR = 'EVIDENCE_CONFIG'


class ConfigError(RuntimeError):
    pass


def _find_up(name, start):
    current = Path(start).resolve()
    while True:
        candidate = current / name
        if candidate.exists():
            return candidate
        if current.parent == current:
            return None
        current = current.parent


def config_path():
    override = os.environ.get(CONFIG_ENV_VAR)
    if override:
        return Path(override)
    return _find_up(CONFIG_NAME, Path(__file__).parent) or _find_up(CONFIG_NAME, Path.cwd())


def load():
    path = config_path()
    if not path or not path.exists():
        raise ConfigError(
            f'{CONFIG_NAME} not found (set ${CONFIG_ENV_VAR} or copy '
            f'{CONFIG_NAME}.example next to these scripts)'
        )
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as exc:
        raise ConfigError(f'{path} is not valid JSON: {exc}') from exc


def project_keys():
    keys = (load().get('jira') or {}).get('projectKeys') or []
    return tuple(k for k in keys if isinstance(k, str) and k.strip())


def jira_credentials():
    """URL from config (or $JIRA_URL); token from the env var the config names."""
    jira = load().get('jira') or {}
    token_env = jira.get('tokenEnv') or 'JIRA_PERSONAL_TOKEN'
    verify = os.environ.get('JIRA_SSL_VERIFY', jira.get('sslVerify', True))
    if isinstance(verify, str):
        verify = verify.strip().lower() != 'false'
    return {
        'url': os.environ.get('JIRA_URL') or jira.get('baseUrl'),
        'email': os.environ.get(jira.get('emailEnv') or 'JIRA_EMAIL'),
        'token': os.environ.get(token_env),
        'verify_ssl': bool(verify),
        'token_env': token_env,
    }


def aws_region():
    try:
        configured = (load().get('aws') or {}).get('region')
    except ConfigError:
        configured = None
    return os.environ.get('AWS_REGION') or configured or 'us-east-1'
