"""年単位の過去データを集めるクローラー（crawl_jra.py の fetch を再利用）。

種: 手元の競走馬ページの戦歴に載っているレースへのリンク。
各レースページには同じ開催日の全レースと、同じ週の他場の開催日ページへのリンクがあるので、
それをたどって期間内の全レースを集める。2024年以降はオッズページも取る。

使い方:
    python3 crawl_years.py --from 20230101 --odds-from 20240101 --to 20261206 --workers 4
"""
import argparse
import concurrent.futures as cf
import glob
import re

from crawl_jra import CACHE, fetch, log

RACE = re.compile(r"pw01sde10\d{20}/[0-9A-F]{2}")
DAY = re.compile(r"pw01srl10\d{18}/[0-9A-F]{2}")
ODDS = re.compile(r"pw151ou10\d{20}Z/[0-9A-F]{2}")
race_date = lambda c: c[21:29]
day_date = lambda c: c[19:27]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="dfrom", default="20230101")
    ap.add_argument("--odds-from", dest="ofrom", default="20240101")
    ap.add_argument("--to", dest="dto", default="20261206")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    inr = lambda d: a.dfrom <= d <= a.dto

    seeds = set()
    for p in glob.glob(f"{CACHE}/horse/*.html") + glob.glob(f"{CACHE}/race/*.html"):
        seeds.update(c for c in RACE.findall(open(p, encoding="utf-8").read()) if inr(race_date(c)))
    seen_r, seen_d = set(seeds), set()
    frontier = sorted(seeds)
    log("種のレース", len(frontier))
    pages = {}
    with cf.ThreadPoolExecutor(a.workers) as ex:
        rnd = 0
        while frontier:
            rnd += 1
            new_days = set()
            for i, (c, html) in enumerate(zip(frontier, ex.map(lambda c: fetch("accessS.html", c, "race"), frontier))):
                pages[c] = len(html) > 0
                for r in RACE.findall(html):
                    if inr(race_date(r)) and r not in seen_r:
                        seen_r.add(r); new_days.add(("race", r))
                for d in DAY.findall(html):
                    if inr(day_date(d)) and d not in seen_d:
                        seen_d.add(d); new_days.add(("day", d))
                if (i + 1) % 500 == 0:
                    log(f"第{rnd}巡 レース", i + 1, "/", len(frontier), "累計発見", len(seen_r))
            days = sorted(c for k, c in new_days if k == "day")
            nxt = set(c for k, c in new_days if k == "race")
            for html in ex.map(lambda c: fetch("accessS.html", c, "day"), days):
                for r in RACE.findall(html):
                    if inr(race_date(r)) and r not in seen_r:
                        seen_r.add(r); nxt.add(r)
            frontier = sorted(nxt)
            log(f"第{rnd}巡 終了 次の巡", len(frontier), "件 / 開催日ページ", len(days), "/ 累計レース", len(seen_r))

        odds = []
        for c in sorted(seen_r):
            if race_date(c) >= a.ofrom:
                html = fetch("accessS.html", c, "race")  # キャッシュから読むだけ
                if "障害" in html[html.find('class="cell course"'):html.find('class="cell course"') + 300]:
                    continue
                m = ODDS.search(html)
                if m:
                    odds.append(m.group(0))
        log("オッズページ", len(odds), "件を取得")
        for i, _ in enumerate(ex.map(lambda c: fetch("accessO.html", c, "odds"), odds)):
            if (i + 1) % 500 == 0:
                log("オッズ", i + 1, "/", len(odds))
    log("完了 レース", len(seen_r))


if __name__ == "__main__":
    main()
