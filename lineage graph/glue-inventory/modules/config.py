"""
Environment configuration, AWS profile mapping, and shared verbosity state.
"""
import os
import logging
from dotenv import load_dotenv

logger = logging.getLogger("glue_docs")

load_dotenv()

# AWS Profile mapping for each environment
# Each environment is a separate AWS account with its own credentials
PROFILE_DEV = os.getenv("PROFILE_DEV", "")
PROFILE_UAT = os.getenv("PROFILE_UAT", "")
PROFILE_PROD = os.getenv("PROFILE_PROD", "")

# Legacy single profile (fallback if environment-specific profiles not set)
PROFILE = os.getenv("PROFILE", "")

USERNAME = os.environ.get("USERNAME")
ENV = ('dev', 'uat', 'prod')

# Map environments to their AWS profiles
ENV_PROFILES = {
    'dev': PROFILE_DEV or PROFILE,
    'uat': PROFILE_UAT or PROFILE,
    'prod': PROFILE_PROD or PROFILE
}

REGION = os.getenv("AWS_REGION", "us-east-1")

# Optional second copy of every output (e.g. a checkout of the repo that uses the scripts); empty = disabled
SECONDARY_SCRIPTS_PATH = os.getenv("SECONDARY_SCRIPTS_PATH", "")

# Verbosity mode: 'verbose', 'normal', or 'quiet'.
# Read it as config.VERBOSITY_MODE (never `from config import VERBOSITY_MODE`)
# so that set_verbosity() is visible to every module.
VERBOSITY_MODE = 'normal'


def set_verbosity(mode: str) -> None:
    """Set the shared verbosity mode used to gate progress bars"""
    global VERBOSITY_MODE
    VERBOSITY_MODE = mode


def show_progress() -> bool:
    """True when tqdm progress bars should be displayed"""
    return VERBOSITY_MODE == 'normal'
