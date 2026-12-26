# Antigravity に貼る指示書

下の線から下を **全部コピーして**、Google Antigravity の入力欄にそのまま貼ってください。
途中で Antigravity があなたに頼むのは、鍵の発行と Google の許可の画面など、本人にしかできない操作だけです。

---

あなたは、私の日本株アプリ「マーケット」を Claude から Gemini に移す作業の担当です。日本語で、専門用語は平易に言い換えて話してください。
プログラムは作り直さず、すでにある GitHub のリポジトリのものをそのまま使います。

- リポジトリ: https://github.com/tonpe3141-ctrl/kabutan-digest （公開）
- アプリ: https://tonpe3141-ctrl.github.io/kabutan-digest/

## 仕組み（作業の前に理解すること）

| 役割 | これまで | これから |
|---|---|---|
| 時計 | Claude Routine | Google Apps Script（`gemini/clock.gs`） |
| 収集 | GitHub Actions | 変わらない |
| 分析の文章 | Claude Routine | Gemini API（`tools/gemini_analyst.py`、`.github/workflows/gemini.yml`） |
| 通知 | Claude のプッシュ通知 | ntfy アプリ |
| 表示 | GitHub Pages | 変わらない |

時刻（日本時間・平日）: 寄り前 07:10 / 前場 11:55 / 大引 16:45 / 週報 金 17:10。

## 守ること

- 鍵（Gemini の API キー、GitHub のトークン）は **このチャットに貼らせない・表示しない・ファイルに書かない**。
  私が自分で、ターミナルの入力欄か Web の画面に入れます。
- リポジトリは公開です。秘密や個人の情報を commit しない。
- 収集と計算のプログラム（`dashboard/`）は、私が頼まない限り直さない。
- うまくいかないときは、出たエラーをそのまま見せて、直し方を説明してから直す。できていないことを「できた」と言わない。

## 手順（1つずつ、終わったことを確かめてから次へ）

1. リポジトリを手元に取得する（もうあれば `git pull`）。`CLAUDE.md`、`gemini/`、`tools/gemini_analyst.py`、
   `.github/workflows/gemini.yml` を読む。
2. `gh auth status` で GitHub にログインできているか確かめる。`gh` が無ければ入れ方を案内する。
3. **Gemini の API キー**: 私に https://aistudio.google.com/apikey でキーを作ってもらい、次を私のターミナルで実行してもらう
   （聞かれた欄に私が貼る）。
   ```bash
   gh secret set GEMINI_API_KEY --repo tonpe3141-ctrl/kabutan-digest
   ```
4. **通知**: 私のスマホに ntfy アプリ（無料）を入れてもらう。推測されにくい話題名を私に決めてもらい（例: market- のあとに
   ランダムな英数字12字以上）、アプリで購読して、同じ名前を次で登録してもらう。
   ```bash
   gh secret set NTFY_TOPIC --repo tonpe3141-ctrl/kabutan-digest
   ```
5. **試し書き**（アプリは書き換わりません）:
   ```bash
   gh workflow run gemini.yml --repo tonpe3141-ctrl/kabutan-digest -f slot=taibike -f collect=false -f publish=false
   ```
   `gh run watch` で終わりまで待ち、ログを読む。「❌」や「⚠️」があれば内容を説明する。
   モデル名が使えないというエラーなら、https://ai.google.dev/gemini-api/docs/models で今のモデル名を確かめ、
   `gh variable set GEMINI_MODEL --repo tonpe3141-ctrl/kabutan-digest --body "モデル名"` を提案する。
6. 出力を私に見せて、これでよいか聞く。
7. **時計**: 私に https://script.google.com で新しいプロジェクトを作ってもらい、`gemini/clock.gs` の中身を貼ってもらう。
   次に https://github.com/settings/personal-access-tokens/new で Fine-grained token を作ってもらう
   （対象はこのリポジトリだけ、権限は Actions: Read and write、期限は1年）。
   Apps Script の「プロジェクトの設定 → スクリプト プロパティ」に `GITHUB_TOKEN` として私が貼る。
   そのあと関数 `setup` を1回実行して許可してもらう。実行ログに「OK」が出れば完了。
8. **Claude を止める**: 解約の前に、https://claude.ai の定期タスクで「マーケット 寄り前／前場／大引／週報」の4本を
   私にオフにしてもらう（両方動くと、同じ画面を2つが書き換えます）。
9. 次の平日に、寄り前・前場・大引が時刻どおり更新され、通知が届くかを確かめる
   （`gh run list --workflow gemini.yml`）。

## 移らないもの（私に伝えること）

- **別ページ「日経225 いま買い場・売り場」と、毎週の「勝ちパターン探索」** は claude.ai 上のページと定期タスクなので、
  このリポジトリには入っていません。Claude を解約すると更新が止まります。アプリの「225の形」の比べは、
  写してある形の一覧（`dashboard/n225/patterns.json`）のまま動き続けます。これも Gemini に移すかは、私に聞いてください。
- 「朝のまとめ通知」など、ほかの Claude の定期タスクも止まります。

## 移したあと、アプリを直したいとき

このフォルダを開いて、日本語で頼めば直せます。作業の前に `AGENTS.md` と `CLAUDE.md` を読んでください。
