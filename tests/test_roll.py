"""Does the app read the NAS correctly, and does it admit what it cannot read?"""

import copy
import errno
import io
import json
import os
import tempfile
import unittest
import unittest.mock

import context  # noqa: F401
from fake_nas import FakeHost, everyday
from rollcall.host import Host
from rollcall.roll import AREAS, WINDOW, careful, face, fill_gaps, read_containers, read_raid, take_roll


def look(nas=None):
    return take_roll(FakeHost(nas or everyday()), "auto")


class Reading(unittest.TestCase):
    def test_everything_on_an_ordinary_day(self):
        roll = look()
        self.assertEqual([a for a in AREAS if roll["areas"][a]["status"] != "ok"], [])
        areas = roll["areas"]
        self.assertEqual(roll["system"]["tos_version"], "7.0.1536")
        self.assertEqual(sorted(areas["volumes"]["items"]), ["Volume1", "Volume2"])
        self.assertFalse(areas["volumes"]["items"]["Volume1"]["readonly"], "the sandbox view must not count")
        self.assertEqual(areas["raid"]["items"], {"md0": {"level": "raid5", "state": "active", "want": 4, "have": 4}})
        self.assertIn("Volume1/Photos", areas["folders"]["items"])
        self.assertNotIn("Volume1/@apps", areas["folders"]["items"])
        self.assertEqual(areas["apps"]["items"]["emby"], {"volume": "Volume1", "version": "4.9.5.0"})
        self.assertEqual(len(areas["containers"]["items"]), 5)
        self.assertEqual(areas["network"]["items"], {"192.168.1.20": {"card": "eth0"}})
        self.assertEqual(areas["network"]["gateway"], "192.168.1.1")
        self.assertEqual(areas["ssh"]["items"]["ssh"], {"on": True, "port": 9222})

    def test_this_app_never_lists_itself(self):
        areas = look()["areas"]
        self.assertNotIn("nas-roll-call", areas["apps"]["items"])
        self.assertNotIn("nas-roll-call.service", areas["services"]["items"])

    def test_services_know_their_app_and_passing_ones_are_left_out(self):
        items = look()["areas"]["services"]["items"]
        self.assertEqual(items["docker.service"]["app"], "DockerEngine")
        self.assertEqual(items["jellyfin.service"], {"state": "running", "app": "jellyfin", "uid": 1902, "begun": "4"})
        self.assertNotIn("systemd-timedated.service", items)
        self.assertNotIn("app", items["cron.service"])
        self.assertEqual(items["emby.service"]["uid"], 1901, "a start script has no main process")
        self.assertNotIn("tos-old.service", items)

    def test_services_that_rest_are_known_and_secrets_are_not_kept(self):
        nas = everyday()
        nas["services"]["emby"][0] = "dead"
        nas["services"]["jellyfin"][0] = "off"
        nas["commands"]["tailscaled"] = "/bin/env X=/usr/local/bin/x /Volume1/@apps/tailscale/bin/tailscaled --key=hunter2"
        roll = look(nas)
        services = roll["areas"]["services"]
        self.assertEqual(services["items"]["emby.service"]["state"], "off")
        self.assertEqual(services["resting"], ["jellyfin.service", "tos-old.service"])
        self.assertEqual(services["items"]["tailscaled.service"]["app"], "tailscale")
        self.assertNotIn("hunter2", json.dumps(roll))
        self.assertNotIn("secret", json.dumps(roll))

    def test_ports_know_their_service_and_skip_inner_and_random_ones(self):
        items = look()["areas"]["ports"]["items"]
        self.assertEqual(items["8096"], {"uid": 1902, "service": "jellyfin.service"})
        self.assertNotIn("631", items)
        self.assertNotIn("41233", items)

    def test_real_ipv6_lines(self):
        host = FakeHost()
        table = {
            "/proc/net/tcp": "head\n",
            "/proc/net/tcp6": "head\n"
            "   0: 00000000000000000000000000000000:1F90 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1 1\n"
            "   1: 00000000000000000000000001000000:0277 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 2 1\n"
            "   2: 0000000000000000FFFF00000100007F:0278 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 3 1\n",
        }
        plain = host.read_text
        host.read_text = lambda path: table.get(path) or plain(path)
        self.assertEqual(list(take_roll(host, "auto")["areas"]["ports"]["items"]), ["8080"])

    def test_real_mdstat(self):
        class Text:
            def read_text(self, _):
                return (
                    "Personalities : [raid1] [raid6] [raid5] [raid4]\n"
                    "md0 : active raid5 sdd4[3] sdc4[2] sda4[0]\n"
                    "      11706562560 blocks super 1.2 level 5, 64k chunk, algorithm 2 [4/3] [U_UU]\n"
                    "      [=>...................]  recovery =  5.6% (218M/3902M) finish=300.0min speed=1K/sec\n"
                    "      bitmap: 0/30 pages [0KB], 65536KB chunk\n\n"
                    "md8 : active raid1 sda3[0] sdb3[1]\n"
                    "      1998848 blocks super 1.2 [72/4] [UUUU____]\n\n"
                    "unused devices: <none>\n")
        self.assertEqual(read_raid(Text(), {})["items"],
                         {"md0": {"level": "raid5", "state": "active", "want": 4, "have": 3, "work": "recovery"}})

    def test_containers_are_found_in_the_other_known_places(self):
        nas = everyday()
        nas["docker_place"] = "/sys/fs/cgroup/docker"
        self.assertEqual(look(nas)["areas"]["containers"]["items"].keys().__len__(), 5)
        nas["docker_place"] = "/somewhere/else"
        self.assertEqual(look(nas)["areas"]["containers"]["why"], "maybe_none")

    def test_older_control_groups_without_a_container(self):
        """There Docker makes its folder only when the first container starts."""
        nas = everyday()
        nas["docker_place"], nas["broken"]["/sys/fs/cgroup/system.slice"] = "/somewhere/else", "not_there"
        self.assertEqual(look(nas)["areas"]["containers"]["why"], "maybe_none")
        nas["broken"]["/sys/fs/cgroup/system.slice"] = "not_allowed"
        self.assertEqual(look(nas)["areas"]["containers"]["why"], "not_allowed")

    def test_docker_switched_off_is_not_the_same_as_no_docker(self):
        for state in ("off", "gone", "dead"):
            nas = everyday()
            nas["services"]["docker"][0] = state
            containers = look(nas)["areas"]["containers"]
            self.assertEqual((containers["status"], containers.get("engine_running")), ("ok", False), state)

    def test_no_docker_is_not_an_error(self):
        nas = everyday()
        del nas["services"]["docker"], nas["apps"]["DockerEngine"]
        self.assertEqual(look(nas)["areas"]["containers"]["status"], "absent")
        nothing = {"status": "ok", "items": {}}
        self.assertEqual(read_containers(None, {"services": nothing, "apps": nothing})["status"], "absent")


class NotReadable(unittest.TestCase):
    """Each source fails in turn. The area must say so and never look empty."""

    CASES = {
        "/proc/self/mountinfo": "volumes",
        "/proc/mdstat": "raid",
        "/usr/local": "apps",
        "systemctl show": "services",
        "/proc/net/tcp": None,
        "/proc/net/route": "network",
        "/proc/net/fib_trie": "network",
        "tos fileservice": "sharing",
        "tos ssh": "ssh",
        "tos firewall": "firewall",
    }

    def test_each_source(self):
        for source, area in self.CASES.items():
            for why in ("not_allowed", "too_slow", "failed", "not_there"):
                nas = everyday()
                nas["broken"][source] = why
                roll = look(nas)
                if area:
                    with self.subTest(source=source, why=why):
                        self.assertEqual(roll["areas"][area]["status"], "unreadable")
                        self.assertEqual(roll["areas"][area]["why"], why)
                        self.assertEqual(roll["areas"][area]["items"], {})

    def test_whole_tos_command_missing(self):
        nas = everyday()
        nas["broken"]["tos"] = "not_there"
        roll = look(nas)
        self.assertIsNone(roll["system"]["tos_version"])
        self.assertEqual(roll["areas"]["volumes"]["status"], "ok")
        self.assertEqual(roll["areas"]["ssh"]["status"], "unreadable")

    def test_empty_answers_are_not_believed(self):
        nas = everyday()
        nas["apps"], nas["ports"], nas["services"], nas["volumes"] = {}, {}, {}, {}
        roll = look(nas)
        for area in ("apps", "ports", "services", "volumes"):
            self.assertEqual(roll["areas"][area]["status"], "unreadable", area)

    def test_nonsense_is_not_understood(self):
        host = FakeHost()
        plain = host.run
        host.run = lambda argv, timeout=10: "<html>" if argv[0] == "tos" else plain(argv)
        roll = take_roll(host, "auto")
        self.assertEqual(roll["areas"]["sharing"]["why"], "not_understood")
        self.assertIsNone(roll["system"]["tos_version"])

    def test_one_closed_volume(self):
        nas = everyday()
        nas["broken"]["/Volume2"] = "not_allowed"
        folders = look(nas)["areas"]["folders"]
        self.assertEqual(folders["status"], "ok")
        self.assertEqual(folders["closed"], {"Volume2": "not_allowed"})
        nas["broken"]["/Volume1"] = "not_allowed"
        self.assertEqual(look(nas)["areas"]["folders"]["status"], "unreadable")


class RealFolders(unittest.TestCase):
    def test_names_that_are_no_text(self):
        # Not every disk allows such names, so the answer of the system is played.
        class Entry:
            name = os.fsdecode(b"caf\xe9")

            def is_dir(self, follow_symlinks=True):
                return True

        class Scan(list):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False
        with unittest.mock.patch("os.scandir", lambda _path: Scan([Entry()])):
            found = Host("/tmp").folders("/Volume1")
        self.assertEqual(found, ["caf\\xe9"])
        json.dumps(found).encode("ascii")

    def test_small_files_are_read_in_pieces(self):
        # Linux refuses /proc/sys to a program that asks for 4 MB or more at once.
        text, asked = b"0123456789" * 30000, []

        class Kernel(io.BytesIO):
            def read(self, size=-1):
                asked.append(size)
                if size < 0 or size >= 4 * 1024 * 1024:
                    raise OSError(errno.ENOMEM, "Cannot allocate memory")
                return super().read(size)
        with unittest.mock.patch("builtins.open", lambda *_, **__: Kernel(text)):
            self.assertEqual(Host("/tmp").read_text("/proc/sys/kernel/random/boot_id"), text.decode())
        self.assertLessEqual(max(asked), 1024 * 1024)

    def test_ordinary_names_and_links(self):
        with tempfile.TemporaryDirectory(prefix="nrc-") as folder:
            os.mkdir(os.path.join(folder, "照片"))
            os.symlink("/", os.path.join(folder, "link"))
            self.assertEqual(Host(folder).folders(folder), ["照片"])


class Careful(unittest.TestCase):
    """How the next automatic list is made from the last one and the latest looks."""

    def setUp(self):
        self.last = look()

    def after(self, *changes):
        """The list after looks at a NAS changed in these ways, one look each."""
        looks = []
        for change in changes:
            nas = everyday()
            if change:
                change(nas)
            looks.append(look(nas))
        return careful(self.last, looks)["areas"]

    def test_what_is_new_needs_two_looks(self):
        def more(nas):
            nas["services"]["blink"] = ["running", 0, None]
            nas["ports"][5000] = [0, 0]
        once, twice = self.after(None, more), self.after(None, more, more)
        self.assertNotIn("blink.service", once["services"]["items"])
        self.assertNotIn("5000", once["ports"]["items"])
        self.assertIn("blink.service", twice["services"]["items"])
        self.assertIn("5000", twice["ports"]["items"])

    def test_what_is_missing_stays_for_the_whole_window_in_every_area(self):
        def bad(nas):
            nas["services"]["emby"][0] = nas["services"]["docker"][0] = "dead"
            nas["containers"] = []
            nas["ports"] = {80: [0, 0]}
            nas["apps"] = {"nas-roll-call": "Volume1", "emby": "Volume1"}
            nas["folders"]["Volume2"] = ["@apps"]
            nas["sharing"]["smb"][1] = nas["ssh"][0] = nas["firewall"] = False
            nas["addresses"]["eth0"][0] = "192.168.1.99"
            nas["gateway"] = None
            nas["raid"]["md0"][2] = 3
            nas["volumes"]["Volume1"]["ro"] = True
        for number in range(1, WINDOW):
            careful_list = self.after(*[bad] * number)
            careful_list["services"]["resting"] = self.last["areas"]["services"]["resting"]
            for area in AREAS:
                kept = careful_list[area]
                for name, item in self.last["areas"][area]["items"].items():
                    self.assertEqual({k: v for k, v in kept["items"][name].items() if k not in ("free", "uid")},
                                     {k: v for k, v in item.items() if k not in ("free", "uid")},
                                     (number, area, name))
            self.assertEqual(careful_list["network"]["gateway"], "192.168.1.1")
        nas = everyday()
        bad(nas)
        self.assertEqual(face(careful(self.last, [look(nas)] * WINDOW)), face(careful(look(nas), [look(nas)] * 2)))

    def test_one_good_look_in_the_window_keeps_it(self):
        def bad(nas):
            nas["services"]["emby"][0] = "dead"
        good_in_between = [bad] * (WINDOW - 2) + [None, bad]
        self.assertEqual(self.after(*good_in_between)["services"]["items"]["emby.service"]["state"], "running")
        self.assertEqual(self.after(*[bad] * WINDOW)["services"]["items"]["emby.service"]["state"], "off")

    def test_what_cannot_be_seen_is_kept_forever(self):
        def dark(nas):
            nas["broken"].update({"systemctl show": "failed", "tos": "too_slow", "/Volume2": "not_allowed",
                                  "/proc/net/tcp": "failed", "/proc/net/tcp6": "failed"})
        areas = self.after(*[dark] * (WINDOW * 3))
        for area in ("services", "ports", "containers", "sharing", "ssh", "firewall"):
            self.assertEqual(sorted(areas[area]["items"]), sorted(self.last["areas"][area]["items"]), area)
        self.assertIn("Volume2/Films", areas["folders"]["items"])
        self.assertEqual(areas["folders"]["closed"], {})

    def test_containers_are_counted(self):
        def fewer(nas):
            nas["containers"] = ["c1", "c2"]

        def replaced(nas):
            nas["containers"] = ["c1", "c2", "c3", "d4", "d5"]

        def none(nas):
            nas["containers"] = []
        self.assertEqual(len(self.after(*[fewer] * 3)["containers"]["items"]), 5)
        self.assertEqual(len(self.after(*[fewer] * WINDOW)["containers"]["items"]), 2)
        self.assertEqual(sorted(self.after(replaced, replaced)["containers"]["items"])[-1][:2], "d5")
        self.assertEqual(self.after(*[none] * 3)["containers"]["status"], "ok")
        self.assertEqual(self.after(*[none] * WINDOW)["containers"].get("why"), "maybe_none")

    def test_one_slow_volume_in_a_single_look(self):
        nas = everyday()
        nas["broken"].update({"/Volume2": "too_slow", "space:/Volume2": "too_slow"})
        nas["volumes"]["Volume2"]["ro"] = True
        filled = fill_gaps(look(nas), self.last)["areas"]
        self.assertEqual(filled["folders"], self.last["areas"]["folders"])
        was = self.last["areas"]["volumes"]["items"]["Volume2"]
        self.assertEqual(filled["volumes"]["items"]["Volume2"], dict(was, readonly=True))

    def test_owners_of_ports_and_services_are_kept(self):
        def dark(nas):
            nas["broken"].update({"systemctl show": "too_slow", "/usr/local": "too_slow"})
        nas = everyday()
        dark(nas)
        for areas in (fill_gaps(look(nas), self.last)["areas"], self.after(*[dark] * (WINDOW * 2))):
            for area in ("services", "ports"):
                self.assertEqual(areas[area]["items"], self.last["areas"][area]["items"])

    def test_the_looks_and_the_last_list_stay_as_they_were(self):
        nas = everyday()
        nas["services"]["emby"][0] = "dead"
        looks = [look(nas) for _ in range(WINDOW)]
        before = json.dumps([self.last, looks], sort_keys=True)
        careful(self.last, looks)
        self.assertEqual(json.dumps([self.last, looks], sort_keys=True), before)

    def test_free_space_alone_is_no_change(self):
        nas = everyday()
        one = look(nas)
        nas = copy.deepcopy(nas)
        nas["volumes"]["Volume1"]["free"] -= 10 ** 9
        self.assertEqual(face(one), face(look(nas)))
        nas["ssh"][1] = 22
        self.assertNotEqual(face(one), face(look(nas)))


if __name__ == "__main__":
    unittest.main()
