# Privacy policy – NAS Roll Call 1.0.0

Applies to NAS Roll Call version 1.0.0 for TOS 7. Publisher: evastrike. Contact: https://github.com/kaitokano-ops/nas-roll-call/issues

**In short:** the app keeps lists about your NAS on your NAS. It sends nothing to anyone.

## 1. What is stored, and why

The app has to remember how your NAS looked before a restart. It stores only this:

| What | Example | Why |
|---|---|---|
| Volumes and disk groups | name, size, free space, type and number of the file system, read-only or not, how many errors it counted; kind and state of a disk group, number of its disks | to notice a missing, swapped, damaged or full volume |
| Names of top folders on each volume | "Photos" | to notice missing or doubled folders |
| Installed apps | id, version, volume | to notice missing or moved apps |
| System services and containers | name, state, number of the account they run under; short container number | to notice what does not run |
| Open TCP ports | 8096, the service behind it and the number of its account | to notice pages that no longer answer |
| Network addresses of the NAS in your network, name of the network card, gateway | 192.168.1.20, eth0 | to notice a new address |
| State of file services, SSH and firewall | on, port 9222 | to notice changed settings |
| NAS model, TOS version, running time, a random number that Linux gives each start | F4-424 | to notice an update or a restart |
| Time and reason of each list | saved by you | to find the right one again |
| What you type or tick yourself | note, "That was me" | to show it again |

To see which app a system service belongs to, the app looks at the start command of the service for the
name of an app. The command itself is not stored and not written to a log. The time a service was started is
kept in memory only, to notice services that start and end again and again.

The language you choose is kept in your browser, not on the NAS.

**Not read and not stored:** contents of your files, names of files, user names, passwords, e-mail
addresses, serial numbers, hardware (MAC) addresses, logs, and the data of other apps.

When you use the page, TOS checks your session. The app only checks that one is present. It is never stored
or written to a log.

## 2. How long it is kept

At most 60 lists, for 30, 90, 180 or 365 days (your choice, 180 at first), and the last 20 finished
roll calls. Older ones are deleted by the app. The newest list, and the list an open roll call needs, stay.

## 3. Your rights and choices

All in the app, without asking anyone:

- **See:** *Saved lists* and *Past roll calls* show times, counts and differences. *Settings › Download everything (JSON)* holds the full lists
- **Take with you:** the same download
- **Delete one list:** *Saved lists › Delete*
- **Delete everything:** *Settings › Delete all lists*
- **Correct:** save a new list, or end the roll call

## 4. How it is protected

- The files lie in the app's own folder, readable only for the account of the app (rights 0700 and 0600).
- The app runs without administrator rights and opens no network port. From the network its page can be reached only through TOS, after signing in.
- Inside the NAS, other installed apps could reach the local connection between TOS and this app and read the lists there. Install only apps you trust.
- The report for support requests is made in your browser. It hides addresses and folder names unless you decide otherwise. You decide whether to send it to anyone.

## 5. Sharing with others

None. The app makes no connection to the internet, has no advertising, no statistics and no account.

## 6. Deletion when you remove the app

Removing the app deletes all its data, also when TOS offers to keep settings. Download your data before, if you want it.

## 7. Changes

A new version of this policy comes with a new version of the app and is listed in the changelog.

---

# 隐私政策 – NAS 点名 1.0.0

适用于 TOS 7 上的 NAS 点名 1.0.0 版。发布者：evastrike。联系方式：https://github.com/kaitokano-ops/nas-roll-call/issues

**一句话：** 清单只存在你自己的 NAS 上，不发给任何人。

## 1. 存什么，为什么

应用要记住 NAS 重启前的样子，所以只存这些：

| 内容 | 例子 | 用途 |
|---|---|---|
| 存储卷和磁盘组 | 名字、大小、剩余空间、文件系统的类型和编号、是不是只读、记下过多少次错误；磁盘组的类型、状态和硬盘数量 | 发现存储卷不见了、换了盘、出错或满了 |
| 每个存储卷最上层文件夹的名字 | “Photos” | 发现文件夹不见了或多出一份 |
| 已安装的应用 | 标识、版本、所在的卷 | 发现应用不见了或换了位置 |
| 系统服务和容器 | 名字、状态、运行账号的编号；容器的短编号 | 发现哪些没在运行 |
| 开着的 TCP 端口 | 8096，用它的服务和运行账号的编号 | 发现打不开的网页 |
| NAS 在你网络里的地址、网卡名称和网关 | 192.168.1.20，eth0 | 发现地址变了 |
| 文件服务、SSH、防火墙的状态 | 开着，端口 9222 | 发现设置变了 |
| NAS 型号、TOS 版本、已运行时间、Linux 每次启动给的随机编号 | F4-424 | 发现更新或重启 |
| 每份清单的时间和原因 | 你存的 | 方便找到要用的那份 |
| 你自己输入或勾选的内容 | 备注、“是我自己改的” | 之后再显示给你看 |

为了知道一个系统服务属于哪个应用，会在它的启动命令里找应用的名字。命令本身不保存，也不写进日志。服务的启动时间只留在内存里，用来发现反复启动又退出的服务。

你选的语言存在浏览器里，不存在 NAS 上。

**不读也不存：** 文件内容、文件名、用户名、密码、邮箱、序列号、网卡（MAC）地址、日志、其他应用的数据。

打开页面时由 TOS 检查你的登录状态，应用只看有没有登录信息。登录信息不保存，也不写进日志。

## 2. 存多久

最多 60 份清单，保留 30、90、180 或 365 天（由你选，默认 180 天），另加最近 20 次结束了的点名。更早的由应用自动删除。最新的一份，以及正在进行的点名要用的那份会留着。

## 3. 你能做什么

都可以在应用里自己完成，不用找任何人：

- **查看：** “存好的清单”和“以前的点名”显示时间、数量和不同之处。完整的清单在“设置”里的“下载全部数据（JSON）”里
- **带走：** 用同一个下载
- **删一份：** “存好的清单”里的“删除”
- **全部删除：** “设置”里的“删除所有清单”
- **更正：** 重新存一份清单，或结束点名

## 4. 怎样保护

- 文件放在应用自己的文件夹里，只有应用自己的账号能读（权限 0700 和 0600）。
- 应用没有管理员权限，不开任何网络端口。从网络上只能登录 TOS 之后打开页面。
- 在 NAS 内部，其他已安装的应用有可能连到 TOS 与本应用之间的本地通道，读到清单。请只安装你信任的应用。
- 求助用的报告在你的浏览器里生成，默认隐藏地址和文件夹名。要不要发给别人由你决定。

## 5. 与他人共享

没有。应用不连接互联网，没有广告，没有统计，也不需要账号。

## 6. 卸载时的删除

卸载应用会删掉它的全部数据，即使 TOS 提供保留设置的选项也一样。需要的话，请先下载数据。

## 7. 变更

政策有变化时，会随应用的新版本一起发布，并写进更新记录。
