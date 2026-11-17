#!/usr/bin/env python3
"""从课本音频自动切出「每句一条」的 A/B 时间点（静音检测初稿）。

用法：
    python3 tools/gen-audio-segments.py hsk2 --set new          # 生成
    python3 tools/gen-audio-segments.py hsk2 --set new --check  # 只校验生成物是否最新

输出：<level>/audio-segments[-set].js → window.TEXT_AUDIO_SEGMENTS[_SET]
形如 { "01-01": [ {line,start,end,cn} ] }，供 Texts 播放器按句播放。

原理（不是语音识别）：
  1. afconvert 转 8kHz 单声道；
  2. 50ms 帧 RMS + 平滑，阈值取峰值的 12%；
  3. 合并 <0.25s 的空隙，得到「语音块」；
  4. 在语音块之间的空隙里挑 N-1 个切点（N = 该篇 lines 数），
     用动态规划让各段时长尽量均匀 → 尽量落在换人/换句的长停顿上。

这是初稿：音频里若念了说话人姓名、或句子内部停顿很长，切点会偏。
校对本工具产物请用播放器的「✂ A/B」+「⇩ 导出时间点」overwrite。
"""

import json
import math
import re
import subprocess
import sys
import wave
import array
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path("/tmp/hsk2audio/all")
LESSON_RE = re.compile(r"^lesson(\d+)\.json$")
AUDIO_BASE = "https://cdn.baulchino.com/new-hsk-books-audios/hsk-2-textbook"

FRAME_SEC = 0.05


def sh(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def fetch(url, dest):
    if dest.exists() and dest.stat().st_size > 10000:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    r = sh(["curl", "-s", "-m", "120", "-o", str(dest), url])
    if r.returncode != 0 or not dest.exists() or dest.stat().st_size < 10000:
        sys.exit(f"下载失败：{url}")


def decode(src, dst):
    r = sh(["afconvert", "-f", "WAVE", "-d", "LEI16@8000", "-c", "1", str(src), str(dst)])
    if r.returncode != 0:
        sys.exit(f"afconvert 失败：{src}\n{r.stderr}")


def rms_frames(wav_path):
    with wave.open(str(wav_path)) as w:
        sr = w.getframerate()
        raw = w.readframes(w.getnframes())
    a = array.array("h")
    a.frombytes(raw)
    fr = max(1, int(sr * FRAME_SEC))
    vals = []
    for i in range(0, len(a) - fr + 1, fr):
        chunk = a[i:i + fr]
        vals.append(math.sqrt(sum(x * x for x in chunk) / fr))
    if not vals:
        return vals
    # 3 帧滑动平均，压掉单帧毛刺
    out = []
    for i, v in enumerate(vals):
        lo, hi = max(0, i - 1), min(len(vals), i + 2)
        out.append(sum(vals[lo:hi]) / (hi - lo))
    return out


def speech_chunks(frames):
    if not frames:
        return []
    th = max(frames) * 0.12
    chunks = []
    start = None
    for i, v in enumerate(frames):
        if v > th:
            if start is None:
                start = i
        else:
            if start is not None:
                chunks.append((start * FRAME_SEC, i * FRAME_SEC))
                start = None
    if start is not None:
        chunks.append((start * FRAME_SEC, len(frames) * FRAME_SEC))
    # 合并短空隙 / 丢掉碎片
    merged = []
    for s, e in chunks:
        if merged and s - merged[-1][1] < 0.25:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return [(s, e) for s, e in merged if e - s >= 0.15]


def pick_boundaries(chunks, n, weights):
    """按每句字数比例定切点，再吸附到最近的停顿上。

    字数比例比「平均分」靠谱得多：课本音频语速稳定，长句就该占更长时间。
    """
    if n <= 1:
        return None
    t0, t1 = chunks[0][0], chunks[-1][1]
    gaps = [(chunks[i][1] + chunks[i + 1][0]) / 2 for i in range(len(chunks) - 1)]
    total = sum(weights) or n
    cum = 0.0
    ideal = []
    for wgt in weights[:-1]:
        cum += wgt
        ideal.append(t0 + (t1 - t0) * cum / total)
    m = len(gaps)
    if not m:
        return None
    picks = []
    last = -1
    for i, p in enumerate(ideal):
        room = m - (n - 1 - i)   # 后面还要留够切点
        best, bi = None, -1
        for j in range(last + 1, room + 1):
            d = abs(gaps[j] - p)
            if best is None or d < best:
                best, bi = d, j
        if bi < 0:
            return None
        picks.append(bi)
        last = bi
    return [gaps[j] for j in picks]


def segments_for(chunks, n, weights):
    if not chunks:
        return [(0.0, 0.0)] * n
    t0, t1 = chunks[0][0], chunks[-1][1]
    bounds = pick_boundaries(chunks, n, weights)
    if not bounds:
        total = sum(weights) or n
        cum, bounds = 0.0, []
        for wgt in weights[:-1]:
            cum += wgt
            bounds.append(t0 + (t1 - t0) * cum / total)
    edges = [t0] + sorted(bounds) + [t1]
    segs = []
    for i in range(n):
        s = max(0.0, edges[i] - 0.15)
        e = edges[i + 1] + 0.15 if i == n - 1 else edges[i + 1]
        if i + 1 < n and segs and s < segs[-1][1]:
            s = segs[-1][1]
        segs.append((round(s, 1), round(e, 1)))
    return segs


def build(level, subset):
    base = ROOT / level
    data = base / "data" / subset if subset else base / "data"
    out_name = f"audio-segments-{subset}.js" if subset else "audio-segments.js"
    out_path = base / out_name
    suffix = f"_{subset.upper()}" if subset else ""
    lessons = []
    for path in sorted(data.iterdir()):
        m = LESSON_RE.match(path.name)
        if m:
            lessons.append(json.loads(path.read_text(encoding="utf-8")))
    lessons.sort(key=lambda d: d["lesson"])
    if not lessons:
        sys.exit(f"{data} 下没有 lessonNN.json")

    result = {}
    for lesson in lessons:
        L = lesson["lesson"]
        for i, text in enumerate(lesson["texts"]):
            track = f"{L}-{2 * i + 1}"
            url = f"{AUDIO_BASE}/lesson-{L:02d}/{track}.mp3"
            mp3 = CACHE / f"L{L}-{2 * i + 1}.mp3"
            wav = CACHE / f"L{L}-{2 * i + 1}.wav"
            fetch(url, mp3)
            decode(mp3, wav)
            chunks = speech_chunks(rms_frames(wav))
            lines = text.get("lines") or []
            if not lines:
                continue
            segs = segments_for(chunks, len(lines), [len(ln.get("cn") or "") + 3 for ln in lines])
            result[text["id"]] = [
                {
                    "line": li,
                    "start": s,
                    "end": e,
                    "cn": ln.get("cn", ""),
                }
                for li, ((s, e), ln) in enumerate(zip(segs, lines))
            ]

    head = (
        "// Per-sentence audio segments for the Texts player.\n"
        f"// AUTO-GENERATED by tools/gen-audio-segments.py from {level} audio (silence-based draft).\n"
        "// Verify by ear with the player's ✂ A/B row, then export to overwrite this file.\n"
        "// Shape: { textId: [ { line, start, end, cn } ] } — seconds into that text's mp3.\n"
        f"window.TEXT_AUDIO_SEGMENTS{suffix} = "
    )
    tail = (
        ";\n\n// Alias used by the level's own loader.\n"
        f"window.AUDIO_SEGMENTS{suffix} = window.TEXT_AUDIO_SEGMENTS{suffix};\n"
    )
    text = head + json.dumps(result, indent=2, ensure_ascii=False) + tail
    if "--check" in sys.argv:
        if not out_path.exists() or out_path.read_text(encoding="utf-8") != text:
            print(f"需要重新生成：{out_path.relative_to(ROOT)}")
            return 1
        return 0
    out_path.write_text(text, encoding="utf-8")
    print(f"wrote {out_path.relative_to(ROOT)}  ({len(result)} texts)")
    return 0


def main():
    argv = sys.argv[1:]
    subset = ""
    if "--set" in argv:
        i = argv.index("--set")
        subset = argv[i + 1]
        del argv[i:i + 2]
    level = next((a for a in argv if not a.startswith("-")), None)
    if not level:
        sys.exit("用法：python3 tools/gen-audio-segments.py <level> [--set <subset>] [--check]")
    sys.exit(build(level, subset))


if __name__ == "__main__":
    main()
