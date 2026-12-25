"""Authentication commands for GetJobber CLI."""

import typer
from datetime import datetime

from rich.markup import escape
from typing_extensions import Annotated

from getjobber_cli.api.client import GraphQLClient
from getjobber_cli.api.queries import GET_ACCOUNT
from getjobber_cli.auth.oauth import OAuthFlow
from getjobber_cli.auth.token_manager import get_token_manager
from getjobber_cli.utils.config import get_config
from getjobber_cli.utils.errors import ConfigurationError, NotAuthenticatedError, OAuthError
from getjobber_cli.utils.formatters import print_error, print_info, print_success, print_warning
from getjobber_cli.utils.profiles import cli_command, get_active_profile


def _show_account(access_token: str) -> None:
    """Print the connected Jobber account's name, or a warning if the lookup fails."""
    try:
        name = GraphQLClient(access_token).query(GET_ACCOUNT)["account"]["name"]
    except Exception as e:
        print_warning(f"Could not look up the connected Jobber account: {escape(str(e))}")
        return
    print_info(f"Jobber account: {escape(name)}")


def login(
    no_browser: Annotated[
        bool,
        typer.Option(
            "--no-browser",
            help="Print the authorization URL instead of opening it, for use in a "
            "private window or another browser profile on this computer",
        ),
    ] = False,
):
    """Authenticate with GetJobber using OAuth 2.0."""
    try:
        # Get configuration
        config = get_config()

        # Check if OAuth credentials are configured
        if not config.is_configured():
            print_error(f"OAuth credentials not configured for profile '{get_active_profile()}'.")
            print_info("Please configure your OAuth credentials first:")
            print_info(f"  {cli_command('config set client_id YOUR_CLIENT_ID')}")
            print_info(f"  {cli_command('config set client_secret YOUR_CLIENT_SECRET')}")
            print_info("\nFor setup instructions, visit the documentation.")
            raise typer.Exit(1)

        client_id = config.get("client_id")
        client_secret = config.get("client_secret")

        # Initialize OAuth flow
        oauth_flow = OAuthFlow(client_id=client_id, client_secret=client_secret)

        print_info("Starting OAuth authentication flow...")
        if not no_browser:
            print_info("Your browser will open to authorize the application.")

        # Handle authorization
        token_response = oauth_flow.handle_authorization(no_browser=no_browser)

        # Store tokens
        token_manager = get_token_manager()
        token_manager.store_tokens(
            access_token=token_response["access_token"],
            refresh_token=token_response["refresh_token"],
            expires_in=token_response.get("expires_in", 3600),
            token_type=token_response.get("token_type", "Bearer"),
        )

        print_success("Successfully authenticated with GetJobber!")
        print_info(f"Profile: {get_active_profile()}")
        _show_account(token_response["access_token"])

        # Show expiry information
        expiry_time = token_manager.get_expiry_time()
        if expiry_time:
            expiry_datetime = datetime.fromtimestamp(expiry_time)
            print_info(f"Token expires at: {expiry_datetime.strftime('%Y-%m-%d %H:%M:%S')}")

    except (ConfigurationError, NotAuthenticatedError) as e:
        print_error(str(e))
        raise typer.Exit(1)
    except OAuthError as e:
        print_error(f"Authentication failed: {str(e)}")
        raise typer.Exit(1)
    except typer.Exit:
        # Without this, the handler below catches our own Exit(0) from a
        # declined confirmation and turns it into a failure.
        raise
    except Exception as e:
        print_error(f"Unexpected error: {str(e)}")
        raise typer.Exit(1)


def logout():
    """Clear stored authentication credentials."""
    try:
        token_manager = get_token_manager()

        # An expired login still holds a refresh token, so it must be cleared too
        if not token_manager.get_tokens():
            print_info(f"Profile '{get_active_profile()}' is not currently authenticated.")
            raise typer.Exit(0)

        # Confirm logout
        confirm = typer.confirm(
            f"Are you sure you want to logout of profile '{get_active_profile()}'?"
        )
        if not confirm:
            print_info("Logout cancelled.")
            raise typer.Exit(0)

        # Clear tokens
        token_manager.clear_tokens()
        print_success(f"Successfully logged out of profile '{get_active_profile()}'.")

    except typer.Exit:
        # Without this, the handler below catches our own Exit(0) from a
        # declined confirmation and turns it into a failure.
        raise
    except Exception as e:
        print_error(f"Error during logout: {str(e)}")
        raise typer.Exit(1)


def status():
    """Show authentication status."""
    try:
        token_manager = get_token_manager()
        config = get_config()

        print_info("Authentication Status\n")
        print_info(f"Profile: {get_active_profile()}")

        # Check configuration
        if config.is_configured():
            client_id = config.get("client_id")
            masked_id = f"{client_id[:8]}...{client_id[-4:]}" if len(client_id) > 12 else client_id
            print_info(f"Client ID: {masked_id}")
        else:
            print_error("OAuth credentials not configured")

        # Check authentication
        if token_manager.is_authenticated():
            print_success("Status: Authenticated")
            _show_account(token_manager.get_tokens()["access_token"])

            # Show expiry
            expiry_time = token_manager.get_expiry_time()
            if expiry_time:
                expiry_datetime = datetime.fromtimestamp(expiry_time)
                current_time = datetime.now()
                time_remaining = expiry_datetime - current_time

                print_info(f"Token expires: {expiry_datetime.strftime('%Y-%m-%d %H:%M:%S')}")
                print_info(f"Time remaining: {str(time_remaining).split('.')[0]}")
        else:
            token_data = token_manager.get_tokens()
            if token_data and token_data.get("refresh_token") and config.is_configured():
                # Expired but recoverable: the next command refreshes on its own.
                print_info("Status: Token expired (refreshes automatically on next command)")
                print_info("Jobber account: shown once the token is refreshed")
                print_info(f"Run '{cli_command('auth refresh')}' to renew it now")
            else:
                print_error("Status: Not authenticated")
                print_info(f"Run '{cli_command('login')}' to authenticate")

    except typer.Exit:
        # Without this, the handler below catches our own Exit(0) from a
        # declined confirmation and turns it into a failure.
        raise
    except Exception as e:
        print_error(f"Error checking status: {str(e)}")
        raise typer.Exit(1)


def refresh():
    """Manually refresh access token."""
    try:
        token_manager = get_token_manager()
        config = get_config()

        # Check if authenticated
        token_data = token_manager.get_tokens()
        if not token_data:
            print_error(
                f"Not authenticated (profile '{get_active_profile()}'). Please login first."
            )
            raise typer.Exit(1)

        # Get refresh token
        refresh_token = token_data.get("refresh_token")
        if not refresh_token:
            print_error("No refresh token available. Please login again.")
            raise typer.Exit(1)

        # Get OAuth credentials
        if not config.is_configured():
            print_error(f"OAuth credentials not configured for profile '{get_active_profile()}'.")
            raise typer.Exit(1)

        # Refresh token — same path the client uses automatically on expiry
        print_info("Refreshing access token...")
        if not token_manager.refresh_tokens():
            print_error("Token refresh failed.")
            print_info(f"Please login again: {cli_command('login')}")
            raise typer.Exit(1)

        print_success("Access token refreshed successfully!")

        # Show expiry information
        expiry_time = token_manager.get_expiry_time()
        if expiry_time:
            expiry_datetime = datetime.fromtimestamp(expiry_time)
            print_info(f"Token expires at: {expiry_datetime.strftime('%Y-%m-%d %H:%M:%S')}")

    except OAuthError as e:
        print_error(f"Token refresh failed: {str(e)}")
        print_info(f"Please login again: {cli_command('login')}")
        raise typer.Exit(1)
    except typer.Exit:
        # Without this, the handler below catches our own Exit(0) from a
        # declined confirmation and turns it into a failure.
        raise
    except Exception as e:
        print_error(f"Error refreshing token: {str(e)}")
        raise typer.Exit(1)
