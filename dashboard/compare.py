"""買い候補を出す2つの仕組みを、同じ物差しで1か月比べる（DESIGN.md 41章）。

  - 押し目: このアプリの swing.py（短期の押し目買い・中期の押し目）。出した候補は docs/data/swing_track.json にある。
  - 225の形: 別ページ「日経225 いま買い場・売り場」のエンジン（dashboard/n225/screen.py の写し。形の一覧は
    dashboard/n225/patterns.json。毎週土曜に別ページで探し直されるので、写しの日付を必ず出す）。
    朝7時版と同じ「前の引けまでの日足」で判定した買いの候補（短期・中期）を、大引で記録する。

比べる物差しは両方に同じものを当てる: 候補が出た引けの翌営業日の寄りで買い、5営業日目と10営業日目の引けで売ったときの騰落
（売買コスト swing.COST を引く）。勝ち＝プラス。225採用銘柄の同じ期間の平均（等金額）との差も出す。
あわせて、それぞれのルールどおりの成績（押し目は指値・損切り・売り指値、225の形はページの手仕舞い）を参考に並べる。

候補・注文・並び順は変えない（記録と測るだけ）。どこで失敗しても例外を外に出さない。
"""
import contextlib
import importlib.util
import io
import json
import os
import tempfile
import warnings
from argparse import Namespace
from statistics import mean, median

from .config import OHLC_PATH, SWING_TRACK_PATH
from .swing import COST

COMPARE_PATH = "docs/data/compare.json"
ENGINE_PATH = os.path.join(os.path.dirname(__file__), "n225", "screen.py")
PATTERNS_PATH = os.path.join(os.path.dirname(__file__), "n225", "patterns.json")
N225_PATH = "docs/data/nikkei225.json"
START = "2026-12-10"       # 225の形のページが動き始めた日。押し目もこの日の候補から数える
DECIDE_ON = "2027-01-20"   # 1か月比べて絞る目安の日（2026-12-20 に決めた）
HORIZONS = (5, 10)         # 買った日から数えて何営業日目の引けで売るか
GROUPS = ("short", "mid")  # 225の形の買いの区分（売り＝空売りは比べない）


def _read(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=0)
    os.replace(tmp, path)


def _r(v, n=2):
    return None if v is None else round(float(v), n)


# ---------------- 225の形（別ページのエンジンを、このリポジトリのデータで動かす） ----------------
def _engine():
    spec = importlib.util.spec_from_file_location("n225_screen", ENGINE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def n225_picks(root: str = ".") -> dict | None:
    """前の引けまでの日足（ohlc.json の最後の日）で、225の形の買いの候補を出す。朝7時版（preopen）と同じ判定。

    返り値: {asof, patterns_updated_at, rows:[{code,name,term,pattern,pattern_name,close}]}。エンジンが止まったら None。
    休業日の検査はしない（収集の日付は build が決める）。
    """
    eng = _engine()
    load = eng.load
    eng.load = lambda repo, mode, check_day=True: load(repo, mode, check_day=False)
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "data.json")
        args = Namespace(repo=root, mode="preopen", patterns=PATTERNS_PATH, prev=None, out=out)
        try:
            with contextlib.redirect_stdout(io.StringIO()), warnings.catch_warnings():
                warnings.simplefilter("ignore")
                eng.cmd_screen(args)
        except SystemExit as e:
            print(f"    ⚠️  225の形: {e}")
            return None
        d = _read(out, None)
    if not d:
        return None
    pats = _read(PATTERNS_PATH, {}) or {}
    rows = []
    for g in GROUPS:
        for p in (d.get("picks") or {}).get(g) or []:
            if p.get("side", "buy") != "buy":
                continue
            st = (d.get("stats") or {}).get(p["pattern"]) or {}
            rows.append({"code": p["code"], "name": p.get("name"), "term": g, "pattern": p["pattern"],
                         "pattern_name": st.get("name") or p.get("pattern_title"), "close": p.get("price"),
                         "rank": p.get("rank"), "exit": p.get("exit")})
    return {"asof": d.get("asof_bar"), "patterns_updated_at": pats.get("updated_at"), "rows": rows}


# ---------------- 同じ物差し ----------------
class Bars:
    """ohlc.json を、コード → 日付の位置 で引けるようにする。"""

    def __init__(self, ohlc: dict):
        self.dates = list(ohlc.get("dates") or [])
        self.pos = {d: i for i, d in enumerate(self.dates)}
        n = len(self.dates)
        self.rows = {c: r[-n:] for c, r in (ohlc.get("stocks") or {}).items()}

    def at(self, code, i, k):  # k: 0 始値・3 終値
        r = self.rows.get(code)
        if not r or i < 0 or i >= len(r):
            return None
        row = r[i] or [None] * 5
        v = row[k] if k < len(row) else None
        return float(v) if v else None


def forward(bars: Bars, code: str, asof: str, h: int, cost: float = COST):
    """asof の翌営業日の寄りで買い、そこから h 営業日目の引けで売った騰落（%）。まだ日足が無ければ None。"""
    i = bars.pos.get(asof)
    if i is None or i + h >= len(bars.dates):
        return None
    o, c = bars.at(code, i + 1, 0), bars.at(code, i + h, 3)
    if not o or not c:
        return None
    return (c / o - 1) * 100 - cost


def bench(bars: Bars, members: list[str], asof: str, h: int, cache: dict):
    key = (asof, h)
    if key not in cache:
        xs = [x for x in (forward(bars, c, asof, h, 0.0) for c in members) if x is not None]
        cache[key] = mean(xs) if len(xs) >= 100 else None
    return cache[key]


def _summ(rets: list[float], exc: list[float]) -> dict:
    if not rets:
        return {"n": 0}
    return {"n": len(rets), "win": round(sum(1 for x in rets if x > 0) / len(rets) * 100),
            "avg": _r(mean(rets)), "med": _r(median(rets)), "worst": _r(min(rets)),
            "excess": _r(mean(exc)) if exc else None}


def _own_n225(bars: Bars, row: dict) -> dict | None:
    """225の形のページの手仕舞い（engine の EXITS）どおりの成績。ページと同じく、候補の引けの値段から測る。"""
    import numpy as np  # 225のエンジンと同じ依存（requirements.txt）
    i0 = bars.pos.get(row["asof"])
    r = bars.rows.get(row["code"])
    if i0 is None or not r or not row.get("close"):
        return None
    c = np.array([float(x[3]) if x and x[3] else np.nan for x in r])
    exits = {"s5_7": ("s5", 7), "s10_10": ("s10", 10), "fixed5": (None, 5), "fixed10": (None, 10), "fixed20": (None, 20),
             "trail25_30": ("trail25", 30)}
    rule, H = exits.get(row.get("exit") or "", ("s10", 10) if row["term"] == "short" else (None, 20))
    t = len(c) - 1

    def sma(j, n):
        w = c[j - n + 1:j + 1]
        return float(np.mean(w)) if j - n + 1 >= 0 and not np.isnan(w).any() else None
    xi = None
    for j in range(1, H + 1):
        if i0 + j > t:
            break
        cj = c[i0 + j]
        line = {"s5": sma(i0 + j, 5), "s10": sma(i0 + j, 10), "trail25": sma(i0 + j, 25)}.get(rule)
        if line is not None and ((rule in ("s5", "s10") and cj > line) or (rule == "trail25" and cj < line)):
            xi = i0 + j
            break
        if j == H:
            xi = i0 + j
    ref = xi if xi is not None else t
    if np.isnan(c[ref]):
        return None
    return {"ret": _r((c[ref] / row["close"] - 1) * 100), "days": int(ref - i0), "closed": xi is not None}


def evaluate(bars: Bars, members: list[str], oshime: list[dict], n225: list[dict]) -> dict:
    """両方の候補を同じ物差しで測る。rows には候補ごとの結果、summary には集計。"""
    cache = {}
    out = {"rows": {}, "summary": {}}
    for name, rows in (("oshime", oshime), ("n225", n225)):
        res, by_h = [], {h: ([], []) for h in HORIZONS}
        for r in rows:
            x = {"asof": r["asof"], "code": r["code"], "term": r["term"]}
            for h in HORIZONS:
                v = forward(bars, r["code"], r["asof"], h)
                x[f"r{h}"] = _r(v)
                if v is not None:
                    b = bench(bars, members, r["asof"], h, cache)
                    by_h[h][0].append(v)
                    if b is not None:
                        by_h[h][1].append(v - b)
            res.append(x)
        out["rows"][name] = res
        s = {"issued": len(rows), "days": len({r["asof"] for r in rows}),
             "short": sum(1 for r in rows if r["term"] == "short"), "mid": sum(1 for r in rows if r["term"] == "mid")}
        for h in HORIZONS:
            s[f"h{h}"] = _summ(*by_h[h])
            s[f"h{h}"]["pending"] = len(rows) - s[f"h{h}"]["n"]
        out["summary"][name] = s
    keys = {(r["asof"], r["code"]) for r in oshime}
    out["summary"]["overlap"] = sum(1 for r in n225 if (r["asof"], r["code"]) in keys)
    return out


def oshime_rows(track: dict, start: str = START) -> list[dict]:
    """押し目が出した候補（短期の注文と中期の注文）。swing_track.json の記録をそのまま使う。"""
    rows = [{"asof": o["asof"], "code": o["code"], "name": o.get("name"), "term": "short"}
            for o in (track.get("orders") or []) if o.get("asof", "") >= start]
    rows += [{"asof": o["asof"], "code": o["code"], "name": o.get("name"), "term": "mid"}
             for o in ((track.get("mid") or {}).get("orders") or []) if o.get("asof", "") >= start]
    return sorted(rows, key=lambda r: (r["asof"], r["term"] != "short"))


def oshime_own(track: dict, start: str = START) -> dict:
    """押し目のルールどおり（翌日だけ有効の指値・損切り・売り指値）の成績。swing.paper_update の結果を数え直す。"""
    es = [o for o in (track.get("orders") or []) + ((track.get("mid") or {}).get("orders") or [])
          if o.get("asof", "") >= start]
    done = [o for o in es if o.get("done") and o.get("filled") and o.get("ret") is not None]
    judged = [o for o in es if o.get("done") or o.get("filled")]
    rets = [o["ret"] for o in done]
    s = _summ(rets, [])
    s.pop("excess", None)
    s["fill"] = round(sum(1 for o in judged if o.get("filled")) / len(judged) * 100) if judged else None
    s["open"] = sum(1 for o in es if o.get("filled") and not o.get("done"))
    return s


def run(slot: str, target: str, root: str = ".") -> dict | None:
    """収集の各区分で呼ぶ。新しい引けの日足があれば225の形の候補を記録し、両方を測り直して compare.json を書く。

    返り値は latest.json の区分に載せる要約（その区分より後の候補は混ぜない: 大引は今日の引けの候補、寄り前・前場は前の引けの候補）。
    """
    ohlc = _read(OHLC_PATH, None)
    if not ohlc or not ohlc.get("dates"):
        return None
    bars = Bars(ohlc)
    cmp_ = _read(COMPARE_PATH, None) or {"version": 1, "start": START, "decide_on": DECIDE_ON, "n225": []}
    have = {r["asof"] for r in cmp_.get("n225") or []} | set(cmp_.get("n225_empty") or [])
    last = bars.dates[-1]
    # 前場の時点の ohlc.json は前の営業日まで。大引は今日の日足が入ってから（bars.append_today）
    if last not in have and last <= target and (slot == "taibike" or last < target):
        got = n225_picks(root)
        if got and got.get("asof") == last:
            for r in got["rows"]:
                r.update({"asof": last, "src": "engine"})
            cmp_["n225"] = [r for r in cmp_.get("n225") or [] if r["asof"] != last] + got["rows"]
            if not got["rows"]:
                cmp_["n225_empty"] = sorted(set(cmp_.get("n225_empty") or []) | {last})[-80:]
            cmp_["patterns_updated_at"] = got.get("patterns_updated_at")
            print(f"    ✅ 225の形: {last} の引けで 買い {len(got['rows'])} 銘柄")
    track = _read(SWING_TRACK_PATH, {}) or {}
    osh = oshime_rows(track, cmp_.get("start", START))
    n225 = [r for r in cmp_.get("n225") or [] if r["asof"] >= cmp_.get("start", START)]
    for r in n225:
        if not (r.get("own") or {}).get("closed"):
            own = _own_n225(bars, r)
            if own:
                r["own"] = own
    members = [c["code"] for c in (_read(N225_PATH, {}) or {}).get("components") or []]
    ev = evaluate(bars, members, osh, n225)
    own_n = [r["own"]["ret"] for r in n225 if (r.get("own") or {}).get("closed")]
    s_own = _summ(own_n, [])
    s_own.pop("excess", None)
    s_own["open"] = sum(1 for r in n225 if r.get("own") and not r["own"]["closed"])
    ev["summary"]["n225"]["days"] = len({r["asof"] for r in n225} | {d for d in cmp_.get("n225_empty") or []
                                                                     if d >= cmp_.get("start", START)})
    ev["summary"]["oshime"]["own"] = oshime_own(track, cmp_.get("start", START))
    ev["summary"]["n225"]["own"] = s_own
    cmp_.update({"updated_at": target, "last_bar": last, "horizons": list(HORIZONS), "cost": COST,
                 "summary": ev["summary"], "results": ev["rows"]})
    _write(COMPARE_PATH, cmp_)

    # 区分に載せる候補: 大引は今日の引けの候補、寄り前・前場は target より前の最後の引けの候補
    days = sorted({r["asof"] for r in osh} | {r["asof"] for r in n225} | set(cmp_.get("n225_empty") or []))
    pick_day = max([d for d in days if (d <= target if slot == "taibike" else d < target)], default=None)
    names = {c["code"]: c.get("name") for c in (_read(N225_PATH, {}) or {}).get("components") or []}
    return {
        "asof": pick_day, "start": cmp_.get("start", START), "decide_on": cmp_.get("decide_on", DECIDE_ON),
        "patterns_updated_at": cmp_.get("patterns_updated_at"), "last_bar": last,
        "oshime": [{"code": r["code"], "name": r.get("name"), "term": r["term"]} for r in osh if r["asof"] == pick_day],
        "n225": [{"code": r["code"], "name": r.get("name") or names.get(r["code"]), "term": r["term"],
                  "pattern_name": r.get("pattern_name")} for r in n225 if r["asof"] == pick_day],
        "n225_recorded": pick_day in {r["asof"] for r in n225} | set(cmp_.get("n225_empty") or []),
        "summary": ev["summary"],
    }
