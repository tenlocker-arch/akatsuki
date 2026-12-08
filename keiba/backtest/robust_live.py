"""直前情報（当日の馬場傾向・当日の騎手・馬体重）を足した効果を、年を入れ替えて検証する。"""
import math, os, sys, json
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from models import RACES, PIL_IDX, FEATS, CLogit, bets, roi_ci, pred
LIVE = [FEATS.index(f) for f in ("bwd", "bw", "day_front_x", "day_inner_x", "jky_today")]
SETS = {"十原則": PIL_IDX, "十原則+直前情報": PIL_IDX + LIVE}
Y = {y: [r for r in RACES if r["date"].startswith(y)] for y in ("2024", "2025", "2026")}
plans = [("2026", ["2024", "2025"]), ("2025", ["2024"]), ("2024", ["2025"]), ("2024", ["2025", "2026"])]
out = {}
for test, train in plans:
    tr = sum((Y[y] for y in train), []); te = Y[test]
    row = {}
    for name, cols in SETS.items():
        m = CLogit(cols).fit(tr)
        d = np.array([-math.log(pred(m, r)[r["win"]]) + math.log(r["market"][r["win"]]) for r in te])
        rng = np.random.default_rng(1); bs = [d[rng.integers(0, len(d), len(d))].mean() for _ in range(1000)]
        row[name] = {"予測誤差の差(オッズ比)": round(float(d.mean()), 4), "95%区間": [round(float(x), 4) for x in np.percentile(bs, [2.5, 97.5])],
                     "単勝EV1.0": roi_ci(bets(m, te, "win", 1.0))}
        if name != "十原則":
            row[name]["係数(直前情報)"] = {FEATS[c]: round(float(v), 3) for c, v in zip(cols, m.theta[1:]) if c in LIVE}
    out[f"学習{'+'.join(train)}→検証{test}"] = row
    print(f"学習{'+'.join(train)}→検証{test}", json.dumps(row, ensure_ascii=False))
json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "report_live.json"), "w"), ensure_ascii=False, indent=1)
