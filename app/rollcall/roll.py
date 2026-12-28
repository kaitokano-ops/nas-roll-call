"""Take the roll: look at the NAS once and write down who is there.

``take_roll`` returns plain data (it can be saved as JSON). Each area of the
roll has one of three results:

* ``ok``          the area was read, ``items`` holds what was found
* ``absent``      the NAS does not have this (for example no Docker)
* ``unreadable``  the area could not be read, ``why`` says in one word why

An area that is ``unreadable`` is never treated as empty.
"""

import json
import re

from . import APP_ID, VERSION
from .host import Unreadable, VOLUME

SCHEMA = 1
OWN_UNIT = APP_ID + ".service"

# Order in which the areas are read. Services come late because ports need the
# owners found there.
AREAS = (
    "volumes",
    "raid",
    "folders",
    "apps",
    "services",
    "ports",
    "containers",
    "network",
    "sharing",
    "ssh",
    "firewall",
)

# Services that start and end by themselves all the time. Their absence says
# nothing about the health of the NAS.
PASSING = re.compile(
    r"^(user@|user-runtime-dir@|session-|getty@|serial-getty@|container-getty@|run-|"
    r"systemd-(ask-password|backlight|binfmt|coredump|fsck|hostnamed|hwdb|initctl|"
    r"journal-flush|localed|machine-id|modules-load|quotacheck|random-seed|remount-fs|"
    r"rfkill|suspend|sysctl|sysusers|timedated|tmpfiles|udev-settle|udev-trigger|update)|"
    r"apt-|dpkg-|packagekit|fwupd|polkit|udisks2|emergency|rescue|initrd|plymouth|"
    r"logrotate|man-db|motd|e2scrub|fstrim|phpsessionclean|sysstat)"
)

# Network cards made by software (containers, virtual machines, tunnels). Their
# addresses are not the address of the NAS in the home network.
MADE_BY_SOFTWARE = re.compile(
    r"^(lo|docker|br-|veth|virbr|vnet|vboxnet|tap|tun|tnas|ppp|wg|tailscale|zt|cni|flannel|ifb|dummy|sit|gre)"
)

# Words in the mount table for a file system that takes no more changes.
CLOSED = frozenset(("ro", "emergency_ro", "shutdown"))

APP_FOLDER = re.compile(r"/(?:usr/local|Volume\d+/@apps)/([a-z][a-z0-9_.+-]*)(?:/|\s|$)", re.I)


def take_roll(host, reason, note=""):
    """Look at every area once. Never raises because of the NAS."""
    system = read_system(host)
    roll = {
        "schema": SCHEMA,
        "app": VERSION,
        "taken_at": int(host.now()),
        "reason": reason,
        "note": note,
        "system": system,
        "areas": {},
    }
    for area in AREAS:
        try:
            result = READERS[area](host, roll["areas"])
        except Unreadable as error:
            result = {"status": "unreadable", "why": error.why, "items": {}}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            # The NAS answered in a form this app does not know.
            result = {"status": "unreadable", "why": "not_understood", "items": {}}
        roll["areas"][area] = result
    return roll


def ok(items, **more):
    result = {"status": "ok", "items": items}
    result.update(more)
    return result


# -- the system itself ---------------------------------------------------------


def read_system(host):
    system = {"boot_id": None, "uptime": None, "tos_version": None, "model": None}
    try:
        system["boot_id"] = host.read_text("/proc/sys/kernel/random/boot_id").strip() or None
    except Unreadable:
        pass
    try:
        system["uptime"] = int(float(host.read_text("/proc/uptime").split()[0]))
    except (Unreadable, ValueError, IndexError):
        pass
    try:
        info = json.loads(host.run(["tos", "info", "--json"], timeout=15))
        if isinstance(info, dict):
            for ours, theirs in (("tos_version", "tos_version"), ("model", "model")):
                value = info.get(theirs)
                if isinstance(value, str) and value.strip() not in ("", "-"):
                    system[ours] = value.strip()[:64]
    except (Unreadable, ValueError):
        pass
    return system


# -- volumes and disks -----------------------------------------------------------


def read_volumes(host, _areas):
    items = {}
    for line in host.read_text("/proc/self/mountinfo").splitlines():
        left, _, right = line.partition(" - ")
        fields, tail = left.split(), right.split()
        if len(fields) < 5 or len(tail) < 3:
            continue
        match = VOLUME.match(fields[4])
        if not match:
            continue
        # The sandbox of this app shows every place as read-only. The options of
        # the file system itself (the last field) tell the truth. New kernels have two
        # more words for a file system that gave up after errors.
        volume = {"fs": tail[0], "readonly": not CLOSED.isdisjoint(tail[2].split(","))}
        if tail[0] == "ext4":
            errors = _ext4_errors(host, fields[2])
            if errors is not None:
                volume["errors"] = errors
        try:
            total, free, number = host.space(fields[4])
            volume["total"], volume["free"] = total, free
            if number and tail[0] in ("btrfs", "ext4"):
                volume["fsid"] = "%x" % number
        except Unreadable as error:
            volume["space"] = error.why
        items[match.group(1)] = volume
    if not items:
        # This app itself lives on a volume, so "none" means "could not see".
        raise Unreadable("not_understood", "no volume in the mount table")
    return ok(items)


def _ext4_errors(host, number):
    """How many errors this file system ever had, or None when the NAS does not say.

    Newer kernels (6.1.140, 6.6.100, 6.12 and later) still call an ext4 volume writable
    after it gave up because of an error. Only this number tells.
    """
    try:
        disk = (host.link_target("/sys/dev/block/" + number) or "").rpartition("/")[2]
        return int(host.read_text("/sys/fs/ext4/%s/errors_count" % disk)) if disk else None
    except (Unreadable, ValueError):
        return None


def read_raid(host, _areas):
    items, name = {}, None
    text = host.read_text("/proc/mdstat")
    for line in text.splitlines():
        start = re.match(r"^(md\d+)\s*:\s*(\S+)\s+(?:\(\S+\)\s+)?(raid\d+|linear|jbod)?", line)
        if start:
            name = start.group(1)
            # md9 and md8 hold TOS itself and its swap space. They stretch over
            # empty disk bays too, so gaps in them are normal.
            if name in ("md8", "md9"):
                name = None
                continue
            items[name] = {"level": start.group(3) or "", "state": start.group(2)}
            continue
        if name is None:
            continue
        count = re.search(r"\[(\d+)/(\d+)\]\s*\[[U_]+\]", line)
        if count:
            items[name]["want"], items[name]["have"] = int(count.group(1)), int(count.group(2))
        work = re.search(r"(resync|recovery|reshape|check)\s*=\s*([\d.]+)%", line)
        if work:
            items[name]["work"] = work.group(1)
    return ok(items) if items else {"status": "absent", "items": {}}


def read_folders(host, areas):
    volumes = areas["volumes"]
    if volumes["status"] != "ok":
        raise Unreadable(volumes.get("why", "failed"))
    items, closed = {}, {}
    for volume in volumes["items"]:
        try:
            inside = host.folders("/" + volume)
        except Unreadable as error:
            closed[volume] = error.why
            continue
        if not inside and _own_volume(host) == volume:
            # Our own program folder is in there. "Empty" cannot be true.
            closed[volume] = "not_understood"
            continue
        for name in inside:
            if name[:1] not in "@.#$" and name != "lost+found":
                items[volume + "/" + name] = {}
    if closed and len(closed) == len(volumes["items"]):
        raise Unreadable(sorted(closed.values())[0])
    return ok(items, closed=closed)


def _own_volume(host):
    try:
        target = host.link_target("/usr/local/" + APP_ID) or ""
    except Unreadable:
        return None
    match = re.match(r"^/(Volume\d+)/", target)
    return match.group(1) if match else None


# -- apps, services, ports, containers --------------------------------------------


def read_apps(host, _areas):
    """Installed apps, seen by the links that TOS makes in /usr/local.

    Only the names and the targets of the links are read, never a file of
    another app.
    """
    items = {}
    for name in host.names("/usr/local"):
        try:
            target = host.link_target("/usr/local/" + name)
        except Unreadable:
            continue
        match = re.match(r"^/(Volume\d+)/@apps/([^/]+)/?$", target or "")
        if match:
            items[name] = {"volume": match.group(1)}
            there = host.folder_there(target)
            if there is False:
                items[name]["files"] = "missing"
    if APP_ID not in items:
        raise Unreadable("not_understood", "this app does not find itself")
    del items[APP_ID]
    try:
        listing = host.run(["dpkg-query", "-W", "-f", "${Package}\\t${Version}\\n"])
        for line in listing.splitlines():
            package, _, version = line.partition("\t")
            if package in items and version:
                items[package]["version"] = version.strip()[:64]
    except Unreadable:
        pass
    return ok(items)


SHOW = ["Id", "MainPID", "ControlGroup", "LoadState", "ActiveState", "SubState", "UnitFileState",
        "FragmentPath", "SourcePath", "WorkingDirectory", "ExecStart",
        "TriggeredBy", "ExecMainCode", "ExecMainStatus", "ExecMainStartTimestampMonotonic"]
DOCKER = re.compile(r"^docker(d|-?engine)?\.service$", re.I)


def read_services(host, areas):
    """System services. Without --all, systemctl leaves out all that do not run."""
    text = host.run(
        ["systemctl", "show", "*.service", "--all", "--no-pager", "-p", ",".join(SHOW)], timeout=20
    )
    apps = areas["apps"]["items"] if areas["apps"]["status"] == "ok" else {}
    items, resting, on_call = {}, [], []
    for block in re.split(r"\n\s*\n", text):
        unit = dict(line.partition("=")[::2] for line in block.splitlines() if "=" in line)
        name = unit.get("Id", "")
        if not name.endswith(".service") or name == OWN_UNIT or PASSING.match(name):
            continue
        if unit.get("LoadState") not in ("loaded", None):
            continue
        state = _state(unit)
        if state == "off" and unit.get("UnitFileState") not in ("enabled", "generated"):
            resting.append(name)  # not running and not meant to run: nothing to call
            if unit.get("TriggeredBy") and unit.get("UnitFileState") in ("static", "indirect"):
                on_call.append(name)
            continue
        item = {"state": state}
        app = _app_of(name[: -len(".service")], unit, apps)
        if state == "off" and not app and not DOCKER.match(name) and _on_call(unit):
            on_call.append(name)
            continue
        if app:
            item["app"] = app
        uid = _uid(host, unit) if state == "running" else 0
        if uid:
            item["uid"] = uid
        # The start time of its process, for the engine only. What Linux starts on demand
        # has another process each time, and that is fine.
        begun = unit.get("ExecMainStartTimestampMonotonic", "0")
        if begun not in ("", "0") and (app or DOCKER.match(name) or not unit.get("TriggeredBy")):
            item["begun"] = begun
        items[name] = item
    if not items:
        raise Unreadable("not_understood", "no service in the answer")
    return ok(items, resting=sorted(resting), on_call=sorted(on_call))


def _on_call(unit):
    """Linux starts it when somebody needs it, and it went to rest by itself.

    A service that ought to run but was not started at all since power-on is not
    meant: that one is missing.
    """
    ended_well = (unit.get("ExecMainCode"), unit.get("ExecMainStatus")) == ("1", "0")
    return bool(unit.get("TriggeredBy")) and ended_well


def _state(unit):
    active, sub = unit.get("ActiveState", ""), unit.get("SubState", "")
    if active in ("active", "reloading"):
        return "running" if sub == "running" else "done"
    if active == "failed":
        return "failed"
    if active == "activating":
        return "starting"
    return "off"


def _app_of(short, unit, apps):
    """The app a service belongs to.

    The unit file is often a link in /etc, and then only the folder and the
    command of the service say whose it is. The command can hold secrets. It is
    searched here and never kept.
    """
    if short in apps:
        return short
    for field in ("FragmentPath", "SourcePath", "WorkingDirectory", "ExecStart"):
        for match in APP_FOLDER.finditer(unit.get(field, "")):
            if match.group(1) in apps:
                return match.group(1)
    return None


def _uid(host, unit):
    """Account number of a running service. 0 (the system) is not useful."""
    pid, group = unit.get("MainPID", "0"), unit.get("ControlGroup", "")
    if pid.isdigit() and pid != "0":
        return _owner_of(host, pid)
    # Services made from an old start script have no main process. Then all their
    # processes are asked, and the one account that is not the system counts.
    if not group.startswith("/") or ".." in group:
        return 0
    for place in ("/sys/fs/cgroup", "/sys/fs/cgroup/systemd"):
        try:
            pids = host.read_text(place + group + "/cgroup.procs").split()
        except Unreadable:
            continue
        found = {_owner_of(host, one) for one in pids[:50] if one.isdigit()} - {0}
        return found.pop() if len(found) == 1 else 0
    return 0


def _owner_of(host, pid):
    try:
        return host.owner("/proc/" + pid)
    except Unreadable:
        return 0


def read_ports(host, areas):
    """Doors (TCP ports) that the NAS holds open for other devices."""
    try:
        first_random = int(host.read_text("/proc/sys/net/ipv4/ip_local_port_range").split()[0])
    except (Unreadable, ValueError, IndexError):
        first_random = 32768
    owners = _owners(areas["services"])
    items, answers = {}, 0
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = host.read_text(path).splitlines()[1:]
        except Unreadable:
            continue
        answers += 1
        for line in lines:
            fields = line.split()
            if len(fields) < 8 or fields[3] != "0A":
                continue
            address, _, port = fields[1].rpartition(":")
            port = int(port, 16)
            if port >= first_random or _only_inside(address):
                continue
            uid = int(fields[7])
            item = {"uid": uid}
            if uid in owners:
                item["service"] = owners[uid]
            items[str(port)] = item
    if not answers:
        raise Unreadable("failed", "/proc/net/tcp")
    if not items:
        # The page of TOS itself answers on a port, so "none" cannot be true.
        raise Unreadable("not_understood", "no open port")
    return ok(items, below=first_random)


def _only_inside(address):
    if len(address) == 8:
        return address.endswith("7F")
    return address in (
        "00000000000000000000000001000000",  # ::1
    ) or (address.startswith("0000000000000000FFFF0000") and address.endswith("7F"))


def _owners(services):
    """Account number -> service, only where one account has one service."""
    seen = {}
    for name, item in services["items"].items():
        if item.get("uid"):
            seen.setdefault(item["uid"], []).append(name)
    return {uid: names[0] for uid, names in seen.items() if len(names) == 1}


CONTAINER_PLACES = (
    ("/sys/fs/cgroup/system.slice", re.compile(r"^docker-([0-9a-f]{64})\.scope$")),
    ("/sys/fs/cgroup/docker", re.compile(r"^([0-9a-f]{64})$")),
    ("/sys/fs/cgroup/systemd/docker", re.compile(r"^([0-9a-f]{64})$")),
    ("/sys/fs/cgroup/pids/docker", re.compile(r"^([0-9a-f]{64})$")),
)


def read_containers(host, areas):
    """Running containers, counted by the groups the kernel keeps for them.

    This needs no access to Docker. It also means that only the short number of
    a container is known, not its name.
    """
    services = areas["services"]
    if services["status"] != "ok":
        raise Unreadable(services.get("why", "failed"))
    engine = next((n for n in services["items"] if DOCKER.match(n)), None)
    if engine is None:
        # Switched off, or not even loaded: TOS then shows "Enable" in App Center.
        apps = areas["apps"]
        if any(DOCKER.match(n) for n in services.get("resting", [])) or any(
                n.lower().startswith("docker") for n in apps["items"]):
            return ok({}, engine_running=False)
        return {"status": "absent", "items": {}}
    if services["items"][engine]["state"] != "running":
        return ok({}, engine=engine, engine_running=False)
    items, looked, reason = {}, False, "not_there"
    for place, pattern in CONTAINER_PLACES:
        try:
            names = host.names(place)
        except Unreadable as error:
            reason = error.why if error.why != "not_there" else reason
            continue
        looked = True
        for name in names:
            match = pattern.match(name)
            if match:
                items[match.group(1)[:12]] = {}
    # With the older control groups Docker makes its folder only for the first container.
    if not looked and reason != "not_there":
        raise Unreadable(reason)
    if not items:
        # Docker runs, but no container can be seen. It may have none, or this
        # NAS keeps them somewhere else. Both look the same from here.
        raise Unreadable("maybe_none")
    return ok(items, engine=engine, engine_running=True)


# -- network and file services -----------------------------------------------------


def read_network(host, _areas):
    networks, gateway = [], None
    for line in host.read_text("/proc/net/route").splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8:
            continue
        card, goal, via, mask = fields[0], _number(fields[1]), _number(fields[2]), _number(fields[7])
        if MADE_BY_SOFTWARE.match(card):
            continue
        if goal == 0 and mask == 0:
            gateway = gateway or _dotted(via)
        elif mask:
            networks.append((goal, mask, card))
    items = {}
    for address in _own_addresses(host.read_text("/proc/net/fib_trie")):
        for goal, mask, card in networks:
            if address & mask == goal:
                items[_dotted(address)] = {"card": card}
                break
    if not items:
        raise Unreadable("not_understood", "no address found")
    return ok(items, gateway=gateway)


def _number(little_endian_hex):
    return int.from_bytes(bytes.fromhex(little_endian_hex), "little")


def _dotted(number):
    return ".".join(str(number >> shift & 255) for shift in (24, 16, 8, 0))


def _own_addresses(text):
    found, last = set(), None
    for line in text.splitlines():
        leaf = re.search(r"\|--\s+(\d+)\.(\d+)\.(\d+)\.(\d+)", line)
        if leaf:
            parts = [int(part) for part in leaf.groups()]
            last = parts[0] << 24 | parts[1] << 16 | parts[2] << 8 | parts[3]
        elif last is not None and re.search(r"/32\s+host\s+LOCAL", line) and last >> 24 != 127:
            found.add(last)
    return sorted(found)


def read_sharing(host, _areas):
    answer = json.loads(host.run(["tos", "fileservice", "status", "--json"], timeout=15))
    items = {}
    for row in answer:
        name = str(row["service_name"]).strip().lower()[:32]
        items[name] = {"on": _yes(row.get("enabled")), "running": row.get("status") == "running"}
        port = str(row.get("port", "")).strip()
        if port.isdigit():
            items[name]["port"] = int(port)
    if not items:
        raise Unreadable("not_understood")
    return ok(items)


def read_ssh(host, _areas):
    answer = json.loads(host.run(["tos", "ssh", "status", "--json"], timeout=15))
    return ok({"ssh": {"on": _yes(answer["enabled"]), "port": int(answer.get("port") or 0)}})


def read_firewall(host, _areas):
    answer = json.loads(host.run(["tos", "firewall", "status", "--json"], timeout=15))
    return ok({"firewall": {"on": _yes(answer["enabled"])}})


def _yes(value):
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "enabled", "on", "yes", "1"):
        return True
    if text in ("false", "disabled", "off", "no", "0"):
        return False
    raise ValueError(text)


READERS = {
    "volumes": read_volumes,
    "raid": read_raid,
    "folders": read_folders,
    "apps": read_apps,
    "services": read_services,
    "ports": read_ports,
    "containers": read_containers,
    "network": read_network,
    "sharing": read_sharing,
    "ssh": read_ssh,
    "firewall": read_firewall,
}


# -- from looks to a list that can be trusted --------------------------------------------

UNKNOWN = object()          # the look could not see this
MISSING = object()          # the look saw that it is not there
RESTLESS = ("free", "uid", "space", "work", "errors")   # changes all the time, or only with an account
WINDOW = 6                  # looks that must agree before something leaves the list


def fill_gaps(roll, last):
    """Use what the last list knew where this look could not see anything.

    That goes for whole areas and for a single volume that was too slow.
    """
    result = json.loads(json.dumps(roll))
    for short_lived in ("resting", "on_call"):
        result["areas"]["services"].pop(short_lived, None)
    if last:
        for area, content in result["areas"].items():
            old = last["areas"].get(area)
            if _blind(content) and old:
                result["areas"][area] = old
            elif content["status"] == "ok" and old and old["status"] == "ok":
                _fill_volumes(area, content, old["items"])
                # Whose a port or a service is, can only be seen together with these.
                if area == "ports" and _blind(roll["areas"]["services"]):
                    _fill_owner(content["items"], old["items"], "service")
                if area == "services" and _blind(roll["areas"]["apps"]):
                    _fill_owner(content["items"], old["items"], "app")
        for name in ("tos_version", "model"):
            result["system"][name] = result["system"].get(name) or last["system"].get(name)
    return result


def _fill_owner(items, known, fact):
    for name, item in items.items():
        if fact not in item and fact in known.get(name, {}):
            item[fact] = known[name][fact]


def _fill_volumes(area, content, known):
    if area == "volumes":
        for name, item in content["items"].items():
            was = known.get(name, {})
            if "space" in item and "total" in was:
                del item["space"]
                item.update({k: was[k] for k in ("total", "free", "fsid") if k in was})
    if area == "folders":
        for volume in list(content.get("closed", {})):
            inside = {name: item for name, item in known.items() if name.startswith(volume + "/")}
            if inside:
                content["items"].update(inside)
                del content["closed"][volume]


def careful(last, looks):
    """The next automatic list, made from the last list and the latest looks.

    New things go on the list when two looks saw them the same way. Things leave
    the list, or change on it, only when none of the last six looks (about an
    hour) saw them as they were. Otherwise one look during an update, while apps
    are stopped, would replace the good list, and nobody would notice later what
    did not come back.
    """
    new = looks[-1]
    result = fill_gaps(new, last)
    for area, content in result["areas"].items():
        old, seen = last["areas"].get(area), new["areas"][area]
        gone_dark = old and old["status"] == "ok" and content["status"] != "ok"
        if gone_dark and not _lasted(looks, lambda look, a=area: look["areas"][a]["status"] == "ok"
                                     or _blind(look["areas"][a])):
            result["areas"][area] = old
            continue
        if content["status"] != "ok" or seen["status"] != "ok":
            continue
        known = old["items"] if old and old["status"] == "ok" else {}
        items = {}
        for name, item in content["items"].items():
            if name in known and _core(known[name]) == _core(item):
                items[name] = item
            elif name not in known and len(looks) > 1 and _same(_value(looks[-2], area, name), item):
                items[name] = item
        for name, item in known.items():
            if name not in items:
                kept = not _lasted(looks, lambda look, n=name, i=item: _keeps(_value(look, area, n), i))
                if kept:
                    items[name] = item
                elif name in content["items"]:
                    items[name] = content["items"][name]
        if area == "containers" and known:
            items = _containers(known, content["items"], looks)
        if content["items"] and not items and old and old["status"] != "ok":
            result["areas"][area] = old     # seen only once so far
            continue
        content["items"] = items
        for key in ("gateway", "engine_running"):
            if old and old["status"] == "ok" and old.get(key) != content.get(key) and not _lasted(
                    looks, lambda look, a=area, k=key, v=old.get(key): look["areas"][a].get(k) == v
                    or _blind(look["areas"][a])):
                content[key] = old.get(key)
    return result


def _containers(old, new, looks):
    """Containers get new numbers when they are updated, so here the count decides."""
    if len(looks) > 1 and looks[-2]["areas"]["containers"]["status"] == "ok":
        new = {n: i for n, i in new.items() if n in looks[-2]["areas"]["containers"]["items"]}
    if len(new) >= len(old) or _lasted(
            looks, lambda look: _blind(look["areas"]["containers"]) or len(look["areas"]["containers"]["items"]) >= len(old)):
        return new
    return old


def _lasted(looks, as_before):
    """True when the full window of looks agrees that it is not as before."""
    return len(looks) >= WINDOW and not any(as_before(look) for look in looks[-WINDOW:])


def _blind(content):
    """The look could not see this area. "Docker runs, but maybe without containers" is an answer."""
    return content["status"] == "unreadable" and content.get("why") != "maybe_none"


def _value(look, area, name):
    content = look["areas"][area]
    if _blind(content):
        return UNKNOWN
    if area == "folders" and name.partition("/")[0] in content.get("closed", {}):
        return UNKNOWN
    return content["items"].get(name, MISSING)


def _keeps(value, item):
    return value is UNKNOWN or _same(value, item)


def _same(value, item):
    return value is not UNKNOWN and value is not MISSING and _core(value) == _core(item)


def _core(item):
    return {k: v for k, v in item.items() if k not in RESTLESS}


def face(roll):
    """The part of a roll that matters when asking "is this still the same?"."""
    areas = {}
    for area, content in roll["areas"].items():
        if content["status"] != "ok":
            areas[area] = content["status"]
            continue
        items = {name: _core(item) for name, item in content["items"].items()}
        areas[area] = [items, content.get("gateway"), content.get("engine_running")]
    return json.dumps([roll["system"].get("tos_version"), areas], sort_keys=True)
