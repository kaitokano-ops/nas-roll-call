"""A make-believe NAS for tests and for the demo.

It answers with the same kinds of text a real system gives (mount table, port
table, systemctl, tos ...), so the reading code of the app is tested too.
All names, addresses and numbers are invented.
"""

import copy
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))

from rollcall.host import Unreadable  # noqa: E402

TB = 10 ** 12


def everyday():
    """A NAS on an ordinary day."""
    return {
        "version": "7.0.1536", "model": "F4-424 (demo)", "boot": "boot-1", "uptime": 900000,
        "volumes": {
            "Volume1": {"fs": "btrfs", "fsid": 0xA1, "total": 8 * TB, "free": 3 * TB, "ro": False},
            "Volume2": {"fs": "btrfs", "fsid": 0xB2, "total": 4 * TB, "free": 1 * TB, "ro": False},
        },
        "folders": {
            "Volume1": ["@apps", "public", "Photos", "Emby", "DockerAppData"],
            "Volume2": ["@apps", "Backup", "Films"],
        },
        "raid": {"md0": ["raid5", 4, 4], "md9": ["raid1", 72, 4], "md8": ["raid1", 72, 4]},
        "raid_state": {},      # disk group -> word of Linux, where it is not "active"
        "apps": {"nas-roll-call": "Volume1", "DockerEngine": "Volume1", "emby": "Volume1",
                 "jellyfin": "Volume1", "tailscale": "Volume1", "mariadb": "Volume2"},
        "versions": {"emby": "4.9.5.0", "jellyfin": "10.11.3", "tailscale": "1.92.1", "mariadb": "11.4.2"},
        # unit: [state, uid, app folder]. TOS puts all unit files in /etc, so only the
        # command shows the app. Units in "scripts" come from an old start script and
        # have no main process.
        "scripts": ["emby"],
        "sockets": ["avahi-daemon", "docker"],     # units that Linux can start on demand
        "static": [],          # units that only other units start
        "commands": {},        # unit -> command, where it is not the usual one
        "loops": [],           # units whose process ends all the time and is started again
        "begun": {},           # unit -> when its process was started, after a new start by hand
        "services": {
            "nas-roll-call": ["running", 1900, "nas-roll-call"],
            "docker": ["running", 0, "DockerEngine"],
            "emby": ["running", 1901, "emby"],
            "jellyfin": ["running", 1902, "jellyfin"],
            "tailscaled": ["running", 0, "tailscale"],
            "mariadb": ["running", 1903, "mariadb"],
            "nginx": ["running", 0, None],
            "smbd": ["running", 0, None],
            "nmbd": ["running", 0, None],
            "sshd": ["running", 0, None],
            "cron": ["running", 0, None],
            "php-fpm7.4": ["running", 0, None],
            "avahi-daemon": ["running", 110, None],
            "networking": ["exited", 0, None],
            "tos-old": ["dead", 0, None],
            "systemd-timedated": ["running", 0, None],
        },
        # port: [uid, only inside]
        "ports": {80: [0, 0], 443: [0, 0], 445: [0, 0], 139: [0, 0], 9222: [0, 0], 8181: [0, 0],
                  8096: [1902, 0], 8920: [1901, 0], 3306: [1903, 0], 8080: [0, 0], 9000: [0, 0],
                  8989: [0, 0], 7878: [0, 0], 631: [0, 1], 41233: [0, 0]},
        "containers": ["c1", "c2", "c3", "c4", "c5"],
        "docker_place": "/sys/fs/cgroup/system.slice",
        "addresses": {"eth0": ["192.168.1.20", "255.255.255.0"], "docker0": ["172.17.0.1", "255.255.0.0"],
                      "tnas0": ["10.99.3.2", "255.255.0.0"]},
        "gateway": "192.168.1.1",
        "sharing": {"smb": [True, True, "445"], "nfs": [False, False, "-"], "ftp": [False, False, "-"]},
        "ssh": [True, 9222],
        "firewall": True,
        "random_from": 32768,  # ports from here on are given out at random
        "broken": {},          # path or command -> reason
    }


def after_update(nas):
    """The same NAS after an update that did not go quite well."""
    nas = copy.deepcopy(nas)
    nas.update(version="7.0.1720", boot="boot-2", uptime=240)
    nas["services"]["docker"][0] = "dead"
    nas["containers"] = []
    for port in (8080, 9000, 7878):
        del nas["ports"][port]
    nas["services"]["emby"][0] = "failed"
    del nas["ports"][8920]
    nas["services"]["php-fpm7.4"][0] = "gone"
    nas["services"]["tos-msgbus"] = ["running", 0, None]
    nas["folders"]["Volume2"].append("Emby")
    nas["addresses"]["eth0"][0] = "192.168.1.82"
    nas["versions"]["jellyfin"] = "10.11.4"
    nas["broken"]["tos firewall"] = "failed"
    return nas


class FakeHost:
    def __init__(self, nas=None, clock=1_798_000_000):
        self.nas = nas or everyday()
        self.wall, self.mono = float(clock), 1000.0

    # -- time --

    def now(self):
        return self.wall

    def monotonic(self):
        return self.mono

    def pass_time(self, seconds):
        self.wall += seconds
        self.mono += seconds
        self.nas["uptime"] += seconds

    # -- files --

    def _check(self, key):
        why = self.nas["broken"].get(key)
        if why:
            raise Unreadable(why, key)

    def read_text(self, path):
        self._check(path)
        texts = {
            "/proc/sys/kernel/random/boot_id": lambda: self.nas["boot"] + "\n",
            "/proc/uptime": lambda: "%.2f 1.00\n" % self.nas["uptime"],
            "/proc/self/mountinfo": self._mounts,
            "/proc/mdstat": self._mdstat,
            "/proc/net/tcp": self._tcp,
            "/proc/net/tcp6": lambda: "  sl  local_address remote_address st\n",
            "/proc/sys/net/ipv4/ip_local_port_range": lambda: "%d\t60999\n" % self.nas["random_from"],
            "/proc/net/route": self._route,
            "/proc/net/fib_trie": self._trie,
        }
        if path.endswith("/cgroup.procs") and path.startswith("/sys/fs/cgroup/system.slice/"):
            pid = 100 + list(self.nas["services"]).index(path.split("/")[5][:-len(".service")])
            return "1\n%d\n%d\n" % (pid, pid)
        for number, volume in enumerate(self.nas["volumes"].values()):
            if "errors" in volume and volume["fs"] == "ext4":
                texts["/sys/fs/ext4/dm-%d/errors_count" % (47 + number)] = lambda v=volume: "%d\n" % v["errors"]
        if path not in texts:
            raise Unreadable("not_there", path)
        return texts[path]()

    def names(self, path):
        self._check(path)
        if path == "/usr/local":
            return sorted(list(self.nas["apps"]) + ["bin", "lib", "share"])
        if path == self.nas["docker_place"]:
            if self.nas["docker_place"].endswith("system.slice"):
                return ["cron.service"] + ["docker-%s.scope" % (c * 32)[:64] for c in self.nas["containers"]]
            return [(c * 32)[:64] for c in self.nas["containers"]]
        if path == "/sys/fs/cgroup/system.slice":
            return ["cron.service", "nginx.service"]
        raise Unreadable("not_there", path)

    def folders(self, path):
        self._check(path)
        return sorted(self.nas["folders"].get(path[1:], []))

    def link_target(self, path):
        self._check(path)
        name = path.rsplit("/", 1)[1]
        if path.startswith("/sys/dev/block/"):
            return "../../devices/virtual/block/dm-" + name.partition(":")[2]
        if name in self.nas["apps"]:
            return "/%s/@apps/%s" % (self.nas["apps"][name], name)
        return None

    def folder_there(self, path):
        return path.split("/")[1] in self.nas["volumes"]

    def owner(self, path):
        self._check(path)
        pid = int(path.rsplit("/", 1)[1])
        if pid == 1:
            return 0
        return list(self.nas["services"].values())[pid - 100][1]

    def space(self, path):
        self._check("space:" + path)
        volume = self.nas["volumes"][path[1:]]
        return volume["total"], volume["free"], volume["fsid"]

    # -- commands --

    def run(self, argv, timeout=10):
        self._check(" ".join(argv[:2]))
        self._check(argv[0])
        nas = self.nas
        if argv[0] == "tos":
            answers = {
                "info": lambda: {"tos_version": nas["version"], "model": nas["model"], "fan_speed": None},
                "fileservice": lambda: [
                    {"service_name": n, "enabled": s[0], "status": "running" if s[1] else "stopped", "port": s[2]}
                    for n, s in nas["sharing"].items()],
                "ssh": lambda: {"enabled": nas["ssh"][0], "port": nas["ssh"][1]},
                "firewall": lambda: {"enabled": nas["firewall"]},
            }
            return json.dumps(answers[argv[1]]())
        if argv[0] == "dpkg-query":
            return "".join("%s\t%s\n" % pair for pair in nas["versions"].items()) + "bash\t5.1\n"
        if argv[0] == "systemctl":
            return self._units("--all" in argv)
        raise Unreadable("not_there", argv[0])

    # -- the texts --

    def _mounts(self):
        lines = ["22 1 9:9 / / ro,relatime - ext4 /dev/md9 rw", "30 22 0:26 / /tmp rw - tmpfs tmpfs rw"]
        for number, (name, v) in enumerate(self.nas["volumes"].items()):
            lines.append("%d 22 0:%d /@ /%s ro,noatime shared:%d - %s /dev/mapper/vg%d-lv0 %s,tmacl,subvol=/@"
                         % (500 + number, 47 + number, name, 260 + number, v["fs"], number,
                            v["ro"] if isinstance(v["ro"], str) else "ro" if v["ro"] else "rw"))
            lines.append("%d 22 0:%d /@/x /%s/x ro - %s /dev/mapper/vg%d-lv0 rw" % (600 + number, 47, name, v["fs"], number))
        return "\n".join(lines) + "\n"

    def _mdstat(self):
        lines = ["Personalities : [raid1] [raid6] [raid5] [raid4]"]
        for name, (level, want, have) in self.nas["raid"].items():
            lines.append("%s : %s %s sdd4[3] sda4[0]" % (name, self.nas["raid_state"].get(name, "active"), level))
            if level in ("raid0", "linear"):    # no counter of disks in these
                lines.append("      11706562560 blocks super 1.2 512k chunks\n")
                continue
            lines.append("      11706562560 blocks super 1.2 level 5, 64k chunk [%d/%d] [%s%s]"
                         % (want, have, "U" * have, "_" * (want - have)))
            lines.append("")
        return "\n".join(lines + ["unused devices: <none>"]) + "\n"

    @staticmethod
    def _hex(address):
        return "".join("%02X" % int(part) for part in reversed(address.split(".")))

    def _tcp(self):
        lines = ["  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode"]
        for number, (port, (uid, inside)) in enumerate(self.nas["ports"].items()):
            lines.append("%4d: %s:%04X 00000000:0000 0A 00000000:00000000 00:00000000 00000000 %5d        0 %d 1"
                         % (number, "0100007F" if inside else "00000000", port, uid, 20000 + number))
        lines.append("  99: 1401A8C0:01BD 0A01A8C0:C001 01 00000000:00000000 02:0000 00000000     0        0 30000 2")
        return "\n".join(lines) + "\n"

    def _route(self):
        lines = ["Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT"]
        if self.nas["gateway"]:
            lines.append("eth0\t00000000\t%s\t0003\t0\t0\t0\t00000000\t0\t0\t0" % self._hex(self.nas["gateway"]))
        for card, (address, mask) in self.nas["addresses"].items():
            net = ".".join(str(int(a) & int(m)) for a, m in zip(address.split("."), mask.split(".")))
            lines.append("%s\t%s\t00000000\t0001\t0\t0\t0\t%s\t0\t0\t0" % (card, self._hex(net), self._hex(mask)))
        return "\n".join(lines) + "\n"

    def _trie(self):
        lines = ["Main:", "  +-- 0.0.0.0/0 3 0 5", "Local:", "  +-- 0.0.0.0/0 3 0 5",
                 "           |-- 127.0.0.1", "              /32 host LOCAL"]
        for address, _ in self.nas["addresses"].values():
            lines += ["           |-- " + address, "              /32 host LOCAL",
                      "           |-- " + address.rsplit(".", 1)[0] + ".255", "              /32 link BROADCAST"]
        return "\n".join(lines) + "\n"

    def _units(self, everything):
        """Like the real command: without --all, units that rest are left out."""
        blocks, nas = [], self.nas
        for number, (name, (state, _, app)) in enumerate(nas["services"].items()):
            if state == "gone" or (state in ("dead", "off", "rested") and not everything):
                continue
            active = {"running": "active", "exited": "active", "dead": "inactive", "auto-restart": "activating",
                      "off": "inactive", "rested": "inactive", "failed": "failed"}[state]
            script = name in nas["scripts"]
            command = nas["commands"].get(name) or (
                "/usr/local/%s/bin/%s --token=secret" % (app, name) if app else "/usr/sbin/" + name)
            blocks.append("\n".join([
                "MainPID=%d" % (100 + number if state == "running" and not script else 0),
                "ExecStart={ path=/bin/sh ; argv[]=/bin/sh -c %s ; ignore_errors=no ; pid=1 }" % command,
                "ControlGroup=" + ("/system.slice/%s.service" % name if state == "running" else ""),
                "WorkingDirectory=", "Id=%s.service" % name, "LoadState=loaded",
                "ActiveState=" + active, "SubState=" + {"off": "dead", "rested": "dead"}.get(state, state),
                "TriggeredBy=" + (name + ".socket" if name in nas["sockets"] else ""),
                "ExecMainCode=%d" % (state == "rested"), "ExecMainStatus=0",
                # When its process was started. 0: there is none, or an old start script.
                "ExecMainStartTimestampMonotonic=%d" % (
                    0 if script or state == "off" else self.mono if name in nas["loops"]
                    else nas["begun"].get(name, number + 1)),
                "FragmentPath=" + ("/run/systemd/generator.late/%s.service" % name if script
                                   else "/etc/systemd/system/%s.service" % name),
                "UnitFileState=" + ("static" if name in nas["static"] else "disabled" if state == "off" or name == "tos-old"
                                    else "generated" if script else "enabled"),
                "SourcePath=" + ("/etc/init.d/" + name if script else "")]))
        return "\n\n".join(blocks) + "\n"
