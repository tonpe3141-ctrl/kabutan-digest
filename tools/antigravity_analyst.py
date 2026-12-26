"""Antigravity Cloud Automations 用の収集・材料準備・検証・公開スクリプト。

GEMINI_API_KEY を使わず、Antigravity 上のサブスク枠で分析 JSON を生成し、
既存の tools/gemini_analyst.py・tools/ai_brief.py・tools/ai_write.py の仕組みを
そのまま再利用して検証・書き込み・GitHub Pages 公開を行う。

使い方:
  python3 tools/antigravity_analyst.py prepare preopen --collect
  python3 tools/antigravity_analyst.py prepare weekly
  python3 tools/antigravity_analyst.py publish preopen /tmp/ag_kabutan_out.json --push
  python3 tools/antigravity_analyst.py publish weekly /tmp/ag_kabutan_out.json --dry-run
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import ai_brief  # noqa: E402
import ai_write  # noqa: E402
import gemini_analyst as g  # noqa: E402

MATERIAL_PATH = "/tmp/ag_kabutan_material.txt"
META_PATH = "/tmp/ag_kabutan_meta.json"


def _run(cmd: list[str], env: dict | None = None) -> None:
    print(f"$ {' '.join(cmd)}")
    subprocess.run(cmd, cwd=ROOT, env=env, check=True)


def _stamp_and_push(msg: str) -> None:
    _run([sys.executable, "tools/stamp_assets.py"])
    _run(["bash", "tools/publish.sh", msg])


def prepare(slot: str, collect: bool, any_date: bool) -> int:
    if collect and slot != "weekly":
        _run([sys.executable, "-m", "dashboard.build", "--slot", slot])
        ts = g.now_jst().strftime("%Y-%m-%d %H:%M")
        _stamp_and_push(f"データ更新: {slot} ({ts})")

    if slot != "weekly" and not any_date:
        why = g.fresh(slot)
        if why:
            print(f"❌ {why}", file=sys.stderr)
            return 1

    if slot == "weekly":
        material, week_end = g.weekly_material()
        system = (
            g.COMMON.replace(
                "- sources と src には要約の参照番号（K3 など）だけを書く。",
                "- 出典の番号は書かない。",
            )
            + "\n\n# 決まり（手順書）\n"
            + g.weekly_rules()
            + "\n\nファイルの保存・commit・通知はプログラムがするので、JSON オブジェクト1つだけを出力してください。"
        )
        content = system + "\n\n# 材料\n" + material
        meta = {
            "slot": slot,
            "week_end": week_end,
            "keys": ["headline", "sections"],
            "required": ["headline", "sections"],
        }
        print(f"週報材料を書き出しました: {MATERIAL_PATH}（{len(material):,}字, week_end={week_end}）")
    else:
        brief, refs = ai_brief.build(slot, 60000)
        refs_path = ai_brief.REFS.format(slot=slot)
        with open(refs_path, "w", encoding="utf-8") as f:
            json.dump(refs, f, ensure_ascii=False)
        all_keys = [k for grp in g.GROUPS[slot] for k in grp]
        required = list(g.REQUIRED.get(slot, ()))
        system = g.COMMON + "\n\n# 決まり（手順書）\n" + g.rules()
        ask = (
            f"\n\n# 今回の出力指示\n"
            f"区分は {slot}（{g.SLOT_JA[slot]}）です。\n"
            f"次のキーだけを持つ JSON オブジェクト1つを作成してください: {', '.join(all_keys)}。\n"
            f"必須: {', '.join(required) or 'なし'}。\n"
            f"ほかは、決まりの表と材料の条件に当てはまるときだけ書く（当てはまらなければキーを省く）。\n"
        )
        content = system + ask + "\n# 要約\n" + brief
        meta = {
            "slot": slot,
            "keys": all_keys,
            "required": required,
            "brief_chars": len(brief),
            "refs_count": len(refs),
            "refs_path": refs_path,
        }
        print(
            f"材料を書き出しました: {MATERIAL_PATH}"
            f"（要約 {len(brief):,}字・参照 {len(refs)}件・必須: {', '.join(required)}）"
        )

    with open(MATERIAL_PATH, "w", encoding="utf-8") as f:
        f.write(content)
    with open(META_PATH, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    print(f"対象キー: {', '.join(meta['keys'])}")
    return 0


def _load_material_body() -> str:
    if not os.path.exists(MATERIAL_PATH):
        return ""
    with open(MATERIAL_PATH, encoding="utf-8") as f:
        text = f.read()
    for marker in ("\n# 要約\n", "\n\n# 材料\n"):
        idx = text.find(marker)
        if idx >= 0:
            return text[idx + len(marker) :]
    return text


def publish(slot: str, json_path: str, push: bool, dry_run: bool) -> int:
    with open(json_path, encoding="utf-8") as f:
        out = g.parse_json(f.read())

    material = _load_material_body()
    title = f"{g.SLOT_JA[slot]} {g.now_jst():%m/%d}"

    if slot == "weekly":
        secs = [
            s
            for s in out.get("sections") or []
            if isinstance(s, dict) and s.get("title") and s.get("body")
        ]
        if not out.get("headline") or len(secs) < 3:
            print("❌ 週報の形が足りません（headline と sections 3件以上が必要）", file=sys.stderr)
            return 1
        left = g.unknown_numbers({"sections": secs}, material) if material else []
        if left:
            print(f"⚠️  材料に見当たらない数値: {'、'.join(left[:20])}")
        week_end = out.get("week_end")
        if not week_end and os.path.exists(META_PATH):
            with open(META_PATH, encoding="utf-8") as f:
                week_end = json.load(f).get("week_end")
        if not week_end:
            _, week_end = g.weekly_material()
        done = {
            "week_end": week_end,
            "headline": out["headline"],
            "sections": secs,
            "method": "Gemini による週次総括",
            "generated_at": g.now_jst().isoformat(timespec="seconds"),
        }
        if dry_run:
            print(json.dumps(done, ensure_ascii=False, indent=1))
        else:
            with open(os.path.join(g.DATA, "weekly.json"), "w", encoding="utf-8") as f:
                json.dump(done, f, ensure_ascii=False, indent=1)
            if push:
                ts = g.now_jst().strftime("%Y-%m-%d %H:%M")
                _stamp_and_push(f"AI分析: weekly ({ts})")
    else:
        all_keys = [k for grp in g.GROUPS[slot] for k in grp]
        required = list(g.REQUIRED.get(slot, ()))
        errs = g.problems(out, all_keys, required)
        clean = g.usable(out, all_keys)
        bad = g.unknown_numbers(clean, material) if material else []
        if errs:
            for e in errs:
                print(f"❌ {e}", file=sys.stderr)
        if bad:
            print(f"⚠️  要約に見当たらない数値: {'、'.join(bad[:20])}")
        if not clean.get("ai_commentary"):
            print("❌ 相場の解説（ai_commentary）が有効な形で揃っていません", file=sys.stderr)
            return 1
        if errs and any("(必須)" in e or "（必須）" in e for e in errs):
            print("❌ 必須キーに不備があるため公開を中止しました。修正して再実行してください。", file=sys.stderr)
            return 1
        done = clean
        if dry_run:
            print(json.dumps(done, ensure_ascii=False, indent=1))
        else:
            fd, path = tempfile.mkstemp(suffix=".json")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(done, f, ensure_ascii=False)
            os.environ["AI_NAME"] = "Gemini"
            argv, sys.argv = sys.argv, ["ai_write.py", slot, path]
            try:
                if ai_write.main() != 0:
                    print("❌ tools/ai_write.py が書き込めませんでした", file=sys.stderr)
                    return 1
            finally:
                sys.argv = argv
                os.unlink(path)
            if push:
                ts = g.now_jst().strftime("%Y-%m-%d %H:%M")
                _stamp_and_push(f"AI分析: {slot} ({ts})")

    body = g.message(slot, done)
    print(f"--- 通知 ---\n{title}\n{body}")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] not in ("prepare", "publish") or argv[1] not in g.SLOT_JA:
        print(__doc__)
        return 2
    cmd, slot = argv[0], argv[1]
    if cmd == "prepare":
        return prepare(slot, collect="--collect" in argv[2:], any_date="--any-date" in argv[2:])
    if len(argv) < 3:
        print("ERROR: publish には JSON ファイルパスが必要です", file=sys.stderr)
        return 2
    return publish(slot, argv[2], push="--push" in argv[3:], dry_run="--dry-run" in argv[3:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
