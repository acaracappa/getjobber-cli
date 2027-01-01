"""Failed HTTP responses, exercised through the real transport against a local server."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from getjobber_cli.api.client import create_client, execute_query
from getjobber_cli.constants import FAILURE_LOG_MAX_BYTES, FAILURE_LOG_MAX_PAGE_CHARS
from getjobber_cli.utils.errors import GraphQLError, NotAuthenticatedError, RateLimitError

QUERY = "query Ping { __typename }"
MUTATION = 'mutation AddNote { requestCreateNote(message: "sample note") { id } }'
IDS = {"x-request-id": "req-1", "CF-Ray": "ray-1"}


class FakeJobber:
    """Serves one canned reply and counts requests."""

    def __init__(self):
        self.requests = 0
        self.reply(200, '{"data": {"__typename": "Query"}}')

    def reply(self, status, body="{}", content_type="application/json", **headers):
        self.status, self.body = status, body
        self.headers = {**IDS, "Content-Type": content_type, **headers}
        self.drop = False


@pytest.fixture
def jobber():
    fake = FakeJobber()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            fake.requests += 1
            self.rfile.read(int(self.headers["Content-Length"]))
            if fake.drop:
                self.close_connection = True
                return
            body = fake.body.encode()
            self.send_response(fake.status)
            for name, value in fake.headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    fake.client = create_client("secret-token", f"http://127.0.0.1:{server.server_port}/graphql")
    yield fake
    server.shutdown()
    server.server_close()


def entries(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_403_keeps_original_text_and_adds_ids(jobber):
    jobber.reply(403)
    with pytest.raises(GraphQLError) as info:
        execute_query(jobber.client, MUTATION)
    text = str(info.value)
    assert text.startswith("GraphQL Error: 403 Client Error: Forbidden for url: ")
    assert text.endswith("(HTTP 403, request ID req-1, CF-Ray ray-1)")
    assert info.value.status_code == 403


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_mutation_is_sent_once(jobber, status):
    jobber.reply(status)
    with pytest.raises((GraphQLError, RateLimitError)):
        execute_query(jobber.client, MUTATION)
    assert jobber.requests == 1


def test_mutation_is_sent_once_when_connection_drops(jobber, failure_log):
    jobber.drop = True
    with pytest.raises(GraphQLError):
        execute_query(jobber.client, MUTATION)
    assert jobber.requests == 1
    [entry] = entries(failure_log)
    assert entry["error"] == "ConnectionError"
    assert "status" not in entry


def test_query_is_retried_and_keeps_final_status(jobber):
    jobber.reply(503)
    with pytest.raises(GraphQLError) as info:
        execute_query(jobber.client, QUERY)
    assert jobber.requests == 4
    assert info.value.status_code == 503


def test_query_is_retried_when_connection_drops(jobber):
    jobber.drop = True
    with pytest.raises(GraphQLError):
        execute_query(jobber.client, QUERY)
    assert jobber.requests == 4


def test_mutation_after_query_on_same_client_is_not_retried(jobber):
    execute_query(jobber.client, QUERY)
    jobber.reply(500)
    with pytest.raises(GraphQLError):
        execute_query(jobber.client, MUTATION)
    assert jobber.requests == 2


def test_401_raises_not_authenticated(jobber):
    jobber.reply(401)
    with pytest.raises(NotAuthenticatedError, match="request ID req-1"):
        execute_query(jobber.client, QUERY)


def test_429_raises_rate_limit_with_retry_after(jobber):
    jobber.reply(429, **{"Retry-After": "7"})
    with pytest.raises(RateLimitError) as info:
        execute_query(jobber.client, MUTATION)
    assert info.value.retry_after == 7


@pytest.mark.parametrize("number", ["401", "429"])
def test_numbers_in_messages_are_not_read_as_statuses(jobber, number):
    jobber.reply(403, **{"x-request-id": number})
    with pytest.raises(GraphQLError):
        execute_query(jobber.client, QUERY)


def test_graphql_errors_on_http_200_read_as_before(jobber, failure_log):
    jobber.reply(200, '{"errors": [{"message": "No such field for Jane Sample"}]}')
    with pytest.raises(GraphQLError) as info:
        execute_query(jobber.client, QUERY)
    assert str(info.value) == "GraphQL Error: No such field for Jane Sample"
    assert "Jane" not in failure_log.read_text()


def test_syntax_error_is_not_sent_or_logged(jobber, failure_log):
    with pytest.raises(GraphQLError):
        execute_query(jobber.client, "query {")
    assert jobber.requests == 0
    assert not failure_log.exists()


def test_log_entry_has_ids_but_no_request_or_json_body(jobber, failure_log):
    jobber.reply(403, '{"message": "sample note rejected"}')
    with pytest.raises(GraphQLError):
        execute_query(jobber.client, MUTATION)
    [entry] = entries(failure_log)
    assert entry["status"] == 403
    assert entry["x-request-id"] == "req-1"
    assert entry["cf-ray"] == "ray-1"
    assert entry["operations"] == [
        {"type": "mutation", "name": "AddNote", "fields": ["requestCreateNote"]}
    ]
    raw = failure_log.read_text()
    assert "sample note" not in raw
    assert "secret-token" not in raw
    assert failure_log.stat().st_mode & 0o777 == 0o600


def test_html_page_is_logged_and_capped(jobber, failure_log):
    jobber.reply(403, "<h1>Blocked</h1>" + "x" * 20000, "text/html; charset=UTF-8")
    with pytest.raises(GraphQLError):
        execute_query(jobber.client, MUTATION)
    [entry] = entries(failure_log)
    assert entry["page"].startswith("<h1>Blocked</h1>")
    assert len(entry["page"]) == FAILURE_LOG_MAX_PAGE_CHARS


@pytest.mark.parametrize("echo", ["sample  note", "O&#39;Sample", "5550100", "secret-token"])
def test_html_page_repeating_request_data_is_omitted(jobber, failure_log, echo):
    jobber.reply(403, f"<p>{echo}</p>", "text/html")
    with pytest.raises(GraphQLError):
        execute_query(jobber.client, MUTATION, {"input": {"name": "O'Sample", "phones": [5550100]}})
    [entry] = entries(failure_log)
    assert entry["page"] == "[omitted: repeats request data]"


def test_log_rotates_at_size_cap(jobber, failure_log):
    failure_log.parent.mkdir(parents=True)
    failure_log.write_text("x" * FAILURE_LOG_MAX_BYTES)
    jobber.reply(403)
    with pytest.raises(GraphQLError):
        execute_query(jobber.client, QUERY)
    assert len(entries(failure_log)) == 1
    assert failure_log.with_name("failures.log.1").stat().st_size == FAILURE_LOG_MAX_BYTES


def test_unwritable_log_does_not_hide_the_failure(jobber, failure_log):
    failure_log.parent.write_text("a file where the directory should be")
    jobber.reply(403)
    with pytest.raises(GraphQLError, match="403"):
        execute_query(jobber.client, QUERY)
