#!/usr/bin/env python3
"""Checks finished packages against the published rules for TOS 7 apps.

    python3 tools/check_package.py dist/*.deb

The first ten points follow the list of automatic checks in the TerraMaster
developer guide. The others are rules from the same guide that a program can
check. A clean result is no promise that the review will pass.
"""

import bz2
import hashlib
import io
import json
import re
import sys
import tarfile
import xml.etree.ElementTree as ET

SPEAKERS = {"x86_64": "amd64", "aarch64": "arm64"}
FIRST = "zh-cn zh-hk en-us ko-kr ja-jp de-de fr-fr it-it es-es hu-hu pl-pl tr-tr ru-ru pt-pt".split()
NEEDED = {"id": str, "icon": str, "publisher": str, "exec": bool, "version": str, "low_version": str,
          "category": list, "platform": str, "application_type": str, "user": str}
GROUPS = {"Audio_Video_Entertainment", "Photography_Video", "Backup_Sync", "Development_Tools", "Utilities",
          "Web_Services", "Security", "Download", "Driver", "Artificial_Intelligence"}


class Report:
    def __init__(self):
        self.problems, self.count = [], 0

    def check(self, right, text):
        self.count += 1
        if not right:
            self.problems.append(text)
        return right


def members(package):
    """The parts of an ar archive, in order."""
    if package[:8] != b"!<arch>\n":
        raise ValueError("no ar archive")
    found, at = {}, 8
    while at < len(package):
        head = package[at:at + 60]
        if head[58:60] != b"`\n":
            raise ValueError("broken ar archive")
        size = int(head[48:58])
        found[head[:16].decode().strip().rstrip("/")] = package[at + 60:at + 60 + size]
        at += 60 + size + size % 2
    return found


def language_file(text):
    """{language: {key: value}} from the .lang file, strict about its form."""
    found, now = {}, None
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        head = re.match(r"^\[([a-z]{2}-[a-z]{2})\]$", line)
        row = re.match(r'^([a-z_]+)\s*=\s*"([^"]*)"$', line)
        if head:
            now = found.setdefault(head.group(1), {})
        elif row and now is not None:
            now[row.group(1)] = row.group(2)
        else:
            raise ValueError("line %d" % number)
    return found


def look(content, name=""):
    report = Report()
    check = report.check
    # 1 to 3: package can be opened and holds what is needed
    parts = members(content)
    if not check(list(parts) == ["debian-binary", "control.tar.xz", "data.tar.xz"], "parts of the package"):
        return report
    check(parts["debian-binary"] == b"2.0\n", "debian-binary")
    head = tarfile.open(fileobj=io.BytesIO(parts["control.tar.xz"]))
    data = tarfile.open(fileobj=io.BytesIO(parts["data.tar.xz"]))
    control_text = head.extractfile("./control").read().decode("utf-8")
    control = dict(re.findall(r"^([A-Za-z-]+): (.*)$", control_text, re.M))
    app = control.get("Package", "")
    home = "./usr/local/%s/" % app
    files = {m.name: m for m in data.getmembers()}

    def read(path):
        return data.extractfile(home + path).read()

    needed = ["config.ini", app + ".lang", "images/icons/%s.svg" % app, "init.d/%s.service" % app, "webui.bz2", "bin/" + app]
    missing = [path for path in needed if home + path not in files]
    if not check(not missing, "missing: " + ", ".join(missing)):
        return report

    # 4 to 7: config.ini
    config = json.loads(read("config.ini").decode("utf-8"))
    for key, kind in NEEDED.items():
        check(isinstance(config.get(key), kind) and config[key] not in ("", []), "config.ini: " + key)
    check(config["id"] == app == config["package"] == config["system_id"], "same id everywhere")
    check(re.fullmatch(r"[a-z][a-z0-9-]{1,48}[a-z0-9]", app), "form of the id")
    check(config["application_type"] == "deb", "application_type")
    check(config["platform"] in SPEAKERS and control["Architecture"] == SPEAKERS[config["platform"]], "platform")
    check(not name or name.endswith("%s_%s.deb" % (app, config["platform"])), "name of the file")
    check(config["version"] == control["Version"] and re.fullmatch(r"\d+(\.\d+){0,2}", config["version"]), "version")
    check(config["type"] == "iframe" and config["path"] == "/%s/" % app and "open_path" not in config, "kind of page")
    check(1 <= len(config["category"]) <= 3 and set(config["category"]) <= GROUPS, "category")
    check(config["beta"] is False, "beta")
    check(config["low_version"].startswith("TOS7"), "low_version")
    check(config["user"] == app, "own account")
    check(config["help"].startswith("https://") and "/blob/" not in config["help"] and "raw." not in config["help"], "help page")

    # 8 and 9: languages
    raw = read(app + ".lang")
    check(not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw, "form of the language file")
    words = language_file(raw.decode("utf-8"))
    check(list(words)[:14] == FIRST, "the 14 needed languages")
    for tag, text in words.items():
        check(all(text.get(key) for key in ("name", "auth", "descript", "release_note")), "texts in " + tag)
        check(len(text.get("name", "")) <= 64 and len(text.get("auth", "")) <= 64, "length of the name in " + tag)
        check(len(text.get("descript", "")) <= 512, "length of the text in " + tag)
        check(";" not in "".join(text.values()), "semicolon in " + tag)
        check(text.get("auth") == config["publisher"], "publisher in " + tag)

    # 10: icon
    icon = read("images/icons/%s.svg" % app)
    drawing = ET.fromstring(icon)
    kinds = [e.tag.split("}")[-1] for e in drawing.iter()]
    check(len(icon) <= 50 * 1024 and len(kinds) <= 50, "size of the icon")
    check(drawing.get("viewBox") == "0 0 512 512", "viewBox of the icon")
    check(not {"script", "filter", "use", "image", "foreignObject", "style"} & set(kinds), "forbidden parts in the icon")
    check(b"<!DOCTYPE" not in icon and b"href" not in icon, "links in the icon")

    # rights, owners, paths
    for path, member in files.items():
        check(member.uid == member.gid == 0 and member.uname == member.gname == "root", "owner of " + path)
        wanted = 0o755 if member.isdir() or path == home + "bin/" + app else 0o644
        check(member.mode == wanted, "rights of " + path)
        check(member.isdir() or member.isfile(), "links or devices: " + path)
        check(path in ("./", ".", "./usr", "./usr/local", "./usr/share", "./usr/share/doc") or
              path.startswith((home, "./usr/share/doc/" + app)) or path == home.rstrip("/"), "place of " + path)
    scripts = {}
    for script in ("postinst", "prerm", "postrm"):
        member = head.getmember("./" + script)
        scripts[script] = head.extractfile(member).read().decode("utf-8")
        check(member.mode == 0o755 and scripts[script].startswith("#!/bin/bash\n"), "form of " + script)
        check("\r" not in scripts[script], "line ends of " + script)
        check(not re.search(r"^[^#]*\b(useradd|adduser|userdel|groupadd|sudo|curl|wget|apt|apt-get|pip3?|chmod -?R? ?777|visudo)\b",
                            scripts[script], re.M), "forbidden command in " + script)
    sums = dict(reversed(line.split("  ", 1)) for line in head.extractfile("./md5sums").read().decode().splitlines())
    real = {p[2:]: hashlib.md5(data.extractfile(m).read()).hexdigest() for p, m in files.items() if m.isfile()}
    check(sums == real, "md5sums")
    summary = control["Description"]
    check(len(summary) <= 80, "length of the description")
    check(control_text.endswith("\n") and "\n\n" not in control_text, "form of control")

    # service
    unit = read("init.d/%s.service" % app).decode("utf-8")
    rows = re.findall(r"^([A-Za-z]+)=(.*)$", unit, re.M)
    service = dict(rows)
    check([k for k, _ in rows].count("User") == 1 and service["User"] == app, "service account")
    check(service.get("Group") == "allusers", "service group")
    check("Restart" not in service, "Restart in the service")
    check(service.get("NoNewPrivileges") == "true", "NoNewPrivileges")
    check(not re.search(r"^Exec\w+=[-@:]*[+!]", unit, re.M), "command with full rights in the service")
    check("AmbientCapabilities" not in service, "capabilities")
    check(service["ExecStart"].startswith("/usr/local/%s/bin/" % app), "place of the program")

    # page
    page = tarfile.open(fileobj=io.BytesIO(bz2.decompress(read("webui.bz2"))))
    names = [m.name[2:] for m in page.getmembers() if m.isfile()]
    check("index.html" in names, "index.html directly in webui.bz2")
    texts = {n: page.extractfile("./" + n).read().decode("utf-8") for n in names}
    site = config["help"]
    for file_name, text in texts.items():
        others = [u for u in re.findall(r"https?://[^\s\"'`)]+", text) if not u.startswith(site)]
        check(not others, "foreign address in %s: %s" % (file_name, ", ".join(others)))
        check(not re.search(r"\b(eval|document\.write|innerHTML|localStorage\.setItem\([^)]*token)\b", text), "risky code in " + file_name)

    # nothing left open, nothing private
    for path, member in files.items():
        if member.isfile() and not path.endswith(".bz2"):
            texts[path] = data.extractfile(member).read().decode("utf-8")
    texts.update(scripts, control=control_text)
    for file_name, text in texts.items():
        check(not re.search(r"@[A-Z]+(_[A-Z]+)*@", text), "open place in " + file_name)
        check(not re.search(r"/Users/|/home/\w", text), "path of a private computer in " + file_name)
    for paper in ("LICENSE", "THIRD-PARTY-NOTICES.md", "PRIVACY.md"):
        check(home + paper in files, "missing: " + paper)
    check("version " + config["version"] in texts[home + "PRIVACY.md"], "version in PRIVACY.md")
    return report


def main():
    bad = 0
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for path in sys.argv[1:]:
        with open(path, "rb") as handle:
            report = look(handle.read(), path)
        print("%s: %d checks, %d problems" % (path, report.count, len(report.problems)))
        for problem in report.problems:
            print("  - " + problem)
        bad += len(report.problems)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
