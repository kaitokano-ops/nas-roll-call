# Rules: what the app says, and why

The app compares first. These rules only add a hint about the likely cause and the place to look.
Forum threads were read as search extracts, not as full pages. They show that a problem was reported,
not how often it happens.

| Situation | What the app says | Source |
|---|---|---|
| App ran before, does not run now | Open App Center, *Enable*. If it says *Disable* although the app does not run, press both | Forum [t=10202](https://forum.terra-master.com/en/viewtopic.php?t=10202&start=50), [t=10388](https://forum.terra-master.com/en/viewtopic.php?t=10388); words from the [App Center help](https://help.terra-master.com/docs/TOS7/app-center) |
| Docker Engine does not run | Enable it, containers and ports follow. Ports without a known owner are listed under it as "perhaps a container" | Forum [t=10202](https://forum.terra-master.com/en/viewtopic.php?t=10202&start=50) |
| Docker runs, containers ran before, none can be seen now | "No container runs any more". Without containers before, the app only says that it cannot see any | our own choice |
| Fewer containers run | Start them by hand, restart rule "always" | Forum [t=10223](https://forum.terra-master.com/en/viewtopic.php?t=10223&start=40), [t=9153](https://forum.terra-master.com/en/viewtopic.php?t=9153) |
| PHP service gone | Some apps show "error 502" without it | Forum [t=10753](https://forum.terra-master.com/en/viewtopic.php?t=10753), [t=10172](https://forum.terra-master.com/en/viewtopic.php?t=10172) |
| Volume missing | Create or format nothing, look in Storage Manager, loose or slow disks | Forum [t=1585 (cn)](https://forum.terra-master.com/cn/viewtopic.php?t=1585) |
| Same disk, other volume name | The files are there, only the paths changed. Folders on it are not called missing. Apps whose links still use the old name are listed under it | our own choice |
| Volume names changed, and the number of a disk could not be read | A missing name is still called "not there", with the new name it may have. The folders of a volume whose disk was not found are not compared until the numbers can be read | our own choice: a false alarm for ten minutes is better than silence about a dead disk |
| Same volume name, other disk | Names can change places | Forum [t=6860](https://forum.terra-master.com/en/viewtopic.php?t=6860) |
| Folder now on two volumes | An app may have started afresh in the new folder | Forum [p=59729](https://forum.terra-master.com/en/viewtopic.php?p=59729) |
| New address | Update links and network drives, set a fixed address | Forum [t=10613](https://forum.terra-master.com/en/viewtopic.php?t=10613); warned in many TOS 7 release posts |
| SSH port changed | Older updates set it back to 9222 | Forum [t=6869](https://forum.terra-master.com/en/viewtopic.php?t=6869&start=30) |
| Port 5443, 6443, 8181 or 8989 taken | TOS itself is known to use it | Forum [t=10517](https://forum.terra-master.com/en/viewtopic.php?t=10517&start=30), [t=9437](https://forum.terra-master.com/en/viewtopic.php?t=9437&start=50) |
| System service gone after a new version | Only a note: updates rename and drop services | our own choice |
| Read-only volume, full volume | Backup first, then Storage Manager | general Linux knowledge |
| More errors in an ext4 file system than on the list from before | "found errors", backup first, then Storage Manager. Newer kernels still call such a volume writable | Linux source, [`ext4_handle_error`](https://github.com/torvalds/linux/blob/v6.12/fs/ext4/super.c) |
| Disk group that Linux calls "broken" | "has failed", write nothing, shut down, ask support. Older kernels (6.6 and before) do not use this word, and there the app may see nothing | Linux source, [`md_seq_show`](https://github.com/torvalds/linux/blob/v6.12/drivers/md/md.c) |
| A service has another process at three looks in a row, ten minutes apart | "starts and ends again and again". One new process is normal, for example after an update of the app. Loops much longer than ten minutes are not seen. After a repair the line stays until two looks saw the same process, up to about 20 minutes. On the list from before, such a service counts as there, and it is missed when it is off afterwards | our own choice |
| Missing disk in a group | RAID 1 needs one disk, RAID 5 may lose one, RAID 6 two, RAID 10 surely only one. Up to there "protection is reduced". Beyond, or for other kinds: write nothing, shut down, check the disks, ask support | general Linux knowledge |

## Choices of our own

- **Waiting time.** 10 and 30 minutes after a restart. This is not a TerraMaster rule and can be changed.
- **Twice seen.** Something new goes on an automatic list only when two looks ten minutes apart saw it in the same state.
- **An hour missing.** Something leaves an automatic list, or changes on it, only when none of the looks of about an hour saw it as it was. An update that stops all apps first cannot spoil the list this way. The other side of it: an app you switch off less than an hour before a restart, in some cases up to two hours, is called missing. Press *That was me*.
- **"That was me" ends** when the thing came back or is wrong in another way, and when more disks or containers are missing than you have seen.
- **A roll call with nothing open is no obstacle.** Lists are saved as in quiet times. For one day the app still compares with the list from before. After that the roll call is over: changes have nothing to do with the restart. As long as an area cannot be read that could be read before, the app goes on comparing, also after the first day. The next restart or new version files the roll call under *Past roll calls* and opens a new one with the newest list. With something open or set aside, no list is saved, the last good list stays the one from before, and what you install meanwhile is not watched.
- **Lost state.** When only the file with the state is lost, the number of the last start comes from the newest list, so a restart is still noticed.
- **Which list is "before".** The newest one. A list saved by hand in the 24 hours before the restart is preferred, but only for the next restart. What you install or repair after saving it is not on it, so it is not missed at that restart. A list from before the last *All fine* is taken only when no newer one can be read.
- **Left out:** ports from 32768 upwards and ports that are open only inside the NAS, addresses of containers and tunnels, IPv6 addresses, disk groups `md8` and `md9` (TOS itself), and services that start and stop by themselves (list `PASSING` in `roll.py`, and services of the system that Linux starts on demand and that ended by themselves without an error; never Docker or an app).
- **Own entry as a test.** If the app cannot find itself among the installed apps, it does not trust that list and says "could not see".

## Checklist for things the app cannot see

Taken from TerraMaster's own update notices (shared links, SMART plans, logs, and on ARM models backup jobs,
VPN and media server; threads [t=10183](https://forum.terra-master.com/en/viewtopic.php?t=10183) and
[t=10418](https://forum.terra-master.com/en/viewtopic.php?t=10418)) and from user reports about folder rights, USB names and cron jobs.
