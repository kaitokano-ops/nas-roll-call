# NAS Roll Call

**What came back after a TOS update or restart, and what did not.** For TerraMaster NAS with TOS 7.

After an update, apps can stay switched off, a container may not start, the NAS may have a new address,
or a folder appears on the wrong volume. TOS shows how things are now, but not how they were before.
NAS Roll Call remembers the state from before and calls volumes, folders, apps, services and ports by name.

![The roll call after an update](docs/images/roll-call.jpg)

*All pictures show an invented NAS (`tools/demo.py`).*

## What it does

- **Keeps a list by itself.** You do not have to remember anything before an update.
- **Notices a restart or a new TOS version**, waits until the NAS has settled (10 minutes, adjustable), compares, and compares again after three times as long.
- **Keeps the "before" list fixed** as long as something is missing and you have not said *All fine*, however often the NAS restarts in between. When everyone is here, you do not have to press anything: lists are saved as usual, and the next restart starts a new roll call.
- **One cause, one line.** "Docker Engine does not run" with its containers and ports below it, not ten alarms.
- **Says where to look**, with the names of the menus in TOS, for about 30 known situations ([rules and sources](docs/RULES.md)).
- **Ticks off what comes back** and lets you mark what you changed yourself.
- **Does not call something missing only because it could not be read.** Those areas are listed under *Could not compare*. There is one exception: when volume names have changed and the number of a disk cannot be read, the old name is called "not there" until the number can be read.

## What it does not do

It repairs nothing, changes no setting and is not a backup. It cannot tell whether an update is safe.
It cannot see folder rights, backup jobs, VPN, the media server, disk test plans, shared links, cron jobs
or the names of containers. The page has a list of these to tick off by hand.
It does not send notifications: open the app after an update.

What it leaves out on purpose or cannot see:

- ports from the range that Linux gives out at random (normally from 32768 upwards), and UDP ports
- IPv6 addresses
- USB volumes and other places outside `/Volume1`, `/Volume2` and so on
- system services that start and stop by themselves
- something that was already broken when the list from before was saved
- things you install while a roll call still has something open: they are watched only after you end it. The page says so
- things you install or repair after you saved a list by hand, when the NAS restarts within a day: that restart is compared with your list
- whether an encrypted shared folder is mounted. TOS wants these mounted again after each restart, so the checklist asks for it
- containers that start and end again and again. For apps and services with one main process the app notices this, when it happens within about ten minutes each time

## Install and use

1. Install it from the App Center and open it from the TOS desktop. By default only administrators can open it.
2. The first list is written within seconds, and from then on the app keeps it up to date. If the page says that the service does not answer, press *Enable* in the App Center once: on some systems TOS makes the account of the app only after the installation.
3. After an update or restart, open the app. If TOS did not start it, press *Enable* in the App Center. The comparison still works, because the list from before is on disk.

Update: through the App Center. The install scripts keep your lists during a normal package update. An update through the App Center itself is not tested yet. If it removes the old version first, the lists are deleted with it. To be safe, save them before: *Settings › Download everything (JSON)*. You can read that file, but the app cannot load it again.
Remove: through the App Center. **This deletes all lists**, also when TOS offers to keep settings. *Settings › Download everything (JSON)* saves them first.

## Configuration

All settings are in the app under *Settings*. There is no file to edit.

| Setting | Values | At first |
|---|---|---|
| Wait after a restart (the second look comes after three times as long) | 5, 10, 15, 20, 30 minutes | 10 minutes |
| Keep lists for | 30, 90, 180, 365 days | 180 days |
| Language (kept in your browser) | English, 简体中文 | the language of the browser |

## Permissions

| Permission | Value |
|---|---|
| Account | `nas-roll-call`, no administrator rights, no added capabilities |
| Group | `allusers`, the main group of TOS apps |
| Network | none: no port, no outgoing connection. The page is served by TOS, the service listens on `/var/api/nas-roll-call.sock` (rights 0660) |
| Who can reach the service | From the network only TOS, after signing in. TOS checks the session; the app only checks that one is present. Other apps installed on the same NAS could reach the local connection, so install only apps you trust |
| Files written by the service | `/usr/local/nas-roll-call/data`, the socket above. `/tmp` is writable only because `/var/api` leads to `/tmp/api` on TOS |
| Files written by the install scripts | the unpacked page `webui/`, a copy of the unit file at `/etc/systemd/system/nas-roll-call.service` (**not allowed by the app guide**, see [below](#two-exceptions-from-the-app-guide)) and its link in `multi-user.target.wants/` |
| Shared folders | none requested. Only the *names* of the top folders of each volume are listed, where TOS allows it |
| Other apps | no file of another app is read. Only the links in `/usr/local` (name and volume) |
| Docker | no access to the Docker socket |

Read-only sources: `/proc/self/mountinfo`, `/proc/mdstat`, `/sys/fs/ext4/<disk>/errors_count` and the link `/sys/dev/block/<number>` that leads to it, `/proc/net/{tcp,tcp6,route,fib_trie}`, `/proc/uptime`,
`/proc/sys/kernel/random/boot_id`, `/proc/sys/net/ipv4/ip_local_port_range`, the owner of `/proc/<pid>` of services,
names and process numbers in `/sys/fs/cgroup`, free space of volumes, and the commands `systemctl show`, `dpkg-query -W`,
`tos info`, `tos fileservice status`, `tos ssh status`, `tos firewall status`.
`systemctl show` is asked for the state, the start time, the unit file, the folder and the command of each service. The command is
searched for the name of an installed app and is then forgotten: it is neither stored nor logged.

## Files made while running

Paths are relative to `/usr/local/nas-roll-call/` unless they start with `/`.

| Path | Purpose | Format | Made by, when | Limit | Life |
|---|---|---|---|---|---|
| `data/store/state.json` | open roll call, last 20 finished ones, settings | JSON | app, first start; during a roll call when something changed, at most once an hour if nobody uses the page | about 2 MB | stays over normal package updates |
| `data/store/rolls/*.json` | saved lists | JSON | app, when something lasting changed or on request, at most one automatic list per hour | 60 lists, about 20 KB each; when there are more, automatic ones go first | 30 to 365 days |
| `data/store/**/*.part` | file being written | JSON | app, while saving | one at a time | removed at once or at the next start |
| `data/store/**/*.broken` | unreadable file put aside | – | app, after damage | one per damaged file | as long as lists are kept, or until *Delete all lists* |
| `data/store-<number>/` | the same as `data/store/`, only when `data/store` belongs to another account (the app was installed again and TOS gave it a new account number) | – | app, at its start | one | as `data/store/`. The page then says that there are older lists it cannot read. Once both belong to the app, for example after installing the same package again, it moves all lists into the one it used last and removes the other |
| `data/store/session/` | empty folder given to the `tos` command, so that it does not look elsewhere | – | app, first start | empty | stays |
| `webui/` | the page, unpacked from `webui.bz2` | HTML, CSS, JS | postinst | about 80 KB | replaced by updates |
| `/var/api/nas-roll-call.sock` | connection to TOS | socket, 0660 | app, each start | – | removed at each stop |
| `/etc/systemd/system/nas-roll-call.service` | copy of `init.d/nas-roll-call.service`. A real file, because at power-on systemd reads its units before the volume with the app is mounted | text | postinst | 2 KB | removed with the app |
| `/etc/systemd/system/multi-user.target.wants/nas-roll-call.service` | makes the service start with the NAS | link | `systemctl enable` | – | removed with the app |
| `/tmp/api/` | folder for the sockets of all apps. TOS makes it at each start. The app makes it only when it is still missing after a minute, and never changes one that is there | folder, 1777 | TOS, else postinst or app | empty | not removed, other apps use it |

Logs go to the systemd journal: start, stop, saved lists and errors. No addresses, names of folders or sessions.
On quiet days nothing is written, so sleeping disks are not woken by saving.

## Two exceptions from the app guide

- **The unit file is also copied to `/etc/systemd/system`. The app guide does not allow this** (chapters 4 and 12, appendix C). The original is in `/usr/local/nas-roll-call/init.d/`, as the guide asks, and the copy is identical. The reason: at power-on systemd reads its units before the volume with the app is mounted. A link into the volume leads nowhere at that moment, and the app stays off until somebody presses *Enable* ([issue 11](https://github.com/terramaster-tos/tos-app-pkg-tools/issues/11), [systemd manual](https://github.com/systemd/systemd/blob/v249/man/systemctl.xml#L696-L703)). This app exists for exactly that moment. The copy is the only file the package puts into `/etc`; the link next to it is made by `systemctl enable`. Each update renews the copy, and removal deletes it. This rests on the sources above, not on a test on a TerraMaster NAS. If TerraMaster wants the rule kept without exception, a version without the copy will follow. The owner then has to press *Enable* after a restart, until TOS starts apps itself once the volume is there.
- **`TimeoutStartSec` is 150 seconds instead of 30.** For the same reason the service waits until the volume is there. It ends the wait by itself as soon as its program can be seen, and gives up after 140 seconds with the reason in the journal.

When the app is removed, the script looks for `/Volume<number>/@apps/nas-roll-call` on each volume, because dpkg has already
deleted the link that says which volume it was. Nothing else on the volumes is touched.

## Folders of this repository

```
app/bin/            start script
app/rollcall/       host.py (reads the NAS)  roll.py (one look)  compare.py (two lists)
                    engine.py (when to look and compare)  store.py (files)  web.py (answers the page)
webui/              the page: index.html, app.js, strings.js (all texts), styles.css
app.json            name, version and texts, used by all tools      release.json  addresses of this repository
packaging/          service file, install scripts, icon, store texts
site/               sources of the help page
tools/build.py      builds both packages      tools/check_package.py  checks a finished package
tools/site.py       makes the pages in docs/ from site/ and PRIVACY.md
tools/linux_test.sh installs, updates and removes a package on a throwaway Linux machine
tools/demo.py       shows the page with an invented NAS      tools/fake_nas.py  that NAS
tests/              automatic tests
docs/               RULES.md, and the finished help and privacy pages (made by tools/site.py, do not edit)
```

## Build and test

Only Python 3.9 or newer is needed. The same sources always give the same package.

```
python3 tools/site.py             # docs/index.html, docs/privacy.html
python3 -m unittest discover -s tests
python3 tools/build.py            # dist/nas-roll-call_x86_64.deb and _aarch64.deb
python3 tools/check_package.py dist/*.deb
python3 tools/demo.py             # page with an invented NAS on this computer
```

The program is plain Python text. Both packages hold the same files. They differ only in the name of the processor type.

## What was tested, and what was not

- The automatic tests play days and weeks of an invented NAS: updates, restarts, late apps, dead disks, areas that cannot be read, a full disk.
- `.github/workflows/test.yml` runs them again at each change. It also plays a whole story on four real Linux machines (x86_64 and ARM, systemd 249 to 259): install, first list checked against what Linux itself says, a late volume, an app, a container, a port and a folder that do not come back, repair, update, removal. The restart itself is imitated, and those machines are not TOS.
- **Version 1.0.0 has not yet run on a real TerraMaster NAS.**

## Similar tools

[rebootcheck](https://github.com/canireboot/rebootcheck) (command line, Linux and Proxmox),
[HomeButler](https://github.com/Higangssh/homebutler) (general server tool) and
[AfterUpdate](https://github.com/jatsrahul/afterupdate) (Mac and Windows) also compare before and after.
On TOS, App Doctor compares its own check scores and Service Center compares ports.
NAS Roll Call was written from scratch for TOS. No code of these tools was used.

## Support

Read the [help page](https://kaitokano-ops.github.io/nas-roll-call/) first. For questions and mistakes, open an [issue](../../issues) and add the
report from the app (*Report* in a roll call). It hides addresses and folder names.

## Made with AI

The code, the texts and the tests were written with the help of an AI model (Claude) and checked by automatic tests.

## Licence and privacy

[MIT](LICENSE) · [Privacy policy](PRIVACY.md) · [Third-party notices](THIRD-PARTY-NOTICES.md) · [Changelog](CHANGELOG.md)
