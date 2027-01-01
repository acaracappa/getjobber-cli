"""Token storage and management for GetJobber CLI."""

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

import keyring

from getjobber_cli.constants import (
    CREDENTIALS_FILE_NAME,
    DEFAULT_PROFILE,
    DEFAULT_TOKEN_EXPIRY,
    KEYRING_SERVICE_NAME,
    KEYRING_USERNAME,
    TOKEN_EXPIRY_BUFFER,
)
from getjobber_cli.auth.oauth import OAuthFlow
from getjobber_cli.utils.config import get_config
from getjobber_cli.utils.errors import OAuthError, TokenExpiredError, TokenStorageError
from getjobber_cli.utils.profiles import (
    get_active_profile,
    keyring_service,
    profile_dir,
    require_profile,
)


class TokenManager:
    """Manages secure storage and retrieval of OAuth tokens."""

    def __init__(self, config_dir: Optional[Path] = None, profile: str = DEFAULT_PROFILE):
        """Initialize token manager.

        Args:
            config_dir: Optional custom config directory path.
                       Defaults to the profile's own directory.
            profile: Profile whose tokens this manages.
        """
        self.profile = profile
        self.keyring_service = keyring_service(profile)
        if config_dir is None:
            self.config_dir = profile_dir(profile)
        else:
            self.config_dir = config_dir

        self.credentials_file = self.config_dir / CREDENTIALS_FILE_NAME
        self.use_keyring = self._check_keyring_available()

    def _check_keyring_available(self) -> bool:
        """Check if keyring is available and working.

        Returns:
            True if keyring is available, False otherwise.
        """
        try:
            # Try to access keyring
            keyring.get_password(KEYRING_SERVICE_NAME, "test")
            return True
        except Exception:
            return False

    def _ensure_config_dir(self) -> None:
        """Create config directory if it doesn't exist."""
        if not self.config_dir.exists():
            self.config_dir.mkdir(parents=True, exist_ok=True)
            self.config_dir.chmod(0o700)

    def store_tokens(
        self,
        access_token: str,
        refresh_token: str,
        expires_in: int = DEFAULT_TOKEN_EXPIRY,
        token_type: str = "Bearer",
    ) -> None:
        """Store tokens securely.

        Args:
            access_token: OAuth access token.
            refresh_token: OAuth refresh token.
            expires_in: Token expiry time in seconds.
            token_type: Token type (usually "Bearer").

        Raises:
            TokenStorageError: If token storage fails.
        """
        # Calculate expiry timestamp
        expiry_time = int(time.time()) + expires_in

        token_data = {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_at": expiry_time,
            "token_type": token_type,
        }

        token_json = json.dumps(token_data)

        try:
            if self.use_keyring:
                # Store in OS keychain
                keyring.set_password(self.keyring_service, KEYRING_USERNAME, token_json)
            else:
                # Fallback to a permissions-protected file (not encrypted)
                self._ensure_config_dir()
                with open(
                    self.credentials_file, "w", opener=lambda p, fl: os.open(p, fl, 0o600)
                ) as f:
                    f.write(token_json)
                # Set strict permissions
                self.credentials_file.chmod(0o600)
        except Exception as e:
            raise TokenStorageError(f"Failed to store tokens: {str(e)}")

    def get_tokens(self) -> Optional[dict]:
        """Retrieve stored tokens.

        Returns:
            Dictionary with token data, or None if no tokens stored.

        Raises:
            TokenStorageError: If token retrieval fails.
        """
        try:
            if self.use_keyring:
                # Retrieve from OS keychain
                token_json = keyring.get_password(self.keyring_service, KEYRING_USERNAME)
                if not token_json:
                    return None
            else:
                # Retrieve from file
                if not self.credentials_file.exists():
                    return None
                with open(self.credentials_file, "r") as f:
                    token_json = f.read()

            token_data: Dict[Any, Any] = json.loads(token_json)
            return token_data

        except json.JSONDecodeError:
            raise TokenStorageError("Corrupted token data. Please login again.")
        except Exception as e:
            raise TokenStorageError(f"Failed to retrieve tokens: {str(e)}")

    def clear_tokens(self) -> None:
        """Clear stored tokens.

        Raises:
            TokenStorageError: If token clearing fails.
        """
        try:
            if self.use_keyring:
                # Clear from OS keychain
                try:
                    keyring.delete_password(self.keyring_service, KEYRING_USERNAME)
                except keyring.errors.PasswordDeleteError:
                    # Token already cleared or doesn't exist
                    pass
            else:
                # Remove credentials file
                if self.credentials_file.exists():
                    self.credentials_file.unlink()
        except Exception as e:
            raise TokenStorageError(f"Failed to clear tokens: {str(e)}")

    def is_expired(self, token_data: dict) -> bool:
        """Check if token is expired.

        Args:
            token_data: Token data dictionary.

        Returns:
            True if token is expired or will expire soon.
        """
        expires_at = int(token_data.get("expires_at", 0))
        current_time = int(time.time())

        # Consider token expired if it expires within buffer time
        return current_time >= (expires_at - TOKEN_EXPIRY_BUFFER)

    def refresh_tokens(self) -> bool:
        """Exchange the stored refresh token for a fresh access token.

        Returns:
            True if new tokens were stored, False if refreshing was not
            possible — no stored tokens, no refresh token, OAuth credentials
            not configured, or the provider rejected the refresh.
        """
        token_data = self.get_tokens()
        if not token_data:
            return False

        refresh_token = token_data.get("refresh_token")
        if not refresh_token:
            return False

        config = get_config(self.profile)
        if not config.is_configured():
            return False

        try:
            response = OAuthFlow(
                client_id=config.get("client_id"),
                client_secret=config.get("client_secret"),
            ).refresh_access_token(refresh_token)
            self.store_tokens(
                access_token=response["access_token"],
                refresh_token=response.get("refresh_token", refresh_token),
                expires_in=response.get("expires_in", DEFAULT_TOKEN_EXPIRY),
                token_type=response.get("token_type", "Bearer"),
            )
        except (OAuthError, TokenStorageError, KeyError):
            return False
        return True

    def get_access_token(self) -> Optional[str]:
        """Get a valid access token, refreshing it first if it has expired.

        Returns:
            Access token string, or None if no valid token is available and
            refreshing did not produce one.
        """
        token_data = self.get_tokens()
        if not token_data:
            return None

        if self.is_expired(token_data):
            if not self.refresh_tokens():
                return None
            token_data = self.get_tokens()
            if not token_data or self.is_expired(token_data):
                return None

        return token_data.get("access_token")

    def get_refresh_token(self) -> Optional[str]:
        """Get refresh token.

        Returns:
            Refresh token string, or None if no token available.
        """
        token_data = self.get_tokens()
        if not token_data:
            return None

        return token_data.get("refresh_token")

    def get_expiry_time(self) -> Optional[int]:
        """Get token expiry timestamp.

        Returns:
            Expiry timestamp, or None if no token available.
        """
        token_data = self.get_tokens()
        if not token_data:
            return None

        return token_data.get("expires_at")

    def is_authenticated(self) -> bool:
        """Check if user is authenticated with valid token.

        Returns:
            True if authenticated with valid token, False otherwise.
        """
        token_data = self.get_tokens()
        if not token_data:
            return False

        return not self.is_expired(token_data)


def get_token_manager(profile: Optional[str] = None) -> TokenManager:
    """Get a profile's token manager.

    Args:
        profile: Profile name. Defaults to the active profile.

    Returns:
        TokenManager instance.

    Raises:
        ProfileNotFoundError: If the profile does not exist.
    """
    profile = profile or get_active_profile()
    require_profile(profile)
    return TokenManager(profile=profile)
