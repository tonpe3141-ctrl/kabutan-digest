#!/usr/bin/env python3
"""日経225 いま買い場エンジン（v3: 形を設定ファイルで持ち、毎週探し直す）

毎日の判定:  python3 screen.py screen --repo KD --mode preopen|zenba --patterns patterns.json --prev data.json --out data.json
毎週の探索:  python3 screen.py search --repo KD --patterns patterns.json --prev data.json --out patterns.json

形（パターン）は条件の部品の組み合わせ（spec）で表す。探索は部品の組み合わせを総当たりし、
直近120営業日より前（学習期間）で基準を満たし、かつ選考に使っていない直近120営業日（確認期間）でも
基準を満たした形だけを採用する。採用中の形は毎週、確認期間の成績と実際の提案の成績で見直す。
検証はどれも「シグナルの翌営業日の寄りで買い、形ごとの売りのルールで売る。同じ銘柄で取引は重ねない」。
"""
import argparse, hashlib, json, math, sys
from datetime import datetime, timedelta, timezone
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view as swv

JST = timezone(timedelta(hours=9))
START = 125          # 指標が揃う最初の日
TEST_DAYS = 120      # 確認期間（直近の営業日数）
MAX_PICKS = 5
MAX_ADOPT = {"short": 3, "mid": 3, "sshort": 3, "smid": 3}
GROUPS = ("short", "mid", "sshort", "smid")   # 買いの短期・中期、売り（空売り）の短期・中期
def gkey(s): return s["term"] if s.get("side", "buy") == "buy" else "s" + s["term"]
CRIT = {  # 採用の基準
    "short": {"train": {"n": 80, "win": 60.0, "avg": 1.0, "excess": 0.2},
              "test": {"n": 25, "win": 58.0, "avg": 0.8, "excess": 0.0}},
    "mid": {"train": {"n": 40, "win": 55.0, "avg": 2.0, "excess": 0.3},
            "test": {"n": 15, "win": 52.0, "avg": 1.0, "excess": 0.0}},
}
KEEP = {"short": {"avg": 0.3, "win": 52.0}, "mid": {"avg": 0.0, "win": 45.0}}  # 売りも同じ線（損益は売りから見た値）  # 採用中の形を残す最低線（確認期間）
LIVE_DROP = {"n": 10, "avg": 0.0}  # 実際の提案で決済10件以上・平均マイナスなら外す
REPLACE_MARGIN = 0.3
MAX_MKT_SHORT = 2     # 短期のうち「全体安（売りは全体高）の日」に限る形は最大2つ（ふだんの日にも候補が出るように）
def is_mkt(s): return "mkt_r2_lt" in s or "mkt_r2_gt" in s  # 新しい形が採用中の形を押しのけるのに要る点数の差

EXITS = {"s5_7": ("引けが5日線を上回った日の引けで売る（最長7営業日）", "s5", 7),
         "s10_10": ("引けが10日線を上回った日の引けで売る（最長10営業日）", "s10", 10),
         "fixed5": ("5営業日後の引けで手仕舞う", None, 5),
         "fixed10": ("10営業日後の引けで手仕舞う", None, 10),
         "fixed20": ("20営業日後の引けで手仕舞う", None, 20),
         "trail25_30": ("引けが25日線を割った日の引けで売る（最長30営業日）", "trail25", 30),
         "s5c_7": ("引けが5日線を下回った日の引けで買い戻す（最長7営業日）", "s5c", 7),
         "s10c_10": ("引けが10日線を下回った日の引けで買い戻す（最長10営業日）", "s10c", 10),
         "trail25c_30": ("引けが25日線を上回った日の引けで買い戻す（最長30営業日）", "trail25c", 30)}

# ---------------- データ ----------------
def sma(X, n):
    out = np.full(X.shape, np.nan)
    if X.shape[1] >= n:
        w = swv(X, n, axis=1); out[:, n - 1:] = w.mean(axis=2)
    return out

def rmax(X, n):
    out = np.full(X.shape, np.nan)
    if X.shape[1] >= n: out[:, n - 1:] = np.nanmax(swv(X, n, axis=1), axis=2)
    return out

def rmin(X, n):
    out = np.full(X.shape, np.nan)
    if X.shape[1] >= n: out[:, n - 1:] = np.nanmin(swv(X, n, axis=1), axis=2)
    return out

def rstd(X, n):
    out = np.full(X.shape, np.nan)
    if X.shape[1] >= n: out[:, n - 1:] = swv(X, n, axis=1).std(axis=2)
    return out

def rsi(X, n):
    X = np.atleast_2d(X)
    d = np.diff(X, axis=1, prepend=np.nan)
    up, dn = np.where(d > 0, d, 0.0), np.where(d < 0, -d, 0.0)
    out = np.full(X.shape, np.nan)
    if X.shape[1] <= n: return out
    au, ad = up[:, 1:n + 1].mean(1), dn[:, 1:n + 1].mean(1)
    for i in range(n + 1, X.shape[1]):
        au = (au * (n - 1) + up[:, i]) / n; ad = (ad * (n - 1) + dn[:, i]) / n
        with np.errstate(all="ignore"):
            out[:, i] = np.where(ad == 0, 100.0, 100 - 100 / (1 + au / ad))
    return out

def shift(X, k):  # X[:, t-k] を t の位置へ
    out = np.full(X.shape, np.nan)
    if k > 0: out[:, k:] = X[:, :-k]
    elif k < 0: out[:, :k] = X[:, -k:]
    else: out = X.copy()
    return out

def xrank(X):
    out = np.full(X.shape, np.nan)
    for t in range(X.shape[1]):
        col = X[:, t]; ok = ~np.isnan(col)
        if ok.sum() >= 50: out[ok, t] = col[ok].argsort().argsort() / (ok.sum() - 1)
    return out

def load(repo, mode, check_day=True):
    ohlc = json.load(open(f"{repo}/docs/data/cache/ohlc.json", encoding="utf-8"))
    comp = json.load(open(f"{repo}/docs/data/nikkei225.json", encoding="utf-8"))["components"]
    now = datetime.now(JST); today = now.date().isoformat()
    if check_day:
        try:
            hol = (json.load(open(f"{repo}/docs/data/flows.json", encoding="utf-8")).get("holidays") or {}).get("days") or {}
        except Exception:
            hol = {}
        if today in hol or now.weekday() >= 5:
            raise SystemExit(f"HOLIDAY: {today} は東証の休業日（{hol.get(today, '土日')}）")
    provisional = mode == "zenba"
    meta = {"ohlc_updated_at": ohlc.get("updated_at")}
    zprice = {}
    if provisional:
        latest = json.load(open(f"{repo}/docs/data/latest.json", encoding="utf-8"))
        z = (latest.get("slots") or {}).get("zenba") or {}
        meta["zenba_updated_at"] = z.get("updated_at")
        if (z.get("updated_at") or "")[:10] != today:
            raise SystemExit(f"STALE_ZENBA: 前場データの日付 {(z.get('updated_at') or '')[:10]} が今日 {today} ではない")
        for r in (z.get("data") or {}).get("constituents") or []:
            if r.get("price"): zprice[r["code"]] = float(r["price"])
    dates = list(ohlc["dates"]); n0 = len(dates)
    drop_last = provisional and dates and dates[-1] == today
    if drop_last: dates = dates[:-1]
    if provisional: dates = dates + [today]
    codes, metas, arrs = [], [], []
    for cm in comp:
        rows = ohlc["stocks"].get(cm["code"])
        if not rows: continue
        rows = rows[-n0:]
        if drop_last: rows = rows[:-1]
        arr = np.array([[np.nan if x is None else float(x) for x in (r or [None] * 5)] for r in rows], dtype=float)
        if provisional:
            p = zprice.get(cm["code"])
            if p is None: continue
            arr = np.vstack([arr, [p, p, p, p, np.nan]])  # 前場の高安・出来高は手に入らない
        if len(arr) != len(dates): continue
        codes.append(cm["code"]); metas.append(cm); arrs.append(arr)
    A = np.stack(arrs)  # S x T x 5
    M = {"o": A[:, :, 0], "h": A[:, :, 1], "l": A[:, :, 2], "c": A[:, :, 3], "v": A[:, :, 4],
         "dates": dates, "codes": codes, "metas": metas, "provisional": provisional, "meta": meta, "today": today}
    features(M)
    return M

def features(M):
    o, h, l, c, v = M["o"], M["h"], M["l"], M["c"], M["v"]
    with np.errstate(all="ignore"):
        for n in (5, 10, 20, 25, 75, 200): M[f"s{n}"] = sma(c, n)
        M["r2"], M["r14"] = rsi(c, 2), rsi(c, 14)
        pc = shift(c, 1)
        tr = np.nanmax(np.stack([h - l, np.abs(h - pc), np.abs(l - pc)]), axis=0)
        M["atr"] = sma(np.nan_to_num(tr), 14); M["atrp"] = M["atr"] / c
        sd = rstd(c, 20); M["bbu"], M["bbl"] = M["s20"] + 2 * sd, M["s20"] - 2 * sd
        M["bbw"] = (M["bbu"] - M["bbl"]) / M["s20"]; M["bbw_min120"] = rmin(M["bbw"], 120)
        M["v20"] = sma(np.nan_to_num(v), 20); M["vr"] = v / shift(M["v20"], 1)
        M["hh60"] = shift(rmax(c, 60), 1); M["hh20"] = shift(rmax(c, 20), 1); M["hi60"] = rmax(h, 60)
        M["ret5"] = c / shift(c, 5) - 1; M["ret60"] = c / shift(c, 60) - 1; M["ret120"] = c / shift(c, 120) - 1
        M["atr_rank"] = xrank(M["atrp"]); M["mom_rank"] = xrank(M["ret60"]); M["rank120"] = xrank(M["ret120"])
        M["low3"] = rmin(l, 3); M["minr14_5"] = shift(rmin(M["r14"], 5), 1)
        M["ph"] = shift(h, 1)
        ew = np.nanmean(c / c[:, [0]], axis=0)[None, :]
        M["mkt_r2"] = np.repeat(rsi(ew, 2), c.shape[0], axis=0)
        M["mkt_up"] = np.repeat(ew > sma(ew, 25), c.shape[0], axis=0)
        M["s75up"] = M["s75"] > shift(M["s75"], 10)
        M["s75dn"] = M["s75"] < shift(M["s75"], 10)
        M["mkt_dn"] = np.repeat(ew < sma(ew, 25), c.shape[0], axis=0)
        M["ll60"] = shift(rmin(c, 60), 1); M["ll20"] = shift(rmin(c, 20), 1); M["lo60"] = rmin(l, 60)
        M["high3"] = rmax(h, 3); M["maxr14_5"] = shift(rmax(M["r14"], 5), 1); M["pl"] = shift(l, 1)
        dcx = (M["s25"] < M["s75"]) & (shift(M["s25"], 1) >= shift(M["s75"], 1))
        M["dc20"] = rmax(dcx.astype(float), 20) > 0
        cross = (M["s25"] > M["s75"]) & (shift(M["s25"], 1) <= shift(M["s75"], 1))
        M["gc20"] = rmax(cross.astype(float), 20) > 0
        M["sq5"] = shift(rmax((M["bbw"] <= M["bbw_min120"] * 1.05).astype(float), 5), 1) > 0
    T = c.shape[1]
    M["T"] = T
    M["last"] = T - 1
    M["bt_last"] = T - 2 if M["provisional"] else T - 1  # 仮の当日足は検証に使わない
    # 225等金額の基準: B[t, x] = 翌日寄り(t+1) → x の引けの平均騰落
    O1 = shift(o, -1)
    B = np.full((T, T), np.nan)
    with np.errstate(all="ignore"):
        for t in range(START, T - 1):
            B[t] = np.nanmean(c / O1[:, [t]], axis=0) - 1
    M["B"] = B
    M["_exit"] = {}

# ---------------- 形 ----------------
def T_(x): return x is not None

def signal(M, s, live_novol=False):
    """spec s の点灯（S x T のbool）。live_novol: 当日の出来高の条件を外す（前場モード）"""
    c, o, h, l = M["c"], M["o"], M["h"], M["l"]
    with np.errstate(all="ignore"):
        m = np.ones(c.shape, bool)
        tr = s.get("trend")
        if tr == "above200": m &= c > M["s200"]
        elif tr == "up": m &= (c > M["s200"]) & M["s75up"]
        elif tr == "stack": m &= (M["s25"] > M["s75"]) & (M["s75"] > M["s200"]) & M["s75up"]
        elif tr == "below200": m &= c < M["s200"]
        elif tr == "down": m &= (c < M["s200"]) & M["s75dn"]
        elif tr == "stackdn": m &= (M["s25"] < M["s75"]) & (M["s75"] < M["s200"]) & M["s75dn"]
        if T_(s.get("r2_gt")): m &= M["r2"] > s["r2_gt"]
        if T_(s.get("mkt_r2_gt")): m &= M["mkt_r2"] > s["mkt_r2_gt"]
        if s.get("mkt_dn"): m &= M["mkt_dn"]
        if T_(s.get("mom_rank_le")): m &= M["mom_rank"] <= s["mom_rank_le"]
        if T_(s.get("ret5_gt")): m &= M["ret5"] > s["ret5_gt"]
        if T_(s.get("dev25_gt")): m &= c / M["s25"] - 1 > s["dev25_gt"]
        if T_(s.get("r2_lt")): m &= M["r2"] < s["r2_lt"]
        if T_(s.get("mkt_r2_lt")): m &= M["mkt_r2"] < s["mkt_r2_lt"]
        if s.get("mkt_up"): m &= M["mkt_up"]
        if T_(s.get("atr_rank_ge")): m &= M["atr_rank"] >= s["atr_rank_ge"]
        if T_(s.get("mom_rank_ge")): m &= M["mom_rank"] >= s["mom_rank_ge"]
        if T_(s.get("ret5_lt")): m &= M["ret5"] < s["ret5_lt"]
        if T_(s.get("dev25_lt")): m &= c / M["s25"] - 1 < s["dev25_lt"]
        intraday = False
        tg = s.get("trigger")
        if tg == "hammer": m &= (c > o) & ((c - l) > 2 * np.abs(o - c)) & (M["low3"] < M["bbl"]); intraday = True
        elif tg == "ibs": m &= ((c - l) / (h - l) < 0.15) & (h > l) & (c < shift(c, 1)); intraday = True
        elif tg == "reversal": m &= c > M["ph"]
        elif tg == "bbl3": m &= (M["low3"] < M["bbl"]) & (c > M["bbl"]); intraday = True
        elif tg == "shooting": m &= (c < o) & ((h - c) > 2 * np.abs(o - c)) & (M["high3"] > M["bbu"]); intraday = True
        elif tg == "ibs_hi": m &= ((c - l) / (h - l) > 0.85) & (h > l) & (c > shift(c, 1)); intraday = True
        elif tg == "reversal_dn": m &= c < M["pl"]
        elif tg == "bbu3": m &= (M["high3"] > M["bbu"]) & (c < M["bbu"]); intraday = True
        en = s.get("entry")
        if en == "break60": m &= c > M["hh60"]
        elif en == "break60v": m &= (c > M["hh60"]) & (live_novol | (M["vr"] > 1.5))
        elif en == "break20v": m &= (c > M["hh20"]) & (live_novol | (M["vr"] > 2.0))
        elif en == "squeeze": m &= M["sq5"] & (c > M["bbu"])
        elif en == "gcdip": m &= M["gc20"] & (shift(M["low3"], 1) <= M["s25"] * 1.015) & (c > M["ph"]) & (c > M["s25"])
        elif en == "rsdip":
            dd = c / M["hi60"] - 1
            m &= (dd >= -0.20) & (dd <= -0.08) & (M["minr14_5"] < 45) & (c > M["ph"])
        elif en == "break60dn": m &= c < M["ll60"]
        elif en == "break60dnv": m &= (c < M["ll60"]) & (live_novol | (M["vr"] > 1.5))
        elif en == "break20dnv": m &= (c < M["ll20"]) & (live_novol | (M["vr"] > 2.0))
        elif en == "squeeze_dn": m &= M["sq5"] & (c < M["bbl"])
        elif en == "dcrally": m &= M["dc20"] & (shift(M["high3"], 1) >= M["s25"] * 0.985) & (c < M["pl"]) & (c < M["s25"])
        elif en == "wkrally":
            up = c / M["lo60"] - 1
            m &= (up >= 0.08) & (up <= 0.20) & (M["maxr14_5"] > 55) & (c < M["pl"])
        m &= ~np.isnan(c)
        if M["provisional"] and intraday: m[:, -1] = False  # 前場では当日の高安が無い
    return m

def needs_vol(s): return s.get("entry") in ("break60v", "break20v", "break60dnv", "break20dnv")

def exit_mat(M, key):
    """各 (銘柄, シグナル日 t) の売る日のインデックス（-1 は未決済）"""
    if key in M["_exit"]: return M["_exit"][key]
    _, rule, H = EXITS[key]
    c, L = M["c"], M["bt_last"]
    S, T = c.shape
    X = np.full((S, T), -1, int)
    tt = np.arange(T)[None, :].repeat(S, 0)
    for j in range(1, H + 1):
        cj = shift(c, -j)
        with np.errstate(all="ignore"):
            if rule == "s5": cond = cj > shift(M["s5"], -j)
            elif rule == "s10": cond = cj > shift(M["s10"], -j)
            elif rule == "trail25": cond = cj < shift(M["s25"], -j)
            elif rule == "s5c": cond = cj < shift(M["s5"], -j)
            elif rule == "s10c": cond = cj < shift(M["s10"], -j)
            elif rule == "trail25c": cond = cj > shift(M["s25"], -j)
            else: cond = np.zeros((S, T), bool)
        ok = (X == -1) & cond & (tt + j <= L)
        X[ok] = (tt + j)[ok]
    fin = (X == -1) & (tt + H <= L)
    X[fin] = (tt + H)[fin]
    M["_exit"][key] = X
    return X

def evaluate(M, s, mask=None, t0=START, t1=None, novol=False):
    """形 s の検証。同じ銘柄で取引を重ねない。返り値は集計と (s,t) の一覧"""
    if mask is None: mask = signal(M, s, novol)
    t1 = M["bt_last"] - 1 if t1 is None else t1
    X = exit_mat(M, s["exit"]); o1 = shift(M["o"], -1); c = M["c"]; B = M["B"]
    sg = -1.0 if s.get("side") == "sell" else 1.0  # 売りは値下がりが利益
    rets, exc, days, tts, pairs = [], [], [], [], []
    for si in range(mask.shape[0]):
        idx = np.nonzero(mask[si, t0:t1 + 1])[0] + t0
        nxt = -1
        for t in idx:
            if t < nxt: continue
            x = X[si, t]
            if x < 0: break
            e = o1[si, t]
            if not e > 0 or not c[si, x] > 0: nxt = t + 1; continue
            r = sg * (c[si, x] / e - 1)
            rets.append(r); exc.append(r - sg * B[t, x]); days.append(x - t); tts.append(t); pairs.append((si, t))
            nxt = x
    return summarize(rets, exc, days), np.array(tts), pairs

def summarize(rets, exc, days):
    R, E = np.array(rets), np.array(exc); n = len(R)
    if not n: return {"n": 0, "win": None, "avg": None, "median": None, "excess": None, "avg_days": None, "worst10": None}
    return {"n": n, "win": round(float((R > 0).mean()) * 100, 1), "avg": round(float(R.mean()) * 100, 2),
            "median": round(float(np.median(R)) * 100, 2), "excess": round(float(np.nanmean(E)) * 100, 2),
            "avg_days": round(float(np.mean(days)), 1), "worst10": round(float(np.percentile(R, 10)) * 100, 2)}

LABEL = {
    "trend": {"above200": "200日線の上", "up": "上昇トレンド（200日線の上・75日線が上向き）", "stack": "25>75>200日線の上向きの並び",
              "below200": "200日線の下", "down": "下降トレンド（200日線の下・75日線が下向き）", "stackdn": "25<75<200日線の下向きの並び"},
    "trigger": {"hammer": "-2σ付近の下ヒゲ陽線", "ibs": "安値近くで引け（IBS<0.15）", "reversal": "前日高値を上抜いて引け", "bbl3": "-2σ割れからの戻し",
                "shooting": "+2σ付近の上ヒゲ陰線", "ibs_hi": "高値近くで引け（IBS>0.85）", "reversal_dn": "前日安値を割って引け", "bbu3": "+2σ超えからの押し戻し"},
    "entry": {"break60": "60日高値の更新", "break60v": "出来高を伴う60日高値の更新", "break20v": "出来高2倍での20日高値の更新",
              "squeeze": "スクイーズからの上放れ", "gcdip": "ゴールデンクロス後の最初の押しからの反発", "rsdip": "高値から8〜20%の調整明けの反転",
              "break60dn": "60日安値の更新", "break60dnv": "出来高を伴う60日安値の更新", "break20dnv": "出来高2倍での20日安値の更新",
              "squeeze_dn": "スクイーズからの下放れ", "dcrally": "デッドクロス後の最初の戻りからの反落", "wkrally": "安値から8〜20%の戻りの失速"},
}

def parts(s):
    p = []
    if s.get("trend"): p.append(LABEL["trend"][s["trend"]])
    if T_(s.get("mkt_r2_lt")): p.append(f"市場全体が売られた日（225平均の2日RSI<{s['mkt_r2_lt']}）")
    if T_(s.get("mkt_r2_gt")): p.append(f"市場全体が買われた日（225平均の2日RSI>{s['mkt_r2_gt']}）")
    if s.get("mkt_up"): p.append("市場全体が25日線の上")
    if s.get("mkt_dn"): p.append("市場全体が25日線の下")
    if T_(s.get("mom_rank_le")): p.append(f"3か月の上昇率が225の下位{round(s['mom_rank_le'] * 100)}%")
    if T_(s.get("r2_gt")): p.append(f"2日RSI>{s['r2_gt']}")
    if T_(s.get("ret5_gt")): p.append(f"5日で{s['ret5_gt'] * 100:.0f}%超の上げ")
    if T_(s.get("dev25_gt")): p.append(f"25日線からの下方乖離{abs(s['dev25_gt']) * 100:.0f}%未満")
    if T_(s.get("atr_rank_ge")): p.append(f"値動きの大きさが225の上位{round((1 - s['atr_rank_ge']) * 100)}%")
    if T_(s.get("mom_rank_ge")): p.append(f"3か月の上昇率が225の上位{round((1 - s['mom_rank_ge']) * 100)}%")
    if T_(s.get("r2_lt")): p.append(f"2日RSI<{s['r2_lt']}")
    if T_(s.get("ret5_lt")): p.append(f"5日で{abs(s['ret5_lt']) * 100:.0f}%超の下げ")
    if T_(s.get("dev25_lt")): p.append(f"25日線からの上方乖離{s['dev25_lt'] * 100:.0f}%未満")
    if s.get("trigger"): p.append(LABEL["trigger"][s["trigger"]])
    if s.get("entry"): p.append(LABEL["entry"][s["entry"]])
    return p

def title(s):
    """短い名前"""
    if s.get("side") == "sell":
        if s["term"] == "short":
            head = "全体高の日の" if T_(s.get("mkt_r2_gt")) else ""
            trig = LABEL["trigger"].get(s.get("trigger"))
            core = trig or (f"2日RSI>{s['r2_gt']}の買われすぎ" if T_(s.get("r2_gt")) else "急騰")
            size = "値動きの大きい" if T_(s.get("atr_rank_ge")) else ""
            base = {"down": "下降株", "below200": "200日線の下の株"}.get(s.get("trend"), "株")
            return f"売り: {head}{size}{base}の{core}"
        return "売り: " + LABEL["entry"][s["entry"]] + ("（弱い銘柄）" if T_(s.get("mom_rank_le")) else "")
    if s["term"] == "short":
        head = "全体安の日の" if T_(s.get("mkt_r2_lt")) else ""
        trig = LABEL["trigger"].get(s.get("trigger"))
        core = trig or (f"2日RSI<{s['r2_lt']}の売られすぎ" if T_(s.get("r2_lt")) else "急落")
        size = "値動きの大きい" if T_(s.get("atr_rank_ge")) else ""
        return f"{head}{size}上昇株の{core}"
    core = LABEL["entry"][s["entry"]]
    extra = "（強い銘柄）" if T_(s.get("mom_rank_ge")) else ""
    return core + extra

SHORTNAME = {
    "hammer": "下ヒゲ陽線", "ibs": "安値引け", "reversal": "前日高値超え", "bbl3": "−2σからの戻し",
    "shooting": "上ヒゲ陰線", "ibs_hi": "高値引け", "reversal_dn": "前日安値割れ", "bbu3": "+2σからの押し戻し",
    "break60": "60日高値更新", "break60v": "60日高値更新＋出来高", "break20v": "20日高値更新＋出来高2倍",
    "squeeze": "スクイーズ上放れ", "gcdip": "GC後の初押し", "rsdip": "調整明けの反転",
    "break60dn": "60日安値更新", "break60dnv": "60日安値更新＋出来高", "break20dnv": "20日安値更新＋出来高2倍",
    "squeeze_dn": "スクイーズ下放れ", "dcrally": "DC後の初戻り", "wkrally": "戻りの失速"}
TREND_TAG = {"up": "上昇トレンド", "above200": "200日線の上", "stack": "上向きの線の並び",
             "down": "下降トレンド", "below200": "200日線の下", "stackdn": "下向きの線の並び"}

def name_tags(s):
    """画面用の短い名前と、3つまでのタグ"""
    sell = s.get("side") == "sell"
    if s["term"] == "short":
        if s.get("trigger"): name = SHORTNAME[s["trigger"]]
        elif T_(s.get("r2_gt")): name = f"買われすぎ（RSI2>{s['r2_gt']}）"
        elif T_(s.get("r2_lt")): name = f"売られすぎ（RSI2<{s['r2_lt']}）"
        else: name = "急騰" if sell else "急落"
    else:
        name = SHORTNAME[s["entry"]]
    tags = []
    if T_(s.get("mkt_r2_lt")): tags.append("全体安の日")
    if T_(s.get("mkt_r2_gt")): tags.append("全体高の日")
    if s.get("mkt_up"): tags.append("地合いが上向き")
    if s.get("mkt_dn"): tags.append("地合いが下向き")
    if T_(s.get("atr_rank_ge")): tags.append("値動き大")
    if T_(s.get("mom_rank_ge")): tags.append("強い銘柄")
    if T_(s.get("mom_rank_le")): tags.append("弱い銘柄")
    if s.get("trend") and len(tags) < 3: tags.append(TREND_TAG[s["trend"]])
    if s["term"] == "short" and s.get("trigger") and len(tags) < 3:
        if T_(s.get("r2_lt")): tags.append(f"RSI2<{s['r2_lt']}")
        if T_(s.get("r2_gt")): tags.append(f"RSI2>{s['r2_gt']}")
    return name, tags[:3]

def spec_id(s):
    keys = sorted(k for k in s if k not in ("id", "title", "why", "added"))
    raw = json.dumps({k: s[k] for k in keys}, sort_keys=True)
    pre = ("S" if s["term"] == "short" else "M") + ("X" if s.get("side") == "sell" else "")
    return pre + hashlib.sha1(raw.encode()).hexdigest()[:6]

def describe(s):
    act = "手仕舞い" if s.get("side") == "sell" else "売り"
    return ("空売り。" if s.get("side") == "sell" else "") + "条件: " + "・".join(parts(s)) + f"。{act}: " + EXITS[s["exit"]][0] + "。"

# ---------------- 探索 ----------------
def grid():
    out = []
    for trend in ("above200", "up"):
        for r2 in (None, 5, 10, 20):
            for mk in (None, 20, 30):
                for ar in (None, 0.5, 0.7):
                    for r5 in (None, -0.05):
                        for tg in (None, "hammer", "ibs", "reversal", "bbl3"):
                            if r2 is None and r5 is None and tg is None: continue
                            for ex in ("s5_7", "s10_10", "fixed5"):
                                out.append({"term": "short", "trend": trend, "r2_lt": r2, "mkt_r2_lt": mk, "atr_rank_ge": ar,
                                            "ret5_lt": r5, "trigger": tg, "exit": ex})
    for trend in ("up", "stack"):
        for en in ("break60", "break60v", "break20v", "squeeze", "gcdip", "rsdip"):
            for mr in (None, 0.5, 0.7):
                for mu in (False, True):
                    for dv in (0.08, 0.12):
                        for ex in ("fixed10", "fixed20", "trail25_30"):
                            out.append({"term": "mid", "trend": trend, "entry": en, "mom_rank_ge": mr, "mkt_up": mu,
                                        "dev25_lt": dv, "exit": ex})
    # 売り（空売り）
    for trend in (None, "below200", "down"):
        for r2 in (None, 80, 90, 95):
            for mk in (None, 70, 80):
                for ar in (None, 0.5, 0.7):
                    for r5 in (None, 0.05):
                        for tg in (None, "shooting", "ibs_hi", "reversal_dn", "bbu3"):
                            if r2 is None and r5 is None and tg is None: continue
                            for ex in ("s5c_7", "s10c_10", "fixed5"):
                                out.append({"term": "short", "side": "sell", "trend": trend, "r2_gt": r2, "mkt_r2_gt": mk,
                                            "atr_rank_ge": ar, "ret5_gt": r5, "trigger": tg, "exit": ex})
    for trend in ("down", "stackdn"):
        for en in ("break60dn", "break60dnv", "break20dnv", "squeeze_dn", "dcrally", "wkrally"):
            for mr in (None, 0.5, 0.3):
                for md in (False, True):
                    for dv in (-0.08, -0.12):
                        for ex in ("fixed10", "fixed20", "trail25c_30"):
                            out.append({"term": "mid", "side": "sell", "trend": trend, "entry": en, "mom_rank_le": mr,
                                        "mkt_dn": md, "dev25_gt": dv, "exit": ex})
    for s in out:
        for k in [k for k, v in s.items() if v is None or v is False]: del s[k]
        s["id"] = spec_id(s)
    return out

def passes(st, cr):
    return (st["n"] >= cr["n"] and st["win"] is not None and st["win"] >= cr["win"]
            and st["avg"] >= cr["avg"] and st["excess"] is not None and st["excess"] > cr["excess"])

def score(tr, te):
    """順位づけは学習期間の成績だけで行う（確認期間は合否にだけ使い、選ぶことには使わない）"""
    if not tr["n"]: return -99
    return round(tr["avg"] * math.sqrt(min(1.0, tr["n"] / 100)), 3)

def jaccard(a, b):
    a, b = set(a), set(b)
    return len(a & b) / max(1, len(a | b))

def live_stats(prev):
    out = {}
    for h in (prev.get("history") or []):
        if h.get("closed") and h.get("ret") is not None:
            out.setdefault(h.get("pattern"), []).append(h["ret"])
    return {k: {"n": len(v), "avg": round(float(np.mean(v)), 2), "win": round(sum(x > 0 for x in v) / len(v) * 100, 1)} for k, v in out.items()}

def cmd_search(a):
    M = load(a.repo, "preopen", check_day=False)
    L = M["bt_last"]; split = L - TEST_DAYS
    old = {}
    try: old = json.load(open(a.patterns, encoding="utf-8"))
    except Exception: pass
    prev = {}
    if a.prev:
        try: prev = json.load(open(a.prev, encoding="utf-8"))
        except Exception: prev = {}
    live = live_stats(prev)
    cands = grid()
    res = []
    for i, s in enumerate(cands):
        mask = signal(M, s)
        tr, _, ptr = evaluate(M, s, mask, START, split - 1)
        te, _, pte = evaluate(M, s, mask, split, L - 1)
        res.append({"spec": s, "train": tr, "test": te, "score": score(tr, te), "pairs": ptr + pte,
                    "ok": passes(tr, CRIT[s["term"]]["train"]) and passes(te, CRIT[s["term"]]["test"])})
    byid = {r["spec"]["id"]: r for r in res}
    today = datetime.now(JST).date().isoformat()
    adopted_old = old.get("adopted") or []
    changes = []
    newset = {g: [] for g in GROUPS}
    # 1) 採用中の形の見直し
    for s in adopted_old:
        r = byid.get(s["id"])
        if r is None:  # 探索の範囲外の形（手で入れた形など）は同じ方法で評価する
            mask = signal(M, s)
            tr, _, ptr = evaluate(M, s, mask, START, split - 1); te, _, pte = evaluate(M, s, mask, split, L - 1)
            r = {"spec": s, "train": tr, "test": te, "score": score(tr, te), "pairs": ptr + pte}
        te, kp, lv = r["test"], KEEP[s["term"]], live.get(s["id"])
        reason = None
        if not te["n"]: reason = "確認期間にシグナルが出ていない"
        elif te["avg"] < kp["avg"] or te["win"] < kp["win"]: reason = f"直近{TEST_DAYS}営業日の成績が落ちた（勝率{te['win']}%・平均{te['avg']:+.2f}%）"
        elif lv and lv["n"] >= LIVE_DROP["n"] and lv["avg"] < LIVE_DROP["avg"]: reason = f"実際の提案の成績が負け越し（{lv['n']}件・平均{lv['avg']:+.2f}%）"
        if reason:
            changes.append({"date": today, "action": "外した", "id": s["id"], "title": s.get("title") or title(s), "reason": reason})
        else:
            newset[gkey(s)].append({**r, "spec": {**s}})
    # 2) 新しい形の追加・入れ替え
    for term in GROUPS:
        pool = sorted([r for r in res if r["ok"] and gkey(r["spec"]) == term], key=lambda r: -r["score"])
        for r in pool:
            cur = newset[term]
            if any(c["spec"]["id"] == r["spec"]["id"] for c in cur): continue
            if any(jaccard(r["pairs"], c["pairs"]) > 0.5 for c in cur): continue  # ほぼ同じ銘柄・日に出る形は重ねない
            r_mkt = is_mkt(r["spec"])
            n_mkt = sum(is_mkt(c["spec"]) for c in cur)
            if term in ("short", "sshort") and r_mkt and n_mkt >= MAX_MKT_SHORT:
                weak_mkt = [c for c in cur if is_mkt(c["spec"])]
                w = min(weak_mkt, key=lambda c: c["score"])
                if r["score"] > w["score"] + REPLACE_MARGIN and not any(jaccard(r["pairs"], c["pairs"]) > 0.5 for c in cur if c is not w):
                    cur.remove(w); cur.append(r)
                    changes.append({"date": today, "action": "外した", "id": w["spec"]["id"], "title": w["spec"].get("title") or title(w["spec"]),
                                    "reason": f"より良い形（{title(r['spec'])}）に入れ替え"})
                    changes.append({"date": today, "action": "採用", "id": r["spec"]["id"], "title": title(r["spec"]),
                                    "reason": f"学習期間 勝率{r['train']['win']}%・平均{r['train']['avg']:+.2f}%、確認期間 勝率{r['test']['win']}%・平均{r['test']['avg']:+.2f}%"})
                continue
            if len(cur) < MAX_ADOPT[term]:
                cur.append(r); changes.append({"date": today, "action": "採用", "id": r["spec"]["id"], "title": title(r["spec"]),
                                               "reason": f"学習期間 勝率{r['train']['win']}%・平均{r['train']['avg']:+.2f}%、確認期間 勝率{r['test']['win']}%・平均{r['test']['avg']:+.2f}%"})
                continue
            weakest = min(cur, key=lambda c: c["score"])
            if r["score"] > weakest["score"] + REPLACE_MARGIN and not any(jaccard(r["pairs"], c["pairs"]) > 0.5 for c in cur if c is not weakest):
                cur.remove(weakest); cur.append(r)
                changes.append({"date": today, "action": "外した", "id": weakest["spec"]["id"], "title": weakest["spec"].get("title") or title(weakest["spec"]),
                                "reason": f"より良い形（{title(r['spec'])}）に入れ替え"})
                changes.append({"date": today, "action": "採用", "id": r["spec"]["id"], "title": title(r["spec"]),
                                "reason": f"学習期間 勝率{r['train']['win']}%・平均{r['train']['avg']:+.2f}%、確認期間 勝率{r['test']['win']}%・平均{r['test']['avg']:+.2f}%"})
    adopted = []
    for term in GROUPS:
        for r in sorted(newset[term], key=lambda r: -r["score"]):
            s = dict(r["spec"]); s["title"] = s.get("title") or title(s); s["why"] = describe(s)
            s["name"], s["tags"] = name_tags(s)
            s["added"] = s.get("added") or today
            s["train"], s["test"], s["score"] = r["train"], r["test"], r["score"]
            s["live"] = live.get(s["id"])
            adopted.append(s)
    top = {}
    for term in GROUPS:
        pool = sorted([r for r in res if gkey(r["spec"]) == term and r["train"]["n"] and r["test"]["n"]], key=lambda r: -r["score"])[:8]
        top[term] = [{"id": r["spec"]["id"], "title": title(r["spec"]), "name": name_tags(r["spec"])[0], "tags": name_tags(r["spec"])[1],
                      "why": describe(r["spec"]), "train": r["train"], "test": r["test"],
                      "score": r["score"], "ok": r["ok"]} for r in pool]
    specs = {r["spec"]["id"]: r["spec"] for r in res}
    specs.update({x["id"]: x for x in adopted_old})
    for c in changes:
        sp = specs.get(c["id"])
        if sp: c["name"], c["tags"] = name_tags(sp)
    out = {
        "version": 3, "updated_at": datetime.now(JST).isoformat(timespec="seconds"),
        "data_from": M["dates"][START], "split": M["dates"][split], "data_to": M["dates"][L],
        "tested": len(cands), "passed": {t: sum(1 for r in res if r["ok"] and gkey(r["spec"]) == t) for t in GROUPS},
        "candidates": {t: sum(1 for r in res if gkey(r["spec"]) == t) for t in GROUPS},
        "criteria": CRIT, "keep": KEEP, "live_drop": LIVE_DROP, "test_days": TEST_DAYS,
        "adopted": adopted, "top": top,
        "changes": (changes + (old.get("changes") or []))[:60],
    }
    json.dump(clean(out), open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1, allow_nan=False)
    print(f"tested={len(cands)} passed={out['passed']} split={out['split']}")
    for s in adopted:
        print(gkey(s), s["id"], s["title"], "train", s["train"], "test", s["test"], "score", s["score"])
    for c in changes: print("CHANGE", c)

# ---------------- 毎日の判定 ----------------
def cmd_screen(a):
    M = load(a.repo, a.mode)
    P = json.load(open(a.patterns, encoding="utf-8"))
    prov = M["provisional"]; t = M["last"]; L = M["bt_last"]; split = L - TEST_DAYS
    stats, picks = {}, {g: [] for g in GROUPS}
    for s in P["adopted"]:
        novol = prov and needs_vol(s)
        mask = signal(M, s, live_novol=False if not novol else True)
        full, _, _ = evaluate(M, s, mask, START, L - 1)
        te, _, _ = evaluate(M, s, mask, split, L - 1)
        sell = s.get("side") == "sell"
        nm, tg = name_tags(s)
        st = {"id": s["id"], "term": s["term"], "side": s.get("side", "buy"), "group": gkey(s), "title": s["title"], "name": nm, "tags": tg, "why": s["why"], "exit": EXITS[s["exit"]][0],
              **full, "test": te, "added": s.get("added"), "novol": novol}
        if novol and not (passes(te, CRIT[s["term"]]["test"]) and (full["avg"] or 0) > 0):
            st["skipped"] = "前場の時点では当日の出来高が無く、出来高の条件を外すと成績が基準に届かないため、昼の版では判定しない"
        stats[s["id"]] = st
        live = [] if st.get("skipped") else np.nonzero(mask[:, t])[0]
        for si in live:
            c, atr = M["c"][si, t], M["atr"][si, t]
            avg_turn = float(np.nanmean(M["c"][si, t - 20:t] * M["v"][si, t - 20:t] * 100))
            if avg_turn < 3e8: continue
            line = {"s10_10": M["s10"][si, t], "s5_7": M["s5"][si, t], "s10c_10": M["s10"][si, t], "s5c_7": M["s5"][si, t]}.get(s["exit"])
            if not sell and s["term"] == "short":
                stop = c - 3.0 * atr
                target = max(float(line if line is not None else c + 1.5 * atr), c + 0.5 * atr)
            elif not sell:
                stop = max(min(float(M["s25"][si, t]) - 1.0 * atr, c - 2.0 * atr), c - 3.0 * atr)
                target = c + 3.0 * atr
            elif s["term"] == "short":  # 売り: 撤退（損切りの買い戻し）は上、利益確定の買い戻しは下
                stop = c + 3.0 * atr
                target = min(float(line if line is not None else c - 1.5 * atr), c - 0.5 * atr)
            else:
                stop = min(max(float(M["s25"][si, t]) + 1.0 * atr, c + 2.0 * atr), c + 3.0 * atr)
                target = c - 3.0 * atr
            notes = []
            if c / M["c"][si, t - 3] - 1 > 0.10: notes.append("3日で+10%超の急騰（振れが大きくなりやすい）")
            if c / M["c"][si, t - 3] - 1 < -0.10: notes.append("3日で−10%超の急落（反発で踏まれやすい）" if sell else "3日で−10%超の急落")
            if c / M["s25"][si, t] - 1 > 0.10: notes.append("25日線から+10%超の上方乖離")
            if sell: notes.append("空売り: 貸借銘柄か、品貸料（逆日歩）・規制の有無を証券会社で確認")
            if novol: notes.append("前場時点のため出来高の条件なしで判定・検証（出来高は大引で確認）")
            cm = M["metas"][si]; rk = M["rank120"][si, t]
            f = lambda k, d=2: None if np.isnan(k) else round(float(k), d)
            picks[gkey(s)].append({"side": s.get("side", "buy"),
                "pattern": s["id"], "pattern_title": s["title"], "code": cm["code"], "name": cm["name"], "full_name": cm.get("full_name"),
                "sector": cm.get("sector"), "price": f(c, 1), "chg1": f((c / M["c"][si, t - 1] - 1) * 100),
                "chg5": f((c / M["c"][si, t - 5] - 1) * 100), "chg20": f((c / M["c"][si, t - 20] - 1) * 100),
                "dev25": f((c / M["s25"][si, t] - 1) * 100), "dev75": f((c / M["s75"][si, t] - 1) * 100), "dev200": f((c / M["s200"][si, t] - 1) * 100),
                "rsi2": f(M["r2"][si, t], 1), "rsi14": f(M["r14"][si, t], 1),
                "vol_ratio": None if prov else f(M["vr"][si, t]), "atr_pct": f(atr / c * 100),
                "rank120": None if np.isnan(rk) else round(float(rk) * 100), "hi60_gap": f((c / M["hi60"][si, t] - 1) * 100),
                "stop": f(stop, 1), "stop_pct": f((stop / c - 1) * 100), "target": f(target, 1), "target_pct": f((target / c - 1) * 100),
                "avg_turnover_oku": round(avg_turn / 1e8, 1), "notes": notes,
                "score": (full["avg"] or 0) * 10 + (full["win"] or 0) / 10, "exit": s["exit"],
            })
    for k in GROUPS:
        merged = {}
        for p in sorted(picks[k], key=lambda x: -x["score"]):
            if p["code"] in merged: merged[p["code"]].setdefault("also", []).append(p["pattern"]); merged[p["code"]]["score"] += 1
            else: merged[p["code"]] = p
        ranked = sorted(merged.values(), key=lambda x: -x["score"])
        for i, p in enumerate(ranked): p["rank"] = i + 1
        picks[k] = ranked[:MAX_PICKS]
        picks[k + "_more"] = [{"code": p["code"], "name": p["name"], "pattern": p["pattern"]} for p in ranked[MAX_PICKS:]]
    c = M["c"]
    with np.errstate(all="ignore"):
        market = {"above25": round(float(np.nanmean(c[:, t] > M["s25"][:, t]) * 100), 1),
                  "above75": round(float(np.nanmean(c[:, t] > M["s75"][:, t]) * 100), 1),
                  "advancers": round(float(np.nanmean(c[:, t] > c[:, t - 1]) * 100), 1),
                  "mkt_rsi2": None if np.isnan(M["mkt_r2"][0, t]) else round(float(M["mkt_r2"][0, t]), 1)}
    # 答え合わせ
    prev = {}
    if a.prev:
        try: prev = json.load(open(a.prev, encoding="utf-8"))
        except Exception: prev = {}
    dates = M["dates"]; run_id = dates[-1] + ":" + a.mode
    hist = [h for h in (prev.get("history") or []) if h.get("run") != run_id]
    for g in GROUPS:
        for p in picks[g]:
            hist.append({"run": run_id, "date": dates[-1], "mode": a.mode, "term": g[1:] if g in ("sshort", "smid") else g,
                         "side": p["side"], "code": p["code"], "name": p["name"], "pattern": p["pattern"], "exit": p["exit"], "price": p["price"]})
    pos = {d: i for i, d in enumerate(dates)}; idx = {k: i for i, k in enumerate(M["codes"])}
    for h in hist:
        if h["code"] not in idx or h["date"] not in pos: continue
        si, i0 = idx[h["code"]], pos[h["date"]]
        _, rule, H = EXITS.get(h.get("exit") or ("s10_10" if h["term"] == "short" else "fixed20"))
        xi = None
        for j in range(1, H + 1):
            if i0 + j > t: break
            cj = c[si, i0 + j]
            s5j, s10j, s25j = M["s5"][si, i0 + j], M["s10"][si, i0 + j], M["s25"][si, i0 + j]
            if ((rule == "s5" and cj > s5j) or (rule == "s10" and cj > s10j) or (rule == "trail25" and cj < s25j)
                    or (rule == "s5c" and cj < s5j) or (rule == "s10c" and cj < s10j) or (rule == "trail25c" and cj > s25j)):
                xi = i0 + j; break
            if j == H: xi = i0 + j
        ref = xi if xi is not None else t
        sg = -1.0 if h.get("side") == "sell" else 1.0
        h["days"] = int(ref - i0); h["ret"] = round(float(sg * (c[si, ref] / h["price"] - 1)) * 100, 2)
        h["closed"] = xi is not None; h["now"] = round(float(c[si, t]), 1)
    hist = sorted(hist, key=lambda h: h["run"], reverse=True)[:200]
    closed = [h for h in hist if h.get("closed")]
    track = {"closed": len(closed), "win": round(sum(h["ret"] > 0 for h in closed) / len(closed) * 100, 1) if closed else None,
             "avg": round(float(np.mean([h["ret"] for h in closed])), 2) if closed else None,
             "open": len([h for h in hist if h.get("closed") is False])}
    out = {
        "version": 3, "mode": a.mode, "asof_bar": dates[-1], "provisional": prov,
        "generated_at": datetime.now(JST).isoformat(timespec="seconds"), "meta": M["meta"], "universe": len(M["codes"]),
        "backtest_from": dates[START], "backtest_to": dates[L], "test_from": dates[split],
        "search": {k: P.get(k) for k in ("updated_at", "tested", "passed", "candidates", "split", "data_from", "data_to", "test_days")},
        "rules": {"entry": "シグナルの翌営業日の寄りで買う（売りは空売りする）。形ごとのルールで手仕舞う。同じ銘柄で取引は重ねない",
                  "stop_short": "値段−3ATR", "stop_mid": "25日線−1ATR（値段−2〜3ATRの範囲）",
                  "target_short": "売りの基準の移動平均線（届いていれば値段+0.5ATR）", "target_mid": "値段+3ATR",
                  "sell": "売り（空売り）は向きが逆: 撤退は短期が値段+3ATR・中期が25日線+1ATR（値段+2〜3ATR）、買い戻しの目安は短期が基準の移動平均線（届いていれば値段−0.5ATR）・中期が値段−3ATR"},
        "market": market, "stats": stats, "picks": picks, "history": hist, "track": track,
        "ai": {"headline": "", "lede": "", "market": "", "comments": {}, "excluded": []},
    }
    json.dump(clean(out), open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1, allow_nan=False)
    for sid, s in stats.items(): print(sid, s["title"], "n", s["n"], "win", s["win"], "avg", s["avg"], "test", s["test"]["avg"])
    for k in GROUPS: print(k, [(p["code"], p["name"], p["pattern"]) for p in picks[k]])
    print("market", market)

def clean(x):
    if isinstance(x, dict): return {k: clean(v) for k, v in x.items() if k != "pairs"}
    if isinstance(x, (list, tuple)): return [clean(v) for v in x]
    if isinstance(x, (float, np.floating)): return None if math.isnan(float(x)) or math.isinf(float(x)) else round(float(x), 4)
    if isinstance(x, np.integer): return int(x)
    if isinstance(x, np.bool_): return bool(x)
    return x

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["screen", "search"])
    ap.add_argument("--repo", required=True); ap.add_argument("--mode", choices=["preopen", "zenba"], default="preopen")
    ap.add_argument("--patterns", required=True); ap.add_argument("--prev"); ap.add_argument("--out", required=True)
    a = ap.parse_args()
    (cmd_search if a.cmd == "search" else cmd_screen)(a)

if __name__ == "__main__":
    main()
