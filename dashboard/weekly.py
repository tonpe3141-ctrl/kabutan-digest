"""週報（docs/data/weekly.json）の図表用データを機械的に集計する。

標準ライブラリのみ使用し、欠損データやファイル不在でも例外を投げず
None / 空配列へフォールバックする。week_end 指定時はそれより未来のデータを混ぜない。

  python3 -m dashboard.weekly --enrich
  python3 -m dashboard.weekly --enrich --week-end 2026-12-25
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import statistics
from datetime import datetime, timedelta

DOW_JA = "月火水木金土日"

MACRO_FALLBACK_META = [
    ("us10y", "米10年", "rate", "%", "bp"),
    ("us2y", "米2年", "rate", "%", "bp"),
    ("usdjpy", "ドル円", "fx_comm", "円", "%"),
    ("wti", "WTI原油", "fx_comm", "ドル", "%"),
    ("gold", "金", "fx_comm", "ドル", "%"),
]

MACRO_LIVE_ORDER = [
    "us10y", "us2y", "us30y", "jp10y", "jp2y", "jp30y",
    "usdjpy", "wti", "gold", "copper",
]

INVESTOR_LABELS = [
    ("corp", "事業法人"),
    ("trust", "信託銀行"),
    ("prop", "自己"),
    ("fund", "投資信託"),
    ("foreign", "海外投資家"),
    ("indiv", "個人"),
]


def _load_json(path: str, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError, TypeError):
        return default


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _r(v, d: int = 2):
    return round(float(v), d) if _num(v) else None


def _dow(iso: str) -> str:
    try:
        return DOW_JA[datetime.fromisoformat(iso[:10]).weekday()]
    except (ValueError, TypeError, IndexError):
        return ""


def _phase_label(ph: dict | None) -> str:
    if not isinstance(ph, dict):
        return ""
    head = str(ph.get("headline") or "").strip()
    if "（" in head:
        head = head.split("（", 1)[0].strip()
    elif "(" in head:
        head = head.split("(", 1)[0].strip()
    if len(head) > 12:
        return head[:11] + "…"
    return head


def _pick_valid_history(data_dir: str, week_end: str | None) -> tuple[list[dict], dict | None]:
    files = sorted(glob.glob(os.path.join(data_dir, "history", "2*.json")))
    valid: list[dict] = []
    for p in files:
        base = os.path.basename(p)[:-5]
        if week_end and base > week_end:
            continue
        h = _load_json(p)
        if not isinstance(h, dict):
            continue
        d = str(h.get("date") or base)
        if week_end and d > week_end:
            continue
        t = h.get("taibike")
        if not isinstance(t, dict):
            continue
        nk = (t.get("indices") or {}).get("nikkei") or {}
        if not _num(nk.get("close")) or nk.get("stale"):
            continue
        valid.append(h)
    if not valid:
        return [], None
    days = valid[-5:]
    prev_day = valid[-6] if len(valid) >= 6 else None
    return days, prev_day


def _build_indices(days: list[dict], prev_day: dict | None) -> dict:
    def _base(key: str):
        if prev_day:
            idx = ((prev_day.get("taibike") or {}).get("indices") or {}).get(key) or {}
            if _num(idx.get("close")):
                return float(idx["close"])
        first = ((days[0].get("taibike") or {}).get("indices") or {}).get(key) or {}
        if _num(first.get("close")) and _num(first.get("change")):
            return float(first["close"]) - float(first["change"])
        return None

    nk_start = _base("nikkei")
    nk_last_obj = ((days[-1].get("taibike") or {}).get("indices") or {}).get("nikkei") or {}
    nk_end = float(nk_last_obj["close"]) if _num(nk_last_obj.get("close")) else None
    nk_chg = _r(nk_end - nk_start, 2) if nk_start and nk_end is not None else None
    nk_pct = _r((nk_end / nk_start - 1.0) * 100.0, 2) if nk_start and nk_end is not None else None

    hi_val, hi_date = None, None
    lo_val, lo_date = None, None
    for h in days:
        nk = ((h.get("taibike") or {}).get("indices") or {}).get("nikkei") or {}
        d = h.get("date")
        if _num(nk.get("high")):
            hv = float(nk["high"])
            if hi_val is None or hv > hi_val:
                hi_val, hi_date = hv, d
        if _num(nk.get("low")):
            lv = float(nk["low"])
            if lo_val is None or lv < lo_val:
                lo_val, lo_date = lv, d

    tp_start = _base("topix")
    tp_last_obj = ((days[-1].get("taibike") or {}).get("indices") or {}).get("topix") or {}
    tp_end = float(tp_last_obj["close"]) if _num(tp_last_obj.get("close")) else None
    tp_chg = _r(tp_end - tp_start, 2) if tp_start and tp_end is not None else None
    tp_pct = _r((tp_end / tp_start - 1.0) * 100.0, 2) if tp_start and tp_end is not None else None

    return {
        "nikkei": {
            "start": _r(nk_start, 2),
            "end": _r(nk_end, 2),
            "wk_chg": nk_chg,
            "wk_pct": nk_pct,
            "high": _r(hi_val, 2),
            "high_date": hi_date,
            "low": _r(lo_val, 2),
            "low_date": lo_date,
        },
        "topix": {
            "start": _r(tp_start, 2),
            "end": _r(tp_end, 2),
            "wk_chg": tp_chg,
            "wk_pct": tp_pct,
        },
    }


def _build_days(days: list[dict], indices: dict) -> list[dict]:
    nk_base = (indices.get("nikkei") or {}).get("start")
    tp_base = (indices.get("topix") or {}).get("start")
    out: list[dict] = []
    for h in days:
        d = str(h.get("date") or "")
        t = h.get("taibike") or {}
        ix = t.get("indices") or {}
        nk = ix.get("nikkei") or {}
        tp = ix.get("topix") or {}
        br = t.get("breadth") or {}
        th = t.get("thermo") or {}
        ph = t.get("phase") or {}
        nk_c = float(nk["close"]) if _num(nk.get("close")) else None
        tp_c = float(tp["close"]) if _num(tp.get("close")) else None
        out.append({
            "date": d,
            "dow": _dow(d),
            "nk_close": _r(nk_c, 2),
            "nk_pct": _r(nk.get("change_pct"), 2),
            "nk_cum": _r((nk_c / nk_base - 1.0) * 100.0, 2) if nk_base and nk_c is not None else None,
            "tp_close": _r(tp_c, 2),
            "tp_pct": _r(tp.get("change_pct"), 2),
            "tp_cum": _r((tp_c / tp_base - 1.0) * 100.0, 2) if tp_base and tp_c is not None else None,
            "up": br.get("up") if _num(br.get("up")) else None,
            "down": br.get("down") if _num(br.get("down")) else None,
            "flat": br.get("flat") if _num(br.get("flat")) else None,
            "temp": th.get("temp") if _num(th.get("temp")) else None,
            "zone": th.get("zone") or "",
            "phase": ph.get("primary") or "",
            "phase_label": _phase_label(ph),
        })
    return out


def _build_contrib(days: list[dict], latest_taibike: dict | None, is_live: bool) -> dict:
    if is_live and isinstance(latest_taibike, dict):
        periods = ((latest_taibike.get("why") or {}).get("period")) or []
        if isinstance(periods, list) and periods and isinstance(periods[0], dict):
            p0 = periods[0]
            pos = [
                {"code": str(r.get("code") or ""), "name": str(r.get("name") or ""), "yen": _r(r.get("yen"), 1)}
                for r in (p0.get("pos") or [])[:5]
                if isinstance(r, dict) and _num(r.get("yen"))
            ]
            neg = [
                {"code": str(r.get("code") or ""), "name": str(r.get("name") or ""), "yen": _r(r.get("yen"), 1)}
                for r in (p0.get("neg") or [])[:5]
                if isinstance(r, dict) and _num(r.get("yen"))
            ]
            if pos or neg:
                return {"source": "period", "pos": pos, "neg": neg}

    acc: dict[str, list] = {}
    for h in days:
        top = (((h.get("taibike") or {}).get("why") or {}).get("top")) or []
        for item in top:
            if not isinstance(item, (list, tuple)) or len(item) < 3 or not _num(item[2]):
                continue
            code = str(item[0] or "")
            name = str(item[1] or code)
            yen = float(item[2])
            if code not in acc:
                acc[code] = [name, 0.0]
            acc[code][1] += yen

    rows = [{"code": c, "name": v[0], "yen": _r(v[1], 1)} for c, v in acc.items()]
    pos = sorted([r for r in rows if (r["yen"] or 0) > 0], key=lambda r: r["yen"], reverse=True)[:5]
    neg = sorted([r for r in rows if (r["yen"] or 0) < 0], key=lambda r: r["yen"])[:5]
    return {"source": "top_sum", "pos": pos, "neg": neg}


def _build_sectors(days: list[dict]) -> dict:
    has_33 = sum(1 for h in days if ((h.get("taibike") or {}).get("sectors33"))) >= 3
    if has_33:
        kind, key, pct_key = "33", "sectors33", "change_pct"
    else:
        kind, key, pct_key = "225", "sectors", "avg_pct"

    acc: dict[str, list[float]] = {}
    for h in days:
        for r in ((h.get("taibike") or {}).get(key)) or []:
            if not isinstance(r, dict):
                continue
            sec = str(r.get("sector") or "").strip()
            val = r.get(pct_key)
            if sec and _num(val):
                acc.setdefault(sec, []).append(float(val))

    items = []
    for sec, vals in acc.items():
        if len(vals) < 3:
            continue
        comp = 1.0
        for v in vals:
            comp *= 1.0 + v / 100.0
        items.append({"sector": sec, "pct": _r((comp - 1.0) * 100.0, 2)})

    items.sort(key=lambda r: r["pct"], reverse=True)
    if len(items) <= 10:
        half = (len(items) + 1) // 2
        top = items[:half]
        bot = list(reversed(items[half:]))
    else:
        top = items[:5]
        bot = items[-5:]
    return {"kind": kind, "top": top, "bot": bot}


def _build_macro(days: list[dict], prev_day: dict | None, latest_taibike: dict | None, is_live: bool) -> list[dict]:
    seq = ([prev_day] if prev_day else []) + days
    sparks: dict[str, list[float | None]] = {}
    for h in seq:
        m = (h.get("taibike") or {}).get("macro") or {}
        if not isinstance(m, dict):
            continue
        for k, obj in m.items():
            if isinstance(obj, dict) and _num(obj.get("last")):
                sparks.setdefault(k, []).append(_r(obj["last"], 4))

    if is_live and isinstance(latest_taibike, dict):
        mv_rows = ((latest_taibike.get("macro_view") or {}).get("rows")) or []
        by_key = {str(r.get("key") or ""): r for r in mv_rows if isinstance(r, dict)}
        live_out = []
        for k in MACRO_LIVE_ORDER:
            r = by_key.get(k)
            if not r or not _num(r.get("last")):
                continue
            unit = str(r.get("unit") or "")
            is_rate = unit == "%"
            live_out.append({
                "key": k,
                "label": str(r.get("label") or k),
                "group": "rate" if is_rate else "fx_comm",
                "unit": unit,
                "last": _r(r.get("last"), 3 if is_rate else 2),
                "chg": _r(r.get("d5"), 1 if is_rate else 2),
                "chg_unit": "bp" if is_rate else "%",
                "spark": sparks.get(k) or [],
            })
        if live_out:
            return live_out

    start_m = ((prev_day or days[0]).get("taibike") or {}).get("macro") or {}
    end_m = (days[-1].get("taibike") or {}).get("macro") or {}
    out = []
    for k, label, group, unit, chg_unit in MACRO_FALLBACK_META:
        e_obj = end_m.get(k) or {}
        s_obj = start_m.get(k) or {}
        if not _num(e_obj.get("last")):
            continue
        last_v = float(e_obj["last"])
        start_v = float(s_obj["last"]) if _num(s_obj.get("last")) else None
        if start_v is None or start_v == 0:
            chg = None
        elif chg_unit == "bp":
            chg = _r((last_v - start_v) * 100.0, 1)
        else:
            chg = _r((last_v / start_v - 1.0) * 100.0, 2)
        out.append({
            "key": k,
            "label": label,
            "group": group,
            "unit": unit,
            "last": _r(last_v, 3 if group == "rate" else 2),
            "chg": chg,
            "chg_unit": chg_unit,
            "spark": sparks.get(k) or [],
        })
    return out


def _build_gap(days: list[dict], prev_day: dict | None) -> dict:
    prev_close = None
    if prev_day:
        nk = ((prev_day.get("taibike") or {}).get("indices") or {}).get("nikkei") or {}
        if _num(nk.get("close")):
            prev_close = float(nk["close"])

    rows = []
    for h in days:
        d = str(h.get("date") or "")
        nk = ((h.get("taibike") or {}).get("indices") or {}).get("nikkei") or {}
        io = ((h.get("preopen") or {}).get("implied_open")) or {}
        est = io.get("gap_pct")
        op = nk.get("open")
        ref_close = prev_close
        if ref_close is None and _num(nk.get("close")) and _num(nk.get("change")):
            ref_close = float(nk["close"]) - float(nk["change"])
        if _num(est) and _num(op) and ref_close and ref_close > 0:
            act = (float(op) - ref_close) / ref_close * 100.0
            est_f = float(est)
            diff = act - est_f
            rows.append({
                "date": d,
                "dow": _dow(d),
                "est": _r(est_f, 2),
                "act": _r(act, 2),
                "diff": _r(diff, 2),
                "match": (est_f >= 0) == (act >= 0),
                "method": str(io.get("method") or ""),
            })
        if _num(nk.get("close")):
            prev_close = float(nk["close"])

    total = len(rows)
    match_n = sum(1 for r in rows if r["match"])
    mae = _r(sum(abs(r["diff"]) for r in rows) / total, 2) if total else None
    over_n = sum(1 for r in rows if r["est"] > r["act"])
    return {"rows": rows, "match_n": match_n, "total": total, "mae": mae, "over_n": over_n}


def _build_thermo(days: list[dict], prev_day: dict | None) -> dict:
    p_th = (prev_day.get("taibike") or {}).get("thermo") or {} if prev_day else {}
    p_ph = (prev_day.get("taibike") or {}).get("phase") or {} if prev_day else {}
    series = []
    if prev_day and _num(p_th.get("temp")):
        pd = str(prev_day.get("date") or "")
        series.append({
            "date": pd,
            "dow": _dow(pd),
            "temp": int(round(float(p_th["temp"]))),
            "zone": p_th.get("zone") or "",
            "prev": True,
        })
    for h in days:
        th = (h.get("taibike") or {}).get("thermo") or {}
        if not _num(th.get("temp")):
            continue
        d = str(h.get("date") or "")
        series.append({
            "date": d,
            "dow": _dow(d),
            "temp": int(round(float(th["temp"]))),
            "zone": th.get("zone") or "",
            "prev": False,
        })
    return {
        "prev_date": prev_day.get("date") if prev_day else None,
        "prev_temp": int(round(float(p_th["temp"]))) if _num(p_th.get("temp")) else None,
        "prev_zone": p_th.get("zone") or "",
        "prev_phase": _phase_label(p_ph),
        "series": series,
    }


def _build_ledger(data_dir: str, since: str, until: str) -> dict:
    led = _load_json(os.path.join(data_dir, "ledger.json"), {}) or {}
    entries = led.get("entries") or []
    week_entries = [e for e in entries if isinstance(e, dict) and since <= str(e.get("first_seen") or "") <= until]
    sig_cnt: dict[str, int] = {}
    for e in week_entries:
        for s in e.get("signals") or []:
            sig_cnt[str(s)] = sig_cnt.get(str(s), 0) + 1
    week_by_sig = [
        {"signal": k, "count": v}
        for k, v in sorted(sig_cnt.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    stats = led.get("stats") or {}
    ov = stats.get("overall") or {}
    overall = {
        "count": ov.get("count"),
        "d5_median": _r(ov.get("d5_median"), 2),
        "x5_median": _r(ov.get("x5_median"), 2),
        "hit_rate": _r(ov.get("hit_rate"), 2),
        "beat5": _r(ov.get("beat5"), 2),
    } if ov else {}

    by_sig = []
    for row in stats.get("by_signal") or []:
        if not isinstance(row, dict) or not _num(row.get("count")) or row["count"] < 5:
            continue
        by_sig.append({
            "signal": str(row.get("signal") or ""),
            "count": int(row["count"]),
            "d5_median": _r(row.get("d5_median"), 2),
            "x5_median": _r(row.get("x5_median"), 2),
            "hit_rate": _r(row.get("hit_rate"), 2),
            "beat5": _r(row.get("beat5"), 2),
        })
    by_sig.sort(key=lambda r: (r["x5_median"] is None, -(r["x5_median"] or 0.0)))
    return {
        "asof": stats.get("asof"),
        "week_count": len(week_entries),
        "week_by_signal": week_by_sig,
        "overall": overall,
        "by_signal": by_sig,
    }


def _calc_max_dd(curve: list) -> float | None:
    peak = None
    max_dd = 0.0
    for item in curve:
        if not isinstance(item, (list, tuple)) or len(item) < 2 or not _num(item[1]):
            continue
        v = float(item[1])
        if peak is None or v > peak:
            peak = v
        if peak and peak > 0:
            dd = (v / peak - 1.0) * 100.0
            if dd < max_dd:
                max_dd = dd
    return _r(max_dd, 1) if peak is not None else None


def _build_swing(data_dir: str, since: str, until: str, prev_date: str | None, is_live: bool) -> dict:
    sw = _load_json(os.path.join(data_dir, "swing_track.json"), {}) or {}
    orders = [o for o in (sw.get("orders") or []) if isinstance(o, dict)]

    week_closed = []
    for o in orders:
        out_d = str(o.get("out") or "")
        if o.get("filled") and since <= out_d <= until and _num(o.get("ret")):
            week_closed.append({
                "code": str(o.get("code") or ""),
                "name": str(o.get("name") or o.get("code") or ""),
                "ret": _r(o["ret"], 2),
                "why": str(o.get("why") or ""),
                "in": str(o.get("in") or ""),
                "out": out_d,
            })
    week_closed.sort(key=lambda r: r["ret"], reverse=True)

    cum_closed = [
        o for o in orders
        if o.get("filled") and o.get("out") and str(o["out"]) <= until and _num(o.get("ret"))
    ]
    n_cum = len(cum_closed)
    wins = sum(1 for o in cum_closed if float(o["ret"]) > 0)
    stops = sum(1 for o in cum_closed if o.get("why") == "stop")
    avg = _r(sum(float(o["ret"]) for o in cum_closed) / n_cum, 2) if n_cum else None
    worst = _r(min(float(o["ret"]) for o in cum_closed), 2) if n_cum else None
    open_cnt = sum(
        1 for o in orders
        if o.get("filled") and str(o.get("in") or "") <= until and (not o.get("out") or str(o["out"]) > until)
    )
    open_avg = _r((sw.get("stats") or {}).get("open_avg"), 2) if is_live else None

    mid_raw = sw.get("mid") or {}
    mid_orders = [o for o in (mid_raw.get("orders") or []) if isinstance(o, dict)]
    mid_closed = [
        o for o in mid_orders
        if o.get("filled") and o.get("out") and str(o["out"]) <= until and _num(o.get("ret"))
    ]
    mid_n = len(mid_closed)
    mid_win = sum(1 for o in mid_closed if float(o["ret"]) > 0)
    mid_avg = _r(sum(float(o["ret"]) for o in mid_closed) / mid_n, 2) if mid_n else None
    mid_open = sum(
        1 for o in mid_orders
        if o.get("filled") and str(o.get("in") or "") <= until and (not o.get("out") or str(o["out"]) > until)
    )
    mid_open_avg = _r((mid_raw.get("stats") or {}).get("open_avg"), 2) if is_live else None

    th = _load_json(os.path.join(data_dir, "thermo.json"), {}) or {}
    sv = th.get("swing") or {}
    vf = sv.get("verify") or {}
    vf_all = vf.get("all") or {}
    vf_base = vf.get("base") or {}
    vf_acc = vf.get("account") or {}
    verify = {
        "n": vf_all.get("n"),
        "win": vf_all.get("win"),
        "avg": _r(vf_all.get("avg"), 2),
        "pf": _r(vf_all.get("pf"), 2),
        "base_win": vf_base.get("win"),
        "base_avg": _r(vf_base.get("avg"), 2),
        "acc_final": _r(vf_acc.get("final"), 3),
        "acc_dd": _r(vf_acc.get("dd"), 1),
        "acc_cagr": _r(vf_acc.get("cagr"), 1),
    } if vf else {}

    p_acc = ((sv.get("paper") or {}).get("account")) or {}
    raw_curve = p_acc.get("curve") or []
    curve = [
        [str(pt[0]), _r(pt[1], 4)]
        for pt in raw_curve
        if isinstance(pt, (list, tuple)) and len(pt) >= 2 and str(pt[0]) <= until and _num(pt[1])
    ]
    prev_pts = [pt[1] for pt in curve if prev_date and pt[0] <= prev_date]
    paper_acc = {
        "curve": curve,
        "final": curve[-1][1] if curve else None,
        "prev_final": prev_pts[-1] if prev_pts else None,
        "dd": _calc_max_dd(curve),
    }

    return {
        "week_closed": week_closed,
        "cum": {
            "n": n_cum,
            "win": wins,
            "win_rate": round(wins / n_cum * 100) if n_cum else None,
            "stops": stops,
            "avg": avg,
            "worst": worst,
            "open": open_cnt,
            "open_avg": open_avg,
        },
        "mid": {
            "n": mid_n,
            "win": mid_win,
            "avg": mid_avg,
            "open": mid_open,
            "open_avg": mid_open_avg,
        },
        "verify": verify,
        "paper_acc": paper_acc,
    }


def _build_earnings(data_dir: str, since: str, until: str) -> dict:
    earn = _load_json(os.path.join(data_dir, "earnings.json"), {}) or {}
    log = [
        e for e in (earn.get("log") or [])
        if isinstance(e, dict) and since <= str(e.get("date") or "") <= until
    ]
    up_n = sum(1 for e in log if e.get("dir") == "up")
    dn_n = sum(1 for e in log if e.get("dir") == "down")
    none_n = sum(1 for e in log if not e.get("dir"))

    up_rx_vals, dn_rx_vals = [], []
    up_items, dn_items = [], []
    ind_map: dict[str, dict[str, int]] = {}
    for e in log:
        d = e.get("dir")
        if d in ("up", "down"):
            ind = str(e.get("industry") or "その他").strip() or "その他"
            ind_map.setdefault(ind, {"up": 0, "down": 0})[d] += 1
        rx = e.get("rx") or {}
        if not isinstance(rx, dict) or not _num(rx.get("ex")):
            continue
        rxd = str(rx.get("d") or "")
        if rxd and rxd > until:
            continue
        ex = float(rx["ex"])
        item = {
            "code": str(e.get("code") or ""),
            "name": str(e.get("name") or e.get("code") or ""),
            "ex": _r(ex, 1),
            "dir": d,
        }
        if d == "up":
            up_rx_vals.append(ex)
            up_items.append(item)
        elif d == "down":
            dn_rx_vals.append(ex)
            dn_items.append(item)

    by_industry = [
        {"industry": k, "up": v["up"], "down": v["down"]}
        for k, v in sorted(
            ind_map.items(),
            key=lambda kv: (kv[0] == "その他", -(kv[1]["up"] + kv[1]["down"]), kv[0]),
        )[:8]
    ]

    notable_up = sorted(up_items, key=lambda r: r["ex"], reverse=True)[:3]
    notable_dn = sorted(dn_items, key=lambda r: r["ex"])[:3]

    next_schedule = []
    sched = earn.get("schedule")
    try:
        limit_d = (datetime.fromisoformat(until) + timedelta(days=7)).date().isoformat()
    except ValueError:
        limit_d = until
    if isinstance(sched, dict):
        for dt_k in sorted(sched.keys()):
            ds = str(dt_k)[:10]
            if not (until < ds <= limit_d):
                continue
            rows = sched.get(dt_k) or []
            if not isinstance(rows, list) or not rows:
                continue
            names = [
                str(r.get("name") or r.get("code") or "") if isinstance(r, dict) else str(r)
                for r in rows[:5]
            ]
            next_schedule.append({"date": ds, "count": len(rows), "names": [x for x in names if x]})
    elif isinstance(sched, list):
        by_d: dict[str, list[str]] = {}
        for r in sched:
            if not isinstance(r, dict):
                continue
            ds = str(r.get("date") or "")[:10]
            if until < ds <= limit_d:
                by_d.setdefault(ds, []).append(str(r.get("name") or r.get("code") or ""))
        for ds in sorted(by_d.keys()):
            names = [x for x in by_d[ds][:5] if x]
            next_schedule.append({"date": ds, "count": len(by_d[ds]), "names": names})

    return {
        "total": len(log),
        "up": up_n,
        "down": dn_n,
        "none": none_n,
        "up_rx": {
            "n": len(up_rx_vals),
            "avg": _r(sum(up_rx_vals) / len(up_rx_vals), 2) if up_rx_vals else None,
            "neg_n": sum(1 for v in up_rx_vals if v < 0),
        },
        "down_rx": {
            "n": len(dn_rx_vals),
            "avg": _r(sum(dn_rx_vals) / len(dn_rx_vals), 2) if dn_rx_vals else None,
            "pos_n": sum(1 for v in dn_rx_vals if v > 0),
        },
        "by_industry": by_industry,
        "notable_up": notable_up,
        "notable_down": notable_dn,
        "next_schedule": next_schedule,
    }


def _build_flows(data_dir: str, since: str, until: str) -> dict:
    fl = _load_json(os.path.join(data_dir, "flows.json"), {}) or {}

    inv_all = [x for x in (fl.get("investors") or []) if isinstance(x, dict) and str(x.get("end") or "") <= until]
    investors = None
    if inv_all:
        inv_last = sorted(inv_all, key=lambda x: str(x.get("end") or ""))[-1]
        rows = []
        for k, label in INVESTOR_LABELS:
            if _num(inv_last.get(k)):
                rows.append({"key": k, "label": label, "val": _r(inv_last[k], 1)})
        rows.sort(key=lambda r: r["val"], reverse=True)
        investors = {"start": inv_last.get("start"), "end": inv_last.get("end"), "rows": rows}

    # 信用残は翌週火曜公表のため、まず week_end より前のデータを使う
    mg_all = [x for x in (fl.get("margin") or []) if isinstance(x, dict) and _num(x.get("buy"))]
    mg_hist = [x for x in mg_all if str(x.get("date") or "") < until]
    if not mg_hist:
        mg_hist = [x for x in mg_all if str(x.get("date") or "") <= until]
    mg_hist = sorted(mg_hist, key=lambda x: str(x.get("date") or ""))[-12:]
    margin = None
    if mg_hist:
        last_m = mg_hist[-1]
        buy_last = float(last_m["buy"])
        sell_last = float(last_m["sell"]) if _num(last_m.get("sell")) else None
        chg_1w = None
        if len(mg_hist) >= 2 and float(mg_hist[-2]["buy"]) > 0:
            chg_1w = _r((buy_last / float(mg_hist[-2]["buy"]) - 1.0) * 100.0, 2)
        chg_4w = None
        if len(mg_hist) >= 5 and float(mg_hist[-5]["buy"]) > 0:
            chg_4w = _r((buy_last / float(mg_hist[-5]["buy"]) - 1.0) * 100.0, 2)
        margin = {
            "latest_date": last_m.get("date"),
            "latest_tril": _r(buy_last / 1e6, 2),
            "ratio": _r(buy_last / sell_last, 1) if sell_last and sell_last > 0 else None,
            "chg_1w": chg_1w,
            "chg_4w": chg_4w,
            "weeks": [
                {"date": x.get("date"), "buy_tril": _r(float(x["buy"]) / 1e6, 2)}
                for x in mg_hist
            ],
        }

    sh_rows = [
        x for x in (fl.get("short") or [])
        if isinstance(x, dict) and since <= str(x.get("date") or "") <= until and _num(x.get("ratio"))
    ]
    sh_rows.sort(key=lambda x: str(x.get("date") or ""))
    short = None
    if sh_rows:
        last_s = sh_rows[-1]
        ratios = [float(x["ratio"]) for x in sh_rows]
        short = {
            "latest_date": last_s.get("date"),
            "ratio": _r(last_s.get("ratio"), 1),
            "avg5": _r(statistics.mean(ratios), 1),
            "value_tril": _r(float(last_s["total"]) / 1e6, 2) if _num(last_s.get("total")) else None,
            "days": [
                {
                    "date": x.get("date"),
                    "ratio": _r(x.get("ratio"), 1),
                    "value_tril": _r(float(x["total"]) / 1e6, 2) if _num(x.get("total")) else None,
                }
                for x in sh_rows
            ],
        }

    return {"investors": investors, "margin": margin, "short": short}


def build_metrics(data_dir: str, week_end: str | None = None) -> dict:
    """data_dir から week_end（省略時は最新の大引）までの直近5営業日の図表用データを組み立てる。"""
    if not data_dir or not os.path.isdir(data_dir):
        return {}
    days, prev_day = _pick_valid_history(data_dir, week_end)
    if not days:
        return {}

    since = str(days[0].get("date") or "")
    until = str(days[-1].get("date") or "")
    prev_date = str(prev_day.get("date") or "") if prev_day else None

    latest = _load_json(os.path.join(data_dir, "latest.json"), {}) or {}
    is_live = str(latest.get("date") or "") == until
    latest_taibike = (((latest.get("slots") or {}).get("taibike") or {}).get("data")) or None

    indices = _build_indices(days, prev_day)
    return {
        "period": {
            "start": since,
            "end": until,
            "prev": prev_date,
            "n_days": len(days),
        },
        "indices": indices,
        "days": _build_days(days, indices),
        "contrib": _build_contrib(days, latest_taibike, is_live),
        "sectors": _build_sectors(days),
        "macro": _build_macro(days, prev_day, latest_taibike, is_live),
        "gap": _build_gap(days, prev_day),
        "thermo": _build_thermo(days, prev_day),
        "ledger": _build_ledger(data_dir, since, until),
        "swing": _build_swing(data_dir, since, until, prev_date, is_live),
        "earnings": _build_earnings(data_dir, since, until),
        "flows": _build_flows(data_dir, since, until),
    }


def enrich_weekly(data_dir: str, week_end: str | None = None) -> dict:
    """既存の weekly.json の文章を保ったまま metrics を生成・追記して保存する。"""
    path = os.path.join(data_dir, "weekly.json")
    w = _load_json(path)
    if not isinstance(w, dict):
        return {}
    target = week_end or w.get("week_end")
    metrics = build_metrics(data_dir, week_end=target)
    w["metrics"] = metrics
    with open(path, "w", encoding="utf-8") as f:
        json.dump(w, f, ensure_ascii=False, indent=1)
    return w


def main() -> int:
    ap = argparse.ArgumentParser(description="週報の図表用データ（metrics）を集計する")
    ap.add_argument("--data-dir", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "data"))
    ap.add_argument("--week-end", default=None, help="対象週末日 YYYY-MM-DD")
    ap.add_argument("--enrich", action="store_true", help="docs/data/weekly.json に metrics を追記して保存")
    args = ap.parse_args()
    if args.enrich:
        w = enrich_weekly(args.data_dir, week_end=args.week_end)
        m = w.get("metrics") or {}
        p = m.get("period") or {}
        print(f"weekly.json に metrics を追記しました: {p.get('start')}〜{p.get('end')}（{p.get('n_days', 0)}営業日）")
    else:
        print(json.dumps(build_metrics(args.data_dir, week_end=args.week_end), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
