"""Configuration commands for GetJobber CLI."""

import typer
from typing_extensions import Annotated

from getjobber_cli.utils.config import get_config as load_config
from getjobber_cli.utils.formatters import print_error, print_info, print_success
from getjobber_cli.utils.profiles import get_active_profile, profile_exists


def set_config(
    key: Annotated[str, typer.Argument(help="Configuration key")],
    value: Annotated[str, typer.Argument(help="Configuration value")],
):
    """Set a configuration value."""
    try:
        profile = get_active_profile()
        is_new = not profile_exists(profile)
        config = load_config(create=True)
        config.set(key, value)
        if is_new:
            print_info(f"Created profile '{profile}'")
        print_success(f"Configuration updated: {key}")

    except typer.Exit:
        # Without this, the handler below catches our own Exit(0) from a
        # declined confirmation and turns it into a failure.
        raise
    except Exception as e:
        print_error(f"Failed to set configuration: {str(e)}")
        raise typer.Exit(1)


def get_config(
    key: Annotated[str, typer.Argument(help="Configuration key")],
):
    """Get a configuration value."""
    try:
        config = load_config()
        value = config.get(key)

        if value is None:
            print_error(f"Configuration key not found: {key}")
            raise typer.Exit(1)

        # Mask sensitive values
        if key == "client_secret" and value:
            masked_value = f"{'*' * (len(value) - 4)}{value[-4:]}" if len(value) > 4 else "****"
            print_info(f"{key}: {masked_value}")
        else:
            print_info(f"{key}: {value}")

    except typer.Exit:
        # Without this, the handler below catches our own Exit(0) from a
        # declined confirmation and turns it into a failure.
        raise
    except Exception as e:
        print_error(f"Failed to get configuration: {str(e)}")
        raise typer.Exit(1)


def list_config():
    """List all configuration values."""
    try:
        config = load_config()
        all_config = config.get_all()

        if not all_config:
            print_info("No configuration found")
            return

        print_info("Configuration:\n")
        for key, value in all_config.items():
            # Mask sensitive values
            if key == "client_secret" and value:
                masked_value = f"{'*' * (len(value) - 4)}{value[-4:]}" if len(value) > 4 else "****"
                typer.echo(f"  {key}: {masked_value}")
            else:
                typer.echo(f"  {key}: {value}")

    except typer.Exit:
        # Without this, the handler below catches our own Exit(0) from a
        # declined confirmation and turns it into a failure.
        raise
    except Exception as e:
        print_error(f"Failed to list configuration: {str(e)}")
        raise typer.Exit(1)


def reset_config():
    """Reset configuration to defaults."""
    try:
        config = load_config()
        confirm = typer.confirm(
            f"Are you sure you want to reset all configuration for profile "
            f"'{get_active_profile()}' to defaults?"
        )
        if not confirm:
            print_info("Reset cancelled.")
            raise typer.Exit(0)

        config.reset()
        print_success("Configuration reset to defaults")

    except typer.Exit:
        # Without this, the handler below catches our own Exit(0) from a
        # declined confirmation and turns it into a failure.
        raise
    except Exception as e:
        print_error(f"Failed to reset configuration: {str(e)}")
        raise typer.Exit(1)
