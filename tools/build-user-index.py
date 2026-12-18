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
    pys, parts, tokens = [], [], []
    for attrs, txt in RT_RE.findall(inner):
        syllable = strip_tags(txt)
        if not syllable:
            continue
        m = re.search(r"tone-(\d)", attrs)
        esc = html.escape(syllable)
        tone = int(m.group(1)) if m else 0
        if m:
            cls = f"tone-{tone}"
            parts.append(f'<span class="{cls}">{esc}</span>')
        else:
            parts.append(esc)
        pys.append(syllable)
        tokens.append([syllable, tone])
    return " ".join(pys), " ".join(parts), tokens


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


_CEDICT = None


def get_cedict_extras():
    try:
        return json.loads(
            (ROOT / "new-hsk-vocab" / "cedict-extras.json").read_text(encoding="utf-8")
        )
    except Exception:
        return {}


def get_cedict():
    global _CEDICT
    if _CEDICT is None:
        try:
            src = (ROOT / "new-hsk-vocab" / "cedict.js").read_text(encoding="utf-8")
            start, end = src.find("{"), src.rfind("}")
            _CEDICT = json.loads(src[start:end + 1])
        except Exception:
            _CEDICT = {}
        extras = get_cedict_extras()
        if extras:
            _CEDICT = dict(_CEDICT)
            for word, entries in extras.items():
                _CEDICT[word] = entries
    return _CEDICT


def cedict_defs(word):
    entries = get_cedict().get(word) or []
    return [
        {"level": "", "pinyin": py, "pos": "", "en": en}
        for py, en in entries[:2]
    ]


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


def has_other_han(sentence, word):
    return bool(re.search(r"[\u3400-\u9fff]", sentence.replace(word, "")))


def parse_sentences(info_html):
    out = []
    if not info_html:
        return out
    for part in info_html.split('<div class="studio-vocab-pop-sent">')[1:]:
        tm = re.search(
            r'<span class="studio-vocab-pop-sent-text">(.*?)</span></div>', part, re.S
        )
        if not tm:
            continue
        text = strip_tags(tm.group(1))
        pys = []
        pm = re.search(r'<div class="studio-vocab-pop-py">(.*?)</div>', part, re.S)
        if pm:
            for tone, syl in re.findall(
                r'<span class="py-tone-(\d)">(.*?)</span>', pm.group(1), re.S
            ):
                pys.append([html.unescape(syl).strip(), int(tone)])
        out.append({"text": text, "py": pys})
    return out


def find_example_sentence(text, word):
    if not text or word not in text:
        return "", []
    fallback = ""
    for line in text.splitlines():
        for part in re.split(r"(?<=[。！？!?])", line):
            s = part.strip()
            if word not in s:
                continue
            if has_other_han(s, word):
                return s, []
            if not fallback:
                fallback = line.strip()
    return fallback, []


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
        pinyin, pinyin_html, pinyin_tokens = parse_pinyin(inner)
        info_html = info.get(word, "")
        defs = parse_defs(info_html)
        if not defs:
            defs = cedict_defs(word)
        if not pinyin and defs:
            pinyin = defs[0].get("pinyin", "")
            pinyin_html = html.escape(pinyin)
        example, example_py = "", []
        for sent in parse_sentences(info_html):
            if word in sent["text"] and has_other_han(sent["text"], word):
                example, example_py = sent["text"], sent["py"]
                break
        if not example:
            example, example_py = find_example_sentence(body_text, word)
        words.append(
            {
                "word": word,
                "pinyin": pinyin,
                "pinyin_html": pinyin_html,
                "defs": defs,
                "example": example,
                "example_py": example_py,
                "py_tokens": pinyin_tokens,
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
        return '<div class="v-def v-miss"><span data-i18n="missDef">未收录</span></div>'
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
  .hero .hero-actions { display: flex; justify-content: center; align-items: center; gap: .8rem; margin-top: .9rem; flex-wrap: wrap; }
  .hero .back { display: inline-block; font-size: .78rem; color: #7a6bb5;
    text-decoration: none; border-bottom: 1px dashed #c9c1dd; }
  .hero .back:hover { color: #a793e6; border-bottom-color: #a793e6; }
  .lang-btn { border: 1px solid #e5def3; background: #fff; color: #5b5672; border-radius: 999px;
    padding: 3px 12px; font-size: .74rem; cursor: pointer; font-family: inherit; }
  .lang-btn:hover { background: #f4eefe; border-color: #bfaee9; }
  .vocab-list { display: grid; gap: 1rem; margin-top: 1.4rem; }
  .vocab-group { display: block; }
  .vocab-group[hidden] { display: none; }
  .vocab-group-title { display: flex; align-items: center; gap: .45rem; cursor: pointer; list-style: none;
    padding: .55rem .85rem; border-radius: 12px; background: #faf8ff; border: 1px solid #e7e2f2;
    font-size: .86rem; color: #5b5672; }
  .vocab-group-title::-webkit-details-marker { display: none; }
  .vocab-group-title::before { content: '▾'; color: #a793e6; font-size: .78rem; }
  .vocab-group:not([open]) > .vocab-group-title::before { content: '▸'; }
  .vocab-group-title:hover { background: #f4eefe; border-color: #d7c9ee; }
  .vg-link { color: #7a6bb5; font-weight: 600; text-decoration: none; border-bottom: 1px dashed #d7c9ee; }
  .vg-link:hover { color: #a793e6; border-bottom-color: #a793e6; }
  .vocab-group-body { display: grid; gap: .7rem; margin-top: .7rem; }
  .v-row { display: grid; grid-template-columns: 132px minmax(0, 1fr) 220px; gap: .4rem 1.1rem; align-items: start;
    padding: .8rem 1rem; border-radius: 16px; background: rgba(255,255,255,.88);
    border: 1px solid rgba(160,140,200,.16); box-shadow: 0 12px 32px -24px rgba(120,100,170,.6); }
  .v-row[hidden] { display: none; }
  .vocab-filter { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; margin: 1.2rem 0 0; padding: .5rem .8rem;
    border-radius: 12px; background: #faf8ff; border: 1px solid #e7e2f2; font-size: .78rem; color: #6b6b7a; }
  .vocab-filter[hidden] { display: none; }
  .vocab-filter button { border: 1px solid #e5def3; background: #fff; color: #7a6bb5; border-radius: 999px;
    padding: 1px 10px; font-size: .72rem; cursor: pointer; font-family: inherit; }
  .vocab-filter button:hover { background: #f4eefe; }
  .vocab-head { display: grid; grid-template-columns: 132px minmax(0, 1fr) 220px; gap: .4rem 1.1rem;
    align-items: center; margin-top: 1.2rem; padding: 0 .2rem; font-size: .74rem; color: #8a8494; }
  .vhead-col { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; }
  .vhead-meta { justify-content: flex-start; }
  .shadow-btn { border: 1px solid #e5def3; background: #fff; color: #5b5672; border-radius: 999px;
    padding: 2px 10px; font-size: .7rem; cursor: pointer; font-family: inherit; }
  .shadow-btn:hover { background: #f4eefe; border-color: #bfaee9; }
  .shadow-btn.active { background: #a793e6; border-color: #a793e6; color: #fff; }
  .vocab-list.shadow-word .v-row:not(.revealed) .v-col-word > *,
  .vocab-list.shadow-defs .v-row:not(.revealed) .v-col-defs > * { visibility: hidden; }
  .vocab-list.shadow-word .v-row:not(.revealed),
  .vocab-list.shadow-defs .v-row:not(.revealed) { cursor: pointer; background: #faf8ff; }
  .vocab-list.shadow-word .v-row.revealed .v-col-word,
  .vocab-list.shadow-defs .v-row.revealed .v-col-defs { background: #fff7cf; border-radius: 8px; }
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
  .v-correct { font-size: .68rem; color: #1f7a4d; }
  .count-mode { display: flex; align-items: center; justify-content: center; gap: 6px; margin: 0 0 12px; font-size: .76rem; color: #8a8494; }
  .cm-label { color: #a49dba; }
  .cm-btn { border: 1px solid #e5def3; background: #fff; color: #5b5672; border-radius: 999px; padding: 2px 12px; font-size: .74rem; cursor: pointer; font-family: inherit; }
  .cm-btn:hover { background: #f4eefe; }
  .cm-btn.active { background: #a793e6; border-color: #a793e6; color: #fff; }
  .day-counter { display: flex; flex-wrap: wrap; gap: 6px; margin: .45rem 0 0; }
  .dc-chip { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: .72rem; background: #fff; border: 1px solid #e5def3; color: #5b5672; }
  .dc-chip.zero { background: #fff4f4; border-color: #f3c6c6; color: #b3261e; }
  .dc-chip.other { background: #e6f7ee; border-color: #a9dfbe; color: #1f7a4d; }
  .dc-chip.total { color: #7a6bb5; }
  .congrats-overlay { position: fixed; inset: 0; z-index: 9999; background: rgba(63,61,77,.38); display: flex; align-items: center; justify-content: center; padding: 1rem; }
  .congrats-overlay[hidden] { display: none; }
  .congrats-card { background: #fff; border-radius: 22px; padding: 1.4rem 1.8rem; text-align: center; box-shadow: 0 24px 60px -20px rgba(80,60,130,.6); border: 1px solid #e5def3; }
  .congrats-emoji { font-size: 2.6rem; line-height: 1.2; }
  .congrats-title { font-size: 1.15rem; font-weight: 700; color: #7a6bb5; margin: .3rem 0 .2rem; }
  .congrats-text { font-size: .82rem; color: #6b6b7a; margin-bottom: .9rem; }
  .congrats-close { border: none; background: #a793e6; color: #fff; border-radius: 999px; padding: 6px 22px; font-size: .82rem; cursor: pointer; font-family: inherit; }
  .congrats-close:hover { background: #927ddd; }
  .v-ex { display: flex; align-items: flex-start; gap: 5px; margin-top: 4px; font-size: .8rem; color: #4a4658; line-height: 1.45; }
  .v-ex-play { flex: none; width: 22px; height: 22px; border-radius: 50%; border: 1px solid #d7c9ee; background: #fff;
    color: #7a6bb5; font-size: 10px; line-height: 1; cursor: pointer; padding: 0; display: inline-flex;
    align-items: center; justify-content: center; user-select: none; }
  .v-ex-play:hover { background: #f4eefe; }
  .v-ex-text { min-width: 0; font-size: 1.05rem; line-height: 1.55; color: #3f3d4d; }
  .v-ex-text ruby { ruby-position: over; ruby-align: center; }
  .v-ex-text ruby rt { font-size: 0.55em; font-weight: 700; line-height: 1.2; padding: 0 1px; }
  .v-src { display: flex; flex-wrap: wrap; gap: .25rem .45rem; margin-top: 3px; }
  .v-src-item { display: inline-flex; flex-wrap: wrap; align-items: baseline; gap: .25rem; }
  .v-src a { color: #7a6bb5; text-decoration: none; border-bottom: 1px dashed #d7c9ee; }
  .v-src a:hover { color: #a793e6; border-bottom-color: #a793e6; }
  .v-src .v-date { font-size: .7rem; color: #8a8494; border-bottom-style: dotted; }
  .v-ticks { display: flex; gap: 4px; margin-top: 3px; }
  .vtick { width: 14px; height: 14px; border-radius: 4px; border: 1px solid #d7c9ee; background: #fff;
    display: inline-flex; align-items: center; justify-content: center; font-size: 10px; line-height: 1; color: #fff; }
  .vtick.on { background: #6fc7ab; border-color: #6fc7ab; }
  .vtick.on::after { content: '✓'; font-weight: 700; }
  .vtick { cursor: pointer; }
  .vtick:hover { border-color: #a793e6; }
  .empty { margin-top: 2rem; text-align: center; color: #a49dba; font-size: .85rem; }
  .mchart { margin: 1.4rem 0 0; padding: .9rem 1rem 1rem; border-radius: 16px; background: rgba(255,255,255,.88);
    border: 1px solid rgba(160,140,200,.16); box-shadow: 0 12px 32px -24px rgba(120,100,170,.6); }
  .mchart-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: .5rem; }
  .mchart-title { font-size: .95rem; font-weight: 700; color: #5b5672; }
  .mchart-sub { font-size: .72rem; color: #a49dba; }
  .mchart-body { display: flex; gap: 6px; margin-top: .8rem; }
  .mchart-y { flex: none; width: 26px; height: 180px; display: flex; flex-direction: column;
    justify-content: space-between; align-items: flex-end; font-size: .6rem; color: #a49dba;
    font-family: system-ui, sans-serif; }
  .mchart-main { flex: 1; min-width: 0; }
  .mchart-plot { position: relative; height: 180px; }
  .mchart-grid { position: absolute; inset: 0; display: flex; flex-direction: column; justify-content: space-between; pointer-events: none; }
  .mchart-grid span { display: block; border-top: 1px dashed rgba(160,140,200,.18); }
  .mchart-grid span:last-child { border-top: 1px solid rgba(160,140,200,.28); }
  .mchart-bars { position: relative; display: flex; align-items: flex-end; gap: 3px; height: 100%; }
  .mcol { flex: 1; min-width: 0; height: 100%; display: flex; align-items: flex-end; justify-content: center; border-radius: 4px; }
  .mcol.clickable { cursor: pointer; }
  .mcol.clickable:hover { background: rgba(167,147,230,.10); }
  .mcol.selected { background: rgba(167,147,230,.16); }
  .mbar { width: 100%; max-width: 22px; display: flex; flex-direction: column-reverse; border-radius: 4px 4px 0 0; overflow: hidden; }
  .mseg { display: block; width: 100%; flex: 0 0 auto; }
  .mchart-x { display: flex; gap: 3px; margin-top: 4px; }
  .mxlabel { flex: 1; min-width: 0; text-align: center; font-size: .55rem; color: #b3aac9; font-family: system-ui, sans-serif; }
  .mxlabel.today { color: #7a6bb5; font-weight: 700; }
  .mchart-legend { display: flex; flex-wrap: wrap; gap: .35rem .9rem; margin-top: .7rem; font-size: .74rem; color: #6b6b7a; }
  .mlegend-item i { display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 4px; vertical-align: -1px; }
  .mchart-empty { margin-top: .8rem; padding: .6rem 0; color: #a49dba; font-size: .8rem; }
  .mchart-detail { margin-top: .8rem; padding: .7rem .85rem; border-radius: 12px; background: #faf8ff;
    border: 1px solid #e7e2f2; font-size: .8rem; color: #5b5672; }
  .mchart-detail:empty { display: none; }
  .mdetail-head { font-weight: 700; color: #7a6bb5; margin-bottom: .35rem; }
  .mdetail-batch { margin-top: .45rem; }
  .mdetail-batch-title { font-size: .74rem; color: #8a8494; margin-bottom: .25rem; }
  .mdetail-words { display: flex; flex-wrap: wrap; gap: .35rem; }
  .mword { display: inline-flex; align-items: baseline; gap: 4px; padding: 2px 8px; border-radius: 8px;
    background: #fff; border: 1px solid #e5def3; color: #3f3d4d; font-size: .86rem; }
  .mword i { font-style: normal; font-size: .68rem; color: #8a8494; }
  .mword-cnt { font-size: .62rem; color: #1f7a4d; font-weight: 700; margin-left: 2px; }
  .review-games { margin-top: .8rem; padding-top: .8rem; border-top: 1px dashed #e5def3; }
  .rg-head { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; margin-bottom: .45rem; }
  .rg-title { font-size: .85rem; font-weight: 700; color: #5b5672; }
  .rg-stat { margin-left: auto; display: inline-flex; align-items: center; gap: .55rem; font-size: .74rem; color: #8a8494; }
  .rg-score { color: #7a6bb5; font-weight: 700; }
  .rg-reset { border: 1px solid #e5def3; background: #fff; color: #7a6bb5; border-radius: 8px; padding: 1px 8px; cursor: pointer; font-size: .78rem; }
  .rg-reset:hover { background: #f4eefe; }
  .rg-menu { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: .6rem; }
  .rg-btn { display: inline-flex; align-items: center; gap: 4px; padding: 5px 10px; border-radius: 10px;
    border: 1px solid #e5def3; background: #fff; color: #5b5672; font-size: .78rem; cursor: pointer; font-family: inherit; }
  .rg-btn small { font-size: .62rem; color: #a49dba; }
  .rg-btn:hover { background: #f4eefe; }
  .rg-btn.active { background: #a793e6; border-color: #a793e6; color: #fff; }
  .rg-btn.active small { color: rgba(255,255,255,.82); }
  .rg-body { min-height: 150px; padding: .8rem .9rem; border-radius: 12px; background: #fff; border: 1px solid #e5def3; }
  .rg-q { font-size: .82rem; color: #6b6b7a; margin-bottom: .45rem; }
  .rg-word { text-align: center; font-size: 1.9rem; font-weight: 600; letter-spacing: .06em; color: #3f3d4d; line-height: 1.4; }
  .rg-word .rg-py { display: block; text-align: center; font-size: .78rem; font-weight: 600; color: #8a8494; letter-spacing: .02em; }
  .rg-options { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 8px; margin-top: .6rem; }
  .rg-opt { padding: 8px 10px; border-radius: 10px; border: 1px solid #e5def3; background: #fff; color: #3f3d4d;
    font-size: .86rem; cursor: pointer; font-family: inherit; line-height: 1.35; }
  .rg-opt:hover { background: #f7f3fe; border-color: #bfaee9; }
  .rg-opt.correct { background: #e6f7ee; border-color: #7fcf9f; color: #1f7a4d; }
  .rg-opt.wrong { background: #fdecec; border-color: #f3a6a6; color: #b3261e; }
  .rg-opt small { display: block; font-size: .66rem; color: #8a8494; }
  .rg-fill-sent { font-size: 1.25rem; line-height: 2.3; text-align: center; color: #3f3d4d; }
  .rg-fill-sent ruby { ruby-position: over; ruby-align: center; }
  .rg-fill-sent ruby rt { font-size: .62em; font-weight: 700; line-height: 1.2; padding: 0 1px; }
  .rg-blank { display: inline-block; min-width: 3em; padding: 0 4px; border-bottom: 2px solid #bfaee9; color: #7a6bb5; font-weight: 700; }
  .rg-mole-target { font-size: .86rem; color: #5b5672; text-align: center; margin-bottom: .5rem; }
  .rg-mole-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; }
  .rg-mole-cell { padding: 9px 6px; border-radius: 10px; border: 1px solid #e5def3; background: #faf8ff;
    text-align: center; font-size: .84rem; font-weight: 600; color: #5b5672; cursor: pointer; line-height: 1.3; }
  .rg-mole-word { display: inline-block; font-size: 1.12rem; line-height: 1.25; }
  .rg-mole-word ruby { ruby-position: over; ruby-align: center; }
  .rg-mole-word ruby rt { font-size: .69em; font-weight: 700; line-height: 1.2; padding: 0 1px; }
  .rg-mole-cell:hover { background: #f1edfb; }
  .rg-mole-cell.hit { background: #e6f7ee; border-color: #7fcf9f; color: #1f7a4d; }
  .rg-mole-cell.miss { background: #fdecec; border-color: #f3a6a6; color: #b3261e; }
  .rg-mem-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; }
  .rg-mem-card { min-height: 54px; display: flex; align-items: center; justify-content: center; text-align: center;
    padding: 4px; border-radius: 10px; border: 1px solid #e5def3; background: #faf8ff; color: #b3aac9;
    font-size: .78rem; cursor: pointer; word-break: break-word; }
  .rg-mem-card.open { background: #fff; color: #3f3d4d; border-color: #bfaee9; }
  .rg-mem-card.matched { background: #e6f7ee; border-color: #7fcf9f; color: #1f7a4d; }
  .rg-feedback { min-height: 1.3em; margin-top: .5rem; font-size: .78rem; color: #8a8494; }
  .rg-feedback.ok { color: #1f7a4d; }
  .rg-feedback.bad { color: #b3261e; }
  .rg-empty { text-align: center; color: #a49dba; font-size: .8rem; padding: .6rem 0; }
  @media (max-width: 640px) {
    .v-row { grid-template-columns: 1fr; gap: .35rem; }
  }
"""


MEMORY_JS = """
(function () {
  var root = document.getElementById('memoryChart');
  if (!root) return;
  var batches = __BATCHES__;
  var INTERVALS = [1, 2, 4, 7, 15, 30];
  var COLORS = ['#ef9cb4', '#a793e6', '#6fc7ab', '#7ea9e0', '#f2a882', '#f7d98a', '#8fd8bd', '#c7a6e8', '#e89bb7', '#93c99f'];
  var PLOT_H = 180;
  var LANG_KEY = 'hsk.vocab.lang.v1';
  var lang = 'zh';
  try { lang = localStorage.getItem(LANG_KEY) === 'en' ? 'en' : 'zh'; } catch (e) { lang = 'zh'; }
  var I18N = {
    zh: {
      vocabTitle: '生词总表', wordsUnit: '个生词', fromPrefix: '来自', notesUnit: '篇笔记',
      backLink: '← 回到学生页面', countModeLabel: '复习次数显示', todayBtn: '今日', allBtn: '永久',
      colWord: '汉字 / 拼音', colDefs: '释义', colMeta: '记录', emptyVocab: '还没有带生词表的笔记', missDef: '未收录',
      congratsTitle: '恭喜你！', congratsText: '这批单词全部复习了一次！', congratsOk: '好的',
      chartTitle: '📈 艾宾浩斯复习计划',
      chartSub: '未来 30 天 · 复习节点 1 / 2 / 4 / 7 / 15 / 30 天 · x 轴：距今天数 · 今天 {d}',
      noDatedNotes: '还没有带日期的笔记',
      noFutureReview: '未来 30 天没有复习安排',
      legendItem: '《{t}》 · {d} · {n} 词',
      chartTip: '《{t}》 · 第 {n} 天复习 · {d} · {c} 词',
      colTitle: '{d} · {n} 词',
      todayShort: '今天',
      dayEmpty: '这天没有单词',
      gamesTitle: '🎮 复习游戏',
      restart: '重新开始',
      modePairs: '搭配', modePairsSub: 'Match',
      modeFill: '填空', modeFillSub: 'Fill Blank',
      modeMole: '打地鼠', modeMoleSub: 'Whack-a-Mole',
      modeMemory: '记忆配对', modeMemorySub: 'Memory',
      fillEmpty: '这批单词没有可用的例句',
      detailHead: '📅 {d}{suffix} · 共 {n} 词',
      detailToday: '（今天）',
      detailInDays: '（距今天 {n} 天）',
      batchTitle: '《{t}》 · 第 {n} 天复习 · {c} 词',
      filterBar: '只显示 {d} 的 {n} 个单词',
      showAll: '显示全部',
      counterZeroToday: '今日 0 次：{n} 词',
      counterZeroAll: '累计 0 次：{n} 词',
      counterOther: '其它：{n} 词',
      counterTotal: '共 {n} 词',
      tickReviewed: '已复习：{d}',
      tickHint: '点击打勾 / 取消',
      pairsQ: '🔤 把 “{w}” 和英文意思配对',
      pairsOk: '✅ 答对了！{w} = {e}',
      pairsBad: '❌ 错了。{w} = {e}',
      fillQ: '✏️ 选词填空',
      fillOk: '✅ 答对了！“{w}”',
      fillBad: '❌ 错了。正确答案：“{w}”',
      moleTarget: '🐹 找出拼音：',
      moleOk: '✅ 答对了！',
      moleBad: '❌ 错了',
      memQ: '🧠 把拼音和英文配对',
      memStatus: '已配对 {m} / {t}',
      memWin: '🎉 全部配对完成！'
    },
    en: {
      vocabTitle: 'Vocabulary List', wordsUnit: 'words', fromPrefix: 'from', notesUnit: 'notes',
      backLink: '← Back to student page', countModeLabel: 'Show review count', todayBtn: 'Today', allBtn: 'All time',
      colWord: 'Word / Pinyin', colDefs: 'Meaning', colMeta: 'Record', emptyVocab: 'No notes with vocabulary yet', missDef: 'Not in dictionary',
      congratsTitle: 'Congratulations!', congratsText: 'You reviewed every word in this batch at least once!', congratsOk: 'OK',
      chartTitle: '📈 Ebbinghaus Review Plan',
      chartSub: 'Next 30 days · intervals 1 / 2 / 4 / 7 / 15 / 30 days · x: days from today · today {d}',
      noDatedNotes: 'No dated notes yet',
      noFutureReview: 'No reviews scheduled in the next 30 days',
      legendItem: '《{t}》 · {d} · {n} words',
      chartTip: '《{t}》 · Day {n} review · {d} · {c} words',
      colTitle: '{d} · {n} words',
      todayShort: 'Today',
      dayEmpty: 'No words for this day',
      gamesTitle: '🎮 Review Games',
      restart: 'Restart',
      modePairs: 'Match', modePairsSub: '',
      modeFill: 'Fill in the blank', modeFillSub: '',
      modeMole: 'Whack-a-Mole', modeMoleSub: '',
      modeMemory: 'Memory', modeMemorySub: '',
      fillEmpty: 'No example sentences for this batch',
      detailHead: '📅 {d}{suffix} · {n} words',
      detailToday: ' (Today)',
      detailInDays: ' (in {n} days)',
      batchTitle: '《{t}》 · Day {n} review · {c} words',
      filterBar: 'Showing {n} words from {d}',
      showAll: 'Show all',
      counterZeroToday: 'Today 0×: {n} words',
      counterZeroAll: 'All-time 0×: {n} words',
      counterOther: 'Other: {n} words',
      counterTotal: 'Total: {n} words',
      tickReviewed: 'Reviewed: {d}',
      tickHint: 'Click to tick / untick',
      pairsQ: '🔤 Match “{w}” with its English meaning',
      pairsOk: '✅ Correct! {w} = {e}',
      pairsBad: '❌ Wrong. {w} = {e}',
      fillQ: '✏️ Fill in the blank',
      fillOk: '✅ Correct! “{w}”',
      fillBad: '❌ Wrong. Correct: “{w}”',
      moleTarget: '🐹 Find the pinyin for:',
      moleOk: '✅ Correct!',
      moleBad: '❌ Wrong',
      memQ: '🧠 Match pinyin ↔ English',
      memStatus: 'Matched {m} / {t}',
      memWin: '🎉 All matched!'
    }
  };
  function t(key, vars) {
    var s = (I18N[lang] && I18N[lang][key]);
    if (s == null) s = I18N.zh[key];
    if (s == null) s = key;
    if (vars) s = s.replace(/\\{(\\w+)\\}/g, function (_, k) { return vars[k] == null ? '' : String(vars[k]); });
    return s;
  }
  function applyStaticLang() {
    var els = document.querySelectorAll('[data-i18n]');
    for (var i = 0; i < els.length; i++) els[i].textContent = t(els[i].getAttribute('data-i18n'));
    document.documentElement.lang = lang === 'en' ? 'en' : 'zh-CN';
    var lb = document.getElementById('langBtn');
    if (lb) lb.textContent = lang === 'en' ? '🌐 中文' : '🌐 English';
    var stu = document.getElementById('studentName');
    var nm = stu ? stu.textContent : '';
    document.title = (nm ? nm + ' · ' : '') + t('vocabTitle');
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }
  function parseDate(s) {
    var p = String(s || '').split('-');
    if (p.length !== 3) return null;
    var d = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
    return isNaN(d.getTime()) ? null : d;
  }
  function addDays(d, n) {
    var x = new Date(d.getTime());
    x.setDate(x.getDate() + n);
    return x;
  }
  var MONTHS_EN = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  function fmtDate(d) {
    if (lang === 'en') return MONTHS_EN[d.getMonth()] + ' ' + d.getDate();
    return (d.getMonth() + 1) + '月' + d.getDate() + '日';
  }
  var CORRECT_KEY = 'hsk.vocab.correct.v1';
  var TODAY_KEY = 'hsk.vocab.correct.today.v1';
  var TICKS_KEY = 'hsk.vocab.ticks.v1';
  var correctCounts = {};
  try { correctCounts = JSON.parse(localStorage.getItem(CORRECT_KEY) || '{}') || {}; } catch (e) { correctCounts = {}; }
  var tickData = {};
  try { tickData = JSON.parse(localStorage.getItem(TICKS_KEY) || '{}') || {}; } catch (e) { tickData = {}; }
  function saveTicks() { try { localStorage.setItem(TICKS_KEY, JSON.stringify(tickData)); } catch (e) {} }
  function getTickSlots(word) {
    var arr = tickData[word];
    var slots = [null, null, null, null, null, null];
    if (Array.isArray(arr)) {
      for (var i = 0; i < 6; i++) slots[i] = i < arr.length && arr[i] ? arr[i] : null;
    }
    return slots;
  }
  function storeTickSlots(word, slots) {
    tickData[word] = slots;
    saveTicks();
    syncTicksDisplay();
  }
  function sortByTodayTick(container, selector, wordAttr) {
    if (!container) return;
    var items = Array.prototype.slice.call(container.querySelectorAll(selector));
    var ds = todayStr();
    items.forEach(function (el, idx) {
      if (!el.hasAttribute('data-order')) el.setAttribute('data-order', String(idx));
    });
    items.sort(function (a, b) {
      var at = getTickSlots(a.getAttribute(wordAttr)).indexOf(ds) >= 0 ? 1 : 0;
      var bt = getTickSlots(b.getAttribute(wordAttr)).indexOf(ds) >= 0 ? 1 : 0;
      if (at !== bt) return at - bt;
      return Number(a.getAttribute('data-order')) - Number(b.getAttribute('data-order'));
    });
    items.forEach(function (el) { container.appendChild(el); });
  }
  function sortTickedToday() {
    var bodies = document.querySelectorAll('.vocab-list .vocab-group-body');
    for (var bi = 0; bi < bodies.length; bi++) sortByTodayTick(bodies[bi], '.v-row', 'data-vocab-word');
    var groups = document.querySelectorAll('.mdetail-words');
    for (var gi = 0; gi < groups.length; gi++) sortByTodayTick(groups[gi], '.mword', 'data-w');
  }
  function syncTicksDisplay() {
    var hosts = document.querySelectorAll('[data-ticks-word]');
    for (var ti = 0; ti < hosts.length; ti++) {
      var word = hosts[ti].getAttribute('data-ticks-word');
      var slots = getTickSlots(word);
      var boxes = hosts[ti].querySelectorAll('.vtick');
      for (var tj = 0; tj < boxes.length; tj++) boxes[tj].classList.toggle('on', !!slots[tj]);
      var dates = slots.filter(function (x) { return !!x; });
      hosts[ti].setAttribute('title', dates.length ? t('tickReviewed', {d: dates.join(lang === 'en' ? ', ' : '、')}) : t('tickHint'));
    }
  }
  function tickWord(word) {
    if (!word) return;
    var ds = todayStr();
    var slots = getTickSlots(word);
    if (slots.indexOf(ds) >= 0) return;
    var idx = slots.indexOf(null);
    if (idx < 0) return;
    slots[idx] = ds;
    storeTickSlots(word, slots);
  }
  function toggleTickSlot(word, slot) {
    if (!word || slot < 0 || slot >= 6) return;
    var slots = getTickSlots(word);
    slots[slot] = slots[slot] ? null : todayStr();
    storeTickSlots(word, slots);
  }
  function todayStr() {
    var d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' +
      String(d.getDate()).padStart(2, '0');
  }
  var todayData = { date: todayStr(), counts: {} };
  try {
    var tdSaved = JSON.parse(localStorage.getItem(TODAY_KEY) || 'null');
    if (tdSaved && tdSaved.date === todayData.date && tdSaved.counts && typeof tdSaved.counts === 'object') {
      todayData = tdSaved;
    }
  } catch (e) {}
  function saveCorrect() { try { localStorage.setItem(CORRECT_KEY, JSON.stringify(correctCounts)); } catch (e) {} }
  function saveToday() { try { localStorage.setItem(TODAY_KEY, JSON.stringify(todayData)); } catch (e) {} }
  function ensureToday() {
    var ds = todayStr();
    if (todayData.date !== ds) { todayData = { date: ds, counts: {} }; saveToday(); }
  }
  var countMode = 'today';
  function getCorrectAll(word) { return Number(correctCounts[word]) || 0; }
  function getCorrectToday(word) { ensureToday(); return Number(todayData.counts[word]) || 0; }
  function getShownCorrect(word) { return countMode === 'all' ? getCorrectAll(word) : getCorrectToday(word); }
  function dayComplete() {
    if (!game.words.length) return false;
    for (var di3 = 0; di3 < game.words.length; di3++) {
      if (getShownCorrect(game.words[di3].w) < 1) return false;
    }
    return true;
  }
  function updateDayCounter() {
    var host = document.querySelector('#dayCounter');
    if (!host) return;
    if (!game.words.length) { host.innerHTML = ''; return; }
    var zero = 0;
    game.words.forEach(function (w) { if (getShownCorrect(w.w) === 0) zero++; });
    var other = game.words.length - zero;
    host.innerHTML = '<span class="dc-chip zero">' +
      t(countMode === 'all' ? 'counterZeroAll' : 'counterZeroToday', {n: zero}) + '</span>' +
      '<span class="dc-chip other">' + t('counterOther', {n: other}) + '</span>' +
      '<span class="dc-chip total">' + t('counterTotal', {n: game.words.length}) + '</span>';
  }
  function syncCorrectDisplay() {
    var cmBtns = document.querySelectorAll('#countModeBar button[data-cm]');
    for (var cb = 0; cb < cmBtns.length; cb++) {
      cmBtns[cb].classList.toggle('active', cmBtns[cb].getAttribute('data-cm') === countMode);
    }
    updateDayCounter();
  }
  function showCongrats() {
    var pop = document.getElementById('congratsPop');
    if (pop) pop.hidden = false;
  }
  function hideCongrats() {
    var pop = document.getElementById('congratsPop');
    if (pop) pop.hidden = true;
  }
  function checkCongrats() {
    var done = dayComplete();
    if (done && !game.wasDone) showCongrats();
    game.wasDone = done;
  }
  function bumpCorrect(word) {
    if (!word) return;
    ensureToday();
    correctCounts[word] = getCorrectAll(word) + 1;
    saveCorrect();
    todayData.counts[word] = getCorrectToday(word) + 1;
    saveToday();
    tickWord(word);
    syncCorrectDisplay();
    checkCongrats();
  }
  function priorityWords(list) {
    return list.slice().sort(function (a, b) { return getCorrectAll(a.w) - getCorrectAll(b.w); });
  }
  var today = new Date();
  today.setHours(0, 0, 0, 0);
  var days = [];
  var max = 0;
  var i;
  for (i = 0; i <= 30; i++) days.push({ diff: i, date: addDays(today, i), items: [], total: 0 });
  batches.forEach(function (b, bi) {
    b.color = COLORS[bi % COLORS.length];
    var nd = parseDate(b.date);
    if (!nd) return;
    INTERVALS.forEach(function (gap) {
      var due = addDays(nd, gap);
      var diff = Math.round((due.getTime() - today.getTime()) / 86400000);
      if (diff < 0 || diff > 30) return;
      var day = days[diff];
      day.items.push({ batch: b, gap: gap });
      day.total += Number(b.count) || 0;
    });
  });
  days.forEach(function (d) { if (d.total > max) max = d.total; });
  var legend = batches.map(function (b) {
    var d = parseDate(b.date);
    return '<span class="mlegend-item"><i style="background:' + b.color + '"></i>' +
      t('legendItem', {t: esc(b.title), d: d ? esc(fmtDate(d)) : '', n: Number(b.count) || 0}) + '</span>';
  }).join('');
  var head = '<div class="mchart-head"><span class="mchart-title">' + t('chartTitle') + '</span>' +
    '<span class="mchart-sub">' + t('chartSub', {d: esc(fmtDate(today))}) + '</span></div>';
  if (!batches.length) {
    root.innerHTML = head + '<div class="mchart-empty">' + t('noDatedNotes') + '</div>';
    return;
  }
  if (!max) {
    root.innerHTML = head + '<div class="mchart-empty">' + t('noFutureReview') + '</div>' +
      '<div class="mchart-legend">' + legend + '</div>';
    return;
  }
  var cols = '';
  for (i = 0; i < days.length; i++) {
    var d = days[i];
    var barPx = d.total ? Math.max(2, d.total / max * PLOT_H) : 0;
    var segs = '';
    d.items.forEach(function (it) {
      var cnt = Number(it.batch.count) || 0;
      var segPx = d.total ? cnt / d.total * barPx : 0;
      var tip = t('chartTip', {t: it.batch.title, n: it.gap, d: fmtDate(d.date), c: cnt});
      segs += '<span class="mseg" style="height:' + segPx.toFixed(1) + 'px;background:' + it.batch.color +
        '" title="' + esc(tip) + '"></span>';
    });
    var colTitle = d.total ? t('colTitle', {d: fmtDate(d.date), n: d.total}) : fmtDate(d.date);
    cols += '<div class="mcol' + (d.total ? ' clickable' : '') + '" data-day="' + i + '" title="' + esc(colTitle) + '">' +
      (barPx ? '<div class="mbar" style="height:' + barPx.toFixed(1) + 'px">' + segs + '</div>' : '') +
      '</div>';
  }
  var labels = days.map(function (d, di) {
    return '<div class="mxlabel' + (di === 0 ? ' today' : '') + '">' + (di === 0 ? t('todayShort') : di) + '</div>';
  }).join('');
  root.innerHTML = head +
    '<div class="mchart-body">' +
      '<div class="mchart-y"><span>' + max + '</span><span>' + Math.round(max / 2) + '</span><span>0</span></div>' +
      '<div class="mchart-main">' +
        '<div class="mchart-plot"><div class="mchart-grid"><span></span><span></span><span></span></div>' +
        '<div class="mchart-bars">' + cols + '</div></div>' +
        '<div class="mchart-x">' + labels + '</div>' +
      '</div>' +
    '</div>' +
    '<div class="mchart-legend">' + legend + '</div>' +
    '<div class="mchart-detail" id="mchartDetail"></div>';
  var detail = root.querySelector('#mchartDetail');
  var GAME_MODES = [
    ['pairs', '🔤', 'modePairs', 'modePairsSub'],
    ['fill', '✏️', 'modeFill', 'modeFillSub'],
    ['mole', '🐹', 'modeMole', 'modeMoleSub'],
    ['memory', '🧠', 'modeMemory', 'modeMemorySub']
  ];
  var game = { day: -1, words: [], pairsWords: [], fillWords: [], mode: 'pairs', idx: 0, score: 0, answered: false, mole: null, mem: null };
  function shuffle(arr) {
    var a = arr.slice();
    for (var i = a.length - 1; i > 0; i--) {
      var j = Math.floor(Math.random() * (i + 1));
      var t = a[i]; a[i] = a[j]; a[j] = t;
    }
    return a;
  }
  function dayWords(d) {
    var seen = {}, list = [];
    d.items.forEach(function (it) {
      (it.batch.words || []).forEach(function (w) {
        if (seen[w.w]) return;
        seen[w.w] = true;
        list.push({
          w: w.w, p: w.p || '', en: w.en || '', s: w.s || '', sp: w.sp || [], t: w.t || []
        });
      });
    });
    return list;
  }
  function rgFeedback(msg, cls) {
    var el = root.querySelector('#rgFeedback');
    if (!el) return;
    el.textContent = msg || '';
    el.className = 'rg-feedback' + (cls ? ' ' + cls : '');
  }
  function updateGameStat() {
    var sc = root.querySelector('#rgScore');
    if (sc) sc.textContent = String(game.score);
    var cnt = root.querySelector('#rgCounter');
    if (!cnt) return;
    if (game.mode === 'mole') cnt.textContent = game.mole ? ('✅ ' + game.mole.correct + ' | ❌ ' + game.mole.wrong) : '';
    else if (game.mode === 'memory') cnt.textContent = '';
    else {
      var total = game.mode === 'fill' ? game.fillWords.length : game.words.length;
      cnt.textContent = (total ? (game.idx % total) + 1 : 0) + ' / ' + total;
    }
  }
  function renderGame() {
    var body = root.querySelector('#rgBody');
    if (!body) return;
    if (!game.words.length) { body.innerHTML = '<div class="rg-empty">' + t('dayEmpty') + '</div>'; updateGameStat(); return; }
    if (game.mode === 'pairs') renderPairs(body);
    else if (game.mode === 'fill') renderFillGame(body);
    else if (game.mode === 'mole') renderMoleGame(body);
    else if (game.mode === 'memory') renderMemoryGame(body);
    updateGameStat();
  }
  function renderGamesShell() {
    var wrap = root.querySelector('#reviewGames');
    if (!wrap) return;
    var btns = GAME_MODES.map(function (m) {
      var sub = t(m[3]);
      return '<button type="button" class="rg-btn' + (game.mode === m[0] ? ' active' : '') +
        '" data-game="' + m[0] + '"><span>' + m[1] + '</span>' + t(m[2]) +
        (sub ? '<small>' + sub + '</small>' : '') + '</button>';
    }).join('');
    wrap.innerHTML = '<div class="rg-head"><span class="rg-title">' + t('gamesTitle') + '</span>' +
      '<span class="rg-stat"><span id="rgCounter"></span>' +
      '<span class="rg-score">🏆 <b id="rgScore">0</b></span>' +
      '<button type="button" class="rg-reset" id="rgReset" title="' + esc(t('restart')) + '">⟳</button></span></div>' +
      '<div class="rg-menu">' + btns + '</div>' +
      '<div class="rg-body" id="rgBody"></div>' +
      '<div class="rg-feedback" id="rgFeedback"></div>';
    var mb = wrap.querySelectorAll('.rg-btn');
    for (var i = 0; i < mb.length; i++) {
      mb[i].addEventListener('click', function () {
        game.mode = this.getAttribute('data-game');
        var all = wrap.querySelectorAll('.rg-btn');
        for (var j = 0; j < all.length; j++) all[j].classList.toggle('active', all[j] === this);
        game.idx = 0; game.answered = false; game.mole = null; game.mem = null;
        rgFeedback('');
        renderGame();
      });
    }
    wrap.querySelector('#rgReset').addEventListener('click', function () {
      game.idx = 0; game.score = 0; game.answered = false; game.mole = null; game.mem = null;
      rgFeedback('');
      renderGame();
    });
    renderGame();
  }
  function renderPairs(body) {
    var item = game.pairsWords[game.idx % game.pairsWords.length];
    var others = shuffle(game.words.filter(function (w) { return w.w !== item.w; })).slice(0, 3);
    var opts = shuffle([item].concat(others));
    var html = '<div class="rg-q">' + esc(t('pairsQ', {w: item.w})) + '</div>' +
      '<div class="rg-word">' + esc(item.w) + '<span class="rg-py">' + esc(item.p) + '</span></div>' +
      '<div class="rg-options">';
    for (var i = 0; i < opts.length; i++) {
      html += '<button type="button" class="rg-opt" data-i="' + i + '">' + esc(opts[i].en || opts[i].w) + '</button>';
    }
    html += '</div>';
    body.innerHTML = html;
    var btns = body.querySelectorAll('.rg-opt');
    for (var k = 0; k < btns.length; k++) {
      btns[k].addEventListener('click', function () {
        if (game.answered) return;
        var o = opts[Number(this.getAttribute('data-i'))];
        if (o.w === item.w) {
          game.answered = true;
          this.classList.add('correct');
          game.score++;
          bumpCorrect(item.w);
          rgFeedback(t('pairsOk', {w: item.w, e: item.en || item.w}), 'ok');
          updateGameStat();
          setTimeout(function () {
            game.answered = false;
            game.idx = (game.idx + 1) % game.pairsWords.length;
            rgFeedback('');
            renderGame();
          }, 650);
        } else {
          this.classList.add('wrong');
          rgFeedback(t('pairsBad', {w: item.w, e: item.en || item.w}), 'bad');
        }
      });
    }
  }
  function isHanChar(ch) { return /[\u3400-\u9fff\uf900-\ufaff]/.test(ch); }
  function renderFillSentence(sent, py, word) {
    var pys = py || [];
    var wordPos = word ? sent.indexOf(word) : -1;
    var blankHtml = '<span class="rg-blank">　　</span>';
    if (!pys.length) {
      if (wordPos >= 0) return esc(sent.slice(0, wordPos)) + blankHtml + esc(sent.slice(wordPos + word.length));
      return esc(sent) + ' ' + blankHtml;
    }
    var out = '', pi = 0, i = 0;
    while (i < sent.length) {
      if (wordPos >= 0 && i === wordPos) {
        for (var j = 0; j < word.length; j++) if (isHanChar(word[j])) pi++;
        out += blankHtml;
        i += word.length;
        continue;
      }
      var ch = sent[i];
      if (isHanChar(ch)) {
        var p = pys[pi];
        var cls = (p && p[1]) ? ' class="tone-' + p[1] + '"' : '';
        out += '<ruby>' + esc(ch) + '<rt' + cls + '>' + (p && p[0] ? esc(p[0]) : '') + '</rt></ruby>';
        pi++;
      } else {
        out += esc(ch);
      }
      i++;
    }
    return out;
  }
  function renderFillGame(body) {
    var pool = game.fillWords;
    if (!pool.length) {
      body.innerHTML = '<div class="rg-empty">' + t('fillEmpty') + '</div>';
      return;
    }
    var item = pool[game.idx % pool.length];
    var others = shuffle(game.words.filter(function (w) { return w.w !== item.w; })).slice(0, 3);
    var opts = shuffle([item].concat(others));
    var sentHtml = renderFillSentence(item.s, item.sp, item.w);
    var html = '<div class="rg-q">' + t('fillQ') + '</div>' +
      '<div class="rg-fill-sent">' + sentHtml + '</div>' +
      '<div class="rg-options">';
    for (var i = 0; i < opts.length; i++) {
      html += '<button type="button" class="rg-opt" data-i="' + i + '"><b>' + esc(opts[i].w) + '</b><small>' + esc(opts[i].p) + '</small></button>';
    }
    html += '</div>';
    body.innerHTML = html;
    var btns = body.querySelectorAll('.rg-opt');
    for (var k = 0; k < btns.length; k++) {
      btns[k].addEventListener('click', function () {
        if (game.answered) return;
        var o = opts[Number(this.getAttribute('data-i'))];
        if (o.w === item.w) {
          game.answered = true;
          this.classList.add('correct');
          game.score++;
          bumpCorrect(item.w);
          rgFeedback(t('fillOk', {w: item.w}), 'ok');
          updateGameStat();
          setTimeout(function () {
            game.answered = false;
            game.idx = (game.idx + 1) % game.fillWords.length;
            rgFeedback('');
            renderGame();
          }, 700);
        } else {
          this.classList.add('wrong');
          rgFeedback(t('fillBad', {w: item.w}), 'bad');
        }
      });
    }
  }
  function ensureMole() {
    if (!game.mole) {
      var ordered = priorityWords(game.words);
      var cells = ordered.slice(0, 6);
      while (cells.length < 6 && game.words.length) cells.push(game.words[cells.length % game.words.length]);
      game.mole = { cells: shuffle(cells), target: ordered[0], correct: 0, wrong: 0 };
    }
    return game.mole;
  }
  function renderWordRuby(word, tokens) {
    var out = '', pi = 0;
    for (var i = 0; i < word.length; i++) {
      var ch = word[i];
      if (isHanChar(ch)) {
        var p = tokens && tokens[pi];
        var cls = (p && p[1]) ? ' class="tone-' + p[1] + '"' : '';
        out += '<ruby>' + esc(ch) + '<rt' + cls + '>' + (p && p[0] ? esc(p[0]) : '') + '</rt></ruby>';
        pi++;
      } else {
        out += esc(ch);
      }
    }
    return out;
  }
  function renderMoleGame(body) {
    var m = ensureMole();
    body.innerHTML = '<div class="rg-mole-target">' + esc(t('moleTarget')) +
      ' <strong>' + esc(m.target.en || m.target.w) + '</strong></div>' +
      '<div class="rg-mole-grid">' + m.cells.map(function (w, i) {
        return '<div class="rg-mole-cell" data-i="' + i + '"><span class="rg-mole-word">' +
          renderWordRuby(w.w, w.t) + '</span></div>';
      }).join('') + '</div>';
    var cellsEls = body.querySelectorAll('.rg-mole-cell');
    for (var k = 0; k < cellsEls.length; k++) {
      cellsEls[k].addEventListener('click', function () {
        if (this.classList.contains('hit') || this.classList.contains('miss')) return;
        var w = m.cells[Number(this.getAttribute('data-i'))];
        if (w.w === m.target.w) {
          var hitEl = this;
          hitEl.classList.add('hit');
          m.correct++;
          bumpCorrect(m.target.w);
          rgFeedback(t('moleOk'), 'ok');
          updateGameStat();
          setTimeout(function () {
            hitEl.classList.remove('hit');
            var avail = m.cells.filter(function (c) { return c.w !== m.target.w; })
              .sort(function (a, b) { return getCorrectAll(a.w) - getCorrectAll(b.w); });
            m.target = avail.length ? avail[0] : m.cells[0];
            rgFeedback('');
            renderMoleGame(body);
            updateGameStat();
          }, 350);
        } else {
          var missEl = this;
          missEl.classList.add('miss');
          m.wrong++;
          rgFeedback(t('moleBad'), 'bad');
          updateGameStat();
          setTimeout(function () { missEl.classList.remove('miss'); }, 400);
        }
      });
    }
  }
  function ensureMemory() {
    if (!game.mem) {
      var sel = priorityWords(game.words).slice(0, Math.min(4, game.words.length));
      var deck = [];
      sel.forEach(function (w) {
        deck.push({ type: 'pinyin', text: w.p, pair: w.w, flipped: false, matched: false });
        deck.push({ type: 'english', text: w.en || w.w, pair: w.w, flipped: false, matched: false });
      });
      game.mem = { deck: shuffle(deck), open: [], lock: false, matched: 0, total: sel.length };
    }
    return game.mem;
  }
  function renderMemoryGame(body) {
    var m = ensureMemory();
    var html = '<div class="rg-q">' + t('memQ') + '</div><div class="rg-mem-grid">';
    for (var i = 0; i < m.deck.length; i++) {
      var c = m.deck[i];
      var open = c.flipped || c.matched;
      html += '<div class="rg-mem-card' + (c.matched ? ' matched' : (open ? ' open' : '')) + '" data-i="' + i + '">' +
        (open ? esc(c.text) : '?') + '</div>';
    }
    html += '</div><div class="rg-q" style="margin-top:.5rem;">' +
      esc(t('memStatus', {m: m.matched, t: m.total})) +
      (m.matched === m.total && m.total ? ' 🎉' : '') + '</div>';
    body.innerHTML = html;
    var cards = body.querySelectorAll('.rg-mem-card');
    for (var k = 0; k < cards.length; k++) {
      cards[k].addEventListener('click', function () {
        var idx = Number(this.getAttribute('data-i'));
        var card = m.deck[idx];
        if (m.lock || card.matched || card.flipped) return;
        card.flipped = true;
        m.open.push(idx);
        renderMemoryGame(body);
        if (m.open.length === 2) {
          m.lock = true;
          var a = m.deck[m.open[0]], b = m.deck[m.open[1]];
          if (a.pair === b.pair && a !== b) {
            a.matched = true; b.matched = true;
            m.matched++;
            bumpCorrect(a.pair);
            m.open = []; m.lock = false;
            if (m.matched === m.total) {
              game.score++;
              rgFeedback(t('memWin'), 'ok');
            }
            updateGameStat();
            renderMemoryGame(body);
          } else {
            setTimeout(function () {
              a.flipped = false; b.flipped = false;
              m.open = []; m.lock = false;
              renderMemoryGame(body);
            }, 900);
          }
        }
      });
    }
  }
  function initGames(di, words) {
    game.day = di;
    game.words = words;
    game.pairsWords = priorityWords(words);
    game.fillWords = priorityWords(words.filter(function (w) { return w.s; }));
    game.idx = 0;
    game.score = 0;
    game.answered = false;
    game.mole = null;
    game.mem = null;
    game.wasDone = dayComplete();
    renderGamesShell();
    syncTicksDisplay();
    syncCorrectDisplay();
  }
  function showDay(di) {
    var d = days[di];
    if (!d || !d.total) return;
    var colsEls = root.querySelectorAll('.mcol');
    for (var n = 0; n < colsEls.length; n++) {
      colsEls[n].classList.toggle('selected', Number(colsEls[n].getAttribute('data-day')) === di);
    }
    var parts = [];
    d.items.forEach(function (it) {
      var b = it.batch;
      var chips = (b.words || []).map(function (w) {
        return '<span class="mword" data-w="' + esc(w.w) + '">' + esc(w.w) +
          '<i>' + esc(w.p) + '</i></span>';
      }).join('');
      parts.push('<div class="mdetail-batch">' +
        '<div class="mdetail-batch-title">' +
        t('batchTitle', {t: esc(b.title), n: it.gap, c: Number(b.count) || 0}) + '</div>' +
        '<div class="mdetail-words">' + chips + '</div></div>');
    });
    var suffix = di === 0 ? t('detailToday') : t('detailInDays', {n: di});
    detail.innerHTML = '<div class="mdetail-head">' +
      t('detailHead', {d: esc(fmtDate(d.date)), suffix: esc(suffix), n: d.total}) + '</div>' +
      '<div class="day-counter" id="dayCounter"></div>' +
      parts.join('') + '<div class="review-games" id="reviewGames"></div>';
    var words = dayWords(d);
    initGames(di, words);
    sortTickedToday();
    filterVocabRows(words, d.date);
  }
  function filterVocabRows(words, date) {
    var shown = [];
    words.forEach(function (w) { shown.push(w.w); });
    var set = {};
    shown.forEach(function (w) { set[w] = true; });
    var rows = document.querySelectorAll('.vocab-list .v-row');
    for (var r = 0; r < rows.length; r++) {
      var word = rows[r].getAttribute('data-vocab-word');
      rows[r].hidden = !set[word];
    }
    var groups = document.querySelectorAll('.vocab-list .vocab-group');
    for (var g = 0; g < groups.length; g++) {
      groups[g].hidden = !groups[g].querySelector('.v-row:not([hidden])');
    }
    var bar = document.getElementById('vocabFilter');
    if (!bar) return;
    bar.hidden = false;
    bar.innerHTML = esc(t('filterBar', {d: fmtDate(date), n: shown.length})) +
      ' <button type="button" id="vocabShowAll">' + esc(t('showAll')) + '</button>';
    var btn = bar.querySelector('#vocabShowAll');
    if (btn) btn.addEventListener('click', clearVocabFilter);
  }
  function clearVocabFilter() {
    var rows = document.querySelectorAll('.vocab-list .v-row');
    for (var r = 0; r < rows.length; r++) rows[r].hidden = false;
    var groups = document.querySelectorAll('.vocab-list .vocab-group');
    for (var g = 0; g < groups.length; g++) groups[g].hidden = false;
    var bar = document.getElementById('vocabFilter');
    if (bar) { bar.hidden = true; bar.innerHTML = ''; }
  }
  var clickable = root.querySelectorAll('.mcol.clickable');
  for (var ci = 0; ci < clickable.length; ci++) {
    clickable[ci].addEventListener('click', function () {
      showDay(Number(this.getAttribute('data-day')));
    });
  }
  var cmBar = document.getElementById('countModeBar');
  if (cmBar) {
    cmBar.addEventListener('click', function (e) {
      var b = e.target && e.target.closest ? e.target.closest('button[data-cm]') : null;
      if (!b) return;
      countMode = b.getAttribute('data-cm');
      game.wasDone = dayComplete();
      syncCorrectDisplay();
    });
  }
  var congratsClose = document.getElementById('congratsClose');
  if (congratsClose) congratsClose.addEventListener('click', hideCongrats);
  var congratsOverlay = document.getElementById('congratsPop');
  if (congratsOverlay) congratsOverlay.addEventListener('click', function (e) {
    if (e.target === congratsOverlay) hideCongrats();
  });
  var vocabHead = document.getElementById('vocabHead');
  var vocabListEl = document.querySelector('.vocab-list');
  if (vocabHead && vocabListEl) {
    vocabHead.addEventListener('click', function (e) {
      var b = e.target && e.target.closest ? e.target.closest('button[data-col]') : null;
      if (!b) return;
      var col = b.getAttribute('data-col');
      var cls = 'shadow-' + col;
      var on = !vocabListEl.classList.contains(cls);
      vocabListEl.classList.toggle(cls, on);
      if (on) {
        var rows = vocabListEl.querySelectorAll('.v-row');
        for (var i = 0; i < rows.length; i++) rows[i].classList.remove('revealed');
      }
      var btns = vocabHead.querySelectorAll('button[data-col]');
      for (var j = 0; j < btns.length; j++) {
        var isOn = vocabListEl.classList.contains('shadow-' + btns[j].getAttribute('data-col'));
        btns[j].classList.toggle('active', isOn);
        btns[j].textContent = (isOn ? '🙈' : '👁') + ' Shadow';
      }
    });
    vocabListEl.addEventListener('click', function (e) {
      var tick = e.target && e.target.closest ? e.target.closest('.vtick') : null;
      if (tick) {
        var host = tick.closest('[data-ticks-word]');
        if (!host) return;
        var slot = Number(tick.getAttribute('data-slot'));
        if (!isFinite(slot)) slot = Array.prototype.indexOf.call(host.querySelectorAll('.vtick'), tick);
        toggleTickSlot(host.getAttribute('data-ticks-word'), slot);
        return;
      }
      if (!vocabListEl.classList.contains('shadow-word') && !vocabListEl.classList.contains('shadow-defs')) return;
      if (e.target && e.target.closest && e.target.closest('a, button, .vtick')) return;
      var sel = window.getSelection && window.getSelection();
      if (sel && !sel.isCollapsed) return;
      var row = e.target && e.target.closest ? e.target.closest('.v-row') : null;
      if (!row || !vocabListEl.contains(row)) return;
      row.classList.toggle('revealed');
      if (row.classList.contains('revealed')) tickWord(row.getAttribute('data-vocab-word'));
    });
  }
  function isHanChar(ch) { return /[\u3400-\u9fff\uf900-\ufaff]/.test(ch); }
  var TONE_RES = [
    /[āēīōūǖĀĒĪŌŪǕ]/,
    /[áéíóúǘÁÉÍÓÚǗ]/,
    /[ǎěǐǒǔǚǍĚǏǑǓǙ]/,
    /[àèìòùǜÀÈÌÒÙǛ]/
  ];
  function toneOf(syl) {
    if (!syl) return 5;
    for (var i = 0; i < 4; i++) if (TONE_RES[i].test(syl)) return i + 1;
    return 5;
  }
  function escHtml(s) {
    return String(s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }
  function exampleRuby(text) {
    var chars = Array.from(text);
    var arr = null;
    if (window.pinyinPro) {
      try {
        var a = window.pinyinPro.pinyin(text, { type: 'array' });
        if (Array.isArray(a) && a.length === chars.length) arr = a;
      } catch (e) {}
    }
    if (!arr) return escHtml(text);
    var out = '';
    for (var i = 0; i < chars.length; i++) {
      var c = chars[i];
      if (!isHanChar(c)) { out += escHtml(c); continue; }
      var s = arr[i] || '';
      out += '<ruby>' + escHtml(c) + '<rt class="tone-' + toneOf(s) + '">' + escHtml(s) + '</rt></ruby>';
    }
    return out;
  }
  function initExampleRuby() {
    var els = document.querySelectorAll('.v-ex-text');
    for (var i = 0; i < els.length; i++) {
      var text = els[i].getAttribute('data-text') || els[i].textContent || '';
      els[i].innerHTML = exampleRuby(text);
    }
  }
  function playSpeech(txt) {
    var clean = String(txt || '').replace(/[^\u3400-\u9fff\uf900-\ufaff，。！？、；：,.!?;:"'“”‘’（）()《》〈〉…—·\\s]/gu, ' ').trim();
    if (!clean || !('speechSynthesis' in window)) return;
    try { window.speechSynthesis.cancel(); } catch (err) {}
    var u = new SpeechSynthesisUtterance(clean);
    u.lang = 'zh-CN'; u.rate = 1; u.pitch = 1;
    window.speechSynthesis.speak(u);
  }
  document.addEventListener('click', function (e) {
    var btn = e.target && e.target.closest ? e.target.closest('.v-ex-play') : null;
    if (!btn) return;
    e.preventDefault();
    playSpeech(btn.getAttribute('data-say') || '');
  });
  var langBtn = document.getElementById('langBtn');
  if (langBtn) langBtn.addEventListener('click', function () {
    lang = lang === 'en' ? 'zh' : 'en';
    try { localStorage.setItem(LANG_KEY, lang); } catch (e) {}
    location.reload();
  });
  applyStaticLang();
  initExampleRuby();
  syncTicksDisplay();
  syncCorrectDisplay();
  sortTickedToday();
})();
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
                    "example": w.get("example", ""),
                    "example_py": w.get("example_py", []),
                }
            )
    if not entries:
        return None, 0
    batches = []
    for note in notes:
        if note["dt"] is None:
            continue
        batches.append(
            {
                "title": note["title"],
                "date": note["dt"].strftime("%Y-%m-%d"),
                "count": len(note["words"]),
                "words": [
                    {
                        "w": w["word"],
                        "p": w["pinyin"],
                        "en": "; ".join(
                            [d["en"] for d in w["defs"] if d.get("en")][:2]
                        ),
                        "s": w.get("example", ""),
                        "sp": w.get("example_py", []),
                        "t": w.get("py_tokens", []),
                    }
                    for w in note["words"]
                ],
            }
        )
    src = index.read_text(encoding="utf-8")
    hm = re.search(r"<h1[^>]*>(.*?)</h1>", src, re.S)
    student = strip_tags(hm.group(1)) if hm else user_dir.name[:1].upper() + user_dir.name[1:]
    groups = []
    for note in notes:
        if not note["words"]:
            continue
        href = f'./{quote(note["name"])}'
        label = f'《{html.escape(note["title"])}》'
        if note.get("date"):
            label += f' · {html.escape(note["date"])}'
        group_rows = []
        for w in note["words"]:
            word = w["word"]
            e = entries[word]
            example = w.get("example", "")
            examples = []
            if example:
                say_attr = html.escape(example, quote=True)
                examples.append(
                    f'          <div class="v-ex"><button type="button" class="v-ex-play" data-say="{say_attr}" title="播放例句" aria-label="播放例句">▶</button>'
                    f'<span class="v-ex-text" data-text="{say_attr}">{html.escape(example)}</span></div>\n'
                )
            pinyin_html = w.get("pinyin_html") or e["pinyin_html"]
            defs = w["defs"] if w.get("defs") else e["defs"]
            group_rows.append(
                f'          <article class="v-row" data-vocab-word="{html.escape(word, quote=True)}">\n'
                '            <div class="v-col-word">\n'
                f'              <div class="v-word">{html.escape(word)}</div>\n'
                f'              <div class="v-pinyin">{pinyin_html}</div>\n'
                "            </div>\n"
                f'            <div class="v-defs v-col-defs">{render_defs_html(defs)}\n'
                + "".join(examples)
                + '            </div>\n'
                '            <div class="v-meta">\n'
                f'              <div class="v-ticks" data-ticks-word="{html.escape(word, quote=True)}">'
                + "".join(f'<span class="vtick" data-slot="{k}"></span>' for k in range(6))
                + '</div>\n'
                "            </div>\n"
                "          </article>\n"
            )
        groups.append(
            '      <details class="vocab-group" open>\n'
            f'        <summary class="vocab-group-title"><a class="vg-link" href="{href}">{label}</a></summary>\n'
            '        <div class="vocab-group-body">\n'
            + "".join(group_rows)
            + "        </div>\n"
            "      </details>\n"
        )
    if groups:
        body_html = '    <div class="vocab-list">\n' + "".join(groups) + "    </div>\n"
        head_html = (
            '  <div class="vocab-head" id="vocabHead">\n'
            '    <div class="vhead-col"><span data-i18n="colWord">汉字 / 拼音</span>'
            '<button type="button" class="shadow-btn" data-col="word">👁 Shadow</button></div>\n'
            '    <div class="vhead-col"><span data-i18n="colDefs">释义</span>'
            '<button type="button" class="shadow-btn" data-col="defs">👁 Shadow</button></div>\n'
            '    <div class="vhead-col vhead-meta"><span data-i18n="colMeta">记录</span></div>\n'
            "  </div>\n"
        )
    else:
        body_html = '    <div class="empty"><span data-i18n="emptyVocab">还没有带生词表的笔记</span></div>\n'
        head_html = ""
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
        '<script src="../../hsk1/js/vendor/pinyin-pro.js"></script>\n'
        f"<style>{VOCAB_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        '<div class="page">\n'
        '  <header class="hero">\n'
        f'    <h1><span id="studentName">{html.escape(student)}</span> · <span data-i18n="vocabTitle">生词总表</span></h1>\n'
        f'    <p class="sub"><span>{len(entries)}</span> <span data-i18n="wordsUnit">个生词</span> · '
        f'<span data-i18n="fromPrefix">来自</span> <span>{len(notes)}</span> <span data-i18n="notesUnit">篇笔记</span></p>\n'
        '    <div class="hero-actions">\n'
        '      <a class="back" href="index.html" data-i18n="backLink">← 回到学生页面</a>\n'
        '      <button type="button" class="lang-btn" id="langBtn">🌐 English</button>\n'
        '    </div>\n'
        "  </header>\n"
        '  <div class="count-mode" id="countModeBar"><span class="cm-label" data-i18n="countModeLabel">复习次数显示</span>' +
        '<button type="button" class="cm-btn active" data-cm="today" data-i18n="todayBtn">今日</button>' +
        '<button type="button" class="cm-btn" data-cm="all" data-i18n="allBtn">永久</button></div>\n'
        '  <section id="memoryChart" class="mchart"></section>\n'
        '  <div class="vocab-filter" id="vocabFilter" hidden></div>\n'
        + head_html
        + f"{body_html}"
        "</div>\n"
        '<div class="congrats-overlay" id="congratsPop" hidden>\n'
        '  <div class="congrats-card">\n'
        '    <div class="congrats-emoji">🎉</div>\n'
        '    <div class="congrats-title" data-i18n="congratsTitle">恭喜你！</div>\n'
        '    <div class="congrats-text" data-i18n="congratsText">这批单词全部复习了一次！</div>\n'
        '    <button type="button" class="congrats-close" id="congratsClose" data-i18n="congratsOk">好的</button>\n'
        '  </div>\n'
        '</div>\n'
        "<script>\n"
        + MEMORY_JS.replace(
            "__BATCHES__",
            json.dumps(batches, ensure_ascii=False).replace("<", "\\u003c"),
        )
        + "</script>\n"
        "</body>\n"
        "</html>\n"
    )
    return page, len(entries)


_HSK_WORDS = None


def get_hsk_words():
    global _HSK_WORDS
    if _HSK_WORDS is None:
        try:
            src = (ROOT / "new-hsk-vocab" / "new-hsk-vocab.js").read_text(encoding="utf-8")
            m = re.search(r"=\s*(\{.*\});?\s*$", src, re.S)
            _HSK_WORDS = set(json.loads(m.group(1)).keys()) if m else set()
        except Exception:
            _HSK_WORDS = set()
    return _HSK_WORDS


AUDIT_CSS = """
  * { box-sizing: border-box; }
  body { margin: 0; color: #3f3d4d; line-height: 1.6; -webkit-font-smoothing: antialiased;
    font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", system-ui, -apple-system, sans-serif;
    background-color: #fdfbff;
    background-image: radial-gradient(circle at 6% -4%, #ffe3ee 0%, transparent 42%),
      radial-gradient(circle at 96% 4%, #e7e1ff 0%, transparent 40%),
      radial-gradient(circle at 50% 104%, #ddfaf0 0%, transparent 46%);
    background-attachment: fixed; }
  .page { max-width: 1280px; margin: 0 auto; padding: 2rem 1.15rem 4rem; }
  h1 { margin: 0 0 .35rem; font-size: clamp(1.5rem, 4vw, 2rem); font-weight: 600; letter-spacing: .08em;
    background: linear-gradient(100deg, #ef9cb4 0%, #a793e6 48%, #6fc7ab 100%);
    -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent; color: transparent; }
  .sub { margin: 0 0 1rem; font-size: .78rem; color: #8a8494; }
  .cards { display: flex; flex-wrap: wrap; gap: .6rem; margin: 1rem 0 1.2rem; }
  .card { padding: .55rem .85rem; border-radius: 12px; background: rgba(255,255,255,.88);
    border: 1px solid rgba(160,140,200,.18); box-shadow: 0 10px 26px -22px rgba(120,100,170,.6);
    font-size: .76rem; color: #5b5672; }
  .card b { display: block; font-size: 1.1rem; color: #7a6bb5; line-height: 1.3; }
  .card.bad b { color: #b3261e; }
  .card.ok b { color: #1f7a4d; }
  .toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: .65rem; margin: 1rem 0 .6rem; }
  .toolbar input[type="search"] { flex: 1 1 240px; max-width: 360px; padding: .45rem .7rem; border-radius: 10px;
    border: 1px solid #e5def3; background: #fff; font-family: inherit; font-size: .8rem; color: #3f3d4d; outline: none; }
  .toolbar input[type="search"]:focus { border-color: #bfaee9; box-shadow: 0 0 0 3px rgba(167,147,230,.12); }
  .toolbar label { font-size: .78rem; color: #5b5672; display: inline-flex; align-items: center; gap: .35rem; cursor: pointer; }
  .table-wrap { overflow-x: auto; border-radius: 14px; border: 1px solid rgba(160,140,200,.18);
    background: rgba(255,255,255,.88); box-shadow: 0 14px 34px -26px rgba(120,100,170,.6); }
  table { width: 100%; border-collapse: collapse; min-width: 980px; font-size: .78rem; }
  th, td { padding: .5rem .6rem; text-align: left; border-bottom: 1px solid #eee9f5; vertical-align: top; }
  th { position: sticky; top: 0; background: #faf8ff; color: #7a6bb5; font-weight: 600; white-space: nowrap; z-index: 1; }
  tbody tr:hover { background: #fcfbff; }
  tbody tr[hidden] { display: none; }
  td.num { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; color: #5b5672; }
  td.num.bad { color: #b3261e; font-weight: 700; }
  a { color: #7a6bb5; text-decoration: none; border-bottom: 1px dashed #d7c9ee; }
  a:hover { color: #a793e6; border-bottom-color: #a793e6; }
  .badge { display: inline-block; padding: 1px 7px; border-radius: 999px; font-size: .68rem; white-space: nowrap; }
  .badge.ok { background: #e6f7ee; color: #1f7a4d; }
  .badge.warn { background: #fff4e5; color: #9a6200; }
  .badge.bad { background: #fff1f0; color: #b3261e; }
  .badge.muted { background: #f4f2f8; color: #8a8494; }
  .tag { display: inline-block; padding: 0 6px; margin: 1px 3px 1px 0; border-radius: 6px; font-size: .7rem; }
  .tag.miss { background: #fff1f0; color: #b3261e; border: 1px solid #f3c6c6; }
  .tag.manual { background: #f3ecff; color: #6b4fa8; border: 1px solid #d7c9ee; }
  h2 { font-size: 1rem; color: #5b5672; margin: 1.8rem 0 .5rem; }
  .hint { font-size: .74rem; color: #8a8494; margin: .4rem 0 0; }
  code { background: #f4f2f8; border-radius: 4px; padding: 0 4px; font-size: .72rem; }
  .empty { padding: 1rem; color: #8a8494; font-size: .8rem; }
"""


def build_audit_page():
    hsk = get_hsk_words()
    cedict = get_cedict()
    extras = get_cedict_extras()
    rows = []
    missing_unique = []
    seen_missing = set()
    manual_seen = set()
    total_notes = 0
    with_vocab = 0
    no_vocab = 0
    missing_notes = 0
    student_count = 0
    for d in sorted(p for p in USER_DIR.iterdir() if p.is_dir()):
        student_count += 1
        index = d / "index.html"
        student = d.name[:1].upper() + d.name[1:]
        if index.exists():
            hm = re.search(r"<h1[^>]*>(.*?)</h1>", index.read_text(encoding="utf-8"), re.S)
            if hm:
                student = strip_tags(hm.group(1))
        notes = []
        for f in d.iterdir():
            if not f.is_file() or f.suffix.lower() != ".html":
                continue
            if f.name in ("index.html", "vocab.html"):
                continue
            m = NOTE_RE.match(f.name)
            dt = None
            title = f.stem
            if m:
                try:
                    dt = datetime.strptime(m.group("ymd") + m.group("hm"), "%Y%m%d%H%M")
                except ValueError:
                    dt = None
                title = strip_emoji(m.group("title")).lstrip("#- ").strip(" -") or f.stem
            notes.append((dt, f, title))
        notes.sort(key=lambda x: (x[0] is not None, x[0] or datetime.min, x[1].name), reverse=True)
        for dt, f, title in notes:
            total_notes += 1
            src = f.read_text(encoding="utf-8", errors="ignore")
            seen = set()
            words = []
            for word, _inner in parse_chips(src):
                if word not in seen:
                    seen.add(word)
                    words.append(word)
            info_match = INFO_RE.search(src)
            has_info = bool(info_match)
            has_miss_hover = False
            if info_match:
                try:
                    info_data = json.loads(info_match.group(1))
                    has_miss_hover = any(
                        "studio-vocab-pop-miss" in str(v) for v in info_data.values()
                    )
                except ValueError:
                    pass
            if not words:
                no_vocab += 1
                status, status_cls = "无生词表", "muted"
            else:
                with_vocab += 1
                if not has_info:
                    status, status_cls = "缺 hover 信息", "warn"
                elif has_miss_hover:
                    status, status_cls = "hover 有未收录", "warn"
                elif dt is None:
                    status, status_cls = "文件名无日期", "warn"
                else:
                    status, status_cls = "正常", "ok"
            hsk_list, ced_list, manual_list, missing = [], [], [], []
            for w in words:
                if w in hsk:
                    hsk_list.append(w)
                elif w in extras:
                    manual_list.append(w)
                    manual_seen.add(w)
                elif w in cedict:
                    ced_list.append(w)
                else:
                    missing.append(w)
                    if w not in seen_missing:
                        seen_missing.add(w)
                        missing_unique.append(w)
            if missing:
                missing_notes += 1
            pct = None
            if words:
                pct = round(100 * (len(words) - len(missing)) / len(words))
            date = f"{dt.year}年{dt.month}月{dt.day}日" if dt else ""
            needs = bool(
                missing
                or (words and (not has_info or has_miss_hover))
                or (not words)
                or dt is None
            )
            href = f"user/{quote(d.name)}/{quote(f.name)}"
            miss_html = "".join(
                f'<span class="tag miss">{html.escape(w)}</span>' for w in missing
            )
            base_n = "—" if not words else str(len(words))
            rows.append(
                f'<tr data-needs="{"1" if needs else "0"}">'
                f'<td>{html.escape(student)}</td>'
                f'<td><a href="{href}">《{html.escape(title)}》</a></td>'
                f'<td>{html.escape(date) if date else "—"}</td>'
                f'<td><span class="badge {status_cls}">{html.escape(status)}</span></td>'
                f'<td class="num">{base_n}</td>'
                f'<td class="num">{len(hsk_list) if words else "—"}</td>'
                f'<td class="num">{len(ced_list) if words else "—"}</td>'
                f'<td class="num">{len(manual_list) if words else "—"}</td>'
                f'<td class="num{" bad" if missing else ""}">{len(missing) if words else "—"}</td>'
                f'<td class="num">{(str(pct) + "%") if pct is not None else "—"}</td>'
                f'<td>{miss_html}</td>'
                "</tr>"
            )
    extras_rows = "".join(
        f'<tr><td>{html.escape(w)}</td><td>{html.escape("; ".join(e[0] for e in entries))}</td>'
        f'<td>{html.escape("; ".join(e[1] for e in entries))}</td></tr>'
        for w, entries in sorted(extras.items())
    )
    if not extras_rows:
        extras_rows = '<tr><td colspan="3" class="empty">暂无手补词条</td></tr>'
    table_body = "".join(rows) or '<tr><td colspan="11" class="empty">没有找到笔记</td></tr>'
    missing_summary = "".join(
        f'<span class="tag miss">{html.escape(w)}</span>' for w in missing_unique
    ) or '<span class="tag manual">无</span>'
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n<head>\n<meta charset="UTF-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "<title>中文学习 · 词汇审计</title>\n"
        f"<style>{AUDIT_CSS}</style>\n"
        "</head>\n<body>\n<div class=\"page\">\n"
        "<h1>📊 词汇审计 / Vocab Audit</h1>\n"
        '<p class="sub">自动扫描所有学生的笔记与生词，刷新方式：<code>python3 tools/build-user-index.py</code>。'
        "缺词可加入 <code>new-hsk-vocab/cedict-extras.json</code>（运行 <code>tools/build-cedict.py</code> 后生效）。</p>\n"
        '<div class="cards">'
        f'<div class="card">学生<b>{student_count}</b></div>'
        f'<div class="card">笔记总数<b>{total_notes}</b></div>'
        f'<div class="card ok">有生词表<b>{with_vocab}</b></div>'
        f'<div class="card {"bad" if missing_notes else "ok"}">有缺词的笔记<b>{missing_notes}</b></div>'
        f'<div class="card">无生词表<b>{no_vocab}</b></div>'
        f'<div class="card">HSK 词典<b>{len(hsk)}</b></div>'
        f'<div class="card">CC-CEDICT 兜底<b>{len(cedict) - len(extras)}</b></div>'
        f'<div class="card">手动补词<b>{len(extras)}</b></div>'
        "</div>\n"
        f'<p class="hint">仍缺词（去重）：{missing_summary}</p>\n'
        '<div class="toolbar">'
        '<input type="search" id="auditQuery" placeholder="搜索学生 / 笔记 / 缺词…">'
        '<label><input type="checkbox" id="auditNeeds"> 只看需要处理（缺词 / 无生词表 / 缺 hover）</label>'
        '<span class="hint" id="auditCount"></span>'
        "</div>\n"
        '<div class="table-wrap"><table id="auditTable">\n'
        "<thead><tr>"
        "<th>学生</th><th>笔记</th><th>日期</th><th>状态</th><th>生词</th>"
        "<th>HSK</th><th>CC-CEDICT</th><th>手补</th><th>未收录</th><th>完整度</th><th>缺词</th>"
        "</tr></thead>\n"
        f"<tbody>{table_body}</tbody>\n"
        "</table></div>\n"
        "<h2>手动词典补充（<code>new-hsk-vocab/cedict-extras.json</code>）</h2>\n"
        '<div class="table-wrap"><table style="min-width:0">\n'
        "<thead><tr><th>词</th><th>拼音</th><th>英文</th></tr></thead>\n"
        f"<tbody>{extras_rows}</tbody>\n"
        "</table></div>\n"
        "</div>\n"
        "<script>\n"
        "(function () {\n"
        "  var q = document.getElementById('auditQuery');\n"
        "  var needs = document.getElementById('auditNeeds');\n"
        "  var rows = Array.prototype.slice.call(document.querySelectorAll('#auditTable tbody tr'));\n"
        "  var count = document.getElementById('auditCount');\n"
        "  function apply() {\n"
        "    var term = (q.value || '').trim().toLowerCase();\n"
        "    var only = needs.checked;\n"
        "    var shown = 0;\n"
        "    rows.forEach(function (tr) {\n"
        "      var ok = (!only || tr.getAttribute('data-needs') === '1') &&\n"
        "        (!term || (tr.textContent || '').toLowerCase().indexOf(term) >= 0);\n"
        "      tr.hidden = !ok;\n"
        "      if (ok) shown++;\n"
        "    });\n"
        "    count.textContent = '显示 ' + shown + ' / ' + rows.length + ' 篇';\n"
        "  }\n"
        "  q.addEventListener('input', apply);\n"
        "  needs.addEventListener('change', apply);\n"
        "  apply();\n"
        "})();\n"
        "</script>\n"
        "</body>\n</html>\n"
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
    audit_path = ROOT / "vocab-audit.html"
    audit_src = build_audit_page()
    old_audit = audit_path.read_text(encoding="utf-8") if audit_path.exists() else None
    audit_changed = old_audit != audit_src
    if audit_changed:
        changed.append("vocab-audit.html")
        if not check:
            audit_path.write_text(audit_src, encoding="utf-8")
    if check:
        if changed:
            print("需要更新: " + ", ".join(changed))
            sys.exit(1)
        print("全部已是最新")
    else:
        print("已更新: " + (", ".join(changed) if changed else "无"))


if __name__ == "__main__":
    main()
