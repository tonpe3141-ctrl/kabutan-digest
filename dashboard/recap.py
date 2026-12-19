"""市況のまとめ記事: 総覧の「なぜこう動いたか」の土台（DESIGN.md 40章）。

入口は機械、読みは LLM。ここは記事を選び、本文を整え、取り出すだけで、文章は書かない。
  選ぶ   その区分の値動きをまとめた記事（株探の大引け／前引け・マーケット日報・話題株ピックアップ、
         トレーダーズ・ウェブの概況・明日の戦略、時事の〔東京株式〕、ウエルスアドバイザーの大引け／前引け。
         寄り前は〔米株式〕・NY市場概況・前日の明日の戦略）。型ごとにいちばん新しい1本（話題株は全部）
  整える 銘柄コードの改行（<\\n6857\\n>）を (6857) に、関連リンク・数字の表・配信元の行から後ろを落とす
  取り出す 書き出し（最初の1〜2文）・株探の「本日のポイント」・個別の材料（株探の個別材料株と話題株ピックアップの
         銘柄ごとの理由の1文）
Routine（tools/ai_brief.py）は整えた本文を長めに読み、ai_commentary の points（注目ポイント）と views（各社の見方）に
言い換えて書く。アプリは Routine の分がまだ無いときだけ、書き出しと本日のポイントで代わりに埋める（記事の言葉のまま・出所つき）。

すべて純関数。入力は build.py が集めた payload の kabutan・press の区画。
"""
from __future__ import annotations

import re
from datetime import date, timedelta

LEAD_MAX = 200               # 書き出しの上限（字）
WHY_MAX = 100                # 個別の材料の1文の上限（字）
STOCKS_MAX = 16              # 個別の材料の行の上限
MIN_BODY = 120               # これより短い本文は数字だけの速報なので選ばない

# (区分, 媒体, 型, 見出しの形)。上ほど先に並べる。媒体は株探の記事なら「株探」、報道は provider
_MARKET = ("zenba", "taibike")
KINDS = [
    ("taibike", "株探", "大引け", r"日経平均 大引け｜|日経平均\d+日大引け＝"),
    ("taibike", "株探", "マーケット日報", r"マ[ー－]ケット日報"),
    ("taibike", "株探", "話題株", r"話題株ピックアップ【夕刊】"),
    ("zenba", "株探", "前引け", r"日経平均 前引け｜|日経平均\d+日前引け＝"),
    ("zenba", "株探", "話題株", r"話題株ピックアップ【昼刊】"),
    ("taibike", "トレーダーズ・ウェブ", "大引け概況", r"大引け概況"),
    ("taibike", "トレーダーズ・ウェブ", "明日の戦略", r"明日の戦略"),
    ("zenba", "トレーダーズ・ウェブ", "前引け概況", r"前引け概況"),
    ("taibike", "時事通信", "東京株式", r"^〔東京株式〕(?!.*前場)"),
    ("zenba", "時事通信", "東京株式", r"^〔東京株式〕.*前場"),
    ("taibike", "ウエルスアドバイザー", "大引け", r"＝[0-9０-９]+日大引け$"),
    ("zenba", "ウエルスアドバイザー", "前引け", r"＝[0-9０-９]+日前引け$"),
    # 寄り前: 夜間の米国と、前日の東京
    ("preopen", "時事通信", "米株式", r"^〔米株式〕"),
    ("preopen", "時事通信", "NY株式のポイント", r"^〔(NY|ＮＹ)株式のポイント〕"),
    ("preopen", "トレーダーズ・ウェブ", "NY市場概況", r"NY(市場)?概況|NYマーケットダイジェスト"),
    ("preopen", "トレーダーズ・ウェブ", "明日の戦略", r"明日の戦略"),
    ("preopen", "トレーダーズ・ウェブ", "今日の株式見通し", r"今日の株式見通し"),
    ("preopen", "株探", "明日の株式相場", r"明日の株式相場に向けて"),
    ("preopen", "株探", "大引け", r"日経平均 大引け｜"),
]
_MULTI = {"話題株"}          # 同じ型を何本も採る（話題株ピックアップの(1)(2)(3)）

_CODE = re.compile(r"[ \t]*<\s*\n?\s*([0-9]{3}[0-9A-Z])\s*\n?\s*>")
_TAIL = ("\n関連リンク", "\n関連銘柄の掲示板", "\n提供：", "\n株探ニュース（minkabu PRESS）", "\n株探ニュース\n",
         "（了）", "\n時事通信\n", "\nウエルスアドバイザー\n")
_DATE_TAIL = re.compile(r"\n(［\d{4}年\d{1,2}月\d{1,2}日］|\d{1,2}/\d{1,2}\([月火水木金土日]\) \d{1,2}:\d{2})")
_TABLE = re.compile(r"\n日経平均\n[\d,.]+[ 　]+[+\-−]")          # トレーダーズ・ウェブの概況の末尾の数字の表
_POINT = re.compile(r"^[１-９1-9][．.]\s*(.+)$")
_MATERIAL = re.compile(r"^([△▼])\s*(.+?)\s*\(([0-9]{3}[0-9A-Z])\)\s*\[([^\]]+)\]\s*\n(.+)$", re.M)
_PICKUP = re.compile(r"^■\s*(.+?)\s*\(([0-9]{3}[0-9A-Z])\)[ 　]+[\d,.]+円[ 　]+([+\-−]?[\d,.]+)\s*円\s*\(([+\-−]?[\d.]+)％\)[^\n]*\n(.+)$",
                     re.M)
_REASON = re.compile(r"好感|嫌気|材料視|買われ|売られ|受け|発表|伝わ|背景|期待|警戒|懸念|手掛かり|反応|格上げ|格下げ|引き上げ|引き下げ")
_PREFIX = re.compile(r"^(【[^】]{1,12}】|（[^）]{1,8}）)+")
_STATE = re.compile(r"(している|していた|が高い|が安い|が軟調|が堅調|となっている|が買われている|が売られている)。$")
_CODE_PAREN = re.compile(r"\(([0-9]{3}[0-9A-Z])\)")


def outlet_of(a: dict) -> str:
    if a.get("category") == "株探" or str(a.get("source") or "").startswith("株探"):
        return "株探"
    return str(a.get("provider") or a.get("source") or "")


def clean(body: str) -> str:
    """本文を読みやすく整える: コードを (6857) に、末尾の関連リンク・表・配信元の行を落とす。"""
    s = _CODE.sub(r"(\1)", str(body or "").replace("\r", ""))
    cut = len(s)
    for t in _TAIL:
        i = s.find(t)
        if 0 < i < cut:
            cut = i
    for rx in (_DATE_TAIL, _TABLE):
        m = rx.search(s)
        if m and 0 < m.start() < cut:
            cut = m.start()
    s = s[:cut]
    s = re.sub(r"[ \t　]+\n", "\n", s)
    s = re.sub(r"\n{2,}", "\n", s)
    return s.strip()


def _sentences(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"(?<=。)", text.replace("\n", "")) if x.strip()]


def lead(text: str, n: int = LEAD_MAX, seen: set | None = None) -> str:
    """書き出しの1〜2文（n 字まで）。見出しの【プライム】【ニューヨーク時事】などは外す。
    seen（先に並べた記事の文）にある文は飛ばす（明日の戦略の前半は大引け概況と同じ文）。
    最初の文が数字だけで理由の語が無ければ、続く2文のうち理由の語がある文を足す（時事の〔東京株式〕は2文目が理由）。"""
    sents = [_PREFIX.sub("", x) for x in _sentences(_PREFIX.sub("", text.lstrip()))]
    if seen:
        sents = [x for x in sents if x not in seen] or sents
    if not sents:
        return ""
    out = sents[0]
    rest = sents[1:3]
    if not _REASON.search(out):
        add = next((x for x in rest if _REASON.search(x)), None)
        if add is None and len(out) < 60 and rest:
            add = rest[0]
        if add and len(out) + len(add) <= n:
            out += add
    elif len(out) < 60 and rest and len(out) + len(rest[0]) <= n:
        out += rest[0]
    out = re.sub(r"\s*\(([0-9]{3}[0-9A-Z])\)\s*", "", out)
    return out if len(out) <= n else out[: n - 1] + "…"


def points(text: str) -> list[str]:
    """株探の大引け記事の「本日のポイント」（番号つきの行）。"""
    i = text.find("■本日のポイント")
    if i < 0:
        return []
    out = []
    for line in text[i:].split("\n")[1:]:
        if line.startswith("■"):
            break
        m = _POINT.match(line.strip())
        if m:
            out.append(m.group(1).strip())
    return out[:6]


def _why(paragraph: str) -> str:
    """銘柄の段落から理由の1文: 最初の文が「〜が続伸している。」だけなら、理由の語がある次の文。"""
    sents = _sentences(paragraph)
    if not sents:
        return ""
    pick = sents[0]
    if len(sents) > 1 and (len(pick) < 40 or _STATE.search(pick) or not _REASON.search(pick)):
        pick = next((x for x in sents[1:3] if _REASON.search(x)), sents[1] if _STATE.search(pick) else pick)
    pick = _CODE_PAREN.sub("", _CODE.sub("", pick))
    return pick if len(pick) <= WHY_MAX else pick[: WHY_MAX - 1] + "…"


def stocks(text: str, kind: str) -> list[dict]:
    """個別の材料: 株探の大引けの「個別材料株」（△▼）と、話題株ピックアップの銘柄ごとの理由。"""
    out = []
    if kind == "話題株":
        for m in _PICKUP.finditer(text):
            try:
                p = float(m.group(4).replace("−", "-"))
            except ValueError:
                p = None
            out.append({"code": m.group(2), "name": m.group(1).strip(), "up": (p or 0) >= 0, "pct": p,
                        "why": _why(m.group(5))})
    else:
        i = text.find("■個別材料株")
        if i >= 0:
            seg = text[i:]
            j = seg.find("\n東証プライムの値上がり率上位")
            seg = seg[:j] if j > 0 else seg
            for m in _MATERIAL.finditer(seg):
                why = m.group(5).strip()
                out.append({"code": m.group(3), "name": m.group(2).strip(), "up": m.group(1) == "△",
                            "pct": None, "market": m.group(4), "why": why[:WHY_MAX]})
    return out


def select(kabutan: dict | None, press: dict | None, slot: str, day: str) -> list[dict]:
    """その区分のまとめ記事を、型ごとにいちばん新しい1本（話題株は全部）選ぶ。KINDS の順に並べる。"""
    rows = [dict(a, _outlet=outlet_of(a)) for a in ((kabutan or {}).get("articles") or [])]
    rows += [dict(a, _outlet=outlet_of(a)) for a in ((press or {}).get("articles") or [])]
    try:
        d0 = date.fromisoformat(day)
    except (TypeError, ValueError):
        d0 = None
    since = (d0 - timedelta(days=4)).isoformat() if (d0 and slot == "preopen") else (day or "")
    picked, seen = [], set()
    for k_slot, outlet, kind, pat in KINDS:
        if k_slot != slot:
            continue
        rx = re.compile(pat)
        cands = [a for a in rows if a["_outlet"] == outlet and rx.search(a.get("headline") or "")
                 and len(a.get("body") or "") >= MIN_BODY and (a.get("published_at") or "")[:10] >= since
                 and (slot == "preopen" or (a.get("published_at") or "")[:10] <= (day or "9999"))]
        cands.sort(key=lambda a: a.get("published_at") or "", reverse=True)
        for a in cands if kind in _MULTI else cands[:1]:
            if a.get("url") in seen:
                continue
            seen.add(a.get("url"))
            picked.append({**a, "_kind": kind})
    return picked


def build(slot: str, kabutan: dict | None, press: dict | None, day: str) -> dict | None:
    """latest.json の recap: 記事（媒体・型・見出し・URL・時刻・書き出し・本日のポイント）と個別の材料。"""
    arts, st, seen, sents = [], [], set(), set()
    for a in select(kabutan, press, slot, day):
        text = clean(a.get("body"))
        kind = a["_kind"]
        pts = points(text) if a["_outlet"] == "株探" and kind == "大引け" else []
        row = {"outlet": a["_outlet"], "kind": kind, "title": a.get("headline"), "url": a.get("url"),
               "at": a.get("published_at"), "lead": "" if (pts or kind == "話題株") else lead(text, seen=sents)}
        sents.update(_sentences(text))
        if pts:
            row["points"] = pts
        arts.append(row)
        for x in stocks(text, kind) if a["_outlet"] == "株探" else []:
            if x["code"] in seen or not x["why"]:
                continue
            seen.add(x["code"])
            st.append({**x, "outlet": "株探", "url": a.get("url")})
    if not arts:
        return None
    return {"articles": arts, "stocks": st[:STOCKS_MAX], "n": len(arts)}
