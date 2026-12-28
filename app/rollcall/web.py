"""Answers the page. HTTP over one Unix socket, no network port at all.

From the network the page can be reached only through TOS, after signing in. TOS
checks the session and passes the request on. This part only checks that a
session is present, that the security token matches, and that changes come from
our own page. It cannot tell whether a session is real. Other apps installed on
the same NAS could therefore talk to the socket directly.
"""

import hmac
import json
import logging
import os
import re
import socketserver
import stat
import sys
import threading
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

from . import APP_ID, VERSION
from .engine import Refused

log = logging.getLogger("web")

MAX_BODY = 64 * 1024
MAX_GUESTS = 128
PREFIX = re.compile(r"^(?:/v2/proxy)?/%s(?=/|$)" % re.escape(APP_ID))


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    block_on_close = False
    request_queue_size = 128

    def __init__(self, path, engine):
        self.engine = engine
        self.places = threading.BoundedSemaphore(MAX_GUESTS)
        self.path = path
        _clear_old_socket(path)
        super().__init__(path, Handler)
        os.chmod(path, 0o660)

    def process_request(self, request, client_address):
        if not self.places.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.places.release()

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if not isinstance(error, (ConnectionError, TimeoutError)):
            log.error("a request failed: %s", type(error).__name__)

    def close(self):
        self.server_close()
        try:
            os.unlink(self.path)
        except OSError:
            pass


def _clear_old_socket(path):
    """Remove the socket of an earlier run, but nothing else."""
    try:
        if stat.S_ISSOCK(os.lstat(path).st_mode):
            os.unlink(path)
    except FileNotFoundError:
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "NASRollCall/" + VERSION
    sys_version = ""
    timeout = 30

    def do_GET(self):
        self._answer(READ)

    def do_POST(self):
        self._answer(CHANGE)

    def do_OPTIONS(self):
        # Requests from other sites are not wanted, so nothing is allowed here.
        self._send(204, None)

    def _answer(self, table):
        answer = self._decide(table)
        if answer:
            self._send(*answer)

    def _decide(self, table):
        """(status, content), or None when the answer is already given."""
        try:
            split = urlsplit(self.path)
            route = PREFIX.sub("", split.path).rstrip("/") or "/"
            if table is READ and route in ("/", "/health"):
                return 200, {"ok": True, "app": APP_ID, "version": VERSION}
            body = self._body() if table is CHANGE else {}
            if body is None:
                return None
            if not self._signed_in(table is CHANGE):
                return 401, {"ok": False, "error": "signed_out"}
            action = table.get(route)
            if action is None:
                return 404, {"ok": False, "error": "unknown"}
            query = {k: v[0] for k, v in parse_qs(split.query).items()}
            return 200, {"ok": True, "data": action(self.server.engine, query, body)}
        except Refused as error:
            return 409, {"ok": False, "error": str(error)}
        except (KeyError, TypeError, ValueError):
            return 400, {"ok": False, "error": "bad_request"}
        except (ConnectionError, TimeoutError):
            raise
        except OSError as error:
            log.error("could not save or read: %s", error.strerror or "disk error")
            return 500, {"ok": False, "error": "disk"}

    def _body(self):
        """The JSON object that came with the request, or None after an error."""
        length = self.headers.get("Content-Length", "0")
        if not length.isdigit() or int(length) > MAX_BODY or self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            self._send(413, {"ok": False, "error": "too_big"})
            return None
        raw = self.rfile.read(int(length))
        body = json.loads(raw.decode("utf-8")) if raw else {}
        if not isinstance(body, dict):
            raise ValueError("not an object")
        return body

    def _signed_in(self, change):
        cookies = SimpleCookie()
        try:
            for part in self.headers.get("Cookie", "").split(";"):
                name, _, value = part.strip().partition("=")
                if name in ("TMSESSNAME", "X-Csrf-Token"):
                    cookies[name] = value
        except CookieError:
            return False
        if "TMSESSNAME" not in cookies or not cookies["TMSESSNAME"].value:
            return False
        header = self.headers.get("X-Csrf-Token", "")
        if "X-Csrf-Token" in cookies:
            cookie = cookies["X-Csrf-Token"].value
            if not header or not hmac.compare_digest(header.encode(), cookie.encode()):
                return False
        # Another site cannot add this header without asking first, and
        # do_OPTIONS never says yes.
        return not change or self.headers.get("X-Roll-Call") == "1"

    def _send(self, status, content):
        data = b"" if content is None else json.dumps(content).encode("ascii")
        self.send_response(status)
        if content is not None:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        if status != 204:
            self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    # The peer of a Unix socket has no address, and requests are not logged.
    def address_string(self):
        return "socket"

    def log_message(self, *args):
        pass


def _text(body, name, limit):
    value = body.get(name, "")
    if not isinstance(value, str):
        raise TypeError(name)
    return " ".join(value.split())[:limit]


def _flag(body, name):
    if not isinstance(body[name], bool):
        raise TypeError(name)
    return body[name]


READ = {
    "/api/state": lambda e, q, b: e.view(),
    "/api/list": lambda e, q, b: e.read_list(q["id"]),
    "/api/compare": lambda e, q, b: e.compare_lists(q["first"], q["second"]),
    "/api/past": lambda e, q, b: e.past_call(q["id"]),
    "/api/export": lambda e, q, b: e.export(),
}

CHANGE = {
    "/api/save": lambda e, q, b: e.save_now(_text(b, "note", 120)),
    "/api/check": lambda e, q, b: e.check_now(),
    "/api/before": lambda e, q, b: e.choose_before(_text(b, "id", 32)),
    "/api/aside": lambda e, q, b: e.set_aside(b["key"], _flag(b, "on")),
    "/api/tick": lambda e, q, b: e.tick(_text(b, "item", 40), _flag(b, "on")),
    "/api/close": lambda e, q, b: e.close_call(),
    "/api/delete": lambda e, q, b: e.delete_list(_text(b, "id", 32)),
    "/api/delete-all": lambda e, q, b: e.delete_all(),
    "/api/settings": lambda e, q, b: e.change_settings(b),
}


def make_socket_folder(path, patience=60, pause=1.0, wait=None):
    """Make sure the folder for the socket exists.

    On TOS /var/api is a link to a folder in memory that is empty after each
    start. Usually TOS makes it again. If it does not in time, the app does. It
    makes this one folder only, and never changes one that is already there.
    """
    folder = os.path.dirname(path)
    wait = wait or threading.Event().wait
    for _ in range(int(patience / pause)):
        if os.path.isdir(folder):
            return
        if wait(pause):
            break
    real = folder
    if os.path.islink(folder):
        real = os.path.join(os.path.dirname(folder), os.readlink(folder))
    try:
        os.mkdir(real)
        os.chmod(real, 0o1777)
    except FileExistsError:
        if os.path.islink(real) or not os.path.isdir(real):
            raise
