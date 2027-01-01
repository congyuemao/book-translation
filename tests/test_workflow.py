"""流程回归测试：每一项对应一个真实出现过（或能复现）的流程断点。只用标准库，不联网、不出 PDF。

    python -m unittest discover -s tests -p test_workflow.py
"""
import csv
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
PENDING = "【原文待核】"
COLUMNS = ["type", "source", "en", "zh", "aliases_source", "aliases_zh", "forbidden_zh", "status", "basis", "url", "note"]


def run(script, *args, cwd=None):
    r = subprocess.run([sys.executable, "-B", str(SCRIPTS / script), *map(str, args)], capture_output=True, text=True,
                       encoding="utf-8", timeout=60, cwd=cwd)
    return r.returncode, r.stdout + r.stderr


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "书"
        code, out = run("booktool.py", "init", self.root, "--title", "Book", "--title-zh", "书")
        self.assertEqual(code, 0, out)

    # ---------- 小工具 ----------
    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def read(self, rel):
        return (self.root / rel).read_text(encoding="utf-8")

    def chapter(self, name, *blocks, notes=(), base="zh", head="## 注释与引用"):
        text = "\n\n".join(f"<!--b{i:03d} p.{i}-->\n{b}" for i, b in enumerate(blocks, 1)) + "\n"
        if notes:
            text += f"\n{head}\n\n" + "\n".join(f"{i}. {n}" for i, n in enumerate(notes, 1)) + "\n"
        return self.write(f"{base}/{name}", text)

    def source(self, name, *blocks, notes=()):
        return self.chapter(name, *blocks, notes=notes, base="source/chapters", head="## Notes")

    def project(self, **changes):
        path = self.root / "project.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        for key, value in changes.items():
            data[key] = {**data[key], **value} if isinstance(value, dict) else value
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def glossary(self, *rows):
        with open(self.root / "glossary/glossary.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, COLUMNS)
            w.writeheader()
            w.writerows(rows)

    def ledger(self, records=None):
        path = self.root / "audit/citations.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if records is None:
            return data["records"]
        data["records"] = records
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def tool(self, command, *args, code=None):
        got, out = run("booktool.py", command, self.root, *args)
        if code is not None:
            self.assertEqual(got, code, out)
        return out

    def script(self, name, command, *args, code=None):
        got, out = run(name, *([command] if command else []), self.root, *args)
        if code is not None:
            self.assertEqual(got, code, out)
        return out

    # ---------- 拆章 ----------
    def test_resplit_leaves_no_stale_chapters(self):
        book = self.write("source/book.md", "# Alpha\n\nOne.\n\n# Beta\n\nTwo.\n")
        out = self.root / "source/chapters"
        run("booktool.py", "split", book, "--out", out)
        book.write_text("# Alpha\n\nOne.\n\n# Gamma\n\nTwo.\n", encoding="utf-8")
        code, _ = run("booktool.py", "split", book, "--out", out, "--force")
        self.assertEqual(code, 0)
        self.assertEqual([p.name for p in sorted(out.glob("*.md"))], ["01_alpha.md", "02_gamma.md"])
        kept = [p for p in (self.root / "source").rglob("02_beta.md")]
        self.assertEqual(len(kept), 1, "旧章节要挪走留底，不能直接删掉")

    def test_split_over_99_chapters_sorts(self):
        book = self.write("source/book.md", "".join(f"# Ch {i}\n\nText.\n\n" for i in range(1, 102)))
        out = self.root / "source/chapters"
        run("booktool.py", "split", book, "--out", out)
        names = [p.name for p in sorted(out.glob("*.md"))]
        self.assertEqual(names[1], "002_ch_2.md")
        self.assertEqual(names[-1], "101_ch_101.md")

    # ---------- 校验 ----------
    def test_duplicate_anchor_reported(self):
        self.source("01_a.md", "# A", "First paragraph here.", "Second paragraph here.")
        self.write("zh/01_a.md", "<!--b001-->\n# 甲\n\n<!--b002-->\n第一段。\n\n<!--b002-->\n多出来的一段。\n\n<!--b003-->\n第二段。\n")
        self.assertIn("锚点重复", self.tool("check", code=1))

    def test_duplicate_source_anchor_reported(self):
        self.write("source/chapters/01_a.md", "<!--b001-->\n# A\n\n<!--b002-->\nOne.\n\n<!--b002-->\nTwo.\n")
        code, out = run("booktool.py", "source-check", self.root / "source/chapters")
        self.assertEqual(code, 1)
        self.assertIn("锚点重复", out)

    def test_nonstandard_notes_heading_reported(self):
        self.source("01_a.md", "# A", "Text.[1]", notes=["Source."])
        self.chapter("01_a.md", "# 甲", "正文。[1]", notes=["Source."], head="## 注释")
        self.assertIn("## 注释与引用", self.tool("check", code=1))

    def test_final_check_reports_missing_chapters(self):
        self.source("01_a.md", "# A", "Text.")
        self.source("02_b.md", "# B", "Text.")
        self.chapter("01_a.md", "# 甲", "正文。")
        self.tool("check", code=0)
        self.assertIn("02_b.md", self.tool("check", "--final", code=1))

    def test_forbidden_inside_preferred_is_allowed(self):
        self.glossary(dict(type="org", source="PNA", zh="巴勒斯坦民族权力机构", forbidden_zh="民族权力机构", status="verified", basis="新华社"))
        self.source("01_a.md", "# A", "The PNA met.", "The PNA left.")
        self.chapter("01_a.md", "# 甲", "巴勒斯坦民族权力机构开会。", "巴勒斯坦民族权力机构走了。")
        self.assertNotIn("禁用译法", self.tool("check", code=0))
        self.chapter("01_a.md", "# 甲", "巴勒斯坦民族权力机构开会。", "民族权力机构走了。")
        self.assertIn("禁用译法", self.tool("check", code=1))

    def test_short_glossary_row_does_not_crash(self):
        self.write("glossary/glossary.csv", ",".join(COLUMNS) + "\nperson,Karl Marx,,马克思,,,,verified,通行\n")
        _, out = run("booktool.py", "glossary-check", self.root / "glossary/glossary.csv")
        self.assertNotIn("Traceback", out)
        self.assertIn("列数不对", out)
        self.source("01_a.md", "# A", "Karl Marx wrote.")
        self.chapter("01_a.md", "# 甲", "马克思写道。")
        self.assertNotIn("Traceback", self.tool("check"))

    # ---------- 进度 ----------
    def ready_project(self):
        self.glossary(dict(type="person", source="Marx", zh="马克思", status="verified", basis="通行"))
        self.source("01_a.md", "# A", "Text.")
        self.chapter("01_a.md", "# 第1章 甲", "正文。")
        self.project(progress={"polished_chapters": ["01"]})
        data = json.loads(self.read("audit/citations.json"))
        data["round"] = 1
        self.write("audit/citations.json", json.dumps(data))

    def test_untranslated_index_does_not_block_status(self):
        self.ready_project()
        self.source("02_index.md", "# Index", "Marx: 12")
        out = self.tool("status", code=0)
        self.assertNotIn("建议下一步：继续逐章翻译", out)
        self.assertNotIn("建议下一步：润色", out)
        self.tool("check", "--final", code=0)

    def test_status_asks_for_reviews_before_building(self):
        self.ready_project()
        out = self.tool("status", code=0)
        self.assertIn("独立复核", out.split("建议下一步：")[1])

    def reviewed(self):
        self.ready_project()
        for mode in ("errors", "polish", "recheck", "proof"):
            self.write(f"audit/review/{mode}/index.json", '[{"n": 1, "file": "01_a.md", "part": 1, "chars": 3}]')
            self.write(f"audit/review/{mode}/01.json", "[]")
        self.write("cover/cover.html", "x")
        self.write("cover/back.html", "x")

    def test_sample_pdfs_are_not_the_finished_book(self):
        self.reviewed()
        self.write("build/样张_default.pdf", "x")
        self.write("build/样张_default_阅读版.pdf", "x")
        self.assertIn("合成", self.tool("status").split("建议下一步：")[1])

    def test_status_reports_stale_and_failed_builds(self):
        import hashlib
        self.reviewed()
        digest = hashlib.sha256((self.root / "zh/01_a.md").read_bytes()).hexdigest()
        for suffix in ("", "_阅读版"):
            self.write(f"build/书{suffix}.pdf", "x")
            self.write(f"build/validation{suffix}.json", json.dumps(
                {"status": "passed", "pdf": f"书{suffix}.pdf", "readingExcluded": [], "chapterHashes": {"01_a.md": digest}}))
        self.assertIn("目视检查", self.tool("status").split("建议下一步：")[1])
        self.chapter("01_a.md", "# 第1章 甲", "改过的正文。")
        out = self.tool("status")
        self.assertIn("旧", out.split("PDF：")[1])
        self.assertIn("重新合成", out.split("建议下一步：")[1])

    def test_status_notices_pdf_from_another_build(self):
        self.reviewed()
        self.write("build/书.pdf", "x")
        self.write("build/validation.json", json.dumps({"status": "failed", "pdf": "书.pdf", "bytes": 999, "chapterHashes": {}}))
        self.assertIn("对不上", self.tool("status").split("PDF：")[1])

    # ---------- 引文台账 ----------
    def test_translator_note_may_explain_the_marker(self):
        self.source("01_a.md", "# A", "Text.")
        self.chapter("01_a.md", "# 甲", "正文。")
        self.chapter("00_note.md", "# 译者说明", f"书中{PENDING}表示引文尚未落实。")
        self.tool("audit-scan", code=0)
        self.assertEqual(self.ledger(), [])
        self.tool("audit-check", "--final", code=0)

    def test_blockquote_with_two_markers(self):
        self.chapter("01_a.md", "# 甲", f"> 第一句话在这里。{PENDING}\n>\n> 第二句话在这里。{PENDING}")
        self.tool("audit-scan", code=0)
        self.tool("audit-check", code=0)

    def test_verse_with_note_is_scanned(self):
        self.chapter("01_a.md", "# 甲", "<!--诗-->\n> 春眠不觉晓\n> 处处闻啼鸟[1]", notes=["孟浩然"])
        self.tool("audit-scan", code=0)
        self.assertEqual(len(self.ledger()), 1)

    def test_restored_blockquote_is_not_rescanned(self):
        self.chapter("01_a.md", "# 甲", "> 旧译第一行\n> 旧译第二行[1]", notes=["出处"])
        self.tool("audit-scan", code=0)
        records = self.ledger()
        self.chapter("01_a.md", "# 甲", "> 新译第一行\n> 新译第二行[1]", notes=["出处"])
        records[0].update(status="restored", replacement="新译第一行新译第二行",
                          sources=[{"title": "某书", "level": "web_transcript", "url": "https://example.org"}])
        self.ledger(records)
        self.tool("audit-check", "--final", code=0)
        self.tool("audit-scan", code=0)
        self.assertEqual(len(self.ledger()), 1)

    def test_adding_note_keeps_ledger_in_step(self):
        self.chapter("01_a.md", "# 甲", "第一句。", "第二句[1]。", notes=[f"“一句没有落实的引文”{PENDING}"])
        self.tool("audit-scan", code=0)
        self.assertEqual(self.ledger()[0]["anchor"], "note-1")
        self.script("notes_tool.py", "add", "01", "第一句", "新加的校注。", code=0)
        self.assertEqual((self.ledger()[0]["anchor"], self.ledger()[0]["note"]), ("note-2", "2"))
        self.tool("audit-scan", code=0)
        self.assertEqual(len(self.ledger()), 1)
        self.script("notes_tool.py", "remove", "01", "1", code=0)
        self.assertEqual(self.ledger()[0]["anchor"], "note-1")

    # ---------- 批量改稿 ----------
    def edits(self, *items):
        return self.write("edits.json", json.dumps(items, ensure_ascii=False))

    def test_apply_edits_can_change_subheading_by_anchor(self):
        self.chapter("01_a.md", "# 甲", "## 旧标题", "正文。")
        self.tool("apply-edits", self.edits({"file": "01", "anchor": "b002", "old": "旧标题", "new": "新标题"}), code=0)
        self.assertIn("## 新标题", self.read("zh/01_a.md"))

    def test_apply_edits_anchor_stops_before_notes(self):
        self.chapter("01_a.md", "# 甲", "正文。[1]", notes=["只在注里。"])
        self.tool("apply-edits", self.edits({"file": "01", "anchor": "b002", "old": "只在注里", "new": "改"}), code=1)

    def test_apply_edits_rejects_missing_fields(self):
        self.chapter("01_a.md", "# 甲", "正文。")
        out = self.tool("apply-edits", self.edits({"file": "01", "old": "正文"}), code=1)
        self.assertNotIn("Traceback", out)
        self.assertIn("正文。", self.read("zh/01_a.md"))

    # ---------- 润色 ----------
    def test_polish_log_keeps_other_chapters_and_rounds(self):
        self.chapter("01_a.md", "# 甲", "一段旧文字。")
        self.chapter("02_b.md", "# 乙", "二段旧文字。")
        self.tool("polish-start", code=0)
        self.chapter("01_a.md", "# 甲", "一段新文字。")
        self.chapter("02_b.md", "# 乙", "二段新文字。")
        self.tool("polish-check", "--chapter", "01", code=0)
        self.tool("polish-check", "--chapter", "02", code=0)
        log = json.loads(self.read("polish/polish-log.json"))
        self.assertEqual({e["file"] for e in log["edits"]}, {"01_a.md", "02_b.md"})
        self.tool("polish-start", "--new-round", code=0)
        self.tool("polish-check", code=0)
        logs = "".join(p.read_text(encoding="utf-8") for p in (self.root / "polish").glob("polish-log*.json"))
        self.assertIn("一段新文字", logs)

    def test_polish_check_reports_deleted_chapter(self):
        self.chapter("01_a.md", "# 甲", "一。")
        self.chapter("02_b.md", "# 乙", "二。")
        self.tool("polish-start", code=0)
        (self.root / "zh/02_b.md").unlink()
        self.assertIn("02_b.md", self.tool("polish-check", code=1))

    def patch(self, body, key="b002"):
        path = self.write("polish/p.md", f"<!--{key}-->\n{body}\n")
        return self.script("polish_tool.py", "apply", "01", path)

    def test_polish_apply_keeps_structural_marks(self):
        self.chapter("01_a.md", "# 甲", "金九<!--原文：김구-->说了旧话。")
        self.tool("polish-start", code=0)
        self.patch("金九<!--原文：김구-->说了新话。")
        self.assertIn("金九<!--原文：김구-->说了新话", self.read("zh/01_a.md"))
        out = self.patch("金九说了更新的话。")
        self.assertIn("退回 b002", out)
        self.assertIn("<!--原文：김구-->", self.read("zh/01_a.md"))

    def test_polish_apply_protects_verse(self):
        self.chapter("01_a.md", "# 甲", "<!--诗-->\n> 春眠不觉晓\n> 处处闻啼鸟")
        self.tool("polish-start", code=0)
        self.assertIn("退回 b002", self.patch("<!--诗-->\n> 春天睡不醒\n> 处处闻啼鸟"))

    def test_polish_apply_keeps_notes_added_after_baseline(self):
        self.chapter("01_a.md", "# 甲", "他说了旧话。")
        self.tool("polish-start", code=0)
        self.script("notes_tool.py", "add", "01", "旧话", "校注。", code=0)
        self.assertIn("退回 b002", self.patch("他说了新话。"))
        self.patch("他说了新话[1]。")
        self.assertIn("他说了新话[1]。", self.read("zh/01_a.md"))

    def test_polish_apply_without_any_anchor_fails(self):
        self.chapter("01_a.md", "# 甲", "旧。")
        self.tool("polish-start", code=0)
        path = self.write("polish/p.md", "忘了写段号\n")
        self.script("polish_tool.py", "apply", "01", path, code=1)

    def test_pairs_leaves_source_notes_out(self):
        self.source("01_a.md", "# A", "Last.[1]", notes=["SECRETNOTE"])
        self.chapter("01_a.md", "# 甲", "末段。[1]", notes=["注"])
        self.assertNotIn("SECRETNOTE", self.script("polish_tool.py", "pairs", "01", code=0))

    # ---------- 改动对照 ----------
    def diff(self, *args, code=0):
        self.script("diff_review.py", None, "--base", "baseline", *args, code=code)
        return self.read("build/改动对照.html").split("</style>")[1]

    def test_diff_shows_deleted_paragraph(self):
        self.chapter("01_a.md", "# 甲", "留下的。", "会被删掉的。")
        self.tool("polish-start", code=0)
        self.chapter("01_a.md", "# 甲", "留下的。")
        self.assertIn("会被删掉的", self.diff())

    def test_diff_works_without_anchors(self):
        self.write("zh/01_a.md", "# 甲\n\n旧的一段。\n")
        self.tool("polish-start", code=0)
        self.write("zh/01_a.md", "# 甲\n\n新的一段。\n")
        self.assertNotIn("没有改动", self.diff())

    def test_diff_ignores_pure_renumbering(self):
        self.chapter("01_a.md", "# 甲", "第一句。", "第二句[1]。", notes=["老注释。"])
        self.tool("polish-start", code=0)
        self.script("notes_tool.py", "add", "01", "第一句", "新校注。", code=0)
        page = self.diff()
        self.assertIn("新校注", page)
        self.assertNotIn("第二句", page)
        self.assertNotIn("老注释", page)

    def test_diff_shows_changed_cross_reference(self):
        self.chapter("01_a.md", "# 甲", "一[1]二[2]三[3]。", notes=["出处甲。", "出处乙。", "见注1。"])
        self.tool("polish-start", code=0)
        self.chapter("01_a.md", "# 甲", "一[1]二[2]三[3]。", notes=["出处甲。", "出处乙。", "见注2。"])
        self.assertIn("1 条注释", self.diff())

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root.parent), "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                       check=True, capture_output=True)

    def test_git_revision_in_subfolder_and_bad_revision(self):
        self.source("01_a.md", "# A", "Old one.", "Kept.")
        self.chapter("01_a.md", "# 甲", "旧的一段。", "没动的一段。")
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "x")
        self.chapter("01_a.md", "# 甲", "新的一段。", "没动的一段。")
        self.script("diff_review.py", None, code=0)
        page = self.read("build/改动对照.html")
        self.assertIn("<del>旧</del>", page)
        self.assertNotIn("没动的一段", page)
        self.script("diff_review.py", None, "--rev", "no-such-rev", code=1)
        out = self.script("independent_review.py", "make", "--mode", "recheck", "--rev", "no-such-rev", code=1)
        self.assertIn("no-such-rev", out)

    # ---------- 独立复核 ----------
    def test_review_refuses_adopted_row_without_fix(self):
        self.source("01_a.md", "# A", "Text.")
        self.chapter("01_a.md", "# 甲", "这句可能漏译了。")
        folder = self.root / "audit/review/errors"
        folder.mkdir(parents=True)
        columns = ["编号", "文件", "段", "类型", "原文", "现译", "建议", "理由", "出现次数", "采纳", "改为", "处理理由"]
        with open(folder / "核实表.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, columns)
            w.writeheader()
            w.writerow(dict(zip(columns, ["01-1", "01_a.md", "b002", "漏译", "", "这句可能漏译了", "", "少一句", "1", "是", "", ""])))
        self.script("independent_review.py", "apply", "--mode", "errors", code=1)
        self.assertIn("这句可能漏译了", self.read("zh/01_a.md"))

    def test_review_warns_when_unpolished_in_every_mode(self):
        self.source("01_a.md", "# A", "Text.")
        self.chapter("01_a.md", "# 甲", "正文。")
        self.assertIn("没有润色记录", self.script("independent_review.py", "make", "--mode", "errors", code=0))

    # ---------- 导出 ----------
    def test_reading_export_matches_reading_pdf(self):
        self.project(build={"reading_exclude": ["暂译表"]})
        self.chapter("00_note.md", "# 译者说明", "底本是某版。")
        self.chapter("01_a.md", "# 甲", "正文<!--待核：年份疑误-->在此。")
        self.chapter("02_t.md", "# 暂译表", "名单。")
        out = self.root / "out.md"
        self.script("md_export.py", None, out, "--reading", code=0)
        text = out.read_text(encoding="utf-8")
        self.assertIn("正文在此", text)
        for gone in ("底本是某版", "名单", "<!--"):
            self.assertNotIn(gone, text)

    def test_export_reports_right_context(self):
        self.chapter("01_a.md", "# 甲", "很长的注释放在前面<!--待核：一二三四五六七八九十一二三四五六七八九十-->然后甲乙,丙丁出错。")
        out = self.script("md_export.py", None, self.root / "out.md")
        self.assertIn("甲乙,丙丁", out)

    # ---------- EPUB ----------
    def test_epub_note_refs_and_encoded_names(self):
        page = ('<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>T</title></head><body>'
                '<h1>One</h1><p>First<a epub:type="noteref" href="#n1"><sup>1</sup></a> then<a href="#n2"><sup>2</sup></a>'
                ' last<sup><a href="#n3">3</a></sup>.</p></body></html>')
        opf = ('<package xmlns="http://www.idpf.org/2007/opf"><manifest><item id="a" href="my%20page.xhtml" media-type="application/xhtml+xml"/>'
               '</manifest><spine><itemref idref="a"/></spine></package>')
        box = '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OPS/c.opf"/></rootfiles></container>'
        epub = self.root / "b.epub"
        with zipfile.ZipFile(epub, "w") as z:
            z.writestr("META-INF/container.xml", box)
            z.writestr("OPS/c.opf", opf)
            z.writestr("OPS/my page.xhtml", page)
        out = self.root / "book.md"
        code, log = run("epub2md.py", "convert", epub, out)
        self.assertEqual(code, 0, log)
        self.assertIn("First[1] then[2] last[3].", out.read_text(encoding="utf-8"))

    # ---------- 文档和脚本一致 ----------
    def test_docs_match_corpus_limits(self):
        doc = (ROOT / "references/citation-audit.md").read_text(encoding="utf-8")
        self.assertNotIn("3 个线程", doc)
        self.assertNotIn("别超过 6", doc)

    def test_ignored_folders(self):
        ignored = self.read(".gitignore").split()
        for name in ("_corpus/", "source/web_cache/", "glossary/.web/"):
            self.assertIn(name, ignored)


if __name__ == "__main__":
    unittest.main()
