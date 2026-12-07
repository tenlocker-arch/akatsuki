"""JRA公式サイトから過去検証用のデータを集めるクローラー。

robots.txt は全ページ許可（2026-12-07 確認）。それでも負荷をかけないよう
2並列・各リクエスト1秒以上の間隔で取得し、取得済みページはキャッシュから再利用する。
取得した生データは cache/ に保存し、リポジトリには含めない（.gitignore）。

使い方:
    python3 crawl_jra.py --from 20261010 --test-from 20261107 --to 20261206
"""
import argparse
import concurrent.futures as cf
import hashlib
import os
import re
import sys
import threading
import time

import requests

BASE = "https://www.jra.go.jp/JRADB/"
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
UA = "Mozilla/5.0 (personal backtest research; low rate)"
MIN_GAP = 1.0  # 1ワーカーあたりの最小間隔（秒）

os.makedirs(CACHE, exist_ok=True)
_local = threading.local()
log_lock = threading.Lock()


def log(*a):
    with log_lock:
        print(time.strftime("%H:%M:%S"), *a, flush=True)


def session():
    if not hasattr(_local, "s"):
        s = requests.Session()
        s.headers["User-Agent"] = UA
        s.verify = os.environ.get("REQUESTS_CA_BUNDLE", "/root/.ccr/ca-bundle.crt")
        _local.s = s
        _local.last = 0.0
    return _local.s


def path_for(kind, cname):
    h = hashlib.md5(cname.encode()).hexdigest()[:10]
    safe = re.sub(r"[^0-9A-Za-z]", "_", cname)
    return os.path.join(CACHE, kind, f"{safe}_{h}.html")


def fetch(page, cname, kind, method="POST"):
    """1ページ取得。キャッシュがあればネットに出ない。失敗は3回まで再試行。"""
    p = path_for(kind, cname)
    if os.path.exists(p) and os.path.getsize(p) > 2000:
        return open(p, encoding="utf-8").read()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    s = session()
    for attempt in range(4):
        wait = MIN_GAP - (time.time() - _local.last)
        if wait > 0:
            time.sleep(wait)
        _local.last = time.time()
        try:
            if method == "POST":
                r = s.post(BASE + page, data={"cname": cname}, timeout=30)
            else:
                r = s.get(BASE + page, params={"CNAME": cname}, timeout=30)
            if r.status_code == 200 and len(r.content) > 2000:
                text = r.content.decode("cp932", errors="ignore")
                with open(p, "w", encoding="utf-8") as f:
                    f.write(text)
                return text
            log("WARN", r.status_code, page, cname)
        except Exception as e:  # ネットワーク断は待って再試行
            log("ERR", type(e).__name__, page, cname)
        time.sleep(3 * (attempt + 1))
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="dfrom", default="20261010")
    ap.add_argument("--test-from", dest="tfrom", default="20261107")
    ap.add_argument("--to", dest="dto", default="20261206")
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()

    top = fetch("accessS.html", "pw01sli00/AF", "list")
    days = sorted(set(re.findall(r"pw01srl10\d{10}(\d{8})/[0-9A-F]{2}", top)))
    day_cnames = sorted(set(m.group(0) for m in re.finditer(r"pw01srl10\d{10}(\d{8})/[0-9A-F]{2}", top)
                            if a.dfrom <= m.group(1) <= a.dto))
    log("開催日ページ", len(day_cnames), "件", days[:1], days[-1:])

    race_cnames = set()
    for dc in day_cnames:
        html = fetch("accessS.html", dc, "day")
        for m in re.finditer(r"pw01sde10\d{12}(\d{8})/[0-9A-F]{2}", html):
            if a.dfrom <= m.group(1) <= a.dto:
                race_cnames.add(m.group(0))
    race_cnames = sorted(race_cnames)
    log("レース", len(race_cnames), "件")

    with cf.ThreadPoolExecutor(a.workers) as ex:
        races = dict(zip(race_cnames, ex.map(lambda c: fetch("accessS.html", c, "race"), race_cnames)))
    log("レース結果ページ取得完了")

    test = [c for c in race_cnames if c[-11:-3] >= a.tfrom]
    odds, horses = [], set()
    for c in test:
        html = races[c]
        m = re.search(r"pw151ou10\d{20}Z/[0-9A-F]{2}", html)
        if m:
            odds.append(m.group(0))
        horses.update(re.findall(r"accessU\.html\?CNAME=(pw01dud\d+/[0-9A-F]{2})", html))
    log("検証対象", len(test), "レース / オッズ", len(odds), "/ 馬", len(horses))

    with cf.ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(lambda c: fetch("accessO.html", c, "odds"), odds))
    log("オッズ取得完了")
    done = 0
    hs = sorted(horses)
    with cf.ThreadPoolExecutor(a.workers) as ex:
        for _ in ex.map(lambda c: fetch("accessU.html", c, "horse", "GET"), hs):
            done += 1
            if done % 200 == 0:
                log("馬ページ", done, "/", len(hs))
    log("完了")


if __name__ == "__main__":
    sys.exit(main())
