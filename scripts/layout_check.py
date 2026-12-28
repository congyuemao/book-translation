"""版式体检：python layout_check.py <成品.pdf> [同名.html]

合成脚本的 validation 查的是缺图、溢出、链接这类硬错；这里查一眼能看出来、机器校验却放过的版式毛病：
- 引文左右缩进不相等，引文字号不比正文小
- 诗歌没有居中（同名 HTML 里 blockquote.verse 的各行）
- 中文假斜体（没有斜体字库，硬把字拉斜）
- 标题落在页底、图前一页留大片空白、一页只剩一两行
- 文字超出版心
查出来的逐条看页面，不一定都要改。查完没有问题也要把各类版面（引文、诗、注释、书目、表、图注、落款）放大到能看清字再看一遍。
只需要 pymupdf。有问题时退出码是 1。"""
import collections
import html as H
import re
import sys
from pathlib import Path

import pymupdf

HAN = re.compile(r"[㐀-鿿]")
NOTE = re.compile(r"\s*(?:\[\d+\]\s*)+$")


def plain(s):
    s = re.sub(r'<a class="note-ref"[^>]*>.*?</a>', "", s, flags=re.S)
    return re.sub(r"[\s\u2060]+", "", H.unescape(re.sub(r"<[^>]*>", "", s)))


def read_lines(page):
    rows = []
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            spans = [s for s in ln["spans"] if s["text"].strip(" \u2060")]
            if not spans:
                continue
            body = [s for s in spans if not NOTE.fullmatch(s["text"].replace("\u2060", ""))] or spans
            rows.append({
                "x0": min(s["bbox"][0] for s in body), "x1": max(s["bbox"][2] for s in body), "y": ln["bbox"][1], "y1": ln["bbox"][3],
                "text": re.sub(r"[\s\u2060]+", "", "".join(s["text"] for s in body)),
                "size": max(body, key=lambda s: len(s["text"]))["size"], "flat": abs(ln["dir"][1]) < 0.01, "spans": spans})
    # 同一行常被拆成几段，按高度并起来
    rows.sort(key=lambda r: (round(r["y"]), r["x0"]))
    out = []
    for r in rows:
        p = out[-1] if out else None
        if p and abs(p["y"] - r["y"]) < 2.5 and 0 <= r["x0"] - p["x1"] + 3 < 40:
            p["x1"] = max(p["x1"], r["x1"]); p["text"] += r["text"]; p["spans"] += r["spans"]
        else:
            out.append(r)
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__); return 0
    pdf = Path(sys.argv[1]); page_html = Path(sys.argv[2]) if len(sys.argv) > 2 else pdf.with_suffix(".html")
    doc = pymupdf.open(pdf)
    pages = [read_lines(p) for p in doc]
    H_ = doc[len(doc) // 2].rect.height
    sizes = collections.Counter()
    for rows in pages:
        for r in rows:
            sizes[round(r["size"], 1)] += len(r["text"])
    base = sizes.most_common(1)[0][0]
    # 版心：正文字号的行最常见的左右边
    left, right = collections.Counter(), collections.Counter()
    for rows in pages:
        for r in rows:
            if abs(r["size"] - base) < 0.15 and len(r["text"]) > 12:
                left[round(r["x0"])] += 1; right[round(r["x1"])] += 1
    c0, c1 = left.most_common(1)[0][0], right.most_common(1)[0][0]
    out = collections.defaultdict(list)
    full = lambda p: any(b["bbox"][1] < 2 and b["bbox"][2] - b["bbox"][0] > p.rect.width * 0.9 for b in p.get_image_info())
    body_of = lambda rows: [r for r in rows if H_ * 0.08 < r["y"] < H_ * 0.91]

    for n, (p, rows) in enumerate(zip(doc, pages), 1):
        if n in (1, len(doc)) or full(p):
            continue
        body = body_of(rows)
        for r in body:
            if r["flat"] and any(HAN.search(s["text"]) and s["flags"] & 2 for s in r["spans"]):
                out["中文假斜体"].append((n, r["text"][:18]))
            if r["x1"] > c1 + base * 0.9:
                out["超出版心"].append((n, f"多出 {r['x1'] - c1:.0f} 磅", r["text"][-14:]))
        # 整页章首没有正文，不算
        if body and any(r["size"] < base * 1.2 for r in body):
            last = max(body, key=lambda r: r["y"])
            if last["size"] > base * 1.2 and len(body) > 1:
                out["标题在页底"].append((n, last["text"][:20]))
            if len(body) <= 2 and not p.get_image_info():
                out["一页只有一两行"].append((n, body[0]["text"][:20]))
        if n < len(doc):
            top = [b["bbox"] for b in doc[n].get_image_info() if b["bbox"][1] < H_ * 0.14]
            bottom = max([r["y1"] for r in body] + [b["bbox"][3] for b in p.get_image_info()] or [0])
            if top and not full(doc[n]) and bottom < H_ * 0.72:
                out["图前留白"].append((n, f"只排到 {bottom / H_:.0%}"))

    if page_html.exists():
        src = page_html.read_text(encoding="utf-8")
        index = collections.defaultdict(list)
        for n, rows in enumerate(pages, 1):
            for r in rows:
                index[r["text"][:8]].append((n, r))
        for block in re.findall(r'<blockquote class="verse">(.*?)</blockquote>', src, re.S):
            for line in re.findall(r'class="verse-line">(.*?)(?:<br|</p>|\n)', block, re.S):
                t = plain(line)
                for n, r in index.get(t[:8], []):
                    if r["text"].startswith(t[:12]) and abs((r["x0"] + r["x1"]) / 2 - (c0 + c1) / 2) > 3:
                        out["诗行没有居中"].append((n, t[:14], f"偏 {(r['x0'] + r['x1']) / 2 - (c0 + c1) / 2:+.0f} 磅"))
        lefts, rights, qsize = collections.Counter(), collections.Counter(), collections.Counter()
        for block in re.findall(r'<blockquote class="quote-lines">(.*?)</blockquote>', src, re.S):
            for para in re.findall(r"<p[^>]*>(.*?)</p>", block, re.S):
                t = plain(para)
                if len(t) < 80:
                    continue
                for n, rows in enumerate(pages, 1):
                    for r in rows:
                        if len(r["text"]) > 14 and r["text"][:14] in t:
                            lefts[round(r["x0"])] += 1; rights[round(r["x1"])] += 1; qsize[round(r["size"], 1)] += 1
                if sum(lefts.values()) > 150:
                    break
            if sum(lefts.values()) > 150:
                break
        if lefts:
            a, b = lefts.most_common(1)[0][0] - c0, c1 - rights.most_common(1)[0][0]
            q = qsize.most_common(1)[0][0]
            print(f"引文：左缩 {a:.0f} 磅，右缩 {b:.0f} 磅，字号 {q}（正文 {base}）")
            if abs(a - b) > base * 0.8:
                out["引文左右不对称"].append((f"左 {a:.0f} 磅", f"右 {b:.0f} 磅"))
            if q > base - 0.4:
                out["引文字号没有区别"].append((f"引文 {q}", f"正文 {base}"))
    else:
        print(f"没有同名 HTML（{page_html.name}），引文和诗歌没有查")

    print(f"{pdf.name}：{len(doc)} 页；字号 " + "，".join(f"{s} 磅" for s, _ in sizes.most_common(6)))
    for k, v in out.items():
        print(f"  {k} {len(v)} 处：" + "；".join(f"第 {x[0]} 页 " + " ".join(map(str, x[1:])) if isinstance(x[0], int) else " ".join(x) for x in v[:12]) + ("……" if len(v) > 12 else ""))
    if not out:
        print("  没有查出问题")
    return 1 if out else 0


if __name__ == "__main__":
    sys.exit(main())
