"""Tests for named profiles, driven through the real CLI app."""

import json
import urllib.parse
from pathlib import Path

import keyring
import pytest
import responses
from typer.testing import CliRunner

from getjobber_cli.api.client import GraphQLClient, create_client, execute_query
from getjobber_cli.api.queries import GET_ACCOUNT
from getjobber_cli.auth.oauth import OAuthFlow
from getjobber_cli.auth.token_manager import get_token_manager
from getjobber_cli.cli import app
from getjobber_cli.constants import API_BASE_URL, OAUTH_TOKEN_URL
from getjobber_cli.utils.config import get_config
from getjobber_cli.utils.errors import NotAuthenticatedError, ValidationError
from getjobber_cli.utils.profiles import set_active_profile, validate_profile_name

runner = CliRunner()

PROFILES = ["default", "acme", "globex"]


def run(*args, profile=None, **kwargs):
    prefix = ["--profile", profile] if profile else []
    result = runner.invoke(app, [*prefix, *args], **kwargs)
    # Rich wraps to the terminal width; compare on unwrapped text.
    result.text = " ".join(result.output.split())
    return result


def base_dir():
    return Path.home() / ".getjobber"


@pytest.fixture(params=["keychain", "file"])
def storage(request, monkeypatch):
    """Run the test once per token storage mode."""
    if request.param == "file":

        def unavailable(*args):
            raise RuntimeError("no keychain")

        for name in ("get_password", "set_password", "delete_password"):
            monkeypatch.setattr(keyring, name, unavailable)
    return request.param


@pytest.fixture
def api(monkeypatch):
    """Fake the Jobber API: the account name is derived from the token used."""
    calls = []

    def query(self, query, variables=None):
        token = self.client.transport.headers["Authorization"].removeprefix("Bearer ")
        calls.append((token, query))
        if query == GET_ACCOUNT:
            return {"account": {"id": "1", "name": f"Account of {token}"}}
        return {"used": token}

    monkeypatch.setattr(GraphQLClient, "query", query)
    return calls


@pytest.fixture
def oauth(monkeypatch):
    """Fake the browser flow: the token is derived from the client_id used."""

    def handle_authorization(self, no_browser=False):
        return {
            "access_token": f"at-{self.client_id}",
            "refresh_token": f"rt-{self.client_id}",
            "expires_in": 3600,
        }

    monkeypatch.setattr(OAuthFlow, "handle_authorization", handle_authorization)


def configure(profile):
    for key, value in (("client_id", f"id-{profile}"), ("client_secret", f"secret-{profile}")):
        assert run("config", "set", key, value, profile=profile).exit_code == 0


def store(profile, expires_in=3600):
    get_token_manager(profile).store_tokens(f"at-{profile}", f"rt-{profile}", expires_in)


@pytest.fixture
def logged_in(storage):
    """Three configured, logged-in profiles."""
    for profile in PROFILES:
        configure(profile)
        store(profile)
    return storage


def snapshot():
    return {
        p: (get_config(p).get_all(), get_token_manager(p).get_tokens())
        for p in PROFILES
        if p == "default" or (base_dir() / "profiles" / p).exists()
    }


def assert_only_changed(before, after, profile):
    changed = [p for p in before if before[p] != after[p]]
    assert changed == [profile]


class TestIsolation:
    def test_login_stores_only_the_active_profile(self, storage, oauth, api):
        for profile in PROFILES:
            configure(profile)
            before = snapshot()
            result = run("login", profile=profile)
            assert result.exit_code == 0, result.output
            assert f"Profile: {profile}" in result.text
            assert f"Jobber account: Account of at-id-{profile}" in result.text
            assert_only_changed(before, snapshot(), profile)

        for profile in PROFILES:
            assert get_token_manager(profile).get_tokens()["access_token"] == f"at-id-{profile}"

    @responses.activate
    @pytest.mark.parametrize("profile", PROFILES)
    @pytest.mark.parametrize("command", [("auth", "refresh"), ("query", "{ x }")])
    def test_refresh_uses_only_the_active_profile(self, logged_in, api, profile, command):
        for p in PROFILES:
            store(p, expires_in=-1)
        before = snapshot()
        responses.add(
            responses.POST,
            OAUTH_TOKEN_URL,
            json={"access_token": "fresh", "refresh_token": "fresh-rt", "expires_in": 3600},
        )

        assert run(*command, profile=profile).exit_code == 0

        assert len(responses.calls) == 1
        sent = urllib.parse.parse_qs(responses.calls[0].request.body)
        assert sent["client_id"] == [f"id-{profile}"]
        assert sent["client_secret"] == [f"secret-{profile}"]
        assert sent["refresh_token"] == [f"rt-{profile}"]
        assert_only_changed(before, snapshot(), profile)
        assert get_token_manager(profile).get_tokens()["access_token"] == "fresh"

    @pytest.mark.parametrize("profile", PROFILES)
    def test_logout_clears_only_the_active_profile(self, logged_in, profile):
        before = snapshot()
        result = run("logout", profile=profile, input="y\n")
        assert result.exit_code == 0
        assert f"profile '{profile}'" in result.text
        assert_only_changed(before, snapshot(), profile)
        assert get_token_manager(profile).get_tokens() is None

    def test_logout_clears_an_expired_login(self, logged_in):
        # Its refresh token would otherwise log the next command back in.
        store("acme", expires_in=-1)
        before = snapshot()
        assert run("logout", profile="acme", input="y\n").exit_code == 0
        assert_only_changed(before, snapshot(), "acme")
        assert get_token_manager("acme").get_tokens() is None

    @pytest.mark.parametrize("profile", PROFILES)
    def test_reset_affects_only_the_active_profile(self, logged_in, profile):
        before = snapshot()
        result = run("config", "reset", profile=profile, input="y\n")
        assert result.exit_code == 0
        assert f"profile '{profile}'" in result.text
        assert_only_changed(before, snapshot(), profile)
        assert not get_config(profile).is_configured()

    @pytest.mark.parametrize("profile", PROFILES)
    def test_api_commands_use_the_active_profiles_token(self, logged_in, api, profile):
        commands = [("query", "{ x }")] + [
            (group, "list", "--format=json") for group in ("clients", "jobs", "quotes", "invoices")
        ]
        for command in commands:
            assert run(*command, profile=profile).exit_code == 0
        assert [token for token, _ in api] == [f"at-{profile}"] * len(commands)

    def test_storage_locations(self, logged_in, fake_keyring):
        assert (base_dir() / "config.json").is_file()
        assert (base_dir() / "profiles" / "acme" / "config.json").is_file()
        if logged_in == "file":
            assert (base_dir() / "credentials.enc").is_file()
            assert (base_dir() / "profiles" / "acme" / "credentials.enc").is_file()
        else:
            assert set(fake_keyring) == {
                ("getjobber-cli", "default"),
                ("getjobber-cli:acme", "default"),
                ("getjobber-cli:globex", "default"),
            }

    def test_profile_files_are_private(self):
        configure("acme")
        for path in (base_dir(), base_dir() / "profiles", base_dir() / "profiles" / "acme"):
            assert path.stat().st_mode & 0o777 == 0o700
        config_file = base_dir() / "profiles" / "acme" / "config.json"
        assert config_file.stat().st_mode & 0o777 == 0o600


class TestSelection:
    def test_flag_beats_environment(self, logged_in, api, monkeypatch):
        monkeypatch.setenv("GETJOBBER_PROFILE", "acme")
        run("query", "{ x }")
        run("query", "{ x }", profile="globex")
        run("query", "{ x }", profile="default")
        assert [token for token, _ in api] == ["at-acme", "at-globex", "at-default"]

    def test_neither_uses_default(self, logged_in, api):
        # Straight after a run with a flag: the choice must not carry over.
        run("query", "{ x }", profile="acme")
        run("query", "{ x }")
        assert [token for token, _ in api] == ["at-acme", "at-default"]

    def test_empty_environment_variable_is_an_error(self, logged_in, api):
        result = run("query", "{ x }", env={"GETJOBBER_PROFILE": ""})
        assert result.exit_code == 2
        assert "GETJOBBER_PROFILE" in result.output
        assert api == []


class TestUnknownProfile:
    @pytest.mark.parametrize(
        "command",
        [
            ("login",),
            ("logout",),
            ("auth", "status"),
            ("auth", "refresh"),
            ("config", "get", "client_id"),
            ("config", "list"),
            ("config", "reset"),
            ("clients", "list"),
            ("jobs", "list"),
            ("quotes", "list"),
            ("invoices", "list"),
            ("query", "{ x }"),
        ],
    )
    def test_fails_by_name_and_creates_nothing(self, logged_in, oauth, api, command):
        before = snapshot()
        result = run(*command, profile="acmee", input="y\n")
        assert result.exit_code == 1
        assert "Profile 'acmee' does not exist" in result.text
        assert not (base_dir() / "profiles" / "acmee").exists()
        assert snapshot() == before
        assert api == []

    def test_not_logged_in_fails_by_name(self, storage, api):
        configure("default")
        store("default")
        configure("acme")
        result = run("query", "{ x }", profile="acme")
        assert result.exit_code == 1
        assert "Not authenticated (profile 'acme')" in result.text
        assert "getjobber-cli --profile acme login" in result.text
        assert api == []

    def test_config_set_creates_and_says_so(self):
        result = run("config", "set", "client_id", "x", profile="acme")
        assert "Created profile 'acme'" in result.text
        assert "Created" not in run("config", "set", "client_id", "y", profile="acme").text


class TestNames:
    @pytest.mark.parametrize("name", ["default", "acme", "a", "0", "acme-2_b", "a" * 64])
    def test_valid(self, name):
        assert validate_profile_name(name) == name

    @pytest.mark.parametrize(
        "name",
        ["", ".", "..", "../x", "a/b", "a\\b", "/etc", "Acme", "a b", "a.b", "a:b", "-a", "_a"]
        + ["a\n", "a\0", "é", "a" * 65, "con", "nul", "com1"],
    )
    def test_invalid(self, name):
        with pytest.raises(ValidationError):
            validate_profile_name(name)

    @pytest.mark.parametrize("name", ["../evil", "Acme", ""])
    def test_cli_rejects_before_touching_anything(self, name):
        result = runner.invoke(app, ["--profile", name, "config", "set", "client_id", "x"])
        assert result.exit_code == 2
        assert "Invalid profile name" in result.output
        assert not base_dir().exists()


class TestDefaultUnchanged:
    def test_existing_login_keeps_working(self, storage, fake_keyring, api):
        """Files and keychain entry exactly as 1.3.3 wrote them."""
        base_dir().mkdir(mode=0o700)
        config = {"client_id": "old-id", "client_secret": "old-secret"}
        (base_dir() / "config.json").write_text(json.dumps(config))
        tokens = json.dumps(
            {
                "access_token": "old-at",
                "refresh_token": "old-rt",
                "expires_at": 9999999999,
                "token_type": "Bearer",
            }
        )
        if storage == "file":
            (base_dir() / "credentials.enc").write_text(tokens)
        else:
            fake_keyring[("getjobber-cli", "default")] = tokens

        assert run("query", "{ x }").exit_code == 0
        assert api[0][0] == "old-at"
        assert get_config().get_all() == config
        assert not (base_dir() / "profiles").exists()


class TestProfilesList:
    def test_shows_names_and_state_without_secrets(self, storage):
        configure("default")
        configure("acme")
        configure("globex")
        store("acme")
        store("globex", expires_in=-1)
        (base_dir() / "profiles" / "Not Valid").mkdir()

        result = run("profiles", "list")

        assert result.exit_code == 0
        rows = {
            cells[1].strip(): cells[2].strip()
            for cells in (line.split("│") for line in result.output.splitlines())
            if len(cells) == 4
        }
        assert rows == {
            "default": "not logged in",
            "acme": "logged in",
            "globex": "logged in (token refreshes on next command)",
        }
        for secret in ("id-", "secret-", "at-", "rt-"):
            assert secret not in result.output

    def test_fresh_install_creates_nothing(self):
        result = run("profiles", "list")
        assert "default" in result.output
        assert not base_dir().exists()

    def test_works_when_the_selected_profile_does_not_exist(self):
        assert run("profiles", "list", env={"GETJOBBER_PROFILE": "typo"}).exit_code == 0

    def test_expired_and_unreadable_logins(self):
        configure("acme")
        store("acme", expires_in=-1)
        get_config("acme").reset()
        configure("globex")
        keyring.set_password("getjobber-cli:globex", "default", "not json")
        output = run("profiles", "list").output
        assert "login expired" in output
        assert "unreadable" in output


class TestAccountName:
    @pytest.fixture
    def broken_api(self, monkeypatch):
        def query(self, query, variables=None):
            raise RuntimeError("service unavailable")

        monkeypatch.setattr(GraphQLClient, "query", query)

    def test_status_shows_profile_and_account(self, logged_in, api):
        result = run("auth", "status", profile="acme")
        assert result.exit_code == 0
        assert "Profile: acme" in result.text
        assert "Jobber account: Account of at-acme" in result.text

    def test_failed_lookup_keeps_the_login(self, storage, oauth, broken_api):
        configure("acme")
        result = run("login", profile="acme")
        assert result.exit_code == 0
        assert "Successfully authenticated" in result.text
        assert "Could not look up the connected Jobber account" in result.text
        assert get_token_manager("acme").get_tokens()["access_token"] == "at-id-acme"

    def test_failed_lookup_does_not_fail_status(self, logged_in, broken_api):
        result = run("auth", "status")
        assert result.exit_code == 0
        assert "Could not look up the connected Jobber account" in result.text

    def test_name_is_printed_literally(self, logged_in, monkeypatch):
        monkeypatch.setattr(
            GraphQLClient, "query", lambda *a: {"account": {"id": "1", "name": "A [red]B"}}
        )
        assert "Jobber account: A [red]B" in run("auth", "status").text


class TestNoBrowser:
    @responses.activate
    @pytest.mark.parametrize("flags,opened", [((), 1), (("--no-browser",), 0)])
    def test_prints_url_instead_of_opening(self, monkeypatch, api, flags, opened):
        configure("acme")
        responses.add(
            responses.POST, OAUTH_TOKEN_URL, json={"access_token": "at", "refresh_token": "rt"}
        )
        browser = []
        monkeypatch.setattr("webbrowser.open", lambda url: browser.append(url) or True)

        class FakeServer:
            def __init__(self, flow):
                self.flow = flow

            def wait_for_callback(self, timeout):
                return {"authorization_code": "code", "state": self.flow.state}

            def stop(self):
                pass

        monkeypatch.setattr(OAuthFlow, "start_callback_server", lambda self: FakeServer(self))

        result = run("login", *flags, profile="acme")

        assert result.exit_code == 0, result.output
        assert len(browser) == opened
        assert ("oauth/authorize?" in result.output) is (not opened)
        assert ("Your browser will open" in result.output) is bool(opened)
        if not opened:
            assert "redirect_uri=http%3A%2F%2Flocalhost%3A8888%2Fcallback" in result.output


@responses.activate
def test_failures_are_logged_and_reported_per_profile():
    responses.post(API_BASE_URL, status=401, json={"message": "no"})
    logs = {
        "default": base_dir() / "failures.log",
        "acme": base_dir() / "profiles" / "acme" / "failures.log",
    }
    for count, (profile, log) in enumerate(logs.items(), start=1):
        set_active_profile(profile)
        with pytest.raises(NotAuthenticatedError, match=f"profile '{profile}'.*HTTP 401"):
            execute_query(create_client("token"), "query { __typename }")
        assert len(log.read_text().splitlines()) == 1
        assert sum(path.exists() for path in logs.values()) == count
