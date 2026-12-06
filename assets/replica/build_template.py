#!/usr/bin/env python3
"""复刻原版式排版：生成完整版、阅读版（和加附录的阅读版）HTML，之后用 render.mjs 出 PDF。（模板）

用法（复制到项目的 layout/build.py，改完下面的“项目配置”区，在项目根目录跑）：
    python layout/build.py [--root .] [--out layout/out] [--editions full,reading,appendix]
                           [--skip-images] [--skip-fonts]
    node layout/render.mjs layout/out/book_reading.html "build/<书名>_阅读版.pdf" build/layout_report_reading.json
    node layout/render.mjs layout/out/book_full.html "build/<书名>.pdf" build/layout_report_full.json

- --root：项目根目录（有 zh/、source/images/、cover/ 的那个），默认当前目录。配置里的相对路径都以它为准。
- --out：输出目录，默认 <root>/layout/out。生成 book_<版本>.html、fonts.css、fonts/*.woff2、img/*。
  页面引用的 style.css、engine.js 是本脚本所在目录里的那两份（按相对路径引用）。
- 三种版本：full（完整版，注释集中排在书后的注释页）、reading（阅读版，只保留读者注，排在页底）、
  appendix（阅读版 + 附录页，目录加附录一行）。

做法：一页对一页复刻原书。每页的图片按原书位置绝对定位（FIGS），文字框（FRAMES）是每页预先量好的矩形，
各条文字流（正文 main、边栏 box1、box2……）按 frameOrder 依次灌进框里，由 engine.js 在浏览器里排：
跨框、跨页在行首断开，按组试行距，章末两栏平衡，页底脚注。数据格式见 engine.js 文件头。

通用逻辑（不用改）：
- 读译稿 zh/NN_*.md：锚点 <!--bNNN p.N-->（每个锚点一块）、“## 注释与引用”下的注释、
  <!--读者--> / <!--读者：阅读版说法--> 读者注、【原文待核】（完整版标红，阅读版删掉）、
  ![图注](images/pNN_imgK.ext) 图片行（只取图注，图片由 FIGS 放）、<!--box-->…<!--/box--> 边栏、
  <!--maptext-->…<!--/maptext--> 跳过（地图上的文字已经汉化进地图图片）。
  # 章标题、### 边栏标题、#### 小标题、**整段加粗** 署名、> 引文、- 列表项；章标题后第一段首字下沉。
- 注号全书连续编号（同原书）：按章、按注号在正文里首次出现的顺序；阅读版只数读者注。
- 间隔号“·”两边加 U+2060（不断行的零宽字符），免得人名在“·”处断行；U+2060 收进字体子集。
- 字体子集：只收全书用到的字（fontTools），排除部首码位 2E80–2FDF：字体里“一”“马”等字和部首共用字形，
  子集里留着部首码位，Chrome 打印时可能把这些字写成部首码位，PDF 看着正常，复制、搜索却对不上。
  可变字体（有 fvar 表）声明 100–900 字重。
- 图片按印出尺寸转成约 300 dpi 的 JPEG（IMAGE_DPI 可单独调高，比如地图），PDF 体积因此可控。

依赖：Python 3、Pillow、fontTools、brotli（woff2）。
"""
import argparse
import html
import json
import os
import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# ════════════════════════════════════════════════════════════════════════════════
# ██ 项目配置：每本书改这一区 ██
# 下面的值是小册子《巴勒斯坦：抵抗、革命与争取自由的斗争》（32 页，双栏，照片、边栏、页底脚注）的，留作示例。
# 坐标一律 mm，原点在页面左上角。量法见 README.md：扫描页四周有白边，先减去白边再按 dpi 换算。
# ════════════════════════════════════════════════════════════════════════════════
TITLE = "巴勒斯坦：抵抗、革命与争取自由的斗争"   # HTML <title>
RUNNING_HEAD = "巴勒斯坦"                         # 书眉文字（偶数页“页码 书眉”在左，奇数页“书眉 页码”在右）
RH_PAGES = range(3, 31)                           # 有书眉的页
BODY_PAGES = range(3, 31)                         # 正文页（原书第 N 页 = 中文版第 N 页）；第 1 页封面，第 2 页目录

# 开本与版心。开本以满版封面的印刷区为准：400 dpi 扫描下封面印刷区 2287×3125 像素 → 145.2×198.4 mm。
W, H = 145.2, 198.4
X0, X1 = 9.9, 135.2                  # 版心左右边
GAP = 7.6                            # 栏间距
CW = (X1 - X0 - GAP) / 2             # 栏宽 58.85
LX, RX = X0, X0 + CW + GAP           # 左栏、右栏左边
RULE_X = X0 + CW + GAP / 2           # 栏间竖线
TOP, BOTTOM = 16.7, 192.4            # 文字区上下边界
GAPV = 3.6                           # 图片下沿到文字的距离

BODY_PT = 9.2                        # 正文字号（pt），写进页面的 --body-pt 并传给 engine.js
LH_MIN, LH_MAX = 1.66, 1.82          # 行距范围：中文比英文短 15–20%，靠放宽行距撑满原页；范围别太宽

# 字体：族名 → (字体文件, ttc 序号)。族名要和 style.css 里用的一致。路径可以是绝对路径，或相对项目根目录。
FONTS = {
    "BodySerif": ("C:/Windows/Fonts/NotoSerifSC-VF.ttf", 0),   # 正文宋体（思源宋体可变字体）
    "Round": ("fonts/ChillRoundM.ttf", 0),                    # 标题圆体（寒蝉半圆体，开源，项目 fonts/ 里，不入 git）
    "Sans": ("C:/Windows/Fonts/msyh.ttc", 0),                  # 边栏、图注：微软雅黑
    "SansBold": ("C:/Windows/Fonts/msyhbd.ttc", 0),            # 微软雅黑粗体
    "Kai": ("C:/Windows/Fonts/simkai.ttf", 0),                 # 引文楷体
}

CHAPTER_GLOB = "[0-9][0-9]_*.md"     # 译稿文件（zh/ 下），文件名前两位是章号

# 章从哪个框开始（章标题块的 start）。原书新章接在上一章后面的也要写：按原书位置写，前文没排到就跳过去。
CH_START = {"01": "p3.L", "02": "p4.L", "03": "p6.R", "04": "p8.L", "05": "p13.L", "06": "p17.R",
            "07": "p18.L", "08": "p21.L", "09": "p24.L", "10": "p26.L", "11": "p27.L"}
# 这些章在原书里从框顶开新章（前一章溢出到这里就报错）；07、08、11 原书接在前一章后面，不要求框顶。
TOP_START = {"01", "02", "03", "04", "05", "06", "09", "10"}
# 行距分组：每组从一个“框顶开新章”的章开始，组内各章接排；engine.js 给每组试出能排满本组页面的最大行距。
GROUPS = [["01"], ["02"], ["03"], ["04"], ["05"], ["06", "07", "08"], ["09"], ["10", "11"]]
# 指定换页：块 id（章号-b锚点号）→ 页码。按组调行距以后一般用不上。例 {"11-b030": 30}
BREAKS = {}
# 页底脚注只排在一栏下面的页（另一栏是边栏或照片）：页码 → "L" / "R"；不写的页脚注通栏。
NOTES_COL = {4: "L", 8: "R"}
# 各章的边栏进哪条文字流：章号 → 流名（一章有几个边栏时写列表，按出现顺序取）。
BOX_FLOWS = {"02": "box1", "05": "box2"}
# 边栏里以这些字开头的段落是文末附记（加 class="endnote"，绿字、上面一条线）。
BOX_ENDNOTE_PREFIX = ("写于",)
# 图注里摄影署名的分隔符（之后的部分用浅色小字）；没有就设为 None。
CREDIT_SEP = "　摄影："
# panel 式图注分段：图片名 → 正则（在匹配处分段）。
CAPTION_SPLIT = {"p11_img1": r"(?<=。)(?=这道)"}

# 图片：页码 → [(文件, x, y, w, h, 图注方式)]。文件在 IMAGE_DIR；译稿里图注按“文件名去扩展名、去 _zh 后缀”对应。
# 图注方式：strip 左下黑条；stripfull 通栏黑条；panel 图片右侧色块（宽到版心右边）；below 图下黑字；
# contain 不裁切（抠图、地图）；bleed 出血；None 无图注、填满裁切。
IMAGE_DIR = "source/images"
FIGS = {
    3: [("p03_img1.jpg", X0, TOP, 125.3, 79.0, "strip")],
    4: [("p04_img1.jpg", X0, TOP, 125.3, 59.0, "strip")],
    5: [("p05_img1.jpg", X0, TOP, 125.3, 44.0, "strip")],
    6: [("p06_img1.jpg", X0, 104.1, CW, 87.1, None)],
    7: [("p07_img1.jpg", 81.9, TOP, 47.8, 66.4, "contain")],
    8: [("p08_img1.jpg", 10.6, 155.7, 55.7, 35.4, "contain")],
    9: [("p09_img1_zh.png", 10.0, 4.6, 124.6, 188.7, "contain")],
    10: [("p10_img1.jpg", X0, TOP, CW, 64.8, "stripfull")],
    11: [("p11_img1.jpg", X0, TOP, 101.8, 66.9, "panel")],
    12: [("p12_img1.jpg", X0, TOP, 125.3, 97.7, None)],
    13: [("p13_img1.jpg", RX, 148.8, CW, 42.7, None)],
    14: [("p14_img1.jpg", 54.5, 21.0, 76.6, 50.3, "strip")],
    15: [("p15_img1.jpg", 54.5, 21.0, 36.0, 36.2, "below")],
    16: [("p16_img1.jpg", X0, TOP, 125.3, 77.2, "strip")],
    19: [("p19_img1.jpg", X0, TOP, 125.3, 67.4, "contain")],
    20: [("p20_img1.jpg", 15.5, 115.6, 50.9, 75.8, "contain")],
    22: [("p22_img1.jpg", X0, TOP, 125.3, 77.0, "strip")],
    25: [("p25_img1.jpg", X0, TOP, 125.3, 72.0, "strip")],
    26: [("p26_img1.jpg", X0, TOP, 125.3, 62.7, "stripfull")],
    29: [("p29_img1.jpg", X0, TOP, 125.3, 72.3, "strip")],
    30: [("p30_img1.jpg", -0.6, 99.1, W + 1.2, H - 99.1 + 0.6, "bleed")],
}
IMAGE_DPI = {"p09_img1_zh.png": 360}       # 默认 300；地图字小，调高一点
IMAGE_QUALITY = {"p09_img1_zh.png": 90}    # JPEG 质量，默认 86


def below(page):
    """这一页第一张图下沿 + 间距：图片下面的文字框从这里开始。"""
    _, _, y, _, h, _ = FIGS[page][0]
    return y + h + GAPV


def two_cols(page, ltop=None, rtop=None, lbot=BOTTOM, rbot=BOTTOM):
    """一页左右两栏（正文流 main）。框 id 必须是 p<页>.L / p<页>.R，章末平衡靠这个名字。"""
    ltop = TOP if ltop is None else ltop
    rtop = ltop if rtop is None else rtop
    return {f"p{page}.L": dict(page=page, x=LX, w=CW, top=ltop, bottom=lbot, flow="main"),
            f"p{page}.R": dict(page=page, x=RX, w=CW, top=rtop, bottom=rbot, flow="main")}


def make_frames():
    """文字框：框 id → dict(page, x, w, top, bottom, flow, box?, cls?)。
    flow：这个框属于哪条文字流；同一条流按页码、再按这里的先后顺序使用。
    box=True：边栏框（不给脚注让位，用边栏样式）；cls：额外的 CSS 类（如 big）。"""
    F = {}
    F.update(two_cols(3, below(3)))
    F["p4.L"] = dict(page=4, x=LX, w=CW, top=below(4), bottom=BOTTOM, flow="main")
    F["p4.B"] = dict(page=4, x=RX + 3.0, w=CW - 6.0, top=below(4) + 3.2, bottom=BOTTOM - 3.0, flow="box1", box=True)
    F.update(two_cols(5, below(5)))
    F.update(two_cols(6, lbot=104.1 - GAPV))                       # 左栏下部是照片
    F.update(two_cols(7, TOP, rtop=TOP + 66.4 + GAPV))             # 右栏上部是插图
    F.update(two_cols(8, lbot=155.7 - GAPV))
    F.update(two_cols(10, ltop=TOP + 64.8 + GAPV, rtop=TOP))
    F.update(two_cols(11, below(11)))
    F.update(two_cols(12, below(12)))
    F.update(two_cols(13, rbot=148.8 - GAPV))
    # 第 14–15 页：整版浅绿边栏，三栏
    for pg in (14, 15):
        tops = [21.0, 21.0 + 50.3 + 3.4, 21.0 + 50.3 + 3.4] if pg == 14 else [21.0, 21.0 + 36.2 + 8.0, 21.0]
        for i, (x, t) in enumerate(zip([13.9, 54.5, 95.1], tops), 1):
            F[f"p{pg}.c{i}"] = dict(page=pg, x=x, w=36.0, top=t, bottom=BOTTOM - 4.0, flow="box2", box=True, cls="big")
    F.update(two_cols(16, below(16)))
    F.update(two_cols(17))
    F.update(two_cols(18))
    F.update(two_cols(19, below(19)))
    F.update(two_cols(20, lbot=115.6 - GAPV))
    F.update(two_cols(21))
    F.update(two_cols(22, below(22)))
    F.update(two_cols(23))
    F.update(two_cols(24))
    F.update(two_cols(25, below(25)))
    F.update(two_cols(26, below(26)))
    F.update(two_cols(27))
    F.update(two_cols(28))
    F.update(two_cols(29, below(29)))
    F.update(two_cols(30, lbot=99.1 - 2.4, rbot=99.1 - 2.4))       # 下半页是出血照片
    return F


# 栏间竖线：默认在有左右两栏的页上画一条（从两栏较高的框顶到较低的框底，遇到横跨栏间的图片就从图下开始）。
# 这里写的页按给的画：页码 → [(x, top, bottom), …]；空列表表示这一页不画。
RULES = {
    4: [],                                                        # 右栏是边栏，不画
    14: [(52.2, 21.0, BOTTOM - 4.0), (92.8, 21.0 + 50.3 + 3.4, BOTTOM - 4.0)],
    15: [(52.2, 21.0, BOTTOM - 4.0), (92.8, 21.0, BOTTOM - 4.0)],
}
# 边栏底色块：页码 → [(x, y, w, h), …]
BOX_BG = {
    4: [(RX, below(4), CW, BOTTOM - below(4))],
    14: [(X0, TOP, X1 - X0, BOTTOM - TOP)],
    15: [(X0, TOP, X1 - X0, BOTTOM - TOP)],
}

# 目录页（第 2 页）：标题取各章译稿的一级标题，页码默认取 CH_START 的页；要改就写 TOC_PAGES。
TOC_HEADING = "目录"
TOC_PAGES = {}                                     # 例 {"03": 6}
APPENDIX_TOC = [("附录　团结：我们是谁？", 31)]     # appendix 版目录多出的行
# 目录页下方的署名（用户要求：附英文人名，同一人只在第一次出现时附；附英文书名）
CREDITS_HTML = (
    '<div class="bt">《巴勒斯坦：抵抗、革命与争取自由的斗争》</div>'
    '<div class="en"><i>Palestine: Resistance, Revolution and the Struggle for Freedom</i></div>'
    '<div>主编：<span class="nw">安妮·亚历山大（Anne Alexander）</span></div>'
    '<div>作者：安妮·亚历山大、<span class="nw">菲尔·马弗利特（Phil Marfleet）</span>、'
    '<span class="nw">约翰·罗斯（John Rose）</span>、<span class="nw">汤姆·希基（Tom Hickey）</span></div>'
    '<div>供稿：<span class="nw">穆斯塔法·奥马尔（Mostafa Omar）</span>、<span class="nw">诺加·索弗（Noga Sofer）</span>、'
    '<span class="nw">侯萨姆·哈马拉维（Hossam el-Hamalawy）</span></div>'
    '<div>英国社会主义工人党（Socialist Workers Party）2014年10月出版，2018年修订</div>'
    '<div>本版由“团结”（Solidarity，澳大利亚）重印</div>'
    '<div>www.solidarity.net.au</div>')

# 封面、封底：HTML 片段（<section class="page" …>），没有就用 COVER_FALLBACK_IMG 整页放图 / 空白页。
# 片段里的相对路径按输出目录算（img/cover_bg.jpg 即 out/img/cover_bg.jpg）。
COVER_HTML = "cover/cover.html"
BACK_HTML = "cover/back.html"
COVER_FALLBACK_IMG = "cover/src/cover_full.png"
# 正文之后、封底之前的页：版本 → [HTML 片段路径或 None（None = 空白页，凑页数让封底落在偶数页）]
EXTRA_PAGES = {
    "full": ["layout/page31_full.html"],          # 关于中文版
    "reading": [None],
    "appendix": ["layout/page31_appendix.html"],  # 原书第 31 页的译文，照原页排
}
EN_PAGES = (31, 32)     # 完整版书后注释页的页码（排不下 render 会报 endnotes 溢出，再加页）
EN_HEADING = "注释"
# 封面底图等：(源文件, 输出名, 印出宽度 mm) → out/img/，按 300 dpi 转 JPEG
COVER_IMAGES = [("cover/src/cover_bg_clean.png", "cover_bg.jpg", W)]
# 附加页用的图：(源文件, 输出名, 最长边像素)；输出名 .png 就存 PNG
EXTRA_IMAGES = [
    ("source/images/p31_img1.jpg", "p31_img1.jpg", 900),
    ("source/images/p31_img8.jpg", "p31_img8.jpg", 900),
] + [(f"source/images/p31_icon_{n}.png", f"p31_icon_{n}.png", 200) for n in ("web", "fb", "ig", "mail", "tw", "pod")]

# ════════════════════════════════════════════════════════════════════════════════
# 以下是通用逻辑，一般不用改
# ════════════════════════════════════════════════════════════════════════════════
LAY = Path(__file__).resolve().parent      # style.css、engine.js 所在目录
ROOT = Path.cwd()
OUT = ROOT / "layout" / "out"
FRAMES = make_frames()


def rel(p):
    """输出目录到 p 的相对 URL（不同盘符时用 file:// 绝对地址）。"""
    try:
        return Path(os.path.relpath(p, OUT)).as_posix()
    except ValueError:
        return Path(p).resolve().as_uri()


def project_path(p):
    p = Path(p)
    return p if p.is_absolute() else ROOT / p


def finish_frames():
    for k, v in FRAMES.items():
        v["reservable"] = not v.get("box")
        col = NOTES_COL.get(v["page"])
        if col and not k.endswith("." + col):
            v["reservable"] = False
    order = {}
    for fid, f in sorted(FRAMES.items(), key=lambda kv: kv[1]["page"]):     # 稳定排序：同页保持定义顺序
        order.setdefault(f.get("flow", "main"), []).append(fid)
    return order


# ---------------------------------------------------------------- 读译稿
ANCHOR = re.compile(r"^<!--b(\d+) p\.(\d+)-->\s*$", re.M)
NOTES_HEAD = re.compile(r"^##\s+注释与引用\s*$", re.M)
WJ = "\u2060"     # 不断行的零宽字符（WORD JOINER）


def chapters():
    for p in sorted((ROOT / "zh").glob(CHAPTER_GLOB)):
        yield p.name[:2], p.read_text(encoding="utf-8")


def chapter_titles():
    out = {}
    for ch, text in chapters():
        m = re.search(r"^# (.+)$", text, re.M)
        out[ch] = re.sub(r"<!--.*?-->", "", m.group(1)).strip() if m else ch
    return out


def parse(text):
    m = NOTES_HEAD.search(text)
    body, notes_txt = (text[:m.start()], text[m.end():]) if m else (text, "")
    marks = list(ANCHOR.finditer(body))
    blocks = []
    for i, a in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
        blocks.append((a.group(1), int(a.group(2)), body[a.end():end].strip()))
    notes = {}
    for line in notes_txt.strip().split("\n"):
        mm = re.match(r"^(\d+)\.\s+(.*)$", line)
        if mm:
            notes[int(mm.group(1))] = mm.group(2)
    return blocks, notes


def emphasis(s):
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    return re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)


def inline(s, edition, refmap, ch):
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = emphasis(html.escape(s, quote=False))
    s = s.replace("·", WJ + "·" + WJ)   # 间隔号两边不断行

    def ref(m):
        g = refmap.get((ch, int(m.group(1))))
        return f'<sup class="fn" data-n="{g}">{g}</sup>' if g else ""
    s = re.sub(r"\[(\d+)\]", ref, s)
    if edition == "full":
        s = s.replace("【原文待核】", '<span class="pending">【原文待核】</span>')
    else:
        s = s.replace("【原文待核】", "")
    return s.strip()


def note_html(raw, edition):
    """注释 HTML；阅读版只要读者注（<!--读者--> 或 <!--读者：阅读版说法-->），别的返回 None。"""
    reader = re.search(r"<!--读者(?:：(.*?))?-->", raw, re.S)
    if edition == "reading":
        if not reader:
            return None
        if reader.group(1):
            raw = reader.group(1)
    raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S).strip()
    s = emphasis(html.escape(raw, quote=False))
    s = re.sub(r"(https?://\S+|www\.\S+|[a-z0-9.-]+\.(?:org|com|net|au)/\S+)", r'<span class="url">\1</span>', s)
    return s


def build_data(edition):
    chs = list(chapters())
    parsed = {ch: parse(t) for ch, t in chs}
    group_of = {ch: i for i, g in enumerate(GROUPS) for ch in g}
    missing = [ch for ch in parsed if ch not in group_of]
    if missing:
        sys.exit(f"这些章没有分进 GROUPS：{missing}")
    # 全书连续注号（同原书）：按章、按注号在正文里首次出现的顺序
    refmap, notes_out, note_ch, g = {}, {}, {}, 0
    for ch, (blocks, notes) in parsed.items():
        for _, _, txt in blocks:
            for n in re.findall(r"\[(\d+)\]", re.sub(r"<!--.*?-->", "", txt, flags=re.S)):
                n = int(n)
                if (ch, n) in refmap or n not in notes:
                    continue
                h = note_html(notes[n], edition)
                if h is None:
                    continue
                g += 1
                refmap[(ch, n)] = g
                notes_out[str(g)] = h
                note_ch[str(g)] = ch
    flows = {"main": []}
    for f in FRAMES.values():
        flows.setdefault(f.get("flow", "main"), [])
    captions, first_block = {}, {}
    for ch, (blocks, notes) in parsed.items():
        in_box, after_title, prev, in_map = False, False, None, False
        box_names = BOX_FLOWS.get(ch, [])
        box_names = [box_names] if isinstance(box_names, str) else list(box_names)
        box_name = None
        for bid, page, txt in blocks:
            uid = f"{ch}-b{bid}"
            if "<!--maptext-->" in txt:
                in_map = True
            if in_map:
                if "<!--/maptext-->" in txt:
                    in_map = False
                continue
            mimg = re.search(r"!\[(.*?)\]\(images/(p\d+_img\d+)\.\w+\)", txt)
            if mimg:
                captions[mimg.group(2)] = mimg.group(1)
                continue
            if "<!--box-->" in txt:
                in_box = True
                if not box_names:
                    sys.exit(f"{uid}：第 {ch} 章有边栏，但 BOX_FLOWS 没写它进哪条流")
                box_name = box_names.pop(0) if len(box_names) > 1 else box_names[0]
            closing = "<!--/box-->" in txt
            t = re.sub(r"<!--/?box-->", "", txt).strip()
            target = flows[box_name] if in_box else flows["main"]
            cls = []
            if t.startswith("# "):
                htm = f'<h1>{inline(t[2:], edition, refmap, ch)}</h1>'
                after_title, kind = True, "h1"
            elif t.startswith("### "):
                htm = f'<h3>{inline(t[4:], edition, refmap, ch)}</h3>'
                kind = "h3"
            elif t.startswith("#### "):
                htm = f'<h4>{inline(t[5:], edition, refmap, ch)}</h4>'
                kind = "h4"
            elif re.match(r"^\*\*[^*]+\*\*$", t):
                htm = f'<p class="byline">{inline(t[2:-2], edition, refmap, ch)}</p>'
                kind = "byline"
            elif t.startswith(">"):
                paras, cur = [], []
                for line in t.split("\n"):
                    line = re.sub(r"^>\s?", "", line).strip()
                    if not line:
                        if cur:
                            paras.append(" ".join(cur))
                            cur = []
                    else:
                        cur.append(line)
                if cur:
                    paras.append(" ".join(cur))
                # 引文整段斜体的 *…* 去掉（引文用楷体，不再斜）
                inner = "".join("<p>" + inline(re.sub(r"^\*(.*)\*(.*)$", r"\1\2", p), edition, refmap, ch) + "</p>"
                                for p in paras)
                htm = f"<blockquote>{inner}</blockquote>"
                kind = "quote"
            elif t.startswith("- "):
                htm = f'<p class="li noindent"><span class="bullet">●</span>{inline(t[2:], edition, refmap, ch)}</p>'
                kind = "li"
            else:
                if after_title and not in_box:
                    cls.append("dropcap")
                if prev in ("quote", "li"):
                    cls.append("noindent")
                if in_box and BOX_ENDNOTE_PREFIX and t.startswith(BOX_ENDNOTE_PREFIX):
                    cls.append("endnote")
                c = f' class="{" ".join(cls)}"' if cls else ""
                htm = f"<p{c}>{inline(t, edition, refmap, ch)}</p>"
                kind = "p"
                after_title = False
            blk = {"id": uid, "html": htm}
            if uid in BREAKS:
                blk["breakTo"] = BREAKS[uid]
            if not in_box:
                blk["grp"] = group_of[ch]
                first_block.setdefault(ch, uid)
            if kind == "h1":
                if ch in CH_START:
                    blk["start"] = CH_START[ch]
                    blk["top"] = ch in TOP_START
                first_block[ch] = uid        # 行距组的起点用章标题块（start 报错用它的 id）
            target.append(blk)
            prev = kind
            if closing:
                in_box = False
    group_starts = [first_block[g[0]] for g in GROUPS if g[0] in first_block]
    if edition == "full":
        # 完整版：注释集中排在书后（正文版面与阅读版一致）
        titles = chapter_titles()
        en = [{"id": "en-title", "html": f'<h2 class="en-title">{html.escape(EN_HEADING)}</h2>'}]
        last = None
        for n in sorted(notes_out, key=int):
            ch = note_ch[n]
            if ch != last:
                en.append({"id": f"en-ch{ch}", "html": f'<p class="en-ch keepnext">{html.escape(titles[ch])}</p>'})
                last = ch
            en.append({"id": f"en-{n}", "html": f'<p class="en"><span class="num">{n}.</span> {notes_out[n]}</p>'})
        flows["endnotes"] = en
    return flows, notes_out, captions, group_starts


# ---------------------------------------------------------------- 页面
def rh(page):
    if page % 2 == 0:
        return f'<div class="rh even"><span class="n">{page}</span>{html.escape(RUNNING_HEAD)}</div>'
    return f'<div class="rh odd">{html.escape(RUNNING_HEAD)}<span class="n">{page}</span></div>'


def fig_html(spec, captions):
    fn, x, y, w, h, mode = spec
    key = Path(fn).stem.replace("_zh", "")
    cap = captions.get(key, "")
    cls = "fig contain" if mode == "contain" else "fig"
    style = f"left:{x:.2f}mm;top:{y:.2f}mm;width:{w:.2f}mm;height:{h:.2f}mm"
    out = [f'<div class="{cls}" style="{style}"><img src="img/{Path(fn).stem}.jpg" alt="">']
    if cap and mode in ("strip", "stripfull"):
        main, credit = (cap.split(CREDIT_SEP, 1) + [""])[:2] if CREDIT_SEP else (cap, "")
        cr = f'<span class="credit">{html.escape(CREDIT_SEP.strip())}{html.escape(credit)}</span>' if credit else ""
        out.append(f'<div class="cap{" full" if mode == "stripfull" else ""}">{html.escape(main)}{cr}</div>')
    out.append("</div>")
    if cap and mode == "panel":
        px = x + w
        parts = re.split(CAPTION_SPLIT[key], cap) if key in CAPTION_SPLIT else [cap]
        out.append(f'<div class="cap-panel" style="left:{px:.2f}mm;top:{y:.2f}mm;width:{X1 - px:.2f}mm;height:{h:.2f}mm">'
                   + "".join(f"<p>{html.escape(p)}</p>" for p in parts) + "</div>")
    if cap and mode == "below":
        out.append(f'<div class="cap-below" style="left:{x:.2f}mm;top:{y + h + 1.2:.2f}mm;width:{w:.2f}mm">{html.escape(cap)}</div>')
    return "".join(out)


def frames_html(page):
    out = []
    for fid, f in FRAMES.items():
        if f["page"] != page:
            continue
        cls = "frame" + (" box" if f.get("box") else "") + (f" {f['cls']}" if f.get("cls") else "")
        out.append(f'<div class="{cls}" id="F-{fid}" style="left:{f["x"]:.2f}mm;top:{f["top"]:.2f}mm;'
                   f'width:{f["w"]:.2f}mm;height:{f["bottom"] - f["top"]:.2f}mm"><div class="flow"></div></div>')
    return "".join(out)


def rule(x, top, bot):
    return f'<div class="rule-v" style="left:{x:.2f}mm;top:{top:.2f}mm;height:{bot - top:.2f}mm"></div>'


def rules_html(page):
    if page in RULES:
        return "".join(rule(x, t, b) for x, t, b in RULES[page])
    pf = [f for f in FRAMES.values() if f["page"] == page and not f.get("box")]
    L = [f for f in pf if abs(f["x"] - LX) < .1]
    R = [f for f in pf if abs(f["x"] - RX) < .1]
    if not (L and R):
        return ""
    top = min(min(f["top"] for f in L), min(f["top"] for f in R))
    bot = max(max(f["bottom"] for f in L), max(f["bottom"] for f in R))
    for _, x, y, w, h, _ in FIGS.get(page, []):          # 横跨栏间的图片：竖线从图下开始
        if x < RULE_X < x + w and y <= top < y + h + GAPV:
            top = y + h + GAPV
    return rule(RULE_X, top, bot)


def page_html(page, captions):
    parts = [f'<section class="page" id="page-{page}">']
    if page in RH_PAGES:
        parts.append(rh(page))
    for x, y, w, h in BOX_BG.get(page, []):
        parts.append(f'<div class="boxbg" style="left:{x:.2f}mm;top:{y:.2f}mm;width:{w:.2f}mm;height:{h:.2f}mm"></div>')
    for spec in FIGS.get(page, []):
        parts.append(fig_html(spec, captions))
    parts.append(rules_html(page))
    parts.append(frames_html(page))
    if any(f["page"] == page and f["reservable"] for f in FRAMES.values()):
        col = NOTES_COL.get(page)
        nx, nw = (LX, CW) if col == "L" else ((RX, CW) if col == "R" else (X0, X1 - X0))
        parts.append(f'<div class="notes" id="N-{page}" style="left:{nx:.2f}mm;width:{nw:.2f}mm;'
                     f'bottom:{H - BOTTOM:.2f}mm;display:none"></div>')
    parts.append("</section>")
    return "".join(parts)


def toc_items(appendix=False):
    titles = chapter_titles()
    items = []
    for ch in titles:
        pg = TOC_PAGES.get(ch) or (int(re.match(r"p(\d+)", CH_START[ch]).group(1)) if ch in CH_START else None)
        if pg is not None:
            items.append((titles[ch], pg))
    return items + (APPENDIX_TOC if appendix else [])


def page2(appendix=False):
    rows = "".join(f'<div class="row"><span class="t">{html.escape(t)}</span><span class="dots"></span>'
                   f'<span class="pg">{p}</span></div>' for t, p in toc_items(appendix))
    return (f'<section class="page" id="page-2"><div class="toc-title">{html.escape(TOC_HEADING)}</div>'
            f'<div class="toc">{rows}</div><div class="credits">{CREDITS_HTML}</div></section>')


def fix_paths(fragment):
    """片段里的相对路径按 <root>/layout/out 写的，输出到别处时改成从输出目录出发的路径。"""
    canon = ROOT / "layout" / "out"

    def sub(m):
        attr, url = m.group(1), m.group(2)
        if re.match(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*:|/|#)", url) or (OUT / url).exists():
            return m.group(0)
        p = (canon / url).resolve()
        return f'{attr}="{rel(p)}"' if p.exists() else m.group(0)
    return re.sub(r'\b(src|href)="([^"]+)"', sub, fragment)


def fragment(path, fallback):
    p = project_path(path) if path else None
    if p and p.exists():
        return fix_paths(p.read_text(encoding="utf-8"))
    return fallback


def cover_page():
    img = project_path(COVER_FALLBACK_IMG)
    fb = (f'<section class="page" id="page-1"><div class="cover-img"><img src="{rel(img)}" alt=""></div></section>'
          if img.exists() else '<section class="page" id="page-1"></section>')
    return fragment(COVER_HTML, fb)


def back_page():
    return fragment(BACK_HTML, '<section class="page" id="page-back"></section>')


def endnote_pages():
    frames, order, out = {}, [], []
    for pg in EN_PAGES:
        for side, x in (("L", LX), ("R", RX)):
            fid = f"p{pg}.{side}"
            frames[fid] = dict(page=pg, x=x, w=CW, top=TOP, bottom=BOTTOM, reservable=False, flow="endnotes")
            order.append(fid)
        f = "".join(f'<div class="frame" id="F-p{pg}.{s}" style="left:{x:.2f}mm;top:{TOP:.2f}mm;width:{CW:.2f}mm;'
                    f'height:{BOTTOM - TOP:.2f}mm"><div class="flow"></div></div>' for s, x in (("L", LX), ("R", RX)))
        out.append(f'<section class="page" id="page-{pg}">{rh(pg)}{rule(RULE_X, TOP, BOTTOM)}{f}</section>')
    return frames, order, out


# ---------------------------------------------------------------- 字体子集
def subset_fonts(text):
    from fontTools import subset
    from fontTools.ttLib import TTFont
    (OUT / "fonts").mkdir(parents=True, exist_ok=True)
    chars = set(text) | set(WJ + " 0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
                                 ".,:;!?()[]-–—'\"/@#%&*+=_…·“”‘’（），。、；：？！《》【】——")
    unicodes = sorted(ord(c) for c in chars if not (0x2E80 <= ord(c) <= 0x2FDF))   # 不收部首码位
    css = []
    for fam, (path, idx) in FONTS.items():
        src = project_path(path)
        if not src.exists():
            sys.exit(f"找不到字体 {fam}：{src}")
        font = TTFont(str(src), fontNumber=idx)
        weight = "100 900" if "fvar" in font else "400"
        opts = subset.Options()
        opts.flavor = "woff2"
        opts.layout_features = ["*"]
        opts.name_IDs = ["*"]
        opts.notdef_outline = True
        sub = subset.Subsetter(opts)
        sub.populate(unicodes=unicodes)
        sub.subset(font)
        font.flavor = "woff2"
        font.save(OUT / "fonts" / f"{fam}.woff2")
        css.append(f'@font-face{{font-family:"{fam}";src:url("fonts/{fam}.woff2") format("woff2");font-weight:{weight};}}')
    (OUT / "fonts.css").write_text("\n".join(css) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 图片
def prepare_images():
    """排版用图：按实际印出尺寸转成约 300 dpi 的 JPEG，放到 out/img/，控制 PDF 体积。"""
    from PIL import Image
    (OUT / "img").mkdir(parents=True, exist_ok=True)
    for page, specs in FIGS.items():
        for fn, x, y, w, h, mode in specs:
            src = project_path(IMAGE_DIR) / fn
            if not src.exists():
                print(f"缺图：{src}")
                continue
            dpi = IMAGE_DPI.get(fn, 300)
            im = Image.open(src).convert("RGB")
            target = int(max(w, h * im.width / im.height) / 25.4 * dpi)    # 按 cover 裁切后的宽度
            if im.width > target:
                im = im.resize((target, round(im.height * target / im.width)), Image.LANCZOS)
            im.save(OUT / "img" / (Path(fn).stem + ".jpg"), "JPEG", quality=IMAGE_QUALITY.get(fn, 86), optimize=True)
    for src, name, max_px in EXTRA_IMAGES:
        p = project_path(src)
        if not p.exists():
            print(f"缺图：{p}")
            continue
        im = Image.open(p).convert("RGB")
        im.thumbnail((max_px, max_px))
        if name.lower().endswith(".png"):
            im.save(OUT / "img" / name, optimize=True)
        else:
            im.save(OUT / "img" / name, "JPEG", quality=86, optimize=True)
    for src, name, width_mm in COVER_IMAGES:
        p = project_path(src)
        if not p.exists():
            print(f"缺图：{p}")
            continue
        im = Image.open(p).convert("RGB")
        t = int(width_mm / 25.4 * 300)
        im.resize((t, round(im.height * t / im.width)), Image.LANCZOS).save(OUT / "img" / name, "JPEG", quality=88, optimize=True)


# ---------------------------------------------------------------- 组装
def build(edition, frame_order):
    # appendix：阅读版 + 附加页（目录多出 APPENDIX_TOC）
    base = "reading" if edition == "appendix" else edition
    flows, notes, captions, group_starts = build_data(base)
    frames, order = dict(FRAMES), dict(frame_order)
    pages = [cover_page(), page2(edition == "appendix")]
    for p in BODY_PAGES:
        pages.append(page_html(p, captions))
    if edition == "full":
        f2, o2, p2 = endnote_pages()
        frames.update(f2)
        order["endnotes"] = o2
        pages += p2
    for extra in EXTRA_PAGES.get(edition, []):
        pages.append(fragment(extra, '<section class="page" id="page-info"></section>'))
    pages.append(back_page())
    data = {"frames": frames, "frameOrder": order, "flows": flows, "notes": notes, "textBottom": BOTTOM,
            "footnotes": base == "reading", "groupStarts": group_starts,
            "bodyPt": BODY_PT, "lhMin": LH_MIN, "lhMax": LH_MAX}
    doc = ("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
           f"<title>{html.escape(TITLE)}</title>"
           f'<link rel="stylesheet" href="fonts.css"><link rel="stylesheet" href="{rel(LAY / "style.css")}">'
           f"<style>:root{{--body-pt:{BODY_PT}pt}}</style>"
           f"<script>window.BOOK={json.dumps(data, ensure_ascii=False)};</script>"
           f'<script src="{rel(LAY / "engine.js")}"></script></head><body>'
           + "\n".join(pages) + "</body></html>")
    (OUT / f"book_{edition}.html").write_text(doc, encoding="utf-8")
    return doc


def main():
    global ROOT, OUT
    ap = argparse.ArgumentParser(description="复刻原版式排版：生成 HTML")
    ap.add_argument("--root", default=".", help="项目根目录，默认当前目录")
    ap.add_argument("--out", help="输出目录，默认 <root>/layout/out")
    ap.add_argument("--editions", default="full,reading,appendix", help="要生成的版本，逗号分隔")
    ap.add_argument("--skip-images", action="store_true", help="不重做 out/img/ 里的图")
    ap.add_argument("--skip-fonts", action="store_true", help="不重做字体子集")
    a = ap.parse_args()
    ROOT = Path(a.root).resolve()
    OUT = Path(a.out).resolve() if a.out else ROOT / "layout" / "out"
    OUT.mkdir(parents=True, exist_ok=True)
    if not (ROOT / "zh").is_dir():
        sys.exit(f"{ROOT} 下没有 zh/，--root 指到项目根目录")
    frame_order = finish_frames()
    if not a.skip_images:
        prepare_images()
    editions = [e.strip() for e in a.editions.split(",") if e.strip()]
    docs = [build(e, frame_order) for e in editions]
    if not a.skip_fonts:
        text = re.sub(r"<[^>]+>", "", "".join(docs))
        for p in [COVER_HTML, BACK_HTML] + [x for v in EXTRA_PAGES.values() for x in v if x]:
            if p and project_path(p).exists():
                text += project_path(p).read_text(encoding="utf-8")
        subset_fonts(html.unescape(text))
    print("ok:", ", ".join(str(OUT / f"book_{e}.html") for e in editions))
    print("下一步：node render.mjs <html> <输出pdf> [报告json]，看到 errors 0 再用 pdf_sheet.py 拼缩略图目视检查")


if __name__ == "__main__":
    main()
