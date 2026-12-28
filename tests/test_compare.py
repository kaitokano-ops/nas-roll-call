"""Does the comparison name the right things, and stay quiet about the rest?"""

import copy
import unittest

import context  # noqa: F401
from fake_nas import FakeHost, after_update, everyday
from rollcall.compare import FIRST, compare
from rollcall.roll import AREAS, take_roll


def look(nas):
    return take_roll(FakeHost(nas), "auto")


def differ(change):
    """Compare an ordinary day with the same day after ``change(nas)``."""
    before, now = everyday(), everyday()
    change(now)
    return compare(look(before), look(now))


def keys(result, *levels):
    return [c["key"] for c in result["changes"] if not levels or c["level"] in levels]


class Quiet(unittest.TestCase):
    def test_same_nas_no_change(self):
        result = differ(lambda nas: None)
        self.assertEqual(result["changes"], [])
        self.assertEqual(result["blind"], [])
        self.assertEqual(result["present"], result["called"])
        self.assertGreater(result["called"], 40)

    def test_every_area_has_a_place_in_the_order(self):
        self.assertEqual(sorted(FIRST), sorted(AREAS))

    def test_app_accounts_with_new_numbers_are_no_change(self):
        def change(nas):
            nas["services"]["jellyfin"][1] = 2902
            nas["ports"][8096][0] = 2902
        self.assertEqual(differ(change)["changes"], [])

    def test_disk_groups_with_other_numbers_are_no_change(self):
        def change(nas):
            nas["raid"]["md127"] = nas["raid"].pop("md0")
        self.assertEqual(differ(change)["changes"], [])


class SickDisks(unittest.TestCase):
    """What Linux says about a disk that fails while the NAS runs (texts of kernel 6.12.63)."""

    def volume(self, before, now):
        one, two = everyday(), everyday()
        one["volumes"]["Volume2"].update(before, fs="ext4")
        two["volumes"]["Volume2"].update(now, fs="ext4")
        return [(c["key"], c.get("hint")) for c in compare(look(one), look(two))["changes"]]

    def test_an_ext4_volume_that_gave_up_is_still_called_writable(self):
        errors = [("volumes:Volume2:errors", "volume_errors")]
        self.assertEqual(self.volume({"errors": 0}, {"errors": 3}), errors)
        self.assertEqual(self.volume({"errors": 3}, {"errors": 4}), errors)
        self.assertEqual(self.volume({"errors": 3}, {"errors": 3}), [])
        self.assertEqual(self.volume({"errors": 3}, {"errors": 0}), [], "repaired")
        self.assertEqual(self.volume({}, {"errors": 3}), [], "nobody knows when they happened")
        self.assertEqual(self.volume({"errors": 3}, {}), [], "cannot be read now")

    def test_all_words_for_read_only(self):
        for word in (True, "rw,emergency_ro", "rw,shutdown"):
            self.assertEqual(self.volume({"errors": 0}, {"errors": 1, "ro": word}),
                             [("volumes:Volume2:readonly", "volume_readonly")])
        self.assertEqual(self.volume({}, {"ro": "rw,errors=remount-ro"}), [], "only what it would do")

    def test_a_disk_group_that_linux_calls_broken(self):
        for before, now in (
                (("raid0", 2, 2), ("raid0", 2, 2)), (("linear", 2, 2), ("linear", 2, 2)),    # no counter
                (("raid1", 1, 1), ("raid1", 1, 1)),     # the last disk stays in the count
                (("raid1", 2, 1), ("raid1", 2, 1)), (("raid1", 2, 2), ("raid1", 2, 1)),
                (("raid10", 4, 4), ("raid10", 4, 3))):
            one, two = everyday(), everyday()
            one["raid"], two["raid"] = {"md0": before}, {"md0": now}
            two["raid_state"]["md0"] = "broken"
            result = compare(look(one), look(two))
            self.assertEqual([(c["key"], c["level"], c["hint"]) for c in result["changes"]],
                             [("raid:md0:broken", "alarm", "raid_broken")], before)
            one["raid_state"]["md0"] = "broken"
            self.assertNotIn("raid:md0:broken", keys(compare(look(one), look(two))), "known already")


class Volumes(unittest.TestCase):
    def test_a_disk_with_a_new_name_is_one_line(self):
        def change(nas):
            nas["volumes"]["Volume3"] = nas["volumes"].pop("Volume2")
            nas["folders"]["Volume3"] = nas["folders"].pop("Volume2")
            nas["apps"]["mariadb"] = "Volume3"
        result = differ(change)
        self.assertEqual([(c["key"], c["facts"]) for c in result["changes"]],
                         [("volumes:Volume2:renamed", {"now": "Volume3"})])
        self.assertEqual((result["present"], result["blind"]), (result["called"], []))

    def test_a_disk_with_a_new_name_is_still_looked_at(self):
        def change(nas):
            disk = nas["volumes"]["Volume3"] = nas["volumes"].pop("Volume2")
            disk.update(ro=True, free=0)
            nas["folders"]["Volume3"] = nas["folders"].pop("Volume2")
        found = keys(differ(change))
        self.assertIn("volumes:Volume3:readonly", found)
        self.assertIn("volumes:Volume3:nearly_full", found)

    def test_apps_whose_links_keep_the_old_name_go_with_the_volume(self):
        def change(nas):
            nas["volumes"]["Volume3"] = nas["volumes"].pop("Volume2")
            nas["folders"]["Volume3"] = nas["folders"].pop("Volume2")
        changes = differ(change)["changes"]
        self.assertEqual([(c["key"], c.get("under")) for c in changes],
                         [("volumes:Volume2:renamed", None), ("apps:mariadb:files_gone", "volumes:Volume2:renamed")])

    def test_a_dead_disk_whose_name_another_one_has_now(self):
        """Volume1 is dead and the disk of Volume2 is called Volume1 now."""
        def change(nas):
            nas["volumes"] = {"Volume1": nas["volumes"]["Volume2"]}
            nas["folders"] = {"Volume1": nas["folders"]["Volume2"]}
        result = differ(change)
        lost = [c for c in result["changes"] if c["area"] == "folders"]
        self.assertEqual([(c["key"], c.get("under")) for c in lost],
                         [("folders:Volume1:all_gone", "volumes:Volume1:other_disk")])
        self.assertEqual(lost[0]["level"], "alarm")
        self.assertFalse([c for c in result["changes"] if c["name"].startswith("Volume2/")])

    def test_a_dead_disk_and_a_folder_that_was_on_both(self):
        one, two = everyday(), everyday()
        for nas in (one, two):
            nas["volumes"]["Volume3"] = {"fs": "btrfs", "fsid": 0xC3, "total": 10 ** 12, "free": 10 ** 11 * 5, "ro": False}
            nas["folders"]["Volume3"] = ["public"]
        two["volumes"]["Volume1"] = two["volumes"].pop("Volume2")
        two["folders"]["Volume1"] = two["folders"].pop("Volume2")
        found = {c["key"]: c.get("under") for c in compare(look(one), look(two))["changes"] if c["area"] == "folders"}
        self.assertEqual(found, {"folders:Volume1:all_gone": "volumes:Volume1:other_disk"})

    def disk(self, number, readonly=False):
        return {"fs": "btrfs", "fsid": number, "total": 4 * 10 ** 12, "free": 10 ** 12, "ro": readonly}

    def volumes(self, one, two, slow_before=(), slow_now=(), closed_now=()):
        """Compare two sets of volumes: name -> number of the disk. Each disk has its own folders."""
        looks = []
        for places, slow in ((one, slow_before), (two, slow_now)):
            nas = everyday()
            nas["volumes"] = {name: self.disk(number) for name, number in places.items()}
            nas["folders"] = {name: ["A%d" % number, "B%d" % number] for name, number in places.items()}
            nas["apps"] = {}
            nas["broken"].update({"space:/" + name: "too_slow" for name in slow})
            looks.append(nas)
        looks[1]["broken"].update({"/" + name: "too_slow" for name in closed_now})
        result = compare(look(looks[0]), look(looks[1]))
        return result, [c["key"] for c in result["changes"] if c["area"] in ("volumes", "folders")
                        and c["level"] != "note" and not c.get("under")]

    def test_a_missing_volume_is_always_named_also_beside_an_unknown_one(self):
        """One volume with a new name and an unread number excuses nobody."""
        two = {"Volume1": 1, "Volume2": 2}
        result, top = self.volumes(two, {"Volume1": 1, "Volume3": 2}, slow_now=["Volume3"])
        self.assertEqual(top, ["volumes:Volume2:gone"])
        self.assertEqual((result["changes"][0]["hint"], result["changes"][0]["facts"]),
                         ("volume_maybe", {"maybe": "Volume3"}))
        self.assertIn(("volumes", "Volume3"), [(b["area"], b.get("name")) for b in result["blind"]])
        three = dict(two, Volume3=3)
        self.assertEqual(self.volumes(three, {"Volume1": 1, "Volume4": 3}, slow_now=["Volume4"])[1],
                         ["volumes:Volume2:gone", "volumes:Volume3:gone"])
        result, top = self.volumes(three, {"Volume1": 1, "Volume4": 3}, slow_before=["Volume2"])
        self.assertEqual(top, ["volumes:Volume2:gone", "volumes:Volume3:renamed"])
        self.assertEqual(result["changes"][0]["hint"], "volume_gone")

    def test_changed_places_with_a_number_that_cannot_be_read(self):
        """No folder is called gone when nobody knows which disk is which."""
        two, swapped = {"Volume1": 1, "Volume2": 2}, {"Volume1": 2, "Volume2": 1}
        for more in ({"slow_now": ["Volume2"]}, {"slow_before": ["Volume1"]},
                     {"slow_now": ["Volume2"], "closed_now": ["Volume2"]}):
            with self.subTest(more=more):
                result, top = self.volumes(two, swapped, **more)
                self.assertIn("volumes:Volume1:other_disk", top)
                self.assertFalse([c for c in result["changes"] if c["area"] == "folders" and c["level"] != "note"])
                self.assertIn(("folders", "Volume1"), [(b["area"], b.get("name")) for b in result["blind"]])

    def test_an_unknown_volume_is_not_the_new_place_of_a_folder(self):
        one, two = everyday(), everyday()
        one["folders"]["Volume2"].append("Photos")
        two["volumes"]["Volume3"] = two["volumes"].pop("Volume2")
        two["folders"] = {"Volume1": ["@apps", "public", "Emby", "DockerAppData"], "Volume3": one["folders"]["Volume2"]}
        two["broken"]["space:/Volume3"] = "too_slow"
        self.assertIn("folders:Volume1/Photos:gone", keys(compare(look(one), look(two))))

    def test_a_volume_that_cannot_be_an_old_one_is_compared(self):
        for slow in (None, "Volume3"):
            one, two = everyday(), everyday()
            two["volumes"]["Volume3"] = dict(one["volumes"]["Volume2"], fsid=0xC3)
            two["folders"]["Volume3"] = ["@apps", "Photos"]
            if slow:
                two["broken"]["space:/" + slow] = "too_slow"
            self.assertIn("folders:Volume3/Photos:twice", keys(compare(look(one), look(two))), slow)

    def test_changed_places_while_the_links_keep_the_old_names(self):
        one, two = everyday(), everyday()
        two["volumes"] = {"Volume1": one["volumes"]["Volume2"], "Volume2": one["volumes"]["Volume1"]}
        two["folders"] = {"Volume1": one["folders"]["Volume2"], "Volume2": one["folders"]["Volume1"]}
        self.assertFalse([k for k in keys(compare(look(one), look(two))) if k.startswith("apps:")])

    def test_full_and_read_only_are_both_said_when_two_names_lead_to_one_volume(self):
        one, two = everyday(), everyday()
        one["broken"]["space:/Volume1"] = "too_slow"
        two["volumes"] = {"Volume1": dict(one["volumes"]["Volume2"], ro=True, free=0)}
        two["folders"] = {"Volume1": one["folders"]["Volume2"]}
        found = keys(compare(look(one), look(two)))
        self.assertIn("volumes:Volume1:readonly", found)
        self.assertIn("volumes:Volume1:nearly_full", found)

    def test_nearly_full_in_real_numbers(self):
        for free, said in ((37_400_000_000, 37_000_000_000), (412_000_000, 400_000_000), (0, 0)):
            def change(nas):
                nas["volumes"]["Volume1"]["free"] = free
            self.assertEqual(differ(change)["changes"][0]["facts"]["free"], said)

    def test_gone(self):
        def change(nas):
            del nas["volumes"]["Volume2"]
            del nas["folders"]["Volume2"]
            nas["services"]["mariadb"][0] = "dead"
            del nas["ports"][3306]
        result = differ(change)
        self.assertEqual(result["changes"][0]["key"], "volumes:Volume2:gone")
        self.assertEqual(result["changes"][0]["level"], "alarm")
        top = [c["key"] for c in result["changes"] if "under" not in c]
        self.assertEqual(top, ["volumes:Volume2:gone"], "one cause, one line")

    def test_two_volumes_changed_places(self):
        def change(nas):
            v = nas["volumes"]
            v["Volume1"], v["Volume2"] = v["Volume2"], v["Volume1"]
        result = differ(change)
        found = {c["key"]: c["facts"]["moved_to"] for c in result["changes"] if c["area"] == "volumes"}
        self.assertEqual(found, {"volumes:Volume1:other_disk": "Volume2", "volumes:Volume2:other_disk": "Volume1"})

    def test_read_only_and_full(self):
        def change(nas):
            nas["volumes"]["Volume1"]["ro"] = True
            nas["volumes"]["Volume2"]["free"] = 10 ** 10
        self.assertEqual(keys(differ(change), "alarm", "check"),
                         ["volumes:Volume1:readonly", "volumes:Volume2:nearly_full"])

    def test_disk_missing_in_a_group(self):
        def change(nas):
            nas["raid"]["md0"][2] = 3
        self.assertEqual(keys(differ(change), "alarm"), ["raid:md0:disk_missing"])

    def groups(self, before, now):
        """Compare two sets of disk groups: name -> (level, disks wanted, disks there)."""
        one, two = everyday(), everyday()
        one["raid"], two["raid"] = dict(before), dict(now)
        return [(c["key"], c.get("hint")) for c in compare(look(one), look(two))["changes"]]

    def test_disk_groups_find_their_partner(self):
        r5, r1 = ("raid5", 4, 4), ("raid1", 2, 2)
        self.assertEqual(self.groups({"md0": r5, "md1": r1}, {"md126": r1, "md127": r5}), [])
        self.assertEqual(self.groups({"md0": r5, "md1": r1}, {"md126": r1, "md127": ("raid5", 4, 3)}),
                         [("raid:md127:disk_missing", "raid_short")])
        # One group got its disk back while another lost one.
        self.assertEqual(self.groups({"md0": ("raid5", 4, 3), "md1": r1}, {"md0": r5, "md1": ("raid1", 2, 1)}),
                         [("raid:md1:disk_missing", "raid_short")])
        # A second disk is missing in a group that was already short.
        self.assertEqual(self.groups({"md0": ("raid5", 4, 3)}, {"md0": ("raid5", 4, 2)}),
                         [("raid:md0:disk_missing", "raid_broken")])
        self.assertEqual(self.groups({"md0": ("raid6", 6, 6)}, {"md0": ("raid6", 6, 4)}),
                         [("raid:md0:disk_missing", "raid_short")])
        # More disks were added to a short group: not worse than before.
        self.assertEqual(self.groups({"md0": ("raid5", 4, 3)}, {"md0": ("raid5", 5, 4)}), [])
        # A new group that starts short, and a group that is not there any more.
        self.assertEqual(self.groups({"md0": r5}, {"md0": r5, "md1": ("raid1", 2, 1)}),
                         [("raid:md1:disk_missing", "raid_short")])
        self.assertEqual(self.groups({"md0": r5, "md1": r1}, {"md0": r5}), [("raid:md1:gone", "volume_gone")])

    def test_a_group_that_did_not_start_does_not_take_the_partner_of_another(self):
        before, now = everyday(), look(everyday())
        before["raid"] = {"md0": ("raid5", 4, 4), "md1": ("raid1", 2, 2)}
        now["areas"]["raid"]["items"] = {"md126": {"state": "inactive"},
                                         "md127": {"state": "active", "level": "raid5", "want": 4, "have": 4}}
        self.assertEqual(keys(compare(look(before), now)), ["raid:md126:inactive"])

    def test_gaps_in_the_groups_of_tos_itself_do_not_count(self):
        def change(nas):
            nas["raid"]["md9"][2] = 2
        self.assertEqual(differ(change)["changes"], [])


class Programs(unittest.TestCase):
    def test_docker_down_is_one_line(self):
        def change(nas):
            nas["services"]["docker"][0] = "dead"
            nas["containers"] = []
            for port in (8080, 9000, 7878):
                del nas["ports"][port]
        result = differ(change)
        top = [c for c in result["changes"] if "under" not in c]
        self.assertEqual([c["key"] for c in top], ["services:docker.service:stopped"])
        self.assertEqual(top[0]["hint"], "docker_stopped")
        self.assertEqual(len(result["changes"]), 5)

    def test_port_of_a_running_app_stands_alone(self):
        def change(nas):
            del nas["ports"][8096]
        change_ = differ(change)["changes"][0]
        self.assertEqual(change_["key"], "ports:8096:closed")
        self.assertNotIn("under", change_)
        self.assertEqual(change_["facts"]["service"], "jellyfin.service")

    def test_app_removed(self):
        def change(nas):
            del nas["apps"]["emby"], nas["services"]["emby"], nas["ports"][8920]
        result = differ(change)
        self.assertEqual([c["key"] for c in result["changes"] if "under" not in c], ["apps:emby:gone"])
        self.assertEqual({c.get("under") for c in result["changes"]}, {None, "apps:emby:gone"}, "one level only")

    def test_docker_switched_off_or_gone_is_one_line_too(self):
        for state, version in (("off", None), ("gone", None), ("off", "7.1.0001"), ("gone", "7.1.0001")):
            def change(nas):
                nas["version"] = version or nas["version"]
                nas["services"]["docker"][0] = state
                nas["containers"] = []
                for port in (8080, 9000, 7878):
                    del nas["ports"][port]
            result = differ(change)
            top = [(c["key"], c["hint"]) for c in result["changes"] if "under" not in c]
            self.assertEqual(top, [("services:docker.service:stopped", "docker_stopped")], (state, version))
            self.assertEqual((len(result["changes"]), result["blind"]), (5, []))

    def test_the_whole_docker_app_removed(self):
        def change(nas):
            del nas["apps"]["DockerEngine"], nas["services"]["docker"]
            nas["containers"] = []
            for port in (8080, 9000, 7878):
                del nas["ports"][port]
        result = differ(change)
        self.assertEqual([c["key"] for c in result["changes"] if "under" not in c], ["apps:DockerEngine:gone"])
        self.assertEqual(len(result["changes"]), 6)

    def test_a_start_task_of_an_app_that_did_not_run(self):
        before, now = everyday(), everyday()
        for nas in (before, now):
            nas["services"]["emby-mount"] = ["exited", 0, "emby"]
            nas["services"]["helper"] = ["exited", 0, None]
        now["services"]["emby-mount"][0] = now["services"]["helper"][0] = "dead"
        self.assertEqual(keys(compare(look(before), look(now))), ["services:emby-mount.service:stopped"])
        now["services"]["emby"][0] = "dead"
        result = compare(look(before), look(now))
        self.assertEqual({c["key"]: c.get("under") for c in result["changes"] if c["area"] == "services"},
                         {"services:emby.service:stopped": None,
                          "services:emby-mount.service:stopped": "services:emby.service:stopped"})

    def test_new_version_of_tos_may_drop_its_own_services(self):
        def change(nas):
            nas["version"] = "7.1.0001"
            del nas["services"]["avahi-daemon"]
            del nas["services"]["php-fpm7.4"]
        result = differ(change)
        levels = {c["key"]: c["level"] for c in result["changes"]}
        self.assertEqual(levels, {"services:avahi-daemon.service:dropped": "note",
                                  "services:php-fpm7.4.service:stopped": "check"})

    def test_a_service_that_rests_until_needed_is_not_missing(self):
        def with_state(state, name="avahi-daemon"):
            return differ(lambda nas: nas["services"][name].__setitem__(0, state))
        calm = with_state("rested")
        self.assertEqual((calm["changes"], calm["present"]), ([], calm["called"]))
        # Not started at all since power-on: right only when other units have to start it.
        before, now = everyday(), everyday()
        before["static"] = now["static"] = ["avahi-daemon"]
        now["services"]["avahi-daemon"][0] = "dead"
        self.assertEqual(compare(look(before), look(now))["changes"], [])
        self.assertEqual(keys(with_state("dead")), ["services:avahi-daemon.service:stopped"])
        # It would come when somebody asks, but nobody asks for the containers.
        self.assertIn("services:docker.service:stopped", keys(with_state("rested", "docker")))
        # Nothing ever starts this one again.
        self.assertEqual(keys(with_state("rested", "nginx")), ["services:nginx.service:stopped"])

        def app(nas):
            nas["sockets"].append("tailscaled")
            nas["services"]["tailscaled"][0] = "rested"
        self.assertEqual(keys(differ(app)), ["services:tailscaled.service:stopped"])

    def test_without_a_new_version_a_missing_service_counts(self):
        def change(nas):
            del nas["services"]["avahi-daemon"]
        self.assertEqual(keys(differ(change), "check"), ["services:avahi-daemon.service:stopped"])

    def test_containers(self):
        def fewer(nas):
            nas["containers"] = ["c1", "c2", "c3"]

        def replaced(nas):
            nas["containers"] = ["c1", "c2", "c3", "d4", "d5"]

        def none(nas):
            nas["containers"] = []
        self.assertEqual(keys(differ(fewer)), ["containers:docker:fewer"])
        self.assertEqual(keys(differ(replaced)), ["containers:docker:replaced"])
        result = differ(none)
        self.assertEqual(keys(result), ["containers:docker:none_seen"])
        self.assertEqual(result["blind"], [])

    def two_services(self, nas):
        """Emby with a helper of the same account."""
        nas["services"]["emby-helper"] = ["running", 1901, "emby"]

    def test_two_services_of_one_app_are_one_line(self):
        one, two = everyday(), everyday()
        for nas in (one, two):
            self.two_services(nas)
        for name in ("emby", "emby-helper"):
            two["services"][name][0] = "failed"
        del two["ports"][8920]
        two["services"]["docker"][0] = "dead"
        two["containers"] = []
        found = {c["key"]: c.get("under") for c in compare(look(one), look(two))["changes"]}
        self.assertEqual({k for k, under in found.items() if not under},
                         {"services:docker.service:stopped", "services:emby.service:stopped"})
        self.assertEqual(found["services:emby-helper.service:stopped"], "services:emby.service:stopped")
        self.assertEqual(found["ports:8920:closed"], "services:emby.service:stopped", "never put under Docker")

    def test_one_of_two_services_stopped_and_the_port_stays_open(self):
        one, two = everyday(), everyday()
        for nas in (one, two):
            self.two_services(nas)
        two["services"]["emby-helper"][0] = "failed"
        self.assertEqual(keys(compare(look(one), look(two))), ["services:emby-helper.service:stopped"])

    def test_services_of_a_setting_go_with_the_setting(self):
        def change(nas):
            nas["sharing"]["smb"] = [False, False, "445"]
            nas["ssh"] = [False, 9222]
            for name in ("smbd", "nmbd", "sshd"):
                nas["services"][name][0] = "off"
            for port in (445, 139, 9222):
                del nas["ports"][port]
        top = [c["key"] for c in differ(change)["changes"] if not c.get("under")]
        self.assertEqual(top, ["sharing:smb:off", "ssh:ssh:off"])

    def test_a_new_border_of_the_random_ports_closes_nothing(self):
        for old, new in ((32768, 1024), (1024, 32768)):
            one, two = everyday(), everyday()
            one["random_from"], two["random_from"] = old, new
            result = compare(look(one), look(two))
            self.assertEqual(keys(result), [])
            self.assertEqual([b["why"] for b in result["blind"]], ["random"] if new == 1024 else [])

    def test_a_start_task_that_fails_goes_with_its_app(self):
        one = everyday()
        one["services"]["emby-mount"] = ["exited", 0, "emby"]
        two = copy.deepcopy(one)
        two["services"]["emby-mount"][0] = two["services"]["emby"][0] = "failed"
        found = {c["key"]: c.get("under") for c in compare(look(one), look(two))["changes"]}
        self.assertEqual(found["services:emby-mount.service:failed"], "services:emby.service:stopped")
        del two["apps"]["emby"]
        found = {c["key"]: c.get("under") for c in compare(look(one), look(two))["changes"]}
        self.assertEqual(found["services:emby-mount.service:failed"], "apps:emby:gone")

    def test_port_taken_by_another(self):
        def change(nas):
            nas["ports"][8096] = [0, 0]
        change_ = differ(change)["changes"][0]
        self.assertEqual(change_["key"], "ports:8096:taken")


class Settings(unittest.TestCase):
    def test_address(self):
        def change(nas):
            nas["addresses"]["eth0"][0] = "192.168.1.82"
        change_ = differ(change)["changes"][0]
        self.assertEqual((change_["kind"], change_["facts"]), ("address", {"was": "192.168.1.20", "now": "192.168.1.82"}))

    def test_second_card(self):
        def change(nas):
            nas["addresses"]["eth1"] = ["10.0.0.5", "255.255.255.0"]
        self.assertEqual(keys(differ(change)), ["network:10.0.0.5:address_new"])

    def test_file_services_ssh_firewall(self):
        def change(nas):
            nas["sharing"]["smb"] = [True, False, "445"]
            nas["sharing"]["nfs"] = [True, True, "2049"]
            nas["ssh"] = [True, 22]
            nas["firewall"] = False
        self.assertEqual(keys(differ(change), "check"),
                         ["sharing:smb:stopped", "ssh:ssh:port", "firewall:firewall:off"])
        self.assertIn("sharing:nfs:on", keys(differ(change), "note"))

    def test_a_closed_port_goes_with_the_file_service_or_ssh(self):
        def change(nas):
            nas["sharing"]["smb"] = [False, False, "445"]
            nas["ssh"] = [False, 9222]
            nas["services"]["docker"][0] = "dead"
            nas["containers"] = []
            for port in (445, 139, 9222, 8080):
                del nas["ports"][port]
        under = {c["name"]: c.get("under") for c in differ(change)["changes"] if c["area"] == "ports"}
        self.assertEqual(under, {"445": "sharing:smb:off", "139": "sharing:smb:off", "9222": "ssh:ssh:off",
                                 "8080": "services:docker.service:stopped"})

    def test_no_way_out_and_the_port_of_ssh(self):
        def change(nas):
            nas["gateway"] = None
            nas["ssh"] = [True, 2200]
        self.assertEqual([(c["key"], c["hint"]) for c in differ(change)["changes"]],
                         [("network:gateway:gateway", "gateway_gone"), ("ssh:ssh:port", "ssh_port_other")])

    def test_folders(self):
        def change(nas):
            nas["folders"]["Volume1"].remove("Photos")
            nas["folders"]["Volume1"].remove("public")
            nas["folders"]["Volume2"] += ["public", "Emby", "Music"]
        found = {c["key"]: c["level"] for c in differ(change)["changes"]}
        self.assertEqual(found, {"folders:Volume1/Photos:gone": "check", "folders:Volume1/public:moved": "check",
                                 "folders:Volume2/Emby:twice": "check", "folders:Volume2/Music:new": "note"})

    def test_a_folder_that_was_on_both_volumes_did_not_move(self):
        one, two = everyday(), everyday()
        one["folders"]["Volume2"].append("public")
        two["folders"]["Volume2"].append("public")
        two["folders"]["Volume1"].remove("public")
        changes = compare(look(one), look(two))["changes"]
        self.assertEqual([(c["key"], c["hint"]) for c in changes], [("folders:Volume1/public:gone", "folder_gone")])

    def test_volume_there_but_empty(self):
        def change(nas):
            nas["folders"]["Volume2"] = []
        self.assertEqual(keys(differ(change), "alarm"), ["folders:Volume2:all_gone"])


class Blind(unittest.TestCase):
    """What cannot be read must never be reported as missing."""

    SOURCES = ("/proc/self/mountinfo", "/proc/mdstat", "/usr/local", "systemctl show", "/proc/net/tcp",
               "/proc/net/route", "tos fileservice", "tos ssh", "tos firewall", "tos", "/Volume1", "/Volume2",
               "dpkg-query", "space:/Volume1", "space:/Volume2", "/sys/fs/cgroup/system.slice")

    def test_no_false_alarm_from_any_source_alone_or_in_pairs(self):
        for one in self.SOURCES:
            for two in self.SOURCES:
                for side in ("before", "now"):
                    before, now = everyday(), everyday()
                    broken = before if side == "before" else now
                    broken["broken"].update({one: "not_allowed", two: "failed"})
                    result = compare(look(before), look(now))
                    loud = [c["key"] for c in result["changes"] if c["level"] != "note"]
                    with self.subTest(one=one, two=two, side=side):
                        self.assertEqual(loud, [])

    def test_blind_areas_are_named(self):
        def change(nas):
            nas["broken"]["tos ssh"] = "too_slow"
        self.assertEqual(differ(change)["blind"], [{"area": "ssh", "when": "now", "why": "too_slow"}])

    def test_a_closed_volume_is_named_with_the_right_side(self):
        for side in ("before", "now"):
            before, now = everyday(), everyday()
            (before if side == "before" else now)["broken"]["/Volume2"] = "not_allowed"
            self.assertEqual(compare(look(before), look(now))["blind"],
                             [{"area": "folders", "when": side, "why": "not_allowed", "name": "Volume2"}])

    def test_present_never_exceeds_called(self):
        for nas in (everyday(), after_update(everyday())):
            result = compare(look(everyday()), look(copy.deepcopy(nas)))
            self.assertLessEqual(result["present"], result["called"])


if __name__ == "__main__":
    unittest.main()
