"""年単位のレース結果から、レースごとの学習データを作る。

競走馬ページを使わず、結果ページだけで各馬の戦歴を時系列に積み上げる。
特徴量はそのレースの前日までの情報だけで作り（騎手・厩舎の成績も前日までで集計）、
data/dataset.pkl に保存する。
"""
import glob
import math
import os
import pickle
import re
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backtest import (BLOOD, LV, PACE, PIL, RK, STRAIGHT, clamp, ddays, eff_going, jname,  # noqa: E402
                      rank_table, waku_of)
from parse_jra import CACHE, parse_fuku, parse_odds, parse_race  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "data", "dataset.pkl")

FEATS = [
    # 十原則（ツールと同じ式。血統は結果ページに無いので中立）
    "p_abl", "p_agr", "p_apt", "p_bld", "p_pac", "p_jky", "p_trn", "p_cnd", "p_age", "p_kin",
    # データから直接作る項目
    "debut", "n_starts", "win_rate", "top3_rate", "last_place", "avg_place3", "last_margin", "avg_margin3",
    "last_agari", "best_agari3", "front_ratio", "lead_rate", "lvl_diff", "dist_diff", "surf_change",
    "rec_dist", "rec_course", "rec_heavy", "days", "last_pop", "overperf3", "last_logodds",
    "jky_win", "jky_top3", "trn_win", "trn_top3", "same_jockey", "bwd", "bw", "kin_rel", "kin_change",
    "age", "female", "draw", "heads", "n_front", "pac_fit",
    # 当日の情報（同じ日・同じ競馬場で先に終わったレースだけから作る）
    "day_front_x", "day_inner_x", "jky_today", "jky_today_n",
]


def shrink(k, n, prior, m):
    return (k + prior * m) / (n + m)


def load_races():
    odds_idx = {}
    for p in glob.glob(f"{CACHE}/odds/*.html"):
        key = os.path.basename(p).rsplit("_", 1)[0]
        odds_idx[key] = p
    races = []
    for p in glob.glob(f"{CACHE}/race/*.html"):
        try:
            r = parse_race(p)
        except Exception:
            continue
        if not r or not r["runners"] or r["dist"] == 0:
            continue
        if r["odds_c"]:
            key = re.sub(r"[^0-9A-Za-z]", "_", r["odds_c"])
            if key in odds_idx:
                od = parse_odds(odds_idx[key])
                fk = parse_fuku(odds_idx[key])
                for x in r["runners"]:
                    x["odds"] = od.get(x["no"])
                    x["fuku"] = fk.get(x["no"])
        races.append(r)
    races.sort(key=lambda r: (r["date"], r["rid"]))
    return races


def tool_pillars(x, H, r, field, kin_avg, n, N_front, S_front, n_known, jr, tr, swap):
    """ツールの score() と同じ計算（パドック・調教は中立、血統は中立）。"""
    form = [h["place"] or 14 for h in H[-3:]][::-1]
    wt, a, ws = [0.5, 0.3, 0.2], 0.0, 0.0
    for i, p in enumerate(form):
        a += wt[i] * clamp(100 - (p - 1) * 11); ws += wt[i]
    abl = a / ws if ws else 45
    last = H[-1] if H else None
    margin = last["margin"] if last else 0.5
    abl += clamp(-margin * 30, -25, 15)
    if last:
        abl += -8 if r["lvl"] > last["lvl"] else 8 if r["lvl"] < last["lvl"] else 0
    abl += x["h2h"]
    ar = last["arank"] if last and last["arank"] else 5
    agr = clamp(100 - (ar - 1) * 10, 30, 100)
    g = eff_going(r["going"], "雨" if "雨" in r["weather"] else r["weather"])
    gw = 0.3 if g in ("重", "不良") else 0.15 if g == "稍重" else 0.05

    def mark(rows):
        if not rows:
            return "○"
        q = (sum(1 for h in rows if h["place"] and h["place"] <= 3) + 0.6) / (len(rows) + 2)
        return "◎" if q >= 0.5 else "○" if q >= 0.3 else "△" if q >= 0.15 else "×"
    same = [h for h in H if h["surface"] == r["surface"]]
    apt = LV[mark([h for h in same if abs(h["dist"] - r["dist"]) <= 200])] * (0.6 - gw / 2) + \
        LV[mark([h for h in same if h["venue"] == r["venue"]])] * (0.4 - gw / 2) + \
        LV[mark([h for h in same if h["going"] in ("重", "不良")])] * gw
    st = x["style"]
    nn = max(n_known, 1)
    if N_front == 0:
        pace = "ミドル" if S_front / nn >= 0.4 else "スロー"
    elif N_front >= 3 or (N_front == 2 and S_front / nn >= 0.35):
        pace = "ハイ"
    elif N_front == 1 and S_front / nn < 0.35:
        pace = "スロー"
    else:
        pace = "ミドル"
    if st is None:
        pac = 65.0
    else:
        pac = PACE[pace][st]
        straight = STRAIGHT.get(r["venue"], "短")
        if st == "逃" and N_front == 1:
            pac += 12
        if straight == "長":
            pac += {"逃": -6, "先": -2, "差": 8, "追": 10}[st]
        if straight == "短":
            pac += {"逃": 8, "先": 5, "差": -3, "追": -10}[st]
        if r["surface"] == "ダート":
            pac += {"逃": 6, "先": 5, "差": -2, "追": -6}[st]
        wk_ = waku_of(x["no"], n)
        if st in ("逃", "先"):
            pac += 5 if wk_ <= 2 else -5 if wk_ >= 7 else 0
        if st == "逃" and N_front >= 2 and wk_ >= 6:
            pac -= 6
    jky = RK[jr] + {"継続": 3, "強化": 8, "弱化": -8, "テン乗り": -3}[swap]
    trn = RK[tr]
    bw = x["bwd"] or 0
    bws = 55 if bw >= 10 else 45 if bw <= -10 else 80 - abs(bw) * 1.5
    wks = ddays(r["date"], last["date"]) / 7 if last else 6
    wkscore = 55 if wks <= 1 else 66 if wks <= 2 else 86 if wks <= 10 else 70 if wks <= 20 else 50
    cnd = 3 * 20 * 0.3 + 80 * 0.3 + bws * 0.2 + wkscore * 0.2
    ag = x["age"]
    age = 70 if ag <= 2 else 82 if ag == 3 else 90 if ag <= 5 else 78 if ag == 6 else 66 if ag == 7 else 56
    kin = clamp(70 - (x["kin"] - kin_avg) * 8, 30, 100)
    return [clamp(abl), agr, clamp(apt), 65.0, clamp(pac), clamp(jky), trn, clamp(cnd), clamp(age), kin], pace


def style_of(H):
    rs = [h for h in H[-3:] if h["front"] is not None]
    if not rs:
        return None, None, None
    m = sum(h["front"] for h in rs) / len(rs)
    lead = sum(h["lead"] for h in rs) / len(rs)
    st = "逃" if lead >= 0.5 else "先" if m <= 0.3 else "差" if m <= 0.65 else "追"
    return st, m, lead


def race_features(r, run, date, hist, jst, tst, jrank, trank, bias, jday):
    """1レース分の特徴量（FEATS順）と、ツールの出馬表に入れる値を返す。

    hist/jst/tst は前日までの状態、bias/jday は同じ日・同じ競馬場で先に終わったレースの状態。
    学習データ作成と、締切前の直前計算（live.py）の両方がこの関数を使う。
    """
    n = len(run)
    X, tool = [], []
    styles = {x["hid"]: style_of(hist.get(x["hid"], [])) for x in run}
    known = [s[0] for s in styles.values() if s[0]]
    N_front, S_front = known.count("逃"), known.count("先")
    kin_avg = sum(x["kin"] for x in run) / n
    pl = defaultdict(dict)
    for x in run:
        for h in hist.get(x["hid"], []):
            if h["place"]:
                pl[h["rid"]][x["hid"]] = h["place"]
    for x in run:
        H = hist.get(x["hid"], [])
        won = lost = 0
        beaten = []
        for y in run:
            if y is x:
                continue
            w = l = False
            for rid, d in pl.items():
                if x["hid"] in d and y["hid"] in d:
                    if d[x["hid"]] < d[y["hid"]]:
                        w = True
                    else:
                        l = True
            won += w; lost += l
            if w:
                beaten.append(y["no"])
        x["h2h"] = clamp((won - lost) * 4, -12, 12)
        x["style"] = styles[x["hid"]][0]
        j, t = jname(x["jockey"]), jname(x["trainer"])
        jr, tr = jrank.get(j, "B"), trank.get(t, "B")
        last = H[-1] if H else None
        if not last or jname(last["jockey"]) == j:
            swap = "継続"
        else:
            pr = jrank.get(jname(last["jockey"]), "B")
            o = "SABC"
            swap = "強化" if o.index(jr) < o.index(pr) else "弱化" if o.index(jr) > o.index(pr) else \
                ("継続" if any(jname(h["jockey"]) == j for h in H) else "テン乗り")
        pil, pace = tool_pillars(x, H, r, run, kin_avg, n, N_front, S_front, len(known), jr, tr, swap)
        st, front, lead = styles[x["hid"]]
        same = [h for h in H if h["surface"] == r["surface"]]
        top3 = lambda rows: (sum(1 for h in rows if h["place"] and h["place"] <= 3), len(rows))
        k1, n1 = top3([h for h in same if abs(h["dist"] - r["dist"]) <= 200])
        k2, n2 = top3([h for h in same if h["venue"] == r["venue"]])
        k3, n3 = top3([h for h in same if h["going"] in ("重", "不良")])
        ns = len(H)
        wins = sum(1 for h in H if h["place"] == 1)
        t3 = sum(1 for h in H if h["place"] and h["place"] <= 3)
        l3 = H[-3:]
        js, ts = jst.get(j, [0, 0, 0]), tst.get(t, [0, 0, 0])
        pac_fit = PACE[pace][st] if st else 65.0
        fb, ib = bias.get((r["venue"], r["surface"]), [[], []])
        day_front = sum(fb) / (len(fb) + 2) if fb else 0.0
        day_inner = sum(ib) / (len(ib) + 2) if ib else 0.0
        jd = jday.get((r["venue"], j), [0, 0])
        X.append([*pil,
                  float(ns == 0), math.log1p(ns), shrink(wins, ns, 0.08, 5), shrink(t3, ns, 0.25, 5),
                  (last["place"] or 14) if last else 8, np.mean([h["place"] or 14 for h in l3]) if l3 else 8,
                  last["margin"] if last else 1.0, np.mean([h["margin"] for h in l3]) if l3 else 1.0,
                  (last["arank"] or 8) if last else 8, min([h["arank"] or 8 for h in l3]) if l3 else 8,
                  front if front is not None else 0.5, lead if lead is not None else 0.1,
                  (r["lvl"] - last["lvl"]) if last else 0, (r["dist"] - last["dist"]) / 400 if last else 0,
                  float(bool(last) and last["surface"] != r["surface"]),
                  shrink(k1, n1, 0.25, 3), shrink(k2, n2, 0.25, 3), shrink(k3, n3, 0.25, 3),
                  math.log1p(ddays(date, last["date"])) if last else math.log1p(60),
                  math.log(last["pop"]) if last and last["pop"] else math.log(8),
                  np.mean([math.log(h["pop"] or 8) - math.log(h["place"] or 14) for h in l3]) if l3 else 0,
                  math.log(last["odds"]) if last and last.get("odds") else math.log(20),
                  shrink(js[1], js[0], 0.07, 30), shrink(js[2], js[0], 0.21, 30),
                  shrink(ts[1], ts[0], 0.07, 30), shrink(ts[2], ts[0], 0.21, 30),
                  float(bool(last) and jname(last["jockey"]) == j), x["bwd"] or 0, (x["bw"] or 470) / 100,
                  x["kin"] - kin_avg, (x["kin"] - last["kin"]) if last and last.get("kin") else 0,
                  x["age"], float(x["sex"] == "牝"), x["no"] / n, n, N_front, pac_fit,
                  ((front if front is not None else 0.5) - 0.5) * day_front * 10,
                  (x["no"] / n - 0.5) * day_inner * 10,
                  shrink(jd[1], jd[0], 0.21, 3) - 0.21, jd[0]])

        def mark(k, m):
            if m == 0:
                return "○"
            q = (k + 0.6) / (m + 2)
            return "◎" if q >= 0.5 else "○" if q >= 0.3 else "△" if q >= 0.15 else "×"
        tool.append({
            "form": "-".join(str(h["place"]) if h["place"] else "中" for h in reversed(l3)),
            "margin": round(last["margin"], 1) if last else 0.5,
            "cls": ("昇" if r["lvl"] > last["lvl"] else "降" if r["lvl"] < last["lvl"] else "同") if last else "同",
            "agari": (last["arank"] or 5) if last else 5, "beat": ",".join(str(b) for b in beaten),
            "dist": mark(k1, n1), "course": mark(k2, n2), "ground": mark(k3, n3),
            "style": st or "差", "jockey": jr, "swap": swap, "trainer": tr,
            "wk": round(ddays(date, last["date"]) / 7, 1) if last else 6,
            "day_front": day_front, "day_inner": day_inner,
        })
    return X, tool


def record_race(r, run, date, bias, jday, day_updates, day_stats):
    """終わったレースの結果を、当日の傾向（同じ日の後のレース用）と、翌日以降の戦歴に積む。"""
    n = len(run)
    flat = "障害" not in r["dir"] and "障" not in r["name"][:2]
    win_t = min((x["time"] for x in run if x["time"]), default=None)
    sorted_t = sorted(x["time"] for x in run if x["time"])
    ag = sorted(x["agari"] for x in run if x["agari"])
    if flat:
        top = [x for x in run if x["place"] and x["place"] <= 3]
        fr_all = [x["corners"][0] / n for x in run if x["corners"]]
        fr_top = [x["corners"][0] / n for x in top if x["corners"]]
        b = bias.setdefault((r["venue"], r["surface"]), [[], []])
        if fr_all and fr_top:
            b[0].append(np.mean(fr_top) - np.mean(fr_all))
        if top:
            b[1].append(np.mean([x["no"] / n for x in top]) - np.mean([x["no"] / n for x in run]))
        for x in run:
            if x["place"] is not None or x["status"] == "中止":
                jd = jday.setdefault((r["venue"], jname(x["jockey"])), [0, 0])
                jd[0] += 1; jd[1] += bool(x["place"] and x["place"] <= 3)
    for x in run:
        margin = None
        if x["time"] and win_t:
            margin = -(sorted_t[1] - win_t) if x["place"] == 1 and len(sorted_t) > 1 else min(3.0, x["time"] - win_t)
        day_updates.append((x["hid"], {
            "date": date, "rid": r["rid"], "surface": r["surface"] if flat else "障害", "dist": r["dist"],
            "venue": r["venue"], "going": r["going"], "lvl": r["lvl"], "place": x["place"],
            "margin": margin if margin is not None else 1.5,
            "arank": (1 + sum(1 for a in ag if a < x["agari"])) if x["agari"] else None,
            "front": (x["corners"][0] / n) if x["corners"] else None,
            "lead": float(bool(x["corners"]) and x["corners"][0] == 1),
            "pop": x["pop"], "odds": x.get("odds"), "jockey": x["jockey"], "kin": x["kin"]}))
        if flat and (x["place"] is not None or x["status"] == "中止"):
            day_stats.append((jname(x["jockey"]), jname(x["trainer"]), x["place"]))


def close_day(hist, jst, tst, day_updates, day_stats):
    for hid, h in day_updates:
        if h["surface"] != "障害":
            hist[hid].append(h)
    for jn, tn, place in day_stats:
        for s in (jst[jn], tst[tn]):
            s[0] += 1; s[1] += place == 1; s[2] += bool(place and place <= 3)


def main(state_until=None):
    races = load_races()
    print("レース", len(races), "期間", races[0]["date"], races[-1]["date"], file=sys.stderr)
    hist = defaultdict(list)
    jst = defaultdict(lambda: [0, 0, 0])  # 騎乗, 勝利, 3着内
    tst = defaultdict(lambda: [0, 0, 0])
    out = []
    by_date = defaultdict(list)
    for r in races:
        by_date[r["date"]].append(r)
    for date in sorted(by_date):
        if state_until and date >= state_until:
            break
        # 格付けは前日までの成績で（同日のレース結果は使わない）
        jrank = rank_table({k: [v[0], v[2]] for k, v in jst.items()}, 30)
        trank = rank_table({k: [v[0], v[2]] for k, v in tst.items()}, 20)
        day_updates, day_stats = [], []
        bias, jday = {}, {}
        for r in by_date[date]:
            flat = "障害" not in r["dir"] and "障" not in r["name"][:2]
            run = [x for x in r["runners"] if x["status"] not in ("取消", "除外")]
            n = len(run)
            if n < 2:
                continue
            usable = flat and n >= 5 and all(x.get("odds") for x in run) and any(x["place"] == 1 for x in run)
            if usable and not state_until:
                X, _ = race_features(r, run, date, hist, jst, tst, jrank, trank, bias, jday)
                inv = np.array([1 / x["odds"] for x in run])
                rows = [{"no": x["no"], "odds": x["odds"], "place": x["place"], "pop": x["pop"], "fuku": x.get("fuku")} for x in run]
                out.append({"rid": r["rid"], "date": date, "venue": r["venue"], "surface": r["surface"],
                            "dist": r["dist"], "lvl": r["lvl"], "going": r["going"], "X": np.array(X, dtype=float),
                            "market": inv / inv.sum(), "rows": rows, "win": next(i for i, x in enumerate(run) if x["place"] == 1),
                            "pay": r["pay"]})
            record_race(r, run, date, bias, jday, day_updates, day_stats)
        # 当日の結果は、翌日以降の特徴量にだけ反映する（同じ日の別レースに漏らさない）
        close_day(hist, jst, tst, day_updates, day_stats)
    state = {"until": state_until or "latest", "hist": dict(hist), "jst": dict(jst), "tst": dict(tst),
             "last_date": max(d for d in by_date if not state_until or d < state_until)}
    pickle.dump(state, open(os.path.join(HERE, "data", "state.pkl" if not state_until else f"state_{state_until}.pkl"), "wb"))
    if not state_until:
        pickle.dump({"feats": FEATS, "races": out}, open(OUT, "wb"))
        print("学習用レース", len(out), file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
