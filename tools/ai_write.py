"""Routine が書いた分析を latest.json・ledger.json・themes.json に差し込む（トークンを減らす。DESIGN.md 23章）。

Routine は中身だけを1つの JSON に書く。決まった形（method・generated_at）と、sources の参照番号（tools/ai_brief.py が
付けた [K3] など）から {title, url} への置き換えはここでやる。自分の区分の ai_* だけを差し替え、ほかには触れない。

  python tools/ai_write.py taibike /tmp/ai_out.json

入力（あるキーだけ書く）:
  {"ai_commentary": {"headline": "...", "gist": "要は…", "sections": [{"kind": "flow", "title": "...", "body": "..."}], "sources": ["K1", "P3"],
                     "factors": {"up": ["支えになる材料"], "down": ["重しになる材料"]},
                     "points": [{"title": "...", "body": "...", "codes": ["6857"], "src": "K4"}],
                     "views": [{"src": "A2", "text": "..."}]},
   "ai_macro":      {同じ形},
   "ai_earnings":   {"headline", "winds": [...], "items": [...], "sources": [...]},
   "ai_picks":      {"items": [{"code": "4478", "why": "..."}]},
   "ai_news":       {"headline": "...", "topics": [{"title": "...", "body": "...", "codes": ["593A"]}], "sources": ["A2"]},
   "ai_review":     {"headline": "...", "gist": "要は…", "plan": ["もし〜なら、〜"], "sections": [{"title": "...", "body": "..."}],
                     "lessons": ["..."], "checks": ["..."], "sources": ["K1"]},
   "ledger_notes":  {"4004": {"notes": "...", "source": "K2"}},
   "themes_add":    {"5803": {"name": "フジクラ", "themes": ["電線", "データセンター"]}}}
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "docs", "data")
REFS = "/tmp/ai_refs_{slot}.json"
AI_KEYS = ("ai_commentary", "ai_macro", "ai_earnings", "ai_picks", "ai_news", "ai_review", "ai_institutional")
METHOD = {"ai_commentary": "Claude による分析", "ai_macro": "Claude による分析",
          "ai_earnings": "Claude による分析", "ai_picks": "Claude による理由づけ", "ai_news": "Claude による分析",
          "ai_review": "Claude による振り返り", "ai_institutional": "Claude による機関視点分析"}


def jst_now() -> str:
    out = subprocess.run(["date", "+%Y-%m-%dT%H:%M:%S+09:00"], capture_output=True, text=True,
                         env={**os.environ, "TZ": "Asia/Tokyo"}).stdout.strip()
    return out


def resolve(src, refs: dict) -> list[dict]:
    out, seen = [], set()
    for s in src or []:
        if isinstance(s, dict) and s.get("url"):
            r = {"title": s.get("title") or s["url"], "url": s["url"]}
        else:
            r = refs.get(str(s).strip("[] "))
        if r and r["url"] not in seen:
            seen.add(r["url"])
            out.append(r)
    return out


STORY_KINDS = ("flow", "drivers", "sectors", "view", "ahead")   # 相場の解説の節の種類（DESIGN.md 42章）


def shape_story(v: dict, refs: dict) -> tuple[dict, list[str]]:
    """ai_commentary の節の種類（kind）・支え／重し（factors）・points（注目銘柄）・views（各社の見方）を整える。形の崩れた項目は捨てて警告だけ出す
    （見立て全体を書き込まないより、崩れた1項目を落とす方がよい）。src の参照番号は媒体名・見出し・URL に戻す。"""
    warn, pts, views = [], [], []
    for p in v.get("points") or []:
        if not (isinstance(p, dict) and isinstance(p.get("title"), str) and isinstance(p.get("body"), str)
                and p["title"].strip() and p["body"].strip()):
            warn.append("points: title と body の無い項目を捨てました")
            continue
        x = {"title": p["title"].strip(), "body": p["body"].strip(),
             "codes": [str(c) for c in (p.get("codes") if isinstance(p.get("codes"), list) else []) if c][:4]}
        src = resolve([p["src"]], refs) if p.get("src") else []
        if src:
            x["source"] = src[0]
        pts.append(x)
    for w in v.get("views") or []:
        text = w.get("text") if isinstance(w, dict) else None
        if not (isinstance(text, str) and text.strip()):
            warn.append("views: text の無い項目を捨てました")
            continue
        x = {"text": text.strip()}
        src = resolve([w["src"]], refs) if w.get("src") else []
        if src:
            t = src[0]["title"]
            x.update(outlet=t.split(": ", 1)[0] if ": " in t else "", title=t.split(": ", 1)[-1], url=src[0]["url"])
        views.append(x)
    secs = []
    for sec in v.get("sections") or []:
        x = dict(sec)
        if x.get("kind") not in STORY_KINDS:
            if x.get("kind"):
                warn.append(f"sections: kind {x['kind']!r} は {'/'.join(STORY_KINDS)} のどれでもないので外しました")
            x.pop("kind", None)
        secs.append(x)
    kinds = [x.get("kind") for x in secs if x.get("kind")]
    if not kinds:
        warn.append("sections: kind（flow/drivers/sectors/view/ahead）が無いので、アプリは節の札を出しません")
    elif len(kinds) != len(set(kinds)):
        warn.append("sections: 同じ kind の節が2つあります")
    for x in secs:
        if re.search(r"(^|。)\s*だから", x.get("body") or ""):
            warn.append("sections: 本文に「だから〜」の文があります（この1枚では書かない。見出しが結論を言う）")
            break
    fac, f = {}, v.get("factors")
    if isinstance(f, dict):
        for side in ("up", "down"):
            items = [str(t).strip() for t in (f.get(side) or []) if isinstance(t, str) and t.strip()][:4]
            if items:
                fac[side] = items
    elif f:
        warn.append("factors: {up: [...], down: [...]} の形でないので捨てました")
    out = {k: val for k, val in v.items() if k not in ("points", "views", "factors", "sections")}
    out["sections"] = secs
    if fac:
        out["factors"] = fac
    if pts:
        out["points"] = pts
    if views:
        out["views"] = views
    return out, warn


def shape_institutional(v: dict) -> dict:
    """ai_institutional の shifts / traps から空要素を除き最大4件に整える。"""
    out = dict(v)
    for field in ("shifts", "traps"):
        if isinstance(out.get(field), list):
            items = [str(x).strip() for x in out[field] if isinstance(x, str) and x.strip()][:4]
            out[field] = items
    return out


def check(key: str, v: dict) -> list[str]:
    errs = []
    if key == "ai_review":
        for f in ("plan", "lessons", "checks"):
            if not isinstance(v.get(f) or [], list):
                errs.append(f"ai_review: {f} は文字列の配列")
        if not isinstance(v.get("gist") or "", str):
            errs.append("ai_review: gist は文字列")
    if key in ("ai_commentary", "ai_macro") and not isinstance(v.get("gist") or "", str):
        errs.append(f"{key}: gist は文字列")
    if key in ("ai_commentary", "ai_macro", "ai_review"):
        if not v.get("headline") or not v.get("sections"):
            errs.append(f"{key}: headline と sections が要る")
        for s in v.get("sections") or []:
            if not (s.get("title") and s.get("body")):
                errs.append(f"{key}: セクションに title と body が要る")
    if key == "ai_institutional":
        if not isinstance(v.get("headline"), str) or not v.get("headline").strip():
            errs.append("ai_institutional: headline が要る")
        if not isinstance(v.get("gist") or "", str):
            errs.append("ai_institutional: gist は文字列")
        for f in ("short_term", "mid_term"):
            sec = v.get(f)
            if not isinstance(sec, dict) or not (sec.get("title") and sec.get("body")):
                errs.append(f"ai_institutional: {f} に title と body が要る")
        for f in ("shifts", "traps"):
            if not isinstance(v.get(f) or [], list):
                errs.append(f"ai_institutional: {f} は文字列の配列")
    if key == "ai_earnings" and not (v.get("headline") and (v.get("items") or v.get("winds"))):
        errs.append("ai_earnings: headline と items か winds が要る")
    if key == "ai_news":
        if not v.get("headline") or not v.get("topics"):
            errs.append("ai_news: headline と topics が要る")
        for t in v.get("topics") or []:
            if not (t.get("title") and t.get("body")):
                errs.append("ai_news: topics に title と body が要る")
            if not isinstance(t.get("codes") or [], list):
                errs.append("ai_news: codes は銘柄コードの配列")
    if key == "ai_picks":
        for it in v.get("items") or []:
            if not (it.get("code") and it.get("why")):
                errs.append("ai_picks: items に code と why が要る")
    return errs


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    slot, path = sys.argv[1], sys.argv[2]
    with open(path, encoding="utf-8") as f:
        inp = json.load(f)
    try:
        with open(REFS.format(slot=slot), encoding="utf-8") as f:
            refs = json.load(f)
    except (OSError, ValueError):
        refs = {}
        print("⚠️  参照番号の表がありません（先に tools/ai_brief.py を実行）。番号の sources は捨てます")
    errs = [e for k in AI_KEYS if inp.get(k) for e in check(k, inp[k])]
    if errs:
        print("❌ 書き込みません:\n  " + "\n  ".join(errs))
        return 1
    now = jst_now()
    lp = os.path.join(DATA, "latest.json")
    with open(lp, encoding="utf-8") as f:
        latest = json.load(f)
    data = ((latest.get("slots") or {}).get(slot) or {}).get("data")
    if data is None:
        print(f"❌ latest.json に {slot} がありません")
        return 1
    done = []
    for k in AI_KEYS:
        v = inp.get(k)
        if not v:
            continue
        v = {**v, "method": METHOD[k].replace("Claude", os.environ.get("AI_NAME") or "Claude"), "generated_at": now}
        if k == "ai_commentary":
            v, warn = shape_story(v, refs)
            for w in sorted(set(warn)):
                print("⚠️  " + w)
        if k == "ai_institutional":
            v = shape_institutional(v)
        if k == "ai_picks":                 # どの日の引けの注文に書いた理由か（アプリは注文の日付と合うときだけ出す）
            v["asof"] = (((data.get("thermo") or {}).get("swing")) or {}).get("asof")
        if "sources" in v or k != "ai_picks":
            v["sources"] = resolve(v.get("sources"), refs)
        data[k] = v
        done.append(f"{k}（出典 {len(v.get('sources') or [])}）")
    with open(lp, "w", encoding="utf-8") as f:
        json.dump(latest, f, ensure_ascii=False, separators=(",", ":"))
    notes = inp.get("ledger_notes") or {}
    if notes:
        p = os.path.join(DATA, "ledger.json")
        with open(p, encoding="utf-8") as f:
            led = json.load(f)
        n = 0
        for e in led.get("entries") or []:
            x = notes.get(e.get("code"))
            if x and not e.get("notes") and x.get("notes"):
                e["notes"] = x["notes"]
                src = resolve([x.get("source")], refs) if x.get("source") else []
                if src:
                    e["note_url"] = src[0]["url"]
                n += 1
        with open(p, "w", encoding="utf-8") as f:
            json.dump(led, f, ensure_ascii=False, indent=1)
        done.append(f"台帳の理由 {n}件")
    add = inp.get("themes_add") or {}
    if add:
        p = os.path.join(DATA, "themes.json")
        with open(p, encoding="utf-8") as f:
            th = json.load(f)
        st = th.setdefault("stocks", {})
        n = 0
        for code, x in add.items():
            if code not in st and x.get("themes"):                # 既存の行は変えない
                st[code] = {"name": x.get("name") or code, "themes": list(x["themes"])[:3]}
                n += 1
        with open(p, "w", encoding="utf-8") as f:
            json.dump(th, f, ensure_ascii=False, indent=1)
        done.append(f"テーマ辞書 +{n}")
    print("✅ " + "、".join(done) if done else "書くものがありませんでした")
    return 0


if __name__ == "__main__":
    sys.exit(main())
