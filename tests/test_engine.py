"""Days in the life of the app: quiet times, restarts, updates, power cuts."""

import json
import os
import shutil
import tempfile
import time
import unittest
import unittest.mock

import context  # noqa: F401
from fake_nas import FakeHost, after_update, everyday
from rollcall.engine import LOOK_EVERY, Engine, Refused
from rollcall.roll import take_roll
from rollcall.store import Store, choose_folder, foreign_folder

MINUTE, HOUR, DAY = 60, 3600, 86400


class Life(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="nrc-")
        self.addCleanup(shutil.rmtree, self.folder)
        self.host = FakeHost(everyday())
        self.engine = Engine(self.host, Store(self.folder))

    # helpers

    def go_on(self, seconds):
        """Let time pass the way the clockwork does it."""
        end = self.host.mono + seconds
        while self.host.mono < end:
            step = min(self.engine.pause(), end - self.host.mono)
            self.host.pass_time(step)
            self.engine.look()

    def restart(self, change=None, uptime=60, boot=None):
        """The NAS restarts: the app starts again with what is on disk."""
        self.host.nas["boot"] = boot or self.host.nas["boot"] + "+"
        self.host.nas["uptime"] = uptime
        self.host.mono = 50.0
        self.host.wall += 180
        if change:
            change(self.host.nas)
        self.engine = Engine(self.host, Store(self.folder))
        self.engine.look()

    def missing(self):
        call = self.engine.view()["call"]
        return [c["key"] for c in call["result"]["changes"] if c["level"] != "note" and "under" not in c]

    def lists(self):
        return [(line["reason"], line["note"]) for line in self.engine.view()["lists"]]

    # quiet times

    def test_the_first_look_saves_a_list_and_quiet_days_save_nothing(self):
        self.engine.look()
        self.assertEqual(self.lists(), [("first", "")])
        before = {n: os.stat(os.path.join(self.folder, n)).st_mtime_ns for n in os.listdir(self.folder)}
        self.go_on(2 * DAY)
        self.assertEqual(self.lists(), [("first", "")])
        after = {n: os.stat(os.path.join(self.folder, n)).st_mtime_ns for n in os.listdir(self.folder)}
        self.assertEqual(before, after, "nothing may be written on a quiet day")

    def test_a_lasting_change_is_saved_a_short_one_is_not(self):
        self.engine.look()
        self.go_on(HOUR)
        self.host.nas["services"]["blink"] = ["running", 0, None]
        self.engine.look()
        del self.host.nas["services"]["blink"]
        self.go_on(HOUR)
        self.assertEqual(len(self.lists()), 1)
        self.host.nas["services"]["emby"][0] = "dead"
        self.go_on(HOUR - LOOK_EVERY)
        self.assertEqual(len(self.lists()), 1, "missing for less than an hour")
        self.go_on(2 * LOOK_EVERY)
        self.assertEqual([r for r, _ in self.lists()], ["auto", "first"])

    def test_something_new_is_on_the_list_after_two_looks(self):
        self.engine.look()
        self.host.nas["services"]["fresh"] = ["running", 0, None]
        self.go_on(3 * LOOK_EVERY)
        self.assertEqual([r for r, _ in self.lists()], ["auto", "first"])
        self.assertIn("fresh.service", self.engine.read_list(self.engine.view()["lists"][0]["id"])
                      ["areas"]["services"]["items"])

    def test_an_update_that_stops_everything_first_cannot_spoil_the_list(self):
        for minutes in (10, 30, 50):
            self.setUp()
            self.engine.look()
            self.go_on(DAY)
            everything = everyday()

            def stop_all(nas):
                for name in ("docker", "emby", "jellyfin", "mariadb", "tailscaled"):
                    nas["services"][name][0] = "dead"
                nas["containers"] = []
                for port in (8096, 8920, 3306, 8080, 9000, 7878):
                    nas["ports"].pop(port, None)
            stop_all(self.host.nas)
            self.host.nas["services"]["updater"] = ["running", 0, None]
            self.go_on(minutes * MINUTE)

            def back_except_emby(nas):
                nas.update({k: everything[k] for k in ("services", "ports", "containers")}, version="7.0.1720")
                nas["services"]["emby"][0] = "dead"
                del nas["ports"][8920]
            self.restart(back_except_emby)
            self.go_on(HOUR)
            self.assertEqual(self.missing(), ["services:emby.service:stopped"], minutes)

    def test_impatient_looks_do_not_shorten_the_hour(self):
        self.engine.look()
        self.go_on(DAY)
        self.host.nas["services"]["emby"][0] = "dead"
        for _ in range(30):
            self.host.pass_time(5)
            self.engine.look()
            self.engine.check_now()
        self.assertEqual(len(self.lists()), 1)

    def test_restless_services_cannot_fill_the_disk(self):
        self.engine.look()
        for turn in range(200):
            self.host.nas["services"]["blink"] = ["running" if turn % 5 < 3 else "dead", 0, None]
            self.host.pass_time(LOOK_EVERY)
            self.engine.look()
        self.assertLessEqual(len(self.lists()), 200 * LOOK_EVERY // HOUR + 2)

    def test_old_lists_are_forgotten(self):
        self.engine.look()
        self.engine.change_settings({"days": 30})
        for number in range(80):
            self.host.pass_time(DAY)
            self.engine.save_now("day %d" % number)
        self.assertLessEqual(len(self.lists()), 31)
        self.assertEqual(self.lists()[0], ("manual", "day 79"))

    def test_lists_saved_by_hand_stay_when_there_are_too_many(self):
        self.engine.look()
        mine = self.engine.save_now("before my update")
        for number in range(70):
            self.host.nas["services"]["job%d" % number] = ["running", 0, None]
            self.go_on(HOUR + 3 * LOOK_EVERY)
        ids = [line["id"] for line in self.engine.view()["lists"]]
        self.assertLessEqual(len(ids), 60)
        self.assertIn(mine, ids)

    def test_containers_that_start_right_after_all_fine_are_on_the_list(self):
        self.host.nas["services"]["docker"][0] = "dead"
        self.host.nas["containers"] = []
        self.engine.look()
        self.restart()
        self.go_on(HOUR)
        self.engine.close_call()
        self.host.nas["services"]["docker"][0] = "running"
        self.host.nas["containers"] = ["c1", "c2", "c3", "c4", "c5"]
        self.go_on(30 * MINUTE)
        self.restart(lambda nas: nas.update(containers=["c1", "c2"]))
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["containers:docker:fewer"])

    def test_an_app_that_fails_all_the_time_does_not_wake_the_disks(self):
        self.engine.look()
        self.restart()
        self.go_on(HOUR)
        with unittest.mock.patch.object(self.engine.store, "save_state", wraps=self.engine.store.save_state) as saved:
            for number in range(144):
                self.host.nas["services"]["emby"][0] = "dead" if number % 2 else "running"
                self.go_on(LOOK_EVERY)
                self.assertFalse(self.engine.view()["trouble"])
        self.assertLessEqual(saved.call_count, 25)
        self.assertGreater(saved.call_count, 5)

    def test_news_that_wait_are_written_at_the_end(self):
        self.engine.look()
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.go_on(11 * MINUTE)
        self.host.nas["services"]["emby"][0] = "running"
        self.engine.look()
        self.engine.stop()
        self.engine = Engine(self.host, Store(self.folder))
        self.engine.look()
        self.assertEqual(self.back(), [("services", "emby.service")])

    def test_quiet_months_leave_only_the_newest_list(self):
        self.engine.look()
        self.engine.change_settings({"days": 30})
        for number in range(5):
            self.host.pass_time(HOUR)
            self.engine.save_now("%d" % number)
        broken = [os.path.join(self.folder, "state.json.broken"), os.path.join(self.folder, "rolls", "x.json.broken")]
        for path in broken:
            with open(path, "w") as out:
                out.write("{")
            os.utime(path, (self.host.wall, self.host.wall))
        self.go_on(29 * DAY)
        self.assertEqual((len(self.lists()), [os.path.exists(p) for p in broken]), (6, [True, True]))
        self.go_on(3 * DAY)
        self.assertEqual((self.lists(), [os.path.exists(p) for p in broken]), ([("manual", "4")], [False, False]))

    # restarts

    def test_nothing_is_said_before_the_nas_has_settled(self):
        self.engine.look()
        self.go_on(HOUR)
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        call = self.engine.view()["call"]
        self.assertEqual((call["stage"], call["result"], call["restarts"], call["updated"]), ("waiting", None, 1, False))
        self.assertAlmostEqual(call["next_in"], 9 * MINUTE, delta=2)
        self.go_on(9 * MINUTE + 5)
        self.assertEqual(self.engine.view()["call"]["stage"], "first")
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])
        self.go_on(20 * MINUTE)
        self.assertEqual(self.engine.view()["call"]["stage"], "done")

    def test_slow_starters_move_to_the_back_list(self):
        self.engine.look()
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.go_on(10 * MINUTE)
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])
        self.host.nas["services"]["emby"][0] = "running"
        self.go_on(10 * MINUTE)
        self.assertEqual(self.missing(), [])
        self.assertEqual([b["key"] for b in self.engine.view()["call"]["back"]], ["services:emby.service:stopped"])
        self.host.nas["services"]["emby"][0] = "dead"
        self.go_on(10 * MINUTE)
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])
        self.assertEqual(self.engine.view()["call"]["back"], [], "gone again")

    def test_an_area_that_went_dark_did_not_come_back(self):
        self.engine.look()
        self.restart(lambda nas: nas.__setitem__("ssh", [False, 9222]))
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["ssh:ssh:off"])
        self.host.nas["broken"]["tos ssh"] = "failed"
        self.go_on(HOUR)
        self.assertEqual(self.missing(), [])
        self.assertEqual(self.engine.view()["call"]["back"], [])

    def test_before_stays_fixed_over_several_restarts(self):
        self.engine.look()
        self.go_on(DAY)
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        first = self.engine.view()["call"]["before_id"]
        self.go_on(3 * DAY)
        for _ in range(3):
            self.restart()
            self.go_on(HOUR)
        call = self.engine.view()["call"]
        self.assertEqual((call["before_id"], call["restarts"]), (first, 4))
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])
        self.assertEqual(len(self.lists()), 1, "an open roll call saves no lists")

    def test_the_app_itself_was_started_much_later(self):
        self.engine.look()
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"), uptime=2 * DAY)
        self.assertEqual(self.engine.view()["call"]["stage"], "done")
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])

    def test_only_the_app_was_restarted(self):
        self.engine.look()
        self.engine = Engine(self.host, Store(self.folder))
        self.engine.look()
        self.assertIsNone(self.engine.view()["call"])

    def test_a_new_version_without_a_restart(self):
        self.engine.look()
        self.go_on(HOUR)
        self.host.nas["version"] = "7.0.1720"
        self.go_on(LOOK_EVERY)
        call = self.engine.view()["call"]
        self.assertEqual((call["restarts"], call["updated"], call["stage"]), (0, True, "waiting"))
        self.go_on(HOUR)
        self.assertEqual(self.engine.view()["call"]["stage"], "done")

    def test_a_silent_tos_command_is_no_new_version(self):
        self.engine.look()
        self.host.nas["broken"]["tos"] = "too_slow"
        self.go_on(HOUR)
        del self.host.nas["broken"]["tos"]
        self.go_on(HOUR)
        self.assertIsNone(self.engine.view()["call"])

    def test_no_boot_number_no_call(self):
        self.host.nas["broken"]["/proc/sys/kernel/random/boot_id"] = "not_allowed"
        self.engine.look()
        self.restart()
        self.assertIsNone(self.engine.view()["call"])
        self.assertTrue(self.engine.view()["blind"], "the page must say that restarts go unseen")
        del self.host.nas["broken"]["/proc/sys/kernel/random/boot_id"]
        self.engine.look()
        self.assertFalse(self.engine.view()["blind"])

    def test_a_list_saved_by_hand_shortly_before_wins(self):
        self.engine.look()
        self.go_on(DAY)
        wanted = self.engine.save_now("before the update")
        self.host.nas["services"]["emby"][0] = "dead"     # the owner stops an app by hand
        self.go_on(3 * HOUR)
        self.assertEqual([r for r, _ in self.lists()], ["auto", "manual", "first"])
        self.restart()
        self.assertEqual(self.engine.view()["call"]["before_id"], wanted)

    def before_note(self):
        """Reason and note of the list the open roll call compares with."""
        view = self.engine.view()
        return next((l["reason"], l["note"]) for l in view["lists"] if l["id"] == view["call"]["before_id"])

    def test_a_list_from_before_all_fine_is_never_used_again(self):
        self.engine.look()
        self.go_on(DAY)
        self.engine.save_now("before the update")
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.go_on(HOUR)
        self.engine.close_call()
        self.go_on(HOUR)
        self.restart()
        self.assertEqual(self.before_note()[0], "accepted")
        self.go_on(HOUR)
        self.assertEqual(self.missing(), [])

    def test_an_old_list_by_hand_does_not_win(self):
        self.engine.look()
        self.go_on(DAY)
        self.engine.save_now("old")
        self.go_on(HOUR)
        self.host.nas["services"]["fresh"] = ["running", 0, None]
        self.go_on(20 * DAY)
        self.restart()
        self.assertEqual(self.before_note()[0], "auto")

    def test_the_day_before_counts_from_the_restart_itself(self):
        self.engine.look()
        self.go_on(DAY)
        self.engine.save_now("before the update")
        self.host.nas["services"]["fresh"] = ["running", 0, None]
        self.go_on(3 * HOUR)
        self.assertEqual(self.lists()[0][0], "auto")
        self.host.wall += 30 * HOUR             # the app was started long after the NAS
        self.restart(uptime=30 * HOUR)
        self.assertEqual(self.before_note(), ("manual", "before the update"))

    def test_clock_that_was_ahead_for_a_while(self):
        self.engine.look()
        self.go_on(HOUR)
        self.host.wall += 5 * 365 * DAY
        self.engine.save_now("in the future")
        self.host.wall -= 5 * 365 * DAY
        self.host.pass_time(HOUR)
        self.engine.save_now("right again")
        self.assertEqual(self.lists()[0], ("manual", "right again"), "the newest is the one saved last")
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.assertEqual(self.before_note(), ("manual", "right again"))
        self.assertFalse(self.engine.view()["call"]["fresh"])
        self.go_on(HOUR)
        self.assertTrue(self.engine.view()["call"]["fresh"])

    def test_clock_that_jumps_back(self):
        self.engine.look()
        self.go_on(HOUR)
        self.host.wall -= 10 * 365 * DAY
        self.host.nas["services"]["emby"][0] = "dead"
        self.go_on(3 * HOUR)
        self.restart()
        self.go_on(HOUR)
        self.assertIsNotNone(self.engine.view()["call"]["result"])

    # back again

    def back(self):
        return [(b["area"], b["name"]) for b in self.engine.view()["call"]["back"]]

    def test_a_volume_that_cannot_be_asked_is_not_back(self):
        self.engine.look()

        def other(nas):
            nas["volumes"]["Volume2"]["fsid"] = 0xF9
        self.restart(other)
        self.go_on(HOUR)
        self.assertIn("volumes:Volume2:other_disk", self.missing())
        self.host.nas["broken"]["space:/Volume2"] = "too_slow"
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.back(), [])

    def test_a_folder_on_a_renamed_volume_that_went_dark_is_not_back(self):
        self.engine.look()

        def moved(nas):
            nas["volumes"]["Volume3"] = nas["volumes"].pop("Volume2")
            nas["folders"]["Volume3"] = nas["folders"].pop("Volume2")
            nas["folders"]["Volume3"].remove("Films")
            nas["apps"]["mariadb"] = "Volume3"
        self.restart(moved)
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["volumes:Volume2:renamed", "folders:Volume2/Films:gone"])
        self.host.nas["broken"]["/Volume3"] = "too_slow"
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.back(), [])

    def test_a_list_saved_by_hand_while_a_volume_is_slow(self):
        self.engine.look()
        self.go_on(HOUR)
        self.host.nas["broken"].update({"/Volume2": "too_slow", "space:/Volume2": "too_slow"})
        self.engine.save_now("before the update")
        self.host.nas["broken"].clear()

        def change(nas):
            nas["folders"]["Volume2"].remove("Films")
            nas["volumes"]["Volume2"]["fsid"] = 0xF9
        self.restart(change)
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["volumes:Volume2:other_disk"])
        self.assertIn("folders:Volume2/Films:gone",
                      [c["key"] for c in self.engine.view()["call"]["result"]["changes"]])

    def test_gone_and_then_read_only_is_not_back(self):
        self.engine.look()
        volume = self.host.nas["volumes"]["Volume2"]
        folders = self.host.nas["folders"]["Volume2"]

        def gone(nas):
            del nas["volumes"]["Volume2"], nas["folders"]["Volume2"]
        self.restart(gone)
        self.go_on(10 * MINUTE)
        self.assertIn("volumes:Volume2:gone", self.missing())
        self.host.nas["volumes"]["Volume2"] = dict(volume, ro=True)
        self.host.nas["folders"]["Volume2"] = ["@apps", "Films"]
        self.go_on(HOUR)
        self.assertNotIn(("volumes", "Volume2"), self.back())
        self.assertNotIn(("folders", "Volume2"), self.back(), "one of two folders is still gone")
        self.host.nas["volumes"]["Volume2"]["ro"] = False
        self.host.nas["folders"]["Volume2"] = folders
        self.go_on(HOUR)
        self.assertEqual(self.missing(), [])
        self.assertIn(("volumes", "Volume2"), self.back())

    def test_stopped_and_then_not_loaded_is_not_back(self):
        self.engine.look()

        def change(nas):
            nas["version"] = "7.0.1720"
            nas["services"]["avahi-daemon"][0] = "dead"
        self.restart(change)
        self.go_on(10 * MINUTE)
        self.assertEqual(self.missing(), ["services:avahi-daemon.service:stopped"])
        self.host.nas["services"]["avahi-daemon"][0] = "gone"
        self.go_on(HOUR)
        self.assertEqual((self.missing(), self.back()), ([], []))

    def test_an_app_that_came_back_with_a_new_version_is_back(self):
        self.engine.look()
        self.restart(lambda nas: nas["apps"].pop("jellyfin"))
        self.go_on(10 * MINUTE)
        self.assertIn("apps:jellyfin:gone", self.missing())
        self.host.nas["apps"]["jellyfin"] = "Volume1"
        self.host.nas["versions"]["jellyfin"] = "10.11.9"
        self.go_on(HOUR)
        self.assertEqual((self.missing(), self.back()), ([], [("apps", "jellyfin")]))

    def test_disk_groups_and_containers(self):
        self.engine.look()

        def change(nas):
            nas["raid"]["md0"][2] = 3
            nas["containers"] = []
        self.restart(change)
        self.go_on(10 * MINUTE)
        self.assertEqual(self.missing(), ["raid:md0:disk_missing", "containers:docker:none_seen"])
        del self.host.nas["raid"]["md0"]
        self.host.nas["containers"] = ["c1", "c2"]
        self.go_on(HOUR)
        self.assertEqual((self.missing(), self.back()), (["raid:md0:gone", "containers:docker:fewer"], []))
        self.host.nas["raid"]["md0"] = ["raid5", 4, 4]
        self.host.nas["containers"] = ["c1", "c2", "c3", "c4", "c5"]
        self.go_on(HOUR)
        self.assertEqual((self.missing(), sorted(self.back())), ([], [("containers", "docker"), ("raid", "md0")]))

    # the owner

    def test_all_fine_makes_the_new_normal(self):
        self.engine.look()
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.go_on(HOUR)
        self.engine.close_call()
        view = self.engine.view()
        self.assertIsNone(view["call"])
        self.assertEqual(view["past"][0]["open"], 1)
        self.assertEqual(self.lists()[0][0], "accepted")
        past = self.engine.past_call(view["past"][0]["id"])
        self.assertEqual(past["result"]["changes"][0]["key"], "services:emby.service:stopped")
        self.restart()
        self.go_on(HOUR)
        self.assertEqual(self.missing(), [])

    def install(self, name):
        self.host.nas["apps"][name] = "Volume1"
        self.host.nas["services"][name] = ["running", 1950, name]
        self.host.nas["folders"]["Volume1"].append(name)

    def test_nobody_presses_all_fine_and_a_newer_app_dies(self):
        for gone in (False, True):
            self.setUp()
            self.engine.look()
            self.restart()
            self.go_on(HOUR)
            self.assertTrue(self.engine.view()["call"]["all_there"])
            self.install("immich")
            self.go_on(3 * DAY)
            self.assertEqual([r for r, _ in self.lists()], ["auto", "first"])
            self.assertEqual(self.engine.view()["call"]["restarts"], 1, "the page still shows the old one")

            def march(nas):
                nas["version"] = "7.0.1720"
                if gone:
                    del nas["apps"]["immich"], nas["services"]["immich"]
                    nas["folders"]["Volume1"].remove("immich")
                else:
                    nas["services"]["immich"][0] = "dead"
            self.restart(march)
            self.go_on(HOUR)
            self.assertEqual(self.missing(), ["apps:immich:gone", "folders:Volume1/immich:gone"] if gone
                             else ["services:immich.service:stopped"])
            view = self.engine.view()
            self.assertEqual((view["call"]["restarts"], view["call"]["all_there"]), (1, False))
            past, = view["past"]
            self.assertEqual((past["open"], past["restarts"], past["updated"]), (0, 1, False))
            self.assertGreater(self.host.wall - past["closed_at"], DAY)
            self.assertEqual(self.engine.past_call(past["id"])["result"]["from_version"], "7.0.1536")

    def test_what_the_owner_removes_days_later_is_not_missed(self):
        self.engine.look()
        self.restart()
        self.go_on(DAY + HOUR)

        def remove(nas):
            del nas["apps"]["emby"], nas["services"]["emby"], nas["ports"][8920]
        remove(self.host.nas)
        self.go_on(2 * HOUR)
        call = self.engine.view()["call"]
        self.assertTrue(call["all_there"])
        self.assertEqual([r for r, _ in self.lists()], ["auto", "first"])
        self.engine.check_now()     # "Look again now" does not blame the restart either
        view = self.engine.view()
        self.assertEqual((self.missing(), view["call"]["all_there"], view["call"]["over"]), ([], True, True))
        self.install("immich")
        self.go_on(DAY)
        self.restart(self.dead("immich"))
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["services:immich.service:stopped"])

    def test_all_fine_on_a_roll_call_that_is_over_files_what_the_page_showed(self):
        self.engine.look()
        self.restart()
        self.go_on(2 * DAY)
        del self.host.nas["apps"]["emby"], self.host.nas["services"]["emby"]
        self.go_on(DAY)
        self.engine.close_call()
        past, = self.engine.view()["past"]
        self.assertEqual((past["open"], past["back"]), (0, 0))
        self.assertEqual(self.lists()[0][0], "accepted")

    def test_an_area_that_was_dark_for_days_is_still_compared(self):
        self.engine.look()
        self.restart(lambda nas: nas["broken"].__setitem__("systemctl show", "failed"))
        self.host.nas["services"]["emby"][0] = "dead"
        self.go_on(2 * DAY)
        self.assertEqual(self.missing(), [])
        del self.host.nas["broken"]["systemctl show"]
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])

    def test_a_late_failure_on_the_first_day_is_still_called(self):
        self.engine.look()
        self.restart()
        self.go_on(5 * HOUR)
        self.host.nas["services"]["emby"][0] = "failed"
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])
        self.go_on(3 * DAY)
        self.assertEqual(self.missing(), ["services:emby.service:stopped"], "open, so it stays")
        self.assertEqual(self.lists(), [("first", "")])

    def test_with_something_set_aside_the_list_from_before_stays(self):
        self.engine.look()
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.go_on(HOUR)
        self.engine.set_aside("services:emby.service:stopped", True)
        self.go_on(2 * DAY)
        self.assertEqual(self.lists(), [("first", "")])
        self.restart()
        self.go_on(HOUR)
        call = self.engine.view()["call"]
        self.assertEqual((call["restarts"], call["all_there"], call["aside"]), (2, False, ["services:emby.service:stopped"]))

    def test_a_restart_soon_after_everyone_is_here(self):
        self.engine.look()
        self.restart()
        self.go_on(40 * MINUTE)
        self.assertTrue(self.engine.view()["call"]["all_there"])
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        view = self.engine.view()
        self.assertEqual((len(view["past"]), view["call"]["stage"]), (1, "waiting"))
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])

    # services that start again and again

    def looping(self, *names):
        self.host.nas["loops"] = list(names)

    def test_a_service_that_starts_again_and_again_is_not_back(self):
        self.engine.look()
        self.go_on(HOUR)
        self.restart(lambda nas: nas.__setitem__("loops", ["jellyfin"]))
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["services:jellyfin.service:looping"])
        self.mark("services:jellyfin.service:looping")
        for state in ("running", "auto-restart", "running"):    # the owner presses "Look again now"
            self.host.nas["services"]["jellyfin"][0] = state
            self.host.pass_time(20)
            self.engine.check_now()
            self.assertEqual(self.engine.view()["call"]["aside"], ["services:jellyfin.service:looping"])
        self.looping()
        self.go_on(HOUR)
        call = self.engine.view()["call"]
        self.assertEqual(self.missing(), [])
        self.assertEqual([b["name"] for b in call["back"]], ["jellyfin.service"])

    def test_one_new_process_is_no_loop(self):
        self.engine.look()
        self.restart()
        self.go_on(HOUR)
        self.host.nas["begun"]["jellyfin"] = 9001       # an update of the app
        for number in range(1, 7):
            self.go_on(LOOK_EVERY)
            self.assertEqual(self.missing(), [])
            if number == 3:
                self.host.nas["begun"]["jellyfin"] = 9002

    def test_a_loop_in_quiet_times_does_not_wake_the_disks(self):
        self.engine.look()
        self.looping("jellyfin", "avahi-daemon")
        self.go_on(3 * DAY)
        self.assertEqual([r for r, _ in self.lists()], ["auto", "first"])
        roll = self.engine.read_list(self.engine.view()["lists"][0]["id"])
        services = roll["areas"]["services"]["items"]
        self.assertEqual(services["jellyfin.service"]["state"], "looping")
        self.assertEqual(services["avahi-daemon.service"]["state"], "running", "Linux starts it on demand")
        self.assertFalse([n for n, i in services.items() if "begun" in i], "kept in memory only")
        self.restart()
        self.go_on(HOUR)
        self.assertEqual(self.missing(), [], "it was like that before")

    # stories in which the list from before must be the right one

    @staticmethod
    def dead(*names):
        return lambda nas: [nas["services"][name].__setitem__(0, "dead") for name in names]

    def test_a_list_saved_by_hand_counts_only_for_the_next_restart(self):
        self.engine.look()
        self.go_on(DAY)
        self.engine.save_now("before the update")
        self.restart(lambda nas: nas.update(version="7.0.1720"))
        self.go_on(HOUR)
        self.install("immich")
        self.go_on(12 * HOUR)
        self.restart(self.dead("immich"))
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["services:immich.service:stopped"])

    def test_a_second_update_on_the_first_day_stops_all_apps_first(self):
        self.engine.look()
        self.restart()
        self.go_on(HOUR)
        self.install("immich")
        self.go_on(4 * HOUR)
        everyone = ("docker", "emby", "jellyfin", "mariadb", "tailscaled", "immich")
        self.dead(*everyone)(self.host.nas)
        self.go_on(20 * MINUTE)
        self.assertFalse(self.engine.view()["call"]["all_there"])

        def back(nas):
            for name in everyone[:-1]:
                nas["services"][name][0] = "running"
        self.restart(back)
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["services:immich.service:stopped"])

    def test_a_list_the_owner_chose_is_not_replaced_by_an_older_choice_of_the_app(self):
        self.engine.look()
        self.go_on(HOUR)
        old = self.engine.view()["lists"][0]["id"]
        self.dead("emby")(self.host.nas)
        self.go_on(DAY)
        self.restart()
        self.go_on(HOUR)
        self.assertEqual(self.missing(), [])
        self.engine.choose_before(old)
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])
        self.restart()
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])

    def test_marks_survive_a_newer_list_from_before(self):
        self.engine.look()
        self.restart()
        self.go_on(HOUR)
        self.install("immich")
        self.go_on(3 * HOUR)
        self.dead("emby")(self.host.nas)
        self.go_on(HOUR)
        self.mark("services:emby.service:stopped")
        self.restart(self.dead("immich"))
        self.go_on(HOUR)
        call = self.engine.view()["call"]
        self.assertEqual((call["aside"], call["restarts"]), (["services:emby.service:stopped"], 2))
        self.assertIn("services:immich.service:stopped", self.missing())

    def test_a_power_cut_right_after_the_last_one_came_back(self):
        self.engine.look()
        self.restart(self.dead("emby"))
        self.go_on(31 * MINUTE)
        self.host.nas["services"]["emby"][0] = "running"
        self.install("immich")
        self.go_on(35 * MINUTE)
        self.restart(self.dead("immich"))       # without a clean stop, the state on disk is old
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["services:immich.service:stopped"])

    def test_choosing_a_list_before_the_first_look_after_a_start(self):
        self.engine.look()
        self.restart()
        self.go_on(HOUR)
        self.engine = Engine(self.host, Store(self.folder))
        self.engine.choose_before(self.engine.view()["lists"][-1]["id"])
        self.assertFalse(self.engine.view()["call"]["all_there"])
        self.engine = Engine(self.host, Store(self.folder))
        self.engine.look()
        self.assertEqual((self.missing(), self.engine.view()["call"]["all_there"]), ([], True))
        self.engine.close_call()

    def test_an_area_that_stays_dark_hides_no_newer_app(self):
        self.engine.look()
        self.restart(lambda nas: nas["broken"].__setitem__("tos firewall", "failed"))
        self.go_on(2 * DAY)
        view = self.engine.view()["call"]
        self.assertEqual((view["all_there"], view["over"]), (True, False))
        self.install("immich")
        self.go_on(DAY)
        del self.host.nas["apps"]["emby"], self.host.nas["services"]["emby"]
        self.go_on(DAY)
        self.restart(self.dead("immich"))
        self.go_on(HOUR)
        self.assertEqual(sorted(self.missing()), ["apps:emby:gone", "services:immich.service:stopped"])

    def test_open_things_that_cannot_be_seen_are_not_settled(self):
        key = "services:emby.service:stopped"
        for aside in (False, True):
            self.setUp()
            self.engine.look()
            self.restart(self.dead("emby"))
            self.go_on(2 * HOUR)
            if aside:
                self.mark(key)
            self.host.nas["broken"]["systemctl show"] = "too_slow"
            for _ in range(4):
                self.go_on(LOOK_EVERY)
                call = self.engine.view()["call"]
                self.assertEqual((call["all_there"], call["dark"], self.missing()), (False, 1, []))
            self.assertEqual(self.lists(), [("first", "")])
            self.restart(lambda nas: nas["broken"].clear())
            self.go_on(HOUR)
            view = self.engine.view()
            self.assertEqual((view["past"], view["call"]["dark"]), ([], 0))
            self.assertEqual((self.missing(), view["call"]["aside"]), ([key], [key] if aside else []))

    def test_a_number_the_old_list_never_had_keeps_nothing_open(self):
        nas, away = self.host.nas, {}
        nas["broken"]["space:/Volume2"] = "too_slow"
        self.engine.look()
        nas["broken"].clear()

        def late(nas):
            away.update({part: nas[part].pop("Volume2") for part in ("volumes", "folders")})
        self.restart(late)
        self.go_on(15 * MINUTE)
        self.assertEqual(self.missing(), ["volumes:Volume2:gone"])
        for part, content in away.items():
            nas[part]["Volume2"] = content
        self.go_on(HOUR)
        call = self.engine.view()["call"]
        self.assertEqual((call["all_there"], call["dark"], self.missing()), (True, 0, []))

    def test_a_docker_without_containers_does_not_keep_a_roll_call_going(self):
        nas = self.host.nas
        docker, engine = nas["services"].pop("docker"), nas["apps"].pop("DockerEngine")
        nas["containers"] = []
        self.engine.look()
        self.restart()
        self.go_on(HOUR)
        nas["services"]["docker"], nas["apps"]["DockerEngine"] = docker, engine
        self.go_on(DAY + HOUR)
        self.assertTrue(self.engine.view()["call"]["over"])

    def test_what_hung_under_a_cause_that_is_back_counts_by_itself(self):
        self.engine.look()
        volume, folders = self.host.nas["volumes"]["Volume2"], self.host.nas["folders"]["Volume2"]

        def lose(nas):
            del nas["volumes"]["Volume2"], nas["folders"]["Volume2"]
        self.restart(lose)
        self.go_on(HOUR)
        self.assertEqual((self.missing(), self.engine.view()["call"]["dark"]), (["volumes:Volume2:gone"], 0))
        self.host.nas["volumes"]["Volume2"], self.host.nas["folders"]["Volume2"] = volume, folders
        self.host.nas["broken"]["/Volume2"] = "too_slow"
        self.go_on(HOUR)
        call = self.engine.view()["call"]
        self.assertEqual((self.missing(), call["all_there"], call["dark"]), ([], False, 1))
        self.host.nas["broken"].clear()
        self.go_on(LOOK_EVERY)
        call = self.engine.view()["call"]
        self.assertEqual((self.missing(), call["all_there"], call["dark"]), ([], True, 0))

    def test_a_list_the_owner_chose_survives_a_dark_look(self):
        self.engine.look()
        self.go_on(HOUR)
        old = self.engine.view()["lists"][0]["id"]
        self.dead("emby")(self.host.nas)
        self.go_on(DAY)
        self.restart()
        self.go_on(HOUR)
        self.engine.choose_before(old)
        self.host.nas["broken"]["systemctl show"] = "too_slow"
        self.go_on(LOOK_EVERY)
        self.restart(lambda nas: nas["broken"].clear())
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])

    def test_a_dark_volume_is_remembered_once(self):
        self.engine.look()
        self.restart(lambda nas: nas["volumes"]["Volume2"].__setitem__("ro", True))
        self.go_on(HOUR)
        self.host.nas["broken"]["space:/Volume2"] = "too_slow"
        self.go_on(DAY)
        self.assertEqual(self.missing(), ["volumes:Volume2:readonly"])
        self.assertLessEqual(len(self.engine.state["call"]["dark"]), 1)

    def test_a_restart_while_no_list_can_be_read(self):
        self.engine.look()
        self.restart()
        self.go_on(2 * DAY)
        self.install("immich")
        self.go_on(HOUR)
        plain = Store._read

        def sick(path):
            if "/rolls/" in path:
                raise OSError(5, "Input/output error")
            return plain(path)
        with unittest.mock.patch.object(Store, "_read", staticmethod(sick)), self.assertLogs("engine", "ERROR"):
            self.restart(self.dead("immich"))
            self.go_on(2 * HOUR)
            view = self.engine.view()
            self.assertTrue(view["trouble"])
            self.assertEqual((view["call"]["restarts"], view["call"]["fresh"], view["call"]["all_there"]), (2, False, False))
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.missing(), ["services:immich.service:stopped"])

    def test_what_looped_before_and_is_off_now_is_missed(self):
        for state in ("dead", "gone"):
            self.setUp()
            self.engine.look()
            self.looping("jellyfin")
            self.go_on(DAY)
            self.restart(lambda nas, state=state: nas["services"]["jellyfin"].__setitem__(0, state))
            self.go_on(HOUR)
            self.assertEqual(self.missing(), ["services:jellyfin.service:stopped"])

    def test_a_loop_hangs_under_its_lost_volume(self):
        def lose(nas):
            del nas["volumes"]["Volume2"], nas["folders"]["Volume2"], nas["ports"][3306]
            nas["services"]["mariadb"][0], nas["loops"] = "auto-restart", ["mariadb"]
        self.engine.look()
        self.restart(lose)
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["volumes:Volume2:gone"])

    def test_docker_in_a_loop_is_one_line_also_while_it_is_up(self):
        for left in ([], ["c1"]):
            self.setUp()
            self.engine.look()

            def loop(nas, left=left):
                nas["loops"], nas["containers"] = ["docker"], left
                for port in (7878, 8080, 9000):
                    del nas["ports"][port]
            self.restart(loop)
            self.go_on(HOUR)
            self.assertEqual(self.missing(), ["services:docker.service:looping"])

    def test_that_was_me_on_a_loop_outlives_a_restart(self):
        key = "services:jellyfin.service:looping"
        self.engine.look()
        self.restart(lambda nas: nas.__setitem__("loops", ["jellyfin"]))
        self.go_on(HOUR)
        self.mark(key)
        self.restart()
        for _ in range(4):
            self.go_on(10 * MINUTE)
            call = self.engine.view()["call"]
            self.assertEqual((call["aside"], call["back"]), ([key], []))
        self.restart(lambda nas: nas.__setitem__("loops", []))
        self.go_on(10 * MINUTE)
        call = self.engine.view()["call"]
        self.assertEqual((call["aside"], [b["name"] for b in call["back"]]), ([], ["jellyfin.service"]))

    def test_aside_ticks_and_another_before(self):
        self.engine.look()
        other = self.engine.save_now("x")
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.go_on(HOUR)
        self.engine.set_aside("services:emby.service:stopped", True)
        self.engine.tick("drives", True)
        self.engine = Engine(self.host, Store(self.folder))
        self.engine.look()
        call = self.engine.view()["call"]
        self.assertEqual((call["aside"], call["ticks"]), (["services:emby.service:stopped"], ["drives"]))
        with self.assertRaises(Refused):
            self.engine.set_aside("nonsense", True)
        with self.assertRaises(Refused):
            self.engine.delete_list(call["before_id"])
        self.engine.choose_before(self.engine.view()["lists"][-1]["id"])
        self.assertEqual(self.engine.view()["call"]["aside"], [])
        self.engine.delete_list(other)

    def mark(self, key):
        self.engine.set_aside(key, True)
        self.assertEqual(self.engine.view()["call"]["aside"], [key])

    def test_a_mark_does_not_hide_what_gets_worse(self):
        self.host.nas["raid"]["md0"] = ["raid6", 6, 6]
        self.engine.look()
        self.restart(lambda nas: nas["raid"]["md0"].__setitem__(2, 5))
        self.go_on(HOUR)
        self.mark("raid:md0:disk_missing")
        self.host.nas["volumes"]["Volume1"]["free"] -= 10 ** 9
        self.go_on(HOUR)
        self.assertEqual(self.engine.view()["call"]["aside"], ["raid:md0:disk_missing"], "nothing got worse")
        self.host.nas["raid"]["md0"][2] = 4
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.engine.view()["call"]["aside"], [])

    def test_a_mark_on_containers_ends_when_more_are_missing(self):
        self.engine.look()
        self.restart(lambda nas: nas["containers"].pop())
        self.go_on(HOUR)
        self.mark("containers:docker:fewer")
        self.host.nas["containers"][0] = "d1"      # one was updated
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.engine.view()["call"]["aside"], ["containers:docker:fewer"])
        self.engine.tick("drives", True)
        self.restart(lambda nas: nas.update(containers=["c1"]))
        self.go_on(HOUR)
        call = self.engine.view()["call"]
        self.assertEqual((call["aside"], call["ticks"]), ([], []))

    def test_a_mark_ends_when_the_thing_came_back(self):
        self.engine.look()
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.go_on(HOUR)
        self.mark("services:emby.service:stopped")
        self.restart()
        self.go_on(HOUR)
        self.assertEqual(self.engine.view()["call"]["aside"], ["services:emby.service:stopped"], "still away")
        self.host.nas["services"]["emby"][0] = "running"
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.back(), [("services", "emby.service")])
        self.host.nas["services"]["emby"][0] = "dead"
        self.go_on(LOOK_EVERY)
        self.assertEqual((self.missing(), self.engine.view()["call"]["aside"]),
                         (["services:emby.service:stopped"], []))

    def restart_and_mark(self, change, *marked):
        self.engine.look()
        self.restart(change, uptime=HOUR)
        for key in marked:
            self.assertIn(key, self.missing())
            self.engine.set_aside(key, True)

    def slow_look(self, source):
        """One look that cannot read something, and one that can. Nothing else changes."""
        self.host.nas["broken"][source] = "too_slow"
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.back(), [], source)
        del self.host.nas["broken"][source]
        self.go_on(LOOK_EVERY)

    def test_a_slow_look_ends_no_mark_when_a_disk_was_added(self):
        def change(nas):
            nas["volumes"]["Volume3"] = dict(nas["volumes"]["Volume2"], fsid=0xC3)
            nas["folders"]["Volume2"].remove("Films")
            nas["folders"]["Volume3"] = ["@apps", "Films", "Photos"]
        marks = ["folders:Volume2/Films:moved", "folders:Volume3/Photos:twice"]
        self.restart_and_mark(change, *marks)
        for source in ("space:/Volume1", "space:/Volume2", "space:/Volume3", "/Volume1", "/Volume2", "/Volume3"):
            self.slow_look(source)
            self.assertEqual(sorted(self.engine.state["call"]["aside"]), marks, source)

    def test_a_slow_look_ends_no_mark_on_a_new_volume_name(self):
        def change(nas):
            nas["volumes"]["Volume3"] = nas["volumes"].pop("Volume2")
            nas["folders"]["Volume3"] = nas["folders"].pop("Volume2")
            nas["apps"]["mariadb"] = "Volume3"
        self.restart_and_mark(change, "volumes:Volume2:renamed")
        self.slow_look("space:/Volume3")
        self.assertEqual(self.engine.state["call"]["aside"], ["volumes:Volume2:renamed"])

    def test_a_port_comes_back_also_when_the_random_ones_begin_elsewhere(self):
        def change(nas):
            nas["random_from"] = 10000
            self.port = nas["ports"].pop(8181)
        self.host.nas["ports"][19999] = [0, 0]
        self.restart_and_mark(change, "ports:8181:closed")
        self.host.nas["ports"][8181] = self.port
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.back(), [("ports", "8181")])
        self.assertEqual(self.engine.state["call"]["aside"], [])
        del self.host.nas["ports"][8181]
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.engine.state["call"]["aside"], [])
        self.assertIn("ports:8181:closed", self.missing())

    def test_a_mark_does_not_hide_a_second_new_address(self):
        def address(new):
            return lambda nas: nas["addresses"]["eth0"].__setitem__(0, new)
        key = "network:192.168.1.20:address"
        self.restart_and_mark(address("192.168.1.82"), key)
        self.restart(address("192.168.1.82"), uptime=HOUR)
        self.assertEqual(self.engine.state["call"]["aside"], [key])
        self.restart(address("192.168.1.99"), uptime=HOUR)
        self.assertEqual(self.engine.state["call"]["aside"], [])
        self.assertIn(key, self.missing())

    def test_a_mark_is_measured_by_what_the_owner_saw(self):
        """A look in between that saw nothing must not make it forget the number."""
        def dark(nas):
            nas["broken"]["/proc/mdstat"] = "failed"
        self.host.nas["raid"]["md0"] = ["raid6", 6, 6]
        self.engine.look()
        self.restart(lambda nas: nas["raid"]["md0"].__setitem__(2, 5))
        self.go_on(HOUR)
        self.mark("raid:md0:disk_missing")
        dark(self.host.nas)
        self.go_on(HOUR)
        self.assertEqual(self.engine.view()["call"]["aside"], ["raid:md0:disk_missing"])
        self.host.nas["broken"].clear()
        self.go_on(HOUR)
        self.assertEqual(self.engine.view()["call"]["aside"], ["raid:md0:disk_missing"], "as the owner saw it")
        dark(self.host.nas)
        self.go_on(LOOK_EVERY)
        self.host.nas["broken"].clear()
        self.host.nas["raid"]["md0"][2] = 4
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.engine.view()["call"]["aside"], [])

    def test_a_mark_on_containers_while_docker_was_off_for_a_look(self):
        def off(nas):
            nas["services"]["docker"][0], nas["containers"] = "dead", []
        self.engine.look()
        self.restart(lambda nas: nas["containers"].pop())
        self.go_on(HOUR)
        self.mark("containers:docker:fewer")
        self.restart(off)
        self.go_on(11 * MINUTE)
        self.host.nas["services"]["docker"][0], self.host.nas["containers"] = "running", ["c1"]
        self.go_on(HOUR)
        self.assertEqual((self.missing(), self.engine.view()["call"]["aside"]), (["containers:docker:fewer"], []))

    def test_a_mark_belongs_to_one_disk_group(self):
        raid = self.host.nas["raid"]
        raid.update(md0=["raid5", 4, 4], md1=["raid1", 2, 2])
        self.engine.look()

        def both(nas):
            nas["raid"].update(md0=["raid5", 4, 3], md1=["raid1", 2, 1])
        self.restart(both)
        self.go_on(HOUR)
        self.mark("raid:md0:disk_missing")
        self.host.nas["raid"]["md0"][2] = 4
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.engine.view()["call"]["aside"], [], "md0 is whole, md1 is not")
        both(self.host.nas)
        self.go_on(LOOK_EVERY)
        self.mark("raid:md0:disk_missing")
        # The numbers change places at a restart, and now md0 is the small group.
        self.restart(lambda nas: nas["raid"].update(md0=["raid1", 2, 1], md1=["raid5", 4, 3]))
        self.go_on(HOUR)
        self.assertEqual(self.engine.view()["call"]["aside"], [])

    def test_a_power_cut_does_not_bring_a_mark_back(self):
        self.engine.look()
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.go_on(HOUR)
        self.mark("services:emby.service:stopped")
        self.host.nas["services"]["emby"][0] = "running"
        self.go_on(40 * MINUTE)
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))    # without stop()
        self.go_on(HOUR)
        self.assertEqual(self.engine.view()["call"]["aside"], [])

    def test_an_early_look_does_not_end_the_waiting(self):
        self.engine.look()
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.engine.check_now()
        call = self.engine.view()["call"]
        self.assertEqual(call["stage"], "waiting")
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])

    def test_no_saving_by_hand_during_a_call(self):
        self.engine.look()
        self.restart()
        with self.assertRaises(Refused):
            self.engine.save_now("")

    def test_forget_everything(self):
        self.engine.look()
        self.restart()
        self.go_on(HOUR)
        self.engine.delete_all()
        self.assertEqual((self.lists(), self.engine.view()["call"], self.engine.view()["past"]), ([], None, []))
        self.engine.look()
        self.assertEqual(self.lists(), [("first", "")])

    def test_settings(self):
        self.engine.look()
        self.engine.change_settings({"wait": 5})
        for bad in ({"wait": 7}, {"wait": "5"}, {"days": True}, {"days": None}):
            with self.assertRaises(Refused, msg=str(bad)):
                self.engine.change_settings(bad)
        self.assertEqual(self.engine.view()["settings"], {"wait": 5, "days": 180})

    # trouble on disk

    def test_broken_files_do_not_stop_the_app(self):
        self.engine.look()
        self.restart()
        path = os.path.join(self.folder, "state.json")
        with open(path, "w") as out:
            out.write('{"half": ')
        rolls = os.path.join(self.folder, "rolls")
        with open(os.path.join(rolls, os.listdir(rolls)[0]), "w") as out:
            out.write("")
        with open(os.path.join(rolls, "1700000000-000.json"), "w") as out:
            out.write('{"valid": "but not a list"}')
        self.engine = Engine(self.host, Store(self.folder))
        self.engine.look()
        lines = self.engine.view()["lists"]
        self.assertEqual([line.get("reason") for line in lines], ["first", None])
        self.assertTrue(lines[1]["broken"])
        self.assertTrue(os.path.exists(path + ".broken"))

    def full_disk(self, on=True):
        """Writing fails, reading works."""
        def full(*_):
            raise OSError(28, "No space left on device")
        store = self.engine.store
        if on:
            store._write = full
        else:
            del store._write

    def test_what_could_not_be_saved_is_saved_later(self):
        self.engine.look()
        self.go_on(HOUR)
        self.restart()
        self.full_disk()
        with self.assertLogs("engine", "ERROR"):
            self.host.nas["services"]["emby"][0] = "dead"
            self.go_on(HOUR)
        view = self.engine.view()
        self.assertTrue(view["trouble"])
        self.assertEqual(self.missing(), ["services:emby.service:stopped"], "the page still knows")
        self.full_disk(False)
        self.go_on(LOOK_EVERY)
        self.assertFalse(self.engine.view()["trouble"])
        self.engine = Engine(self.host, Store(self.folder))
        self.assertEqual(self.engine.state["call"]["stage"], "done")

    def test_all_fine_on_a_full_disk_changes_nothing(self):
        self.engine.look()
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.go_on(HOUR)
        lists = self.lists()
        plain = self.engine.store.save_state

        def full(_state):
            raise OSError(28, "No space left on device")
        self.engine.store.save_state = full
        with self.assertRaises(OSError):
            self.engine.close_call()
        self.assertIsNotNone(self.engine.view()["call"])
        self.assertEqual((self.lists(), self.engine.view()["past"]), (lists, []))
        self.engine.store.save_state = plain
        self.engine.close_call()
        self.assertIsNone(self.engine.view()["call"])

    def test_a_state_that_cannot_be_read_is_never_overwritten(self):
        self.engine.look()
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.go_on(HOUR)
        path = os.path.join(self.folder, "state.json")
        with open(path) as kept:
            wanted = kept.read()
        store = Store(self.folder)
        plain = store.load_state

        def sick():
            raise OSError(5, "Input/output error")
        store.load_state = sick
        with self.assertLogs("engine", "ERROR"):
            self.engine = Engine(self.host, store)
            self.go_on(HOUR)
            with self.assertRaises(OSError):
                self.engine.change_settings({"wait": 5})
        view = self.engine.view()
        self.assertEqual((view["trouble"], view["unread"], view["call"]), (True, True, None))
        with open(path) as kept:
            self.assertEqual(kept.read(), wanted)
        store.load_state = plain
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])
        view = self.engine.view()
        self.assertEqual((view["trouble"], view["unread"]), (False, False))

    def test_a_restart_is_noticed_also_when_the_state_is_lost(self):
        for text in (None, "", '{"schema": 99, "boot_id": "x"}'):
            self.setUp()
            self.engine.look()
            path = os.path.join(self.folder, "state.json")

            def lose(nas, text=text):
                os.unlink(path)
                if text is not None:
                    with open(path, "w") as out:
                        out.write(text)
                nas["services"]["emby"][0] = "dead"
            self.restart(lose)
            self.go_on(HOUR)
            self.assertEqual(self.missing(), ["services:emby.service:stopped"])
            self.assertEqual(self.engine.view()["call"]["result"]["from_version"], "7.0.1536")

    def test_no_restart_is_made_up_when_the_state_is_lost(self):
        self.engine.look()
        os.unlink(os.path.join(self.folder, "state.json"))
        self.engine = Engine(self.host, Store(self.folder))
        self.go_on(HOUR)
        self.assertIsNone(self.engine.view()["call"])

    def test_a_list_that_cannot_be_read_right_now_keeps_the_call(self):
        self.engine.look()
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        plain = self.engine.store.load_roll

        def sick(_roll_id):
            raise OSError(5, "Input/output error")
        self.engine.store.load_roll = sick
        self.engine.lines.clear()
        with self.assertLogs("engine", "ERROR"):
            self.go_on(HOUR)
        self.assertIsNotNone(self.engine.view()["call"])
        self.assertTrue(self.engine.view()["lists"][0]["broken"])
        self.assertEqual(len(self.engine.view()["lists"]), 1, "no new first list")
        self.engine.store.load_roll = plain
        self.go_on(LOOK_EVERY)
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])

    def sick_list(self, *ids):
        """These lists give a read error for good, as a damaged file on btrfs does."""
        store = self.engine.store
        plain = store.load_roll

        def sick(roll_id):
            if not ids or roll_id in ids:
                raise OSError(5, "Input/output error")
            return plain(roll_id)
        store.load_roll = sick

    def test_a_damaged_before_list_is_replaced_by_the_next_best(self):
        self.engine.look()
        self.go_on(HOUR)
        newest = self.engine.save_now("x")
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.assertEqual(self.engine.view()["call"]["before_id"], newest)
        self.engine = Engine(self.host, Store(self.folder))
        self.sick_list(newest)
        with self.assertLogs("engine", "ERROR"):
            self.go_on(HOUR)
            self.assertEqual(self.missing(), ["services:emby.service:stopped"])
            self.engine.close_call()
        self.assertIsNone(self.engine.view()["call"])

    def test_what_only_the_damaged_list_knew_is_not_back(self):
        self.engine.look()
        self.go_on(HOUR)
        self.host.nas["services"]["plex"] = ["running", 0, None]
        self.go_on(HOUR + 3 * LOOK_EVERY)
        self.assertEqual(len(self.lists()), 2)
        self.restart(lambda nas: nas["services"]["plex"].__setitem__(0, "dead"))
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["services:plex.service:stopped"])
        newest = self.engine.view()["call"]["before_id"]
        self.engine = Engine(self.host, Store(self.folder))
        self.sick_list(newest)
        with self.assertLogs("engine", "ERROR"):
            self.go_on(HOUR)
            self.assertEqual((self.missing(), self.back()), (["services:plex.service:stopped"], []))
            self.assertTrue(self.engine.view()["trouble"])
            self.restart()
            self.sick_list(newest)
            self.go_on(HOUR)        # now only the older list is left to compare with
            self.assertEqual((self.missing(), self.back()), ([], []))
            self.assertTrue(self.engine.view()["trouble"], "the page must say so")

    def test_a_sick_list_does_not_hide_a_new_danger(self):
        self.engine.look()
        self.host.nas["services"]["late"] = ["running", 0, None]
        self.go_on(2 * HOUR)
        self.assertEqual(len(self.lists()), 2)
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"), uptime=HOUR)
        self.engine = Engine(self.host, Store(self.folder))
        self.sick_list(self.engine.state["call"]["before_id"])
        with self.assertLogs("engine", "ERROR"):
            self.go_on(LOOK_EVERY)
            self.assertEqual(self.missing(), ["services:emby.service:stopped"])
            self.host.nas["raid"]["md0"][2] = 2
            self.host.nas["volumes"]["Volume2"]["ro"] = True
            self.go_on(2 * LOOK_EVERY)
        self.assertIn("raid:md0:disk_missing", self.missing())
        self.assertIn("volumes:Volume2:readonly", self.missing())
        self.assertTrue(self.engine.view()["trouble"])

    def test_all_fine_without_a_readable_list_keeps_the_last_result(self):
        self.engine.look()
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.go_on(HOUR)
        self.engine = Engine(self.host, Store(self.folder))
        self.sick_list()
        with self.assertLogs("engine", "ERROR"):
            self.engine.close_call()
            past = self.engine.view()["past"][0]
        self.assertEqual((past["open"], past["back"]), (1, 0))

    def test_all_fine_while_a_volume_or_an_area_is_slow(self):
        """What is gone for good must not come back into the list from an older one."""
        self.engine.look()

        def change(nas):
            nas["folders"]["Volume2"].remove("Films")
            nas["volumes"]["Volume2"]["fsid"] = 0xF9
            nas["services"]["emby"][0] = "dead"
        self.restart(change)
        self.go_on(HOUR)
        self.host.nas["broken"].update({"/Volume2": "too_slow", "space:/Volume2": "too_slow",
                                        "systemctl show": "too_slow", "tos": "too_slow"})
        self.engine.close_call()
        self.assertEqual(self.engine.view()["lists"][0]["tos_version"], "7.0.1536")
        self.host.nas["broken"].clear()
        self.go_on(40 * MINUTE)
        self.restart()
        self.go_on(HOUR)
        self.assertEqual(self.missing(), [])

    def test_a_list_that_cannot_be_read_now_is_not_one_too_many(self):
        self.engine.look()
        mine = self.engine.save_now("before my update")
        self.engine = Engine(self.host, Store(self.folder))
        self.sick_list(mine)
        for number in range(65):
            self.host.nas["services"]["job%d" % number] = ["running", 0, None]
            self.go_on(HOUR + 3 * LOOK_EVERY)
        self.assertIn(mine, self.engine.store.roll_ids())

    def test_unreadable_lists_do_not_make_it_look_all_the_time(self):
        self.engine.look()
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.engine = Engine(self.host, Store(self.folder))
        self.sick_list()
        looks = []
        plain = self.engine.look
        self.engine.look = lambda *how: (looks.append(1), plain(*how))[1]
        with self.assertLogs("engine", "ERROR"):
            self.go_on(2 * HOUR)
            self.assertLess(len(looks), 20)
            self.engine.close_call()
        self.assertIsNone(self.engine.view()["call"])

    def test_forgetting_everything_is_a_way_out_of_a_damaged_state(self):
        self.engine.look()
        store = Store(self.folder)
        plain = store.load_state

        def sick():
            raise OSError(5, "Input/output error")
        store.load_state = sick
        self.engine = Engine(self.host, store)
        with self.assertLogs("engine", "ERROR"):
            self.go_on(HOUR)
            self.engine.delete_all()
        self.engine.look()
        self.assertEqual((self.lists(), self.engine.view()["trouble"]), ([("first", "")], False))
        store.load_state = plain
        self.restart(lambda nas: nas["services"]["emby"].__setitem__(0, "dead"))
        self.go_on(HOUR)
        self.assertEqual(self.missing(), ["services:emby.service:stopped"])

    def two_folders(self, old_age, new_age):
        """An old folder with one list and the present one with three."""
        old, new = (os.path.join(self.folder, name) for name in ("store", "store-%d" % os.getuid()))
        now = time.time()
        for place, age, days in ((old, old_age, (400,)), (new, new_age, (3, 2, 1))):
            store = Store(place)
            store.save_state({"x": 1})
            for day in days:
                self.host.wall = 1_798_000_000 - day * DAY
                store.save_roll(take_roll(self.host, "auto"))
            os.utime(os.path.join(place, "state.json"), (now - age, now - age))
        return old, new

    def test_a_folder_not_in_use_any_more_goes_but_its_lists_stay(self):
        old, new = self.two_folders(5000, 10)
        os.mkdir(os.path.join(self.folder, "store-notes"))
        self.assertEqual(choose_folder(self.folder, os.getuid()), new)
        self.assertEqual(sorted(n for n in os.listdir(self.folder) if n.startswith("store")),
                         [os.path.basename(new), "store-notes"])
        self.assertEqual(len(Store(new).roll_ids()), 4)

    def test_no_list_is_lost_when_the_times_are_wrong(self):
        me = os.getuid()
        old, new = self.two_folders(-DAY, 10)       # written while the clock was ahead
        self.assertEqual(choose_folder(self.folder, me), new)
        self.assertEqual(len(Store(new).roll_ids()), 4)
        shutil.rmtree(new)
        old, new = self.two_folders(5000, 10)
        os.unlink(os.path.join(new, "state.json"))  # put aside as broken
        self.assertEqual(len(Store(choose_folder(self.folder, me)).roll_ids()), 4)

    def test_without_any_state_no_folder_goes(self):
        me = os.getuid()
        for name in ("store", "store-%d" % me):
            os.mkdir(os.path.join(self.folder, name))
        choose_folder(self.folder, me)
        self.assertEqual(len([n for n in os.listdir(self.folder) if n.startswith("store")]), 2)

    @unittest.skipIf(os.getuid() == 0, "root may write everywhere")
    def test_a_volume_that_can_only_be_read(self):
        self.engine.look()
        self.go_on(HOUR)
        rolls = os.path.join(self.folder, "rolls")
        with open(os.path.join(rolls, "left.part"), "w") as out:
            out.write("x")
        self.addCleanup(lambda: [os.chmod(p, 0o700) for p in (self.folder, rolls)])
        os.chmod(rolls, 0o500)
        os.chmod(self.folder, 0o500)
        # The real thing says "read-only file system" to chmod as well.
        with unittest.mock.patch("os.chmod", side_effect=OSError(30, "Read-only file system")):
            with self.assertLogs(level="ERROR"):
                self.restart(lambda nas: nas["volumes"]["Volume1"].__setitem__("ro", True))
                self.go_on(HOUR)
        self.assertEqual(self.missing(), ["volumes:Volume1:readonly"])
        self.assertTrue(self.engine.view()["trouble"])

    def test_the_folder_must_belong_to_this_app(self):
        mine, me = os.path.join(self.folder, "store"), os.getuid()
        self.assertEqual(choose_folder(self.folder, me), mine)
        self.assertEqual(os.stat(mine).st_mode & 0o777, 0o700)
        self.assertEqual(choose_folder(self.folder, me), mine, "the same one next time")
        real = os.lstat

        def of_somebody_else(path):
            info = real(path)
            return os.stat_result((info.st_mode, 0, 0, 1, me + 1 if path == mine else info.st_uid, 0, 0, 0, 0, 0))
        with unittest.mock.patch("os.lstat", of_somebody_else):
            other = choose_folder(self.folder, me)
            with self.assertLogs("store", "WARNING"):
                self.assertTrue(foreign_folder(self.folder, me), "the page tells it")
        self.assertFalse(foreign_folder(self.folder, me))
        self.assertEqual(other, mine + "-%d" % me)
        self.assertEqual(choose_folder(self.folder, me), other)
        os.rmdir(other)
        os.rmdir(mine)
        os.symlink("/", mine)
        self.assertEqual(choose_folder(self.folder, me), other, "a link is never followed")

    def test_the_page_tells_of_lists_that_belong_to_somebody_else(self):
        self.assertFalse(self.engine.view()["foreign"])
        self.assertTrue(Engine(self.host, Store(self.folder), True).view()["foreign"])

    def test_the_before_list_is_lost(self):
        self.engine.look()
        self.restart()
        rolls = os.path.join(self.folder, "rolls")
        for name in os.listdir(rolls):
            os.unlink(os.path.join(rolls, name))
        with self.assertLogs("engine", "WARNING"):
            self.restart()
            self.go_on(HOUR)
        self.assertIsNone(self.engine.view()["call"])

    def test_state_is_plain_json_and_private(self):
        self.engine.look()
        self.restart(None, uptime=DAY)
        json.dumps(self.engine.export())
        for place, _, names in os.walk(self.folder):
            for name in names:
                self.assertEqual(os.stat(os.path.join(place, name)).st_mode & 0o777, 0o600)

    def test_a_long_bad_update(self):
        self.engine.look()
        self.go_on(DAY)
        self.host.nas = after_update(self.host.nas)
        self.host.mono = 10.0
        self.engine = Engine(self.host, Store(self.folder))
        self.engine.look()
        self.go_on(HOUR)
        self.assertEqual(self.missing(), [
            "services:docker.service:stopped", "services:emby.service:stopped",
            "services:php-fpm7.4.service:stopped", "network:192.168.1.20:address", "folders:Volume2/Emby:twice"])


if __name__ == "__main__":
    unittest.main()
