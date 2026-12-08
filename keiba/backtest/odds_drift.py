"""買う時点(締切15分前)のオッズが最終オッズとずれる影響のシミュレーション。

買う判断は「ずれたオッズ」で行い、払戻は実際の最終の払戻で計算する。
ずれは対数オッズに正規分布の誤差を足して作る（σ=0.10 なら、オッズがおよそ±10%動くイメージ）。
実際の締切直前の資金は情報を持っていることが多いので、純粋な誤差より悪くなる可能性がある。
"""
import os, sys, json
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from models import RACES, PIL_IDX, FEATS, CLogit, roi_ci
from backtest import payout
LIVE = [FEATS.index(f) for f in ("bwd", "bw", "day_front_x", "day_inner_x", "jky_today")]
Y = {y: [r for r in RACES if r["date"].startswith(y)] for y in ("2024", "2025", "2026")}


def run(cols, sigma, th, seeds=(1, 2, 3)):
    res = []
    for sd in seeds:
        rng = np.random.default_rng(sd)
        per = []
        for test in Y:
            m = MODELS[(tuple(cols), test)]
            for r in Y[test]:
                odds = np.array([x["odds"] for x in r["rows"]])
                o2 = odds * np.exp(rng.normal(0, sigma, len(odds))) if sigma else odds
                inv = 1 / o2
                r2 = dict(r, market=inv / inv.sum())
                p = m.predict(r2)
                c = ret = 0
                for i, x in enumerate(r["rows"]):
                    if p[i] * o2[i] >= th:
                        c += 100; ret += payout(r, "win", [x["no"]])
                per.append((c, ret))
        res.append(roi_ci(per))
    return {"点数(平均)": int(np.mean([x["点数"] for x in res])), "回収率(平均)": round(float(np.mean([x["回収率"] for x in res])), 3)}


MODELS = {}
for name, cols in {"十原則": PIL_IDX, "十原則+直前情報": PIL_IDX + LIVE}.items():
    for test in Y:
        MODELS[(tuple(cols), test)] = CLogit(cols).fit(sum((Y[y] for y in Y if y != test), []))
out = {}
for name, cols in {"十原則": PIL_IDX, "十原則+直前情報": PIL_IDX + LIVE}.items():
    for th in (1.0, 1.1, 1.2):
        for sigma in (0.0, 0.05, 0.10, 0.15, 0.20):
            v = run(cols, sigma, th, seeds=(1,) if sigma == 0 else (1, 2, 3))
            out.setdefault(name, {}).setdefault(f"期待値{th}以上", {})[f"ずれσ={sigma}"] = v
            print(name, th, sigma, v, flush=True)
json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "report_drift.json"), "w"), ensure_ascii=False, indent=1)
