"""The door: who gets in, what is refused, and that nothing leaks."""

import http.client
import json
import os
import shutil
import socket
import stat
import tempfile
import threading
import unittest

import context  # noqa: F401
from fake_nas import FakeHost, after_update, everyday
from rollcall.engine import Engine
from rollcall.store import Store
from rollcall.web import Server, make_socket_folder

GOOD = {"Cookie": "other=1; TMSESSNAME=abc; X-Csrf-Token=t0ken", "X-Csrf-Token": "t0ken", "X-Roll-Call": "1"}


class Door(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="nrc-")
        self.addCleanup(shutil.rmtree, self.folder)
        host = FakeHost(everyday())
        self.engine = Engine(host, Store(os.path.join(self.folder, "store")))
        self.engine.look()
        self.path = os.path.join(self.folder, "s.sock")
        self.server = Server(self.path, self.engine)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(self.stop)
        self.host = host

    def stop(self):
        self.server.shutdown()
        self.server.close()

    def ask(self, method, path, body=None, headers=GOOD):
        link = http.client.HTTPConnection("x")
        link.sock = socket.socket(socket.AF_UNIX)
        link.sock.settimeout(5)
        link.sock.connect(self.path)
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
        link.request(method, path, data, headers)
        answer = link.getresponse()
        text = answer.read().decode("utf-8")
        link.close()
        return answer.status, json.loads(text) if text else None

    def test_all_three_spellings_of_the_address(self):
        for start in ("", "/nas-roll-call", "/v2/proxy/nas-roll-call"):
            status, answer = self.ask("GET", start + "/api/state")
            self.assertEqual((status, answer["ok"]), (200, True), start)
        self.assertEqual(self.ask("GET", "/nas-roll-call-x/api/state")[0], 404)

    def test_health_needs_no_session_and_tells_nothing(self):
        status, answer = self.ask("GET", "/health", headers={})
        self.assertEqual((status, sorted(answer)), (200, ["app", "ok", "version"]))

    def test_who_is_turned_away(self):
        cases = {
            "no cookie": {},
            "empty session": {"Cookie": "TMSESSNAME="},
            "token missing": {"Cookie": GOOD["Cookie"]},
            "token wrong": {"Cookie": GOOD["Cookie"], "X-Csrf-Token": "other"},
        }
        for name, headers in cases.items():
            self.assertEqual(self.ask("GET", "/api/state", headers=headers)[0], 401, name)
        no_mark = {k: v for k, v in GOOD.items() if k != "X-Roll-Call"}
        self.assertEqual(self.ask("GET", "/api/state", headers=no_mark)[0], 200)
        self.assertEqual(self.ask("POST", "/api/delete-all", {}, no_mark)[0], 401)
        self.assertEqual(len(self.engine.view()["lists"]), 1)

    def test_changes_only_with_post(self):
        self.assertEqual(self.ask("GET", "/api/delete-all")[0], 404)
        self.assertEqual(self.ask("POST", "/api/state", {})[0], 404)
        self.assertEqual(self.ask("OPTIONS", "/api/save")[0], 204)

    def test_bad_requests(self):
        for body in (b"{", b"[1]", b"\xff\xfe", b"null"):
            self.assertEqual(self.ask("POST", "/api/save", body)[0], 400, body)
        self.assertEqual(self.ask("POST", "/api/save", {"note": 5})[0], 400)
        self.assertEqual(self.ask("POST", "/api/tick", {"item": "drives"})[0], 400)
        self.assertEqual(self.ask("POST", "/api/save", b"", {**GOOD, "Content-Length": "70000"})[0], 413)
        self.assertEqual(self.ask("GET", "/api/list")[0], 400)

    def test_paths_cannot_leave_the_folder(self):
        for name in ("../state", "..%2f..%2fstate", "/etc/passwd", "1798000000-000%00", ""):
            status, answer = self.ask("GET", "/api/list?id=" + name)
            self.assertIn(status, (400, 409), name)
            self.assertFalse(answer["ok"])
        for name in ("../state", "../../x"):
            self.assertEqual(self.ask("POST", "/api/delete", {"id": name})[0], 409)
        self.assertTrue(os.path.exists(os.path.join(self.folder, "store", "rolls")))

    def test_a_whole_day(self):
        status, answer = self.ask("POST", "/api/save", {"note": "  before\n the update " + "x" * 300})
        self.assertEqual(status, 200)
        lists = self.ask("GET", "/api/state")[1]["data"]["lists"]
        self.assertTrue(lists[0]["note"].startswith("before the update x"))
        self.assertEqual(len(lists[0]["note"]), 120)
        first, second = lists[1]["id"], lists[0]["id"]
        self.assertEqual(self.ask("GET", "/api/list?id=" + first)[0], 200)
        self.assertEqual(self.ask("GET", "/api/compare?first=%s&second=%s" % (first, second))[1]["data"]["changes"], [])
        self.host.nas = after_update(self.host.nas)
        self.engine.look()
        self.assertEqual(self.ask("POST", "/api/check", {})[0], 200)
        self.assertEqual(self.ask("POST", "/api/aside", {"key": "services:docker.service:stopped", "on": True})[0], 200)
        self.assertEqual(self.ask("POST", "/api/tick", {"item": "drives", "on": True})[0], 200)
        self.assertEqual(self.ask("POST", "/api/save", {"note": ""})[0], 409)
        self.assertEqual(self.ask("POST", "/api/close", {})[0], 200)
        past = self.ask("GET", "/api/state")[1]["data"]["past"]
        self.assertEqual(self.ask("GET", "/api/past?id=%s" % past[0]["id"])[0], 200)
        self.assertEqual(self.ask("POST", "/api/settings", {"wait": 20})[0], 200)
        self.assertEqual(self.ask("GET", "/api/export")[0], 200)
        self.assertEqual(self.ask("POST", "/api/delete-all", {})[0], 200)
        self.assertEqual(self.ask("GET", "/api/state")[1]["data"]["lists"], [])

    def test_disk_trouble_is_said(self):
        def full(*_):
            raise OSError(28, "No space left on device")
        self.engine.store._write = full
        with self.assertLogs("web", "ERROR") as seen:
            self.assertEqual(self.ask("POST", "/api/save", {"note": "secret words"})[0], 500)
        self.assertNotIn("secret", "".join(seen.output))

    def test_socket_rights_and_left_over_socket(self):
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o660)
        self.stop()
        self.server = Server(self.path, self.engine)      # nothing listens any more
        self.server.server_close()                        # the file stays, as after a crash
        self.server = Server(self.path, self.engine)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.assertEqual(self.ask("GET", "/health", headers={})[0], 200)

    def test_an_ordinary_file_in_the_way_is_not_deleted(self):
        path = os.path.join(self.folder, "file")
        with open(path, "w") as out:
            out.write("mine")
        with self.assertRaises(OSError):
            Server(path, self.engine)
        with open(path) as back:
            self.assertEqual(back.read(), "mine")

    def test_folder_behind_a_dangling_link(self):
        os.mkdir(os.path.join(self.folder, "gone"))
        os.symlink("gone/api", os.path.join(self.folder, "api"))
        make_socket_folder(os.path.join(self.folder, "api", "x.sock"), patience=0.02, pause=0.01)
        real = os.path.join(self.folder, "gone", "api")
        self.assertEqual(stat.S_IMODE(os.stat(real).st_mode), 0o1777)
        os.chmod(real, 0o755)
        make_socket_folder(os.path.join(self.folder, "api", "x.sock"), patience=0.02, pause=0.01)
        self.assertEqual(stat.S_IMODE(os.stat(real).st_mode), 0o755, "a folder that is there stays as it is")

    def test_folder_that_cannot_be_made_or_is_a_file(self):
        for goal in ("nowhere/at/all", "file"):
            place = tempfile.mkdtemp(dir=self.folder)
            open(os.path.join(place, "file"), "w").close()
            os.symlink(goal, os.path.join(place, "api"))
            with self.assertRaises(OSError):
                make_socket_folder(os.path.join(place, "api", "x.sock"), patience=0.02, pause=0.01)
            self.assertEqual(sorted(os.listdir(place)), ["api", "file"], "nothing else is made")

    def test_thirty_guests_at_once(self):
        seen = []
        guests = [threading.Thread(target=lambda: seen.append(self.ask("GET", "/api/state")[0])) for _ in range(30)]
        for guest in guests:
            guest.start()
        for guest in guests:
            guest.join()
        self.assertEqual(seen, [200] * 30)


if __name__ == "__main__":
    unittest.main()
