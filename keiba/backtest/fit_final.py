"""ツールに載せる最終モデル（オッズ+十原則の条件付きロジット）を2024-2026の全レースで学習して書き出す。"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from models import RACES, PIL_IDX, FEATS, CLogit
m = CLogit(PIL_IDX).fit(RACES)
keys = [FEATS[i][2:] for i in PIL_IDX]
out = {"trained_on": f"JRA平地 {RACES[0]['date']}〜{RACES[-1]['date']} {len(RACES)}レース",
       "a": round(float(m.theta[0]), 4),
       "beta": {k: round(float(b), 4) for k, b in zip(keys, m.theta[1:])},
       "mu": {k: round(float(v), 3) for k, v in zip(keys, m.mu)},
       "sd": {k: round(float(v), 3) for k, v in zip(keys, m.sd)}}
json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "model_jra.json"), "w"), ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False))
