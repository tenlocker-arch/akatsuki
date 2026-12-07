"""結果ページだけで出せる4年分の分析: 人気順ごとの単勝・複勝回収率と、人気順フォーメーションの回収率。"""
import glob
import itertools
import json
import os
import re
import sys
from collections import defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from parse_jra import CACHE, parse_race  # noqa: E402
from exotics import formation, pay  # noqa: E402


def ci(per, B=2000, seed=5):
    c = np.array([a for a, _ in per], float); r = np.array([b for _, b in per], float)
    if c.sum() == 0:
        return None
    idx = np.random.default_rng(seed).integers(0, len(per), (B, len(per)))
    bs = r[idx].sum(1) / np.maximum(c[idx].sum(1), 1)
    return {"点数": int(c.sum() / 100), "回収率": round(float(r.sum() / c.sum()), 3),
            "95%区間": [round(float(x), 3) for x in np.percentile(bs, [2.5, 97.5])]}


def main():
    races = []
    for p in glob.glob(f"{CACHE}/race/*.html"):
        r = parse_race(p)
        if not r or "障害" in r["dir"]:
            continue
        run = [x for x in r["runners"] if x["status"] not in ("取消", "除外") and x["pop"]]
        if len(run) >= 5 and r["pay"].get("単勝"):
            r["run"] = run
            races.append(r)
    races.sort(key=lambda r: r["date"])
    rep = {"レース数": len(races), "期間": f'{races[0]["date"]}〜{races[-1]["date"]}'}
    groups = [(1, 1), (2, 2), (3, 3), (4, 5), (6, 8), (9, 12), (13, 18)]
    for kind, key in (("win", "単勝"), ("place", "複勝")):
        tab = {}
        for lo, hi in groups:
            per = []
            for r in races:
                c = ret = 0
                for x in r["run"]:
                    if lo <= x["pop"] <= hi:
                        c += 100
                        k = "単勝" if kind == "win" else "複勝"
                        for combo, yen in r["pay"].get(k, []):
                            if re.findall(r"\d+", combo) == [str(x["no"])]:
                                ret += yen
                per.append((c, ret))
            tab[f"{lo}番人気" if lo == hi else f"{lo}〜{hi}番人気"] = ci(per)
        rep[f"人気順ごとの{key}回収率"] = tab
    # 年ごとの1番人気と9番人気以下
    by_year = defaultdict(list)
    for r in races:
        by_year[r["date"][:4]].append(r)
    rep["年ごとの単勝回収率(1番人気 / 9番人気以下)"] = {}
    for y, rs in sorted(by_year.items()):
        out = []
        for cond in (lambda p: p == 1, lambda p: p >= 9):
            per = []
            for r in rs:
                c = ret = 0
                for x in r["run"]:
                    if cond(x["pop"]):
                        c += 100
                        ret += next((yen for combo, yen in r["pay"]["単勝"] if re.findall(r"\d+", combo) == [str(x["no"])]), 0)
                per.append((c, ret))
            out.append(ci(per)["回収率"])
        rep["年ごとの単勝回収率(1番人気 / 9番人気以下)"][y] = out
    # 人気順で組む馬単・3連単（モデル無し。人気順＝市場の評価順）
    strat = {}
    for r in races:
        o = [x["no"] for x in sorted(r["run"], key=lambda x: x["pop"])]
        s = {
            "馬単 1人気→2〜4人気": ("umatan", formation("umatan", o[:1], o[1:4])),
            "3連単 1人気→2,3人気→2〜5人気": ("tri", formation("tri", o[:1], o[1:3], o[1:5])),
            "3連単 1〜3人気BOX": ("tri", formation("tri", o[:3], o[:3], o[:3])),
            "3連単 1〜4人気BOX": ("tri", formation("tri", o[:4], o[:4], o[:4])),
            "3連単 1〜5人気BOX": ("tri", formation("tri", o[:5], o[:5], o[:5])),
            "3連単 1人気→相手4頭→相手4頭": ("tri", formation("tri", o[:1], o[1:5], o[1:5])),
            "3連単 6〜9人気BOX(穴だけ)": ("tri", formation("tri", o[5:9], o[5:9], o[5:9])),
            "3連単 1人気→6〜9人気→6〜9人気": ("tri", formation("tri", o[:1], o[5:9], o[5:9])),
            "3連複 1人気軸 2〜6人気": ("trio", [(o[0], a, b) for a, b in itertools.combinations(o[1:6], 2)]),
            "3連複 6〜10人気BOX(穴だけ)": ("trio", list(itertools.combinations(o[5:10], 3))),
        }
        for name, (kind, tickets) in s.items():
            ret = sum(pay(r, kind, list(t)) for t in tickets)
            strat.setdefault(name, []).append((100 * len(tickets), ret))
    rep["人気順フォーメーションの回収率(4年)"] = {k: ci(v) for k, v in strat.items()}
    json.dump(rep, open(os.path.join(HERE, "report_popularity.json"), "w"), ensure_ascii=False, indent=1)
    print(json.dumps(rep, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
