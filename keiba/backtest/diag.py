"""単勝で良い数字が出たモデルの中身を点検する。"""
import math, sys, os, json
from collections import defaultdict
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from models import RACES, PIL_IDX, ALL_IDX, CLogit, Market, pred, roi_ci
from backtest import payout

name = sys.argv[1] if len(sys.argv) > 1 else "pil"
th = float(sys.argv[2]) if len(sys.argv) > 2 else 1.2
tr = [r for r in RACES if r["date"] < "20260101"]; te = [r for r in RACES if r["date"] >= "20260101"]
m = CLogit(PIL_IDX if name == "pil" else ALL_IDX).fit(tr)
print("係数", m.coefs(), "オッズ指数", round(m.theta[0], 3))
# 対数損失の差の信頼区間（2026）
d = np.array([-math.log(pred(m, r)[r["win"]]) + math.log(r["market"][r["win"]]) for r in te])
rng = np.random.default_rng(1); bs = [d[rng.integers(0, len(d), len(d))].mean() for _ in range(2000)]
print("2026 対数損失の差(モデル-オッズ, マイナスなら改善)", round(d.mean(), 4), np.percentile(bs, [2.5, 97.5]).round(4))
bets = []
for r in te:
    p = pred(m, r)
    for i, x in enumerate(r["rows"]):
        if p[i] * x["odds"] >= th:
            bets.append((r["date"], x["odds"], payout(r, "win", [x["no"]]), p[i], r["market"][i]))
print("点数", len(bets), "的中", sum(1 for b in bets if b[2]), "回収率", round(sum(b[2] for b in bets) / (100 * len(bets)), 3))
band = defaultdict(lambda: [0, 0, 0])
for _, o, ret, _, _ in bets:
    k = "1-5" if o < 5 else "5-10" if o < 10 else "10-20" if o < 20 else "20-50" if o < 50 else "50+"
    band[k][0] += 1; band[k][1] += ret > 0; band[k][2] += ret
print("オッズ帯別 [点数, 的中, 回収率]", {k: [v[0], v[1], round(v[2] / (100 * v[0]), 2)] for k, v in band.items()})
mon = defaultdict(lambda: [0, 0])
for dte, o, ret, _, _ in bets:
    mon[dte[:6]][0] += 100; mon[dte[:6]][1] += ret
print("月別回収率", {k: round(v[1] / v[0], 2) for k, v in sorted(mon.items())})
wins = sorted([b for b in bets if b[2]], key=lambda b: -b[2])[:8]
print("配当の大きい的中", [(b[0], b[1], b[2]) for b in wins])
tot = sum(b[2] for b in bets); top3 = sum(b[2] for b in wins[:3])
print("上位3つの的中を除いた回収率", round((tot - top3) / (100 * len(bets)), 3))
print("モデル確率/市場確率の平均倍率", round(np.mean([b[3] / b[4] for b in bets]), 2))
