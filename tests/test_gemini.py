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

print("NG あり" if failed else "test_gemini: OK")
sys.exit(1 if failed else 0)
