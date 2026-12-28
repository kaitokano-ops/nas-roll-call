#!/bin/bash
# Installs, uses, updates and removes the package on a throwaway Linux with systemd.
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
ask() {
    curl -s -m 10 --unix-socket "${SOCKET}" -H "Cookie: TMSESSNAME=x; X-Csrf-Token=y" -H "X-Csrf-Token: y" \
        -H "X-Roll-Call: 1" "$@"
}
answers() { ask "http://nas/${ID}/api/state" | python3 -c 'import json,sys; json.load(sys.stdin)["data"]["settings"]'; }
lists() { find "${APP}/data/" -path "*/rolls/*.json" | sort; }
has_list() { [ -n "$(lists)" ]; }
has_state() { [ -n "$(find "${APP}/data/" -name state.json)" ]; }
until_true() { local n=0; until "$@" >/dev/null 2>&1; do n=$((n+1)); [ "$n" -ge 40 ] && return 1; sleep 1; done; }
report() { systemctl status "${ID}.service" --no-pager -l; journalctl -u "${ID}.service" --no-pager -n 40; }

echo "== $(. /etc/os-release; echo "${PRETTY_NAME}"), $(systemctl --version | head -1), $(python3 --version), $(uname -rm)"
echo "== a volume, the main group and the socket folder, as on TOS"
truncate -s 300M /tmp/volume.img
mkfs.ext4 -q /tmp/volume.img
mkdir -p /Volume1
mount -o loop /tmp/volume.img /Volume1
mkdir -p "${HOME_ON_VOLUME}" /Volume1/Photos /Volume1/public
ln -sfn "${HOME_ON_VOLUME}" "${APP}"
getent group allusers >/dev/null || groupadd allusers
mkdir -p /tmp/api && chmod 1777 /tmp/api
[ -e /var/api ] || ln -s /tmp/api /var/api

echo "== installation before the account exists"
check "dpkg installs it" dpkg -i --force-depends "${DEB}"
echo "== the account appears and the owner presses Enable"
id "${ID}" >/dev/null 2>&1 || useradd -M -s /usr/sbin/nologin -g allusers "${ID}"
systemctl restart "${ID}.service"
check "the service runs" until_true systemctl is-active "${ID}.service"
check "the page data comes" until_true answers
PID="$(systemctl show -p MainPID --value "${ID}.service")"
[ "$(stat -c %U "/proc/${PID}")" = "${ID}" ] && ok "it does not run as root" || bad "it does not run as root"
[ -z "$(ss -Hlntp | grep "pid=${PID}," || true)" ] && ok "no network port" || bad "no network port"
BOOT=/proc/sys/kernel/random/boot_id
echo "-- the number of this start, seen by root, by the account, and by the account inside the service"
ls -l "${BOOT}"; grep random /proc/self/mountinfo
cut -c1-8 "${BOOT}"
setpriv --reuid="${ID}" --regid=allusers --clear-groups cut -c1-8 "${BOOT}"
nsenter -t "${PID}" -m setpriv --reuid="${ID}" --regid=allusers --clear-groups cut -c1-8 "${BOOT}"
nsenter -t "${PID}" -m grep -E " /proc| /sys/fs| /dev " /proc/self/mountinfo | cut -c1-160
check "a list was saved" until_true has_list
check "the state was saved" until_true has_state
find "${APP}/data/" -printf '%M %u %s %p\n'
ask "http://nas/${ID}/api/state" | python3 -c '
import json, sys
state = json.load(sys.stdin)["data"]
print("system", json.dumps(state["latest"]["system"]))
for name, area in state["latest"]["areas"].items():
    print("  %-11s %-10s %4d  %s" % (name, area["status"], area["count"], area.get("why") or ""))'
systemd-analyze security "${ID}.service" --no-pager | tail -1 || true

echo "== power on: the service is asked to start before the volume is there"
systemctl stop "${ID}.service"
umount /Volume1
systemctl daemon-reload
(sleep 12; mount -o loop /tmp/volume.img /Volume1) &
systemctl start "${ID}.service" || true
wait
check "it runs after the volume came" until_true answers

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
check "the folders of the owner stayed" test -d /Volume1/Photos
systemctl is-active "${ID}.service" >/dev/null 2>&1 && bad "nothing runs any more" || ok "nothing runs any more"
exit "${FAILED}"
