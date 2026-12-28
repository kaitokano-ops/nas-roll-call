#!/usr/bin/env python3
"""Makes the help page and the privacy page in docs/ (for GitHub Pages).

    python3 tools/site.py [--release]

The privacy page is made from PRIVACY.md, so both always say the same.
"""

import html
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from build import ROOT, fill, read, values  # noqa: E402

FRAME = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NAS Roll Call: privacy policy / NAS 点名：隐私政策</title>
<link rel="stylesheet" href="style.css">
</head>
<body>
<nav><a href="#en">English</a><a href="#zh">简体中文</a><a href="./">Help / 帮助</a></nav>
%s
</body>
</html>
"""


def words(text):
    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![*\w])\*([^*]+)\*(?![*\w])", r"<i>\1</i>", text)
    return re.sub(r"(https://[^\s，。]+)", r'<a href="\1">\1</a>', text)


def page(markdown):
    """The few forms that PRIVACY.md uses: headings, paragraphs, tables, lists, a rule."""
    out, tag = [], "en"
    for block in re.split(r"\n\s*\n", markdown.strip()):
        lines = block.split("\n")
        if block == "---":
            out.append("<hr>")
            tag = "zh"
        elif lines[0].startswith("#"):
            level = len(lines[0]) - len(lines[0].lstrip("#"))
            mark = ' id="%s"' % tag if level == 1 else ""
            out.append("<h%d%s>%s</h%d>" % (level, mark, words(lines[0].lstrip("# ")), level))
        elif lines[0].startswith("|"):
            rows = [[words(cell.strip()) for cell in line.strip("|").split("|")] for line in lines]
            del rows[1]
            out.append('<div class="scroll"><table>')
            for number, row in enumerate(rows):
                cell = "td" if number else "th"
                out.append("<tr>" + "".join("<%s>%s</%s>" % (cell, c, cell) for c in row) + "</tr>")
            out.append("</table></div>")
        elif lines[0].startswith("- "):
            out.append("<ul>" + "".join("<li>%s</li>" % words(line[2:]) for line in lines) + "</ul>")
        else:
            out.append("<p>%s</p>" % words(" ".join(lines)))
    return FRAME % "\n".join(out)


def pages(release=False):
    chosen, _ = values(release)
    return {
        "index.html": fill(read("site", "help.html").decode("utf-8"), chosen),
        "privacy.html": page(fill(read("PRIVACY.md").decode("utf-8"), chosen)),
        "style.css": read("site", "style.css").decode("utf-8"),
    }


if __name__ == "__main__":
    for name, text in pages("--release" in sys.argv).items():
        with open(os.path.join(ROOT, "docs", name), "w", encoding="utf-8") as out:
            out.write(text)
        print("docs/" + name)
