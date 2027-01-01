"""版式体检：python layout_check.py <成品.pdf> [同名.html]

合成脚本的 validation 查的是缺图、溢出、链接这类硬错；这里查一眼能看出来、机器校验却放过的版式毛病：
- 引文左右缩进不相等，引文字号不比正文小
- 诗歌没有居中（同名 HTML 里 blockquote.verse 的各行）
- 中文假斜体（没有斜体字库，硬把字拉斜）
- 标题落在页底、图前一页留大片空白、一页只剩一两行
- 文字超出版心
查出来的逐条看页面，不一定都要改。查完没有问题也要把各类版面（引文、诗、注释、书目、表、图注、落款）放大到能看清字再看一遍。
只需要 pymupdf。检出问题退出 1，否则退出 0。无法判断的项目单列，不代表通过。"""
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


def match_quotes(src, rows, unknown):
    # 短句也要整段核对。前缀只用来定位候选行，不能用来认定引文。
    starts = collections.defaultdict(list)
    for i, (_, r) in enumerate(rows):
        starts[r["text"][:8]].append(i)
    pattern = r"""<blockquote\b[^>]*\bclass=["'](?:[^"']*\s)?quote-lines(?:\s[^"']*)?["'][^>]*>(.*?)</blockquote>"""
    for block in re.findall(pattern, src, re.S):
        for para in re.findall(r"<p\b[^>]*>(.*?)</p>", block, re.S):
            t = plain(para)
            matches = []
            for k in range(1, min(8, len(t)) + 1):
                for i in starts.get(t[:k], ()):
                    j, pos = i, 0
                    while j < len(rows) and pos < len(t) and t.startswith(rows[j][1]["text"], pos):
                        pos += len(rows[j][1]["text"])
                        j += 1
                    if pos == len(t):
                        matches.append((i, j))
            if len(matches) != 1:
                unknown.append(("引文多处匹配" if matches else "引文未匹配", t[:18]))
                continue
            i, j = matches[0]
            yield para, rows[i:j]


def check_quotes(quotes, src, base, c0, c1, out, unknown):
    # 海报版文字左边有 6mm 内边距、1.2mm 竖线和 5mm 段内边距，右边有 9mm。
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", src, re.S))
    poster = "padding:0 9mm 0 6mm" in css and "border-left:1.2mm" in css
    offset = (6 + 1.2 + 5 - 9) * 72 / 25.4 if poster else 0
    if quotes:
        print(f"引文：匹配 {len(quotes)} 段 {sum(len(lines) for _, lines in quotes)} 行，正文 {base} 磅")
    for para, lines in quotes:
        for n, r in lines:
            q = round(r["size"], 1)
            if q > base - 0.4:
                out["引文字号没有区别"].append((n, r["text"][:18], f"引文 {q}，正文 {base}"))
        # 末行、手动换行和含网址的左对齐段落，行尾不能代表右边界。
        if c0 is None or c1 is None or len(lines) == 1 or re.search(r'<br\b|href="http', para):
            unknown.append((lines[0][0], "引文缩进", lines[0][1]["text"][:18]))
            continue
        for i, (n, r) in enumerate(lines[:-1]):
            a, b = r["x0"] - c0, c1 - r["x1"]
            # 书卷版首行另缩两字，用次行起点核实。
            if i == 0 and not poster and abs(r["x0"] - lines[1][1]["x0"] - 2 * r["size"]) < 2:
                a -= 2 * r["size"]
            diff = a - offset - b
            if abs(diff) <= base * 0.8:
                continue
            # 很短的行及英文按整词换行造成的空隙，不能据此认定缩进错误。
            following = lines[i + 1][1]
            word = re.match(r"[A-Za-z'-]+", following["spans"][0]["text"].lstrip())
            same_start = abs(c0 + a - following["x0"]) < 2
            if (r["x1"] - r["x0"] < (c1 - c0) / 2 or
                    (same_start and word and diff < 0 and -diff <= (len(word[0]) + 1) * r["size"] * 0.6)):
                unknown.append((n, "引文缩进，行尾留白", r["text"][:18]))
            else:
                out["引文左右不对称"].append((n, r["text"][:18], f"左 {a:.0f} 磅，右 {b:.0f} 磅"))


def edge(values):
    common = collections.Counter(round(x) for x in values).most_common(2)
    if common and common[0][1] >= 2 and (len(common) == 1 or common[0][1] > common[1][1]):
        return common[0][0]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__); return 0
    pdf = Path(sys.argv[1]); page_html = Path(sys.argv[2]) if len(sys.argv) > 2 else pdf.with_suffix(".html")
    doc = pymupdf.open(pdf)
    pages = [read_lines(p) for p in doc]
    H_ = doc[len(doc) // 2].rect.height
    out = collections.defaultdict(list)
    unknown = []
    src = page_html.read_text(encoding="utf-8") if page_html.exists() else None
    full = lambda p: any(b["bbox"][1] < 2 and b["bbox"][2] - b["bbox"][0] > p.rect.width * 0.9 for b in p.get_image_info())
    body_of = lambda rows: [r for r in rows if H_ * 0.08 < r["y"] < H_ * 0.91]
    bodies = {n: body_of(rows) for n, rows in enumerate(pages, 1)
              if (len(doc) <= 2 or 1 < n < len(doc)) and not full(doc[n - 1])}
    rows = [(n, r) for n, body in bodies.items() for r in body if r["text"] and not NOTE.fullmatch(r["text"])]
    quotes = list(match_quotes(src, rows, unknown)) if src is not None else []
    # 引文占多数时也不能用它自己推断正文字号和版心。
    quoted = {id(r) for _, lines in quotes for _, r in lines}
    prose = [r for _, r in rows if id(r) not in quoted and r["flat"]]
    sizes = collections.Counter()
    for r in prose:
        sizes[round(r["size"], 1)] += len(r["text"])
    top_sizes = sizes.most_common(2)
    if len(prose) < 2 or (len(top_sizes) == 2 and top_sizes[0][1] == top_sizes[1][1]):
        base = c0 = c1 = None
        unknown.append(("正文字号和版心，正文样本不足或字号并列",))
    else:
        base = top_sizes[0][0]
        anchors = [r for r in prose if abs(r["size"] - base) < 0.15 and len(r["text"]) > 12]
        c0, c1 = edge(r["x0"] for r in anchors), edge(r["x1"] for r in anchors)
        if c0 is None or c1 is None:
            unknown.append(("版心边界样本不足或并列",))

    for n, body in bodies.items():
        p = doc[n - 1]
        for r in body:
            if r["flat"] and any(HAN.search(s["text"]) and s["flags"] & 2 for s in r["spans"]):
                out["中文假斜体"].append((n, r["text"][:18]))
            if c0 is not None and r["x0"] < c0 - base * 0.9:
                out["超出版心"].append((n, f"左侧多出 {c0 - r['x0']:.0f} 磅", r["text"][:14]))
            if c1 is not None and r["x1"] > c1 + base * 0.9:
                out["超出版心"].append((n, f"右侧多出 {r['x1'] - c1:.0f} 磅", r["text"][-14:]))
        # 整页章首没有正文，不算
        if base is not None and body and any(r["size"] < base * 1.2 for r in body):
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

    if src is None:
        unknown.append((f"没有同名 HTML（{page_html.name}），引文和诗歌没有查",))
    elif base is not None:
        check_quotes(quotes, src, base, c0, c1, out, unknown)
    if src is not None and c0 is not None and c1 is not None:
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

    print(f"{pdf.name}：{len(doc)} 页；非引文字号 " + ("，".join(f"{s} 磅" for s, _ in sizes.most_common(6)) or "无"))
    failed = bool(out)
    if unknown:
        out["无法判断"] = unknown
    for k, v in out.items():
        print(f"  {k} {len(v)} 处：" + "；".join(f"第 {x[0]} 页 " + " ".join(map(str, x[1:])) if isinstance(x[0], int) else " ".join(x) for x in v[:12]) + ("……" if len(v) > 12 else ""))
    if not out:
        print("  没有查出问题")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
