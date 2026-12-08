import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from models import RACES, PIL_IDX, FEATS, CLogit, bets, roi_ci
LIVE = [FEATS.index(f) for f in ("bwd", "bw", "day_front_x", "day_inner_x", "jky_today")]
Y = {y: [r for r in RACES if r["date"].startswith(y)] for y in ("2024", "2025", "2026")}
ths = [1.0, 1.05, 1.1, 1.15, 1.2, 1.3]
res = {}
for name, cols in {"十原則": PIL_IDX, "十原則+直前情報": PIL_IDX + LIVE}.items():
    tot = {th: [] for th in ths}
    for test in Y:
        tr = sum((Y[y] for y in Y if y != test), [])
        m = CLogit(cols).fit(tr)
        for th in ths:
            per = bets(m, Y[test], "win", th); tot[th] += per
            res.setdefault(name, {}).setdefault(str(th), {})[test] = roi_ci(per)
    for th in ths:
        res[name][str(th)]["3年合計"] = roi_ci(tot[th])
    print(name)
    for th in ths:
        v = res[name][str(th)]
        print(" ", th, {k: (x["点数"], x["回収率"]) if x else None for k, x in v.items() if k != "3年合計"}, "合計", v["3年合計"])
json.dump(res, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "report_threshold.json"), "w"), ensure_ascii=False, indent=1)
