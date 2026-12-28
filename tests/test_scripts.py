"""Runs the real install scripts in a play NAS: a folder with invented system commands."""

import io
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest

import context  # noqa: F401
from build import build

APP = "nas-roll-call"
STUBS = {
    "systemctl": 'echo "$@" >> "$PLAY/calls"; [ -z "$SYSTEMCTL_FAILS" ]',
    "id": '[ -e "$PLAY/account" ]',
    "getent": '[ -z "$NO_GROUP" ] && echo "allusers:x:100:"',
    "chown": 'echo "chown $*" >> "$PLAY/rights"',
    "chgrp": 'echo "chgrp $*" >> "$PLAY/rights"',
}
PLACES = re.compile(r"(?<![\w}/@$])/(?=(?:usr|etc|var|Volume\[0-9\]\*)/)")


def members(package):
    """The parts of a .deb, by name."""
    found, at = {}, 8
    while at < len(package):
        head = package[at:at + 60]
        size = int(head[48:58])
        found[head[:16].strip().decode()] = package[at + 60:at + 60 + size]
        at += 60 + size + size % 2
    return found


class Play(unittest.TestCase):
    linked = True      # TOS puts apps on a volume and a link into /usr/local

    def setUp(self):
        self.play = os.path.realpath(tempfile.mkdtemp(prefix="nrc-"))
        self.addCleanup(shutil.rmtree, self.play)
        self.root = os.path.join(self.play, "root")
        for name in ("usr/local", "usr/www", "usr/lib/systemd/system", "etc/systemd/system/multi-user.target.wants",
                     "var", "tmp", "Volume1/@apps", "Volume2/@apps/other", "bin"):
            os.makedirs(os.path.join(self.root, name))
        os.symlink(os.path.join(self.root, "tmp/api"), self.at("var/api"))
        for name, text in STUBS.items():
            path = os.path.join(self.play, name)
            with open(path, "w") as out:
                out.write("#!/bin/bash\n%s\n" % text)
            os.chmod(path, 0o755)
        self.parts = members(build("x86_64"))
        self.data = self.tar("data.tar.xz")
        self.scripts = {}
        for name in ("postinst", "prerm", "postrm"):
            text = self.tar("control.tar.xz").extractfile("./" + name).read().decode()
            self.scripts[name] = PLACES.sub(self.root + "/", text)
            self.assertNotIn(self.root, text)
            hidden = self.scripts[name].replace(self.root, "ROOT")
            loose = re.search(r"(?m)^[^#\n]*(?<!ROOT)/(usr|etc|var|Volume)", hidden)
            self.assertIsNone(loose, "a path that would touch this computer")
        if self.linked:
            os.makedirs(self.at("Volume1/@apps/" + APP))
            os.symlink(self.at("Volume1/@apps/" + APP), self.at("usr/local/" + APP))
        self.account(True)

    # helpers

    def at(self, path):
        return os.path.join(self.root, path)

    def app(self, path=""):
        return self.at("usr/local/%s/%s" % (APP, path))

    def tar(self, name):
        return tarfile.open(fileobj=io.BytesIO(self.parts[name]))

    def account(self, there):
        path = os.path.join(self.play, "account")
        if there:
            open(path, "w").close()
        elif os.path.exists(path):
            os.unlink(path)

    def run_script(self, name, *words, **more):
        env = {"PATH": self.play + ":/usr/bin:/bin", "PLAY": self.play, **more}
        done = subprocess.run(["/bin/bash", "-c", self.scripts[name], name, *words], env=env, cwd=self.play,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stderr

    def note(self, name):
        path = os.path.join(self.play, name)
        if not os.path.exists(path):
            return []
        with open(path) as handle:
            lines = handle.read().splitlines()
        os.unlink(path)
        return lines

    def files(self):
        return [m.name[2:] for m in self.data.getmembers() if m.isfile()]

    def unpack(self):
        for name in self.files():
            target = self.at(name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as out:
                out.write(self.data.extractfile("./" + name).read())

    def install(self, before="", **more):
        self.unpack()
        return self.run_script("postinst", "configure", before, **more)

    def remove(self, word="remove"):
        """What dpkg does: files, then empty folders, and for a link the link itself."""
        self.run_script("prerm", word)
        for name in self.files():
            os.unlink(self.at(name))
        for place, _, _ in sorted(os.walk(self.app()), reverse=True):
            if os.path.realpath(place) != os.path.realpath(self.app()):
                try:
                    os.rmdir(place)
                except OSError:
                    pass
        if os.path.islink(self.app().rstrip("/")):
            os.unlink(self.app().rstrip("/"))
        else:
            try:
                os.rmdir(self.app())
            except OSError:
                pass
        self.run_script("postrm", word)

    def left(self):
        """Everything on the play NAS that still carries the name of the app."""
        return sorted(os.path.relpath(os.path.join(place, name), self.root)
                      for place, folders, files in os.walk(self.root)
                      for name in folders + files if APP in os.path.join(place, name)
                      and "usr/share/doc" not in place + "/" + name)

    # stories

    def test_new(self):
        self.assertEqual(self.install(), "")
        self.assertEqual(self.note("calls"), [
            "daemon-reload", "enable nas-roll-call.service",
            "reset-failed nas-roll-call.service", "restart nas-roll-call.service"])
        unit = self.at("etc/systemd/system/nas-roll-call.service")
        self.assertTrue(os.path.isfile(unit) and not os.path.islink(unit))
        self.assertEqual(sorted(os.listdir(self.app("webui"))), ["app.js", "index.html", "strings.js", "styles.css"])
        self.assertFalse(os.path.exists(self.app("webui.new")))
        self.assertEqual(os.stat(self.app("data")).st_mode & 0o7777, 0o700)
        self.assertEqual(self.note("rights"), ["chown nas-roll-call " + self.app("data")])
        self.assertEqual(os.stat(self.at("tmp/api")).st_mode & 0o7777, 0o1777)

    def test_folder_for_sockets(self):
        os.mkdir(self.at("tmp/api"), 0o755)
        os.chmod(self.at("tmp/api"), 0o755)
        self.assertEqual(self.install(), "")
        self.assertEqual(os.stat(self.at("tmp/api")).st_mode & 0o7777, 0o755, "not ours to change")
        os.rmdir(self.at("tmp/api"))
        os.unlink(self.at("var/api"))
        os.symlink(self.at("tmp/deep/er"), self.at("var/api"))
        self.assertIn("the service will try again", self.install())
        self.assertFalse(os.path.exists(self.at("tmp/deep")))
        os.unlink(self.at("var/api"))
        os.symlink("../tmp/other", self.at("var/api"))
        self.assertEqual(self.install(), "")
        self.assertTrue(os.path.isdir(self.at("tmp/other")))
        os.unlink(self.at("var/api"))
        self.assertEqual(self.install(), "")
        self.assertTrue(os.path.isdir(self.at("var/api")))

    def test_lists_of_an_older_account_number(self):
        self.install()
        os.makedirs(self.app("data/store/rolls"))
        os.symlink(self.at("Volume2"), self.app("data/store-77"))
        self.note("rights")
        self.run_script("postinst", "configure", "1.0.0")
        self.assertEqual(self.note("rights"), [
            "chown nas-roll-call " + self.app("data"), "chown -R -P -h nas-roll-call " + self.app("data/store")])
        self.assertFalse(os.path.lexists(self.app("data/store-77")))
        self.assertTrue(os.path.isdir(self.at("Volume2/@apps/other")))

    def test_a_broken_page_leaves_the_old_version_running(self):
        for before, last in (("1.0.0", ["start nas-roll-call.service"]), ("", [])):
            self.install()
            self.note("calls")
            with open(self.app("webui.bz2"), "w") as out:
                out.write("no archive")
            env = {"PATH": self.play + ":/usr/bin:/bin", "PLAY": self.play}
            done = subprocess.run(["/bin/bash", "-c", self.scripts["postinst"], "postinst", "configure", before],
                                  env=env, stderr=subprocess.PIPE)
            self.assertEqual((done.returncode, self.note("calls")), (1, last))
            self.assertTrue(os.path.exists(self.app("webui/index.html")))

    def test_new_before_the_account_exists(self):
        self.account(False)
        self.assertIn("press Enable", self.install())
        self.assertEqual(self.note("calls"), ["daemon-reload", "enable nas-roll-call.service"])
        self.assertEqual(os.stat(self.app("data")).st_mode & 0o7777, 0o1770)
        self.assertEqual(self.note("rights"), ["chgrp allusers " + self.app("data")])

    def test_a_short_path(self):
        # The App Center may start the scripts with hardly any folders in PATH.
        os.symlink("/usr/bin", self.at("usr/bin"))
        self.unpack()
        self.run_script("postinst", "configure", "", PATH=self.play)
        self.assertTrue(os.path.isfile(self.app("webui/index.html")))
        self.assertTrue(os.path.isfile(self.at("etc/systemd/system/%s.service" % APP)))
        self.run_script("prerm", "remove", PATH=self.play)
        self.run_script("postrm", "remove", PATH=self.play)
        self.assertFalse(os.path.exists(self.at("etc/systemd/system/%s.service" % APP)))
        self.assertFalse(os.path.exists(self.app("webui")))

    def test_systemctl_that_always_fails(self):
        self.install(SYSTEMCTL_FAILS="1")
        self.assertTrue(os.path.exists(self.app("webui/index.html")))

    def test_update_keeps_the_lists_and_starts_again(self):
        self.install()
        with open(self.app("data/keep.json"), "w") as out:
            out.write("mine")
        with open(self.app("webui/old.js"), "w") as out:
            out.write("old")
        self.note("calls")
        self.run_script("prerm", "upgrade", "1.0.1")
        self.assertEqual(self.note("calls"), ["stop nas-roll-call.service"])
        self.unpack()
        self.run_script("postrm", "upgrade", "1.0.1")
        self.run_script("postinst", "configure", "1.0.0")
        self.assertEqual(self.note("calls")[-1], "restart nas-roll-call.service")
        self.assertTrue(os.path.exists(self.app("data/keep.json")))
        self.assertFalse(os.path.exists(self.app("webui/old.js")))

    def test_remove_leaves_nothing_and_touches_nobody_else(self):
        self.install()
        os.makedirs(self.app("data/store/rolls"))
        for name in ("data/store/state.json", "data/store/rolls/1.json", "install_data.json", "ROUTER"):
            with open(self.app(name), "w") as out:
                out.write("x")
        with open(self.at("tmp/api/nas-roll-call.sock"), "w") as out:
            out.write("x")
        with open(self.at("tmp/api/other.sock"), "w") as out:
            out.write("x")
        os.symlink("/nowhere", self.at("usr/www/nas-roll-call"))
        self.note("calls")
        self.remove()
        self.assertEqual(self.note("calls")[:2], ["stop nas-roll-call.service", "disable nas-roll-call.service"])
        self.assertEqual(self.left(), [])
        self.assertTrue(os.path.exists(self.at("tmp/api/other.sock")))
        self.assertTrue(os.path.isdir(self.at("Volume2/@apps/other")))
        self.run_script("postrm", "purge")

    def test_remove_keeps_a_file_the_owner_put_there(self):
        self.install()
        with open(self.app("my notes.txt"), "w") as out:
            out.write("mine")
        where = os.path.realpath(self.app("my notes.txt"))
        self.remove()
        self.assertTrue(os.path.exists(where))

    def test_remove_twice_and_install_again(self):
        self.install()
        self.remove()
        self.run_script("postrm", "remove")
        self.install()
        self.assertTrue(os.path.exists(self.app("webui/index.html")))

    def test_data_that_is_a_link_is_refused(self):
        self.unpack()
        os.symlink("/etc", self.app("data"))
        env = {"PATH": self.play + ":/usr/bin:/bin", "PLAY": self.play}
        done = subprocess.run(["/bin/bash", "-c", self.scripts["postinst"], "postinst", "configure"],
                              env=env, stderr=subprocess.PIPE)
        self.assertEqual(done.returncode, 1)

    def test_other_calls_of_dpkg_do_nothing(self):
        self.install()
        self.note("calls")
        unit = "nas-roll-call.service"
        for word, calls in (("abort-upgrade", ["is-enabled --quiet " + unit, "start " + unit]),
                            ("abort-remove", ["enable " + unit, "start " + unit]),
                            ("abort-deconfigure", ["enable " + unit, "start " + unit]), ("triggered", [])):
            self.run_script("postinst", word)
            self.assertEqual(self.note("calls"), calls, word)
        self.run_script("postinst", "abort-upgrade", SYSTEMCTL_FAILS="1")
        self.assertEqual(self.note("calls"), ["is-enabled --quiet " + unit], "it was switched off")
        for word in ("upgrade", "failed-upgrade", "abort-install", "disappear"):
            self.run_script("postrm", word)
        self.assertTrue(os.path.exists(self.app("webui/index.html")))


class PlayWithoutLink(Play):
    linked = False


if __name__ == "__main__":
    unittest.main()
