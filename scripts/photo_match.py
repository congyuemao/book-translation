#!/usr/bin/env python3
"""给书里的黑白照片找彩色原片：把候选图和书里的扫描图逐张比对，对齐裁切，出并排核对图。

    # 1. 比对：清单每行“图名[,图名…] 网址或本地图片/文件夹”。网址可以是图片，也可以是网页（会取出页里的图）
    python photo_match.py match zh/images 清单.txt --cache source/web_cache [--min 0.55]
    # 2. 对齐裁切成书里的画面：清单每行“图名 图片网址或本地文件”
    python photo_match.py align zh/images 选定.txt --cache source/web_cache --out audit/photos --sheet audit/photos/check.png

图名是不带扩展名的文件名（p224 → zh/images/p224.jpg）。原理：两边都转灰度、直方图均衡，再在多个缩放比例下
做归一化互相关，所以书里裁过边、调过反差、印成网点都认得出。相似度怎么看：
    ≥ 0.85     多半是同一张，仍要亲眼看并排图
    0.55–0.85  可疑：同一活动的另一张、构图相近的别的照片，暗的夜景尤其常误配
    < 0.55     不是
同一张图因为裁切、反差不同，初筛可能只有 0.75，所以 0.6 以上的都看一眼。
**数字只用来筛，不用来定。** 每张都要看 align 出的并排图，确认是同一瞬间、同一构图，才能换进书里。
找图的办法、版权和登记见 references/images.md。联网部分走 webget.py（排队、间隔、缓存、限流就停）。

依赖 numpy 和 Pillow。
"""
import argparse
import html
import io
import re
import sys
import urllib.parse
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
from webget import Blocked, Fetcher, NotFound  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

Image.MAX_IMAGE_PIXELS = 400_000_000   # 档案馆的高清原图常超过 Pillow 的默认上限
EXT = (".jpg", ".jpeg", ".png", ".webp")
EDGE = 0.03          # 书里的图四边各去掉一点再比，避开裁切误差


def book(folder, name):
    for e in EXT:
        p = Path(folder) / (name + e)
        if p.exists():
            return Image.open(p)
    raise FileNotFoundError(f"{folder} 里没有 {name}")


def gray(im, w, h):
    im = ImageOps.equalize(im.convert("L"))
    return np.asarray(im.resize((max(8, round(w)), max(8, round(h))), Image.LANCZOS), float)


def ncc(big, small):
    """归一化互相关的最大值和位置。"""
    H, W = big.shape
    h, w = small.shape
    if h > H or w > W:
        return -1.0, 0, 0
    t = small - small.mean()
    size = (H + h - 1, W + w - 1)
    F = np.fft.rfft2(big, size)
    corr = lambda A, k: np.fft.irfft2(A * np.fft.rfft2(k[::-1, ::-1], size), size)[h - 1:H, w - 1:W]
    # 窗口内的和与平方和用积分图
    def win(a):
        s = np.pad(a.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        return s[h:, w:] - s[:-h, w:] - s[h:, :-w] + s[:-h, :-w]
    s, q = win(big), win(big * big)
    r = corr(F, t) / (np.sqrt((t * t).sum()) * np.sqrt(np.maximum(q - s * s / t.size, 1e-3 * t.size)) + 1e-6)
    y, x = np.unravel_index(r.argmax(), r.shape)
    return float(r[y, x]), int(x), int(y)


def inner(im):
    im = im.convert("L")
    w, h = im.size
    return im.crop((int(w * EDGE), int(h * EDGE), int(w * (1 - EDGE)), int(h * (1 - EDGE))))


def score(cand, tmpl, W=128):
    big = gray(cand, W, W * cand.height / cand.width)
    best = -1.0
    for s in (1, .97, .93, .89, .85, .8, .75, .7, .64, .58, .5, .43):
        w = W * s * (1 - 2 * EDGE)
        best = max(best, ncc(big, gray(tmpl, w, w * tmpl.height / tmpl.width))[0])
    return best


def page_images(url, data):
    t = html.unescape(data.decode("utf-8", "replace")).replace("\\/", "/")
    found = re.findall(r"<(?:img|source|meta)\b[^>]*?\b(?:src|data-src|data-original|content)=[\"']([^\"']+?\.(?:jpe?g|png|webp)[^\"']*)[\"']", t, re.I)
    found += re.findall(r"<img\b[^>]*?\bsrc=[\"']([^\"']+)[\"']", t, re.I)
    out = []
    for s in dict.fromkeys(found):
        s = urllib.parse.urljoin(url, s.strip())
        if s.startswith("http") and not re.search(r"favicon|sprite|\.svg|\.gif|/icons?/|[/_-]logo[._-]", s, re.I):
            out.append(s)
    return out


def sources(where, web, per_page):
    """把清单里的一项展开成 (名字, 图) 序列。"""
    if not re.match(r"https?://", where):
        p = Path(where)
        for f in sorted(q for q in p.rglob("*") if q.suffix.lower() in EXT) if p.is_dir() else [p]:
            yield str(f), Image.open(f)
        return
    data = web.get(where)
    try:
        yield where, Image.open(io.BytesIO(data))
        return
    except Exception:
        pass
    links = page_images(where, data)
    if len(links) > per_page:
        print(f"  {where} 有 {len(links)} 张图，只看前 {per_page} 张（--per-page 可改）")
    for u in links[:per_page]:
        try:
            yield u, Image.open(io.BytesIO(web.get(u)))
        except NotFound:
            pass
        except Blocked as e:
            print("  没查成", e)
            if urllib.parse.urlparse(u).netloc in web.stopped:
                return
        except Exception:
            pass


def pairs(path):
    for l in Path(path).read_text(encoding="utf-8-sig").splitlines():
        l = l.strip()
        if l and not l.startswith("#"):
            a, b = l.split(None, 1)
            yield a, b.strip()


def cmd_match(a):
    web = Fetcher(a.cache, a.delay, a.max)
    best, failed = {}, []
    for names, where in pairs(a.list):
        T = {n: inner(book(a.images, n)) for n in names.split(",")}
        seen = 0
        try:
            for src, im in sources(where, web, a.per_page):
                if im.width < 160 or im.height < 100:
                    continue
                seen += 1
                for n, t in T.items():
                    best.setdefault(n, []).append((score(im, t), f"{im.width}x{im.height}", src))
            print(f"看了 {seen} 张  {where}", flush=True)
        except NotFound:
            print("网页不存在", where)
        except (Blocked, OSError) as e:
            failed.append(where)
            print("没查成", where, e)
    print()
    for n in sorted(best):
        top = sorted(best[n], reverse=True)[:a.top]
        for s, size, src in top:
            if s >= a.min:
                print(f"{n}\t{s:.3f}\t{size}\t{src}")
        if top[0][0] < a.min:
            print(f"{n}\t没有够格的，最高 {top[0][0]:.3f}")
    if failed:
        print(f"\n{len(failed)} 处没查成（限流、拒绝或打不开），不等于没有：\n" + "\n".join(failed))
    return 0


def cmd_align(a):
    web = Fetcher(a.cache, a.delay, a.max)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, src in pairs(a.list):
        im = Image.open(io.BytesIO(web.get(src)) if re.match(r"https?://", src) else src).convert("RGB")
        b = book(a.images, name)
        t, (bw, bh) = inner(b), b.size
        scales, best = np.arange(.4, 1.06, .02), None
        for W in (200, 480):                   # 先粗后细
            big = gray(im, W, W * im.height / im.width)
            pad = int(W * .04)
            big = np.pad(big, pad, mode="edge")
            got = []
            for s in scales:
                w = W * s * (1 - 2 * EDGE)
                r, x, y = ncc(big, gray(t, w, w * t.height / t.width))
                got.append((r, s, (x - pad) / W, (y - pad) / W))
            best = max(got)
            scales = np.arange(best[1] - .02, best[1] + .021, .004)
        r, s, x, y = best
        k, w = im.width, s * im.width
        h = w * bh / bw
        x0, y0 = x * k - EDGE * w, y * k - EDGE * h
        box = tuple(round(v) for v in (max(0, x0), max(0, y0), min(im.width, x0 + w), min(im.height, y0 + h)))
        c = im.crop(box)
        if c.width > a.width:
            c = c.resize((a.width, round(c.height * a.width / c.width)), Image.LANCZOS)
        c.save(out / f"{name}.jpg", quality=92, subsampling=0)
        sat = np.asarray(c.convert("HSV"))[..., 1].mean()
        flag = "  ← 几乎没有颜色，可能本来就是黑白" if sat < 12 else ""
        flag += "  ← 尺寸偏小" if c.width < 900 else ""
        flag += "  ← 画面比例和书里差得多" if abs(c.width / c.height / (bw / bh) - 1) > .04 else ""
        print(f"{name}  相似 {r:.3f}  裁后 {c.width}x{c.height}  书中 {bw}x{bh}  色度 {sat:.0f}{flag}")
        rows.append((name, r, b.convert("RGB"), c))
    if rows:
        W, H = 520, 400
        S = Image.new("RGB", (2 * W + 20, H * len(rows)), "white")
        d = ImageDraw.Draw(S)
        for i, (n, r, b, c) in enumerate(rows):
            S.paste(ImageOps.contain(b, (W, H - 26)), (0, i * H + 22))
            S.paste(ImageOps.contain(c, (W, H - 26)), (W + 20, i * H + 22))
            d.text((4, i * H + 5), f"{n}  {r:.3f}   left: book   right: candidate", fill="black")
        S.save(a.sheet or out / "check.png")
        print("并排核对图：", a.sheet or out / "check.png", "——逐张亲眼看过再用")
    return 0


def main():
    ap = argparse.ArgumentParser(description="找彩色原片", formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("match", cmd_match), ("align", cmd_align)):
        p = sub.add_parser(name)
        p.set_defaults(fn=fn)
        p.add_argument("images", help="书里图片所在文件夹")
        p.add_argument("list", help="清单文件")
        p.add_argument("--cache", default="source/web_cache")
        p.add_argument("--delay", type=float, default=2.0, help="同一网站请求间隔秒数")
        p.add_argument("--max", type=int, default=200, help="每个网站本次最多几个请求")
        if name == "match":
            p.add_argument("--min", type=float, default=.55)
            p.add_argument("--top", type=int, default=3)
            p.add_argument("--per-page", type=int, default=30)
        else:
            p.add_argument("--out", default="audit/photos")
            p.add_argument("--sheet")
            p.add_argument("--width", type=int, default=1600, help="输出最大宽度")
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
