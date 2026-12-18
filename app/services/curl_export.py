"""Turning a captured request into a cURL command that can be pasted in a terminal.

The hard part is quoting. The rules used here:

bash / zsh / Git Bash
    Every value goes inside single quotes; a single quote inside a value is
    written '\\'' (close, escaped quote, reopen). Inside single quotes the shell
    does NOTHING else (no $, backticks, !, backslash or newline handling), so
    any text is safe. The body is sent with --data-raw (never -d, which would
    treat a leading @ as a file name and strip newlines).

PowerShell (Windows)
    Values go inside single quotes; a single quote (and the typographic quotes
    that PowerShell also treats as quotes) is doubled. The body is NOT passed as
    an argument: Windows PowerShell 5.1 and PowerShell 7 disagree about how a
    double quote inside an argument reaches curl.exe, so a JSON body would
    break on one of them. It is written to a temporary file with .NET and sent
    with --data-binary @file, which is exact on both. Bodies with line breaks,
    non-ASCII text or other special characters are stored as base64 so nothing
    can be altered by the terminal.

What is never exported: headers that were redacted when captured (their value
does not exist any more, only the name is listed), binary bodies, bodies over
100 KB, and headers curl sets itself. Each omission is written as a comment line
at the top of the command and in `notes`.
"""

import base64
import re
from dataclasses import dataclass, field
from urllib.parse import quote, urlencode

REDACTED = "[REDACTED]"
MAX_BODY_BYTES = 100_000

# curl computes or manages these itself; copying them would be wrong or harmless noise.
SKIPPED_HEADERS = {
    "host",
    "content-length",
    "connection",
    "keep-alive",
    "transfer-encoding",
    "te",
    "trailer",
    "upgrade",
    "proxy-connection",
    "accept-encoding",
}

TOKEN = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")  # RFC 9110 field name / method
POWERSHELL_QUOTES = "'‘’‚‛"


@dataclass
class CurlExport:
    command: str
    style: str
    notes: list[str] = field(default_factory=list)
    redacted_headers: list[str] = field(default_factory=list)
    body_included: bool = False


def bash_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def powershell_quote(value: str) -> str:
    return "'" + "".join(c * 2 if c in POWERSHELL_QUOTES else c for c in value) + "'"


def _comment(text: str) -> str:
    """One line of comment: newlines and control characters in `text` cannot start a command."""
    return "# " + "".join(c if c.isprintable() else "?" for c in text)


def full_url(base_url: str, path: str, query_params: dict) -> str:
    """The address the request was sent to, with its query string re-encoded."""
    url = base_url.rstrip("/") + quote(path, safe="/:@!$&'()*+,;=-._~")
    pairs = []
    for key, value in query_params.items():
        for item in value if isinstance(value, list) else [value]:
            pairs.append((key, item))
    return url + ("?" + urlencode(pairs, doseq=False) if pairs else "")


def _text_body(body: bytes) -> str | None:
    """The body as text, or None when it is binary (not valid UTF-8, or has control bytes)."""
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if any(ord(c) < 32 and c not in "\t\n\r" for c in text) or "\x7f" in text:
        return None
    return text


def _plain_one_line(text: str) -> bool:
    return text.isascii() and text.isprintable()


def build_curl(
    *, method: str, url: str, headers: dict[str, str], body: bytes, style: str = "bash"
) -> CurlExport:
    if style not in ("bash", "powershell"):
        raise ValueError("style must be 'bash' or 'powershell'")
    powershell = style == "powershell"
    quote_ = powershell_quote if powershell else bash_quote
    export = CurlExport(command="", style=style)
    notes = export.notes

    # --- headers -------------------------------------------------------------
    header_args: list[str] = []
    skipped_by_curl: list[str] = []
    has_content_type = False
    for name, value in headers.items():
        lowered = name.lower()
        if value == REDACTED:
            export.redacted_headers.append(name)
            continue
        if lowered in SKIPPED_HEADERS:
            skipped_by_curl.append(name)
            continue
        if not TOKEN.match(name) or any(c in value for c in "\r\n\x00"):
            notes.append(f'Header "{name}" was left out: its name or value cannot be written safely.')
            continue
        if powershell and '"' in value:
            notes.append(
                f'Header "{name}" was left out of the PowerShell command: a double quote inside a '
                "header value is passed differently by Windows PowerShell 5.1 and 7. Use the bash "
                "version or add it by hand."
            )
            continue
        has_content_type = has_content_type or lowered == "content-type"
        header_args.append(f"-H {quote_(f'{name}: {value}')}")
    if export.redacted_headers:
        listed = ", ".join(export.redacted_headers)
        notes.append(
            f"Redacted when captured, so not included (add them yourself if you need them): {listed}."
        )
    if skipped_by_curl:
        notes.append(f"Left out because curl sets them itself: {', '.join(skipped_by_curl)}.")

    # --- method --------------------------------------------------------------
    method = method.upper()
    method_args: list[str] = []
    if not TOKEN.match(method):
        notes.append("The HTTP method could not be written safely; GET was used.")
        method = "GET"
    if method == "HEAD":
        method_args.append("-I")
    elif method != "GET":
        method_args.append(f"-X {method}")

    # --- body ----------------------------------------------------------------
    body_args: list[str] = []
    prefix_lines: list[str] = []
    suffix_lines: list[str] = []
    text = _text_body(body) if body else ""
    if not body:
        pass
    elif text is None:
        notes.append(f"The body ({len(body)} bytes) is binary and was not included.")
    elif len(body) > MAX_BODY_BYTES:
        notes.append(f"The body ({len(body)} bytes) is larger than {MAX_BODY_BYTES} bytes and was not included.")
    else:
        export.body_included = True
        if powershell:
            if _plain_one_line(text):
                payload = f"[System.Text.Encoding]::UTF8.GetBytes({powershell_quote(text)})"
            else:
                encoded = base64.b64encode(body).decode("ascii")
                payload = f"[System.Convert]::FromBase64String('{encoded}')"
            prefix_lines = [
                "$bodyFile = New-TemporaryFile",
                f"[System.IO.File]::WriteAllBytes($bodyFile.FullName, {payload})",
            ]
            body_args.append('--data-binary "@$($bodyFile.FullName)"')
            suffix_lines = ["Remove-Item $bodyFile.FullName"]
        else:
            body_args.append(f"--data-raw {bash_quote(text)}")
        if not has_content_type:
            # curl would add "application/x-www-form-urlencoded" on its own; the
            # capture had no Content-Type, so ask curl to send none.
            header_args.append("-H 'Content-Type:'")
            notes.append("The request had no Content-Type header; curl is told not to invent one.")

    # --- assemble ------------------------------------------------------------
    continuation = " `" if powershell else " \\"
    program = "curl.exe" if powershell else "curl"
    parts = [*method_args, *header_args, *body_args, quote_(url)]
    lines = [program] + ["  " + part for part in parts]
    body_text = (continuation + "\n").join(lines)
    comments = [_comment(note) for note in notes]
    export.command = "\n".join([*comments, *prefix_lines, body_text, *suffix_lines])
    return export
