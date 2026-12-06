#!/usr/bin/env python3
"""扫描件转写查漏：拿 OCR 文字层对照人工（或子代理）逐页转写的稿子，找转写漏掉的段落。

    python ocr_cover.py <OCR文本目录或文件> <转写稿目录或文件> [--pattern "p{n:02d}"] [--pages 2-31] [--min 40] [--both]

例：
    python ocr_cover.py source/ocr source/raw --pages 2-31          # source/ocr/p02.txt 对 source/raw/p02.md ……
    python ocr_cover.py source/ocr source/raw                       # 不给页码：两边按文件名（去扩展名）配对
    python ocr_cover.py ocr/p07.txt raw/p07.md --min 25             # 只比一对文件

- 两边都是目录、给了 --pages：按 --pattern 拼出文件名（不含扩展名，默认 p{n:02d}，即 p02、p03……），
  在两个目录里各找同名的文件（扩展名不限，OCR 一般是 .txt，转写稿一般是 .md）。
  --pages 写法：2-31、3,5,8-10。
- 两边都是目录、没给 --pages：按文件名（去扩展名）配对，只比两边都有的。
- 两边都是文件：只比这一对。

做法：两边都去掉空格、标点、数字，只留字母并转成小写（带重音的字母去掉重音，é 当 e），
然后用 difflib 逐字母对齐。每页报告：
    OCR 有多少字母、转写有多少、OCR 的字母有多少被转写覆盖、转写多出多少；
    OCR 里连续 >= --min 个字母在转写稿里没有对应的片段（“OCR 有、转写无”）。
加 --both 时也列出转写里连续 >= --min 个字母在 OCR 里没有的片段（查转写者凭空补写的话）。

转写稿里这些东西是转写者写的，不在印刷页面上，比对前先去掉：
    HTML 注释（<!--p.5-->、<!--layout: …-->、<!--box--> 等）、
    图片描述 ![IMG: …](…)、图注前缀 “Caption:”、脚注区标题 “## Notes”。

为什么逐字母而不按词比：扫描件的 OCR 常把一个词拆成几段（“Zio nism”“decisio n”），
还夹着错字，按词比几乎每行都报错，误报多到没法看。去掉空格逐字母对齐以后，零散的错字、
拆词都被对齐吸收，只有成串对不上的地方才会冒出来，这才值得回页面图去看。

怎么看结果：
- 覆盖率通常在 95% 以上；明显偏低的页先看。
- 报出来的片段多半不是真漏，而是错位：转写稿按“主文 → 边栏 → 图注 → 脚注”的顺序写，
  OCR 却按版面顺序读，脚注、图注、边栏被挪到页末，对齐时就成了一段“OCR 有、转写无”
  （同时转写多出一段）。这种情况下把片段拿去转写稿里搜一下，能搜到就是错位。
- 搜不到的，回到页面图（小字放大到 300–400 dpi）核实，确认漏了再补进转写稿。
- --min 默认 40 个字母（约七八个英文词）；想查漏掉的短句可以降到 20–25，误报会多一些。

逐字母对齐的计算量是两边长度的乘积，适合逐页比（每页几千个字母，一页一两秒以内）；
不要拿整本书一次比。只用标准库。
"""
import argparse
import difflib
import re
import sys
import unicodedata
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def letters(text: str) -> str:
    """只留字母，转小写，去掉重音符号。"""
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if c.isalpha())


def strip_transcript(text: str) -> str:
    """去掉转写者自己加的东西：HTML 注释、图片描述、Caption: 前缀、## Notes 标题。"""
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"!\[IMG:[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\bCaption:", " ", text)
    text = re.sub(r"^#+\s*Notes\s*$", " ", text, flags=re.M)
    return text


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


def compare(ocr_text: str, raw_text: str, minimum: int, both: bool):
    o = letters(ocr_text)
    r = letters(strip_transcript(raw_text))
    sm = difflib.SequenceMatcher(None, o, r, autojunk=False)
    matched = sum(b.size for b in sm.get_matching_blocks())
    ops = sm.get_opcodes()
    gaps = [o[i1:i2] for tag, i1, i2, j1, j2 in ops
            if tag in ("delete", "replace") and (i2 - i1) - (j2 - j1) >= minimum]
    extras = [r[j1:j2] for tag, i1, i2, j1, j2 in ops
              if tag in ("insert", "replace") and (j2 - j1) - (i2 - i1) >= minimum] if both else []
    inserted = sum(j2 - j1 for tag, i1, i2, j1, j2 in ops if tag == "insert")
    return dict(ocr=len(o), raw=len(r), cover=matched / max(1, len(o)), inserted=inserted, gaps=gaps, extras=extras)


def report(label: str, res: dict) -> None:
    print(f"{label}: OCR {res['ocr']} 字母，转写 {res['raw']}，OCR 被覆盖 {res['cover']:.1%}，转写多出 {res['inserted']}")
    for g in res["gaps"]:
        print(f"   OCR 有、转写无（{len(g)}）：{g[:200]}{'…' if len(g) > 200 else ''}")
    for g in res["extras"]:
        print(f"   转写有、OCR 无（{len(g)}）：{g[:200]}{'…' if len(g) > 200 else ''}")


def parse_pages(spec: str):
    pages = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", part)
        if m:
            pages += range(int(m.group(1)), int(m.group(2)) + 1)
        elif part.isdigit():
            pages.append(int(part))
        else:
            sys.exit(f"--pages 写法不对：{spec}（例：2-31 或 3,5,8-10）")
    return pages


def find_by_stem(folder: Path, stem: str):
    hits = sorted(p for p in folder.glob(stem + ".*") if p.is_file())
    if not hits and (folder / stem).is_file():
        hits = [folder / stem]
    return hits[0] if hits else None


def natural_key(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def main():
    ap = argparse.ArgumentParser(description="扫描件转写查漏：OCR 文字层与转写稿逐字母对齐")
    ap.add_argument("ocr", help="OCR 文本目录或单个文件")
    ap.add_argument("raw", help="转写稿目录或单个文件")
    ap.add_argument("--pattern", default="p{n:02d}", help="文件名（不含扩展名）格式，配合 --pages 用，默认 p{n:02d}")
    ap.add_argument("--pages", help="页码，如 2-31 或 3,5,8-10")
    ap.add_argument("--min", type=int, default=40, help="报告的最短连续片段（字母数），默认 40")
    ap.add_argument("--both", action="store_true", help="也列出转写有、OCR 无的片段")
    a = ap.parse_args()

    ocr, raw = Path(a.ocr), Path(a.raw)
    if not ocr.exists() or not raw.exists():
        sys.exit(f"找不到：{ocr if not ocr.exists() else raw}")
    pairs = []      # (标签, OCR 文件, 转写文件)
    if ocr.is_file() and raw.is_file():
        pairs.append((raw.stem, ocr, raw))
    elif ocr.is_dir() and raw.is_dir():
        if a.pages:
            for n in parse_pages(a.pages):
                stem = a.pattern.format(n=n)
                pairs.append((f"p.{n}", find_by_stem(ocr, stem), find_by_stem(raw, stem)))
        else:
            o_stems = {p.stem: p for p in ocr.iterdir() if p.is_file()}
            r_stems = {p.stem: p for p in raw.iterdir() if p.is_file()}
            common = sorted(set(o_stems) & set(r_stems), key=natural_key)
            if not common:
                sys.exit("两个目录里没有同名（去扩展名）的文件；给 --pages 和 --pattern 试试")
            pairs = [(s, o_stems[s], r_stems[s]) for s in common]
    else:
        sys.exit("两个参数要么都是目录，要么都是文件")

    flagged, low = [], []
    for label, o, r in pairs:
        if o is None:
            print(f"{label}: 没有 OCR 文本")
            continue
        if r is None:
            print(f"{label}: 没有转写稿")
            continue
        res = compare(read(o), read(r), a.min, a.both)
        report(label, res)
        if res["gaps"] or res["extras"]:
            flagged.append(label)
        if res["ocr"] and res["cover"] < 0.9:
            low.append(label)
    print()
    print(f"共比 {len(pairs)} 对；有片段要回页面核实的：{', '.join(flagged) or '无'}；覆盖率低于 90% 的：{', '.join(low) or '无'}")


if __name__ == "__main__":
    main()
