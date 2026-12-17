#!/usr/bin/env python3
"""Scan user/*/ for note files named `<title>-YYYYMMDD-HHMM.html`
and sync them into that user's index.html notes list.

Only the block between the AUTO:START / AUTO:END markers is rewritten.
Cards for legacy files that don't match the naming pattern are left alone.

Usage:
  python3 tools/build-user-index.py [--check]
"""
import html
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USER_DIR = ROOT / "user"

NOTE_RE = re.compile(r"^(?P<title>.+)-(?P<ymd>\d{8})-(?P<hm>\d{4})\.html$")
NOTES_RE = re.compile(
    r'(?P<open><div class="notes">)(?P<body>.*?)(?P<close>\n\s*</div>\s*</section>)',
    re.S,
)
CARD_RE = re.compile(
    r'[ \t]*(?:<!-- \d{4}-\d{2}-\d{2} -->\s*)?<a class="note" href="\./(?P<href>[^"]+)">.*?</a>[ \t]*\n?',
    re.S,
)
START = "<!-- AUTO:START（自动生成，勿手改） -->"
END = "<!-- AUTO:END -->"


def strip_emoji(text):
    return "".join(
        ch for ch in text
        if not unicodedata.category(ch).startswith("S")
        and unicodedata.category(ch) != "Mn"
    ).strip()


def card_html(name, file_name, dt):
    day = dt.day
    title = strip_emoji(NOTE_RE.match(file_name).group("title")) or NOTE_RE.match(file_name).group("title")
    href = html.escape(file_name, quote=True)
    title_esc = html.escape(title)
    desc = f"{dt.year}年{dt.month}月{dt.day}日"
    return (
        f'      <a class="note" href="./{href}">\n'
        f'        <span class="note-icon">{day}</span>\n'
        f'        <span class="note-body">\n'
        f'          <span class="note-title">《{title_esc}》</span>\n'
        f'          <span class="note-desc">{desc}</span>\n'
        f'        </span>\n'
        f'        <span class="note-arrow">→</span>\n'
        f'      </a>\n'
    )


def scan_notes(user_dir):
    notes = []
    for f in user_dir.iterdir():
        if not f.is_file():
            continue
        m = NOTE_RE.match(f.name)
        if not m:
            continue
        try:
            dt = datetime.strptime(m.group("ymd") + m.group("hm"), "%Y%m%d%H%M")
        except ValueError:
            continue
        notes.append((dt, f.name))
    notes.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return notes


def normalize_manual(text):
    lines = [line.rstrip() for line in text.splitlines()]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    out = []
    for line in lines:
        if not line.strip() and out and not out[-1].strip():
            continue
        out.append(line)
    return "\n".join(out)


def build_user(user_dir):
    index = user_dir / "index.html"
    if not index.exists():
        return None
    src = index.read_text(encoding="utf-8")
    m = NOTES_RE.search(src)
    if not m:
        return None

    notes = scan_notes(user_dir)
    body = m.group("body")

    si = body.find(START)
    ei = body.find(END)
    if si != -1 and ei != -1 and ei > si:
        manual = body[:si] + body[ei + len(END):]
    else:
        manual = body

    managed = {n[1] for n in notes}
    if managed:
        manual = CARD_RE.sub(
            lambda c: "" if c.group("href") in managed else c.group(0), manual
        )
    manual = normalize_manual(manual)

    if not notes:
        if si == -1 and ei == -1:
            return None
        new_body = ("\n\n" + manual) if manual else "\n"
    else:
        cards = "".join(card_html(user_dir.name, fn, dt) + "\n" for dt, fn in notes)
        auto = f"      {START}\n{cards}      {END}"
        new_body = "\n\n" + auto + (("\n\n" + manual) if manual else "")

    new_src = src[:m.start("body")] + new_body + src[m.end("body"):]
    return new_src if new_src != src else None


def main():
    check = "--check" in sys.argv[1:]
    changed = []
    for d in sorted(p for p in USER_DIR.iterdir() if p.is_dir()):
        result = build_user(d)
        if result is None:
            continue
        changed.append(d.name)
        if not check:
            (d / "index.html").write_text(result, encoding="utf-8")
    if check:
        if changed:
            print("需要更新: " + ", ".join(changed))
            sys.exit(1)
        print("全部已是最新")
    else:
        print("已更新: " + (", ".join(changed) if changed else "无"))


if __name__ == "__main__":
    main()
