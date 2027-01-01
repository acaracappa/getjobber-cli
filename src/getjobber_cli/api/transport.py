"""HTTP transport for the GetJobber GraphQL API."""

from typing import Any, Optional

import requests
from gql.graphql_request import GraphQLRequest
from gql.transport.exceptions import TransportClosed
from gql.transport.requests import RequestsHTTPTransport
from graphql import DocumentNode, ExecutionResult, OperationDefinitionNode, OperationType
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


def is_read_only(document: DocumentNode) -> bool:
    """Whether every operation in the document is a query."""
    return all(
        node.operation == OperationType.QUERY
        for node in document.definitions
        if isinstance(node, OperationDefinitionNode)
    )


class JobberTransport(RequestsHTTPTransport):
    """Transport that retries queries only and keeps the last HTTP response.

    The stock transport retries every POST. A mutation that Jobber saved but
    answered with a 5xx or a timeout would be sent again and could create a
    duplicate, so mutations are sent exactly once.
    """

    last_response: Optional[requests.Response] = None

    def connect(self) -> None:
        super().connect()
        assert self.session is not None
        self.session.hooks["response"].append(self._keep_response)

    def _keep_response(self, response: requests.Response, *args: Any, **kwargs: Any) -> None:
        self.last_response = response

    def execute(self, request: GraphQLRequest, *args: Any, **kwargs: Any) -> ExecutionResult:
        if self.session is None:
            raise TransportClosed("Transport is not connected")
        self.last_response = None
        if is_read_only(request.document):
            # raise_on_status=False returns the final response once retries run
            # out, instead of an exception that has lost its status and headers.
            adapter = HTTPAdapter(
                max_retries=Retry(
                    total=self.retries,
                    backoff_factor=self.retry_backoff_factor,
                    status_forcelist=self.retry_status_forcelist,
                    allowed_methods=None,
                    raise_on_status=False,
                )
            )
        else:
            adapter = HTTPAdapter(max_retries=0)
        for prefix in ("http://", "https://"):
            self.session.mount(prefix, adapter)
        return super().execute(request, *args, **kwargs)
