"""Named profiles: one isolated config and login per Jobber account."""

import os
import re
from pathlib import Path
from typing import Optional

from getjobber_cli.constants import (
    APP_NAME,
    CONFIG_DIR_NAME,
    CONFIG_FILE_NAME,
    DEFAULT_PROFILE,
    KEYRING_SERVICE_NAME,
    PROFILE_ENV_VAR,
    PROFILES_DIR_NAME,
)
from getjobber_cli.utils.errors import ProfileNotFoundError, ValidationError

# Lowercase only: "Acme" and "acme" would be one directory on macOS and Windows.
_VALID_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
# Windows resolves these to devices, whatever directory they are in.
_RESERVED_NAMES = {"con", "prn", "aux", "nul"} | {
    f"{device}{n}" for device in ("com", "lpt") for n in range(10)
}

_active_profile: Optional[str] = None


def validate_profile_name(name: str) -> str:
    """Return the name unchanged, or raise ValidationError if it is not usable."""
    if not _VALID_NAME.fullmatch(name) or name in _RESERVED_NAMES:
        raise ValidationError(
            f"Invalid profile name {name!r}. Use 1-64 lowercase letters, digits, "
            "'-' or '_', starting with a letter or digit."
        )
    return name


def resolve_profile(flag: Optional[str] = None) -> str:
    """Pick the profile: --profile, then the environment variable, then default.

    A variable that is set but empty is an error rather than "default", so a
    script with an unset account name cannot act on the wrong account.
    """
    if flag is None:
        flag = os.environ.get(PROFILE_ENV_VAR, DEFAULT_PROFILE)
    return validate_profile_name(flag)


def set_active_profile(name: str) -> None:
    """Set the profile used by every command in this process."""
    global _active_profile
    _active_profile = validate_profile_name(name)


def get_active_profile() -> str:
    """Return the profile in use."""
    return _active_profile if _active_profile is not None else resolve_profile()


def profile_dir(profile: str) -> Path:
    """Return the directory holding a profile's config and fallback credentials."""
    base = Path.home() / CONFIG_DIR_NAME
    if profile == DEFAULT_PROFILE:
        return base
    return base / PROFILES_DIR_NAME / validate_profile_name(profile)


def keyring_service(profile: str) -> str:
    """Return the keychain service name for a profile's tokens."""
    if profile == DEFAULT_PROFILE:
        return KEYRING_SERVICE_NAME
    return f"{KEYRING_SERVICE_NAME}:{validate_profile_name(profile)}"


def profile_exists(profile: str) -> bool:
    """Check whether a profile has been created. "default" always exists."""
    return profile == DEFAULT_PROFILE or (profile_dir(profile) / CONFIG_FILE_NAME).is_file()


def require_profile(profile: str) -> None:
    """Raise ProfileNotFoundError unless the profile exists."""
    if not profile_exists(profile):
        raise ProfileNotFoundError(
            f"Profile '{profile}' does not exist. Run '{APP_NAME} profiles list' to see "
            f"existing profiles, or create it with "
            f"'{cli_command('config set client_id YOUR_CLIENT_ID', profile)}'."
        )


def create_profile_dir(profile: str) -> None:
    """Create a profile's directory, with every level private to the user."""
    path = profile_dir(profile)
    for directory in (path.parent.parent, path.parent, path):
        if not directory.exists():
            directory.mkdir(mode=0o700)


def list_profiles() -> list[str]:
    """Return "default" followed by every created profile, sorted by name."""
    root = Path.home() / CONFIG_DIR_NAME / PROFILES_DIR_NAME
    names = [p.name for p in root.iterdir()] if root.is_dir() else []
    return [DEFAULT_PROFILE] + sorted(
        name
        for name in names
        if name != DEFAULT_PROFILE
        and _VALID_NAME.fullmatch(name)
        and name not in _RESERVED_NAMES
        and profile_exists(name)
    )


def cli_command(command: str, profile: Optional[str] = None) -> str:
    """Return a command line to show the user, targeting the given profile."""
    profile = profile or get_active_profile()
    if profile == DEFAULT_PROFILE:
        return f"{APP_NAME} {command}"
    return f"{APP_NAME} --profile {profile} {command}"
