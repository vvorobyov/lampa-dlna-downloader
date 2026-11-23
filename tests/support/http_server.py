"""A local static file server with switchable faults, for download tests."""

from __future__ import annotations

import re
import socket
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

_CONTENT_TYPES = {
    ".m3u8": "application/vnd.apple.mpegurl",
    ".ts": "video/mp2t",
    ".mp4": "video/mp4",
    ".mkv": "video/x-matroska",
    ".html": "text/html; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}
_CHUNK = 16 * 1024
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


class _DropConnection(Exception):
    """Raised to abort a response mid-body."""


class FaultyServer:
    """Serves files under `root` on 127.0.0.1 with Range support and injectable faults.

    Keys of `status_for`, `drop_after` and `hits` are URL paths such as "/index.m3u8".
    - `status_for[path] = code`: answer with that status instead of the file.
    - `drop_after[path] = n`: close the socket after n body bytes, once per path; responses of
      n bytes or fewer pass through untouched and do not use the drop up.
    - `hang_after[path] = n`: after n body bytes, send nothing more until the server stops, on
      every response longer than n bytes (a stuck server; short probes still get answered).
    - `rate_bps`: throttle every response body to roughly this many bytes per second.
    """

    def __init__(self, root: Path, port: int = 0, host: str = "127.0.0.1") -> None:
        """`port=0` picks a free port; a fixed one lets a test start the server "late".

        `host="0.0.0.0"` also makes it reachable by the machine's own host name.
        """
        self.root = Path(root).resolve()
        self.status_for: dict[str, int] = {}
        self.drop_after: dict[str, int] = {}
        self.hang_after: dict[str, int] = {}
        self.rate_bps: int | None = None
        self.hits: Counter[str] = Counter()
        self._lock = threading.Lock()
        self._stopping = threading.Event()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.base_url = ""
        self._port = port
        self._host = host

    def __enter__(self) -> FaultyServer:
        self._server = ThreadingHTTPServer((self._host, self._port), self._handler_class())
        self._server.daemon_threads = True
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stopping.set()
        assert self._server is not None and self._thread is not None
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def _take_drop(self, path: str, length: int) -> int | None:
        """Use up the drop for `path` only on a response long enough to be cut by it.

        Otherwise a short probe (such as a one-byte ranged GET) would spend the drop.
        """
        with self._lock:
            drop = self.drop_after.get(path)
            if drop is None or length <= drop:
                return None
            return self.drop_after.pop(path)

    def _count(self, path: str) -> None:
        with self._lock:
            self.hits[path] += 1

    def _handler_class(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_HEAD(self) -> None:
                self._serve(send_body=False)

            def do_GET(self) -> None:
                self._serve(send_body=True)

            def _serve(self, send_body: bool) -> None:
                path = unquote(urlsplit(self.path).path)
                server._count(path)
                status = server.status_for.get(path)
                if status is not None:
                    self._send_empty(status)
                    return
                file = (server.root / path.lstrip("/")).resolve()
                if not file.is_relative_to(server.root) or not file.is_file():
                    self._send_empty(404)
                    return
                size = file.stat().st_size
                start, end = 0, size - 1
                code = 200
                range_header = self.headers.get("Range")
                if range_header:
                    match = _RANGE_RE.match(range_header.strip())
                    if match and (match.group(1) or match.group(2)):
                        first, last = match.groups()
                        if first:
                            start = int(first)
                            end = min(int(last), size - 1) if last else size - 1
                        else:
                            start = max(size - int(last), 0)
                        if start >= size or start > end:
                            self.send_response(416)
                            self.send_header("Content-Range", f"bytes */{size}")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                        code = 206
                length = end - start + 1
                self.send_response(code)
                self.send_header("Content-Type", _CONTENT_TYPES.get(file.suffix, "application/octet-stream"))
                self.send_header("Content-Length", str(length))
                self.send_header("Accept-Ranges", "bytes")
                if code == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                if not send_body:
                    return
                drop = server._take_drop(path, length)
                hang = server.hang_after.get(path)
                if hang is not None and length <= hang:
                    hang = None
                try:
                    self._send_body(file, start, length, drop, hang)
                except _DropConnection:
                    self.close_connection = True
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                except (BrokenPipeError, ConnectionResetError):
                    self.close_connection = True

            def _send_body(self, file: Path, start: int, length: int, drop: int | None,
                           hang: int | None = None) -> None:
                sent = 0
                with file.open("rb") as fh:
                    fh.seek(start)
                    while sent < length:
                        if server._stopping.is_set():
                            raise _DropConnection
                        if hang is not None and sent >= hang:
                            self.wfile.flush()
                            server._stopping.wait()
                            raise _DropConnection
                        chunk = fh.read(min(_CHUNK, length - sent))
                        if not chunk:
                            break
                        if drop is not None and sent + len(chunk) >= drop:
                            self.wfile.write(chunk[: max(drop - sent, 0)])
                            self.wfile.flush()
                            raise _DropConnection
                        self.wfile.write(chunk)
                        sent += len(chunk)
                        rate = server.rate_bps
                        if rate:
                            time.sleep(len(chunk) / rate)

            def _send_empty(self, status: int) -> None:
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

        return Handler
