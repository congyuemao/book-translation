#!/usr/bin/env python3
"""把插图（手绘封面、章首画、漫画）里的标语、牌子、衣服上的字换成中文：擦掉原字，按原来的位置、倾斜和颜色写上中文。

    python image_text.py <方案.json> [--only 名字,名字] [--check 放大对照.png]

只用于插图。历史照片里的横幅、标语不要改，那是史料。擦字的底层在 detext.py（大面积标题去字直接用它）。
方案文件（坐标用你看图时的坐标，width 写看图时的图宽，脚本自己换算到原图）：

{
  "src": "source/images/cover_600dpi.png",  "out": "cover/cover_zh.png",
  "width": 1568,            // 坐标以多宽的缩图为准；省略就是原图像素
  "descreen": 1.9,          // 先轻抹一遍去掉印刷网点（按原图像素；600 dpi 约 1.9，300 dpi 约 1，不要就写 0）
  "signs": [
    {"name": "横幅",
     "erase": [[[163,176],[438,176],[438,232],[163,232]]],   // 一个或几个多边形，贴着牌子内侧、绕开人头和手
     "rule": "red:40", "grow": 7, "fill": [255,255,255],      // 哪些像素算字（写法同 detext.py）；fill 省略就用周围颜色平滑补
     "protect": "dark:95",                                     // 可选：这些像素不许擦（帽子、轮廓线）
     "write": [{"text": "打倒李承", "from": [181,201], "to": [281,197], "size": 32}],   // 首字、末字的中心点
     "color": [150,62,40], "tilt": 0, "bold": 0.045, "halo": [250,214,200, 2],          // halo：描边颜色和宽度，可省
     "clip": [[150,172,450,236]],                               // 只许在这些矩形里落笔
     "front": "expr:(np.minimum(np.minimum(R,G),B)<215)"}       // 可选：挡在牌子前面的人，写完再搬回来，字就像在人身后
  ]
}
JSON 里不能写注释，上面的 // 说明要去掉。字体默认楷体加一点粗（最像手写），用 "font" 换。

做法和坑：
- **先整张去网点再擦、再写。** 只在擦过的地方补平色，周围还是网点，放大就看得出一块补丁。但 descreen 别大于 2.5，
  也不要再锐化，人脸的线条会先丢。
- 擦字范围用多边形贴着牌子画，不要用大矩形：矩形会擦掉帽檐、把旗子外的白底当成字。描边字要把描边一起圈进去，
  多边形小了，会在边上留一道亮线。
- 字被人挡住是正常的，原画也这样。排字时把字间的空当对准人头，剩下的字还读得出就行。
- 笔画多的字（槿、惠）bold 调小，否则糊成一团。小字先算一算印出来多大，原画本来就看不清的不必强求。
- 译文从术语表和译稿取，和正文、图片说明保持一致；看清原文再译，别凭轮廓猜（把“进口”看成“数学”就是这样来的）。
- 用 --check 出放大对照图，每块牌子都看：残字、碰坏的轮廓、错字。

依赖 numpy 和 Pillow。
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import detext  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

Image.MAX_IMAGE_PIXELS = 400_000_000
FONTS = ["C:/Windows/Fonts/simkai.ttf", "/System/Library/Fonts/Supplemental/Kaiti.ttc",
         "/usr/share/fonts/truetype/arphic/ukai.ttc", "C:/Windows/Fonts/msyh.ttc"]


def blur(a, r):
    """高斯模糊，0–255 的 float 数组进出（Pillow 只认 8 位，所以中间取整）。"""
    if r <= 0:
        return a
    chans = a[..., None] if a.ndim == 2 else a
    out = []
    for c in range(chans.shape[2]):
        v = np.clip(chans[..., c], 0, 255)
        hi = np.asarray(Image.fromarray(np.rint(v).astype(np.uint8)).filter(ImageFilter.GaussianBlur(r)), float)
        out.append(hi)
    return out[0] if a.ndim == 2 else np.stack(out, 2)


def apply_rule(rule, a):
    R, G, B = a[..., 0], a[..., 1], a[..., 2]
    return detext.rule_fn(rule)(R, G, B, a.mean(2))


def polygon(shape, pts, ox, oy):
    im = Image.new("L", (shape[1], shape[0]), 0)
    ImageDraw.Draw(im).polygon([(x - ox, y - oy) for x, y in pts], fill=1)
    return np.asarray(im) > 0


def erase(img, sign, k):
    for pts in sign["erase"]:
        if len(pts) == 4 and not hasattr(pts[0], "__len__"):
            x0, y0, x1, y1 = pts
            pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        pts = [(x * k, y * k) for x, y in pts]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        x0, y0 = max(0, int(min(xs)) - 12), max(0, int(min(ys)) - 12)
        x1, y1 = min(img.shape[1], int(max(xs)) + 13), min(img.shape[0], int(max(ys)) + 13)
        s = img[y0:y1, x0:x1]
        inside = polygon(s.shape, pts, x0, y0)
        soft = blur(s, 1.5)
        m = detext.dilate(apply_rule(sign["rule"], soft) & inside, int(sign.get("grow", 6))) & inside
        if sign.get("protect"):
            m &= ~apply_rule(sign["protect"], soft)
        if not m.any():
            print(f"  注意：{sign.get('name')} 没有选中任何文字像素，检查 rule 和多边形")
            continue
        if sign.get("fill"):
            s[m] = sign["fill"]
        else:
            detext.inpaint(s, m, exclude=~inside & ~m, iters=int(sign.get("iters", 200)), grain=False)


def centers(w):
    n = len(w["text"])
    (x0, y0), (x1, y1) = w["from"], w.get("to", w["from"])
    return [(c, x0 + (x1 - x0) * i / max(1, n - 1), y0 + (y1 - y0) * i / max(1, n - 1)) for i, c in enumerate(w["text"])]


def write(img, sign, k, font_path):
    clip = sign["clip"]
    pad = 40
    x0, y0 = max(0, int(min(c[0] for c in clip) * k) - pad), max(0, int(min(c[1] for c in clip) * k) - pad)
    x1, y1 = int(max(c[2] for c in clip) * k) + pad, int(max(c[3] for c in clip) * k) + pad
    a = img[y0:y1, x0:x1]
    before = a.copy()
    H, W = a.shape[:2]
    rnd = np.random.RandomState(int(sign.get("seed", 1)))
    ink = Image.new("L", (W, H), 0)
    for w in sign["write"]:
        px = max(6, int(w.get("size", sign.get("size", 24)) * k))
        font = ImageFont.truetype(sign.get("font", font_path), px)
        stroke = max(0, round(px * w.get("bold", sign.get("bold", .04))))
        for ch, x, y in centers(w):
            g = Image.new("L", (px * 2, px * 2), 0)
            ImageDraw.Draw(g).text((px, px), ch, 255, font, "mm", stroke_width=stroke)
            g = g.rotate(-w.get("tilt", sign.get("tilt", 0)) + rnd.uniform(-2.5, 2.5), Image.BICUBIC)   # 每个字略歪一点，像手写
            at = (int(x * k - x0 - px + rnd.uniform(-.02, .02) * px), int(y * k - y0 - px + rnd.uniform(-.03, .03) * px))
            ink.paste(255, at, g)
    allow = np.zeros((H, W), bool)
    for l, t, r, b in clip:
        allow[int(t * k) - y0:int(b * k) - y0, int(l * k) - x0:int(r * k) - x0] = True
    ink = np.asarray(ink, float)
    if sign.get("halo"):
        *hc, hw = sign["halo"]
        h = blur(detext.dilate(ink > 127, max(1, int(hw * k))) * 255., 1.2)[..., None] / 255 * allow[..., None]
        a[:] = a * (1 - h) + np.array(hc, float) * h
    al = blur(ink, .8)[..., None] / 255 * allow[..., None]
    a[:] = a * (1 - al) + np.array(sign["color"], float) * al
    if sign.get("front"):
        f = blur(apply_rule(sign["front"], blur(before, 2)) * 255., 1)[..., None] / 255
        a[:] = a * (1 - f) + before * f


def main():
    ap = argparse.ArgumentParser(description="插图标语汉化", formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("plan")
    ap.add_argument("--only", help="只做这几块牌子（调试用），逗号分隔")
    ap.add_argument("--check", help="输出每块牌子的改前改后放大对照图")
    a = ap.parse_args()
    P = json.loads(Path(a.plan).read_text(encoding="utf-8-sig"))
    im = Image.open(P["src"]).convert("RGB")
    k = im.width / P.get("width", im.width)
    orig = im
    if P.get("descreen"):
        im = im.filter(ImageFilter.GaussianBlur(P["descreen"]))
    img = np.asarray(im).astype(float)
    font = next((f for f in [P.get("font")] + FONTS if f and Path(f).exists()), None)
    if not font:
        sys.exit("找不到中文字体，在方案里写 \"font\": \"字体文件路径\"")
    names = set(a.only.split(",")) if a.only else None
    signs = [s for s in P["signs"] if not names or s.get("name") in names]
    for s in signs:
        if s.get("erase"):
            erase(img, s, k)
        if s.get("write"):
            write(img, s, k, font)
        print("✓", s.get("name"), "／".join(w["text"] for w in s.get("write", [])))
    out = Image.fromarray(np.clip(np.rint(img), 0, 255).astype(np.uint8))
    Path(P["out"]).parent.mkdir(parents=True, exist_ok=True)
    out.save(P["out"], **({"quality": 93, "subsampling": 0} if P["out"].lower().endswith((".jpg", ".jpeg")) else {}))
    if a.check:
        rows, w = [], 700
        for s in signs:
            b = s.get("clip") or [[min(p[0] for p in q), min(p[1] for p in q), max(p[0] for p in q), max(p[1] for p in q)] for q in s["erase"]]
            g = 10
            box = [int(v * k) for v in (min(c[0] for c in b) - g, min(c[1] for c in b) - g, max(c[2] for c in b) + g, max(c[3] for c in b) + g)]
            rows.append([i.crop(box).resize((w, max(1, round(w * (box[3] - box[1]) / (box[2] - box[0])))), Image.LANCZOS) for i in (orig, out)])
        S = Image.new("RGB", (2 * w + 10, sum(r[0].height + 10 for r in rows)), "magenta")
        y = 0
        for l, r in rows:
            S.paste(l, (0, y))
            S.paste(r, (w + 10, y))
            y += l.height + 10
        S.save(a.check)
        print("放大对照：", a.check)
    return 0


if __name__ == "__main__":
    sys.exit(main())
