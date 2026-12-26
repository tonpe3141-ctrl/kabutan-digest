# このリポジトリで作業するエージェントへ（Antigravity / Gemini）

日本株の市況アプリ「マーケット」。**作業の前に `CLAUDE.md` を全部読む**（設計の約束はすべてそこにあり、Gemini でも同じく守る）。
`CLAUDE.md` の「Claude Routine」は、いまは次に置き換わっている:

- 時計: `gemini/clock.gs`（Google Apps Script）
- 分析と通知: `tools/gemini_analyst.py` ＋ `.github/workflows/gemini.yml`
- 書き方の決まり: `dashboard/AI_ANALYSIS_TASK.md` の STEP 4 と STEP W（プログラムがここから読む。見出しを変えたら
  `python tests/test_gemini.py` を通す）。STEP 0〜3・5・6・8 は Claude Routine 用で、Gemini では使わない

必ず守ること:

- ユーザーへの返答は日本語で、平易に。
- 変更したら `python tests/test_parsers.py` と `python tests/test_gemini.py`（Python 3.10 以上。CI は 3.11）。
- 画面を直したら `python -m http.server 8000 --directory docs` で `http://localhost:8000/?check` を開く。
- 公開リポジトリなので、鍵・買値・株数・個人の情報を commit しない。
- 材料に無い数値を書かない。投資助言にしない。注文の条件は `dashboard/swing.py` だけが決める。
