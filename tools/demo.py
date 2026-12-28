#!/usr/bin/env python3
"""Shows the page on your own computer, with a make-believe NAS behind it.

    python3 tools/demo.py [--scene update|quiet|waiting|clean] [--port 8790]

The real service code answers over a real Unix socket. A small front door plays
the part of TOS: it serves the page at /nas-roll-call/ and passes
/v2/proxy/nas-roll-call/ on, with an invented session. It listens on this
computer only. This file is not part of the package.
"""

import argparse
import http.client
import http.server
import os
import shutil
import socket
import sys
import tempfile
import threading

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "app")]

from build import page_files  # noqa: E402
from fake_nas import FakeHost, after_update, everyday  # noqa: E402
from rollcall.engine import Engine  # noqa: E402
from rollcall.store import Store  # noqa: E402
from rollcall.web import Server  # noqa: E402

SESSION = "TMSESSNAME=demo-session; X-Csrf-Token=demo-token"


def play(scene, folder):
    """Let some days pass on the make-believe NAS, up to the wanted scene."""
    host = FakeHost(everyday())
    engine = Engine(host, Store(folder))
    engine.look()
    host.pass_time(5 * 86400)
    host.nas["versions"]["emby"] = "4.9.6.1"
    host.nas["apps"]["memos"] = "Volume1"
    for _ in range(3):
        engine.look()
        host.pass_time(600)
    host.pass_time(3 * 86400)
    engine.save_now("before the update")
    if scene == "quiet":
        engine.look()
        return host, engine
    host.pass_time(3600)
    if scene == "clean":
        host.nas.update(version="7.0.1720", boot="boot-2", uptime=2400)
    else:
        host.nas = after_update(host.nas)
        host.nas["apps"]["memos"] = "Volume1"
        if scene == "update":
            host.nas["uptime"] = 700
            host.nas["services"]["mariadb"][0] = "dead"
            del host.nas["ports"][3306]
            engine.look()
            host.nas["services"]["mariadb"][0] = "running"
            host.nas["ports"][3306] = [1903, 0]
            host.pass_time(1300)
    engine.look()
    return host, engine


class Door(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    pages, socket_path, signed_in = {}, "", True

    def do_GET(self):
        self._serve()

    def do_POST(self):
        self._serve()

    def _serve(self):
        path = self.path.split("?")[0]
        if path.startswith("/v2/proxy/nas-roll-call/"):
            return self._pass_on()
        if path == "/":
            return self._reply(302, b"", "text/plain", [("Location", "/nas-roll-call/")])
        name = path[len("/nas-roll-call/"):] or "index.html"
        if not path.startswith("/nas-roll-call/") or name not in self.pages:
            return self._reply(404, b"not here", "text/plain")
        kind = {"html": "text/html", "js": "text/javascript", "css": "text/css"}[name.rsplit(".", 1)[1]]
        cookies = [("Set-Cookie", part.strip() + "; Path=/") for part in SESSION.split(";")]
        return self._reply(200, self.pages[name], kind + "; charset=utf-8", cookies)

    def _pass_on(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        inner = http.client.HTTPConnection("tos")
        inner.sock = socket.socket(socket.AF_UNIX)
        inner.sock.connect(self.socket_path)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection")}
        inner.request(self.command, self.path, body or None, headers)
        answer = inner.getresponse()
        self._reply(answer.status, answer.read(), answer.getheader("Content-Type") or "text/plain")
        inner.close()

    def _reply(self, status, data, kind, more=()):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for name, value in more:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def start(scene, port):
    folder = tempfile.mkdtemp(prefix="nrc-")
    _, engine = play(scene, os.path.join(folder, "store"))
    path = os.path.join(folder, "s.sock")
    server = Server(path, engine)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Door.pages, Door.socket_path = page_files(), path
    door = http.server.ThreadingHTTPServer(("127.0.0.1", port), Door)
    return folder, server, door


def main():
    options = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    options.add_argument("--scene", choices=("update", "quiet", "waiting", "clean"), default="update")
    options.add_argument("--port", type=int, default=8790)
    chosen = options.parse_args()
    folder, server, door = start(chosen.scene, chosen.port)
    print("http://127.0.0.1:%d/nas-roll-call/  (Ctrl+C ends it)" % door.server_address[1], flush=True)
    try:
        door.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
        shutil.rmtree(folder)


if __name__ == "__main__":
    main()
