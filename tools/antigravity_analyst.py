"""Antigravity Cloud Automations 用の収集・材料準備・検証・公開スクリプト。

100% Python 標準ライブラリで動作し（pip install 不要）、
GEMINI_API_KEY を使わず Antigravity 上で分析 JSON を生成して
既存の tools/gemini_analyst.py・tools/ai_brief.py・tools/ai_write.py を再利用する。

使い方:
  python3 tools/antigravity_analyst.py prepare preopen --actions
  python3 tools/antigravity_analyst.py prepare taibike --actions --force-collect
  python3 tools/antigravity_analyst.py prepare weekly
  python3 tools/antigravity_analyst.py prepare preopen --any-date
  python3 tools/antigravity_analyst.py publish preopen /tmp/ag_kabutan_out.json --push --notify
  python3 tools/antigravity_analyst.py publish weekly /tmp/ag_kabutan_out.json --dry-run
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import ai_brief  # noqa: E402
import ai_write  # noqa: E402
import gemini_analyst as g  # noqa: E402

REPO = "tonpe3141-ctrl/kabutan-digest"
MATERIAL_PATH = "/tmp/ag_kabutan_material.txt"
META_PATH = "/tmp/ag_kabutan_meta.json"
MIN_HOUR_MIN = {
    "preopen": (6, 0),
    "zenba": (11, 30),
    "taibike": (15, 30),
}
ALLOWED_PUBLISH_FILES = (
    "docs/data/latest.json",
    "docs/data/ledger.json",
    "docs/data/themes.json",
    "docs/data/weekly.json",
    "docs/index.html",
)


def _run(cmd: list[str], env: dict | None = None, check: bool = True,
         capture: bool = False) -> subprocess.CompletedProcess:
    print(f"$ {' '.join(cmd)}")
    return subprocess.run(
        cmd,
        cwd=ROOT,
        env=env,
        check=check,
        text=True,
        capture_output=capture,
    )


def _ensure_gh_auth() -> bool:
    """gh auth status を走らせて git の GitHub 認証ヘルパを有効化する。"""
    res = subprocess.run(
        ["gh", "auth", "status"],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    if res.returncode != 0:
        print(f"⚠️  gh auth status が失敗しました: {(res.stderr or res.stdout).strip()[:200]}", file=sys.stderr)
        return False
    return True


def _is_clean_for_sync() -> bool:
    """docs/ 以外や追跡中ファイルに未コミット変更が無いか確かめる。"""
    res = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    if res.returncode != 0:
        return False
    return not res.stdout.strip()


def _sync_main() -> bool:
    """origin/main を取得し、作業ツリーがクリーンなら fast-forward / reset する。"""
    res = _run(["git", "fetch", "origin", "main"], check=False)
    if res.returncode != 0:
        return False
    if not _is_clean_for_sync():
        print("ℹ️  作業ツリーに未コミット変更があるため reset をスキップします")
        return False
    res2 = _run(["git", "reset", "--hard", "origin/main"], check=False)
    return res2.returncode == 0


def _is_slot_fresh_for_window(slot: str, latest: dict | None = None) -> tuple[bool, str]:
    """今日の妥当な時間帯（preopen>=06:00, zenba>=11:30, taibike>=15:30）の収集か判定。"""
    if latest is None:
        latest = g.load("latest.json", {})
    now = g.now_jst()
    today = now.date().isoformat()
    at = (((latest.get("slots") or {}).get(slot) or {}).get("updated_at")) or ""
    if not at:
        return False, "なし"
    if at[:10] != today:
        return False, at
    mh = MIN_HOUR_MIN.get(slot)
    if mh:
        try:
            dt = datetime.fromisoformat(at)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=g.JST)
            dt_jst = dt.astimezone(g.JST)
            if (dt_jst.hour, dt_jst.minute) < mh:
                return False, f"{at}（時間帯 {mh[0]:02d}:{mh[1]:02d} より前）"
        except ValueError:
            return False, at
    return True, at


def _parse_gh_time(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _run_actions_collect(slot: str, timeout_sec: int = 15 * 60) -> int:
    """GitHub Actions の dashboard.yml を workflow_dispatch で起動し、完了まで待つ。"""
    started_at = datetime.now(timezone.utc)
    print(f"GitHub Actions で収集を開始します: slot={slot}")
    res = _run(
        ["gh", "workflow", "run", "dashboard.yml", "-R", REPO, "-f", f"slot={slot}"],
        check=False,
        capture=True,
    )
    if res.returncode != 0:
        print(f"❌ dashboard.yml の起動に失敗しました: {(res.stderr or res.stdout).strip()[:300]}", file=sys.stderr)
        return 1

    deadline = time.time() + timeout_sec
    run_id = None
    while time.time() < deadline:
        time.sleep(15)
        lr = subprocess.run(
            [
                "gh", "run", "list",
                "--workflow", "dashboard.yml",
                "-R", REPO,
                "--limit", "5",
                "--json", "databaseId,status,conclusion,createdAt,event",
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
        )
        if lr.returncode != 0:
            print(f"⚠️  実行状況の取得に失敗（再試行します）: {lr.stderr.strip()[:160]}")
            continue
        try:
            runs = json.loads(lr.stdout or "[]")
        except ValueError:
            continue
        target = None
        for r in runs:
            if run_id is not None and r.get("databaseId") == run_id:
                target = r
                break
            if run_id is None and r.get("event") == "workflow_dispatch":
                ct = _parse_gh_time(r.get("createdAt") or "")
                if ct and ct >= started_at.replace(microsecond=0) - timedelta(seconds=30):
                    target = r
                    run_id = r.get("databaseId")
                    print(f"Actions run を特定しました: id={run_id}")
                    break
        if not target:
            print("  Actions run の起動待ち...")
            continue
        status = target.get("status")
        conclusion = target.get("conclusion")
        print(f"  Actions id={run_id}: status={status} conclusion={conclusion or '-'}")
        if status == "completed":
            if conclusion != "success":
                print(f"❌ dashboard.yml が失敗しました（id={run_id}, conclusion={conclusion}）", file=sys.stderr)
                return 1
            return 0
    print(f"❌ dashboard.yml の完了待ちがタイムアウトしました（{timeout_sec // 60}分）", file=sys.stderr)
    return 1


def _stamp_and_push_local(msg: str) -> None:
    _run([sys.executable, "tools/stamp_assets.py"])
    _run(["bash", "tools/publish.sh", msg])


def _stage_allowed_and_commit(msg: str) -> bool:
    """verify_ai_merge.py の ALLOWED に該当する変更ファイルだけをコミットする。"""
    st = subprocess.run(
        ["git", "status", "--porcelain", "--", *ALLOWED_PUBLISH_FILES],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    )
    if not st.stdout.strip():
        print("変更なし。コミットしません。")
        return False
    existing = [p for p in ALLOWED_PUBLISH_FILES if os.path.exists(os.path.join(ROOT, p))]
    if existing:
        _run(["git", "add", "--", *existing])
    diff_chk = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT)
    if diff_chk.returncode == 0:
        print("変更なし。コミットしません。")
        return False
    # git user 未設定なら設定する
    name_res = subprocess.run(["git", "config", "user.name"], cwd=ROOT, text=True, capture_output=True)
    if not name_res.stdout.strip():
        _run(["git", "config", "user.name", "antigravity-bot"])
        _run(["git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"])
    _run(["git", "commit", "-q", "-m", msg])
    return True


def _push_with_fallback(slot: str) -> bool:
    """まず main へ直接 push（最大3回）。拒否時は claude/ag-{slot} へフォールバックし自動マージに委ねる。"""
    for i in range(1, 4):
        pull = _run(["git", "pull", "--rebase", "origin", "main"], check=False, capture=True)
        if pull.returncode != 0:
            print(f"⚠️  rebase に失敗（試行 {i}/3）: {(pull.stderr or pull.stdout).strip()[:200]}")
            subprocess.run(["git", "rebase", "--abort"], cwd=ROOT, check=False, capture_output=True)
            time.sleep(2 ** i)
            continue
        push = _run(["git", "push", "origin", "HEAD:main"], check=False, capture=True)
        if push.returncode == 0:
            print("✅ main へ直接 push しました")
            return True
        err = (push.stderr or push.stdout).strip()
        print(f"⚠️  main への push に失敗（試行 {i}/3）: {err[:240]}")
        time.sleep(2 ** i)

    branch = f"claude/ag-{slot}"
    print(f"ℹ️  自動マージブランチ {branch} への push にフォールバックします")
    fb = _run(["git", "push", "--force", "origin", f"HEAD:refs/heads/{branch}"], check=False, capture=True)
    if fb.returncode == 0:
        print(f"✅ {branch} へ push しました（merge-ai-branch.yml が自動マージします）")
        return True
    print(f"❌ {branch} への push にも失敗しました: {(fb.stderr or fb.stdout).strip()[:300]}", file=sys.stderr)
    return False


def _send_notify_workflow(title: str, body: str) -> None:
    res = _run(
        ["gh", "workflow", "run", "notify.yml", "-R", REPO, "-f", f"title={title}", "-f", f"body={body}"],
        check=False,
        capture=True,
    )
    if res.returncode == 0:
        print("✅ notify.yml を起動しました")
    else:
        print(f"⚠️  notify.yml の起動に失敗しました（公開は完了）: {(res.stderr or res.stdout).strip()[:200]}",
              file=sys.stderr)


def prepare(slot: str, collect: bool = False, actions: bool = False,
            force_collect: bool = False, any_date: bool = False) -> int:
    if actions or collect:
        _ensure_gh_auth()
    if actions:
        _sync_main()

    if actions and slot != "weekly":
        is_fresh, detail = _is_slot_fresh_for_window(slot)
        if is_fresh and not force_collect:
            print(f"ℹ️  {g.SLOT_JA[slot]} の当日収集は既に完了しています（{detail}）。Actions 起動をスキップします")
        else:
            print(f"ℹ️  {g.SLOT_JA[slot]} の当日収集が未完了のため Actions を起動します（現状: {detail}）")
            if _run_actions_collect(slot) != 0:
                return 1
            _sync_main()
    elif collect and slot != "weekly":
        _run([sys.executable, "-m", "dashboard.build", "--slot", slot])
        ts = g.now_jst().strftime("%Y-%m-%d %H:%M")
        _stamp_and_push_local(f"データ更新: {slot} ({ts})")

    if slot != "weekly" and not any_date:
        ok, detail = _is_slot_fresh_for_window(slot)
        if not ok:
            print(f"❌ {g.SLOT_JA[slot]} の今日の収集がありません（最新: {detail}）。Actions を確認してください",
                  file=sys.stderr)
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
            "active_keys": ["headline", "sections"],
            "required": ["headline", "sections"],
            "required_keys": ["headline", "sections"],
        }
        print(f"週報材料を書き出しました: {MATERIAL_PATH}（{len(material):,}字, week_end={week_end}）")
    else:
        active = ai_brief.active_keys(slot)
        active_set = set(active)
        brief, refs = ai_brief.build_for(slot, active, 42000)
        refs_path = ai_brief.REFS.format(slot=slot)
        with open(refs_path, "w", encoding="utf-8") as f:
            json.dump(refs, f, ensure_ascii=False)
        required = [k for k in g.REQUIRED.get(slot, ()) if k in active_set]
        system = g.COMMON + "\n\n# 決まり（手順書）\n" + g.rules_for(active)
        ask = (
            f"\n\n# 今回の出力指示\n"
            f"区分は {slot}（{g.SLOT_JA[slot]}）です。\n"
            f"次のキーだけを持つ JSON オブジェクト1つを作成してください: {', '.join(active)}。\n"
            f"必須: {', '.join(required) or 'なし'}。\n"
            f"ほかは、決まりの表と材料の条件に当てはまるときだけ書く（当てはまらなければキーを省く）。\n"
        )
        content = system + ask + "\n# 要約\n" + brief
        meta = {
            "slot": slot,
            "keys": active,
            "active_keys": active,
            "required": required,
            "required_keys": required,
            "brief_chars": len(brief),
            "rules_chars": len(system),
            "refs_count": len(refs),
            "refs_path": refs_path,
        }
        print(
            f"材料を書き出しました: {MATERIAL_PATH}"
            f"（要約 {len(brief):,}字・ルール {len(system):,}字・参照 {len(refs)}件・必須: {', '.join(required)}）"
        )

    with open(MATERIAL_PATH, "w", encoding="utf-8") as f:
        f.write(content)
    meta["material_bytes"] = len(content.encode("utf-8"))
    with open(META_PATH, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    print(f"active_keys: {', '.join(meta['active_keys'])}")
    print(f"required_keys: {', '.join(meta['required_keys'])}")
    print(f"material_bytes: {meta['material_bytes']:,}")
    return 0


def _load_material_body() -> str:
    if not os.path.exists(MATERIAL_PATH):
        return ""
    with open(MATERIAL_PATH, encoding="utf-8") as f:
        text = f.read()
    for marker in ("\n# 要約\n", "\n\n# 材料\n"):
        idx = text.find(marker)
        if idx >= 0:
            return text[idx + len(marker):]
    return text


def _apply_slot_write(slot: str, done: dict) -> bool:
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(done, f, ensure_ascii=False)
    os.environ["AI_NAME"] = "Gemini"
    argv, sys.argv = sys.argv, ["ai_write.py", slot, path]
    try:
        return ai_write.main() == 0
    finally:
        sys.argv = argv
        os.unlink(path)


def publish(slot: str, json_path: str, push: bool = False, dry_run: bool = False,
            notify: bool = False) -> int:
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
        from dashboard import weekly as weekly_mod
        done = {
            "week_end": week_end,
            "headline": out["headline"],
            "sections": secs,
            "metrics": weekly_mod.build_metrics(g.DATA, week_end=week_end),
            "method": "Gemini による週次総括",
            "generated_at": g.now_jst().isoformat(timespec="seconds"),
        }
        if dry_run:
            print(json.dumps(done, ensure_ascii=False, indent=1))
        else:
            if push:
                _ensure_gh_auth()
                _sync_main()
            with open(os.path.join(g.DATA, "weekly.json"), "w", encoding="utf-8") as f:
                json.dump(done, f, ensure_ascii=False, indent=1)
            if push:
                _run([sys.executable, "tools/stamp_assets.py"])
                ts = g.now_jst().strftime("%Y-%m-%d %H:%M")
                if _stage_allowed_and_commit(f"AI分析: weekly ({ts})") and not _push_with_fallback("weekly"):
                    return 1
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
            if push:
                _ensure_gh_auth()
                _sync_main()
            if not _apply_slot_write(slot, done):
                print("❌ tools/ai_write.py が書き込めませんでした", file=sys.stderr)
                return 1
            if push:
                _run([sys.executable, "tools/stamp_assets.py"])
                ts = g.now_jst().strftime("%Y-%m-%d %H:%M")
                if _stage_allowed_and_commit(f"AI分析: {slot} ({ts})") and not _push_with_fallback(slot):
                    return 1

    body = g.message(slot, done)
    print(f"--- 通知 ---\n{title}\n{body}")
    if notify and not dry_run:
        _ensure_gh_auth()
        _send_notify_workflow(title, body)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] not in ("prepare", "publish") or argv[1] not in g.SLOT_JA:
        print(__doc__)
        return 2
    cmd, slot = argv[0], argv[1]
    flags = set(argv[2:])
    if cmd == "prepare":
        return prepare(
            slot,
            collect="--collect" in flags,
            actions="--actions" in flags,
            force_collect="--force-collect" in flags,
            any_date="--any-date" in flags,
        )
    if len(argv) < 3:
        print("ERROR: publish には JSON ファイルパスが必要です", file=sys.stderr)
        return 2
    return publish(
        slot,
        argv[2],
        push="--push" in flags,
        dry_run="--dry-run" in flags,
        notify="--notify" in flags,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
