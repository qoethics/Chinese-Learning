#!/usr/bin/env python3
"""Build the CC-CEDICT fallback dictionary used by notes and the vocabulary page.

Usage:
  python3 tools/build-cedict.py [path/to/cedict_ts.u8]

If no input file is given, CC-CEDICT is downloaded from MDBG.
Outputs new-hsk-vocab/cedict.js (window.CC_CEDICT) and excludes words already
present in new-hsk-vocab/new-hsk-vocab.js so HSK definitions always win.
"""
import json
import re
import sys
import tempfile
import urllib.request
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HSK_JS = ROOT / "new-hsk-vocab" / "new-hsk-vocab.js"
OUT_JS = ROOT / "new-hsk-vocab" / "cedict.js"
LICENSE_TXT = ROOT / "new-hsk-vocab" / "CC-CEDICT-LICENSE.txt"
CEDICT_URL = "https://www.mdbg.net/chinese/export/cedict/cedict_1_0_ts_utf-8_mdbg.txt.gz"

# Phrases not present as exact entries in CC-CEDICT (but used in notes).
EXTRAS_FILE = ROOT / "new-hsk-vocab" / "cedict-extras.json"


def load_extras():
    try:
        return json.loads(EXTRAS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}

TONE_MAP = {
    "a": "āáǎà", "e": "ēéěè", "i": "īíǐì", "o": "ōóǒò", "u": "ūúǔù", "ü": "ǖǘǚǜ",
    "A": "ĀÁǍÀ", "E": "ĒÉĚÈ", "I": "ĪÍǏÌ", "O": "ŌÓǑÒ", "U": "ŪÚǓÙ", "Ü": "ǕǗǙǛ",
}


def convert_syllable(syllable):
    m = re.match(r"^([A-Za-züÜ:]+)([1-5])$", syllable)
    if not m:
        return syllable
    base, tone = m.group(1), int(m.group(2))
    base = base.replace("u:", "ü").replace("U:", "Ü").replace("v", "ü").replace("V", "Ü")
    if tone == 5:
        return base
    low = base.lower()
    idx = -1
    if "a" in low:
        idx = low.rfind("a")
    elif "e" in low:
        idx = low.rfind("e")
    elif "o" in low:
        idx = low.rfind("o")
    elif "iu" in low:
        idx = low.rfind("u")
    elif "ui" in low:
        idx = low.rfind("i")
    else:
        for ch in ("ü", "u", "i"):
            if ch in low:
                idx = low.rfind(ch)
                break
    if idx < 0 or base[idx] not in TONE_MAP:
        return base
    return base[:idx] + TONE_MAP[base[idx]][tone - 1] + base[idx + 1:]


def convert_pinyin(pinyin):
    return " ".join(convert_syllable(s) for s in pinyin.split())


def clean_defs(raw):
    out = []
    for d in raw.split("/"):
        d = d.strip()
        if not d or re.match(r"^CL:", d):
            continue
        if re.match(r"^(variant of|old variant of|see |also written|used in |surname )", d, re.I):
            continue
        d = re.sub(r"\s*\(.*?\)\s*", " ", d).strip()
        if d and d not in out:
            out.append(d)
        if len(out) >= 4:
            break
    return "; ".join(out)


def load_hsk_words():
    src = HSK_JS.read_text(encoding="utf-8")
    m = re.search(r"=\s*(\{.*\});?\s*$", src, re.S)
    if not m:
        return set()
    return set(json.loads(m.group(1)).keys())


def download_cedict(dest):
    import gzip
    with urllib.request.urlopen(CEDICT_URL) as resp:
        data = gzip.decompress(resp.read())
    Path(dest).write_bytes(data)


def main():
    if len(sys.argv) > 1:
        src_path = Path(sys.argv[1])
    else:
        tmp = Path(tempfile.gettempdir()) / "cedict_ts.u8"
        if not tmp.exists():
            print("Downloading CC-CEDICT from MDBG ...")
            download_cedict(tmp)
        src_path = tmp

    hsk = load_hsk_words()
    groups = {}
    for line in src_path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^(\S+) (\S+) \[(.*?)\] /(.*)/$", line)
        if not m:
            continue
        _trad, sim, py, raw = m.groups()
        if sim in hsk:
            continue
        py = convert_pinyin(py)
        en = clean_defs(raw)
        if not en:
            continue
        pys = groups.setdefault(sim, OrderedDict())
        ens = pys.setdefault(py, [])
        if en not in ens:
            ens.append(en)

    out = {}
    for word, pys in groups.items():
        entries = []
        for py, ens in pys.items():
            en = "; ".join(ens[:4])
            if len(en) > 180:
                en = en[:177].rstrip() + "..."
            entries.append([py, en])
        out[word] = entries[:3]
    for word, entries in load_extras().items():
        if word not in hsk:
            out[word] = entries

    header = (
        "// CC-CEDICT fallback dictionary (CC BY-SA 4.0).\n"
        "// Source: https://www.mdbg.net/chinese/dictionary?page=cc-cedict\n"
        "// HSK words are intentionally omitted; HSK definitions take priority.\n"
    )
    js = header + "window.CC_CEDICT = " + json.dumps(
        out, ensure_ascii=False, separators=(",", ":")
    ) + ";\n"
    OUT_JS.write_text(js, encoding="utf-8")
    LICENSE_TXT.write_text(
        "CC-CEDICT\n"
        "Community maintained free Chinese-English dictionary, published by MDBG.\n"
        "License: Creative Commons Attribution-ShareAlike 4.0 International\n"
        "https://creativecommons.org/licenses/by-sa/4.0/\n"
        "Download: https://www.mdbg.net/chinese/dictionary?page=cc-cedict\n"
        "Generated file: new-hsk-vocab/cedict.js (HSK words removed)\n",
        encoding="utf-8",
    )
    print(f"wrote {OUT_JS} ({len(out)} words, {len(js.encode('utf-8'))} bytes)")


if __name__ == "__main__":
    main()
