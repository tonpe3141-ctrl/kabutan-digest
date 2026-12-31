"""機関投資家の視点（プライスメーカー側の資金配分）: 短期×中長期の機械集計。

目的:
  個人投資家が「前半に伸びた勝ち組セクター（例: 半導体）」へ固執しやすい罠を避け、
  実際に値付けをする側（海外勢・年金・事業法人）の資金が今どこから抜け、
  どこへ向かっているかを事実ベースで毎日確認するための材料を作る。

方針（CLAUDE.md の約束）:
  - 標準ライブラリのみ（bs4 / requests 不要）。すべて純関数を土台にし、テストで固定する。
  - 入口は機械、理由は LLM。数値の集計・分類・受け皿銘柄の抽出だけを行い、解釈は ai_institutional に任せる。
  - 予測と言わない・投資助言にしない・注文の条件にしない（買う候補は swing.py だけ）。
  - 区分より後の値を混ぜない（slot に合わせたデータだけを渡して計算する）。

使い方（既存キャッシュから latest.json の既存スロットへ初期反映）:
  python3 -m dashboard.institutional --backfill-latest
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
from datetime import datetime, timedelta, timezone
from statistics import mean

MIN_TV = 30.0           # 受け皿銘柄の流動性下限（20日平均売買代金、億円）
MAX_PER_GROUP = 2       # 受け皿銘柄の1グループあたり上限
OHLC_UNIT = 100         # ohlc.json の出来高は 100株単位
JST = timezone(timedelta(hours=9))

QUADS = {"lead": "先行", "fade": "一服", "turn": "改善", "lag": "出遅れ"}
PLAYER_KEYS = (
    ("foreign", "海外投資家"),
    ("trust", "信託銀行"),
    ("corp", "事業法人"),
    ("fund", "投資信託"),
    ("prop", "自己"),
    ("indiv", "個人"),
)
DIV_UP_RE = re.compile(r"増配|増額|上方|特別配当|記念配当")
DIV_DOWN_RE = re.compile(r"減配|無配|下方")
REV_UP_RE = re.compile(r"上方|増額|上回")
REV_DOWN_RE = re.compile(r"下方|減額|下回")


def _r1(v):
    return None if not isinstance(v, (int, float)) else round(v, 1)


def _r2(v):
    return None if not isinstance(v, (int, float)) else round(v, 2)


def _oku(v: float, sign: bool = False) -> str:
    sg = ("+" if v > 0 else "−" if v < 0 else "") if sign else ("−" if v < 0 else "")
    a = abs(v)
    return f"{sg}{a / 10000:.2f}兆円" if a >= 10000 else f"{sg}{a:,.0f}億円"


def _clean_name(s: str | None) -> str:
    return str(s or "").replace("(株)", "").replace("（株）", "").strip()


# ==================== 1. 業績 vs 倍率（EPS / PER 分解） ====================

def valuation(bars_macro: dict | None, per_map: dict | None, live_nk: tuple[str, float] | None = None) -> dict | None:
    """日経平均の騰落を 予想EPS（業績）と 指数ベースPER（倍率）に分解する。"""
    nk = (bars_macro or {}).get("nikkei") or {}
    ds, cs = list(nk.get("d") or []), list(nk.get("c") or [])
    close_map = {d: float(c) for d, c in zip(ds, cs) if isinstance(c, (int, float)) and c > 0}
    if live_nk and live_nk[0] and isinstance(live_nk[1], (int, float)) and live_nk[1] > 0:
        close_map[live_nk[0]] = float(live_nk[1])
    pts = []
    for d, p in sorted((per_map or {}).items()):
        if not isinstance(p, (int, float)) or p <= 0:
            continue
        c = close_map.get(d)
        if c and c > 0:
            pts.append((d, c, float(p), c / float(p)))
    if len(pts) < 2:
        return None
    last_d, last_c, last_p, last_e = pts[-1]
    pers = [x[2] for x in pts]
    epss = [x[3] for x in pts]
    p_lo, p_hi = min(pers[-250:]), max(pers[-250:])
    per_pos = round((last_p - p_lo) / (p_hi - p_lo) * 100) if p_hi > p_lo else None

    horizons = []
    for n in (1, 5, 20, 60):
        if len(pts) <= n:
            continue
        _, c0, p0, e0 = pts[-1 - n]
        nk_pct = (last_c / c0 - 1) * 100
        eps_pct = (last_e / e0 - 1) * 100
        per_pct = (last_p / p0 - 1) * 100
        driver = "eps" if abs(eps_pct) >= abs(per_pct) else "per"
        horizons.append({
            "days": n,
            "from": pts[-1 - n][0],
            "nk_pct": round(nk_pct, 2),
            "eps_pct": round(eps_pct, 2),
            "per_pct": round(per_pct, 2),
            "driver": driver,
        })
    pick_h = next((h for h in horizons if h["days"] == 20), horizons[-1] if horizons else None)
    headline = ""
    if pick_h:
        drv_ja = "業績（予想EPS）" if pick_h["driver"] == "eps" else "倍率（PER）"
        headline = (
            f"直近{pick_h['days']}営業日の日経 {pick_h['nk_pct']:+.1f}% は "
            f"EPS {pick_h['eps_pct']:+.1f}%・PER {pick_h['per_pct']:+.1f}% で{drv_ja}主導"
        )
    return {
        "asof": last_d,
        "close": round(last_c, 2),
        "per": round(last_p, 2),
        "eps": round(last_e, 1),
        "n_days": len(pts),
        "per_pos": per_pos,
        "horizons": horizons,
        "spark_eps": [round(x, 1) for x in epss[-60:]],
        "spark_per": [round(x, 2) for x in pers[-60:]],
        "spark_dates": [x[0] for x in pts[-60:]],
        "headline": headline,
    }


# ==================== 2. 投資主体別（JPX 6主体） ====================

def _streak(vals: list[float]) -> dict | None:
    if not vals:
        return None
    v0 = vals[0]
    if v0 == 0:
        return None
    pos = v0 > 0
    n = 0
    for v in vals:
        if (v > 0) == pos and v != 0:
            n += 1
        else:
            break
    return {"n": n, "dir": "buy" if pos else "sell"}


def players(flows: dict | None) -> dict | None:
    """JPX 投資部門別（東証プライム、週次、億円）の6主体集計。"""
    inv = [r for r in (flows or {}).get("investors") or [] if isinstance(r, dict) and r.get("end")]
    if not inv:
        return None
    inv = sorted(inv, key=lambda r: r["end"], reverse=True)
    rows = []
    for r in inv[:8]:
        row = {"start": r.get("start"), "end": r.get("end")}
        for k, _ in PLAYER_KEYS:
            val = r.get(k)
            row[k] = round(float(val), 1) if isinstance(val, (int, float)) else None
        rows.append(row)
    w4 = rows[:4]
    sums4 = {}
    for k, _ in PLAYER_KEYS:
        vals = [r[k] for r in w4 if isinstance(r.get(k), (int, float))]
        sums4[k] = round(sum(vals), 1) if vals else 0.0
    pm_sum4 = round(sums4.get("foreign", 0.0) + sums4.get("trust", 0.0) + sums4.get("corp", 0.0), 1)
    streaks = {}
    for k in ("foreign", "trust", "corp", "indiv"):
        st = _streak([r[k] for r in rows if isinstance(r.get(k), (int, float))])
        if st:
            streaks[k] = st
    latest = rows[0]
    f4, t4, c4, i4 = sums4["foreign"], sums4["trust"], sums4["corp"], sums4["indiv"]
    parts = [f"東証プライム直近4週は海外勢 {_oku(f4, True)}"]
    support = []
    if c4:
        support.append(f"事業法人 {_oku(c4, True)}")
    if t4:
        support.append(f"信託銀行 {_oku(t4, True)}")
    if support:
        parts.append("・".join(support))
    headline = "に対し、".join(parts) if len(parts) == 2 else parts[0]
    if i4:
        headline += f"（個人 {_oku(i4, True)}）"
    return {
        "asof": latest["end"],
        "week": f"{latest.get('start') or ''}〜{latest['end']}",
        "n_weeks": len(w4),
        "labels": [{"key": k, "label": lab} for k, lab in PLAYER_KEYS],
        "rows": rows,
        "sums4": sums4,
        "pm_sum4": pm_sum4,
        "streaks": streaks,
        "headline": headline,
    }


# ==================== 3. 株主還元・業績修正（直近20営業日の TDnet） ====================

def _disclosure_kind(r: dict) -> str | None:
    cat = str(r.get("category") or "")
    title = str(r.get("title") or "")
    if cat == "自己株式取得":
        return "buyback"
    if cat == "配当予想の修正":
        if DIV_UP_RE.search(title) and not DIV_DOWN_RE.search(title):
            return "div_up"
        return None
    if cat == "業績予想の修正":
        up = bool(REV_UP_RE.search(title))
        down = bool(REV_DOWN_RE.search(title))
        if up and not down:
            return "rev_up"
        if down and not up:
            return "rev_down"
    return None


def actions_view(history_days: list[dict] | None, payload: dict, slot: str,
                 group_of: dict[str, str], stocks: dict | None = None) -> dict:
    """直近20営業日の TDnet から自己株式取得・増配・業績修正をグループ別に集計する。"""
    seen: set[tuple[str, str, str]] = set()
    raw_items: list[tuple[str, dict]] = []
    days_used: set[str] = set()

    def push_list(day: str | None, rows: list | None):
        if not rows:
            return
        d = day or ""
        if d:
            days_used.add(d)
        for r in rows:
            if isinstance(r, dict) and r.get("code"):
                raw_items.append((d, r))

    for h in (history_days or [])[:20]:
        hd = h.get("date") or ""
        push_list(hd, (h.get("taibike") or {}).get("after_hours"))

    tables = payload.get("tables") or {}
    today_tag = str(payload.get("date") or "")
    if slot == "preopen":
        prev_d = (((payload.get("carryover") or {}).get("prev_session")) or {}).get("date") or today_tag
        push_list(prev_d, (payload.get("carryover") or {}).get("after_hours_kessan"))
    else:
        push_list(today_tag, (tables.get("kessan_intraday") or {}).get("rows"))
        if slot == "taibike":
            push_list(today_tag, (tables.get("kessan_after") or {}).get("rows"))

    by_group: dict[str, dict[str, int]] = {}
    totals = {"days": len(days_used), "buyback": 0, "div_up": 0, "rev_up": 0, "rev_down": 0}
    returns: list[dict] = []
    st_map = stocks or {}
    for d, r in raw_items:
        kind = _disclosure_kind(r)
        if not kind:
            continue
        code = str(r["code"])
        key = (code, d, kind)
        if key in seen:
            continue
        seen.add(key)
        totals[kind] += 1
        g = group_of.get(code)
        if g:
            cell = by_group.setdefault(g, {"buyback": 0, "div_up": 0, "rev_up": 0, "rev_down": 0})
            cell[kind] += 1
        if kind in ("buyback", "div_up"):
            st = st_map.get(code) or {}
            tv = (st.get("sw") or {}).get("tv")
            returns.append({
                "date": d,
                "code": code,
                "name": _clean_name(st.get("n") or r.get("name") or code),
                "group": g,
                "kind": kind,
                "kind_label": "自社株買い" if kind == "buyback" else "増配",
                "title": str(r.get("title") or "")[:64],
                "tv": _r1(tv),
                "r20": _r1(st.get("r20")),
            })
    # 流動性の高い銘柄（10億円以上）を優先しつつ新しい順
    returns.sort(key=lambda x: (0 if (x.get("tv") or 0) >= 10 else 1, x.get("date") or ""), reverse=False)
    hi = sorted([x for x in returns if (x.get("tv") or 0) >= 10], key=lambda x: (x.get("date") or "", x.get("tv") or 0), reverse=True)
    lo = sorted([x for x in returns if (x.get("tv") or 0) < 10], key=lambda x: x.get("date") or "", reverse=True)
    recent_returns = (hi + lo)[:12]
    top_groups = sorted(
        ({"g": g, **c, "ret_total": c["buyback"] + c["div_up"]} for g, c in by_group.items() if c["buyback"] + c["div_up"] > 0),
        key=lambda x: (-x["ret_total"], -x["buyback"], x["g"]),
    )[:8]
    return {
        "totals": totals,
        "by_group": by_group,
        "top_groups": top_groups,
        "recent_returns": recent_returns,
    }


# ==================== 4. 流動性変化（短期売買代金倍率） ====================

def _tv_ratios(ohlc: dict | None) -> dict[str, float]:
    """直近5日平均売買代金 ÷ 直近20日平均売買代金。"""
    out: dict[str, float] = {}
    for code, rows in ((ohlc or {}).get("stocks") or {}).items():
        if not rows or len(rows) < 20:
            continue
        tvs = []
        for bar in rows[-20:]:
            if bar and len(bar) >= 5 and isinstance(bar[3], (int, float)) and isinstance(bar[4], (int, float)) and bar[3] > 0:
                tvs.append(float(bar[3]) * float(bar[4]) * OHLC_UNIT)
        if len(tvs) < 15:
            continue
        a20 = mean(tvs)
        a5 = mean(tvs[-5:]) if len(tvs) >= 5 else 0.0
        if a20 > 0:
            out[str(code)] = round(a5 / a20, 2)
    return out


# ==================== 5. セクター資金シフト地図（4象限・短期×中期） ====================

def sectors_view(strength: dict | None, act_by_group: dict | None = None) -> dict | None:
    raw_rows = (strength or {}).get("rows") or []
    if not raw_rows:
        return None
    abg = act_by_group or {}
    rows = []
    for r in raw_rows:
        g = r["g"]
        act = abg.get(g) or {}
        ret = [act.get("buyback", 0), act.get("div_up", 0)]
        rows.append({
            "g": g,
            "n": r.get("n"),
            "rank": r.get("rank"),
            "rank5": r.get("rank5"),
            "rank20": r.get("rank20"),
            "score": r.get("score"),
            "mom": r.get("mom"),
            "quad": r.get("quad"),
            "quad_label": QUADS.get(r.get("quad"), ""),
            "d1": r.get("d1"),
            "rs5": r.get("rs5"),
            "rs10": r.get("rs10"),
            "rs20": r.get("rs20"),
            "rs60": r.get("rs60"),
            "rs120": r.get("rs120"),
            "br50": r.get("br50"),
            "flow": r.get("flow"),
            "rev": r.get("rev"),
            "ret": ret if any(ret) else None,
            "link": r.get("link"),
            "trail": r.get("trail") or [],
        })
    n = len(rows)
    overweight = [r["g"] for r in rows[:8]]
    underweight = [r["g"] for r in rows[-8:][::-1]]
    rising = sorted(
        (r for r in rows if (r.get("rank5") and r["rank5"] - r["rank"] >= 4) or (r.get("rank20") and r["rank20"] - r["rank"] >= 6)),
        key=lambda r: -max((r.get("rank20") or r["rank"]) - r["rank"], (r.get("rank5") or r["rank"]) - r["rank"]),
    )[:6]
    falling = sorted(
        (r for r in rows if (r.get("rank5") and r["rank"] - r["rank5"] >= 4) or (r.get("rank20") and r["rank"] - r["rank20"] >= 6)),
        key=lambda r: -max(r["rank"] - (r.get("rank20") or r["rank"]), r["rank"] - (r.get("rank5") or r["rank"])),
    )[:6]
    bounce_trap = sorted((r["g"] for r in rows if r.get("quad") == "turn"),
                         key=lambda g: next((x.get("rs60") or 0 for x in rows if x["g"] == g), 0))
    v = (strength or {}).get("verify") or {}
    verify = {
        "from": v.get("from"), "to": v.get("to"), "dates": v.get("dates"), "h": v.get("h"),
        "top": v.get("top"), "bottom": v.get("bottom"), "all": v.get("all"),
        "beat": v.get("beat"), "quad": v.get("quad"),
    } if v else None
    return {
        "asof": (strength or {}).get("asof"),
        "n": n,
        "rows": rows,
        "overweight": overweight,
        "underweight": underweight,
        "rising": [r["g"] for r in rising],
        "falling": [r["g"] for r in falling],
        "bounce_trap": bounce_trap,
        "verify": verify,
    }


# ==================== 6. 短期フロー（毎日更新） ====================

def _short_term(slot: str, payload: dict, thermo: dict | None, sec: dict | None,
                macro_flow: dict | None) -> dict:
    out: dict = {}
    rot = ((thermo or {}).get("crowd") or {}).get("rotation") or {}
    if rot:
        out["rotation"] = {
            "asof": rot.get("asof"), "prev": rot.get("prev"), "mkt": rot.get("mkt"),
            "n_out": rot.get("n_out"), "n_into": rot.get("n_into"),
            "themes": (rot.get("themes") or [])[:6],
            "out": [{"code": x["code"], "name": _clean_name(x.get("name")), "th": (x.get("th") or [])[:1],
                     "prev": x.get("prev"), "now": x.get("now")} for x in (rot.get("out") or [])[:6]],
            "into": [{"code": x["code"], "name": _clean_name(x.get("name")), "th": (x.get("th") or [])[:1],
                      "prev": x.get("prev"), "now": x.get("now")} for x in (rot.get("into") or [])[:6]],
        }
    sh = (macro_flow or {}).get("short") or {}
    if sh and isinstance(sh.get("ratio"), (int, float)):
        tot, avg20 = sh.get("total"), sh.get("total_avg20")
        out["short"] = {
            "date": sh.get("date"), "ratio": sh.get("ratio"), "r5": sh.get("r5"),
            "rank": sh.get("rank"), "n_days": sh.get("n_days"),
            "total": tot, "total_avg20": avg20,
            "total_ratio": round(tot / avg20 * 100) if tot and avg20 else None,
        }
    sz_rows = ((macro_flow or {}).get("size") or {}).get("rows") or []
    if sz_rows:
        by = {r["key"]: r for r in sz_rows if r.get("key")}
        items = []
        for k, lab in (("value", "バリュー"), ("growth", "グロース"), ("core30", "超大型Core30"),
                       ("small", "小型Small"), ("mothers", "グロース市場"), ("reit", "REIT")):
            r = by.get(k)
            if r and r.get("r5") is not None:
                rel5 = r.get("rel5")
                items.append({"key": k, "label": lab, "r1": r.get("r1"), "r5": r.get("r5"),
                              "rel1": r.get("rel1"), "rel5": rel5, "rel20": r.get("rel20"), "rel60": r.get("rel60")})
        if items:
            out["style_short"] = items

    # 区分ごとの短期シグナル
    if slot == "preopen" and sec and sec.get("rows"):
        so = payload.get("sector_outlook") or {}
        score_by_link = {x["sector"]: x.get("score") for x in (so.get("all") or []) if x.get("sector")}
        if not score_by_link:
            for side in ("tailwind", "headwind"):
                for x in so.get(side) or []:
                    if x.get("sector") and x["sector"] not in score_by_link:
                        score_by_link[x["sector"]] = x.get("score")
        n = sec["n"]
        strong_tw, weak_tw, strong_hw = [], [], []
        for r in sec["rows"]:
            lk = r.get("link")
            sc = score_by_link.get(lk)
            if not lk or not isinstance(sc, (int, float)):
                continue
            item = {"g": r["g"], "rank": r["rank"], "quad": r["quad_label"], "link": lk, "us_score": round(sc, 2)}
            if sc > 0.1:
                if r["rank"] <= max(1, n // 3):
                    strong_tw.append(item)
                elif r["rank"] > n - max(1, n // 3):
                    weak_tw.append(item)
            elif sc < -0.1 and r["rank"] <= max(1, n // 3):
                strong_hw.append(item)
        # 全面安・全面高の日でも相対的な差が見えるよう、上位・下位3件を添える
        tw_top = [{"sector": x["sector"], "score": round(x["score"], 2)} for x in (so.get("tailwind") or [])[:3] if isinstance(x.get("score"), (int, float))]
        hw_bot = [{"sector": x["sector"], "score": round(x["score"], 2)} for x in (so.get("headwind") or [])[:3] if isinstance(x.get("score"), (int, float))]
        out["us_pulse"] = {
            "strong_tw": strong_tw[:5],
            "weak_tw": weak_tw[:5],
            "strong_hw": strong_hw[:5],
            "tw_top": tw_top,
            "hw_bot": hw_bot,
        }
    elif slot != "preopen":
        s33 = (payload.get("sectors33") or {}).get("rows") or []
        rd = payload.get("ranking_delta") or {}
        tf = (payload.get("theme_flow") or {}).get("top") or []
        sp: dict = {}
        if s33:
            sp["top3"] = [{"sector": r["sector"], "pct": r["change_pct"]} for r in s33[:3]]
            sp["bot3"] = [{"sector": r["sector"], "pct": r["change_pct"]} for r in s33[-3:][::-1]]
        if rd.get("new"):
            sp["new_value"] = [{"code": r.get("code"), "name": _clean_name(r.get("name")), "pct": r.get("change_pct"),
                                "rank": r.get("rank")} for r in rd["new"][:6]]
        if rd.get("rank_up"):
            sp["rank_up"] = [{"code": r.get("code"), "name": _clean_name(r.get("name")), "pct": r.get("change_pct"),
                              "prev_rank": r.get("prev_rank"), "rank": r.get("rank")} for r in rd["rank_up"][:6]]
        if tf:
            sp["themes"] = [{"theme": x["theme"], "count": x.get("count"), "avg_pct": x.get("avg_pct")} for x in tf[:5]]
        if payload.get("divergence"):
            sp["divergence"] = payload["divergence"]
        if sp:
            out["session_pulse"] = sp
    return out


# ==================== 7. 機関が買える「受け皿銘柄」 ====================

def _group_map(strength: dict | None, themes: dict | None, members: dict | None) -> dict[str, str]:
    """銘柄コード → グループ名。strength.rows の所属を最優先し、無ければテーマ辞書の先頭・日経業種。"""
    mp: dict[str, str] = {}
    for r in (strength or {}).get("rows") or []:
        g = r["g"]
        for m in r.get("members") or []:
            if m.get("code"):
                mp[str(m["code"])] = g
    for code, e in ((themes or {}).get("stocks") or {}).items():
        if code not in mp and e.get("themes"):
            mp[str(code)] = e["themes"][0]
    for code, info in (members or {}).items():
        if code not in mp and (info or {}).get("sector"):
            mp[str(code)] = info["sector"]
    return mp


def vehicles_view(sec: dict | None, strength: dict | None, stocks: dict | None,
                  tv_ratio_map: dict[str, float], actions: dict | None) -> dict:
    """流動性30億円以上を条件に、資金流入側・流出/調整側の代表銘柄を機械抽出する（推奨ではない）。"""
    if not sec or not sec.get("rows") or not stocks:
        return {"inflow": [], "outflow": [], "min_tv": MIN_TV}
    by_g = {r["g"]: r for r in sec["rows"]}
    n = sec["n"]
    rising_set = set(sec.get("rising") or [])
    falling_set = set(sec.get("falling") or [])
    tail_k = min(10, max(1, n // 2))
    top_k = min(10, max(1, n // 2))
    in_groups = {r["g"] for r in sec["rows"] if (r["rank"] <= top_k or r["g"] in rising_set) and r["quad"] in ("lead", "fade")}
    out_groups = {r["g"] for r in sec["rows"] if (r["rank"] > n - tail_k or r["g"] in falling_set) and r["g"] not in in_groups}

    # 直近の還元・業績修正札
    ret_tags: dict[str, list[str]] = {}
    for x in (actions or {}).get("recent_returns") or []:
        ret_tags.setdefault(x["code"], []).append(x["kind_label"])

    in_cands, out_cands = [], []
    for gr in (strength or {}).get("rows") or []:
        g = gr["g"]
        sr = by_g.get(g)
        if not sr:
            continue
        for m in gr.get("members") or []:
            code = str(m.get("code") or "")
            st = stocks.get(code)
            if not st:
                continue
            tv = (st.get("sw") or {}).get("tv")
            if not isinstance(tv, (int, float)) or tv < MIN_TV:
                continue
            tvr = tv_ratio_map.get(code)
            r5, r20, r60 = st.get("r5"), st.get("r20"), st.get("r60")
            jk = st.get("jk") or {}
            mg = st.get("mg") or {}
            ev = st.get("ev") or {}
            base = {
                "code": code,
                "name": _clean_name(st.get("n") or m.get("name") or code),
                "group": g,
                "quad": sr["quad"],
                "quad_label": sr["quad_label"],
                "group_rank": sr["rank"],
                "price": st.get("price"),
                "d1": _r1(st.get("d1")),
                "r5": _r1(r5),
                "r20": _r1(r20),
                "r60": _r1(r60),
                "from_hi": _r1(st.get("from_hi")),
                "tv": round(tv, 0),
                "tv_ratio": tvr,
                "jk_above": _r1(jk.get("above")),
                "jk_wall": jk.get("wall"),
                "mg_ratio": _r2(mg.get("ratio")),
                "mg_days": _r1(mg.get("days")),
                "mg_buy_w": _r1(mg.get("buy_w")),
            }
            if g in in_groups and (r20 or 0) > -2 and ((r60 or 0) > 0 or (r20 or 0) > 3) and (r5 or 0) < 35 and (r20 or 0) < 80:
                tags = [f"{sr['quad_label']} {sr['rank']}位"]
                if tvr and tvr >= 1.2:
                    tags.append(f"代金{tvr:.1f}倍")
                for rt in ret_tags.get(code, [])[:1]:
                    tags.append(rt)
                if ev.get("dir") == "up":
                    tags.append("上方・好材料")
                score = (
                    math.log10(max(tv, 1.0)) * 28
                    + (sr.get("score") or 0) * 0.4
                    + min(r20 or 0, 35) * 0.5
                    + min(r60 or 0, 50) * 0.25
                    + min(max((tvr or 1.0) - 1.0, -0.5), 1.0) * 15
                )
                if ret_tags.get(code):
                    score += 10
                if ev.get("dir") == "up":
                    score += 6
                in_cands.append((score, {**base, "tags": tags[:4]}))
            if g in out_groups:
                tags = [f"{sr['quad_label']}（反発注意）" if sr["quad"] == "turn" else f"{sr['quad_label']} {sr['rank']}位"]
                if isinstance(jk.get("above"), (int, float)) and jk["above"] >= 50:
                    tags.append(f"しこり{jk['above']:.0f}%")
                if isinstance(mg.get("buy_w"), (int, float)) and mg["buy_w"] >= 15:
                    tags.append(f"買残{mg.get('w', 4)}週{mg['buy_w']:+.0f}%")
                if tvr and tvr >= 1.25:
                    tags.append(f"代金{tvr:.1f}倍")
                out_cands.append((tv, {**base, "tags": tags[:4]}))

    def cap_pick(cands: list[tuple[float, dict]], limit: int) -> list[dict]:
        cands.sort(key=lambda x: (-x[0], x[1]["code"]))
        picked, seen_c, per_g = [], set(), {}
        for _, item in cands:
            if len(picked) >= limit:
                break
            c, g = item["code"], item["group"]
            if c in seen_c or per_g.get(g, 0) >= MAX_PER_GROUP:
                continue
            seen_c.add(c)
            per_g[g] = per_g.get(g, 0) + 1
            picked.append(item)
        return picked

    return {
        "inflow": cap_pick(in_cands, 10),
        "outflow": cap_pick(out_cands, 8),
        "min_tv": MIN_TV,
    }


# ==================== 8. 思い込み点検（機械生成・事実ベース） ====================

def build_traps(sec: dict | None, pl: dict | None, val: dict | None,
                macro_flow: dict | None, veh: dict | None) -> list[str]:
    out: list[str] = []
    if sec and sec.get("rows"):
        by_g = {r["g"]: r for r in sec["rows"]}
        out_gs = {x["group"] for x in (veh or {}).get("outflow") or []}
        traps = [g for g in sec.get("bounce_trap") or [] if g in out_gs or any(k in g for k in ("半導体", "電線", "銀行", "非鉄"))]
        if traps:
            names_t = "・".join(traps[:3])
            sample = by_g.get(traps[0]) or {}
            vq = ((sec.get("verify") or {}).get("quad") or {}).get("turn") or {}
            v_txt = f"過去検証でも『改善』帯の20日後は市場差 {vq['avg']:+.1f}%（勝率 {vq['pos']}%）" if vq.get("avg") is not None else "中期の相対強弱はまだ下位"
            out.append(f"{names_t}は直近の反発で『改善』帯にいるが、{sample.get('g', traps[0])}の60日市場差は {sample.get('rs60', 0):+.1f}%。{v_txt}で、短期の戻りだけで復活と見るのは早い。")
    if pl and pl.get("sums4"):
        f4, i4, c4, t4 = (pl["sums4"].get(k) or 0 for k in ("foreign", "indiv", "corp", "trust"))
        if f4 < -5000 and (c4 + t4) > 5000:
            out.append(f"海外勢が直近4週で {_oku(f4, True)} 売り越す一方、事業法人 {_oku(c4, True)}・信託銀行 {_oku(t4, True)} が支える構図。指数が底堅くても、海外勢の資金が戻ったと決めつけない。")
        elif f4 * i4 < 0 and abs(i4) >= 3000:
            out.append(f"直近4週で海外勢（{_oku(f4, True)}）と個人（{_oku(i4, True)}）の向きが逆。個人の逆張りと同じ側に偏っていないかを点検したい。")
    sz_rows = ((macro_flow or {}).get("size") or {}).get("rows") or []
    by_sz = {r["key"]: r for r in sz_rows if r.get("key")}
    v_row, g_row = by_sz.get("value"), by_sz.get("growth")
    if v_row and g_row and v_row.get("rel60") is not None and g_row.get("rel60") is not None:
        gap60 = v_row["rel60"] - g_row["rel60"]
        if abs(gap60) >= 2.0:
            dom = "バリュー" if gap60 > 0 else "グロース"
            wk = "グロース" if gap60 > 0 else "バリュー"
            extra = ""
            if v_row.get("rel5") is not None and g_row.get("rel5") is not None:
                gap5 = v_row["rel5"] - g_row["rel5"]
                if gap5 * gap60 < 0 and abs(gap5) >= 0.8:
                    extra = f"（ただし直近5日は{wk}側へ一時的に揺り戻し）"
            out.append(f"60日のTOPIX対比はバリュー {v_row['rel60']:+.1f}pt・グロース {g_row['rel60']:+.1f}pt で{dom}優位{extra}。地合いと逆のスタイルに一点張りすると指数に負けやすい。")
    if val and val.get("horizons"):
        h20 = next((h for h in val["horizons"] if h["days"] == 20), val["horizons"][-1])
        if h20["driver"] == "per" and h20["nk_pct"] > 0 and h20["eps_pct"] <= 0:
            out.append(f"直近{h20['days']}営業日の日経 {h20['nk_pct']:+.1f}% は予想EPS（{h20['eps_pct']:+.1f}%）ではなくPER拡大（{h20['per_pct']:+.1f}%）が主因。金利上昇や期待剥落に弱い上げ方に注意。")
        elif val.get("per_pos") is not None and val["per_pos"] >= 85:
            out.append(f"日経平均PERは {val['per']:.2f}倍（蓄積期間の上から{100 - val['per_pos']}%の位置）。倍率の拡大に頼る高PER銘柄ほど調整が深くなりやすい。")
    return out[:4]


# ==================== まとめエントリ ====================

def build(slot: str, today: str, payload: dict, thermo: dict | None = None,
          flows: dict | None = None, bars_macro: dict | None = None,
          per_map: dict | None = None, ohlc: dict | None = None,
          history_days: list[dict] | None = None, themes: dict | None = None,
          members: dict | None = None) -> dict:
    """区分ごとの institutional ブロックを構築する（純関数）。"""
    nk = ((payload.get("indices") or {}).get("nikkei")) or {}
    live_nk = (today, nk["close"]) if (slot != "preopen" and nk.get("close") and not nk.get("stale")) else None
    val = valuation(bars_macro, per_map, live_nk=live_nk)
    pl = players(flows)
    strength = (thermo or {}).get("strength") or None
    stocks = (thermo or {}).get("stocks") or None
    group_of = _group_map(strength, themes, members)
    act = actions_view(history_days, {**payload, "date": today}, slot, group_of, stocks=stocks)
    sec = sectors_view(strength, act.get("by_group"))
    tvr = _tv_ratios(ohlc)
    veh = vehicles_view(sec, strength, stocks, tvr, act)
    mf = payload.get("macro_flow") or {}
    st = _short_term(slot, payload, thermo, sec, mf)
    traps = build_traps(sec, pl, val, mf, veh)
    return {
        "asof": today,
        "slot": slot,
        "valuation": val,
        "players": pl,
        "short_term": st,
        "actions": act,
        "sectors": sec,
        "vehicles": veh,
        "traps": traps,
    }


def _load_json(path: str, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _backfill_latest(root: str) -> int:
    """ローカルキャッシュを使って docs/data/latest.json の既存スロットに institutional を追記する。"""
    import glob
    data_dir = os.path.join(root, "docs", "data")
    latest_path = os.path.join(data_dir, "latest.json")
    latest = _load_json(latest_path)
    if not latest or not latest.get("slots"):
        print("latest.json が見つかりません")
        return 1
    thermo = _load_json(os.path.join(data_dir, "thermo.json"), {})
    flows = _load_json(os.path.join(data_dir, "flows.json"), {})
    bars = _load_json(os.path.join(data_dir, "cache", "bars.json"), {})
    ohlc = _load_json(os.path.join(data_dir, "cache", "ohlc.json"), {})
    per_data = _load_json(os.path.join(data_dir, "cache", "nikkei_per.json"), {})
    themes = _load_json(os.path.join(data_dir, "themes.json"), {})
    n225 = _load_json(os.path.join(data_dir, "nikkei225.json"), {})
    members = {c["code"]: {"sector": c.get("sector"), "name": c.get("name")} for c in (n225.get("components") or []) if c.get("code")}
    hist_files = sorted(glob.glob(os.path.join(data_dir, "history", "2*.json")))
    today = str(latest.get("date") or datetime.now(JST).date().isoformat())
    prev_hist = [_load_json(p, {}) for p in reversed(hist_files) if os.path.basename(p)[:-5] < today][:20]

    # rel1 / rel5 が無ければ size.rows にも補完しておく（バックフィル時も短期相対が見えるように）
    from . import macro_flow as mf_mod
    bm = (bars or {}).get("macro") or {}
    fresh_size = mf_mod.size_style(bm)

    for slot, entry in (latest.get("slots") or {}).items():
        d = (entry or {}).get("data")
        if not isinstance(d, dict):
            continue
        if fresh_size:
            d.setdefault("macro_flow", {})["size"] = fresh_size
        d["institutional"] = build(
            slot, today, d, thermo=thermo, flows=flows,
            bars_macro=bm, per_map=(per_data or {}).get("per") or {},
            ohlc=ohlc, history_days=prev_hist, themes=themes, members=members,
        )
        print(f"  ✅ {slot}: institutional を反映（sectors={((d['institutional'].get('sectors') or {}).get('n') or 0)}, "
              f"inflow={len((d['institutional'].get('vehicles') or {}).get('inflow') or [])}, "
              f"outflow={len((d['institutional'].get('vehicles') or {}).get('outflow') or [])}）")
    tmp = latest_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(latest, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, latest_path)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="機関投資家の視点（資金配分）集計")
    parser.add_argument("--backfill-latest", action="store_true", help="ローカルキャッシュから latest.json に institutional を追記")
    args = parser.parse_args(argv)
    if args.backfill_latest:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return _backfill_latest(root)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
