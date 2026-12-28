#!/usr/bin/env python3
"""有公德心地抓网页和图片。别的脚本 import 它，也可以单独用。

    python webget.py <缓存目录> URL [URL ...]        # 逐个抓，打印状态、大小、缓存文件

出发点：别人的网站不是我们的数据源，不能无限制访问。所以这里把规矩写死，不靠自觉：
- 同一网站同一时刻只有一个请求，间隔至少 --delay 秒（默认 2）；robots.txt 写了更长的 Crawl-delay 就照它。
  几个进程共用一个缓存目录时也互相排队（用锁文件）。
- robots.txt 禁止的路径不抓。
- 抓过的存进缓存，不重复请求。**出错和被限流的结果不进缓存**，也绝不当成“没有”。
- 429、503：按 Retry-After 等，没写就退避（15、60 秒）；再不行就抛 Blocked，这个网站本次运行不再碰。
- 403：抛 Blocked；同一网站连续两次就整站停。不换 UA、不换路径硬闯。其他 4xx 连着五次也停。
- 跳转到别的网站时，按那个网站的 robots.txt 和间隔重新排队。
- 每个网站一次运行最多 --max 个请求（默认 200），到数就停。

    from webget import Fetcher, Blocked, NotFound
    web = Fetcher("source/web_cache", delay=2)
    data = web.get(url)            # bytes；NotFound = 对方明确说没有（404/410）；Blocked = 没查成
UA 只写工具名，不带用户的姓名、邮箱、项目名。
"""
import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from email.utils import parsedate_to_datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
except Exception:
    pass

UA = "book-translation-skill/1.0 (low-rate personal research)"
MAX_WAIT = 180


class NotFound(Exception):
    """对方明确回答没有这个地址（404、410）。"""


class Blocked(Exception):
    """没查成：被限流、被拒绝、robots 不许、到了请求上限。不等于“没有”。"""


def quote(url):
    return urllib.parse.quote(url, safe=":/?=&%#,;@+~!$'()*[]")


class SameHost(urllib.request.HTTPRedirectHandler):
    """跳到别的网站时先停下：那边有自己的 robots.txt 和间隔，要重新排队（短链接常这样跳）。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlparse(newurl).netloc != urllib.parse.urlparse(req.full_url).netloc:
            raise Moved(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Moved(Exception):
    pass


class Fetcher:
    def __init__(self, cache, delay=2.0, max_per_host=200, timeout=30, ua=UA, sleep=time.sleep):
        self.cache = Path(cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.delay, self.max, self.timeout, self.ua, self.sleep = delay, max_per_host, timeout, ua, sleep
        self.robots, self.count, self.refused, self.stopped = {}, {}, {}, {}
        self.opener = urllib.request.build_opener(SameHost)

    # ── 缓存 ──
    def path(self, url):
        return self.cache / hashlib.md5(url.encode()).hexdigest()

    def cached(self, url):
        return self.path(url).exists()

    # ── 同一网站排队 ──
    def _turn(self, host, gap, action):
        safe = "".join(c if c.isalnum() else "_" for c in host)
        lock, stamp = self.cache / f".{safe}.lock", self.cache / f".{safe}.last"
        while True:
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
                break
            except (FileExistsError, PermissionError):
                try:
                    if time.time() - lock.stat().st_mtime > MAX_WAIT + self.timeout + 60:
                        lock.unlink()           # 上一个进程死了留下的锁
                except OSError:
                    pass
                time.sleep(0.2)
        try:
            if stamp.exists():
                left = gap - (time.time() - stamp.stat().st_mtime)
                if left > 0:
                    self.sleep(min(left, MAX_WAIT))
            try:
                return action()
            finally:
                stamp.touch()
        finally:
            lock.unlink(missing_ok=True)

    def _open(self, url):
        req = urllib.request.Request(quote(url), headers={"User-Agent": self.ua})
        with self.opener.open(req, timeout=self.timeout) as r:
            return r.read()

    def _rules(self, scheme, host):
        if host not in self.robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                text = self._turn(host, self.delay, lambda: self._open(f"{scheme}://{host}/robots.txt"))
                rp.parse(text.decode("utf-8", "replace").splitlines())
            except urllib.error.HTTPError as e:
                if e.code in (429, 503):
                    self.stopped[host] = f"连 robots.txt 都被限流（HTTP {e.code}）"
                rp.parse([])                    # 没有 robots.txt：没有额外限制，仍按默认间隔
            except Exception:
                rp.parse([])
            self.robots[host] = rp
        return self.robots[host]

    @staticmethod
    def _retry_after(err):
        v = (err.headers or {}).get("Retry-After")
        if not v:
            return None
        if v.strip().isdigit():
            return int(v)
        try:
            return max(0, parsedate_to_datetime(v).timestamp() - time.time())
        except Exception:
            return None

    def get(self, url, refresh=False, check=None, official_api=False, _hops=0):
        """取一个地址。check(bytes) 可以自己判断“200 但其实是限流页”，返回说明文字就按限流处理。
        official_api：只给网站公开提供、写明允许程序调用的接口用（如维基的 api.php，robots.txt 里的
        禁令针对的是搜索爬虫）。只跳过路径检查，间隔、上限、限流处理照旧。普通网页不要开。"""
        f = self.path(url)
        if f.exists() and not refresh:
            return f.read_bytes()
        u = urllib.parse.urlparse(url)
        host = u.netloc
        rules = self._rules(u.scheme, host)
        if host in self.stopped:
            raise Blocked(f"{host} 本次不再访问：{self.stopped[host]}")
        if not official_api and not rules.can_fetch(self.ua, quote(url)):
            raise Blocked(f"robots.txt 不许抓：{url}")
        gap = max(self.delay, float(rules.crawl_delay(self.ua) or 0))
        why = ""
        for wait in (15, 60, None):
            if self.count.get(host, 0) >= self.max:
                raise Blocked(f"{host} 已到本次上限 {self.max} 个请求")
            self.count[host] = self.count.get(host, 0) + 1
            pause = wait
            try:
                data = self._turn(host, gap, lambda: self._open(url))
                why = check(data) if check else ""
                if not why:
                    self.refused[host] = 0
                    tmp = f.with_suffix(f".{os.getpid()}.tmp")
                    tmp.write_bytes(data)
                    tmp.replace(f)
                    return data
            except Moved as e:
                if _hops >= 3:
                    raise Blocked(f"跳转太多次：{url}") from None
                data = self.get(str(e), refresh, check, official_api, _hops + 1)
                f.write_bytes(data)
                return data
            except urllib.error.HTTPError as e:
                if e.code in (404, 410):
                    raise NotFound(url) from None
                why = f"HTTP {e.code}"
                if e.code in (401, 403):
                    self.refused[host] = self.refused.get(host, 0) + 1
                    if self.refused[host] >= 2:
                        self.stopped[host] = "连续被拒绝"
                    raise Blocked(f"{why}：{url}") from None
                if e.code < 500 and e.code != 429:
                    self.refused[host] = self.refused.get(host, 0) + .4      # 连着五次报错（比如图片链接都失效）也停，别一张张试完
                    if self.refused[host] >= 2:
                        self.stopped[host] = f"连续报错（{why}）"
                    raise Blocked(f"{why}：{url}") from None
                ra = self._retry_after(e)
                if ra is not None and wait is not None:
                    if ra > MAX_WAIT:
                        break                   # 对方要求等很久：不等了，也不闯
                    pause = max(ra, 1)
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                why = f"连不上：{e}"
            if pause is not None:
                self.sleep(pause)
        self.stopped[host] = why
        raise Blocked(f"{why}：{url}（{host} 本次不再访问）")


def main():
    ap = argparse.ArgumentParser(description="有公德心地抓网页", formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("cache")
    ap.add_argument("urls", nargs="+")
    ap.add_argument("--delay", type=float, default=2.0)
    ap.add_argument("--max", type=int, default=200)
    a = ap.parse_args()
    web, bad = Fetcher(a.cache, a.delay, a.max), 0
    for u in a.urls:
        try:
            d = web.get(u)
            print("有", len(d), web.path(u), u)
        except NotFound:
            print("没有", u)
        except Blocked as e:
            bad += 1
            print("没查成", e)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
