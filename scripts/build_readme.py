#!/usr/bin/env python3
"""Rebuild README.md from the test table on riffkit.ai.

    curl -fsSL -A "ai-video-edit-recipes" https://riffkit.ai/blog/edit-existing-video-with-ai -o page.html
    python3 scripts/build_readme.py page.html [--date YYYY-MM-DD] [--check-links]

The page is the only source of the recipes. This script keeps only the table's five columns
(change, clip and setting, what changed, what slipped, full test), adds the comparison image named
in images.json, writes the links, and writes README.md only if every check passes. With
--check-links it also fetches each full-test page and each image, and requires every image to
appear on its row's full-test page. Standard library only.
"""
import argparse
import datetime
import json
import os
import re
import sys
import urllib.request
from html.parser import HTMLParser

SITE = "https://riffkit.ai"
SOURCE_PATH = "/blog/edit-existing-video-with-ai"
PROMPTS_PATH = "/blog/ai-video-editing-prompts"
UTM = "utm_source=edit_recipes&utm_medium=github"
HEADER = ["Change", "Clip and setting", "What changed", "What slipped", "Full test"]
HEADING_RE = re.compile(r"^(\d+) changes we tested\b", re.I)
MIN_ROWS = 10
# Sentences the README repeats from the page. If the page stops saying one, the build stops.
PAGE_SAYS = [
    "Every clip here is one we made ourselves with AI.",
    "Credits are what each run cost.",
    "Swap bills per second of finished video",
]
LINK_RE = re.compile(r"\]\((https?://[^)\s]+)\)")
MD_SPECIAL = re.compile(r"([\\`*_\[\]<>|#~])")
UA = "ai-video-edit-recipes (+https://github.com/riffkit/ai-video-edit-recipes)"

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


class PageParser(HTMLParser):
    """The page's visible text, and the first table after the 'N changes we tested' h2:
    each cell's text and the href of its link."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text = []
        self.skip = 0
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
        if tag in ("script", "style"):
            self.skip += 1
        if tag in ("br", "p", "li", "td", "th", "h1", "h2", "h3"):
            self._data(" ")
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
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        if tag in ("p", "li", "td", "th", "h1", "h2", "h3"):
            self._data(" ")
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
        if not self.skip:
            self._data(data)

    def _data(self, data):
        self.text.append(data)
        if self.in_h2:
            self.h2_text += data
        elif self.cell is not None:
            self.cell += data


def md(text):
    """Cell text as literal Markdown: nothing in it becomes a link, emphasis, tag or table cell."""
    return MD_SPECIAL.sub(r"\\\1", text)


def anchor(text, seen):
    """GitHub's heading anchor: lower case, punctuation dropped, spaces to hyphens, -1/-2 for repeats."""
    a = re.sub(r"[^\w\- ]", "", text.lower()).replace(" ", "-")
    n = seen.get(a, 0)
    seen[a] = n + 1
    return a if n == 0 else "%s-%d" % (a, n)


def fail(msg):
    sys.stderr.write("build_readme: %s; README.md not written\n" % msg)
    sys.exit(1)


def fetch(url, method="GET"):
    req = urllib.request.Request(url, method=method, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            if r.status != 200:
                return None
            return r.read().decode("utf-8", "replace") if method == "GET" else ""
    except Exception:
        return None


def build(page_html, date, images, check_links):
    p = PageParser()
    p.feed(page_html)
    if not p.done or not p.rows:
        fail("no table after a 'N changes we tested' heading")
    page_text = " ".join("".join(p.text).split())
    for sentence in PAGE_SAYS:
        if sentence not in page_text:
            fail("the page no longer says %r" % sentence)
    header = [c for c, _ in p.rows[0]]
    if header != HEADER:
        fail("table header changed: %r" % header)
    rows = p.rows[1:]
    if len(rows) < MIN_ROWS:
        fail("only %d rows" % len(rows))
    if p.count != len(rows):
        fail("heading says %d changes, table has %d rows" % (p.count, len(rows)))
    names = [r[0][0] if r else "" for r in rows]
    stale = sorted(set(images) - set(names))
    if stale:
        fail("images.json names rows that are not in the table: %s" % ", ".join(stale))

    seen, entries, warnings, pages = {}, [], [], {}
    for r in rows:
        if len(r) != 5:
            fail("row with %d cells: %r" % (len(r), r[0][0] if r else r))
        change, setting, changed, slipped = (c for c, _ in r[:4])
        test_title, test_href = r[4]
        if not all((change, setting, changed, slipped, test_title)):
            fail("row %r has an empty cell" % change)
        if not test_href or not re.fullmatch(r"/blog/[a-z0-9-]+", test_href):
            fail("row %r: full-test link %r is not a riffkit.ai blog path" % (change, test_href))
        a = anchor(change, seen)
        content = a.replace("-", "_")
        test_url = "%s%s?%s&utm_content=%s" % (SITE, test_href, UTM, content)
        tool = "Adapt" if re.search(r"\bAdapt\b", setting) else "Swap"
        app_url = "%s/app/?mode=%s&%s&utm_content=%s" % (SITE, tool.lower(), UTM, content)
        if check_links and test_href not in pages:
            pages[test_href] = fetch(SITE + test_href)
            if pages[test_href] is None:
                fail("full test for %r did not answer 200: %s%s" % (change, SITE, test_href))
        image = images.get(change)
        image_url = None
        if image:
            image_url = "%s/showcase/%s" % (SITE, image)
            if check_links:
                if fetch(image_url, "HEAD") is None:
                    fail("image for %r did not answer 200: %s" % (change, image_url))
                if "/showcase/%s" % image not in pages[test_href]:
                    fail("image for %r is not on its full-test page %s: %s" % (change, test_href, image))
        else:
            warnings.append("no image for %r" % change)
        entries.append(dict(change=change, anchor=a, setting=setting, changed=changed, slipped=slipped,
                            test_title=test_title, test_url=test_url, app_url=app_url, image_url=image_url,
                            tool=tool))

    if check_links and fetch(SITE + PROMPTS_PATH) is None:
        fail("the prompts page did not answer 200: %s%s" % (SITE, PROMPTS_PATH))

    n = len(entries)
    src = "%s%s?%s&utm_content=source" % (SITE, SOURCE_PATH, UTM)
    out = []
    out.append("# AI video edit recipes\n")
    out.append("%d changes we made to existing AI video clips with [Riffkit](%s/?%s&utm_content=intro): "
               "outfits, hair, objects, products, people, pets, cars, backgrounds and weather. "
               "Each one gives the clip and setting, what changed and what slipped.\n" % (n, SITE, UTM))
    out.append("Every clip here is one we made ourselves with AI. Each one links to its full test on riffkit.ai, "
               "with the settings, what we asked for and what we checked. To make the same change on a clip of "
               "your own, follow the steps in its full test.\n")
    out.append("For the wording, see [AI video editing prompts](%s%s?%s&utm_content=prompts): requests we ran, word for "
               "word, with what came back.\n" % (SITE, PROMPTS_PATH, UTM))
    out.append("Read from [riffkit.ai](%s) on %s. Credits are what each run cost when we tested it. Swap bills "
               "per second of finished video, so a shorter clip or a 480p draft costs less.\n" % (src, date))
    out.append("| Change | Clip and setting |\n|---|---|")
    for e in entries:
        out.append("| [%s](#%s) | %s |" % (md(e["change"]), e["anchor"], md(e["setting"])))
    out.append("")
    for e in entries:
        out.append("## %s\n" % md(e["change"]))
        if e["image_url"]:
            out.append("[![%s: the original on the left, the %s result on the right](%s)](%s)\n"
                       % (md(e["change"]), e["tool"], e["image_url"], e["test_url"]))
        out.append("- **Clip and setting:** %s" % md(e["setting"]))
        out.append("- **What changed:** %s" % md(e["changed"]))
        out.append("- **What slipped:** %s\n" % md(e["slipped"]))
        out.append("[Full test: %s](%s) · [Open %s in Riffkit](%s)\n"
                   % (md(e["test_title"]), e["test_url"], e["tool"], e["app_url"]))
    out.append("## How this list is made\n")
    out.append("A GitHub Action reads the table on [riffkit.ai](%s) every Monday and rebuilds this README with "
               "`scripts/build_readme.py`. Each image is the comparison image on that row's full test. When a new "
               "test is added to that page, it shows up here.\n" % src)
    out.append("Text and images © Riffkit.\n")
    readme = "\n".join(out)

    for url in LINK_RE.findall(readme):
        if not url.startswith(SITE + "/"):
            fail("link outside riffkit.ai: %s" % url)
        if "/showcase/" not in url and "utm_source=edit_recipes" not in url:
            fail("link without utm: %s" % url)
    return readme, warnings


def main(argv):
    ap = argparse.ArgumentParser(description="Rebuild README.md from the test table on riffkit.ai.")
    ap.add_argument("page", help="the saved HTML of %s%s" % (SITE, SOURCE_PATH))
    ap.add_argument("--date", default=datetime.date.today().isoformat(), help="date to print (YYYY-MM-DD)")
    ap.add_argument("--check-links", action="store_true", help="fetch each full test and image")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
        fail("--date must be YYYY-MM-DD")
    with open(args.page, encoding="utf-8") as f:
        page_html = f.read()
    with open(os.path.join(ROOT, "images.json"), encoding="utf-8") as f:
        images = {k: v for k, v in json.load(f).items() if not k.startswith("_")}
    readme, warnings = build(page_html, args.date, images, args.check_links)
    for w in warnings:
        sys.stderr.write("build_readme: %s\n" % w)
    with open(os.path.join(ROOT, "README.md"), "w", encoding="utf-8") as f:
        f.write(readme)
    print("README.md: %d bytes" % len(readme.encode("utf-8")))


if __name__ == "__main__":
    main(sys.argv[1:])
