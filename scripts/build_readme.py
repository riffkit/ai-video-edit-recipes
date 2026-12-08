#!/usr/bin/env python3
"""Rebuild README.md from the test table on riffkit.ai.

    curl -fsSL -A "ai-video-edit-recipes" https://riffkit.ai/blog/edit-existing-video-with-ai -o page.html
    python3 scripts/build_readme.py page.html [--date YYYY-MM-DD] [--check-images]

The page is the only source of the recipes. This script keeps only the table's five columns
(change, clip and setting, what changed, what slipped, full test), adds the comparison image named
in images.json, writes the links, runs the checks below, and writes README.md only if every check
passes. Standard library only.
"""
import datetime
import json
import os
import re
import sys
import urllib.request
from html.parser import HTMLParser

SITE = "https://riffkit.ai"
SOURCE_PATH = "/blog/edit-existing-video-with-ai"
UTM = "utm_source=edit_recipes&utm_medium=github"
HEADER = ["Change", "Clip and setting", "What changed", "What slipped", "Full test"]
HEADING_RE = re.compile(r"^(\d+) changes we tested\b", re.I)
MIN_ROWS = 10
BANNED_RE = re.compile(r"\b(cop(y|ies|ied|ying)|clon(e|es|ed|ing)|steal(s|ing)?|stole|expir(e|es|ed|ing|y))\b", re.I)
NEGATIVE_RE = re.compile(r"\bRiffkit\s+(can'?t|cannot|can not|doesn'?t|does not|won'?t|is unable)\b", re.I)
LINK_RE = re.compile(r"\]\((https?://[^)\s]+)\)")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


class TableParser(HTMLParser):
    """Collects the first table after the 'N changes we tested' h2: cell text, and the href of each cell's link."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_h2 = False
        self.h2_text = ""
        self.count = None
        self.armed = False
        self.in_table = False
        self.done = False
        self.rows = []
        self.row = None
        self.cell = None
        self.href = None

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        if tag == "h2":
            self.in_h2, self.h2_text = True, ""
        elif tag == "table" and self.armed:
            self.in_table = True
        elif self.in_table and tag == "tr":
            self.row = []
        elif self.in_table and tag in ("td", "th"):
            self.cell, self.href = "", None
        elif self.in_table and tag == "a" and self.cell is not None:
            self.href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if self.done:
            return
        if tag == "h2" and self.in_h2:
            self.in_h2 = False
            m = HEADING_RE.match(self.h2_text.strip())
            if m and not self.in_table:
                self.armed, self.count = True, int(m.group(1))
        elif self.in_table and tag in ("td", "th") and self.cell is not None:
            self.row.append((" ".join(self.cell.split()), self.href))
            self.cell = None
        elif self.in_table and tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == "table" and self.in_table:
            self.in_table, self.done = False, True

    def handle_data(self, data):
        if self.in_h2:
            self.h2_text += data
        elif self.cell is not None:
            self.cell += data


def anchor(text, seen):
    """GitHub's heading anchor: lower case, punctuation dropped, spaces to hyphens, -1/-2 for repeats."""
    a = re.sub(r"[^\w\- ]", "", text.lower()).replace(" ", "-")
    n = seen.get(a, 0)
    seen[a] = n + 1
    return a if n == 0 else "%s-%d" % (a, n)


def fail(msg):
    sys.stderr.write("build_readme: %s; README.md not written\n" % msg)
    sys.exit(1)


def head_ok(url):
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "ai-video-edit-recipes"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status == 200
    except Exception:
        return False


def build(page_html, date, images, check_images):
    p = TableParser()
    p.feed(page_html)
    if not p.done or not p.rows:
        fail("no table after a 'N changes we tested' heading")
    header = [c for c, _ in p.rows[0]]
    if header != HEADER:
        fail("table header changed: %r" % header)
    rows = p.rows[1:]
    if len(rows) < MIN_ROWS:
        fail("only %d rows" % len(rows))
    if p.count != len(rows):
        fail("heading says %d changes, table has %d rows" % (p.count, len(rows)))

    seen, entries, warnings = {}, [], []
    for r in rows:
        if len(r) != 5:
            fail("row with %d cells: %r" % (len(r), r[0][0] if r else r))
        change, setting, changed, slipped = (c for c, _ in r[:4])
        test_title, test_href = r[4]
        if not test_href or not re.fullmatch(r"/blog/[a-z0-9-]+", test_href):
            fail("row %r: full-test link %r is not a riffkit.ai blog path" % (change, test_href))
        a = anchor(change, seen)
        content = a.replace("-", "_")
        test_url = "%s%s?%s&utm_content=%s" % (SITE, test_href, UTM, content)
        mode = "" if re.search(r"\bAdapt\b", setting) else "mode=swap&"
        app_url = "%s/app/?%s%s&utm_content=%s" % (SITE, mode, UTM, content)
        image = images.get(change)
        if image:
            image_url = "%s/showcase/%s" % (SITE, image)
            if check_images and not head_ok(image_url):
                fail("image for %r did not answer 200: %s" % (change, image_url))
        else:
            image_url = None
            warnings.append("no image for %r" % change)
        entries.append(dict(change=change, anchor=a, setting=setting, changed=changed, slipped=slipped,
                            test_title=test_title, test_url=test_url, app_url=app_url, image_url=image_url,
                            tool="Adapt" if not mode else "Swap"))

    n = len(entries)
    src = "%s%s?%s&utm_content=source" % (SITE, SOURCE_PATH, UTM)
    out = []
    out.append("# AI video edit recipes\n")
    out.append("%d changes we made to existing AI video clips with [Riffkit](%s/?%s&utm_content=intro): "
               "outfits, hair, objects, products, people, pets, cars, backgrounds and weather. "
               "Each one says what it cost, what changed and what slipped.\n" % (n, SITE, UTM))
    out.append("Every clip here is one we made ourselves with AI. Each recipe links to its full test, with the exact "
               "words we typed, a side-by-side video and the frame checks. To make the same change on a clip of "
               "your own, open the full test, take the words we typed, put in your own details and run it in Swap.\n")
    out.append("Read from [riffkit.ai](%s) on %s. Credits are what each run cost when we tested it. Swap bills "
               "per second of finished video, so a shorter clip or a 480p draft costs less.\n" % (src, date))
    out.append("| Change | Clip and setting |\n|---|---|")
    for e in entries:
        out.append("| [%s](#%s) | %s |" % (e["change"], e["anchor"], e["setting"]))
    out.append("")
    for e in entries:
        out.append("## %s\n" % e["change"])
        if e["image_url"]:
            out.append("[![%s: the original on the left, the %s result on the right](%s)](%s)\n"
                       % (e["change"], e["tool"], e["image_url"], e["test_url"]))
        out.append("- **Clip and setting:** %s" % e["setting"])
        out.append("- **What changed:** %s" % e["changed"])
        out.append("- **What slipped:** %s\n" % e["slipped"])
        out.append("[Full test: %s](%s) · [Try it in Riffkit](%s)\n" % (e["test_title"], e["test_url"], e["app_url"]))
    out.append("## How this list is made\n")
    out.append("A GitHub Action reads the table on [riffkit.ai](%s) every week and rebuilds this README with "
               "`scripts/build_readme.py`. The images are the comparison images from each full test. When a new "
               "test is added to that page, it shows up here.\n" % src)
    out.append("Text and images © Riffkit.\n")
    readme = "\n".join(out)

    m = BANNED_RE.search(readme)
    if m:
        fail("banned word %r" % m.group(0))
    m = NEGATIVE_RE.search(readme)
    if m:
        fail("phrase %r" % m.group(0))
    for url in LINK_RE.findall(readme):
        if not url.startswith(SITE + "/"):
            fail("link outside riffkit.ai: %s" % url)
        if "/showcase/" not in url and "utm_source=edit_recipes" not in url:
            fail("link without utm: %s" % url)
    return readme, warnings


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 1:
        fail("usage: build_readme.py page.html [--date YYYY-MM-DD] [--check-images]")
    date = datetime.date.today().isoformat()
    if "--date" in argv:
        date = argv[argv.index("--date") + 1]
        args = [a for a in args if a != date]
    with open(args[0], encoding="utf-8") as f:
        page_html = f.read()
    with open(os.path.join(ROOT, "images.json"), encoding="utf-8") as f:
        images = {k: v for k, v in json.load(f).items() if not k.startswith("_")}
    readme, warnings = build(page_html, date, images, "--check-images" in argv)
    for w in warnings:
        sys.stderr.write("build_readme: %s\n" % w)
    with open(os.path.join(ROOT, "README.md"), "w", encoding="utf-8") as f:
        f.write(readme)
    print("README.md: %d bytes" % len(readme.encode("utf-8")))


if __name__ == "__main__":
    main(sys.argv[1:])
