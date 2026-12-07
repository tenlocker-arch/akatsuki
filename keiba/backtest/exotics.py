"""馬単・3連単を軸にした買い方の検証。

モデルの勝率で馬を順位付けし、フォーメーションを組んで実際の払戻金で回収率を出す。
買い方とレースの絞り込みの組み合わせは「2024で学習したモデル × 2025の成績」で1つ選び、
その組み合わせを「2024-2025で学習したモデル × 2026」で検証する（2026には一切合わせない）。
"""
import itertools
import json
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from models import GBM, PIL_IDX, ALL_IDX, RACES, CLogit, Market, pred, roi_ci  # noqa: E402

KEY = {"win": "単勝", "umaren": "馬連", "umatan": "馬単", "trio": "3連複", "tri": "3連単", "wide": "ワイド"}
ORDERED = {"umatan", "tri"}


def pay(r, kind, nums):
    want = list(nums) if kind in ORDERED else sorted(nums)
    for combo, yen in r["pay"].get(KEY[kind], []):
        got = [int(v) for v in re.findall(r"\d+", combo)]
        if (got if kind in ORDERED else sorted(got)) == want:
            return yen
    return 0


def formation(kind, firsts, seconds, thirds=None):
    out = []
    if kind in ("umatan",):
        for a in firsts:
            for b in seconds:
                if a != b:
                    out.append((a, b))
    else:
        for a in firsts:
            for b in seconds:
                for c in thirds:
                    if len({a, b, c}) == 3:
                        out.append((a, b, c))
    return list(dict.fromkeys(out))


def strategies(o, axis_ana):
    """o: 勝率順の馬インデックス。axis_ana: 期待値が最も高い10倍以上の馬（なければ None）。"""
    s = {
        "馬連 ◎-○▲△": ("umaren", [(o[0], x) for x in o[1:4]]),
        "3連複 ◎軸 相手5頭": ("trio", [(o[0], a, b) for a, b in itertools.combinations(o[1:6], 2)]),
        "馬単 ◎→○▲△": ("umatan", formation("umatan", [o[0]], o[1:4])),
        "馬単 ◎⇄○▲": ("umatan", [t for t in formation("umatan", o[:3], o[:3]) if o[0] in t]),
        "3連単 ◎→○▲→○▲△△": ("tri", formation("tri", [o[0]], o[1:3], o[1:5])),
        "3連単 ◎→○▲△→○▲△": ("tri", formation("tri", [o[0]], o[1:4], o[1:4])),
        "3連単 ◎→相手4頭→相手4頭": ("tri", formation("tri", [o[0]], o[1:5], o[1:5])),
        "3連単 ◎○→◎○▲→◎○▲△△": ("tri", formation("tri", o[:2], o[:3], o[:5])),
        "3連単 ◎2着固定 ○▲△→◎→○▲△△": ("tri", formation("tri", o[1:4], [o[0]], o[1:5])),
        "3連単 上位4頭BOX": ("tri", formation("tri", o[:4], o[:4], o[:4])),
        "3連単 上位5頭BOX": ("tri", formation("tri", o[:5], o[:5], o[:5])),
    }
    a = axis_ana
    top = [x for x in o if x != a]
    s["3連単 穴軸→上位3頭→上位5頭"] = ("tri", formation("tri", [a], top[:3], top[:5]) if a is not None else [])
    s["3連単 上位3頭→穴軸→上位5頭"] = ("tri", formation("tri", top[:3], [a], top[:5]) if a is not None else [])
    s["馬単 穴軸⇄上位3頭"] = ("umatan", formation("umatan", [a], top[:3]) + formation("umatan", top[:3], [a]) if a is not None else [])
    s["3連複 穴軸 相手上位5頭"] = ("trio", [(a, x, y) for x, y in itertools.combinations(top[:5], 2)] if a is not None else [])
    return s


FILTERS = {
    "全レース": lambda p, n: True,
    "◎の勝率25%以上": lambda p, n: p.max() >= 0.25,
    "◎の勝率15%未満(混戦)": lambda p, n: p.max() < 0.15,
    "12頭以上": lambda p, n: n >= 12,
}


def run(model, races):
    """{(買い方, 絞り込み): [(投資, 回収), ...]} を返す。レースを買わない時は (0, 0)。"""
    acc = {}
    for r in races:
        p = pred(model, r)
        n = len(r["rows"])
        o = list(np.argsort(-p))
        ev = p * np.array([x["odds"] for x in r["rows"]])
        ana = [i for i in o if r["rows"][i]["odds"] >= 10]
        axis = max(ana, key=lambda i: ev[i]) if ana else None
        strat = strategies(o, axis)
        nums = [x["no"] for x in r["rows"]]
        for fname, cond in FILTERS.items():
            ok = cond(p, n)
            for sname, (kind, tickets) in strat.items():
                lst = acc.setdefault((sname, fname), [])
                if not ok or not tickets:
                    lst.append((0, 0)); continue
                c = 100 * len(tickets)
                ret = sum(pay(r, kind, [nums[i] for i in t]) for t in tickets)
                lst.append((c, ret))
    return acc


def main():
    tr = [r for r in RACES if r["date"] < "20260101"]
    te = [r for r in RACES if r["date"] >= "20260101"]
    tr24 = [r for r in tr if r["date"] < "20250101"]
    va25 = [r for r in tr if r["date"] >= "20250101"]
    gb_iter = GBM().fit(tr24, valid=va25).n_iter
    specs = {
        "オッズそのまま": (Market(), Market()),
        "オッズ+十原則(再学習)": (CLogit(PIL_IDX).fit(tr24), CLogit(PIL_IDX).fit(tr)),
        "オッズ+全特徴量(条件付きロジット)": (CLogit(ALL_IDX).fit(tr24), CLogit(ALL_IDX).fit(tr)),
        "LightGBM(全特徴量+オッズ)": (GBM(gb_iter).fit(tr24), GBM(gb_iter).fit(tr)),
    }
    rep = {}
    for name, (mv, mt) in specs.items():
        val = run(mv, va25)
        tst = run(mt, te)
        table = []
        for key in val:
            v, t = roi_ci(val[key]), roi_ci(tst[key])
            if not v or not t:
                continue
            races_bet = sum(1 for c, _ in val[key] if c)
            table.append({"買い方": key[0], "絞り込み": key[1], "2025の回収率": v["回収率"], "2025の買ったレース": races_bet,
                          "2026の回収率": t["回収率"], "2026の95%区間": t["95%区間"], "2026の点数": t["点数"]})
        cands = [x for x in table if x["2025の買ったレース"] >= 150]
        best = max(cands, key=lambda x: x["2025の回収率"])
        rep[name] = {"2025で選んだ買い方": best, "全組み合わせ": sorted(table, key=lambda x: -x["2026の回収率"])}
        print(name, "選んだ:", best["買い方"], best["絞り込み"], "2025", best["2025の回収率"], "→ 2026", best["2026の回収率"],
              best["2026の95%区間"], file=sys.stderr)
    json.dump(rep, open(os.path.join(HERE, "report_exotics.json"), "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
