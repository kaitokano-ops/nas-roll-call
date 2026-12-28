# Changelog

## 1.0.0 (2026-12-28)

First version.

- Keeps a list of volumes, disk groups, top folders, apps, services, open ports,
  containers, addresses, file services, SSH and firewall.
- Notices a restart or a new TOS version by itself, waits until the NAS has
  settled, and compares twice.
- While something is missing and the owner has not ended the roll call, no new list replaces the last good one.
- Puts changes with one common cause into one line and says where to look.
- Says openly what it could not see, and does not call it missing (one exception, see `docs/RULES.md`).
- Notices a file system with errors, a failed disk group, and services that start and end again and again.
- An update that stops all apps first, for up to about an hour, does not spoil the saved list.
- Goes on in memory, and says so, when its volume is full or read-only.
- Checklist of things that no app without full rights can see.
- Lists can be compared, exported and deleted. Report for support requests.
- English and Simplified Chinese.
