"""A tiny local server for trying HookLens relay. Standard library only.

    python tools/relay_receiver.py            # listens on http://127.0.0.1:9000

It prints every request it receives (method, path, headers, body) and answers:

    /ok or anything else   -> 200
    /status/<code>         -> that status code, e.g. /status/500
    /slow                  -> waits 15 seconds (to see a timeout)
    /redirect              -> 302 to /ok

Headers are printed IN FULL, including Authorization, so you can see exactly what
HookLens forwarded. This is a testing tool: do not expose it to a network.
"""

import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9000


class Receiver(BaseHTTPRequestHandler):
    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        print(f"\n--- {self.command} {self.path}", flush=True)
        for name, value in self.headers.items():
            print(f"{name}: {value}")
        print(f"[body, {len(body)} bytes] {body[:500]!r}", flush=True)

        if self.path.startswith("/slow"):
            time.sleep(15)
        status = 200
        if self.path.startswith("/status/"):
            try:
                status = int(self.path.split("/")[2].split("?")[0])
            except (IndexError, ValueError):
                status = 400
        elif self.path.startswith("/redirect"):
            status = 302

        reply = f'{{"received": {len(body)}, "status": {status}}}'.encode()
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "/ok")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(reply)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_HEAD = _handle

    def log_message(self, format, *args):  # silence the default one-line log
        pass


if __name__ == "__main__":
    print(f"Relay receiver listening on http://127.0.0.1:{PORT}  (Ctrl+C to stop)", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Receiver).serve_forever()
