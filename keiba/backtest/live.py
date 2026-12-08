"""締切前の直前計算（実運用）。

JRA公式サイトから、そのレースの出走馬・直前オッズ・馬体重と、同じ日・同じ競馬場で先に終わった
レースの結果（当日の馬場傾向・騎手の調子・最新の馬場状態）を取り、学習済みモデルで勝率と期待値を出す。
判断に使ったオッズは data/live_log.jsonl に残し、あとで最終オッズとのずれと実際の回収率を検証する。

使い方:
    python3 live.py update                     # 新しく出たレース結果を取り込み、戦歴を更新（週1回、開催前に）
    python3 live.py list                       # 今週の開催とレース一覧（発走時刻つき）
    python3 live.py now [--within 20]          # 発走まで20分以内のレースを全部計算
    python3 live.py race 中山 11 [--date 20261212]   # 1レースを計算
    python3 live.py replay 20261206 中京 11    # 過去のレースを当時の情報だけで再現（検証用）
    python3 live.py review                     # 記録した判断の成績（回収率・オッズのずれ）
共通オプション: --th 1.1（買う期待値の下限）  --budget 1000（1レースの予算）
"""
import argparse
import datetime as dt
import json
import math
import os
import pickle
import re
import sys
import time

import numpy as np
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from backtest import rank_table  # noqa: E402
from build_dataset import FEATS, close_day, race_features, record_race  # noqa: E402
from crawl_jra import fetch as cached_fetch  # noqa: E402
from parse_jra import VENUES, class_level, parse_race, txt  # noqa: E402

BASE = "https://www.jra.go.jp/JRADB/"
DATA = os.path.join(HERE, "data")
LOG = os.path.join(DATA, "live_log.jsonl")
MODEL = json.load(open(os.path.join(HERE, "model_live.json")))
VENUE_CODE = {"札幌": "01", "函館": "02", "福島": "03", "新潟": "04", "東京": "05", "中山": "06", "中京": "07",
              "京都": "08", "阪神": "09", "小倉": "10"}
_s = requests.Session()
_s.headers["User-Agent"] = "Mozilla/5.0 (personal betting assistant; low rate)"
_s.verify = os.environ.get("REQUESTS_CA_BUNDLE", "/root/.ccr/ca-bundle.crt")


def live_fetch(page, cname):
    """変わり続けるページ（オッズ・一覧）はキャッシュせずに毎回取る。"""
    for i in range(3):
        try:
            r = _s.post(BASE + page, data={"cname": cname}, timeout=30)
            if r.status_code == 200 and len(r.content) > 2000:
                time.sleep(0.5)
                return r.content.decode("cp932", errors="ignore")
        except requests.RequestException:
            pass
        time.sleep(2 * (i + 1))
    raise RuntimeError(f"取得できませんでした: {page} {cname}")


# ---------- 一覧 ----------
def week_races():
    """今週のオッズ一覧から [{date, venue, R, time, odds_c}] を返す。"""
    top = live_fetch("accessO.html", "pw15oli00/6D")
    out = []
    for dc in sorted(set(re.findall(r"pw15orl10\d{18}/[0-9A-F]{2}", top))):
        html = live_fetch("accessO.html", dc)
        date = dc[19:27]
        venue = next((v for v, c in VENUE_CODE.items() if c == dc[9:11]), "")
        for row in re.findall(r"<tr>(.*?)</tr>", html, re.S):
            m = re.search(r"pw151ou10\d{20}Z/[0-9A-F]{2}", row)
            if not m:
                continue
            tm = re.search(r'<td class="time">(.*?)</td>', row, re.S)
            tm = txt(tm.group(1)) if tm else ""
            hm = re.search(r"(\d+)時(\d+)分", tm)
            out.append({"date": date, "venue": venue, "R": int(m.group(0)[19:21]), "odds_c": m.group(0),
                        "time": f"{int(hm.group(1)):02d}:{hm.group(2)}" if hm else tm,
                        "name": txt((re.search(r'<td class="race_name">(.*?)</td>', row, re.S) or [None, ""])[1])})
    return out


def result_cnames(date, venue, before_R):
    """同じ日・同じ競馬場で、before_R より前のレースの結果ページ。"""
    lst = live_fetch("accessS.html", "pw01sli00/AF")
    code = VENUE_CODE[venue]
    out = []
    for dc in set(re.findall(r"pw01srl10\d{18}/[0-9A-F]{2}", lst)):
        if dc[9:11] == code and dc[19:27] == date:
            day = live_fetch("accessS.html", dc)
            for rc in set(re.findall(r"pw01sde10\d{20}/[0-9A-F]{2}", day)):
                if rc[9:11] == code and rc[21:29] == date and int(rc[19:21]) < before_R:
                    out.append(rc)
    return sorted(out, key=lambda c: int(c[19:21]))


# ---------- オッズページの解析 ----------
def parse_odds_page(s):
    head = s[s.find('class="race_header'):s.find("<tbody")]
    dtxt = txt((re.search(r'<div class="cell date">(.*?)</div>', head, re.S) or [None, ""])[1])
    venue = next((v for v in VENUES if v in dtxt), "")
    dm = re.match(r"(\d{4})年(\d{1,2})月(\d{1,2})日", dtxt)
    date = f"{dm.group(1)}{int(dm.group(2)):02d}{int(dm.group(3)):02d}" if dm else ""
    ctext = txt((re.search(r'<div class="cell course">(.*?)</div>', head, re.S) or [None, ""])[1])
    dist = int(re.sub(r"[^\d]", "", ctext.split("メートル")[0]) or 0)
    detail = (re.search(r"（(.*?)）", ctext) or [None, ""])[1]
    cls_txt = txt((re.search(r'<div class="cell class">(.*?)</div>', head, re.S) or [None, ""])[1])
    name = txt((re.search(r'<span class="race_name">(.*?)</span>\s*</span>', head, re.S) or [None, ""])[1]) or cls_txt
    galt = (re.search(r'class="grade_icon lg"><img[^>]*alt="([^"]*)"', head) or [None, ""])[1]
    tm = re.search(r"発走時刻：<strong>(\d+)時(\d+)分", head)
    rno = re.search(r'race_num_(\d+)\.png" alt="\d+レース"', head)
    runners = []
    body = s[s.find("<tbody"):s.find("</tbody>")]
    for row in re.findall(r"<tr>(.*?)</tr>", body, re.S):
        hc = re.search(r"CNAME=(pw01dud\d+/[0-9A-F]{2})\">(.*?)</a>", row)
        n = re.search(r'<td class="num">(\d+)</td>', row)
        if not hc or not n:
            continue
        cell = lambda c: (re.search(r'<td class="%s"[^>]*>(.*?)</td>' % c, row, re.S) or [None, ""])[1]
        o = txt(cell("odds_tan"))
        fk = re.search(r'<span class="min">([\d.]+)</span>.*?<span class="max">([\d.]+)</span>', row, re.S)
        sa = txt(cell("age"))
        mw = re.match(r"(\d+)\s*\(([+-]?\d+)\)", txt(cell("h_weight")))
        runners.append({"hid": hc.group(1).split("/")[0][9:], "name": txt(hc.group(2)), "no": int(n.group(1)),
                        "odds": float(o) if re.match(r"^\d+(\.\d+)?$", o) else None,
                        "fuku": (float(fk.group(1)), float(fk.group(2))) if fk else None,
                        "sex": sa[:1], "age": int(re.sub(r"\D", "", sa) or 0),
                        "kin": float(txt(cell("weight")) or 0), "jockey": txt(cell("jockey")),
                        "trainer": txt(cell("trainer")),
                        "bw": int(mw.group(1)) if mw else None, "bwd": int(mw.group(2)) if mw else None,
                        "status": "" if o and o[0].isdigit() else (o or "取消")})
    return {"date": date, "venue": venue, "R": int(rno.group(1)) if rno else 0, "name": name, "cls": cls_txt,
            "lvl": class_level(cls_txt + name, galt), "dist": dist, "dir": detail,
            "surface": "芝" if detail.startswith("芝") else "ダート", "jump": "障害" in ctext or "障" in detail,
            "post": f"{int(tm.group(1)):02d}:{tm.group(2)}" if tm else "", "runners": runners}


# ---------- 計算 ----------
def load_state(date):
    p = os.path.join(DATA, f"state_{date}.pkl")
    if not os.path.exists(p):
        p = os.path.join(DATA, "state.pkl")
    st = pickle.load(open(p, "rb"))
    if st["last_date"] >= date:
        sys.exit(f"戦歴の状態が {st['last_date']} までの情報を含んでいます。replay には state_{date}.pkl が必要です。")
    return st


def predict(X, market):
    X = np.array(X, dtype=float)
    cols = [FEATS.index(f) for f in MODEL["feats"]]
    Z = (X[:, cols] - np.array(MODEL["mu"])) / np.array(MODEL["sd"])
    z = MODEL["a"] * np.log(market) + Z @ np.array(MODEL["beta"])
    z -= z.max()
    p = np.exp(z)
    return p / p.sum()


def analyze(race, prior_results, st, going=None, weather=None):
    """race: parse_odds_page の結果。prior_results: 同じ日・同じ競馬場で先に終わったレース（parse_race の結果）。"""
    bias, jday, dummy_u, dummy_s = {}, {}, [], []
    g, w = going, weather
    for pr in prior_results:
        run = [x for x in pr["runners"] if x["status"] not in ("取消", "除外")]
        if len(run) >= 2:
            record_race(pr, run, race["date"], bias, jday, dummy_u, dummy_s)
            if pr["surface"] == race["surface"] or g is None:
                g = going or pr["going"]
            w = weather or pr["weather"]
    notes = []
    if g is None:
        g, w = "良", w or "晴"
        notes.append("この日の先のレース結果が無いため、馬場は良とみなしました（--going で指定できます）")
    run = [x for x in race["runners"] if x["odds"] and not x["status"]]
    if any(x["bw"] is None for x in run):
        notes.append("馬体重がまだ発表されていない馬がいます（発表は発走のおよそ70分前）")
    r = {"date": race["date"], "venue": race["venue"], "surface": race["surface"], "dist": race["dist"],
         "lvl": race["lvl"], "going": g, "weather": w or "晴", "dir": race["dir"], "name": race["name"]}
    jrank = rank_table({k: [v[0], v[2]] for k, v in st["jst"].items()}, 30)
    trank = rank_table({k: [v[0], v[2]] for k, v in st["tst"].items()}, 20)
    X, tool = race_features(r, run, race["date"], st["hist"], st["jst"], st["tst"], jrank, trank, bias, jday)
    inv = np.array([1 / x["odds"] for x in run])
    market = inv / inv.sum()
    p = predict(X, market)
    rows = []
    for i, x in enumerate(run):
        rows.append({"no": x["no"], "name": x["name"], "odds": x["odds"], "market": float(market[i]), "p": float(p[i]),
                     "ev": float(p[i] * x["odds"]), "bw": x["bw"], "bwd": x["bwd"], "tool": tool[i], "x": x})
    fb = bias.get((race["venue"], race["surface"]), [[], []])
    return {"race": r, "rows": rows, "notes": notes, "X": X, "going": g, "weather": w,
            "day_front": (sum(fb[0]) / (len(fb[0]) + 2)) if fb[0] else 0.0,
            "day_inner": (sum(fb[1]) / (len(fb[1]) + 2)) if fb[1] else 0.0, "n_prior": len(prior_results)}


def bias_words(front, inner):
    out = []
    # 上位馬が前にいるのは普段からなので、ふだん(中央値 -0.083)より強く前が残った日だけ「前残り」とする
    if front <= -0.13:
        out.append("前残り")
    elif front >= -0.04:
        out.append("差し有利")
    if inner <= -0.05:
        out.append("内有利")
    elif inner >= 0.05:
        out.append("外有利")
    return "、".join(out) or "目立った偏りなし"


def report(res, th, budget, race_meta):
    rows = sorted(res["rows"], key=lambda x: -x["p"])
    picks = [x for x in rows if x["ev"] >= th]
    r = res["race"]
    print(f"\n■ {r['date'][4:6]}/{r['date'][6:]} {r['venue']}{race_meta.get('R', '')}R {r['name']}  "
          f"{r['surface']}{r['dist']}m {res['going']} {res['weather'] or ''}  発走 {race_meta.get('post', '')}")
    print(f"  当日の傾向（先の{res['n_prior']}レースから）：{bias_words(res['day_front'], res['day_inner'])}")
    for n in res["notes"]:
        print("  注意：" + n)
    print("   馬番 馬名               単勝    市場  モデル  期待値  馬体重")
    for x in rows:
        mark = "◎買" if x in picks else "  "
        bw = f"{x['bw']}({x['bwd']:+d})" if x["bw"] else "未発表"
        print(f" {mark} {x['no']:>3} {x['name'][:10]:<10}  {x['odds']:>6.1f}  {x['market']*100:5.1f}%  {x['p']*100:5.1f}%  {x['ev']:5.2f}  {bw}")
    if picks:
        per = max(100, int(budget / len(picks) / 100) * 100)
        print(f"  → 買い目：単勝 {'・'.join(str(x['no']) for x in picks)}（各{per}円）。期待値{th}以上のみ。")
    else:
        print(f"  → 見送り（期待値{th}以上の馬なし）")
    return picks


def tool_csv(res):
    """ツールの「CSVで読み込む」にそのまま貼れる行。1行目はレース条件と当日の傾向。"""
    r = res["race"]
    out = [f"#当日,{r['venue']},{r['name']},{r['surface']},{r['dist']},{res['going']},{res['weather'] or '晴'},"
           f"{res['day_front']:.4f},{res['day_inner']:.4f}"]
    for x in sorted(res["rows"], key=lambda z: z["no"]):
        t, h = x["tool"], x["x"]
        out.append(",".join(str(v) for v in [
            x["no"], x["name"], x["odds"], t["style"], {"せ": "セ"}.get(h["sex"], h["sex"]), h["age"], t["form"], t["margin"],
            "普", "なし", t["cls"], t["agari"], t["beat"].replace(",", " "), t["dist"], t["course"], t["ground"],
            "その他", "その他", t["jockey"], t["swap"], t["trainer"], h["kin"], x["bwd"] or 0, x["bw"] or 470, t["wk"], "B", "3", "普通"]))
    return "\n".join(out)


def log_decision(res, race_meta, picks, th):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps({"logged_at": dt.datetime.now().isoformat(timespec="seconds"), "date": res["race"]["date"],
                            "venue": res["race"]["venue"], "R": race_meta.get("R"), "post": race_meta.get("post"), "th": th,
                            "rows": [{"no": x["no"], "odds": x["odds"], "p": round(x["p"], 5), "ev": round(x["ev"], 4)} for x in res["rows"]],
                            "picks": [x["no"] for x in picks]}, ensure_ascii=False) + "\n")


def run_race(odds_c, args, meta=None, replay=False):
    html = cached_fetch("accessO.html", odds_c, "odds") if replay else live_fetch("accessO.html", odds_c)
    race = parse_odds_page(html)
    if race["jump"]:
        print(f"\n■ {race['venue']}{race['R']}R は障害レースなので対象外です")
        return None
    st = load_state(race["date"])
    if replay:
        prior = []
        for p in sorted(os.listdir(os.path.join(HERE, "cache", "race"))):
            m = re.match(r"pw01sde10(\d{2})\d{8}(\d{2})(\d{8})_", p)
            if m and m.group(1) == VENUE_CODE[race["venue"]] and m.group(3) == race["date"] and int(m.group(2)) < race["R"]:
                prior.append(parse_race(os.path.join(HERE, "cache", "race", p)))
        prior = sorted([x for x in prior if x], key=lambda x: x["rid"])
    else:
        prior = [parse_race_html(cached_fetch("accessS.html", c, "race")) for c in result_cnames(race["date"], race["venue"], race["R"])]
        prior = [x for x in prior if x]
    res = analyze(race, prior, st, args.going, args.weather)
    meta = dict(meta or {}, R=race["R"], post=race["post"])
    picks = report(res, args.th, args.budget, meta)
    if args.csv:
        print("\n--- ツールに貼るCSV ---\n" + tool_csv(res))
    if not replay:
        log_decision(res, meta, picks, args.th)
    return res


def parse_race_html(html):
    tmp = os.path.join(DATA, "_tmp_race.html")
    open(tmp, "w", encoding="utf-8").write(html)
    try:
        return parse_race(tmp)
    finally:
        os.remove(tmp)


def cmd_update():
    """前回の状態(state.pkl)以降に出たレース結果だけを取り込んで、戦歴を更新する。"""
    from collections import defaultdict
    sp = os.path.join(DATA, "state.pkl")
    if not os.path.exists(sp):
        sys.exit("state.pkl がありません。最初は crawl_years.py と build_dataset.py で作ってください。")
    st = pickle.load(open(sp, "rb"))
    last = st["last_date"]
    lst = live_fetch("accessS.html", "pw01sli00/AF")
    days = sorted(d for d in set(re.findall(r"pw01srl10\d{18}/[0-9A-F]{2}", lst)) if d[19:27] > last)
    if not days:
        print(f"新しいレース結果はありません（戦歴は {last} まで）。")
        return
    oldest = min(set(re.findall(r"pw01srl10\d{10}(\d{8})/", lst)))
    if oldest > last:
        print(f"注意：結果一覧は {oldest} 以降しか載っていないため、{last}〜{oldest} の間が抜けます。")
    by_date = defaultdict(list)
    for d in days:
        html = live_fetch("accessS.html", d)
        for c in set(re.findall(r"pw01sde10\d{20}/[0-9A-F]{2}", html)):
            if c[21:29] == d[19:27]:
                r = parse_race_html(cached_fetch("accessS.html", c, "race"))
                if r and r["runners"]:
                    od = parse_odds_race(r)  # 戦歴に最終オッズも残す（学習データと同じ形にそろえる）
                    for x in r["runners"]:
                        x["odds"] = od.get(x["no"])
                    by_date[r["date"]].append(r)
    hist = defaultdict(list, st["hist"])
    jst = defaultdict(lambda: [0, 0, 0], st["jst"])
    tst = defaultdict(lambda: [0, 0, 0], st["tst"])
    n = 0
    for date in sorted(by_date):
        u, s_ = [], []
        bias, jday = {}, {}
        for r in sorted(by_date[date], key=lambda x: x["rid"]):
            run = [x for x in r["runners"] if x["status"] not in ("取消", "除外")]
            if len(run) >= 2:
                record_race(r, run, date, bias, jday, u, s_)
                n += 1
        close_day(hist, jst, tst, u, s_)
    st.update(hist=dict(hist), jst=dict(jst), tst=dict(tst), last_date=max(by_date))
    pickle.dump(st, open(sp, "wb"))
    print(f"{n}レースを取り込みました。戦歴は {st['last_date']} までになりました。")


def cmd_review():
    """記録した判断を、最終オッズと実際の結果で採点する。"""
    if not os.path.exists(LOG):
        print("まだ記録がありません。")
        return
    from parse_jra import parse_odds
    logs = [json.loads(l) for l in open(LOG, encoding="utf-8")]
    lst = live_fetch("accessS.html", "pw01sli00/AF")
    cost = ret = 0
    drift = []
    for lg in logs:
        code = VENUE_CODE[lg["venue"]]
        days = [d for d in set(re.findall(r"pw01srl10\d{18}/[0-9A-F]{2}", lst)) if d[9:11] == code and d[19:27] == lg["date"]]
        if not days:
            continue
        day = cached_fetch("accessS.html", days[0], "day")
        rc = [c for c in set(re.findall(r"pw01sde10\d{20}/[0-9A-F]{2}", day)) if c[9:11] == code and int(c[19:21]) == lg["R"]]
        if not rc:
            continue
        r = parse_race_html(cached_fetch("accessS.html", rc[0], "race"))
        if not r or not r["pay"].get("単勝"):
            continue
        fin = parse_odds_race(r)
        for x in lg["rows"]:
            if fin.get(x["no"]):
                drift.append(math.log(fin[x["no"]] / x["odds"]))
        for no in lg["picks"]:
            cost += 100
            ret += next((y for c, y in r["pay"]["単勝"] if re.findall(r"\d+", c) == [str(no)]), 0)
    print(f"採点できた記録 {len(logs)}件中 / 買った単勝 {cost // 100}点 / 回収率 {ret / cost * 100:.1f}%" if cost else "まだ結果の出た買い目がありません。")
    if drift:
        print(f"判断時オッズ→最終オッズのずれ（対数の標準偏差）σ={np.std(drift):.3f}、平均 {np.mean(drift):+.3f}（{len(drift)}頭）")


def parse_odds_race(r):
    from parse_jra import parse_odds
    if not r.get("odds_c"):
        return {}
    p = os.path.join(HERE, "cache", "odds")
    html = cached_fetch("accessO.html", r["odds_c"], "odds")
    tmp = os.path.join(DATA, "_tmp_odds.html")
    open(tmp, "w", encoding="utf-8").write(html)
    try:
        return parse_odds(tmp)
    finally:
        os.remove(tmp)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["update", "list", "now", "race", "replay", "review"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--th", type=float, default=MODEL.get("threshold", 1.1))
    ap.add_argument("--budget", type=int, default=1000)
    ap.add_argument("--within", type=int, default=20)
    ap.add_argument("--date")
    ap.add_argument("--going")
    ap.add_argument("--weather")
    ap.add_argument("--csv", action="store_true")
    a = ap.parse_args()
    if a.cmd == "update":
        cmd_update()
    elif a.cmd == "list":
        for x in week_races():
            print(f"{x['date']} {x['venue']}{x['R']:>2}R {x['time']:>6}  {x['name']}")
    elif a.cmd == "now":
        now = dt.datetime.now()
        today = now.strftime("%Y%m%d")
        todo = []
        for x in week_races():
            if x["date"] != today or not re.match(r"\d\d:\d\d", x["time"]):
                continue
            post = dt.datetime.strptime(today + x["time"], "%Y%m%d%H:%M")
            if dt.timedelta(0) <= post - now <= dt.timedelta(minutes=a.within):
                todo.append(x)
        if not todo:
            print(f"発走まで{a.within}分以内のレースはありません。")
        for x in todo:
            run_race(x["odds_c"], a, x)
    elif a.cmd == "race":
        venue, R = a.args[0], int(a.args[1])
        cands = [x for x in week_races() if x["venue"] == venue and x["R"] == R and (not a.date or x["date"] == a.date)]
        if not cands:
            sys.exit("そのレースは今週のオッズ一覧にありません。")
        run_race(cands[-1]["odds_c"], a, cands[-1])
    elif a.cmd == "replay":
        date, venue, R = a.args[0], a.args[1], int(a.args[2])
        code = VENUE_CODE[venue]
        hit = [p for p in os.listdir(os.path.join(HERE, "cache", "odds"))
               if re.match(rf"pw151ou10{code}\d{{6}}\d{{2}}{R:02d}{date}Z_", p)]
        if not hit:
            sys.exit("そのレースのオッズページがキャッシュにありません。")
        c = re.match(r"(pw151ou10\d{20}Z)_([0-9A-F]{2})_", hit[0])
        run_race(f"{c.group(1)}/{c.group(2)}", a, replay=True)
    elif a.cmd == "review":
        cmd_review()


if __name__ == "__main__":
    main()
