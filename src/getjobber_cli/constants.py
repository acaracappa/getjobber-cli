"""Constants for GetJobber CLI."""

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version

# API URLs
API_BASE_URL = "https://api.getjobber.com/api/graphql"
OAUTH_AUTHORIZE_URL = "https://api.getjobber.com/api/oauth/authorize"
OAUTH_TOKEN_URL = "https://api.getjobber.com/api/oauth/token"

# Jobber dates its API versions and requires one on every request via the
# X-JOBBER-GRAPHQL-VERSION header. A version is supported for at least 12
# months and stays accessible for up to 18 months from its release date, after
# which requests are silently upgraded to the oldest supported version. Check
# https://developer.getjobber.com/docs/changelog/ before bumping.
API_VERSION = "2026-09-25"

# OAuth Configuration
DEFAULT_REDIRECT_URI = "http://localhost:8888/callback"
CALLBACK_HOST = "localhost"
CALLBACK_PORT = 8888
CALLBACK_PATH = "/callback"
CALLBACK_TIMEOUT = 300  # 5 minutes in seconds

# Token Configuration
TOKEN_EXPIRY_BUFFER = 300  # 5 minutes in seconds (refresh before expiry)
DEFAULT_TOKEN_EXPIRY = 3600  # 1 hour in seconds

# Keyring Configuration
KEYRING_SERVICE_NAME = "getjobber-cli"
KEYRING_USERNAME = "default"

# Configuration
CONFIG_DIR_NAME = ".getjobber"
CONFIG_FILE_NAME = "config.json"
CREDENTIALS_FILE_NAME = "credentials.enc"

# Profiles
DEFAULT_PROFILE = "default"
PROFILE_ENV_VAR = "GETJOBBER_PROFILE"
PROFILES_DIR_NAME = "profiles"

# Failure Log
FAILURE_LOG_NAME = "failures.log"
FAILURE_LOG_MAX_BYTES = 256 * 1024  # one previous file of this size is kept too
FAILURE_LOG_MAX_PAGE_CHARS = 8000

# Default Configuration Values
DEFAULT_OUTPUT_FORMAT = "table"
DEFAULT_ITEMS_PER_PAGE = 20

# API Rate Limiting
DEFAULT_RATE_LIMIT_CALLS = 100
DEFAULT_RATE_LIMIT_PERIOD = 60  # seconds

# HTTP Configuration
DEFAULT_TIMEOUT = 30  # seconds
DEFAULT_RETRIES = 3

# Output Formats
OUTPUT_FORMAT_TABLE = "table"
OUTPUT_FORMAT_JSON = "json"
OUTPUT_FORMAT_CSV = "csv"
OUTPUT_FORMAT_YAML = "yaml"

VALID_OUTPUT_FORMATS = [
    OUTPUT_FORMAT_TABLE,
    OUTPUT_FORMAT_JSON,
    OUTPUT_FORMAT_CSV,
    OUTPUT_FORMAT_YAML,
]

# CLI Metadata
APP_NAME = "getjobber-cli"

# Read the version from installed package metadata rather than repeating it
# here. A hard-coded copy is a second source of truth that drifts from
# pyproject.toml, which is exactly what happened before 1.2.0.
try:
    APP_VERSION = _pkg_version(APP_NAME)
except PackageNotFoundError:  # pragma: no cover - source tree without an install
    APP_VERSION = "0.0.0+unknown"
APP_DESCRIPTION = "CLI tool for accessing the GetJobber CRM GraphQL API"
