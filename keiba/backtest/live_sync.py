"""実運用の記録を、ツール画面（アーティファクトのデータベース）に載せる形にまとめる。

判断の記録（KEIBA_STORE/live_log.jsonl）とレース結果から、
  days/<YYYYMMDD>  その日の全レース（判断時のオッズ・勝率・期待値・買い目・結果・ツール用CSV）
  summary/all      全体の集計（判断時点ごとの回収率、オッズのずれ、予測誤差、開催日の一覧）
を JSON ファイルにして data/db_out/ に書き出す。書き込みは Claude が db_write_files で行う。
レース結果は data/results_cache.json に保存し、JRAの一覧から消えた後も使えるようにする。
"""
import datetime as dt
import json
import math
import os
import sys
from collections import defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import live  # noqa: E402

OUT = os.path.join(HERE, "data", "db_out")
RCACHE = os.path.join(HERE, "data", "results_cache.json")
WEEK = "月火水木金土日"
BANDS = [(1, 5), (5, 10), (10, 30), (30, 100), (100, 1e9)]


def band_label(lo, hi):
    return f"{lo}倍以上" if hi > 1e8 else f"{lo}〜{hi}倍"


def load_results(keys):
    cache = json.load(open(RCACHE)) if os.path.exists(RCACHE) else {}
    need = [k for k in keys if k not in cache]
    if need:
        lst = live.live_fetch("accessS.html", "pw01sli00/AF")
        tmp = {}
        for k in need:
            d, v, r = k.split("_")
            rs = live.result_of({"date": d, "venue": v, "R": int(r)}, lst, tmp)
            if rs:
                cache[k] = {"order": rs["order"], "pay": {str(a): b for a, b in rs["pay"].items()},
                            "final": {str(a): b for a, b in rs["final"].items()},
                            "names": {str(a): b for a, b in rs["names"].items()},
                            "places": {str(a): b for a, b in rs["places"].items()}}
        json.dump(cache, open(RCACHE, "w"), ensure_ascii=False)
    return cache


def main():
    logs = [l for l in live.load_logs(unique=True) if "障害" not in l.get("name", "")]
    races = defaultdict(dict)
    for l in logs:
        races[(l["date"], l["venue"], l["R"])][l.get("lead") or 0] = l
    keys = [f"{d}_{v}_{r}" for d, v, r in races]
    results = load_results(keys)

    days = defaultdict(list)
    stats = defaultdict(lambda: {"races": 0, "picks": 0, "hits": 0, "cost": 0, "ret": 0, "skip": 0,
                                 "drift": [], "band": defaultdict(list), "ll": [[], [], []]})
    bets = []
    for (d, v, R), by in sorted(races.items(), key=lambda t: (t[0][0], min(x.get("post") or "99" for x in t[1].values()))):
        key = f"{d}_{v}_{R}"
        res = results.get(key)
        leads = sorted(by, reverse=True)
        last = by[leads[-1]]
        nos = sorted({x["no"] for l in by.values() for x in l["rows"]})
        names = {}
        for l in by.values():
            for x in l["rows"]:
                if x.get("name"):
                    names[x["no"]] = x["name"]
        if res:
            for n in nos:
                names.setdefault(n, res["names"].get(str(n), ""))
        race = {"key": f"{v}{R}", "venue": v, "R": R, "name": last.get("name", ""), "post": last.get("post", ""),
                "surface": last.get("surface", ""), "dist": last.get("dist", 0), "going": last.get("going", ""),
                "bias": last.get("bias", ""), "horses": [{"no": n, "name": names.get(n, "")} for n in nos],
                "leads": {}, "picks": {}, "csv": next((by[L].get("csv") for L in reversed(leads) if by[L].get("csv")), "")}
        for L in leads:
            l = by[L]
            m = {x["no"]: x for x in l["rows"]}
            race["leads"][str(L)] = {"at": l["logged_at"][11:16],
                                     "odds": [m[n]["odds"] if n in m else None for n in nos],
                                     "p": [round(m[n]["p"], 4) if n in m else None for n in nos],
                                     "ev": [round(m[n]["ev"], 3) if n in m else None for n in nos]}
            race["picks"][str(L)] = l["picks"]
        if res:
            race["result"] = {"order": res["order"], "win": res["pay"],
                              "final": [res["final"].get(str(n)) for n in nos],
                              "place": [res["places"].get(str(n)) for n in nos]}
        days[d].append(race)

        # 集計
        for L in leads:
            l = by[L]
            s = stats[str(L)]
            s["races"] += 1
            s["skip"] += not l["picks"]
            if not res:
                continue
            for no in l["picks"]:
                y = res["pay"].get(str(no), 0)
                s["picks"] += 1; s["cost"] += 100; s["ret"] += y; s["hits"] += y > 0
                bets.append({"date": d, "race": f"{v}{R}", "lead": L, "no": no, "name": names.get(no, ""),
                             "odds": next(x["odds"] for x in l["rows"] if x["no"] == no), "pay": y})
            o = np.array([x["odds"] for x in l["rows"]])
            fin = np.array([res["final"].get(str(x["no"])) or np.nan for x in l["rows"]], dtype=float)
            ok = ~np.isnan(fin)
            for oi, fi in zip(o[ok], fin[ok]):
                s["drift"].append(math.log(fi / oi))
                b = next(i for i, (lo, hi) in enumerate(BANDS) if lo <= oi < hi)
                s["band"][b].append(math.log(fi / oi))
            if res["order"] and ok.all():
                w = [x["no"] for x in l["rows"]].index(res["order"][0]) if res["order"][0] in [x["no"] for x in l["rows"]] else None
                if w is not None:
                    m = (1 / o) / (1 / o).sum(); mf = (1 / fin) / (1 / fin).sum()
                    s["ll"][0].append(-math.log(l["rows"][w]["p"])); s["ll"][1].append(-math.log(m[w])); s["ll"][2].append(-math.log(mf[w]))

    os.makedirs(OUT, exist_ok=True)
    for f in os.listdir(OUT):
        os.remove(os.path.join(OUT, f))
    manifest = []
    day_list = []
    for d, rs in sorted(days.items()):
        wd = WEEK[dt.date(int(d[:4]), int(d[4:6]), int(d[6:])).weekday()]
        label = f"{int(d[4:6])}/{int(d[6:])}（{wd}）"
        doc = {"date": d, "label": label, "races": rs}
        path = os.path.join(OUT, f"day_{d}.json")
        json.dump(doc, open(path, "w"), ensure_ascii=False, separators=(",", ":"))
        manifest.append({"path": f"days/{d}", "file": path, "bytes": os.path.getsize(path)})
        picks = sum(len(r["picks"].get(min(r["picks"], key=int), [])) for r in rs if r["picks"])
        day_list.append({"date": d, "label": label, "races": len(rs), "picks": picks})

    now = dt.datetime.now(live.JST)
    summary = {"updated": now.strftime("%Y/%m/%d %H:%M"), "days": day_list, "leads": {}, "bets": bets,
               "rule": {"th": 1.1, "model": live.MODEL.get("trained_on", "")}}
    for L, s in sorted(stats.items(), key=lambda t: -int(t[0])):
        summary["leads"][L] = {
            "races": s["races"], "picks": s["picks"], "hits": s["hits"], "cost": s["cost"], "ret": s["ret"],
            "roi": round(s["ret"] / s["cost"], 3) if s["cost"] else None,
            "skip": round(s["skip"] / s["races"], 3) if s["races"] else None,
            "sigma": round(float(np.std(s["drift"])), 3) if s["drift"] else None,
            "bands": [{"band": band_label(*BANDS[i]), "n": len(v), "move": round(float(np.exp(np.mean(v)) - 1), 3),
                       "sigma": round(float(np.std(v)), 3)} for i, v in sorted(s["band"].items())],
            "loss": {"model": round(float(np.mean(s["ll"][0])), 4) if s["ll"][0] else None,
                     "odds": round(float(np.mean(s["ll"][1])), 4) if s["ll"][1] else None,
                     "final": round(float(np.mean(s["ll"][2])), 4) if s["ll"][2] else None,
                     "n": len(s["ll"][0])},
        }
    path = os.path.join(OUT, "summary.json")
    json.dump(summary, open(path, "w"), ensure_ascii=False, separators=(",", ":"))
    manifest.append({"path": "summary/all", "file": path, "bytes": os.path.getsize(path)})
    json.dump(manifest, open(os.path.join(OUT, "manifest.json"), "w"), ensure_ascii=False, indent=1)
    for m in manifest:
        print(m["path"], m["bytes"], "bytes")


if __name__ == "__main__":
    main()
