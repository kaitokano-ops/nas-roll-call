#!/usr/bin/env python3
"""Builds the two packages (x86_64 and aarch64) with nothing but Python.

    python3 tools/build.py              trial build, open places keep test values
    python3 tools/build.py --release    refuses to build while a place is open

The packages are the same every time they are built from the same files: all
times come from SOURCE_DATE_EPOCH or from the date of the version in
CHANGELOG.md, all files belong to root, and all rights are set here and not
taken over from the computer that builds.
"""

import argparse
import bz2
import calendar
import hashlib
import io
import json
import lzma
import os
import re
import sys
import tarfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MACHINES = {"x86_64": "amd64", "aarch64": "arm64"}
TRIAL = {
    "CONTACT": "nobody@example.invalid",
    "REPOSITORY_URL": "https://example.invalid/nas-roll-call",
    "SITE_URL": "https://example.invalid/nas-roll-call/",
}


def read(*parts):
    with open(os.path.join(ROOT, *parts), "rb") as handle:
        return handle.read()


def version():
    return re.search(r'^VERSION = "([\d.]+)"$', read("app", "rollcall", "__init__.py").decode(), re.M).group(1)


def places(release=False):
    """The open places (addresses). release.json is made by the publisher."""
    chosen = dict(TRIAL)
    path = os.path.join(ROOT, "release.json")
    if os.path.exists(path):
        chosen.update(json.loads(read("release.json")))
    if release:
        still = [k for k, v in chosen.items() if v == TRIAL[k] or "example.invalid" in v]
        if still:
            sys.exit("Not ready for release. Fill in release.json: " + ", ".join(sorted(still)))
    return chosen


def fill(text, values):
    text = re.sub(r"@([A-Z_]+)@", lambda m: values.get(m.group(1), m.group(0)), text)
    left = re.search(r"@[A-Z]+(?:_[A-Z]+)*@", text)
    if left:
        sys.exit("open place left: " + left.group(0))
    return text


def values(release=False):
    chosen = places(release)
    app = json.loads(fill(read("app.json").decode(), chosen))
    chosen.update(VERSION=version(), HELP_URL=app["help"], PRIVACY_URL=app["privacy"])
    return chosen, app


def page_files(release=False):
    chosen, _ = values(release)
    return {name: fill(read("webui", name).decode("utf-8"), chosen).encode("utf-8")
            for name in ("index.html", "styles.css", "strings.js", "app.js")}


def moment():
    if os.environ.get("SOURCE_DATE_EPOCH"):
        return int(os.environ["SOURCE_DATE_EPOCH"])
    day = re.search(r"^## %s \((\d{4}-\d{2}-\d{2})\)" % re.escape(version()), read("CHANGELOG.md").decode(), re.M)
    return calendar.timegm(time.strptime(day.group(1), "%Y-%m-%d"))


def pack(files, stamp):
    """A tar archive from {path: (content, mode)}, with all parent folders."""
    box = io.BytesIO()
    with tarfile.open(fileobj=box, mode="w", format=tarfile.GNU_FORMAT) as tar:
        made = set()

        def entry(name, mode, kind):
            info = tarfile.TarInfo(name)
            info.type, info.mode, info.mtime = kind, mode, stamp
            info.uname = info.gname = "root"
            return info

        def folder(name):
            if name not in made:
                if name != ".":
                    folder(os.path.dirname(name) or ".")
                made.add(name)
                tar.addfile(entry(name if name != "." else "./", 0o755, tarfile.DIRTYPE))

        for path in sorted(files):
            content, mode = files[path]
            folder("./" + os.path.dirname(path) if os.path.dirname(path) else ".")
            info = entry("./" + path, mode, tarfile.REGTYPE)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return box.getvalue()


def ar(members, stamp):
    out = [b"!<arch>\n"]
    for name, content in members:
        out.append(("%-16s%-12d%-6d%-6d%-8s%-10d`\n" % (name, stamp, 0, 0, "100644", len(content))).encode())
        out.append(content + (b"\n" if len(content) % 2 else b""))
    return b"".join(out)


def language_file(app):
    """All 26 languages of the App Center. Values never hold a quote or an ASCII semicolon."""
    texts = json.loads(read("packaging", "languages.json").decode("utf-8"))
    parts = []
    for tag, text in texts.items():
        rows = [("name", text["name"]), ("auth", app["publisher"]), ("descript", text["descript"]),
                ("release_note", text["release_note"]), ("important", text.get("important", ""))]
        for key, value in rows:
            if '"' in value or ";" in value or "\n" in value:
                sys.exit("not allowed in the language file: %s %s" % (tag, key))
        parts.append("[%s]\n" % tag + "".join('%s = "%s"\n' % row for row in rows))
    return "\n".join(parts).encode("utf-8")


def build(platform, release=False):
    chosen, app = values(release)
    stamp, number = moment(), chosen["VERSION"]
    home = "usr/local/%s/" % app["id"]
    config = {
        "id": app["id"], "icon": "/images/icons/%s.svg" % app["id"], "publisher": app["publisher"],
        "exec": True, "type": "iframe", "path": "/%s/" % app["id"], "resize": True, "maxmin": True,
        "width": 1180, "height": 680, "help": app["help"], "version": number, "beta": False,
        "low_version": app["low_version"], "category": app["category"], "relation": [],
        "platform": platform, "official": app["official"], "application_type": "deb",
        "system_id": app["id"], "package": app["id"], "user": app["id"], "allow_open_in_mobile": False,
    }
    page = {name: (content, 0o644) for name, content in page_files(release).items()}
    files = {
        home + "config.ini": ((json.dumps(config, indent=2, ensure_ascii=False) + "\n").encode(), 0o644),
        home + app["id"] + ".lang": (language_file(app), 0o644),
        home + "images/icons/%s.svg" % app["id"]: (read("packaging", "icon.svg"), 0o644),
        home + "init.d/%s.service" % app["id"]: (read("packaging", app["id"] + ".service"), 0o644),
        home + "bin/" + app["id"]: (read("app", "bin", app["id"]), 0o755),
        home + "webui.bz2": (bz2.compress(pack(page, stamp)), 0o644),
        "usr/share/doc/%s/copyright" % app["id"]: (fill(read("packaging", "copyright").decode(), chosen).encode(), 0o644),
    }
    for name in sorted(os.listdir(os.path.join(ROOT, "app", "rollcall"))):
        if name.endswith(".py"):
            files[home + "lib/rollcall/" + name] = (read("app", "rollcall", name), 0o644)
    for name in ("LICENSE", "THIRD-PARTY-NOTICES.md", "PRIVACY.md"):
        files[home + name] = (fill(read(name).decode("utf-8"), chosen).encode("utf-8"), 0o644)

    size = sum(len(content) for content, _ in files.values())
    control = "\n".join([
        "Package: " + app["id"], "Version: " + number, "Architecture: " + MACHINES[platform],
        "Section: utils", "Priority: optional", "Maintainer: " + app["maintainer"],
        "Installed-Size: %d" % (size // 1024 + 1), "Depends: python3 (>= 3.10), systemd",
        "Homepage: " + app["official"], "Description: " + app["summary"],
        *(" " + line for line in app["description"])]) + "\n"
    sums = "".join("%s  %s\n" % (hashlib.md5(files[p][0]).hexdigest(), p) for p in sorted(files))
    scripts = {name: (read("packaging", "DEBIAN", name), 0o755) for name in ("postinst", "prerm", "postrm")}
    head = {"control": (control.encode("utf-8"), 0o644), "md5sums": (sums.encode(), 0o644), **scripts}
    return ar([
        ("debian-binary", b"2.0\n"),
        ("control.tar.xz", lzma.compress(pack(head, stamp), preset=6)),
        ("data.tar.xz", lzma.compress(pack(files, stamp), preset=6)),
    ], stamp)


def main():
    options = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    options.add_argument("--release", action="store_true")
    chosen = options.parse_args()
    target = os.path.join(ROOT, "dist")
    os.makedirs(target, exist_ok=True)
    for platform in MACHINES:
        content = build(platform, chosen.release)
        name = "nas-roll-call_%s.deb" % platform
        with open(os.path.join(target, name), "wb") as out:
            out.write(content)
        print("%s  %7d bytes  sha256 %s" % (name, len(content), hashlib.sha256(content).hexdigest()))


if __name__ == "__main__":
    main()
