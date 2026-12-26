#!/usr/bin/env python3
"""用维基百科批量核对专名和史实：条目在不在、别的语言叫什么、导言怎么说。

    python wiki_lookup.py ko --titles "4·19 혁명|김주열|조봉암" --to en,zh           # 各语言条目名
    python wiki_lookup.py ko --file glossary/names.txt --to en,zh --out glossary/wiki.tsv
    python wiki_lookup.py zh --titles "四一九革命|曹奉岩" --intro 400                 # 看导言

输出每条一行：状态、查询词、实际条目名、各语言条目名、（可选）导言。中文名取大陆简体（zh-cn）写法。
状态只有三种，**不要把第三种当成第二种**：
    有        条目存在（查询词和实际条目名不同，说明是重定向，要看一眼是不是同一个人、同一件事）
    没有      接口正常回答：没有这个条目
    没查成    被限流、超时或报错。过一会儿再跑同一条命令，只会补查这些
结果存在缓存里（默认 glossary/wiki_cache.json），只存前两种，重跑不会重复请求。

踩过的坑：
- 维基的接口限流时，有时回 429，有时回 HTTP 200、正文里是 {"error": {"code": "ratelimited"}} 或 maxlag。
  只看“结果列表是空的”就会误判成“查无此人”。这里两种都识别，按没查成处理。
- 一次请求可以带 50 个条目名（要导言时 20 个），合并成批，不要一个名字请求一次，更不要多线程。
- 接口连着被限流就停手，改天再查，或者用浏览器看几个网页版条目；不要换着法子重试。
- 维基共享资源（Commons）的搜索接口同样会限流，“搜索结果 0”先看有没有报错。
"""
import argparse
import json
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from webget import Blocked, Fetcher, NotFound  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def limited(data):
    """HTTP 200 但正文是报错：返回说明。"""
    try:
        j = json.loads(data)
    except ValueError:
        return "返回的不是 JSON（多半是限流页）"
    if "error" in j:
        return f"接口报错 {j['error'].get('code', '')}"
    return "" if "query" in j or "batchcomplete" in j else "返回里没有 query"


class Wiki:
    def __init__(self, web):
        self.web = web

    def call(self, lang, **k):
        k = {"action": "query", "format": "json", "formatversion": 2, "maxlag": 5, **k}
        url = f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(k)
        return json.loads(self.web.get(url, check=limited, official_api=True))

    def pages(self, lang, titles, **k):
        """返回 {查询词: 页面字典}，处理规范化、重定向和分批续传。"""
        moved, pages, cont = {}, {}, {}
        while True:
            j = self.call(lang, titles="|".join(titles), redirects=1, **k, **cont)
            q = j.get("query", {})
            for x in q.get("normalized", []) + q.get("redirects", []):
                moved[x["from"]] = x["to"]
            for p in q.get("pages", []):
                old = pages.setdefault(p["title"], {})
                for key, v in p.items():
                    old[key] = old.get(key, []) + v if isinstance(v, list) else v
            if "continue" not in j:
                break
            cont = j["continue"]
        out = {}
        for t in titles:
            u, hops = t, 0
            while u in moved and hops < 5:
                u, hops = moved[u], hops + 1
            if u in pages:
                out[t] = pages[u]
        return out


def main():
    ap = argparse.ArgumentParser(description="维基批量核对", formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("lang", help="查询词的语言，如 ko、en、de、zh")
    ap.add_argument("--titles", help="用 | 分隔")
    ap.add_argument("--file", help="每行一个查询词（取第一个制表符之前）")
    ap.add_argument("--to", default="", help="还要哪些语言的条目名，如 en,zh")
    ap.add_argument("--intro", type=int, default=0, help="附导言前多少字")
    ap.add_argument("--cache", default="glossary/wiki_cache.json")
    ap.add_argument("--web-cache", default=None, help="原始返回的缓存目录，默认放在 --cache 旁边的 .web")
    ap.add_argument("--delay", type=float, default=2.0)
    ap.add_argument("--out", help="写成 TSV")
    a = ap.parse_args()
    T = [t.strip() for t in (a.titles or "").split("|") if t.strip()]
    if a.file:
        T += [l.split("\t")[0].strip() for l in Path(a.file).read_text(encoding="utf-8-sig").splitlines() if l.strip() and not l.startswith("#")]
    T = list(dict.fromkeys(T))
    if not T:
        ap.error("给 --titles 或 --file")
    to = [x.strip() for x in a.to.split(",") if x.strip()]
    cf = Path(a.cache)
    cf.parent.mkdir(parents=True, exist_ok=True)
    cache = json.loads(cf.read_text(encoding="utf-8")) if cf.exists() else {}
    key = lambda t: f"{a.lang}:{t}"
    need = lambda r: r is None or (not r.get("missing") and (any(x not in r["to"] for x in to) or (a.intro and "intro" not in r)))
    wiki = Wiki(Fetcher(a.web_cache or cf.parent / ".web", delay=a.delay))
    todo, size, stop = [t for t in T if need(cache.get(key(t)))], 20 if a.intro else 50, ""
    for i in range(0, len(todo), size):
        ch = todo[i:i + size]
        try:
            base = wiki.pages(a.lang, ch, prop="extracts" if a.intro else "info", **({"exintro": 1, "explaintext": 1, "exlimit": 20} if a.intro else {}))
            got = {}
            for t in ch:
                p = base.get(t)
                if p is None:
                    continue                    # 接口没有提到它：算没查成
                r = dict(cache.get(key(t)) or {}, title=p["title"], missing=bool(p.get("missing") or p.get("invalid")))
                r.setdefault("to", {})
                if a.intro:
                    r["intro"] = (p.get("extract") or "").replace("\n", " ")
                got[t] = r
            for lg in to:
                live = [t for t in got if not got[t]["missing"]]
                if live:
                    ll = wiki.pages(a.lang, live, prop="langlinks", lllang=lg, lllimit=500)
                    for t in live:
                        got[t]["to"][lg] = (ll.get(t, {}).get("langlinks") or [{}])[0].get("title", "")
                if lg == "zh":                  # 换成大陆简体写法
                    zs = sorted({got[t]["to"]["zh"] for t in live if got[t]["to"].get("zh")})
                    if zs:
                        v = wiki.pages("zh", zs, prop="info", inprop="varianttitles")
                        for t in live:
                            z = got[t]["to"].get("zh")
                            if z:
                                got[t]["to"]["zh"] = v.get(z, {}).get("varianttitles", {}).get("zh-cn", z)
            for t, r in got.items():
                cache[key(t)] = r
            cf.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding="utf-8")
        except (Blocked, NotFound) as e:
            stop = str(e)
            break
    rows, bad = [["状态", "查询词", "条目名"] + to + (["导言"] if a.intro else [])], 0
    for t in T:
        r = cache.get(key(t))
        if need(r):
            bad += 1
            rows.append(["没查成", t, ""] + [""] * (len(rows[0]) - 3))
        else:
            rows.append(["没有" if r["missing"] else "有", t, "" if r["missing"] else r["title"]] + [r["to"].get(x, "") for x in to]
                        + ([r.get("intro", "")[:a.intro]] if a.intro else []))
    text = "\n".join("\t".join(r) for r in rows)
    print(text)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8", newline="\n")
    if bad:
        print(f"\n{bad} 条没查成，不等于没有。{stop}\n过一会儿再跑同一条命令，只会补查这些。", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
