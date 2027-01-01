"""Local log of failed API calls, for diagnosing them afterwards.

Entries never include the token, the query, variables, error messages or JSON
response bodies, because those can contain customer details.
"""

import html
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

import requests
from graphql import (
    DocumentNode,
    FieldNode,
    OperationDefinitionNode,
    StringValueNode,
    Visitor,
    visit,
)

from getjobber_cli.constants import (
    FAILURE_LOG_MAX_BYTES,
    FAILURE_LOG_MAX_PAGE_CHARS,
    FAILURE_LOG_NAME,
)
from getjobber_cli.utils.profiles import get_active_profile, profile_dir

LOGGED_HEADERS = (
    "x-request-id",
    "cf-ray",
    "cf-mitigated",
    "retry-after",
    "date",
    "server",
    "content-type",
)
MAX_HEADER_CHARS = 200


def failure_log_path() -> Path:
    """Location of the active profile's failure log."""
    return profile_dir(get_active_profile()) / FAILURE_LOG_NAME


def log_failure(
    document: DocumentNode,
    variables: Optional[Dict[str, Any]],
    response: Optional[requests.Response],
    error: BaseException,
) -> None:
    """Append one failed API call to the log.

    A log that cannot be written never hides the original failure.
    """
    entry: Dict[str, Any] = {
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "operations": _describe_operations(document),
        "error": type(error.__cause__ or error).__name__,
    }
    if response is not None:
        entry["status"] = response.status_code
        for name in LOGGED_HEADERS:
            if name in response.headers:
                entry[name] = response.headers[name][:MAX_HEADER_CHARS]
        page = _error_page(response, document, variables)
        if page:
            entry["page"] = page

    try:
        _append(failure_log_path(), json.dumps(entry) + "\n")
    except OSError:
        pass


def _append(path: Path, line: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size + len(line) > FAILURE_LOG_MAX_BYTES:
        path.replace(path.with_name(path.name + ".1"))
    with open(path, "a", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(line)


def _describe_operations(document: DocumentNode) -> list[Dict[str, Any]]:
    return [
        {
            "type": node.operation.value,
            "name": node.name.value if node.name else None,
            "fields": [
                field.name.value
                for field in node.selection_set.selections
                if isinstance(field, FieldNode)
            ],
        }
        for node in document.definitions
        if isinstance(node, OperationDefinitionNode)
    ]


def _error_page(
    response: requests.Response,
    document: DocumentNode,
    variables: Optional[Dict[str, Any]],
) -> Optional[str]:
    """The HTML error page, unless it repeats something that was sent."""
    if "text/html" not in response.headers.get("content-type", "").lower():
        return None

    page = response.text
    readable = " ".join(html.unescape(page).split())
    token = str(response.request.headers.get("Authorization", "")).removeprefix("Bearer ")
    for sent in (token, *_sent_values(document, variables)):
        for line in sent.splitlines():
            text = " ".join(line.split())
            if len(text) >= 3 and text in readable:
                return "[omitted: repeats request data]"
    return page[:FAILURE_LOG_MAX_PAGE_CHARS]


def _sent_values(document: DocumentNode, variables: Optional[Dict[str, Any]]) -> list[str]:
    values: list[str] = []

    class CollectStrings(Visitor):
        def enter_string_value(self, node: StringValueNode, *_: Any) -> None:
            values.append(node.value)

    visit(document, CollectStrings())
    values.extend(_strings_in(variables))
    return values


def _strings_in(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for item in value.values():
            yield from _strings_in(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings_in(item)
    elif value is not None and not isinstance(value, bool):
        yield str(value)
