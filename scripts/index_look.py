#!/usr/bin/env python3
"""索引逐条人工看（阶段 6，换算页码之前）：把每个词条在原书各页的上下文列出来，由人判断，再把决定落成文件。

    python index_look.py look  <项目> --index source/index/raw.tsv [--pages source/raw] [--from 1 --to 60] [--width 16]
    python index_look.py apply <项目> --index source/index/raw.tsv --decisions source/index/decisions.tsv --out source/index/final.tsv

为什么要看：原书索引常是按字面检索做的，会把同形的别的词收进来（“新自由主义”收进“自由主义”，韩文“祖国”和人名“曹国”
同形，“子公司”里含“烈士”）；录入索引时又容易漏掉一两个页码。这两种错，换算脚本都会照样搬过去，看不出来。

索引的两种写法：
- TSV，每行：层级（0 主条，1 子条）、原文词条、页码（“12, 45~47”，连字符 ~ - – — 都认）、查找词（可省，几个写法用 | 分开）；
- 或 source/chapters/<前缀>_index.md，每段“Head: 12, 45–47”（只能 look；分号隔开的子条目各算一条）。
原书每页的文字：--pages 给一个目录，里面是 p012.md / p012.txt 这样的逐页文字（最准）；不给就用 source/chapters 里
带原书页码的段落锚点（<!--b014 p.95-->）推，跨页的长段会在它可能覆盖的每一页都列出来。

look 的输出：每条一行标题，下面每个页码一行，【】里是找到的词。
    ？？      这一页没找到这个词：原书按大意标的、换了说法，或者页码录错了，翻页面图看
    ⊂        拉丁文字里，词条只是一个更长的词的一部分
decisions.tsv 表头：词条、动作（删／加／改）、页码、改成、理由。页码要和索引里的那一项完全一样；理由必填。
apply 全有或全无：有一条对不上就不写文件。索引换算一律用 final.tsv，raw.tsv 保持原书原样。
"""
import argparse
import csv
import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ITEM = re.compile(r"^(\d+)(?:\s*[~\-–—]\s*(\d+))?$")
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7a3]")


def parse(item):
    """'45~47' → (45, 47)；'217–9' → (217, 219)；不合规返回 None"""
    m = ITEM.match(item.strip())
    if not m:
        return None
    a, b = m[1], m[2] or m[1]
    if len(b) < len(a):
        b = a[:len(a) - len(b)] + b
    return int(a), int(b)


def items(pages):
    return [x.strip() for x in pages.split(",") if x.strip()]


def read_index(path):
    """→ [(层级, 词条, 页码, [查找词])]"""
    text = path.read_text(encoding="utf-8-sig")
    rows = []
    if path.suffix == ".md":
        for blk in re.split(r"\n\s*\n", re.sub(r"<!--.*?-->", "", text)):
            blk = " ".join(blk.split())
            if not blk or blk.startswith("#"):
                continue
            head = ""
            for k, seg in enumerate(blk.split(";")):
                m = re.match(r"\s*(.*?)[:,]?\s*((?:\d+(?:\s*[–—~-]\s*\d+)?(?:\s*,\s*|\s*$))*)$", seg)
                name, pages = m[1].strip(" :"), m[2].strip(" ,")
                if k == 0:
                    head, _, sub = name.partition(":")
                    name = sub.strip() or head
                rows.append((1 if k else 0, name if name == head else f"{head}: {name}", pages, keys(name)))
        return rows
    for n, r in enumerate(csv.reader(text.splitlines(), delimiter="\t", quoting=csv.QUOTE_NONE), 1):
        if not r or not "".join(r).strip():
            continue
        if len(r) < 3:
            sys.exit(f"{path} 第 {n} 行不足三列：{r}")
        rows.append((int(r[0]) if r[0].isdigit() else 0, r[1].strip(), r[2].strip(),
                     [k for k in r[3].split("|") if k] if len(r) > 3 and r[3].strip() else keys(r[1])))
    return rows


def keys(head):
    """词条 → 查找词：去掉括注；“姓, 名”两种次序都查，再单查姓"""
    base = re.sub(r"[（(].*?[）)]|[*《》“”\"]", "", head).strip()
    if re.search(r"[,，]", base):
        a, b = [x.strip() for x in re.split(r"[,，]", base, maxsplit=1)]
        return [k for k in (f"{b} {a}", f"{a} {b}", a) if k.strip()]
    return [base]


def pattern(k):
    sep = r"[\s·ㆍ・‘’“”\"'《》〈〉「」]*"
    if CJK.search(k):
        return re.compile(sep.join(re.escape(c) for c in k if not c.isspace()))
    return re.compile(r"\s+".join(map(re.escape, k.split())), re.I)


def page_texts(root, pages_dir):
    join = lambda t: re.sub(r"\s+", " ", re.sub(r"(?<=[A-Za-z])-\s*\n\s*(?=[a-z])", "", re.sub(r"<!--.*?-->", "", t)))
    out = {}
    if pages_dir:
        for f in sorted((root / pages_dir).iterdir()):
            m = re.match(r"\D*0*(\d+)\.(md|txt)$", f.name)
            if m:
                out[int(m[1])] = join(f.read_text(encoding="utf-8"))
        return out
    seq = []
    for f in sorted((root / "source" / "chapters").glob("*.md")):
        for m in re.finditer(r"<!--b\d+\s+p\.(\d+)-->\n(.*?)(?=\n\n<!--b|\Z)", f.read_text(encoding="utf-8"), re.S):
            seq.append((int(m[1]), join(m[2])))
    for i, (p, t) in enumerate(seq):
        nxt = seq[i + 1][0] if i + 1 < len(seq) else p
        for q in range(p, max(p, nxt) + 1 if nxt - p < 12 else p + 1):
            out[q] = out.get(q, "") + " ¶ " + t
    return out


def context(text, ks, width, most=3):
    seen = []
    for k in ks:
        for m in pattern(k).finditer(text):
            if any(abs(m.start() - s) < 8 for s, _ in seen):
                continue
            inside = not CJK.search(k) and (text[m.start() - 1:m.start()].isalpha() or text[m.end():m.end() + 1].isalpha())
            seen.append((m.start(), ("⊂" if inside else "") + text[max(0, m.start() - width):m.start()] + f"【{m[0]}】" + text[m.end():m.end() + width]))
        if seen:
            break
    if not seen:
        return "？？"
    return " ‖ ".join(s for _, s in seen[:most]) + (f" (+{len(seen) - most})" if len(seen) > most else "")


def irregular(pages):
    """不合规或不递增的页码：多半是录入错"""
    bad, last = [], 0
    for x in items(pages):
        r = parse(x)
        if not r or r[1] < r[0] or r[0] <= last:
            bad.append(x)
        if r:
            last = max(last, r[1])
    return bad


def look(a):
    root = Path(a.project)
    rows, text = read_index(root / a.index), page_texts(root, a.pages)
    if not text:
        sys.exit("没有找到原书各页的文字：给 --pages，或者让原文锚点带页码")
    total = miss = 0
    for n, (lv, head, pages, ks) in enumerate(rows, 1):
        if n < a.first or (a.last and n > a.last):
            continue
        print(f"#{n}{'  └' if lv else ''} {head}")
        for x in irregular(pages):
            print(f"  ！页码不合规或不递增：{x}")
        for x in items(pages):
            r = parse(x)
            if not r:
                continue
            for mark, p in [("", r[0])] + ([("~", r[1])] if r[1] != r[0] else []):
                c = context(text.get(p, ""), ks, a.width) if p in text else "（没有这一页的文字）"
                total += 1; miss += c == "？？"
                print(f"  {mark}{p}: {c}")
    print(f"共列出 {total} 处，{miss} 处没找到字面。每一处都要看：找到了字面也可能是别的词。")
    return 0


def apply(a):
    root = Path(a.project)
    lines = [r for r in csv.reader((root / a.index).read_text(encoding="utf-8-sig").splitlines(), delimiter="\t", quoting=csv.QUOTE_NONE) if r]
    by = {}
    for r in lines:
        by.setdefault(r[1], []).append(r)
    errors, done = [], 0
    with open(root / a.decisions, encoding="utf-8-sig", newline="") as f:
        for n, d in enumerate(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE), 2):
            head, act, page, new, why = [(d.get(k) or "").strip() for k in ("词条", "动作", "页码", "改成", "理由")]
            where = f"第 {n} 行 {head} {act} {page}"
            if not why:
                errors.append(f"{where}：没写理由"); continue
            if len(by.get(head, [])) != 1:
                errors.append(f"{where}：索引里有 {len(by.get(head, []))} 个这样的词条"); continue
            row = by[head][0]; cur = items(row[2])
            if act == "加":
                if not parse(page) or page in cur:
                    errors.append(f"{where}：页码不合规或已经有了"); continue
                cur.append(page)
            elif act in ("删", "改"):
                if cur.count(page) != 1:
                    errors.append(f"{where}：索引里没有这一项（现有 {row[2]}）"); continue
                repl = items(new) if act == "改" else []
                if act == "改" and (not repl or any(not parse(x) for x in repl)):
                    errors.append(f"{where}：“改成”不合规"); continue
                i = cur.index(page); cur[i:i + 1] = repl
            else:
                errors.append(f"{where}：动作只能是 删、加、改"); continue
            row[2] = ", ".join(sorted(cur, key=lambda x: parse(x) or (0, 0))); done += 1
    for r in lines:
        for x in irregular(r[2]):
            errors.append(f"改完以后 {r[1]} 的页码仍不合规或不递增：{x}")
    if errors:
        print("\n".join(errors)); print(f"{len(errors)} 处有问题，没有写文件"); return 1
    out = root / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join("\t".join(r) for r in lines) + "\n", encoding="utf-8", newline="\n")
    empty = [r[1] for r in lines if not r[2]]
    print(f"落实 {done} 条决定，写到 {out}" + (f"；没有页码的词条（确认是大类或参见，否则删去）：{'、'.join(empty)}" if empty else ""))
    return 0


def main():
    ap = argparse.ArgumentParser(description="索引逐条人工看")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("look"); p.add_argument("project"); p.add_argument("--index", required=True); p.add_argument("--pages")
    p.add_argument("--from", dest="first", type=int, default=1); p.add_argument("--to", dest="last", type=int, default=0)
    p.add_argument("--width", type=int, default=16)
    p = sub.add_parser("apply"); p.add_argument("project"); p.add_argument("--index", required=True)
    p.add_argument("--decisions", required=True); p.add_argument("--out", required=True)
    a = ap.parse_args()
    return {"look": look, "apply": apply}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
