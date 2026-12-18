"""cURL export: escaping, redaction, binary/empty bodies, and the endpoint."""

import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.services.curl_export import (
    REDACTED,
    bash_quote,
    build_curl,
    full_url,
    powershell_quote,
)
from tests.relay_support import make_hook, send


def _working_bash() -> bool:
    """True only if "bash" really runs commands.

    On Windows "bash" is often the WSL launcher, which exists but fails when no
    Linux distribution is installed. A check with shutil.which alone is not enough.
    """
    if shutil.which("bash") is None:
        return False
    try:
        return subprocess.run(["bash", "-c", "printf ok"], capture_output=True, timeout=10).stdout == b"ok"
    except (OSError, subprocess.SubprocessError):
        return False


HAS_BASH = _working_bash()
needs_bash = pytest.mark.skipif(not HAS_BASH, reason="needs a working bash (on Windows: WSL or Git Bash)")

URL = "http://hooks.test/hook/abc"

NASTY_BODIES = [
    "plain text",
    "it's a 'quoted' body",
    "dollar $HOME and `backticks` and $(whoami)",
    'double "quotes" and \\ backslash',
    "line one\nline two\r\nline three",
    "unicode: héllo wörld ✓ 日本語",
    '{"a": "it\'s", "b": [1, 2, 3]}',
    "; rm -rf / # && echo pwned |",
    "-d starts-with-dash",
    "  leading and trailing spaces  ",
    "!history !! expansion",
]


# ------------------------------------------------------------ quoting helpers


@needs_bash
@pytest.mark.parametrize("value", NASTY_BODIES)
def test_bash_quote_round_trips_through_a_real_shell(value: str) -> None:
    result = subprocess.run(["bash", "-c", f"printf %s {bash_quote(value)}"], capture_output=True, check=True)
    assert result.stdout.decode("utf-8") == value


def test_powershell_quote_doubles_every_kind_of_single_quote() -> None:
    assert powershell_quote("it's") == "'it''s'"
    # Windows PowerShell also treats the typographic single quotes as quote characters.
    assert powershell_quote("a‘b’c‚d‛e") == "'a‘‘b’’c‚‚d‛‛e'"
    assert powershell_quote("$x `y` \"z\"") == "'$x `y` \"z\"'"


# ------------------------------------------------------------- command shape


def test_a_get_request_has_no_method_flag_and_no_body() -> None:
    export = build_curl(method="GET", url=URL, headers={"accept": "*/*"}, body=b"")
    assert export.command.startswith("curl")
    assert "-X" not in export.command and "--data" not in export.command
    assert "-H 'accept: */*'" in export.command
    assert export.command.rstrip().endswith(f"'{URL}'")
    assert export.body_included is False


def test_method_body_and_headers_are_included() -> None:
    export = build_curl(
        method="POST", url=URL, headers={"content-type": "application/json"}, body=b'{"a": 1}'
    )
    assert "-X POST" in export.command
    assert "-H 'content-type: application/json'" in export.command
    assert """--data-raw '{"a": 1}'""" in export.command
    assert export.body_included is True
    assert "Content-Type:'" not in export.command  # no extra "send none" header


def test_head_uses_the_head_flag() -> None:
    assert "-I" in build_curl(method="HEAD", url=URL, headers={}, body=b"").command


def test_a_body_without_a_content_type_tells_curl_not_to_invent_one() -> None:
    export = build_curl(method="POST", url=URL, headers={}, body=b"raw")
    assert "-H 'Content-Type:'" in export.command
    assert any("no Content-Type" in note for note in export.notes)


def test_an_empty_body_adds_no_data_flag() -> None:
    export = build_curl(method="POST", url=URL, headers={"content-type": "text/plain"}, body=b"")
    assert "--data" not in export.command
    assert export.body_included is False


def test_binary_bodies_are_left_out_with_a_note() -> None:
    export = build_curl(method="POST", url=URL, headers={}, body=b"\x00\x01\xff\xfe")
    assert "--data" not in export.command
    assert any("binary" in note for note in export.notes)
    assert export.body_included is False


def test_very_large_bodies_are_left_out_with_a_note() -> None:
    export = build_curl(method="POST", url=URL, headers={}, body=b"a" * 100_001)
    assert "--data" not in export.command
    assert any("larger than" in note for note in export.notes)


def test_notes_are_comment_lines_so_the_command_still_runs() -> None:
    export = build_curl(method="POST", url=URL, headers={"authorization": REDACTED}, body=b"\x00")
    first_lines = export.command.split("\n")[: len(export.notes)]
    assert all(line.startswith("# ") for line in first_lines)


# --------------------------------------------------------------- redaction


def test_redacted_values_are_never_written_and_the_header_is_reported() -> None:
    export = build_curl(
        method="POST",
        url=URL,
        headers={"authorization": REDACTED, "x-api-key": REDACTED, "accept": "*/*"},
        body=b"",
    )
    # The marker text itself is not sent as a header value either.
    assert f"authorization: {REDACTED}" not in export.command
    assert "-H 'authorization" not in export.command
    assert "-H 'x-api-key" not in export.command
    assert export.redacted_headers == ["authorization", "x-api-key"]
    assert any("authorization" in note and "Redacted" in note for note in export.notes)
    assert "-H 'accept: */*'" in export.command


def test_curl_managed_headers_are_dropped() -> None:
    export = build_curl(
        method="POST",
        url=URL,
        headers={"host": "x", "content-length": "9", "connection": "close", "accept-encoding": "gzip", "x-keep": "1"},
        body=b"",
    )
    for name in ("host", "content-length", "connection", "accept-encoding"):
        assert f"-H '{name}" not in export.command
    assert "-H 'x-keep: 1'" in export.command


def test_headers_that_cannot_be_written_safely_are_skipped_with_a_note() -> None:
    export = build_curl(
        method="GET", url=URL, headers={"bad name": "x", "ok": "line1\nline2", "fine": "yes"}, body=b""
    )
    assert "-H 'fine: yes'" in export.command
    assert "-H 'ok:" not in export.command
    assert "-H 'bad name" not in export.command
    assert len([n for n in export.notes if "left out" in n]) == 2


def test_a_malformed_method_falls_back_to_get() -> None:
    export = build_curl(method="PO ST;rm", url=URL, headers={}, body=b"")
    assert "-X" not in export.command
    assert any("method" in note for note in export.notes)


def test_a_note_cannot_smuggle_a_command_through_a_header_name() -> None:
    export = build_curl(method="GET", url=URL, headers={"x\nrm -rf /": REDACTED}, body=b"")
    for line in export.command.split("\n"):
        assert line.startswith(("#", "curl", "  "))


# -------------------------------------------------------------- PowerShell


def test_powershell_command_uses_curl_exe_backticks_and_a_temp_file_for_the_body() -> None:
    export = build_curl(
        method="POST", url=URL, headers={"x-a": "1", "content-type": "text/plain"}, body=b"it's here", style="powershell"
    )
    assert export.command.splitlines()[0].startswith("$bodyFile = New-TemporaryFile")
    assert "curl.exe `" in export.command
    assert "WriteAllBytes" in export.command
    assert "'it''s here'" in export.command
    assert '--data-binary "@$($bodyFile.FullName)"' in export.command
    assert export.command.rstrip().endswith("Remove-Item $bodyFile.FullName")
    assert "-X POST" in export.command


def test_powershell_complex_bodies_are_sent_as_base64_so_nothing_is_interpreted() -> None:
    body = 'line1\nline2 "quoted" `tick` $var ’'.encode()
    export = build_curl(method="POST", url=URL, headers={}, body=body, style="powershell")
    assert "FromBase64String" in export.command
    assert "$var" not in export.command and "tick" not in export.command


def test_powershell_skips_header_values_with_double_quotes() -> None:
    export = build_curl(method="GET", url=URL, headers={"x-q": 'a"b', "x-ok": "fine"}, body=b"", style="powershell")
    assert "-H 'x-q" not in export.command
    assert "-H 'x-ok: fine'" in export.command
    assert any("double quote" in note for note in export.notes)


def test_an_unknown_style_is_refused() -> None:
    with pytest.raises(ValueError):
        build_curl(method="GET", url=URL, headers={}, body=b"", style="cmd")


# ---------------------------------------------------------------------- URL


def test_full_url_encodes_path_and_query_including_lists() -> None:
    url = full_url("https://h.example/", "/hook/a b", {"q": "x&y=z", "tag": ["a", "b c"], "e": ""})
    assert url.startswith("https://h.example/hook/a%20b?")
    assert "q=x%26y%3Dz" in url
    assert "tag=a&tag=b+c" in url
    assert "e=" in url


def test_full_url_without_query_has_no_question_mark() -> None:
    assert full_url("https://h.example", "/hook/t", {}) == "https://h.example/hook/t"


# ------------------------------------------- real curl against a real server


class _Echo(BaseHTTPRequestHandler):
    seen: list[dict[str, Any]] = []

    def _record(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        _Echo.seen.append({"method": self.command, "path": self.path, "headers": dict(self.headers), "body": body})
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _record

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def echo_server():
    server = HTTPServer(("127.0.0.1", 0), _Echo)
    _Echo.seen = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", _Echo.seen
    server.shutdown()


@pytest.mark.skipif(shutil.which("curl") is None or not HAS_BASH, reason="needs curl and a working bash")
@pytest.mark.parametrize("body", NASTY_BODIES)
def test_the_bash_command_really_reproduces_the_request(echo_server, body: str) -> None:
    base, seen = echo_server
    raw = body.encode()
    export = build_curl(
        method="POST",
        url=f"{base}/hook/tok?a=1",
        headers={"content-type": "text/plain; charset=utf-8", "x-custom": "it's fine", "authorization": REDACTED},
        body=raw,
    )
    subprocess.run(["bash", "-c", export.command], check=True, capture_output=True)
    request = seen[-1]
    assert request["method"] == "POST"
    assert request["path"] == "/hook/tok?a=1"
    assert request["body"] == raw  # byte for byte, nothing interpreted by the shell
    assert request["headers"]["x-custom"] == "it's fine"
    assert request["headers"]["content-type"] == "text/plain; charset=utf-8"
    assert "authorization" not in {k.lower() for k in request["headers"]}


@pytest.mark.skipif(shutil.which("curl") is None or not HAS_BASH, reason="needs curl and a working bash")
def test_the_bash_command_for_an_empty_body_sends_nothing(echo_server) -> None:
    base, seen = echo_server
    export = build_curl(method="DELETE", url=f"{base}/x", headers={}, body=b"")
    subprocess.run(["bash", "-c", export.command], check=True, capture_output=True)
    assert seen[-1]["method"] == "DELETE" and seen[-1]["body"] == b""


@pytest.mark.skipif(shutil.which("curl") is None or not HAS_BASH, reason="needs curl and a working bash")
def test_a_body_without_content_type_is_sent_without_one(echo_server) -> None:
    base, seen = echo_server
    export = build_curl(method="POST", url=f"{base}/x", headers={}, body=b"a=b")
    subprocess.run(["bash", "-c", export.command], check=True, capture_output=True)
    assert "content-type" not in {k.lower() for k in seen[-1]["headers"]}


# ----------------------------------------------------------------- endpoint


def curl_url(hook: dict[str, Any], capture_id: int, style: str | None = None) -> str:
    suffix = f"?style={style}" if style else ""
    return f"/api/hooks/{hook['id']}/captures/{capture_id}/curl{suffix}"


@pytest.fixture
def hook(api_client: TestClient) -> dict[str, Any]:
    return make_hook(api_client, relay_url=None, name="curl")


def test_endpoint_returns_a_command_for_a_stored_capture(api_client: TestClient, hook) -> None:
    cid = send(
        api_client, hook, content=b'{"x": 1}', params={"a": "1"},
        headers={"Content-Type": "application/json", "Authorization": "Bearer topsecret"},
    ).json()["capture_id"]
    response = api_client.get(curl_url(hook, cid))
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {"command", "style", "notes", "redacted_headers", "body_included"}
    assert data["style"] == "bash"
    assert "-X POST" in data["command"]
    assert f"/hook/{hook['token']}?a=1" in data["command"]
    assert """--data-raw '{"x": 1}'""" in data["command"]
    assert data["body_included"] is True
    # The secret value was never stored, so it can never be exported.
    assert "topsecret" not in response.text
    assert "authorization" in [h.lower() for h in data["redacted_headers"]]


def test_endpoint_powershell_style(api_client: TestClient, hook) -> None:
    cid = send(api_client, hook, content=b"hi").json()["capture_id"]
    data = api_client.get(curl_url(hook, cid, "powershell")).json()
    assert data["style"] == "powershell"
    assert "curl.exe" in data["command"]


def test_endpoint_rejects_an_unknown_style(api_client: TestClient, hook) -> None:
    cid = send(api_client, hook).json()["capture_id"]
    assert api_client.get(curl_url(hook, cid, "cmd")).status_code == 422


def test_endpoint_unknown_capture_and_foreign_hook_are_404(api_client, other_client, hook) -> None:
    cid = send(api_client, hook).json()["capture_id"]
    assert api_client.get(curl_url(hook, cid + 99)).status_code == 404
    assert other_client.get(curl_url(hook, cid)).status_code == 404  # not their hook: same answer as "missing"


def test_endpoint_requires_sign_in(anonymous_client, api_client, hook) -> None:
    cid = send(api_client, hook).json()["capture_id"]
    assert anonymous_client.get(curl_url(hook, cid)).status_code == 401


def test_endpoint_does_not_export_relay_secrets(api_client: TestClient) -> None:
    secret_hook = make_hook(api_client, name="with relay")
    cid = send(api_client, secret_hook, headers={"Authorization": "Bearer relay-secret-xyz"}).json()["capture_id"]
    text = api_client.get(curl_url(secret_hook, cid)).text
    assert "relay-secret-xyz" not in text
