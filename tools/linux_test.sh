#!/bin/bash
# Installs, uses, updates and removes the package on a throwaway Linux with systemd,
# and plays one restart in which several things do not come back.
# It changes the system it runs on (accounts, /Volume1, /var/api), so it only runs on
# a build machine:  sudo GITHUB_ACTIONS=true bash tools/linux_test.sh dist/nas-roll-call_x86_64.deb
set -u
[ "${GITHUB_ACTIONS:-}" = "true" ] || { echo "only for a throwaway build machine"; exit 2; }

ID=nas-roll-call
DEB="$(realpath "$1")"
APP="/usr/local/${ID}"
HOME_ON_VOLUME="/Volume1/@apps/${ID}"
SOCKET="/var/api/${ID}.sock"
FAILED=0

ok() { echo "ok    $1"; }
bad() { echo "WRONG $1"; FAILED=1; }
check() { local text="$1"; shift; if "$@" >/dev/null 2>&1; then ok "${text}"; else bad "${text}"; fi; }
until_true() { local n=0; until "$@" >/dev/null 2>&1; do n=$((n+1)); [ "$n" -ge 20 ] && return 1; sleep 1; done; }
ask() {
    local path="$1"; shift
    curl -s -m 30 --unix-socket "${SOCKET}" -H "Cookie: TMSESSNAME=x; X-Csrf-Token=y" -H "X-Csrf-Token: y" \
        -H "X-Roll-Call: 1" "$@" "http://nas/${ID}/api/${path}"
}
answers() { ask state | python3 -c 'import json,sys; json.load(sys.stdin)["data"]["settings"]'; }
lists() { find "${APP}/data/" -path "*/rolls/*.json" | sort; }
has_list() { [ -n "$(lists)" ]; }
has_state() { [ -n "$(find "${APP}/data/" -name state.json)" ]; }
report() { systemctl status "${ID}.service" --no-pager -l | head -20; journalctl -u "${ID}.service" --no-pager -o cat | grep -v "^S\(tart\|topp\)"; }
# judge NAME PATH CODE: runs the code on an answer of the app. d is the answer, want(text, true?) judges.
judge() {
    echo "== $1"
    ask "$2" | python3 -c '
import json, subprocess, sys
d, wrong = json.load(sys.stdin)["data"], []
def want(text, right, seen=""):
    print(("ok    " if right else "WRONG ") + text + ("" if right else "   " + str(seen)[:600]))
    wrong.extend([] if right else [text])
def told(*command):
    return subprocess.run(command, stdout=subprocess.PIPE, universal_newlines=True).stdout
exec(sys.argv[1])
sys.exit(1 if wrong else 0)' "$3" || FAILED=1
}

echo "== $(. /etc/os-release; echo "${PRETTY_NAME}"), $(systemctl --version | head -1), $(python3 --version), $(uname -rm)"
echo "== a volume, the main group and the socket folder, as on TOS"
truncate -s 300M /tmp/volume.img
mkfs.ext4 -q /tmp/volume.img
mkdir -p /Volume1
mount -o loop /tmp/volume.img /Volume1
mkdir -p "${HOME_ON_VOLUME}" /Volume1/@apps/demoapp /Volume1/Photos /Volume1/public
ln -sfn "${HOME_ON_VOLUME}" "${APP}"
ln -sfn /Volume1/@apps/demoapp /usr/local/demoapp
getent group allusers >/dev/null || groupadd allusers
mkdir -p /tmp/api && chmod 1777 /tmp/api
[ -e /var/api ] || ln -s /tmp/api /var/api

echo "== things of the owner: an app with a page, a container, and a tos command that only knows its version"
useradd -r demoapp
cat > /etc/systemd/system/demoapp.service <<'UNIT'
[Service]
User=demoapp
WorkingDirectory=/usr/local/demoapp
ExecStart=/usr/bin/python3 -m http.server 8096
[Install]
WantedBy=multi-user.target
UNIT
# Another service. Later it will end all the time.
echo 1000000 > /tmp/how-long; chmod 644 /tmp/how-long
cat > /etc/systemd/system/demoworker.service <<'UNIT'
[Unit]
StartLimitIntervalSec=0
[Service]
ExecStart=/bin/sh -c 'exec sleep $(cat /tmp/how-long)'
Restart=always
RestartSec=100ms
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable -q --now demoapp.service demoworker.service
# One of those services that Linux starts when needed and that end by themselves.
printf '[Socket]\nListenStream=/run/idle.sock\n' > /etc/systemd/system/idle.socket
printf '[Service]\nExecStart=/bin/sleep 14\n[Install]\nWantedBy=multi-user.target\n' > /etc/systemd/system/idle.service
systemctl daemon-reload
systemctl enable -q idle.service
systemctl start idle.socket
mkdir -p /tmp/box
echo '#include <unistd.h>
int main(void) { for (;;) pause(); }' > /tmp/box.c
gcc -static -o /tmp/box/wait /tmp/box.c
tar -C /tmp/box -c wait | docker import - demo:1 >/dev/null
docker run -d --name demo demo:1 /wait >/dev/null
check "the container runs" sh -c 'docker ps -q | grep .'
echo 7.0.1536 > /tmp/tos-version; chmod 644 /tmp/tos-version
cat > /usr/local/bin/tos <<'TOS'
#!/bin/sh
[ "$*" = "info --json" ] || exit 1
echo "{\"tos_version\": \"$(cat /tmp/tos-version)\", \"model\": \"F4-424\"}"
TOS
chmod 755 /usr/local/bin/tos

echo "== installation before the account exists"
check "dpkg installs it" dpkg -i --force-depends "${DEB}"
echo "== the account appears and the owner presses Enable"
id "${ID}" >/dev/null 2>&1 || useradd -M -s /usr/sbin/nologin -g allusers "${ID}"
systemctl start idle.service
systemctl restart "${ID}.service"
check "the service runs" until_true systemctl is-active "${ID}.service"
check "the page data comes" until_true answers
PID="$(systemctl show -p MainPID --value "${ID}.service")"
[ "$(stat -c %U "/proc/${PID}")" = "${ID}" ] && ok "it does not run as root" || bad "it does not run as root"
[ -z "$(ss -Hlntp | grep "pid=${PID}," || true)" ] && ok "no network port" || bad "no network port"
check "a list was saved" until_true has_list
check "the state was saved" until_true has_state
find "${APP}/data/" -printf '%M %u %s %p\n'

judge "the first list against what Linux itself says" export '
(roll,) = d["lists"].values()
areas = roll["areas"]
for name, area in areas.items():
    print("  %-11s %-10s %4d  %s" % (name, area["status"], len(area["items"]), area.get("why") or ""))
want("the number of this start", roll["system"]["boot_id"] == open("/proc/sys/kernel/random/boot_id").read().strip(), roll["system"])
want("version and model", (roll["system"]["tos_version"], roll["system"]["model"]) == ("7.0.1536", "F4-424"), roll["system"])
want("the volume", sorted(areas["volumes"]["items"]) == ["Volume1"] and not areas["volumes"]["items"]["Volume1"]["readonly"], areas["volumes"])
want("no errors in its file system", areas["volumes"]["items"]["Volume1"].get("errors") == 0, areas["volumes"])
want("the folders", sorted(areas["folders"]["items"]) == ["Volume1/Photos", "Volume1/public"], areas["folders"])
want("the app", areas["apps"]["items"] == {"demoapp": {"volume": "Volume1"}}, areas["apps"])
service = areas["services"]["items"].get("demoapp.service", {})
want("its service", (service.get("state"), service.get("app")) == ("running", "demoapp") and service.get("uid"), service)
running = {l.split()[0] for l in told("systemctl", "list-units", "--type=service", "--state=running", "--plain", "--no-legend").splitlines()}
mine = {n for n, i in areas["services"]["items"].items() if i["state"] == "running"}
print("  running, but not in the list:", sorted(running - mine))
want("also a service that will end by itself", "idle.service" in mine)
want("no service is made up", mine <= running, mine - running)
port = areas["ports"]["items"].get("8096", {})
want("its port", port.get("service") == "demoapp.service", port)
limit = int(open("/proc/sys/net/ipv4/ip_local_port_range").read().split()[0])
want("the border of the random ports", areas["ports"].get("below") == limit, areas["ports"].get("below"))
open_now = set()
for line in told("ss", "-Hltn").splitlines():
    address, _, number = line.split()[3].rpartition(":")
    if not (address.startswith("127.") or address in ("[::1]", "[::ffff:127.0.0.1]") or "%lo" in address) and int(number) < limit:
        open_now.add(number)
want("all open ports", set(areas["ports"]["items"]) == open_now, (sorted(areas["ports"]["items"]), sorted(open_now)))
box = told("docker", "ps", "-q", "--no-trunc").split()[0][:12]
want("the container", sorted(areas["containers"]["items"]) == [box], areas["containers"])
route = told("ip", "-4", "route", "get", "1.1.1.1").split()
want("the address", route[route.index("src") + 1] in areas["network"]["items"], areas["network"])
want("the gateway", areas["network"].get("gateway") == route[route.index("via") + 1], areas["network"])
'

echo "== a restart with a new version. The volume comes late, and some things do not come back"
systemctl stop "${ID}.service" demoapp.service
docker stop -t 1 demo >/dev/null
rmdir /Volume1/Photos
echo 7.0.1720 > /tmp/tos-version
# This machine cannot really restart here. So the saved files get the number of an earlier start.
python3 - "${APP}/data" <<'PY'
import os, sys, uuid
now, earlier = open("/proc/sys/kernel/random/boot_id").read().strip(), str(uuid.uuid4())
for folder, _, names in os.walk(sys.argv[1]):
    for name in names:
        with open(os.path.join(folder, name), "r+") as handle:
            text = handle.read()
            handle.seek(0)
            handle.write(text.replace(now, earlier))
PY
umount /Volume1
systemctl daemon-reload
(sleep 12; mount -o loop /tmp/volume.img /Volume1) &
systemctl start "${ID}.service" || true
wait
check "it runs after the volume came" until_true answers
opened() { ask state | python3 -c 'import json,sys; assert json.load(sys.stdin)["data"]["call"]'; }
check "it noticed the restart by itself" until_true opened
until_true sh -c "! systemctl is-active idle.service"
ask check -X POST -d '{}' >/dev/null
judge "what the roll call says" state '
call = d["call"] or {}
result = call.get("result") or {}
for change in result.get("changes", []):
    print("  ", json.dumps(change)[:230])
print("   could not compare:", json.dumps(result.get("blind")))
want("one restart, and the versions", (call.get("restarts"), result.get("from_version"), result.get("to_version")) == (1, "7.0.1536", "7.0.1720"), call)
found = {(c["area"], c["name"]) for c in result.get("changes", []) if c["level"] != "note"}
for text, wanted in (("the service", ("services", "demoapp.service")), ("the port", ("ports", "8096")), ("the folder", ("folders", "Volume1/Photos"))):
    want(text + " is missed", wanted in found, sorted(found))
want("the container is missed", "containers" in {a for a, _ in found}, sorted(found))
want("nothing else is called missing", len(found) == 4, sorted(found))
want("the page is not blind for restarts", d["blind"] is False and d["trouble"] is False)
'

echo "== the owner repairs everything"
systemctl start demoapp.service
docker start demo >/dev/null
mkdir /Volume1/Photos
until_true sh -c 'ss -Hltn | grep -q ":8096 "'
ask check -X POST -d '{}' >/dev/null
judge "what the roll call says now" state '
call = d["call"] or {}
left = [c for c in (call.get("result") or {}).get("changes", []) if c["level"] != "note"]
want("nothing is missing any more", call and not left, left)
want("four things are back", len(call.get("back", [])) == 4, call.get("back"))
'

echo "== the file system finds an error"
DISK="$(basename "$(readlink "/sys/dev/block/$(mountpoint -d /Volume1)")")"
echo "only a test" > "/sys/fs/ext4/${DISK}/trigger_fs_error"
grep " /Volume1 " /proc/self/mountinfo
ask check -X POST -d '{}' >/dev/null
judge "what the roll call says about the volume" state '
seen = [(c["area"], c["name"], c["kind"], c["level"]) for c in d["call"]["result"]["changes"] if c["level"] != "note"]
want("the error is an alarm, and the only one", seen == [("volumes", "Volume1", "errors", "alarm")], seen)
'
ask close -X POST -d '{}' >/dev/null
judge "after the end of the roll call" state '
want("it is closed and in the past", d["call"] is None and len(d["past"]) == 1, d["past"])
'

echo "== the reader of start times, with a service that ends all the time"
begun() { python3 -I - <<'PY'
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, "/usr/local/nas-roll-call/lib")
from rollcall.host import Host
from rollcall.roll import take_roll
items = take_roll(Host("/tmp"), "auto")["areas"]["services"]["items"]
print(items["demoworker.service"].get("begun"), items["demoapp.service"].get("begun"))
PY
}
ONE="$(begun)"; sleep 3; TWO="$(begun)"
echo "   ${ONE} / ${TWO}"
[ -n "${ONE}" ] && [ "${ONE}" = "${TWO}" ] && ok "a healthy service keeps its process" || bad "a healthy service keeps its process"
echo 1 > /tmp/how-long
systemctl restart demoworker.service
ONE="$(begun)"; sleep 3; TWO="$(begun)"
echo "   ${ONE} / ${TWO}"
[ "${ONE% *}" != "${TWO% *}" ] && [ "${ONE#* }" = "${TWO#* }" ] && ok "a loop shows as another process" || bad "a loop shows as another process"
echo 1000000 > /tmp/how-long
systemctl restart demoworker.service

echo "== the lists suddenly belong to another account"
BEFORE="$(lists)"
chown -R root /usr/local/${ID}/data/store
chmod 0755 /usr/local/${ID}/data
chown "${ID}" /usr/local/${ID}/data
systemctl restart "${ID}.service"
check "the service runs all the same" until_true answers
judge "what the page says then" state '
want("there are lists it cannot read", d["foreign"] is True, d["foreign"])
'
check "dpkg installs the same package over it" dpkg -i --force-depends "${DEB}"
check "the service runs again" until_true answers
judge "and after that" state '
want("nothing foreign any more, and the state is read", (d["foreign"], d["unread"], d["trouble"]) == (False, False, False), d)
'
for one in ${BEFORE}; do
    [ -n "$(find "${APP}/data/" -name "$(basename "${one}")")" ] && ok "a list from before is back" || bad "a list from before is back"
done

echo "== update to the same package"
BEFORE="$(lists)"
check "dpkg updates it" dpkg -i --force-depends "${DEB}"
check "the service runs again" until_true answers
[ -n "${BEFORE}" ] && [ "${BEFORE}" = "$(lists)" ] && ok "the lists stayed" || bad "the lists stayed"

report
echo "== removal"
check "dpkg removes it" dpkg -r "${ID}"
for path in "${APP}" "${HOME_ON_VOLUME}" "/etc/systemd/system/${ID}.service" \
            "/etc/systemd/system/multi-user.target.wants/${ID}.service" "${SOCKET}"; do
    if [ -e "${path}" ] || [ -L "${path}" ]; then bad "gone: ${path}"; ls -laR "${path}"; else ok "gone: ${path}"; fi
done
check "the folders and apps of the owner stayed" test -d /Volume1/Photos -a -d /Volume1/@apps/demoapp -a -L /usr/local/demoapp
systemctl is-active "${ID}.service" >/dev/null 2>&1 && bad "nothing runs any more" || ok "nothing runs any more"
exit "${FAILED}"
