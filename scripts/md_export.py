#!/usr/bin/env python3
"""导出给人读的全书中文 Markdown，并做一遍交付前的文字扫描。

    python md_export.py <项目目录> <输出.md> [--reading]

- 去掉段落锚点和 <!--file:…--> 之类的标记，章与章之间用分隔线隔开，方便通读、批注、发给别人。
  这只是副本，改稿仍然改 zh/*.md（或合并稿再 unmerge）。
- --reading：按阅读版处理，去掉注释区、注号和【原文待核】，读者注释（<!--读者-->）也一并去掉；
  译者说明和 build.reading_exclude 里的文件不收，同合成阅读版 PDF 时一致。
- 扫描并列出：中文里夹半角标点；引号、书名号、括号不成对；残留的“校注：”“译者注：”“此处略”“TODO”；
  术语表 forbidden_zh 一栏禁用的译法；还剩多少处【原文待核】。
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import booktool  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def main():
    ap = argparse.ArgumentParser(description="导出全书中文 MD 并扫描")
    ap.add_argument("project"); ap.add_argument("out")
    ap.add_argument("--reading", action="store_true")
    a = ap.parse_args()
    root = Path(a.project)
    files = sorted((root / "zh").glob("*.md"))
    pj = root / "project.json"
    build = json.loads(pj.read_text(encoding="utf-8")).get("build", {}) if pj.exists() else {}
    if a.reading:       # 去掉哪些，同合成阅读版 PDF 时一致：译者说明，以及 reading_exclude 里的前缀或标题
        def left_out(f):
            text = booktool.read_text(f)
            return booktool.is_translator_page(text) or any(f.name.startswith(p) or booktool.h1_title(text) == p for p in build.get("reading_exclude") or [])
        files = [f for f in files if not left_out(f)]
    ix = root / "build" / f"index_pages{'_阅读版' if a.reading else ''}.json"
    index_pages = json.loads(ix.read_text(encoding="utf-8")) if ix.exists() else {}
    glossary = booktool.load_glossary(root / "glossary" / "glossary.csv")
    issues, parts, pending = [], [], 0
    half = re.compile(r"[一-鿿][,;:!?]|[,;:!?][一-鿿]|[一-鿿]\([一-鿿]")
    for f in files:
        text = booktool.read_text(f)
        body = text.split("\n## 注释与引用")[0]
        pending += booktool.count_pending(text)
        shown = re.sub(r"<!--.*?-->", "", body, flags=re.S)
        for m in half.finditer(shown):
            issues.append(f"{f.name} 半角标点：{shown[max(0, m.start() - 10):m.end() + 10].strip()}")
        for blk in re.split(r"<!--b\d+[^>]*-->", body):
            s = re.sub(r"<!--.*?-->", "", blk, flags=re.S)
            for l, r in (("“", "”"), ("《", "》"), ("（", "）")):
                if s.count(l) != s.count(r) and not s.lstrip().startswith(">"):
                    issues.append(f"{f.name} {l}{r}不成对：{s.strip()[:40]}")
        for bad in ("校注：", "译者注：", "此处略", "TODO"):
            if bad in text:
                issues.append(f"{f.name} 残留：{bad}")
        for row in glossary:
            for w in booktool.forbidden_hits(body, row):
                issues.append(f"{f.name} 禁用译法“{w}”（应作“{row.get('zh', '')}”）")
        show = any(f.name.startswith(p) for p in build.get("reading_source_names") or [])
        out = re.sub(r"\{\{索引:(\d+)\}\}", lambda m: index_pages.get(m[1], ""), text)
        if a.reading:
            out = out.split("\n## 注释与引用")[0]
            out = re.sub(r"⁠?\[\d+\]|【原文待核】", "", out)
        out = re.sub(r"^<!--(?:\s*(?:诗|落款)\s*|b\d+[^>]*|file:[^>]*|p\.[^>]*)-->[ \t]*\n?", "", out, flags=re.M)
        out = re.sub(r"<!--\s*原文[:：]\s*([^>]*?)\s*-->(（)?", lambda m: (m[2] or "") if a.reading and not show else f"（{m[1]}，" if m[2] else f"（{m[1]}）", out)
        out = re.sub(r"^<!--(?:(?!-->).)*-->[ \t]*\n|<!--.*?-->", "", out, flags=re.S | re.M)        # <!--待核：…-->、<!--读者--> 等工作标记不给外人看
        parts.append(out.strip())
    Path(a.out).write_text("\n\n---\n\n".join(parts) + "\n", encoding="utf-8")
    han = sum(len(re.findall(r"[一-鿿]", p)) for p in parts)
    print(f"写出 {a.out}：{len(files)} 个文件，{han} 个汉字；正文还有【原文待核】{pending} 处")
    for line in issues[:80]:
        print("  " + line)
    print(f"扫描发现 {len(issues)} 处问题" + ("（只列前 80 处）" if len(issues) > 80 else ""))
    return 1 if issues else 0


if __name__ == "__main__":
    sys.exit(main())
