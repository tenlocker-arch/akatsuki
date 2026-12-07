"""年単位データでの再学習と、オッズ超えの検証。

学習 2024-2025、検証 2026（買い方のしきい値は 2024で学習→2025で選ぶ。2026には一切合わせない）。
結果は report_years.json に保存する。
"""
import json
import math
import os
import pickle
import random
import sys
from collections import defaultdict

import numpy as np
from scipy.optimize import minimize

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from backtest import payout  # noqa: E402

D = pickle.load(open(os.path.join(HERE, "data", "dataset.pkl"), "rb"))
FEATS, RACES = D["feats"], [R for R in D["races"] if R["date"] >= "20240101"]
PIL_IDX = list(range(10))
ALL_IDX = list(range(len(FEATS)))
MAXN = 18


def tensor(races, cols):
    R = len(races)
    X = np.zeros((R, MAXN, len(cols)))
    M = np.zeros((R, MAXN), bool)
    L = np.zeros((R, MAXN))
    W = np.zeros(R, int)
    for i, r in enumerate(races):
        n = min(len(r["rows"]), MAXN)
        X[i, :n] = r["X"][:n][:, cols]
        M[i, :n] = True
        L[i, :n] = np.log(r["market"][:n])
        W[i] = r["win"] if r["win"] < MAXN else 0
    return X, M, L, W


class CLogit:
    """条件付きロジット: z = a*log(市場確率) + X·b（Xは標準化）。L2正則化つき。"""

    def __init__(self, cols, l2=0.002, use_mkt=True):
        self.cols, self.l2, self.use_mkt = cols, l2, use_mkt

    def fit(self, races):
        X, M, L, W = tensor(races, self.cols)
        flat = X[M]
        self.mu, self.sd = flat.mean(0), flat.std(0)
        self.sd[self.sd < 1e-6] = 1.0
        Xs = np.where(M[..., None], (X - self.mu) / self.sd, 0)
        k = len(self.cols)
        idx = np.arange(len(W))

        def f(theta):
            a, b = (theta[0] if self.use_mkt else 0.0), theta[1:]
            z = a * L + Xs @ b
            z = np.where(M, z, -1e9)
            zm = z.max(1, keepdims=True)
            e = np.exp(z - zm) * M
            s = e.sum(1, keepdims=True)
            p = e / s
            ll = (z[idx, W] - (np.log(s[:, 0]) + zm[:, 0])).mean()
            g_b = (Xs[idx, W] - (p[..., None] * Xs).sum(1)).mean(0)
            g_a = (L[idx, W] - (p * L).sum(1)).mean()
            loss = -ll + self.l2 * (b @ b)
            grad = np.r_[-g_a if self.use_mkt else 0.0, -g_b + 2 * self.l2 * b]
            return loss, grad
        res = minimize(f, np.r_[1.0, np.zeros(k)], jac=True, method="L-BFGS-B")
        self.theta = res.x
        return self

    def predict(self, r):
        Xs = (r["X"][:, self.cols] - self.mu) / self.sd
        z = (self.theta[0] if self.use_mkt else 0) * np.log(r["market"]) + Xs @ self.theta[1:]
        z = z - z.max()
        p = np.exp(z)
        return p / p.sum()

    def coefs(self):
        return {FEATS[c]: round(float(v), 3) for c, v in zip(self.cols, self.theta[1:])}


class GBM:
    """LightGBM（勝ち/負けの二値）。市場確率の対数も入力に入れ、レース内で正規化する。"""

    def __init__(self, n_iter=None):
        self.n_iter = n_iter

    def _xy(self, races):
        X = np.vstack([np.c_[r["X"], np.log(r["market"]), np.argsort(np.argsort(-r["market"]))] for r in races])
        y = np.concatenate([[1 if i == r["win"] else 0 for i in range(len(r["rows"]))] for r in races])
        return X, y

    def fit(self, races, valid=None):
        import lightgbm as lgb
        X, y = self._xy(races)
        params = dict(objective="binary", learning_rate=0.03, num_leaves=15, min_data_in_leaf=200,
                      feature_fraction=0.7, bagging_fraction=0.8, bagging_freq=1, lambda_l2=5.0, verbose=-1, seed=7)
        if valid is not None:
            Xv, yv = self._xy(valid)
            self.m = lgb.train(params, lgb.Dataset(X, y), 2000, valid_sets=[lgb.Dataset(Xv, yv)],
                               callbacks=[lgb.early_stopping(100, verbose=False)])
            self.n_iter = self.m.best_iteration
        else:
            self.m = lgb.train(params, lgb.Dataset(X, y), self.n_iter or 300)
        return self

    def predict(self, r):
        X = np.c_[r["X"], np.log(r["market"]), np.argsort(np.argsort(-r["market"]))]
        q = self.m.predict(X, num_iteration=self.n_iter)
        return q / q.sum()


class Market:
    def fit(self, races):
        return self

    def predict(self, r):
        return r["market"]


_PRED, _PLACE = {}, {}


def pred(model, r):
    k = (id(model), r["rid"])
    if k not in _PRED:
        _PRED[k] = model.predict(r)
    return _PRED[k]


def place_of(model, r):
    k = (id(model), r["rid"])
    if k not in _PLACE:
        _PLACE[k] = place_prob(pred(model, r))
    return _PLACE[k]


def place_prob(p, iters=4000, seed=3):
    """勝率から3着内率をシミュレーション（ツールと同じ考え方）。"""
    rng = np.random.default_rng(seed)
    g = np.log(np.maximum(p, 1e-12)) - np.log(-np.log(rng.random((iters, len(p)))))
    top3 = np.argsort(-g, axis=1)[:, :3]
    return np.bincount(top3.ravel(), minlength=len(p)) / iters


def logloss(model, races):
    return float(np.mean([-math.log(max(pred(model, r)[r["win"]], 1e-12)) for r in races]))


def bets(model, races, kind, th):
    """期待値 >= th の馬券を全部100円ずつ買ったときの [レースごとの投資, 回収] を返す。"""
    per = []
    for r in races:
        p = pred(model, r)
        c = ret = 0
        if kind == "win":
            for i, x in enumerate(r["rows"]):
                if p[i] * x["odds"] >= th:
                    c += 100; ret += payout(r, "win", [x["no"]])
        else:
            pp = place_of(model, r)
            for i, x in enumerate(r["rows"]):
                if x["fuku"] and pp[i] * x["fuku"][0] >= th:
                    c += 100; ret += payout(r, "place", [x["no"]])
        per.append((c, ret))
    return per


def roi_ci(per, seed=11, B=2000):
    c = np.array([a for a, _ in per], float)
    r = np.array([b for _, b in per], float)
    if c.sum() == 0:
        return None
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(per), (B, len(per)))
    bs = r[idx].sum(1) / np.maximum(c[idx].sum(1), 1)
    return {"点数": int(c.sum() / 100), "回収率": round(float(r.sum() / c.sum()), 3),
            "95%区間": [round(float(x), 3) for x in np.percentile(bs, [2.5, 97.5])]}


def odds_band_table(races):
    bands = [(1, 2), (2, 3), (3, 5), (5, 10), (10, 20), (20, 50), (50, 100), (100, 1e9)]
    out = {}
    for lo, hi in bands:
        per = []
        for r in races:
            c = ret = 0
            for x in r["rows"]:
                if lo <= x["odds"] < hi:
                    c += 100; ret += payout(r, "win", [x["no"]])
            per.append((c, ret))
        lab = f"{lo}倍以上" if hi > 1e8 else f"{lo}〜{hi}倍未満"
        out[lab] = roi_ci(per)
    return out


def main():
    t0, v0 = os.environ.get("TEST_FROM", "20260101"), os.environ.get("VALID_FROM", "20250101")
    tr = [r for r in RACES if r["date"] < t0]
    te = [r for r in RACES if r["date"] >= t0]
    tr24 = [r for r in tr if r["date"] < v0]
    va25 = [r for r in tr if r["date"] >= v0]
    print("学習", len(tr), "検証", len(te), file=sys.stderr)
    rep = {"データ": {"学習(2024-2025)": len(tr), "検証(2026)": len(te), "特徴量": FEATS}}
    rep["穴狙いの検証: 単勝オッズ帯別の回収率(2024-2026全レース)"] = odds_band_table(RACES)

    specs = {
        "オッズそのまま": lambda: Market(),
        "オッズ+十原則(再学習)": lambda: CLogit(PIL_IDX),
        "オッズ+全特徴量(条件付きロジット)": lambda: CLogit(ALL_IDX),
        "全特徴量のみ(オッズを使わない)": lambda: CLogit(ALL_IDX, use_mkt=False),
        "LightGBM(全特徴量+オッズ)": None,
    }
    gb_iter = GBM().fit(tr24, valid=va25).n_iter
    models_v, models_t = {}, {}
    for name, mk in specs.items():
        if mk is None:
            models_v[name] = GBM(gb_iter).fit(tr24)
            models_t[name] = GBM(gb_iter).fit(tr)
        else:
            models_v[name] = mk().fit(tr24)
            models_t[name] = mk().fit(tr)
    res = {}
    for name in specs:
        mv, mt = models_v[name], models_t[name]
        r = {"検証(2026)の対数損失": round(logloss(mt, te), 4), "2025での対数損失(2024で学習)": round(logloss(mv, va25), 4)}
        for kind, ths in (("win", [1.0, 1.1, 1.2, 1.3, 1.5, 2.0]), ("place", [1.0, 1.05, 1.1, 1.2, 1.3])):
            lab = "単勝" if kind == "win" else "複勝"
            val = {th: roi_ci(bets(mv, va25, kind, th)) for th in ths}
            cands = [th for th in ths if val[th] and val[th]["点数"] >= 200]
            best = max(cands, key=lambda th: val[th]["回収率"]) if cands else ths[0]
            r[f"{lab} しきい値ごとの回収率(2025)"] = {str(k): v for k, v in val.items()}
            r[f"{lab} 2025で選んだしきい値"] = best
            r[f"{lab} 検証(2026)の回収率"] = roi_ci(bets(mt, te, kind, best))
            r[f"{lab} 参考: 2026 全しきい値"] = {str(th): roi_ci(bets(mt, te, kind, th)) for th in ths}
        if isinstance(mt, CLogit):
            r["係数(標準化)"] = mt.coefs()
            r["オッズ指数"] = round(float(mt.theta[0]), 3)
        res[name] = r
        print(name, r["検証(2026)の対数損失"], r["単勝 検証(2026)の回収率"], r["複勝 検証(2026)の回収率"], file=sys.stderr)
    rep["モデル比較"] = res
    json.dump(rep, open(os.path.join(HERE, "report_years.json"), "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
