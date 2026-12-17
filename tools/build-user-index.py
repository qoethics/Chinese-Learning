#!/usr/bin/env python3
"""Scan user/*/ for note files named `<title>-YYYYMMDD-HHMM.html`
and sync them into that user's index.html notes list, and rebuild that
user's aggregated vocabulary page (vocab.html).

Only the block between the AUTO:START / AUTO:END markers is rewritten.
Cards for legacy files that don't match the naming pattern are left alone.

Usage:
  python3 tools/build-user-index.py [--check]
"""
import html
import json
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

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


CHIP_RE = re.compile(
    r'<span\b[^>]*\bclass="[^"]*\bnote-vocab-chip\b[^"]*"[^>]*>.*?</span>',
    re.S,
)
WORD_ATTR_RE = re.compile(r'\bdata-word="([^"]*)"')
RT_RE = re.compile(r"<rt([^>]*)>(.*?)</rt>", re.S)
INFO_RE = re.compile(
    r"window\.NOTE_VOCAB_INFO\s*=\s*(\{.*?\});[ \t]*\r?\n",
    re.S,
)
LINE_TAG_RE = re.compile(
    r'<div\b[^>]*\bclass="[^"]*\bline\b[^"]*"[^>]*>',
    re.S,
)
DATA_TEXT_RE = re.compile(r'\bdata-text="([^"]*)"')
TAG_RE = re.compile(r"<[^>]+>")


def strip_tags(text):
    return html.unescape(TAG_RE.sub("", text)).strip()


def parse_pinyin(inner):
    pys, parts = [], []
    for attrs, txt in RT_RE.findall(inner):
        syllable = strip_tags(txt)
        if not syllable:
            continue
        m = re.search(r"tone-(\d)", attrs)
        esc = html.escape(syllable)
        if m:
            cls = f"tone-{m.group(1)}"
            parts.append(f'<span class="{cls}">{esc}</span>')
        else:
            parts.append(esc)
        pys.append(syllable)
    return " ".join(pys), " ".join(parts)


def span_text(body, cls):
    m = re.search(
        r'<span class="[^"]*\b' + cls + r'\b[^"]*">(.*?)</span>', body, re.S
    )
    return strip_tags(m.group(1)) if m else ""


def parse_defs(info_html):
    defs = []
    if not info_html:
        return defs
    for m in re.finditer(
        r'<div class="studio-vocab-pop-def([^"]*)">(.*?)</div>', info_html, re.S
    ):
        if "studio-vocab-pop-miss" in m.group(1):
            continue
        body = m.group(2)
        level = span_text(body, "studio-vocab-pop-level")
        meta = span_text(body, "studio-vocab-pop-meta")
        en = span_text(body, "studio-vocab-pop-en")
        pinyin, pos = "", ""
        if "·" in meta:
            left, right = meta.split("·", 1)
            pinyin, pos = left.strip(), right.strip()
        elif meta:
            pos = meta
        defs.append({"level": level, "pinyin": pinyin, "pos": pos, "en": en})
    return defs


def parse_chips(src):
    chips = []
    for m in CHIP_RE.finditer(src):
        tag_html = m.group(0)
        gt = tag_html.find(">")
        if gt < 0:
            continue
        open_tag = tag_html[:gt]
        inner = tag_html[gt + 1:]
        if inner.endswith("</span>"):
            inner = inner[: -len("</span>")]
        wm = WORD_ATTR_RE.search(open_tag)
        if not wm:
            continue
        word = html.unescape(wm.group(1)).strip()
        if word:
            chips.append((word, inner))
    return chips


def scan_note_vocab(path):
    src = path.read_text(encoding="utf-8", errors="ignore")
    m = NOTE_RE.match(path.name)
    dt = None
    title = path.stem
    if m:
        try:
            dt = datetime.strptime(m.group("ymd") + m.group("hm"), "%Y%m%d%H%M")
        except ValueError:
            dt = None
        raw = m.group("title")
        title = strip_emoji(raw).lstrip("#- ").strip(" -") or path.stem
    lines = []
    for tag in LINE_TAG_RE.findall(src):
        tm = DATA_TEXT_RE.search(tag)
        if tm:
            lines.append(html.unescape(tm.group(1)))
    body_text = "\n".join(lines)
    info = {}
    im = INFO_RE.search(src)
    if im:
        try:
            parsed = json.loads(im.group(1))
            if isinstance(parsed, dict):
                info = parsed
        except ValueError:
            info = {}
    words, seen = [], set()
    for word, inner in parse_chips(src):
        if word in seen:
            continue
        seen.add(word)
        pinyin, pinyin_html = parse_pinyin(inner)
        defs = parse_defs(info.get(word, ""))
        if not pinyin and defs:
            pinyin = defs[0].get("pinyin", "")
            pinyin_html = html.escape(pinyin)
        words.append(
            {
                "word": word,
                "pinyin": pinyin,
                "pinyin_html": pinyin_html,
                "defs": defs,
            }
        )
    if not words:
        return None
    return {
        "name": path.name,
        "title": title,
        "date": f"{dt.year}年{dt.month}月{dt.day}日" if dt else "",
        "dt": dt,
        "words": words,
        "body_text": body_text,
    }


def render_defs_html(defs):
    if not defs:
        return '<div class="v-def v-miss">未收录</div>'
    out = []
    for d in defs:
        parts = []
        if d.get("level"):
            parts.append(f'<span class="v-level">{html.escape(d["level"])}</span>')
        if d.get("pos"):
            parts.append(f'<span class="v-pos">{html.escape(d["pos"])}</span>')
        if d.get("en"):
            parts.append(f'<span class="v-en">{html.escape(d["en"])}</span>')
        out.append('<div class="v-def">' + "".join(parts) + "</div>")
    return "".join(out)


def vocab_card_html(word_count):
    return (
        '      <a class="note" href="./vocab.html">\n'
        '        <span class="note-icon">📒</span>\n'
        '        <span class="note-body">\n'
        '          <span class="note-title">生词总表</span>\n'
        f'          <span class="note-desc">全部笔记生词 · {word_count} 词</span>\n'
        '        </span>\n'
        '        <span class="note-arrow">→</span>\n'
        '      </a>\n'
    )


VOCAB_CSS = """
  * { box-sizing: border-box; }
  body { margin: 0; color: #3f3d4d; line-height: 1.7; -webkit-font-smoothing: antialiased;
    font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", system-ui, -apple-system, sans-serif;
    background-color: #fdfbff;
    background-image: radial-gradient(circle at 6% -4%, #ffe3ee 0%, transparent 42%),
      radial-gradient(circle at 96% 4%, #e7e1ff 0%, transparent 40%),
      radial-gradient(circle at 50% 104%, #ddfaf0 0%, transparent 46%);
    background-attachment: fixed; }
  .page { max-width: 920px; margin: 0 auto; padding: 0 1.15rem 4rem; }
  .hero { text-align: center; padding: 2.8rem 1rem 1rem; }
  .hero h1 { margin: 0 0 .5rem; font-size: clamp(1.6rem, 5vw, 2.2rem); font-weight: 600; letter-spacing: .12em;
    background: linear-gradient(100deg, #ef9cb4 0%, #a793e6 48%, #6fc7ab 100%);
    -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent; color: transparent; }
  .hero .sub { margin: 0; font-size: .8rem; letter-spacing: .05em; color: #a49dba; }
  .hero .back { display: inline-block; margin-top: .9rem; font-size: .78rem; color: #7a6bb5;
    text-decoration: none; border-bottom: 1px dashed #c9c1dd; }
  .hero .back:hover { color: #a793e6; border-bottom-color: #a793e6; }
  .vocab-list { display: grid; gap: .7rem; margin-top: 1.4rem; }
  .v-row { display: grid; grid-template-columns: 132px minmax(0, 1fr) 220px; gap: .4rem 1.1rem; align-items: start;
    padding: .8rem 1rem; border-radius: 16px; background: rgba(255,255,255,.88);
    border: 1px solid rgba(160,140,200,.16); box-shadow: 0 12px 32px -24px rgba(120,100,170,.6); }
  .v-word { font-size: 1.32rem; font-weight: 600; letter-spacing: .04em; line-height: 1.4; }
  .v-pinyin { font-size: .82rem; font-weight: 600; color: #8a8494; margin-top: 2px; }
  .tone-1 { color: #E53935; } .tone-2 { color: #EF6C00; } .tone-3 { color: #2E7D32; }
  .tone-4 { color: #1565C0; } .tone-5 { color: #9E9E9E; }
  .v-defs { display: flex; flex-direction: column; gap: 2px; font-size: .84rem; min-width: 0; }
  .v-def { display: flex; flex-wrap: wrap; gap: .35rem; align-items: baseline; }
  .v-level { font-size: .7rem; font-weight: 700; color: #9D174D; background: #fdf2f8; border-radius: 999px; padding: 0 7px; white-space: nowrap; }
  .v-pos { font-size: .72rem; color: #8a8494; font-style: italic; }
  .v-en { color: #3f3d4d; }
  .v-miss { color: #8a8494; font-style: italic; }
  .v-meta { font-size: .74rem; color: #8a8494; display: flex; flex-direction: column; gap: 3px; }
  .v-count { font-weight: 700; color: #7a6bb5; }
  .v-src { display: flex; flex-wrap: wrap; gap: .25rem .45rem; }
  .v-src a { color: #7a6bb5; text-decoration: none; border-bottom: 1px dashed #d7c9ee; }
  .v-src a:hover { color: #a793e6; border-bottom-color: #a793e6; }
  .empty { margin-top: 2rem; text-align: center; color: #a49dba; font-size: .85rem; }
  @media (max-width: 640px) {
    .v-row { grid-template-columns: 1fr; gap: .35rem; }
  }
"""


def build_vocab_page(user_dir):
    index = user_dir / "index.html"
    notes = []
    if index.exists():
        for p in sorted(user_dir.iterdir()):
            if not p.is_file() or p.suffix.lower() != ".html":
                continue
            if p.name in ("index.html", "vocab.html"):
                continue
            note = scan_note_vocab(p)
            if note:
                notes.append(note)
    else:
        return None, 0
    notes.sort(
        key=lambda n: (
            n["dt"] is not None,
            n["dt"] or datetime.min,
            n["name"],
        ),
        reverse=True,
    )
    entries = {}
    order = []
    for note in notes:
        for w in note["words"]:
            word = w["word"]
            e = entries.get(word)
            if e is None:
                e = {
                    "word": word,
                    "pinyin": w["pinyin"],
                    "pinyin_html": w["pinyin_html"],
                    "defs": [],
                    "def_sigs": set(),
                    "count": 0,
                    "sources": [],
                }
                entries[word] = e
                order.append(word)
            elif not e["pinyin"] and w["pinyin"]:
                e["pinyin"] = w["pinyin"]
                e["pinyin_html"] = w["pinyin_html"]
            for d in w["defs"]:
                sig = (d["level"], d["pos"], d["en"])
                if sig not in e["def_sigs"]:
                    e["def_sigs"].add(sig)
                    e["defs"].append(d)
            cnt = note["body_text"].count(word)
            e["count"] += cnt
            e["sources"].append(
                {
                    "name": note["name"],
                    "title": note["title"],
                    "date": note["date"],
                    "count": cnt,
                }
            )
    if not entries:
        return None, 0
    src = index.read_text(encoding="utf-8")
    hm = re.search(r"<h1[^>]*>(.*?)</h1>", src, re.S)
    student = strip_tags(hm.group(1)) if hm else user_dir.name[:1].upper() + user_dir.name[1:]
    rows = []
    for word in order:
        e = entries[word]
        srcs = []
        for s in e["sources"]:
            label = f"《{html.escape(s['title'])}》"
            if s["count"] > 1:
                label += f" ×{s['count']}"
            title_attr = html.escape(s["date"], quote=True)
            srcs.append(
                f'<a href="./{quote(s["name"])}" title="{title_attr}">{label}</a>'
            )
        rows.append(
            '      <article class="v-row">\n'
            "        <div>\n"
            f'          <div class="v-word">{html.escape(e["word"])}</div>\n'
            f'          <div class="v-pinyin">{e["pinyin_html"]}</div>\n'
            "        </div>\n"
            f'        <div class="v-defs">{render_defs_html(e["defs"])}</div>\n'
            '        <div class="v-meta">\n'
            f'          <div class="v-count">出现 {e["count"]} 次</div>\n'
            f'          <div class="v-src">来源：{"".join(srcs)}</div>\n'
            "        </div>\n"
            "      </article>\n"
        )
    if rows:
        body_html = '    <div class="vocab-list">\n' + "".join(rows) + "    </div>\n"
    else:
        body_html = '    <div class="empty">还没有带生词表的笔记</div>\n'
    page = (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '<meta charset="UTF-8">\n'
        "<script>\n"
        "if (location.protocol !== 'file:') {\n"
        "  (function () {\n"
        "    var p = location.pathname;\n"
        "    if (!/\\/$/.test(p)) {\n"
        "      p = /\\.[^\\/]+$/.test(p) ? p.slice(0, p.lastIndexOf('/') + 1) : p + '/';\n"
        "      var b = document.createElement('base');\n"
        "      b.href = p;\n"
        "      document.head.appendChild(b);\n"
        "    }\n"
        "  })();\n"
        "}\n"
        "</script>\n"
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(student)} · 生词总表</title>\n"
        f"<style>{VOCAB_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        '<div class="page">\n'
        '  <header class="hero">\n'
        f"    <h1>{html.escape(student)} · 生词总表</h1>\n"
        f'    <p class="sub">{len(entries)} 个生词 · 来自 {len(notes)} 篇笔记</p>\n'
        '    <a class="back" href="index.html">← 回到学生页面</a>\n'
        "  </header>\n"
        f"{body_html}"
        "</div>\n"
        "</body>\n"
        "</html>\n"
    )
    return page, len(entries)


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


def build_user(user_dir, vocab_count=0):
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
        if vocab_count:
            cards = vocab_card_html(vocab_count) + cards
        auto = f"      {START}\n{cards}      {END}"
        new_body = "\n\n" + auto + (("\n\n" + manual) if manual else "")

    new_src = src[:m.start("body")] + new_body + src[m.end("body"):]
    return new_src if new_src != src else None


def main():
    check = "--check" in sys.argv[1:]
    changed = []
    for d in sorted(p for p in USER_DIR.iterdir() if p.is_dir()):
        vocab_src, vocab_count = build_vocab_page(d)
        vocab_path = d / "vocab.html"
        vocab_changed = False
        if vocab_src is not None:
            old_vocab = (
                vocab_path.read_text(encoding="utf-8") if vocab_path.exists() else None
            )
            vocab_changed = old_vocab != vocab_src
        result = build_user(d, vocab_count)
        index_changed = result is not None
        if not vocab_changed and not index_changed:
            continue
        changed.append(d.name)
        if not check:
            if vocab_changed:
                vocab_path.write_text(vocab_src, encoding="utf-8")
            if index_changed:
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
