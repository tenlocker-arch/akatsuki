"""神様ロジックの過去検証と再学習。

data/races.json と data/horses.json（parse_jra.py の出力）を読み、
1) ツールと同じ採点式で各馬の十原則スコアを作る（そのレースより前の情報だけを使う）
2) 現行の重みで検証
3) 前半で重みを学習し、後半で検証（時系列で分けるので未来の情報は混ざらない）
4) 全期間で再学習した最終の重みを weights.json に保存
"""
import datetime as dt
import json
import math
import os
import re
import sys
from collections import defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")

PIL = ["abl", "agr", "apt", "bld", "pac", "jky", "trn", "cnd", "age", "kin"]
PIL_JA = dict(zip(PIL, ["能力", "末脚", "適性", "血統", "展開", "騎手", "厩舎", "調子", "年齢季節", "斤量"]))
W0 = dict(abl=24, agr=8, apt=12, bld=8, pac=12, jky=8, trn=4, cnd=14, age=5, kin=5)
LV = {"◎": 100, "○": 75, "△": 50, "×": 25}
RK = {"S": 100, "A": 82, "B": 64, "C": 46}
PACE = {"ハイ": {"逃": 40, "先": 60, "差": 86, "追": 80}, "ミドル": {"逃": 70, "先": 82, "差": 72, "追": 56},
        "スロー": {"逃": 92, "先": 86, "差": 56, "追": 40}}
# 系統の目安: 芝, ダート, 短距離, 中距離, 長距離, 道悪（ツールの BLOOD と同じ値）
BLOOD = {"サンデー瞬発": [92, 45, 60, 90, 80, 45], "サンデーパワー": [82, 60, 55, 82, 86, 75],
         "サンデーダート": [55, 88, 70, 75, 55, 65], "キングマンボ": [78, 75, 65, 82, 75, 65],
         "ロベルト": [72, 70, 50, 76, 82, 85], "欧州ノーザンD": [76, 55, 48, 76, 86, 86],
         "ストームキャット": [66, 76, 90, 60, 40, 60], "米国ダート型": [55, 90, 86, 66, 40, 65],
         "ナスルーラ": [76, 65, 82, 72, 50, 55], "その他": [65, 65, 65, 65, 65, 65]}
LINES = {
    "サンデー瞬発": "トーセンラー ミッキーグローリー イスラボニータ アドマイヤマックス アドマイヤベガ Deep_Impact ディープインパクト キズナ サトノダイヤモンド リアルスティール シルバーステート ミッキーアイル コントレイル フィエールマン ディープブリランテ スピルバーグ ワールドエース サトノアラジン アルアイン シャフリヤール ロジャーバローズ ダノンキングリー ダノンプレミアム サンデーサイレンス スペシャルウィーク アグネスタキオン ゼンノロブロイ フジキセキ キンシャサノキセキ ハットトリック ディーマジェスティ エイシンヒカリ ダノンバラード ヴァンキッシュラン グレーターロンドン",
    "サンデーパワー": "ハーツクライ ジャスタウェイ スワーヴリチャード キタサンブラック ブラックタイド ステイゴールド オルフェーヴル ゴールドシップ ドリームジャーニー インディチャンプ ウインブライト フェノーメノ ヴィクトワールピサ ネオユニヴァース マンハッタンカフェ ダンスインザダーク ダイワメジャー アドマイヤマーズ カレンブラックヒル エタリオウ ワンアンドオンリー シュヴァルグラン サリオス ジャスティンミラノ イクイノックス ドゥラメンテ_ ",
    "サンデーダート": "ゴールドアリュール エスポワールシチー スマートファルコン コパノリッキー ゴールドドリーム クリソベリル カネヒキリ",
    "キングマンボ": "ビーチパトロール Lemon_Drop_Kid Kingmambo キングカメハメハ ロードカナロア ドゥラメンテ ルーラーシップ レイデオロ リオンディーズ ホッコータルマエ ミッキーロケット トゥザグローリー ベルシャザール ラブリーデイ サートゥルナーリア タイトルホルダー エイシンフラッシュ ワークフォース キングマンボ ダノンスマッシュ ステルヴィオ アドマイヤムーン_ ",
    "ロベルト": "タニノギムレット Dynaformer Kris_S. Roberto Silver_Hawk エピファネイア モーリス スクリーンヒーロー シンボリクリスエス グラスワンダー ルヴァンスレーヴ エフフォーリア ブライアンズタイム ナダル ジャックドール ゴールドアクター ピクシーナイト",
    "欧州ノーザンD": "モズアスコット サンダースノー ファスリエフ スパイキュール Singspiel Invincible_Spirit Sea_The_Stars Galileo Frankel Sadler's_Wells Danehill Montjeu Monsun Dansili Kitten's_Joy Nureyev Dubawi_ Oasis_Dream Exceed_And_Excel Lope_de_Vega Siyouni ハービンジャー ノヴェリスト サトノクラウン フランケル ガリレオ ニューアプローチ メイショウサムソン タートルボウル サドラーズウェルズ デインヒル モンジュー モンズーン ダンシリ ノーザンテースト キトゥンズジョイ ケープブランコ",
    "ストームキャット": "ミスターメロディ シャンハイボビー Shamardal Storm_Cat Giant's_Causeway Scat_Daddy Into_Mischief Harlan's_Holiday Henny_Hughes Johannesburg ヘニーヒューズ ドレフォン ディスクリートキャット ジャイアンツコーズウェイ ブリックスアンドモルタル ヨハネスブルグ スキャットダディ ミスチヴィアスアレックス アジアエクスプレス モーニン エスケンデレヤ ノーネイネヴァー ストームキャット エーシンジーライン",
    "米国ダート型": "エンパイアメーカー アイルハヴアナザー パイロ シニスターミニスター マジェスティックウォリアー カジノドライヴ サウスヴィグラス シスキン クロフネ フレンチデピュティ アフリート エンドスウィープ フォーティナイナー アンブライドルズソング ディストーティドヒューマー ミスタープロスペクター シーキングザゴールド タピット スマートストライク ストリートクライ デピュティミニスター オーサムアゲイン エーピーインディ シアトルスルー ダノンレジェンド ニューイヤーズデイ カリフォルニアクローム アメリカンファラオ ナイキスト ルーラーオンアイス マインドユアビスケッツ ダンカーク レッドファルクス フォーウィールドライブ タワーオブロンドン ワイルドラッシュ スウェプトオーヴァーボード Speightstown Distorted_Humor Tapit Mineshaft Unbridled's_Song Mr._Prospector Gone_West A.P._Indy Into_Mischief_ American_Pharoah Quality_Road Curlin Ghostzapper Awesome_Again",
    "ナスルーラ": "サクラバクシンオー ビッグアーサー ショウナンカンプ グランプリボス バゴ トニービン ジャングルポケット",
}
SIRE_LINE = {}
for line, names in LINES.items():
    for n in names.split():
        if not n.endswith("_"):
            SIRE_LINE[n.replace("_", " ")] = line
STRAIGHT = {"東京": "長", "新潟": "長", "京都": "中", "阪神": "中", "中京": "中"}


def clamp(x, a=0.0, b=100.0):
    return max(a, min(b, x))


def jname(s):
    return re.sub(r"[\s◇▲△☆★]", "", s or "")


def ddays(a, b):
    f = lambda s: dt.date(int(s[:4]), int(s[4:6]), int(s[6:]))
    return (f(a) - f(b)).days


def waku_of(no, n):
    if n <= 8:
        return no
    base, extra, c = n // 8, n % 8, 0
    for f in range(1, 9):
        c += base + (1 if f > 8 - extra else 0)
        if no <= c:
            return f
    return 8


def eff_going(going, weather):
    G = ["良", "稍重", "重", "不良"]
    i = G.index(going) if going in G else 0
    if weather in ("雨", "雪"):
        i = min(3, i + 1)
    return G[i]


def blood_fit(line, surface, dist, g):
    b = BLOOD.get(line, BLOOD["その他"])
    sf = b[1] if surface == "ダート" else b[0]
    dv = b[2] if dist <= 1400 else b[3] if dist <= 2200 else b[4]
    if g in ("重", "不良"):
        return sf * 0.4 + dv * 0.35 + b[5] * 0.25
    if g == "稍重":
        return sf * 0.45 + dv * 0.4 + b[5] * 0.15
    return sf * 0.5 + dv * 0.5


def rate_mark(rows):
    """条件別の3着内率を ◎○△× に変換（出走が少ない馬は平均側に寄せる）。"""
    n = len(rows)
    if n == 0:
        return "○"
    top3 = sum(1 for h in rows if h["place"] and h["place"] <= 3)
    q = (top3 + 0.6) / (n + 2)
    return "◎" if q >= 0.5 else "○" if q >= 0.3 else "△" if q >= 0.15 else "×"


def rank_table(counts, min_n):
    """{名前: [出走, 3着内]} を S/A/B/C に格付け。"""
    rated = sorted(((v[1] / v[0], k) for k, v in counts.items() if v[0] >= min_n), reverse=True)
    out, N = {}, len(rated)
    for i, (_, k) in enumerate(rated):
        r = i / max(N, 1)
        out[k] = "S" if r < 0.10 else "A" if r < 0.35 else "B" if r < 0.70 else "C"
    return out


class World:
    def __init__(self, races, horses, test_from):
        self.races, self.horses = races, horses
        self.by_rid = races
        # 騎手・厩舎の格付けは検証期間より前のデータだけで作る（未来の成績を混ぜない）
        jc, tc = defaultdict(lambda: [0, 0]), defaultdict(lambda: [0, 0])
        for h in horses.values():
            for r in h["hist"]:
                if "20260101" <= r["date"] < test_from and r["place"]:
                    top = 1 if r["place"] <= 3 else 0
                    j = jc[jname(r["jockey"])]
                    j[0] += 1; j[1] += top
                    if h["trainer"]:
                        t = tc[jname(h["trainer"])]
                        t[0] += 1; t[1] += top
        self.jrank = rank_table(jc, 30)
        self.trank = rank_table(tc, 20)
        # 馬ごとの、結果ページ（通過順・上がり）が手元にあるレース
        self.cached = defaultdict(list)
        for rid, r in races.items():
            for x in r["runners"]:
                self.cached[x["hid"]].append(rid)

    def past(self, hid, date):
        h = self.horses.get(hid)
        if not h:
            return []
        return [r for r in h["hist"] if r["date"] < date and r["surface"] != "障害" and "障害" not in r["race"]
                and r["status"] not in ("除外", "取消")]

    def style_of(self, hid, date):
        ratios, leads = [], 0
        for rid in self.cached[hid]:
            r = self.by_rid[rid]
            if r["date"] >= date:
                continue
            x = next(z for z in r["runners"] if z["hid"] == hid)
            if x["corners"]:
                n = len(r["runners"])
                ratios.append(x["corners"][0] / n)
                leads += x["corners"][0] == 1
        if not ratios:
            return None
        ratios = ratios[-3:]
        m = sum(ratios) / len(ratios)
        if leads / len(ratios) >= 0.5:
            return "逃"
        return "先" if m <= 0.3 else "差" if m <= 0.65 else "追"

    def prev_detail(self, hid, prev):
        """前走の着差（秒）と上がり順位。結果ページが手元にあれば正確に、なければ着順から概算。"""
        r = self.by_rid.get(prev["rid"]) if prev.get("rid") else None
        if r:
            xs = [z for z in r["runners"] if z["time"]]
            me = next((z for z in r["runners"] if z["hid"] == hid), None)
            if me and me["time"] and xs:
                win = min(z["time"] for z in xs)
                if me["place"] == 1:
                    second = sorted(z["time"] for z in xs)[1] if len(xs) > 1 else win
                    margin = -(second - win)
                else:
                    margin = min(3.0, me["time"] - win)
                ag = [z["agari"] for z in r["runners"] if z["agari"]]
                arank = 1 + sum(1 for a in ag if me["agari"] and a < me["agari"]) if me["agari"] else 5
                return margin, arank
        p = prev["place"]
        if not p:
            return 1.5, 8
        return (-0.1 if p == 1 else min(2.0, (p - 1) * 0.15)), 5


def build_race(world, r):
    """1レース分の特徴量（ツールの出馬表と同じ項目）を作る。"""
    date = r["date"]
    runners = [x for x in r["runners"] if x.get("odds") and x["status"] not in ("取消", "除外")]
    if len(runners) < 5:
        return None
    rows = []
    rid_place = defaultdict(dict)
    for x in runners:
        for h in world.past(x["hid"], date):
            if h["rid"] and h["place"]:
                rid_place[h["rid"]][x["hid"]] = h["place"]
    for x in runners:
        hist = world.past(x["hid"], date)
        hinfo = world.horses.get(x["hid"], {})
        prev = hist[0] if hist else None
        form = [h["place"] if h["place"] else 14 for h in hist[:3]]
        if prev:
            margin, arank = world.prev_detail(x["hid"], prev)
            cls = "昇" if r["lvl"] > prev["lvl"] else "降" if r["lvl"] < prev["lvl"] else "同"
            wk = ddays(date, prev["date"]) / 7
            pj = jname(prev["jockey"])
        else:
            margin, arank, cls, wk, pj = 0.5, 5, "同", 6, None
        same = [h for h in hist if h["surface"] == r["surface"]]
        dist_m = rate_mark([h for h in same if abs(h["dist"] - r["dist"]) <= 200])
        course_m = rate_mark([h for h in same if h["venue"] == r["venue"]])
        ground_m = rate_mark([h for h in same if h["going"] in ("重", "不良")])
        j = jname(x["jockey"])
        jr = world.jrank.get(j, "B")
        if pj is None or pj == j:
            swap = "継続"
        else:
            pr = world.jrank.get(pj, "B")
            order = "SABC"
            swap = "強化" if order.index(jr) < order.index(pr) else "弱化" if order.index(jr) > order.index(pr) else \
                ("継続" if any(jname(h["jockey"]) == j for h in hist) else "テン乗り")
        rows.append({
            "hid": x["hid"], "no": x["no"], "name": x["name"], "odds": x["odds"], "place": x["place"],
            "style": world.style_of(x["hid"], date), "sex": x["sex"], "age": x["age"], "form": form,
            "margin": margin, "cls": cls, "agari": arank, "dist": dist_m, "course": course_m, "ground": ground_m,
            "sire": SIRE_LINE.get(hinfo.get("sire", ""), "その他"), "dam": SIRE_LINE.get(hinfo.get("damsire", ""), "その他"),
            "jockey": jr, "swap": swap, "trainer": world.trank.get(jname(x["trainer"]), "B"),
            "kin": x["kin"], "bw": x["bwd"] or 0, "wk": wk, "debut": prev is None,
        })
    # 相手関係: 過去の同じレースで先着した相手の数と、先着された相手の数
    for a in rows:
        won = lost = 0
        for b in rows:
            if a is b:
                continue
            w = l = False
            for rid, pl in rid_place.items():
                if a["hid"] in pl and b["hid"] in pl:
                    if pl[a["hid"]] < pl[b["hid"]]:
                        w = True
                    else:
                        l = True
            won += w; lost += l
        a["h2h"] = clamp((won - lost) * 4, -12, 12)
    return {"rid": r["rid"], "date": date, "venue": r["venue"], "surface": r["surface"], "dist": r["dist"],
            "going": r["going"], "weather": r["weather"], "lvl": r["lvl"], "name": r["name"], "rows": rows, "pay": r["pay"]}


def score_race(R):
    rows = R["rows"]
    n = len(rows)
    known = [x["style"] for x in rows if x["style"]]
    N, S = known.count("逃"), known.count("先")
    nn = max(len(known), 1)
    if N == 0:
        pace = "ミドル" if S / nn >= 0.4 else "スロー"
    elif N >= 3 or (N == 2 and S / nn >= 0.35):
        pace = "ハイ"
    elif N == 1 and S / nn < 0.35:
        pace = "スロー"
    else:
        pace = "ミドル"
    g = eff_going(R["going"], "雨" if "雨" in R["weather"] else R["weather"])
    kin_avg = sum(x["kin"] for x in rows) / n
    straight = STRAIGHT.get(R["venue"], "短")
    temp = 12
    out = []
    for x in rows:
        wt, a, ws = [0.5, 0.3, 0.2], 0.0, 0.0
        for i, p in enumerate(x["form"]):
            a += wt[i] * clamp(100 - (p - 1) * 11); ws += wt[i]
        abl = a / ws if ws else 45
        abl += clamp(-x["margin"] * 30, -25, 15)
        abl += -8 if x["cls"] == "昇" else 8 if x["cls"] == "降" else 0
        abl += x["h2h"]
        agr = clamp(100 - (x["agari"] - 1) * 10, 30, 100)
        gw = 0.3 if g in ("重", "不良") else 0.15 if g == "稍重" else 0.05
        apt = LV[x["dist"]] * (0.6 - gw / 2) + LV[x["course"]] * (0.4 - gw / 2) + LV[x["ground"]] * gw
        bld = blood_fit(x["sire"], R["surface"], R["dist"], g) * 0.65 + blood_fit(x["dam"], R["surface"], R["dist"], g) * 0.35
        st = x["style"]
        if st is None:
            pac = 65.0
        else:
            pac = PACE[pace][st]
            front = st in ("逃", "先")
            if st == "逃" and N == 1:
                pac += 12
            if straight == "長":
                pac += {"逃": -6, "先": -2, "差": 8, "追": 10}[st]
            if straight == "短":
                pac += {"逃": 8, "先": 5, "差": -3, "追": -10}[st]
            if R["surface"] == "ダート":
                pac += {"逃": 6, "先": 5, "差": -2, "追": -6}[st]
            wk_ = waku_of(x["no"], n)
            if front:
                pac += 5 if wk_ <= 2 else -5 if wk_ >= 7 else 0
            if st == "逃" and N >= 2 and wk_ >= 6:
                pac -= 6
        jky = RK[x["jockey"]] + {"継続": 3, "強化": 8, "弱化": -8, "テン乗り": -3}[x["swap"]]
        trn = RK[x["trainer"]]
        bw, wks = x["bw"], x["wk"]
        bws = 55 if bw >= 10 else 45 if bw <= -10 else 80 - abs(bw) * 1.5
        wkscore = 55 if wks <= 1 else 66 if wks <= 2 else 86 if wks <= 10 else 70 if wks <= 20 else 50
        cnd = 3 * 20 * 0.3 + 80 * 0.3 + bws * 0.2 + wkscore * 0.2  # パドック3・調教Bは中立値
        ag = x["age"]
        age = 70 if ag <= 2 else 82 if ag == 3 else 90 if ag <= 5 else 78 if ag == 6 else 66 if ag == 7 else 56
        if x["sex"] == "牝" and temp >= 25:
            age += 8
        kin = clamp(70 - (x["kin"] - kin_avg) * 8, 30, 100)
        out.append([clamp(abl), agr, clamp(apt), clamp(bld), clamp(pac), clamp(jky), trn, clamp(cnd), clamp(age), kin])
    return np.array(out, dtype=float), pace


def prepare(world, races, dfrom, dto):
    out = []
    for rid in sorted(races, key=lambda k: (races[k]["date"], k)):
        r = races[rid]
        if not (dfrom <= r["date"] <= dto):
            continue
        R = build_race(world, r)
        if not R or not any(x["place"] == 1 for x in R["rows"]):
            continue
        X, pace = score_race(R)
        odds = np.array([x["odds"] for x in R["rows"]])
        inv = 1 / odds
        R.update(X=X, pace=pace, market=inv / inv.sum(), win=next(i for i, x in enumerate(R["rows"]) if x["place"] == 1))
        out.append(R)
    return out


def probs(R, beta, b):
    z = R["X"] @ beta
    z = z - z.max()
    e = np.exp(z)
    pm = e / e.sum()
    return (1 - b) * pm + b * R["market"], pm


def nll(params, data):
    beta, b = params[:-1], params[-1]
    s = 0.0
    for R in data:
        p, _ = probs(R, beta, b)
        s -= math.log(max(p[R["win"]], 1e-12))
    return s / len(data)


def from_weights(w, T=10.0):
    v = np.array([w[k] for k in PIL], dtype=float)
    return v / v.sum() / T


def fit(data, b_fixed=None, init=None):
    from scipy.optimize import minimize  # 直前計算(live.py)では使わないので、ここで読み込む
    x0 = np.r_[init if init is not None else from_weights(W0), 0.3 if b_fixed is None else b_fixed]
    bounds = [(0, 0.5)] * len(PIL) + ([(0.0, 1.0)] if b_fixed is None else [(b_fixed, b_fixed)])
    best = None
    for start in (x0, np.r_[np.full(len(PIL), 0.01), x0[-1]]):
        res = minimize(nll, start, args=(data,), method="L-BFGS-B", bounds=bounds)
        if best is None or res.fun < best.fun:
            best = res
    return best.x[:-1], best.x[-1], best.fun


# ---------- 買い目シミュレーション（ツールの compute() と同じ規則） ----------
def payout(R, kind, nums):
    key = {"win": "単勝", "place": "複勝", "umaren": "馬連", "wide": "ワイド", "trio": "3連複"}[kind]
    want = sorted(nums)
    for combo, yen in R["pay"].get(key, []):
        got = sorted(int(v) for v in re.findall(r"\d+", combo))
        if got == want:
            return yen
    return 0


def tool_bets(R, p, model, budget=3000):
    rows, n = R["rows"], len(R["rows"])
    odds = np.array([x["odds"] for x in rows])
    ev = p * odds
    order = list(np.argsort(-p))
    mo = list(np.argsort(-model))
    mr = {i: r for r, i in enumerate(mo)}
    pops = list(np.argsort(odds))[:3]
    danger = next((i for i in pops if mr[i] >= 4 and i != order[0]), None)
    mk = [i for i in order if i != danger]
    star, best = None, 1.15
    for i in mk[3:]:
        if odds[i] >= 10 and ev[i] >= best:
            best, star = ev[i], i
    H, O, A = mk[0], mk[1], mk[2]
    p1, gap = p[H], p[H] - p[order[1]]
    conf = "S" if p1 >= 0.3 and gap >= 0.1 else "A" if p1 >= 0.22 else "B" if p1 >= 0.15 else "C"
    groups = []
    no = lambda i: rows[i]["no"]
    if conf == "C":
        box = mk[:4]
        groups.append(["wide", [[box[a], box[c]] for a in range(4) for c in range(a + 1, 4)], 1.0])
    else:
        sh = {"S": dict(w=.3, u=.3, t=.3, d=.1), "A": dict(w=.2, u=.3, t=.4, d=.1), "B": dict(w=.2, u=.25, t=.45, d=.1)}[conf]
        if star is None:
            sh["t"] += sh["d"]; sh["d"] = 0
        win_ok = ev[H] >= 1 and conf != "B"
        groups.append(["win" if win_ok else "place", [[H]], sh["w"]])
        groups.append(["umaren", [[H, x] for x in (O, A, mk[3])], sh["u"]])
        if star is not None:
            groups.append(["wide", [[H, star]], sh["d"]])
        pt = []
        for x in (O, A, mk[3], mk[4], star):
            if x is not None and x != H and x not in pt:
                pt.append(x)
        groups.append(["trio", [[H, pt[a], pt[c]] for a in range(len(pt)) for c in range(a + 1, len(pt))], sh["t"]])
    for g in groups:
        g.append(max(100, int(budget * g[2] / len(g[1]) / 100) * 100))
    while sum(g[3] * len(g[1]) for g in groups) > budget:
        gs = [g for g in groups if g[3] > 100]
        if not gs:
            break
        g = max(gs, key=lambda g: g[3] * len(g[1]))
        g[3] -= 100
    cost = ret = 0
    for kind, tickets, _, per in groups:
        for t in tickets:
            cost += per
            ret += payout(R, kind, [no(i) for i in t]) * per / 100
    return cost, ret, conf, H


def evaluate(data, beta, b):
    st = defaultdict(float)
    by_conf = defaultdict(lambda: [0, 0.0, 0.0])
    for R in data:
        p, pm = probs(R, beta, b)
        rows = R["rows"]
        H = int(np.argmax(p))
        st["n"] += 1
        st["ll"] += -math.log(max(p[R["win"]], 1e-12))
        st["ll_mkt"] += -math.log(max(R["market"][R["win"]], 1e-12))
        st["hon_win"] += rows[H]["place"] == 1
        st["hon_top3"] += bool(rows[H]["place"] and rows[H]["place"] <= 3)
        st["tan_ret"] += payout(R, "win", [rows[H]["no"]])
        st["fuku_ret"] += payout(R, "place", [rows[H]["no"]])
        fav = int(np.argmin([x["odds"] for x in rows]))
        st["fav_win"] += rows[fav]["place"] == 1
        st["fav_ret"] += payout(R, "win", [rows[fav]["no"]])
        for i, x in enumerate(rows):  # 期待値1.2以上の単勝を全部買う
            if p[i] * x["odds"] >= 1.2:
                st["ev_cost"] += 100
                st["ev_ret"] += payout(R, "win", [x["no"]])
        cost, ret, conf, _ = tool_bets(R, p, pm)
        st["tool_cost"] += cost; st["tool_ret"] += ret
        c = by_conf[conf]; c[0] += 1; c[1] += cost; c[2] += ret
    n = st["n"]
    return {
        "レース数": int(n),
        "対数損失(低いほど良い)": round(st["ll"] / n, 4),
        "市場オッズだけの対数損失": round(st["ll_mkt"] / n, 4),
        "◎勝率": round(st["hon_win"] / n, 3), "◎複勝率": round(st["hon_top3"] / n, 3),
        "◎単勝回収率": round(st["tan_ret"] / (100 * n), 3), "◎複勝回収率": round(st["fuku_ret"] / (100 * n), 3),
        "1番人気勝率": round(st["fav_win"] / n, 3), "1番人気単勝回収率": round(st["fav_ret"] / (100 * n), 3),
        "期待値1.2以上単勝 点数": int(st["ev_cost"] / 100),
        "期待値1.2以上単勝 回収率": round(st["ev_ret"] / st["ev_cost"], 3) if st["ev_cost"] else None,
        "推奨買い目 投資": int(st["tool_cost"]), "推奨買い目 回収率": round(st["tool_ret"] / st["tool_cost"], 3) if st["tool_cost"] else None,
        "自信度別": {k: {"レース": v[0], "回収率": round(v[2] / v[1], 3) if v[1] else None} for k, v in sorted(by_conf.items())},
    }


# ---------- 交差検証（週ごとに1週ずつ抜いて学習し、抜いた週で採点） ----------
FOLDS = [("20261107", "20261108"), ("20261114", "20261115"), ("20261121", "20261123"),
         ("20261128", "20261130"), ("20261205", "20261206")]


def cross_validate(d, seed=1):
    import random
    from scipy.optimize import minimize
    Xall = np.vstack([R["X"] for R in d])
    mu, sd = Xall.mean(0), Xall.std(0) + 1e-9
    cols = list(range(len(PIL)))

    def lp(params, R, use):
        z = params[-1] * np.log(R["market"])
        if use:
            z = z + ((R["X"] - mu) / sd) @ params[:-1]
        z = z - z.max()
        p = np.exp(z)
        return np.log(p / p.sum())

    def obj(params, data, use, l2):
        return -np.mean([lp(params, R, use)[R["win"]] for R in data]) + l2 * np.sum(params[:-1] ** 2)

    per = defaultdict(list)
    for a, b in FOLDS:
        tr = [R for R in d if not (a <= R["date"] <= b)]
        te = [R for R in d if a <= R["date"] <= b]
        f = minimize(obj, np.r_[np.zeros(len(cols)), 1.0], args=(tr, True, 0.01)).x
        for R in te:
            per["オッズそのまま"].append(-math.log(R["market"][R["win"]]))
            per["オッズ+十原則を再学習"].append(-lp(f, R, True)[R["win"]])
            p, _ = probs(R, from_weights(W0), 0.3)
            per["現行ツール(オッズ反映30%)"].append(-math.log(p[R["win"]]))
    diff = np.array(per["オッズ+十原則を再学習"]) - np.array(per["オッズそのまま"])
    random.seed(seed)
    bs = [np.mean(random.choices(list(diff), k=len(diff))) for _ in range(2000)]
    full = minimize(obj, np.r_[np.zeros(len(cols)), 1.0], args=(d, True, 0.01)).x
    return {
        "交差検証の対数損失": {k: round(float(np.mean(v)), 4) for k, v in per.items()},
        "十原則を足した効果(マイナスなら改善)": round(float(diff.mean()), 4),
        "その95%区間": [round(float(x), 4) for x in np.percentile(bs, [2.5, 97.5])],
        "全期間の標準化係数(オッズを考慮した上での上乗せ)": {PIL_JA[k]: round(float(v), 3) for k, v in zip(PIL, full[:-1])},
        "オッズ指数": round(float(full[-1]), 3),
    }


def odds_bands(d):
    bands = [(1, 3), (3, 5), (5, 10), (10, 20), (20, 50), (50, 1e9)]
    acc = {b: [0, 0] for b in bands}
    for R in d:
        for x in R["rows"]:
            b = next(b for b in bands if b[0] <= x["odds"] < b[1])
            acc[b][0] += 100
            acc[b][1] += payout(R, "win", [x["no"]])
    lab = lambda b: f"{b[0]}倍以上" if b[1] > 1e8 else f"{b[0]}〜{b[1]}倍未満"
    return {lab(b): {"頭数": v[0] // 100, "単勝回収率": round(v[1] / v[0], 3)} for b, v in acc.items()}


def blend_curve(d):
    beta = from_weights(W0)
    out = {}
    for b in (0.3, 0.5, 0.7, 0.9, 1.0):
        cost = ret = 0
        for R in d:
            c, r_, _, _ = tool_bets(R, *probs(R, beta, b))
            cost += c; ret += r_
        out[f"{int(b * 100)}%"] = {"対数損失": round(nll(np.r_[beta, b], d), 4), "推奨買い目回収率": round(ret / cost, 3)}
    return out


def to_weights(beta):
    s = beta.sum()
    w = {k: round(float(v / s * 100), 1) for k, v in zip(PIL, beta)} if s > 0 else dict(W0)
    return w, (1 / s if s > 0 else 10.0)


def main():
    test_from, split, end = "20261107", "20261124", "20261206"
    races = json.load(open(os.path.join(DATA, "races.json")))
    horses = json.load(open(os.path.join(DATA, "horses.json")))
    world = World(races, horses, test_from)
    allm = prepare(world, races, test_from, end)
    print("検証対象", len(allm), "レース", file=sys.stderr)
    report = {"期間": f"{test_from}〜{end}", "分割": f"学習 〜{split[:4]}/{split[4:6]}/{int(split[6:]) - 1:02d}、検証 {split[4:6]}/{split[6:]}〜"}
    groups = {"JRA全体": lambda R: True, "JRA芝": lambda R: R["surface"] == "芝", "JRAダート": lambda R: R["surface"] == "ダート"}
    final = {}
    for gname, cond in groups.items():
        d = [R for R in allm if cond(R)]
        tr = [R for R in d if R["date"] < split]
        te = [R for R in d if R["date"] >= split]
        cur = (from_weights(W0), 0.3)
        beta, b, _ = fit(tr)
        beta_m, _, _ = fit(tr, b_fixed=0.0)
        betaF, bF, _ = fit(d)
        wF, TF = to_weights(betaF)
        final[gname] = {"weights": wF, "T": round(TF, 2), "blend": round(float(bF), 2)}
        w_tr, T_tr = to_weights(beta)
        report[gname] = {
            "学習レース": len(tr), "検証レース": len(te),
            "現行ロジック（検証期間）": evaluate(te, *cur),
            "再学習ロジック（検証期間）": evaluate(te, beta, b),
            "オッズを使わない純粋ロジック（検証期間）": evaluate(te, beta_m, 0.0),
            "前半で学習した重み": {"weights": w_tr, "T": round(T_tr, 2), "blend": round(float(b), 2)},
            "全期間で再学習した最終の重み": final[gname],
        }
    report["交差検証(JRA全体)"] = cross_validate(allm)
    report["オッズ帯別の単勝回収率(全期間)"] = odds_bands(allm)
    report["オッズ反映率ごとの成績(全期間・現行の重み)"] = blend_curve(allm)
    report["データ"] = {"レース": len(allm), "出走": sum(len(R["rows"]) for R in allm),
                      "芝": sum(R["surface"] == "芝" for R in allm), "ダート": sum(R["surface"] == "ダート" for R in allm)}
    json.dump(final, open(os.path.join(HERE, "weights.json"), "w"), ensure_ascii=False, indent=1)
    json.dump(report, open(os.path.join(HERE, "report.json"), "w"), ensure_ascii=False, indent=1)
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
