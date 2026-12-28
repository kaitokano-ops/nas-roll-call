"""Put two rolls side by side and say what is different.

The result is plain data. The words for the screen live in the web page, so
that every language says the same thing.

Levels:

* ``alarm``  data may be at risk
* ``check``  something that worked before does not answer now
* ``note``   different or new, usually harmless

Changes that very likely have one common cause are put under that cause
(``under`` holds the key of the parent), so one stopped app is one line and not
ten.
"""

from . import APP_ID
from .roll import DOCKER

DISK_LOW = 0.05
GB = 10 ** 9

# How many disks a group can lose and still hold its files. Other kinds: unknown.
DOWN = ("stopped", "looping")       # a service that is of no use now
MAY_LOSE = {"raid1": None, "raid4": 1, "raid5": 1, "raid6": 2, "raid10": 1}

# What the owner should look at first.
FIRST = ("volumes", "raid", "services", "apps", "containers", "network", "sharing",
         "folders", "ports", "ssh", "firewall")

# Ports that TOS 7 itself is known to use. Sources are listed in docs/RULES.md.
TOS_PORTS = {
    22: "SSH", 9222: "SSH", 5443: "TOS", 6443: "TOS", 8181: "TOS", 8989: "TOS",
    80: "TOS", 443: "TOS", 5050: "TOS",
}


def compare(before, now):
    work = _Comparison(before, now)
    for step in (
        work.volumes,
        work.raid,
        work.apps,
        work.services,
        work.containers,
        work.sharing,
        work.ssh,
        work.ports,
        work.folders,
        work.network,
        work.firewall,
    ):
        step()
    work.gather()
    order = {"alarm": 0, "check": 1, "note": 2}
    work.changes.sort(key=lambda c: (order[c["level"]], FIRST.index(c["area"]), c["key"]))
    return {
        "before_at": before["taken_at"],
        "now_at": now["taken_at"],
        "from_version": before["system"].get("tos_version"),
        "to_version": now["system"].get("tos_version"),
        "changes": work.changes,
        "present": work.present,
        "called": work.called,
        "blind": work.blind,
    }


class _Comparison:
    def __init__(self, before, now):
        self.before, self.now = before["areas"], now["areas"]
        old, new = before["system"].get("tos_version"), now["system"].get("tos_version")
        self.updated = bool(old and new and old != new)
        self.changes, self.blind = [], []
        self.present, self.called = 0, 0
        self.engine_down = None
        self.renamed = {}       # old volume name -> new name of the same disk
        self.unsure = {}        # old volume whose disk nobody could find -> why
        self.strange = set()    # volumes of now that may be one of those

    # -- helpers ----------------------------------------------------------------

    def both(self, area):
        """The items of one area in both rolls, or None when one is not known."""
        one = self.before.get(area) or {"status": "unreadable", "why": "failed"}
        two = self.now.get(area) or {"status": "unreadable", "why": "failed"}
        if one["status"] == "absent" and two["status"] == "absent":
            return None
        for when, roll in (("before", one), ("now", two)):
            if roll["status"] == "unreadable":
                self.blind.append({"area": area, "when": when, "why": roll.get("why", "failed")})
                return None
        return one.get("items", {}), two.get("items", {})

    def add(self, area, name, kind, level, hint=None, under=None, **facts):
        change = {
            "key": "%s:%s:%s" % (area, name, kind),
            "area": area,
            "name": name,
            "kind": kind,
            "level": level,
            "facts": facts,
        }
        if hint:
            change["hint"] = hint
        if under:
            change["under"] = under
        self.changes.append(change)
        return change["key"]

    def answer(self, here):
        self.called += 1
        if here:
            self.present += 1

    def find(self, area, name, *kinds):
        for change in self.changes:
            if change["area"] == area and change["name"] == name and change["kind"] in kinds:
                return change["key"]
        return None

    # -- areas --------------------------------------------------------------------

    def volumes(self):
        pair = self.both("volumes")
        if not pair:
            return
        old, new = pair
        for when, items in (("before", old), ("now", new)):
            for name, item in sorted(items.items()):
                if "space" in item:
                    self.blind.append({"area": "volumes", "when": when, "why": item["space"], "name": name})
        where = {v["fsid"]: name for name, v in new.items() if v.get("fsid")}
        self.renamed = {name: where[was["fsid"]] for name, was in old.items()
                        if where.get(was.get("fsid"), name) != name}
        taken = set(self.renamed.values())
        # Names have changed, and a disk did not tell its number: then nobody knows which
        # disk is where, and nothing is said about the folders. An old name that is missing
        # is called "not there" all the same: that is true, and a false alarm for ten
        # minutes is better than silence about a dead disk.
        why = next((v["space"] for items in (new, old) for _, v in sorted(items.items()) if "space" in v), None)
        numbers = {v["fsid"] for v in old.values() if v.get("fsid")}
        if why and (set(old) != set(new) or any(
                v.get("fsid") and new[n].get("fsid") and v["fsid"] != new[n]["fsid"] for n, v in old.items())):
            self.unsure = {name: why for name, was in old.items() if was.get("fsid") not in where}
            # A volume of now can be one of them only when its number or theirs is not known.
            blank = any(not old[name].get("fsid") for name in self.unsure)
            self.strange = {name for name, has in new.items() if self.unsure
                            and has.get("fsid") not in numbers and (blank or not has.get("fsid"))}
        for name, was in old.items():
            has, new_name = new.get(name), self.renamed.get(name)
            maybe = sorted(n for n in self.strange - set(old) if "space" in was or "space" in new[n])
            if has is None:
                self.answer(bool(new_name))
                if new_name:
                    self.add("volumes", name, "renamed", "check", "volume_renamed", now=new_name)
                elif maybe:
                    self.add("volumes", name, "gone", "alarm", "volume_maybe", maybe=maybe[0])
                    continue
                else:
                    self.add("volumes", name, "gone", "alarm", "volume_gone")
                    continue
                self._health(new_name, was, new[new_name])
                continue
            if was.get("fsid"):
                swapped = has.get("fsid") and was["fsid"] != has["fsid"]
            else:
                swapped = name in taken     # the disk of another old volume is there now
            self.answer(not swapped or bool(new_name))
            if swapped:
                self.add("volumes", name, "other_disk", "alarm", "volume_swapped", moved_to=new_name)
                if new_name:
                    self._health(new_name, was, new[new_name])
                continue
            self._health(name, was, has)
        for name in new:
            if name not in old and name not in self.renamed.values():
                self.add("volumes", name, "new", "note")

    def _health(self, name, was, has):
        """The same disk before and now, whatever its name is.

        Two old volumes can lead to the same new one, so each thing is said only once.
        """
        def fresh(kind):
            return not self.find("volumes", name, kind)
        if has["readonly"] and not was["readonly"] and fresh("readonly"):
            self.add("volumes", name, "readonly", "alarm", "volume_readonly")
        elif "errors" in was and has.get("errors", 0) > was["errors"] and fresh("errors"):
            self.add("volumes", name, "errors", "alarm", "volume_errors")
        if was.get("total") and has.get("total"):
            left_was, left_has = was["free"] / was["total"], has["free"] / has["total"]
            if left_has < DISK_LOW <= left_was and fresh("nearly_full"):
                self.add("volumes", name, "nearly_full", "check", "volume_full",
                         free=_rough(has["free"]))
            if abs(was["total"] - has["total"]) > was["total"] * 0.01 and fresh("size"):
                self.add("volumes", name, "size", "note", was=was["total"], now=has["total"])

    def raid(self):
        pair = self.both("raid")
        if not pair:
            return
        old, new = pair

        # The numbers of the disk groups can change at a restart (md0, md127). So
        # each group looks for its partner by kind and size first, by name last.
        left = dict(old)

        def distance(item, name, other):
            was = left[other]
            return (was.get("level") != item.get("level"), was.get("want") != item.get("want"),
                    other != name, abs(_short(was) - _short(item)), other)

        # A group that did not start tells neither its kind nor its size, so it chooses last.
        for name, item in sorted(new.items(), key=lambda pair: (pair[1].get("state") == "inactive", pair[0])):
            partner = min(left, key=lambda other: distance(item, name, other), default=None)
            was = left.pop(partner) if partner else {}
            if was.get("level") and item.get("level") and was["level"] != item["level"]:
                left[partner], was = was, {}
            if item.get("state") == "inactive" and was.get("state") != "inactive":
                self.add("raid", name, "inactive", "alarm", "raid_broken")
            elif item.get("state") == "broken" and was.get("state") != "broken":
                # Linux keeps the last disk in the count, so the count says nothing here.
                self.add("raid", name, "broken", "alarm", "raid_broken")
            elif _short(item) > _short(was):
                can_lose = MAY_LOSE.get(item.get("level"), 0)
                if can_lose is None:
                    can_lose = item["want"] - 1
                self.add("raid", name, "disk_missing", "alarm",
                         "raid_short" if _short(item) <= can_lose else "raid_broken",
                         want=item["want"], have=item["have"])
            if item.get("work") and not was.get("work"):
                self.add("raid", name, "working", "note", "raid_working", work=item["work"])
        volume = next((c["key"] for c in self.changes if c["area"] == "volumes" and c["kind"] == "gone"), None)
        for name in sorted(left):
            self.add("raid", name, "gone", "alarm", "volume_gone", under=volume)

    def apps(self):
        pair = self.both("apps")
        if not pair:
            return
        old, new = pair
        for name, was in old.items():
            has = new.get(name)
            volume = self.find("volumes", was.get("volume"), "gone", "other_disk")
            home = self.renamed.get(was.get("volume"), was.get("volume"))
            if has is None:
                self.answer(False)
                self.add("apps", name, "gone", "check", "app_gone", under=volume)
            elif has.get("files") == "missing" and was.get("files") != "missing":
                self.answer(False)
                self.add("apps", name, "files_gone", "check", "app_files_gone",
                         under=volume or self.find("volumes", was.get("volume"), "renamed"))
            else:
                self.answer(True)
                # A link can keep the old name of a volume. That is no move.
                if has.get("volume") not in (home, was.get("volume")):
                    self.add("apps", name, "moved", "check", "app_moved", under=volume,
                             was=was.get("volume"), now=has.get("volume"))
                if was.get("version") and has.get("version") and was["version"] != has["version"]:
                    self.add("apps", name, "version", "note", was=was["version"], now=has["version"])
        for name in new:
            if name not in old:
                self.add("apps", name, "new", "note")

    def services(self):
        pair = self.both("services")
        if not pair:
            return
        old, new = pair
        resting = set(self.now["services"].get("resting", []))
        on_call = set(self.now["services"].get("on_call", []))
        for name, was in old.items():
            has = new.get(name)
            # What started and ended again and again was there. It is missed when it is off now.
            off = was["state"] == "looping" and (not has or has["state"] == "off")
            if was["state"] != "running" and not off:
                if was["state"] != "failed" and has and has["state"] == "failed":
                    app = was.get("app")
                    self.add("services", name, "failed", "check", "service_failed", app=app,
                             under=app and self.find("apps", app, "gone", "files_gone"))
                continue
            app = was.get("app")
            if not has and not app and name in on_call:
                continue  # it ran while the list was made, and rests until somebody needs it
            here = bool(has) and has["state"] == "running"
            self.answer(here)
            if here:
                continue
            state = has["state"] if has else "off" if name in resting else "not_loaded"
            hint = self._stopped_hint(name, app)
            if state == "looping":
                self.add("services", name, "looping", "check", "app_looping" if app else "service_failed", app=app,
                         under=app and self.find("apps", app, "gone", "files_gone"))
            elif state == "not_loaded" and self.updated and hint == "service_stopped":
                # A new TOS version may rename or drop its own services.
                self.add("services", name, "dropped", "note", "service_dropped")
            else:
                self.add("services", name, "stopped", "check", hint, app=app, state=state,
                         under=app and self.find("apps", app, "gone", "files_gone"))
        for name, was in old.items():
            # Services that do one thing at the start and then count as active.
            app, has = was.get("app"), new.get(name)
            if was["state"] != "done" or not app or (has and has["state"] == "failed"):
                continue
            here = bool(has) and has["state"] != "off"
            self.answer(here)
            if not here:
                main = next((c["key"] for c in self.changes if c["area"] == "services"
                             and c["kind"] in DOWN and c["facts"].get("app") == app), None)
                self.add("services", name, "stopped", "check", self._stopped_hint(name, app), app=app,
                         state="off", under=self.find("apps", app, "gone", "files_gone") or main)
        for name, has in new.items():
            if has["state"] == "running" and (old.get(name) or {}).get("state") != "running":
                self.add("services", name, "started", "note", app=has.get("app"))

    @staticmethod
    def _stopped_hint(name, app):
        low = name.lower()
        if low.startswith("docker"):
            return "docker_stopped"
        if "php" in low:
            return "php_stopped"
        return "app_stopped" if app else "service_stopped"

    def containers(self):
        one, two = self.before.get("containers"), self.now.get("containers")
        # A Docker that starts and ends again and again can be up just now.
        self.engine_down = next((c["key"] for c in self.changes if c["area"] == "services"
                                 and c["kind"] == "looping" and DOCKER.match(c["name"])), None)
        if two and (two["status"] == "absent" or two.get("engine_running") is False):
            # Docker itself is off. That is the one line, and all else hangs on it.
            self.engine_down = next((c["key"] for c in self.changes if c["area"] == "services"
                                     and c["kind"] in DOWN and DOCKER.match(c["name"])), None)
            count = len((one or {}).get("items", {}))
            if count:
                self.called += count
                self.add("containers", "docker", "all_stopped", "check", under=self.engine_down, count=count)
            return
        if (one and one["status"] == "ok" and one["items"]
                and two and two["status"] == "unreadable" and two.get("why") == "maybe_none"):
            # Containers could be seen on this NAS before, and now there is not one.
            self.called += len(one["items"])
            self.add("containers", "docker", "none_seen", "check", "containers_fewer", under=self.engine_down,
                     was=len(one["items"]), now=0, numbers=sorted(one["items"]))
            return
        pair = self.both("containers")
        if not pair:
            return
        old, new = pair
        gone = sorted(set(old) - set(new))
        fresh = sorted(set(new) - set(old))
        # An updated container gets a new number. As many new ones as missing
        # ones most likely means "replaced".
        replaced = min(len(gone), len(fresh))
        missing = len(gone) - replaced
        self.called += len(old)
        self.present += len(old) - missing
        if missing:
            self.add("containers", "docker", "fewer", "check", "containers_fewer", under=self.engine_down,
                     was=len(old), now=len(new), numbers=gone if not replaced else [])
        if replaced:
            self.add("containers", "docker", "replaced", "note", count=replaced)
        if len(fresh) > replaced:
            self.add("containers", "docker", "more", "note", count=len(fresh) - replaced)

    def ports(self):
        pair = self.both("ports")
        if not pair:
            return
        # Ports from this number upwards are given out at random and were left out. The
        # number is a setting of Linux and can change.
        below = min(self.before["ports"].get("below", 32768), self.now["ports"].get("below", 32768))
        old, new = ({p: i for p, i in items.items() if int(p) < below} for items in pair)
        if len(old) < len(pair[0]):
            self.blind.append({"area": "ports", "when": "now", "why": "random", "from": below})
        stopped = {}
        for change in self.changes:
            if change["area"] == "services" and change["kind"] in DOWN:
                stopped[change["name"]] = change["key"]
        known = self._ports_of_tos()
        for port, was in old.items():
            has = new.get(port)
            self.answer(has is not None)
            if has is None:
                owner = was.get("service")
                under = stopped.get(owner)
                maybe = False
                family = [] if owner else self._services_of(was.get("uid"))
                if not owner and port in known:
                    under = known[port]
                elif family:
                    under = next((stopped[name] for name in family if name in stopped), None)
                elif not owner and self.engine_down:
                    under, maybe = self.engine_down, True
                self.add("ports", port, "closed", "check", "port_closed", under=under,
                         service=owner, maybe=maybe, tos=TOS_PORTS.get(int(port)))
            elif self._other_owner(was, has):
                self.add("ports", port, "taken", "check", "port_taken",
                         was=was.get("service"), now=has.get("service"), tos=TOS_PORTS.get(int(port)))
        for port, has in new.items():
            if port not in old:
                self.add("ports", port, "opened", "note",
                         "port_tos" if int(port) in TOS_PORTS else None,
                         service=has.get("service"), tos=TOS_PORTS.get(int(port)))

    def _services_of(self, uid):
        """The services that ran under this account, when they all belong to one app."""
        items = self.before["services"]["items"] if self.before["services"]["status"] == "ok" else {}
        names = sorted(n for n, i in items.items() if uid and i.get("uid") == uid)
        apps = {items[n].get("app") for n in names}
        return names if len(apps) == 1 and None not in apps else []

    def _ports_of_tos(self):
        """Ports that surely belonged to a file service or SSH, with what changed there."""
        known = {}
        sharing, ssh = self.before.get("sharing") or {}, self.before.get("ssh") or {}
        for name, item in sharing.get("items", {}).items():
            if item["on"] and item["running"] and item.get("port"):
                known[str(item["port"])] = self.find("sharing", name, "off", "stopped", "port")
                if item["port"] == 445:
                    known["139"] = known["445"]
        login = ssh.get("items", {}).get("ssh")
        if login and login["on"] and login["port"]:
            known[str(login["port"])] = self.find("ssh", "ssh", "off", "port")
        return known

    @staticmethod
    def _other_owner(was, has):
        one, two = was.get("service"), has.get("service")
        if one and two:
            return one != two
        # Without names, only a change between "the system" and "an app account"
        # is certain. App accounts can get new numbers when TOS sets them up again.
        return (was.get("uid", 0) == 0) != (has.get("uid", 0) == 0)

    def folders(self):
        pair = self.both("folders")
        if not pair:
            return
        old, new = pair
        closed = {}
        once = {now: then for then, now in self.renamed.items()}
        # Volumes are compared by disk: the old names are first turned into the new ones.
        # When another disk now has the name of a lost one, the lost one gets a name of its own.
        names = {name: "lost " + name for name in self.renamed.values()}
        names.update(self.renamed)
        for name, why in sorted(self.unsure.items()):
            closed[names.get(name, name)] = why
            self.blind.append({"area": "folders", "when": "now", "why": why, "name": name})
        for when in ("now", "before"):
            roll = self.now if when == "now" else self.before
            for volume, why in sorted(roll["folders"].get("closed", {}).items()):
                if when == "before":
                    volume = names.get(volume, volume)
                if volume not in closed:
                    closed[volume] = why
                    entry = {"area": "folders", "when": when, "why": why, "name": volume.replace("lost ", "")}
                    if volume in once:
                        entry["was"] = once[volume]
                    self.blind.append(entry)

        def split(items, names):
            places = {}
            for path in items:
                volume, _, folder = path.partition("/")
                places.setdefault(names.get(volume, volume), set()).add(folder)
            return {volume: folders for volume, folders in places.items() if volume not in closed}

        was, has = split(old, names), split(new, {})
        once = {now: then for then, now in names.items()}
        for volume, folders in sorted(was.items()):
            label = once.get(volume, volume)
            lost = self.find("volumes", label, "gone", "other_disk")
            gone = sorted(folders - has.get(volume, set()))
            self.called += len(folders)
            self.present += len(folders) - len(gone)
            if len(gone) == len(folders) and len(gone) > 1:
                self.add("folders", label, "all_gone", "alarm", "folders_all_gone",
                         under=lost, count=len(gone))
                continue
            for folder in gone:
                # A folder of the same name that was there before is not the lost one.
                other = sorted(v for v, f in has.items()
                               if folder in f and folder not in was.get(v, set()) and v not in self.strange)
                self.add("folders", label + "/" + folder, "moved" if other else "gone", "check",
                         "folder_moved" if other else "folder_gone", under=lost,
                         folder=folder, volume=label, now=other[0] if other else None)
        for volume, folders in sorted(has.items()):
            if volume in self.strange:
                continue
            for folder in sorted(folders - was.get(volume, set())):
                twins = sorted(v for v, f in has.items() if folder in f and v != volume)
                if twins and any(folder in was.get(v, set()) for v in twins):
                    self.add("folders", volume + "/" + folder, "twice", "check", "folder_twice",
                             folder=folder, volume=volume, other=twins[0])
                elif not any(folder in f for f in was.values()):
                    self.add("folders", volume + "/" + folder, "new", "note", folder=folder, volume=volume)

    def network(self):
        pair = self.both("network")
        if not pair:
            return
        old, new = pair
        gone, fresh = sorted(set(old) - set(new)), sorted(set(new) - set(old))
        self.called += len(old)
        self.present += len(old) - len(gone)
        for address in list(gone):
            card = old[address].get("card")
            match = next((a for a in fresh if new[a].get("card") == card), None)
            if match is None and len(gone) == len(fresh) == 1:
                match = fresh[0]
            if match:
                fresh.remove(match)
                gone.remove(address)
                self.add("network", address, "address", "check", "address_changed", was=address, now=match)
        for address in gone:
            self.add("network", address, "address_gone", "check", "address_gone", was=address)
        for address in fresh:
            self.add("network", address, "address_new", "note", now=address)
        was, has = self.before["network"].get("gateway"), self.now["network"].get("gateway")
        if was and was != has:
            self.add("network", "gateway", "gateway", "note" if has else "check",
                     "gateway" if has else "gateway_gone",
                     was=was, now=has)

    def sharing(self):
        pair = self.both("sharing")
        if not pair:
            return
        old, new = pair
        for name, was in old.items():
            has = new.get(name)
            if was["on"] and was["running"]:
                here = bool(has) and has["on"] and has["running"]
                self.answer(here)
                if not here:
                    kind = "off" if not has or not has["on"] else "stopped"
                    self.add("sharing", name, kind, "check", "sharing_off")
                    continue
            if not has:
                continue
            if has["on"] and not was["on"]:
                self.add("sharing", name, "on", "note")
            if has["on"] and was["on"] and was.get("port") and has.get("port") and was["port"] != has["port"]:
                self.add("sharing", name, "port", "check", "sharing_port", was=was["port"], now=has["port"])

    def ssh(self):
        pair = self.both("ssh")
        if not pair:
            return
        was, has = pair[0]["ssh"], pair[1]["ssh"]
        if was["on"]:
            self.answer(has["on"])
        if was["on"] != has["on"]:
            self.add("ssh", "ssh", "on" if has["on"] else "off", "check",
                     "ssh_on" if has["on"] else "ssh_off")
        elif has["on"] and was["port"] and has["port"] and was["port"] != has["port"]:
            self.add("ssh", "ssh", "port", "check",
                     "ssh_port" if has["port"] == 9222 else "ssh_port_other", was=was["port"], now=has["port"])

    def firewall(self):
        pair = self.both("firewall")
        if not pair:
            return
        was, has = pair[0]["firewall"]["on"], pair[1]["firewall"]["on"]
        if was:
            self.answer(has)
        if was != has:
            self.add("firewall", "firewall", "on" if has else "off", "note" if has else "check",
                     None if has else "firewall_off")

    # -- last step ------------------------------------------------------------------

    def gather(self):
        """Every change hangs directly on its first cause, in one step."""
        self._families()
        by_key = {change["key"]: change for change in self.changes}
        for change in self.changes:
            seen, top = {change["key"]}, change.get("under")
            while top in by_key and by_key[top].get("under") and top not in seen:
                seen.add(top)
                top = by_key[top]["under"]
            if top in by_key and top not in seen:
                change["under"] = top
            else:
                change.pop("under", None)
        self.changes = [c for c in self.changes if c["name"] != APP_ID]

    def _families(self):
        """Several stopped services of one app, or of one TOS setting, are one line."""
        first = {}
        stopped = [c for c in self.changes if c["area"] == "services" and c["kind"] in DOWN + ("failed",)]
        for change in sorted(stopped, key=lambda c: ("under" in c, c["kind"] == "failed", not DOCKER.match(c["name"]),
                                                     not self._named_like_app(c), c["key"])):
            app = change["facts"].get("app")
            if app:
                main = first.setdefault(app, change["key"])
                if main != change["key"] and not change.get("under"):
                    change["under"] = main
                continue
            short = change["name"][:-len(".service")]
            cause = None
            if short in ("smbd", "nmbd"):
                cause = self.find("sharing", "smb", "off", "stopped")
            elif short in ("ssh", "sshd"):
                cause = self.find("ssh", "ssh", "off")
            if cause:
                change["under"] = cause

    @staticmethod
    def _named_like_app(change):
        return change["name"].lower() == "%s.service" % str(change["facts"].get("app")).lower()


def _rough(size):
    """Rounded down, so that a slowly changing number is not a new result each time."""
    step = GB if size >= GB else 10 ** max(0, len(str(size)) - 1)
    return size // step * step


def _short(item):
    """How many disks a group misses."""
    return max(0, item.get("want", 0) - item.get("have", 0))
