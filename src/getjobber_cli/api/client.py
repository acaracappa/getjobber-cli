"""GraphQL client for GetJobber API."""

from typing import Any, Dict, Optional

import requests
from gql import Client, gql

from getjobber_cli.api.transport import JobberTransport
from getjobber_cli.auth.token_manager import get_token_manager
from getjobber_cli.constants import API_BASE_URL, API_VERSION, DEFAULT_RETRIES, DEFAULT_TIMEOUT
from getjobber_cli.utils.errors import GraphQLError, NotAuthenticatedError, RateLimitError
from getjobber_cli.utils.failure_log import log_failure
from getjobber_cli.utils.profiles import cli_command, get_active_profile


def create_client(access_token: str, api_url: str = API_BASE_URL) -> Client:
    """Create configured GraphQL client.

    Args:
        access_token: OAuth access token for authentication.
        api_url: API endpoint URL.

    Returns:
        Configured GQL Client instance.

    Raises:
        NotAuthenticatedError: If access token is not provided.
    """
    if not access_token:
        raise NotAuthenticatedError()

    # Configure transport with authentication
    transport = JobberTransport(
        url=api_url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "X-JOBBER-GRAPHQL-VERSION": API_VERSION,
        },
        timeout=DEFAULT_TIMEOUT,
        verify=True,
        retries=DEFAULT_RETRIES,
    )

    # Create client with schema introspection
    client = Client(
        transport=transport,
        fetch_schema_from_transport=False,  # Disable for now, can be enabled later
    )

    return client


def _http_details(response: Optional[requests.Response]) -> str:
    """Describe a failed HTTP response, for the end of an error message."""
    if response is None or response.ok:
        return ""
    parts = [f"HTTP {response.status_code}"]
    for label, header in (("request ID", "x-request-id"), ("CF-Ray", "cf-ray")):
        if header in response.headers:
            parts.append(f"{label} {response.headers[header]}")
    return f" ({', '.join(parts)})"


def execute_query(client: Client, query: str, variables: Optional[Dict[str, Any]] = None) -> Dict:
    """Execute a GraphQL query.

    Args:
        client: GQL Client instance.
        query: GraphQL query string.
        variables: Optional query variables.

    Returns:
        Query result dictionary.

    Raises:
        GraphQLError: If query execution fails.
        NotAuthenticatedError: If the API rejects the access token.
        RateLimitError: If the API rate limit is exceeded.
    """
    try:
        parsed_query = gql(query)
    except Exception as e:
        raise GraphQLError(str(e))

    try:
        return client.execute(parsed_query, variable_values=variables)
    except Exception as e:
        response: Optional[requests.Response] = getattr(client.transport, "last_response", None)
        log_failure(parsed_query.document, variables, response, e)

        status = response.status_code if response is not None else None
        details = _http_details(response)

        if status == 401:
            raise NotAuthenticatedError(
                f"Authentication failed for profile '{get_active_profile()}'. "
                f"Please login again.{details}"
            )

        if response is not None and status == 429:
            retry_after = response.headers.get("retry-after", "")
            raise RateLimitError(
                f"API rate limit exceeded. Please try again later.{details}",
                retry_after=int(retry_after) if retry_after.isdecimal() else None,
            )

        errors = getattr(e, "errors", None)
        if errors:
            # Query-cost throttling returns a GraphQL error with code THROTTLED
            # (not an HTTP 429); see docs/using_jobbers_api/api_rate_limits
            for error in errors:
                if (
                    isinstance(error, dict)
                    and error.get("extensions", {}).get("code") == "THROTTLED"
                ):
                    raise RateLimitError()
            raise GraphQLError(
                "GraphQL query failed", errors=errors, status_code=status, details=details
            )

        raise GraphQLError(str(e), status_code=status, details=details)


def execute_mutation(
    client: Client, mutation: str, variables: Optional[Dict[str, Any]] = None
) -> Dict:
    """Execute a GraphQL mutation.

    Args:
        client: GQL Client instance.
        mutation: GraphQL mutation string.
        variables: Optional mutation variables.

    Returns:
        Mutation result dictionary.

    Raises:
        GraphQLError: If mutation execution fails.
        JobberAPIError: If API returns an error.
    """
    # Mutations use the same execution as queries
    return execute_query(client, mutation, variables)


class GraphQLClient:
    """Wrapper class for GraphQL client operations."""

    def __init__(self, access_token: str):
        """Initialize GraphQL client wrapper.

        Args:
            access_token: OAuth access token.
        """
        self.client = create_client(access_token)

    def query(self, query: str, variables: Optional[Dict[str, Any]] = None) -> Dict:
        """Execute a GraphQL query.

        Args:
            query: GraphQL query string.
            variables: Optional query variables.

        Returns:
            Query result dictionary.
        """
        return execute_query(self.client, query, variables)

    def mutate(self, mutation: str, variables: Optional[Dict[str, Any]] = None) -> Dict:
        """Execute a GraphQL mutation.

        Args:
            mutation: GraphQL mutation string.
            variables: Optional mutation variables.

        Returns:
            Mutation result dictionary.
        """
        return execute_mutation(self.client, mutation, variables)


def get_authenticated_client() -> "GraphQLClient":
    """Build a GraphQL client from the stored credentials.

    An expired token is refreshed automatically when a refresh token and
    OAuth credentials are available.

    Returns:
        GraphQLClient instance.

    Raises:
        NotAuthenticatedError: If there is no usable access token.
    """
    access_token = get_token_manager().get_access_token()
    if access_token is None:
        raise NotAuthenticatedError(
            f"Not authenticated (profile '{get_active_profile()}'). "
            f"Please run '{cli_command('login')}' first."
        )
    return GraphQLClient(access_token)
