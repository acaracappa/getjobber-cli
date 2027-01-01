"""Profile commands for GetJobber CLI."""

import typer

from getjobber_cli.auth.token_manager import get_token_manager
from getjobber_cli.utils.config import get_config
from getjobber_cli.utils.errors import TokenStorageError
from getjobber_cli.utils.formatters import format_table, print_error
from getjobber_cli.utils.profiles import list_profiles as profile_names


def _login_state(profile: str) -> str:
    token_manager = get_token_manager(profile)
    try:
        token_data = token_manager.get_tokens()
    except TokenStorageError:
        return "unreadable"
    if not token_data:
        return "not logged in"
    if not token_manager.is_expired(token_data):
        return "logged in"
    if token_data.get("refresh_token") and get_config(profile).is_configured():
        return "logged in (token refreshes on next command)"
    return "login expired"


def list_profiles():
    """List profiles and whether each is logged in."""
    try:
        format_table([{"Profile": name, "Login": _login_state(name)} for name in profile_names()])
    except Exception as e:
        print_error(f"Failed to list profiles: {str(e)}")
        raise typer.Exit(1)
