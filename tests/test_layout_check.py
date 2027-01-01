"""Run with python -m unittest discover -s tests -p test_layout_check.py -v."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/layout_check.py"
BODY = "一段普通正文供测量版心使用" * 2 + "正文结束"  # 30 × 10.5 pt
SHORT = "潮水已经退去。"
LONG = ["晨" * 28, "暮" * 28, "星" * 28, "夜色渐深。"]


class LayoutCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pdf = Path(tmp.name) / "sample.pdf"
        self.doc = pymupdf.open()
        self.addCleanup(self.doc.close)
        self.doc.new_page()
        self.page = self.doc.new_page()
        self.html = []
        self.lang = "zh-Hans"
        self.y = 100

    def line(self, text, x=60, size=10.5):
        font = "cour" if text.isascii() else "china-s"
        self.page.insert_text((x, self.y), text, fontsize=size, fontname=font)
        self.y += 20

    def body(self, count=6):
        text = BODY if self.lang == "zh-Hans" else "The river flows east past the old railway bridges."
        self.html.append(f"<p>{text * count}</p>")
        for _ in range(count):
            self.line(text)

    def quote(self, lines, x=81, size=9.75, markup=None):
        self.html.append('<blockquote class="quote-lines"><p>' +
                         (markup or "".join(lines)) + '</p></blockquote>')
        for i, line in enumerate(lines):
            if self.y > 690:
                self.page = self.doc.new_page()
                self.y = 100
            self.line(line, x[i] if isinstance(x, list) else x,
                      size[i] if isinstance(size, list) else size)

    def check(self, code=0, *labels, html=True, explicit=False, back=True):
        if back:
            self.doc.new_page()
        self.doc.save(self.pdf)
        args = [sys.executable, str(SCRIPT), str(self.pdf)]
        if html:
            path = self.pdf.with_name("other.html") if explicit else self.pdf.with_suffix(".html")
            path.write_text(f'<!doctype html><html lang="{self.lang}"><meta charset="utf-8">'
                            '<body class="chapter-body">' + "".join(self.html) + '</body></html>', encoding="utf-8")
            if explicit:
                args.append(str(path))
        run = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(run.stderr, "")
        self.assertEqual(run.returncode, code, run.stdout)
        for label in labels or ["没有查出问题"]:
            self.assertIn(label, run.stdout)
        if any("引文字号没有区别" in label for label in labels) and "引文左右不对称" not in labels:
            self.assertNotIn("引文左右不对称", run.stdout)
        if code or "无法判断" in labels:
            self.assertNotIn("没有查出问题", run.stdout)
        return run.stdout

    def test_short_size(self):
        self.body()
        self.quote([SHORT], size=10.5)
        self.check(1, "引文字号没有区别", "第 2 页", SHORT)

    def test_short_correct_size_unknown_width(self):
        self.body()
        self.quote([SHORT])
        self.check(0, "无法判断", "缩进", explicit=True)

    def test_short_multiline_bad_indent(self):
        self.body()
        self.quote(LONG[:2] + ["结束"], x=100)
        self.check(1, "引文左右不对称", "第 2 页")

    def test_left_25(self):
        self.body()
        self.line("向左越界", 35)
        self.check(1, "超出版心", "第 2 页", "左", "25 磅")

    def test_cover_and_header(self):
        self.body()
        self.doc[0].insert_text((20, 120), "Cover page")
        self.page.insert_text((20, 40), "Header")
        self.page.insert_text((20, 810), "Footer")
        self.check()

    def test_one_page(self):
        self.doc.delete_page(0)
        self.page = self.doc[0]
        self.body()
        self.line("左侧", 35)
        self.check(1, "第 1 页", "左侧多出 25 磅", back=False)

    def test_bottom_heading(self):
        self.body()
        self.line("末尾的标题", size=16)
        self.check(1, "标题在页底")

    def test_right_25(self):
        self.body()
        self.line(BODY, 85)
        self.check(1, "超出版心", "右", "25 磅")

    def test_within_tolerance(self):
        self.body()
        self.line(BODY, 51)
        self.line(BODY, 69)
        self.check()

    def test_local_indent_in_one_paragraph(self):
        self.body()
        self.quote(LONG, x=[81, 97, 81, 81])
        self.check(1, "引文左右不对称 1 处", "暮暮")

    def test_local_size_in_one_paragraph(self):
        self.body()
        self.quote([LONG[0], "暮" * 26, *LONG[2:]], size=[9.75, 10.5, 9.75, 9.75])
        self.check(1, "引文字号没有区别 1 处", "暮暮")

    def test_minority_paragraph(self):
        self.body(12)
        self.quote(LONG)
        self.quote(["雨" * 28, "风" * 28, "云" * 28, "晴"])
        self.quote(["雪" * 26, "霜" * 26, "雾" * 26, "冰"], 99, 10.5)
        self.check(1, "引文左右不对称", "引文字号没有区别", "雪雪")

    def test_late_paragraph_and_quote_dominated_book(self):
        self.body()
        self.quote([chr(0x5000 + i) * 28 for i in range(152)])
        self.quote([SHORT], size=10.5)
        result = self.check(1, "引文字号没有区别", SHORT)
        self.assertNotIn("超出版心", result)

    def test_after_150_full_lines(self):
        for _ in range(6):
            self.body(28)
            self.page = self.doc.new_page()
            self.y = 100
        self.quote([chr(0x5000 + i) * 28 for i in range(152)])
        self.quote(["后" * 26, "段" * 26, "异" * 26, "常规结尾"], size=10.5)
        self.check(1, "引文字号没有区别", "后后")

    def test_only_quote(self):
        self.quote(LONG)
        self.check(0, "无法判断", "正文")

    def test_tied_body_sizes(self):
        for size in (10.5, 9.75):
            self.line(BODY, size=size)
            self.line(BODY, size=size)
        self.quote([SHORT], size=10.5)
        self.check(0, "无法判断", "正文")

    def test_missing_html_still_checks_overflow(self):
        self.body()
        self.line("遗漏", 35)
        self.check(1, "超出版心", "25 磅", "无法判断", html=False)

    def test_normal_short_multiline(self):
        self.body()
        self.quote(LONG[:2] + [SHORT])
        self.check(0, "没有查出问题", "引文", "3 行")

    def test_ragged_english(self):
        self.lang = "en"
        self.body()
        self.quote(["They stepped on the last ferry towards",
                    "Williamstown and watched the river."])
        self.check(0, "无法判断", "缩进")

    def test_two_short_fragments(self):
        self.body()
        self.quote(["风起", "云涌"])
        self.check(0, "无法判断", "缩进")

    def test_hyperlink(self):
        self.body()
        self.quote(["本节资料请查阅", "网页"], markup='本节资料请查阅<a href="https://example.org">网页</a>')
        self.check(0, "无法判断", "缩进")

    def test_first_line_indent(self):
        self.body()
        self.quote(["风" * 26, "雨" * 28, "短尾"], x=[100.5, 81, 81])
        self.check()

    def test_79_and_80_characters(self):
        self.body()
        self.quote(["春" * 26, "夏" * 26, "秋" * 26, "冬"], size=10.5)
        self.quote(["南" * 26, "北" * 26, "西" * 26, "东风"], size=10.5)
        self.check(1, "引文字号没有区别 8 处", "春春", "南南")

    def test_multi_paragraph_block(self):
        self.body()
        self.quote(LONG)
        self.quote([SHORT], size=10.5)
        self.html = ["".join(self.html).replace('</blockquote><blockquote class="quote-lines">',
                                                 '<div class="quote-gap"></div>')]
        self.check(1, "引文字号没有区别 1 处", SHORT)

    def test_left_even_when_right_uncertain(self):
        for i in range(6):
            self.line(BODY[:-i-1])
        self.line("向左越界", 35)
        self.check(1, "左侧多出 25 磅", "无法判断")

    def test_centered_verse(self):
        self.body()
        self.line(SHORT, 217.5 - len(SHORT) * 10.5 / 2)
        self.html.append(f'<blockquote class="verse"><p><span class="verse-line">{SHORT}</span></p></blockquote>')
        self.check()

    def test_ambiguous(self):
        self.body()
        self.line(SHORT)
        self.quote([SHORT])
        self.check(0, "无法判断", "多处")

    def test_unmatched(self):
        self.body()
        self.quote(["同一开头不代表能够匹配到整个引文段落"], size=10.5,
                   markup="同一开头不代表能够匹配到整个引文原句")
        self.check(0, "无法判断", "未匹配")

    def test_empty_pdf(self):
        self.check(0, "无法判断", "正文")

    def test_one_prose_line(self):
        self.line(BODY)
        self.quote([SHORT], size=10.5)
        self.check(0, "无法判断", "正文")

    def test_no_margin_evidence(self):
        self.line("甲")
        self.line("乙")
        self.line("丙")
        self.check(0, "无法判断", "版心")

    def test_no_html(self):
        self.body()
        self.check(0, "无法判断", "没有同名 HTML", html=False)

    def test_verse_is_separate(self):
        self.body()
        self.line(SHORT, 60)
        self.html.append(f'<blockquote class="verse"><p><span class="verse-line">{SHORT}</span></p></blockquote>')
        self.check(1, "诗行没有居中")

    def test_forced_breaks(self):
        self.body()
        self.quote(["一行", "又一行"], markup="一行<br>又一行")
        self.check(0, "无法判断", "缩进")

    def test_english_short_note(self):
        self.lang = "en-AU"
        self.body()
        self.quote(["Tea & rain."], size=10.5,
                   markup='Tea &amp; <em>rain.</em>\u2060<a class="note-ref" href="#n">[1]</a>')
        self.page.insert_text((151, self.y - 23), "[1]", fontname="cour", fontsize=7)
        self.check(1, "引文字号没有区别", "Tea&rain.")

    def test_cross_page(self):
        self.body()
        self.quote(LONG[:2], markup="".join(LONG[:2] + ["星" * 26, LONG[3]]))
        self.page = self.doc.new_page()
        self.y = 100
        self.line("星" * 26, 81, 10.5)
        self.line(LONG[3], 81, 9.75)
        self.body()
        self.check(1, "引文字号没有区别", "第 3 页")


# Nominal text origins and sizes from assets/themes, including the poster rule
# and padding. Body spans x=60..375. The last line deliberately ends early.
def theme_case(theme, lang, defect):
    def test(self):
        self.lang = lang
        self.body()
        css = (ROOT / "assets" / "themes" / f"{theme}.css").read_text(encoding="utf-8")
        self.html.append(f"<style>{css}</style>")
        inset, size = {"shujuan": (21.45, 9.75), "yuanban": (11.34, 9.4),
                       "haibao": (34.58, 9.6)}[theme]
        if defect == "size":
            size = 10.5
        right = 25.51 if theme == "haibao" else inset
        x = 60 + inset
        first = 2 * size if theme == "shujuan" else 0
        origins = [x + first, x, x, x]
        text = []
        for i, start in enumerate(origins[:-1]):
            width = 375 - right - start
            if lang == "en":
                text.append(("River " + "water flows down to the sea " * 3)[:round(width / (size * .6))])
            else:
                text.append("春夏秋"[i] * round(width / size))
        if defect == "indent":
            origins[1] += -16 if theme == "haibao" else 16
        self.quote(text + ["End." if lang == "en" else "旅程结束。"], origins, size)
        if defect == "normal":
            self.check(0, "没有查出问题", "引文：")
        elif defect == "size":
            self.check(1, "引文字号没有区别")
        else:
            self.check(1, "引文左右不对称")
    return test


for theme in ("shujuan", "yuanban", "haibao"):
    for lang in ("zh-Hans", "en"):
        for defect in ("normal", "size", "indent"):
            setattr(LayoutCheck, f"test_{theme}_{lang.replace('-', '_')}_{defect}", theme_case(theme, lang, defect))
