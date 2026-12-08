"""実運用モデル（オッズ＋十原則＋直前情報の条件付きロジット）を2024-2026の全レースで学習して書き出す。"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from models import RACES, PIL_IDX, FEATS, CLogit
LIVE = ["bwd", "bw", "day_front_x", "day_inner_x", "jky_today"]
cols = PIL_IDX + [FEATS.index(f) for f in LIVE]
m = CLogit(cols).fit(RACES)
out = {"trained_on": f"JRA平地 {RACES[0]['date']}〜{RACES[-1]['date']} {len(RACES)}レース",
       "feats": [FEATS[c] for c in cols], "a": float(m.theta[0]), "beta": [float(v) for v in m.theta[1:]],
       "mu": [float(v) for v in m.mu], "sd": [float(v) for v in m.sd], "threshold": 1.1}
json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "model_live.json"), "w"), ensure_ascii=False, indent=1)
print(out["a"], dict(zip(out["feats"], [round(b, 3) for b in out["beta"]])))
