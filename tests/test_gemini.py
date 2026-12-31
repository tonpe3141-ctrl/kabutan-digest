"""tools/gemini_analyst.py の回帰テスト（ネットワーク不要。Gemini は呼ばない）。"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import gemini_analyst as g  # noqa: E402

failed = 0


def check(label: str, got, want):
    global failed
    if got != want:
        failed += 1
        print(f"NG {label}: {got!r} != {want!r}")


check("手順書の決まりを読める", all(x in g.rules() for x in ("材料の読み方", "ai_commentary", "ai_review")), True)
check("週報の決まりを読める", "week_end" in g.weekly_rules(), True)
check("JSON をコードの囲みから取り出す", g.parse_json('```json\n{"a": 1}\n```'), {"a": 1})
check("材料に無い数値だけを挙げる",
      g.unknown_numbers({"body": "日経は60,245円で1.30%安。約300円の寄与、25日線、99,999円", "codes": ["6857"]},
                        "日経平均: 60,245.00（-1.3%）"), ["99999"])
ok = {"headline": "h", "sections": [{"title": "t", "body": "b"}]}
check("形の崩れたキーだけを落とす",
      sorted(g.usable({"ai_commentary": ok, "ai_news": {"headline": "h"}, "themes_add": {"1": "x"}},
                      ("ai_commentary", "ai_news", "themes_add"))), ["ai_commentary"])
check("必須の欠けを指摘する", bool(g.problems({}, ("ai_commentary",), ("ai_commentary",))), True)

# ルール絞り込み
r_sub = g.rules_for(["ai_commentary", "themes_add"])
check("rules_for は必要な節（4a/4e）を含み不要な節（4b/4g）を含まない",
      ("4a." in r_sub and "4e." in r_sub and "### 4b." not in r_sub and "### 4g." not in r_sub), True)
check("rules_for は全ルールより短い", len(r_sub) < len(g.rules()), True)

# 既出要約の圧縮
s_done = g.summarize_done({
    "ai_commentary": {
        "headline": "反発して6万円回復",
        "sections": [{"title": "半導体主導で上昇", "body": "長い本文" * 100}],
        "points": [{"title": "アドテスト急伸", "body": "長い説明" * 50}],
    }
})
check("summarize_done は見出しと節見出しだけを短く出す",
      ("反発して6万円回復" in s_done and "半導体主導で上昇" in s_done and "アドテスト急伸" in s_done and len(s_done) < 120), True)

# ai_brief のノイズ除去・active_keys・build_for
import ai_brief  # noqa: E402
ak_zenba = ai_brief.active_keys("zenba", {
    "date": "2026-12-29",
    "slots": {"zenba": {"data": {"theme_flow": {"unknown_codes": [{"code": "9999", "name": "X"}]}}}},
})
check("active_keys(zenba) は ai_commentary と themes_add のみ", ak_zenba, ["ai_commentary", "themes_add"])
_slots = (g.load("latest.json", {}) or {}).get("slots") or {}
sample_slot = next((s for s in ("taibike", "zenba", "preopen") if s in _slots), "preopen")
b_sub, _ = ai_brief.build_for(sample_slot, ("ai_commentary",), 50000)
b_full, _ = ai_brief.build(sample_slot, 60000)
check("build_for は Yahoo AIトピックスを含まない", "Yahoo AIトピックス" not in b_sub, True)
check("build_for(ai_commentary) はフル要約より大幅に短い", len(b_sub) < len(b_full), True)

# dashboard.names が bs4 無しで動作する（読み込み確認）
from dashboard import names as names_mod  # noqa: E402
check("names.known() が辞書を返す", isinstance(names_mod.known(), dict) and len(names_mod.known()) > 0, True)

# ai_institutional のルール切り出し・バリデーション・active_keys・要約
import ai_write  # noqa: E402
r_inst = g.rules_for(["ai_institutional"])
check("rules_for(ai_institutional) は 4h を含み 4b/4g を含まない",
      ("4h." in r_inst and "### 4b." not in r_inst and "### 4g." not in r_inst), True)
ok_inst = {
    "headline": "内需優位が続く", "gist": "海外勢売りに対し事業法人が下支え。",
    "short_term": {"title": "短期は一服", "body": "短期資金は入れ替わり。だから様子見。"},
    "mid_term": {"title": "中期はバリュー", "body": "60日差はバリュー優位。だから偏りに注意。"},
    "shifts": ["もし海外勢が買い越すなら、大型株を見直す"], "traps": ["改善帯の短期反発だけで復活と決めない"],
}
check("ai_write.check(ai_institutional) 正常", ai_write.check("ai_institutional", ok_inst), [])
check("ai_write.check(ai_institutional) 必須欠け検出", bool(ai_write.check("ai_institutional", {"headline": "x"})), True)
ak_pre = ai_brief.active_keys("preopen", {"date": "2026-12-31", "slots": {"preopen": {"data": {}}}})
ak_tai = ai_brief.active_keys("taibike", {"date": "2026-12-31", "slots": {"taibike": {"data": {}}}})
check("active_keys(preopen/taibike) に ai_institutional が入る",
      ("ai_institutional" in ak_pre and "ai_institutional" in ak_tai), True)
b_inst, _ = ai_brief.build_for(sample_slot, ("ai_institutional",), 50000)
check("build_for(ai_institutional) に機関投資家の視点節が入る", "機関投資家の視点" in b_inst, True)

# antigravity_analyst がインポートでき prepare(--any-date) で材料が書ける
import antigravity_analyst as ag  # noqa: E402
rc = ag.prepare(sample_slot, any_date=True)
check(f"antigravity_analyst.prepare({sample_slot}, any_date) 成功", rc, 0)
check("antigravity_analyst が material と meta を生成",
      os.path.exists(ag.MATERIAL_PATH) and os.path.exists(ag.META_PATH), True)

# dashboard.weekly の週報図表集計と欠損耐性
from dashboard import weekly as weekly_mod  # noqa: E402
wm = weekly_mod.build_metrics(g.DATA, week_end="2026-12-25")
for k in ("period", "indices", "days", "contrib", "sectors", "macro", "gap", "thermo", "ledger", "swing", "earnings", "flows"):
    check(f"weekly.metrics に {k} がある", k in wm, True)
check("weekly.days は 5 営業日", len(wm.get("days") or []), 5)
check("weekly.indices.nikkei.wk_pct", (wm.get("indices") or {}).get("nikkei", {}).get("wk_pct"), -0.39)
check("weekly.gap.rows は 5 件", len((wm.get("gap") or {}).get("rows") or []), 5)
check("weekly.swing.week_closed は 7 件", len((wm.get("swing") or {}).get("week_closed") or []), 7)
check("weekly.flows.short.ratio", ((wm.get("flows") or {}).get("short") or {}).get("ratio"), 43.5)
check("weekly.build_metrics は欠損ディレクトリで空辞書を返す", weekly_mod.build_metrics("/nonexistent/path/weekly"), {})

print("NG あり" if failed else "test_gemini: OK")
sys.exit(1 if failed else 0)
