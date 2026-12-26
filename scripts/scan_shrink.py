#!/usr/bin/env python3
"""把扫描书压小，字还更清楚：文字页存成 600 dpi 黑白无损（CCITT G4），照片和底色单独存灰度。

    python scan_shrink.py 原件.pdf 样张.pdf --pages 1,9,20,101,302     # 先出样张，和原件放大对比
    python scan_shrink.py 原件.pdf - --pages 10-640:14                 # 只估体积，不写文件
    python scan_shrink.py 原件.pdf 成品.pdf --ocr 带文字层的.pdf --keep-gray 34,79,337

实测（645 页，600 dpi 灰度 JPEG）：678 MB → 52 MB。网上那些“又清楚又小”的 PDF 就是这么来的：
纯文字页只有黑白两色，不存纸面底色和噪点；照片和文字分层存。

页面类型自动判断，逐页打印出来：
    文字      整页黑白
    照片      文字黑白，照片区域约 300 dpi 灰度（按中间调的密度找照片，图注仍是黑白）
    浅底      黑字存高清蒙版，底色存低分辨率（讨论题、引文框之类）
    深底      整页约 300 dpi 灰度（深色章首页，白字加插图）
    彩色      整页约 300 dpi 彩色
    灰度      --keep-gray 指定的页。**图表、带底纹的表格、细虚线一定要放进来**：转黑白会丢深浅和细线

--ocr：书签和文字层取自另一份已经 OCR 过、页数相同的 PDF（只借它的文字，图像仍用原件）。
长边不到 3800 像素的页当作 300 dpi，先放大 2 倍再转黑白，字边才不起锯齿。所以以后扫普通书，300 dpi **灰度**就够；
字特别小（字典、竖排小注）、印得模糊、照片要留档时再用 600。不要让扫描仪直接出黑白。

做完要查：页数、页面尺寸、书签、文字层，并把带照片、灰底、图表的页拼缩略图和原件比（pdf_sheet.py）。
第一遍常有几页图表糊掉，记下页码加进 --keep-gray 重跑。原件不要删，换参数还要用。

依赖 pymupdf、numpy、scipy、Pillow。
"""
import argparse
import io
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from functools import partial

try:
    import numpy as np
    import pymupdf
    from PIL import Image
    from scipy import ndimage as ndi
except ImportError as e:
    sys.exit(f"缺 {e.name}：python -m pip install pymupdf numpy scipy pillow")

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

Image.MAX_IMAGE_PIXELS = None
TILE = 64            # 600 dpi 下的像素


def jpeg(im, scale, q):
    im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
    f = io.BytesIO()
    im.save(f, "JPEG", quality=q, optimize=True)
    return f.getvalue(), im.width, im.height


def g4(black):
    """bool 数组（True=黑）→ 单条带 CCITT G4 数据"""
    f = io.BytesIO()
    Image.fromarray(~black).save(f, "TIFF", compression="group4", tiffinfo={278: black.shape[0]}, strip_size=1 << 30)
    t = Image.open(io.BytesIO(f.getvalue()))
    off, cnt = t.tag_v2[273], t.tag_v2[279]
    if len(off) != 1:
        raise RuntimeError("G4 被分成了多条带")
    return f.getvalue()[off[0]:off[0] + cnt[0]], t.tag_v2[262] == 1


def despeckle(black, least):
    lab, k = ndi.label(black)
    if not k:
        return black
    keep = np.bincount(lab.ravel()) >= least
    keep[0] = False
    return keep[lab]


def photo_boxes(a):
    """按中间调像素的密度找照片区域，返回像素框和中间调占比"""
    h, w = a.shape
    H, W = h // TILE, w // TILE
    b = a[:H * TILE, :W * TILE]
    mid = ((b > 45) & (b < 215)).reshape(H, TILE, W, TILE).mean((1, 3))
    m = ndi.binary_closing(np.pad(mid > 0.38, 3), iterations=2)[3:-3, 3:-3]
    lab, _ = ndi.label(m, np.ones((3, 3)))
    # 照片的真实边界：1/8 缩略图上和候选块相连的大块非白区域（图注的字是小块，不会并进来）
    ink, _ = ndi.label(np.asarray(Image.fromarray(a).reduce(8)) < 244)
    area, objs, out, t = np.bincount(ink.ravel()), ndi.find_objects(ink), [], TILE // 8
    for k, (ys, xs) in enumerate(ndi.find_objects(lab), 1):
        if (lab[ys, xs] == k).sum() < 24 or min(ys.stop - ys.start, xs.stop - xs.start) < 4:
            continue
        ids = np.unique(ink[ys.start * t:ys.stop * t, xs.start * t:xs.stop * t])
        big = [objs[i - 1] for i in ids if i and area[i] > 600]
        if big:
            box = (max(0, min(o[1].start for o in big) - 1) * 8, max(0, min(o[0].start for o in big) - 1) * 8,
                   min(w, (max(o[1].stop for o in big) + 1) * 8), min(h, (max(o[0].stop for o in big) + 1) * 8))
            if box not in out:
                out.append(box)
    return out, float((mid > 0.38).mean())


def work(src, keep_gray, n):
    d = pymupdf.open(src)
    page = d[n - 1]
    imgs = page.get_images()
    r = {"n": n, "photos": [], "raw": 0}
    if len(imgs) != 1:
        r["kind"] = "不动"             # 不是“一页一张图”的扫描页
        return r
    x = imgs[0][0]
    r["raw"] = len(d.xref_stream_raw(x))
    pix = pymupdf.Pixmap(d, x)
    if pix.colorspace is None or pix.colorspace.n not in (1, 3) or pix.alpha:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix, 0) if pix.alpha else pymupdf.Pixmap(pymupdf.csRGB, pix)
    im = Image.frombytes("L" if pix.n == 1 else "RGB", (pix.width, pix.height), pix.samples)
    # PDF 标的页面尺寸常常不准（扫描软件随手写的），不能拿它算 dpi，只看像素：长边 3800 以上当 600 dpi，以下当 300
    fine = max(im.size) >= 3800
    half = 0.5 if fine else 1
    if im.mode == "RGB":
        sat = np.asarray(im.resize((200, 280)).convert("HSV"))[..., 1]
        if (sat > 60).mean() > .01:
            r["kind"], r["base"] = "彩色", jpeg(im, half, 65)
            return r
        im = im.convert("L")
    if n in keep_gray:
        r["kind"], r["base"] = "灰度", jpeg(im, half, 65)
        return r
    if not fine:
        im = im.resize((im.width * 2, im.height * 2), Image.LANCZOS)
    a = np.asarray(im)
    boxes, cover = photo_boxes(a)
    if cover > 0.7:
        if np.median(a) < 130:
            r["kind"], r["base"] = "深底", jpeg(Image.fromarray(ndi.gaussian_filter(a, 1.5)), 0.5, 60)
            return r
        black = despeckle(ndi.gaussian_filter(a, 1.0) < 0.62 * np.median(a), 40)
        near = ndi.binary_dilation(black, iterations=5)
        bg = a.astype(np.float32)
        wt = ndi.gaussian_filter((~near).astype(np.float32), 12)
        fill = ndi.gaussian_filter(np.where(near, 0, bg), 12) / np.maximum(wt, 1e-3)
        bg = np.where(near, fill, bg).clip(0, 255).astype(np.uint8)
        r["kind"], r["base"] = "浅底", jpeg(Image.fromarray(ndi.gaussian_filter(bg, 2.5)), 0.25, 50)
        r["mask"], r["dim"] = g4(black), (a.shape[1], a.shape[0])
        return r
    s = ndi.gaussian_filter(a, 0.8)
    hist = np.bincount(s.ravel(), minlength=256).astype(float)
    c, m = hist.cumsum(), (hist * np.arange(256)).cumsum()
    with np.errstate(all="ignore"):
        v = np.nan_to_num((m[-1] * c / c[-1] - m) ** 2 / (c * (c[-1] - c)))
    black = s <= int(np.clip(v.argmax(), 130, 165))       # 空白页上 Otsu 会失灵，所以限幅
    for x0, y0, x1, y1 in boxes:
        black[y0:y1, x0:x1] = False
        r["photos"].append(((x0 / a.shape[1], y0 / a.shape[0], x1 / a.shape[1], y1 / a.shape[0]),
                            jpeg(im.crop((x0, y0, x1, y1)), 0.5, 65)[0]))
    black = despeckle(black, 20)                          # 句点约 100 像素以上，20 以下是噪点
    r["kind"], r["mono"], r["dim"] = ("照片" if boxes else "文字"), g4(black), (a.shape[1], a.shape[0])
    return r


def size(r):
    if r["kind"] == "不动":
        return r["raw"]
    if "base" in r:
        return len(r["base"][0]) + (len(r["mask"][0]) if "mask" in r else 0)
    return len(r["mono"][0]) + sum(len(p[1]) for p in r["photos"])


def put(d, page, r):
    if r["kind"] == "不动":
        return
    imgs = page.get_images()
    if len(imgs) != 1:
        raise SystemExit(f"第 {r['n']} 页在 --ocr 那份里不是一张整页图，换一份或不用 --ocr")
    x = imgs[0][0]
    rect = page.get_image_rects(x)[0]
    g4parms = lambda w, h, one: f"<</K -1/Columns {w}/Rows {h}/BlackIs1 {'true' if one else 'false'}>>"
    if "base" in r:
        data, w, h = r["base"]
        cs, bpc, flt, parms = ("/DeviceRGB" if r["kind"] == "彩色" else "/DeviceGray"), 8, "/DCTDecode", "null"
    else:
        (data, one), (w, h) = r["mono"], r["dim"]
        cs, bpc, flt, parms = "/DeviceGray", 1, "/CCITTFaxDecode", g4parms(w, h, one)
    d.update_object(x, f"<</Type/XObject/Subtype/Image/Width {w}/Height {h}/BitsPerComponent {bpc}/ColorSpace{cs}>>")
    d.update_stream(x, data, compress=0)
    d.xref_set_key(x, "Filter", flt)
    d.xref_set_key(x, "DecodeParms", parms)
    if "mask" in r:
        (data, one), (w, h) = r["mask"], r["dim"]
        page.wrap_contents()
        tmp = io.BytesIO()
        Image.new("L", (2, 2)).save(tmp, "PNG")          # 占位图，末尾加页码防止被合并成同一个对象
        m = page.insert_image(rect, stream=tmp.getvalue() + r["n"].to_bytes(4, "little"), keep_proportion=False)
        d.update_object(m, f"<</Type/XObject/Subtype/Image/Width {w}/Height {h}/BitsPerComponent 1/ImageMask true>>")
        d.update_stream(m, data, compress=0)
        d.xref_set_key(m, "Filter", "/CCITTFaxDecode")
        d.xref_set_key(m, "DecodeParms", g4parms(w, h, one))
    if r["photos"]:
        page.wrap_contents()
    for (x0, y0, x1, y1), data in r["photos"]:
        page.insert_image(pymupdf.Rect(rect.x0 + x0 * rect.width, rect.y0 + y0 * rect.height,
                                       rect.x0 + x1 * rect.width, rect.y0 + y1 * rect.height), stream=data, keep_proportion=False)


def parse_pages(s, total):
    """1,9,20-30,100-600:14（冒号后是间隔）"""
    out = []
    for part in s.split(","):
        m = re.fullmatch(r"\s*(\d+)(?:-(\d+))?(?::(\d+))?\s*", part)
        if not m:
            raise SystemExit(f"页码写法不对：{part}")
        a, b = int(m[1]), int(m[2] or m[1])
        out += range(a, b + 1, int(m[3] or 1))
    return sorted({p for p in out if 1 <= p <= total})


def main():
    ap = argparse.ArgumentParser(description="压缩扫描书", formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("src")
    ap.add_argument("out", help="输出 PDF；写 - 只估体积")
    ap.add_argument("--pages", help="只做这些页，如 1,9,100-600:14；省略为全书")
    ap.add_argument("--ocr", help="借用书签和文字层的 PDF，页数要相同")
    ap.add_argument("--keep-gray", default="", help="整页保留灰度的页：图表、带底纹的表格")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    t = time.time()
    with pymupdf.open(a.src) as s:
        total = len(s)
    pages = parse_pages(a.pages, total) if a.pages else list(range(1, total + 1))
    gray = set(parse_pages(a.keep_gray, total)) if a.keep_gray else set()
    d = None
    if a.out != "-":
        d = pymupdf.open(a.ocr or a.src)
        if len(d) != total:
            sys.exit(f"--ocr 那份 {len(d)} 页，原件 {total} 页，对不上")
    stat = {}
    with ProcessPoolExecutor(a.jobs) as ex:
        for r in ex.map(partial(work, a.src, gray), pages, chunksize=2):
            s = stat.setdefault(r["kind"], [0, 0, 0])
            s[0] += 1
            s[1] += r["raw"]
            s[2] += size(r)
            print(f"{r['n']} {r['kind']}{' 照片' + str(len(r['photos'])) if r['photos'] else ''} {r['raw'] // 1024} → {size(r) // 1024} KB", flush=True)
            if d:
                put(d, d[r["n"] - 1], r)
    if d:
        if len(pages) < total:
            d.select([n - 1 for n in pages])
        d.save(a.out, garbage=3, use_objstms=1)
    for k, (c, x, y) in stat.items():
        print(f"{k}：{c} 页，每页 {x / c / 1024:.0f} → {y / c / 1024:.0f} KB")
    print(f"共 {sum(s[1] for s in stat.values()) / 1e6:.0f} → {sum(s[2] for s in stat.values()) / 1e6:.0f} MB，{time.time() - t:.0f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
