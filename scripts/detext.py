#!/usr/bin/env python3
"""擦掉扫描图（封面、封底、地图）上的文字并补回底色，给“去字重排”的封面汉化和图内文字汉化用。

命令行：
    python detext.py <输入图> <输出图> --rect x0,y0,x1,y1 --rule dark:150 [--rect ... --rule red]
                     [--dilate 6] [--bands 4] [--preview 掩膜预览.png]
                     [--keep x0,y0,x1,y1[:规则]] [--crop x0,y0,x1,y1|auto] [--iters 180] [--seed 20261205]
                     [--no-grain] [--donor x0,y0,x1,y1] [--mask-only]

例（封面：标题区的红字和绿字、顶栏的白字和黑字一起擦，社标和照片不动）：
    python detext.py cover_full.png cover_bg_clean.png \\
        --rect 0,215,2287,2265 --rule red --rect 0,215,2287,2265 --rule green:165 \\
        --rect 0,40,2287,215 --rule "light:228|dark:90" \\
        --keep 680,60,1215,215 --keep 0,2260,2287,3125 --dilate 7 --bands 4 --preview _mask.png

- --rect / --rule 成对给出，可以给多对；只给一条 --rule 时所有矩形共用它。坐标是像素（左上 x0,y0，右下 x1,y1）。
- 规则（矩形里哪些像素算字；L 是 R、G、B 的平均亮度，0–255）：
      dark[:T]     L < T，默认 150（浅底上的黑字、深色字）
      light[:T]    L > T，默认 228（深底上的白字）
      red[:D]      R > G + D 且 R > B + D，默认 35
      green[:T]    L < T 且 G >= R 且 G > B + 10，默认 165（底色本身偏绿时靠亮度区分，T 取字和底之间）
      blue[:D]     B > R + D 且 B > G + D，默认 30
      all          整个矩形
      expr:表达式  numpy 表达式，变量 R G B L，例 expr:(R>G+8)&(L<200)
  组合：a+b 两条同时满足，a|b 满足任一条（先算 +，再算 |）。命令行里有 | 时整条规则加引号。
- --dilate：字的掩膜向外扩几个像素（默认 6）。
- --keep x0,y0,x1,y1[:规则]：这些像素不擦，也不当底色来源（社标、照片、伸进标题的手）。不写规则就是整个矩形。
- --bands：把掩膜按水平条带分几块修补（默认按掩膜高度自动定，约 600 像素一块）。
- --preview：输出掩膜预览（原图变暗，红色 = 要擦的，蓝色 = 保留的）。--mask-only 只出预览不修补，先用它调规则。
- --crop：先裁掉扫描件四周的白边（auto 为自动找满版印刷区），之后所有坐标都按裁切后的图算。
- --donor：用取样区的纹理代替随机颗粒（默认不用，见下面的坑）。

在 Python 里用（import detext）：
    img = detext.load("cover_full.png")                     # HxWx3 float64
    m = detext.text_mask(img, (0, 215, 2287, 2265), "red") | detext.text_mask(img, (0, 215, 2287, 2265), "green:165")
    m = detext.dilate(m, 7)
    orig = img.copy()
    detext.inpaint(img, m, exclude=m, iters=180, grain=True, seed=1)
    detext.restore(img, orig, hand_mask, around=(1030, 1980, 1260, 2150))   # 误擦的前景搬回来
    detext.save(img, "cover_bg_clean.png")
  核心函数：text_mask(img, rect, rule)、inpaint(arr, mask, exclude, iters, grain, seed, donor, orig)、
  restore(clean, orig, mask, around)；工具函数：dilate、box_blur、shift、rect_mask、find_trim。
  rule 也可以直接传函数：lambda R, G, B, L: (R > 200) & (B < 80)。

修补方法：先由外向内逐圈取已知邻点的平均值填满掩膜，再做 Jacobi 迭代（掩膜内像素反复取四邻平均）
让补丁平滑地接上周围；最后按掩膜周围一圈底色的颗粒强度（中位绝对偏差）加同样强度的随机噪点，
免得补丁比周围光滑、一眼看出来。随机数种子固定，结果可重复。

这次（小册子封面、封底、地图汉化）踩过的坑：
1. 选区要放宽。字的边缘有抗锯齿、网点和扫描模糊造成的过渡色，阈值卡得太紧、或者不膨胀，
   擦完会留下一圈淡淡的字影。400 dpi 扫描图 dilate 6–7 像素；阈值宁松勿紧。先 --mask-only 看预览。
2. 颗粒用随机噪点，不用取样平铺。从一块干净底纹取样、镜像平铺到补丁上（--donor），
   平铺块之间会出现看得见的接缝和重复图案；按周围颗粒强度加随机噪点反而自然。
3. 大图分水平条带修补（一次处理整张太慢、太占内存）。每块修补时 exclude 必须包含全部文字掩膜：
   只传本块的掩膜，相邻块里还没擦的字会被当成底色来源，接缝处留下一排色点。
   本脚本传的是“全部文字掩膜里还没修补的部分 + 保留区”，已修补好的块可以当来源，接缝更平。
4. 前景物体被误擦（照片里伸进标题区的手指被当成字擦糊了）：先在它周围重新补底色，
   再从原图把前景像素原样搬回来（restore 的 around 参数）。命令行可以事先用 --keep 把前景挡住。
5. 扫描件四周的白边要先裁掉（--crop）。白边留在图上，靠边的字补出来会发白，
   而且实际开本以满版封面的印刷区为准，坐标也应该按裁切后的图量。
6. 照片和底纹交界处的字（压在照片上沿的字脚）：掩膜只擦到交界，照片区用 --keep 挡住，
   否则照片里的深色会被当成字擦掉。
7. 去完字一定放大看：深色底上残留的浅色点、浅底上的灰影，都是阈值或膨胀不够。

依赖 numpy 和 Pillow。
"""
import argparse
import re
import sys

import numpy as np

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

RNG_SEED = 20261205


# ════════════════════════════════════════════════════════════════════
# 基础工具
# ════════════════════════════════════════════════════════════════════
def load(path):
    """读图为 HxWx3 float64（0–255）。"""
    from PIL import Image
    return np.asarray(Image.open(path).convert("RGB")).astype(np.float64)


def save(arr, path, quality=92):
    from PIL import Image
    im = Image.fromarray(np.clip(np.rint(arr), 0, 255).astype(np.uint8))
    if str(path).lower().endswith((".jpg", ".jpeg")):
        im.save(path, quality=quality, optimize=True)
    else:
        im.save(path)


def shift(a, dy, dx):
    """b[y, x] = a[y - dy, x - dx]，越界补 0。"""
    out = np.zeros_like(a)
    h, w = a.shape[:2]
    if abs(dy) >= h or abs(dx) >= w:
        return out
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    out[yd, xd] = a[ys, xs]
    return out


def dilate(m, r):
    """布尔掩膜按圆盘膨胀 r 像素。"""
    if r <= 0:
        return m.copy()
    out = m.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dy * dy + dx * dx <= r * r + r * 0.5:
                out |= shift(m, dy, dx)
    return out


def box_blur(a, r):
    """(2r+1)² 方框均值模糊，边缘按实际像素数归一。"""
    acc = np.zeros_like(a, dtype=np.float64)
    cnt = np.zeros(a.shape[:2], dtype=np.float64)
    one = np.ones(a.shape[:2])
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            acc += shift(a, dy, dx)
            cnt += shift(one, dy, dx)
    return acc / (cnt[..., None] if a.ndim == 3 else cnt)


def rect_mask(shape, rect):
    m = np.zeros(shape[:2], bool)
    x0, y0, x1, y1 = rect
    m[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = True
    return m


def find_trim(arr, white=235, frac=0.5):
    """找满版印刷区（裁掉扫描件四周的白边）：非白像素占比超过 frac 的行、列里最长的连续一段。
    只适合满版印刷的页面（封面、封底、出血照片）；正文页的白边是版心外的页边，不要裁。"""
    dark = arr[..., :3].mean(2) < white

    def run(v):
        best, start, cur = (0, len(v)), None, (0, 0)
        for i, on in enumerate(list(v) + [False]):
            if on and start is None:
                start = i
            elif not on and start is not None:
                if i - start > cur[1] - cur[0]:
                    cur = (start, i)
                start = None
        return cur if cur[1] > cur[0] else best
    y0, y1 = run(dark.mean(1) > frac)
    x0, x1 = run(dark.mean(0) > frac)
    return x0, y0, x1, y1


# ════════════════════════════════════════════════════════════════════
# 选字：text_mask
# ════════════════════════════════════════════════════════════════════
def _atom(name, arg):
    v = None if arg in (None, "") else float(arg)
    if name == "dark":
        t = 150 if v is None else v
        return lambda R, G, B, L: L < t
    if name == "light":
        t = 228 if v is None else v
        return lambda R, G, B, L: L > t
    if name == "red":
        d = 35 if v is None else v
        return lambda R, G, B, L: (R > G + d) & (R > B + d)
    if name == "green":
        t = 165 if v is None else v
        return lambda R, G, B, L: (L < t) & (G >= R) & (G > B + 10)
    if name == "blue":
        d = 30 if v is None else v
        return lambda R, G, B, L: (B > R + d) & (B > G + d)
    if name == "all":
        return lambda R, G, B, L: np.ones(L.shape, bool)
    raise ValueError(f"不认识的规则：{name}")


def rule_fn(rule):
    """把规则（字符串或函数）变成 f(R, G, B, L) -> 布尔数组。字符串写法见模块说明。"""
    if callable(rule):
        return rule
    rule = rule.strip()
    if rule.startswith("expr:"):
        code = compile(rule[5:], "<rule>", "eval")
        return lambda R, G, B, L: np.asarray(eval(code, {"np": np}, dict(R=R, G=G, B=B, L=L)), bool) & np.ones(L.shape, bool)
    ors = []
    for alt in rule.split("|"):
        ands = []
        for term in alt.split("+"):
            name, _, arg = term.strip().partition(":")
            ands.append(_atom(name.strip(), arg.strip()))
        ors.append(ands)

    def f(R, G, B, L):
        out = np.zeros(L.shape, bool)
        for ands in ors:
            m = np.ones(L.shape, bool)
            for a in ands:
                m &= a(R, G, B, L)
            out |= m
        return out
    return f


def text_mask(img, rect, rule):
    """按颜色规则在矩形 rect=(x0, y0, x1, y1) 里选出文字像素，返回和整张图同尺寸的布尔掩膜（矩形外全 False）。
    img：HxWx3 数组（uint8 或 float，0–255）或 PIL 图。rule：字符串（dark:150、red、green:165、light:228|dark:90、
    expr:(R>G+8)&(L<200) ……）或函数 f(R, G, B, L)。"""
    arr = np.asarray(img)
    if arr.ndim == 2:
        arr = np.repeat(arr[..., None], 3, 2)
    H, W = arr.shape[:2]
    x0, y0, x1, y1 = rect
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    m = np.zeros((H, W), bool)
    if x1 <= x0 or y1 <= y0:
        return m
    sub = arr[y0:y1, x0:x1, :3].astype(np.float64)
    R, G, B = sub[..., 0], sub[..., 1], sub[..., 2]
    L = sub.mean(2)
    m[y0:y1, x0:x1] = rule_fn(rule)(R, G, B, L)
    return m


# ════════════════════════════════════════════════════════════════════
# 修补：inpaint、restore
# ════════════════════════════════════════════════════════════════════
def donor_texture(orig, rect, shape, seed):
    """取样区的高频纹理（减去 r=4 的均值模糊），镜像平铺到 shape，随机错位。
    注意：平铺块之间会出现接缝和重复图案，所以 inpaint 默认不用它。"""
    x0, y0, x1, y1 = rect
    d = orig[y0:y1, x0:x1].astype(np.float64)
    hp = d - box_blur(d, 4)
    hp = hp[4:-4, 4:-4]                       # 去掉边缘（模糊在边上不准）
    t = np.concatenate([hp, hp[:, ::-1]], 1)
    t = np.concatenate([t, t[::-1]], 0)
    rng = np.random.default_rng(seed)
    oy, ox = rng.integers(0, t.shape[0]), rng.integers(0, t.shape[1])
    t = np.roll(t, (oy, ox), (0, 1))
    reps = (shape[0] // t.shape[0] + 1, shape[1] // t.shape[1] + 1, 1)
    return np.tile(t, reps)[:shape[0], :shape[1]]


def inpaint(arr, mask, exclude=None, iters=180, grain=True, seed=RNG_SEED, donor=None, orig=None):
    """扩散修补，原地修改 arr（HxWx3 float）。
    mask：要补的像素。exclude：不能当底色来源的像素（没擦的字、保留的前景）；分块修补时必须包含
    全部还没修补的文字掩膜，否则别处的字会被当成底色。iters：Jacobi 迭代次数，补丁越大要越多。
    grain：补完加颗粒。默认按掩膜周围一圈底色的颗粒强度加随机噪点；给了 donor（取样矩形）和
    orig（原图）就改叠取样区的高频纹理——取样平铺会出现接缝，一般不用。"""
    if not mask.any():
        return
    H, W = mask.shape
    ys, xs = np.nonzero(mask)
    y0, y1 = max(0, ys.min() - 8), min(H, ys.max() + 9)
    x0, x1 = max(0, xs.min() - 8), min(W, xs.max() + 9)
    m = mask[y0:y1, x0:x1]
    ex = np.zeros_like(m) if exclude is None else (exclude[y0:y1, x0:x1] & ~m)
    sub = arr[y0:y1, x0:x1].copy()
    src = ~m & ~ex
    val = sub.copy()
    val[m] = 0
    filled = src.copy()
    nb8 = [(dy, dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if (dy, dx) != (0, 0)]
    # 1) 由外向内逐圈填：每圈取已填邻点的平均
    while True:
        todo = m & ~filled
        if not todo.any():
            break
        f = filled.astype(np.float64)
        s = np.zeros_like(val)
        c = np.zeros(m.shape)
        for dy, dx in nb8:
            s += shift(val * f[..., None], dy, dx)
            c += shift(f, dy, dx)
        front = todo & (c > 0)
        if not front.any():
            break                       # 剩下的像素四周全是 exclude，补不到
        val[front] = s[front] / c[front][:, None]
        filled |= front
    # 2) Jacobi 迭代：掩膜内取四邻平均（exclude 像素不参与）
    w = (~ex).astype(np.float64)
    nb4 = [(-1, 0), (1, 0), (0, -1), (0, 1)]
    c = sum(shift(w, dy, dx) for dy, dx in nb4)
    c[c == 0] = 1
    for _ in range(iters):
        vw = val * w[..., None]
        s = shift(vw, -1, 0) + shift(vw, 1, 0) + shift(vw, 0, -1) + shift(vw, 0, 1)
        val[m] = (s / c[..., None])[m]
    # 3) 颗粒
    if grain and donor is not None and orig is not None:
        val[m] += donor_texture(orig, donor, m.shape, seed)[m]
    elif grain:
        ring = dilate(m, 6) & src
        if ring.sum() > 30:
            resid = (sub - box_blur(sub, 2))[ring]
            med = np.median(resid, 0)
            sd = 1.4826 * np.median(np.abs(resid - med), 0) * 1.1
            rng = np.random.default_rng(seed)
            nz = rng.normal(0, 1, sub.shape)
            nz = box_blur(nz, 1)
            nz /= nz.std() + 1e-9
            val[m] += (nz * sd)[m]
    arr[y0:y1, x0:x1][m] = val[m]


def restore(clean, orig, mask, around=None, iters=200, grain=True, seed=RNG_SEED + 99):
    """把原图里被误擦的前景像素搬回来，原地修改 clean。
    mask：前景像素（布尔数组，通常用 text_mask 按颜色从原图选出，再 dilate 1）。
    around：可选，前景周围要重新补底色的范围（矩形或布尔掩膜）。前一次修补把前景当成字抹糊了，
    周围一圈带着前景的颜色，先用底色重补（exclude=前景），再把前景原样搬回。"""
    if around is not None:
        am = rect_mask(mask.shape, around) if isinstance(around, (tuple, list)) else around
        inpaint(clean, am & ~mask, exclude=mask, iters=iters, grain=grain, seed=seed)
    clean[mask] = orig[mask]


# ════════════════════════════════════════════════════════════════════
# 命令行
# ════════════════════════════════════════════════════════════════════
def parse_rect(s):
    m = re.fullmatch(r"\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*", s)
    if not m:
        raise argparse.ArgumentTypeError(f"矩形写成 x0,y0,x1,y1：{s}")
    return tuple(int(v) for v in m.groups())


def parse_keep(s):
    m = re.fullmatch(r"\s*(-?\d+\s*,\s*-?\d+\s*,\s*-?\d+\s*,\s*-?\d+)\s*(?::(.+))?", s)
    if not m:
        raise argparse.ArgumentTypeError(f"--keep 写成 x0,y0,x1,y1 或 x0,y0,x1,y1:规则：{s}")
    return parse_rect(m.group(1)), (m.group(2) or "all")


def preview(arr, mask, keep, path, width=1400):
    from PIL import Image
    base = arr * 0.45 + 255 * 0.15
    base[mask] = [235, 30, 30]
    base[keep & ~mask] = base[keep & ~mask] * 0.5 + np.array([40, 90, 230]) * 0.5
    im = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    im.save(path)


def main():
    ap = argparse.ArgumentParser(description="擦掉扫描图上的文字并补回底色")
    ap.add_argument("src", help="输入图")
    ap.add_argument("out", help="输出图（.png 或 .jpg）")
    ap.add_argument("--rect", type=parse_rect, action="append", default=[], help="文字所在矩形 x0,y0,x1,y1，可多次")
    ap.add_argument("--rule", action="append", default=[], help="和 --rect 成对的选字规则，可多次")
    ap.add_argument("--keep", type=parse_keep, action="append", default=[], help="不擦也不当底色来源：x0,y0,x1,y1[:规则]")
    ap.add_argument("--dilate", type=int, default=6, help="掩膜外扩像素，默认 6")
    ap.add_argument("--keep-dilate", type=int, default=1, help="保留区外扩像素，默认 1")
    ap.add_argument("--bands", type=int, default=0, help="分几条水平条带修补，默认按约 600 像素一块")
    ap.add_argument("--iters", type=int, default=180, help="Jacobi 迭代次数，默认 180")
    ap.add_argument("--seed", type=int, default=RNG_SEED)
    ap.add_argument("--no-grain", action="store_true", help="不加颗粒（纯色底、线稿用）")
    ap.add_argument("--donor", type=parse_rect, help="用这块取样区的纹理当颗粒（会有接缝，一般不用）")
    ap.add_argument("--crop", help="先裁切：x0,y0,x1,y1 或 auto（找满版印刷区）")
    ap.add_argument("--preview", help="掩膜预览图")
    ap.add_argument("--mask-only", action="store_true", help="只出预览，不修补")
    a = ap.parse_args()

    if not a.rect:
        ap.error("至少给一个 --rect")
    if len(a.rule) == 1:
        rules = a.rule * len(a.rect)
    elif len(a.rule) == len(a.rect):
        rules = a.rule
    else:
        ap.error(f"--rect 有 {len(a.rect)} 个，--rule 有 {len(a.rule)} 条：要么成对给，要么只给一条共用")

    arr = load(a.src)
    if a.crop:
        box = find_trim(arr) if a.crop == "auto" else parse_rect(a.crop)
        x0, y0, x1, y1 = box
        arr = arr[y0:y1, x0:x1].copy()
        print(f"裁切 {box} → {arr.shape[1]}×{arr.shape[0]}（之后坐标都按裁切后的图）")
    orig = arr.copy()
    H, W = arr.shape[:2]

    mask = np.zeros((H, W), bool)
    for rect, rule in zip(a.rect, rules):
        m = text_mask(arr, rect, rule)
        print(f"矩形 {rect} 规则 {rule}：选中 {int(m.sum())} 像素")
        mask |= m
    mask = dilate(mask, a.dilate)
    keep = np.zeros((H, W), bool)
    for rect, rule in a.keep:
        keep |= text_mask(arr, rect, rule)
    keep = dilate(keep, a.keep_dilate)
    mask &= ~keep
    print(f"要修补 {int(mask.sum())} 像素（{mask.mean():.1%}），保留 {int(keep.sum())} 像素")
    if a.preview:
        preview(arr, mask, keep, a.preview)
        print("掩膜预览：", a.preview)
    if a.mask_only:
        return
    if not mask.any():
        print("掩膜为空，原图照存")
        save(arr, a.out)
        return

    rows = np.nonzero(mask.any(1))[0]
    top, bot = int(rows.min()), int(rows.max()) + 1
    n = a.bands or max(1, round((bot - top) / 600))
    edges = np.linspace(top, bot, n + 1).round().astype(int)
    done = np.zeros_like(mask)
    for i in range(n):
        band = mask.copy()
        band[:edges[i]] = False
        band[edges[i + 1]:] = False
        # 关键：exclude 要包含全部还没修补的文字掩膜（相邻块里的字不能当底色来源）
        inpaint(arr, band, exclude=(mask & ~done) | keep, iters=a.iters, grain=not a.no_grain,
                seed=a.seed + i, donor=a.donor, orig=orig if a.donor else None)
        done |= band
        print(f"条带 {i + 1}/{n}（y {edges[i]}–{edges[i + 1]}）补完")
    save(arr, a.out)
    print("输出：", a.out)


if __name__ == "__main__":
    main()
