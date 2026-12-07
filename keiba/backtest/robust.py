"""十原則(再学習)×単勝 期待値1以上 の頑健性チェック: 年を入れ替えて検証する。"""
import sys, os, math
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from models import RACES, PIL_IDX, CLogit, bets, roi_ci, pred
Y = {y: [r for r in RACES if r["date"].startswith(y)] for y in ("2024", "2025", "2026")}
plans = [("2024", ["2025"]), ("2025", ["2024"]), ("2026", ["2024", "2025"]), ("2026", ["2025"]), ("2024", ["2025", "2026"])]
for test, train in plans:
    tr = sum((Y[y] for y in train), []); te = Y[test]
    m = CLogit(PIL_IDX).fit(tr)
    d = np.array([-math.log(pred(m, r)[r["win"]]) + math.log(r["market"][r["win"]]) for r in te])
    w = roi_ci(bets(m, te, "win", 1.0)); p = roi_ci(bets(m, te, "place", 1.05))
    print(f"学習{'+'.join(train)} → 検証{test}: 予測誤差の差 {d.mean():+.4f} / 単勝EV1.0 {w} / 複勝EV1.05 {p}")
