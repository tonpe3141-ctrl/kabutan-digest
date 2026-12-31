"""パーサとスロット判定の回帰テスト（ネットワーク不要）。

  python tests/test_parsers.py

HTML は Actions 上で実測した構造をそのまま写したもの。
取得元のページ構造が変わったときは、まず tools/probe.py で実物を見てから
ここの期待値を更新する。
"""
import os
import sys

from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard.sources.cnbc import _num, _quote            # noqa: E402
from dashboard.sources.tdnet import (  # noqa: E402
    _classify, _is_fund, _normalize_code,
)
from dashboard.sources.news import _parse_article          # noqa: E402
from dashboard.sources.yahoojp import _parse_row           # noqa: E402

failures: list[str] = []


def check(label, got, want):
    if got == want:
        print(f"  ✅ {label}")
    else:
        print(f"  ❌ {label}\n       得: {got}\n       期: {want}")
        failures.append(label)


# ==================== Yahoo!ファイナンス ランキング ====================
RANKING_HTML = """<table>
<tr><th>順位</th><th>名称・コード・市場</th><th>取引値</th><th>前日比</th><th>出来高</th></tr>
<tr><td>1</td>
 <td><a>(株)ランド</a><span>8918</span><span>東証STD</span><span>掲示板</span></td>
 <td><span>11</span><span>09/04</span></td>
 <td><span>0</span><span>0.00</span><span>%</span></td>
 <td><span>371,104,600</span><span>株</span></td></tr>
<tr><td>2</td>
 <td><a>ブレインズテクノロジー(株)</a><span>4075</span><span>東証GRT</span><span>掲示板</span></td>
 <td><span>1,394</span><span>09/04</span></td>
 <td><span>-386</span><span>-21.69</span><span>%</span></td>
 <td><span>977,400</span><span>株</span></td></tr>
<tr><td>3</td>
 <td><a>(株)エブリー</a><span>607A</span><span>東証GRT</span><span>掲示板</span></td>
 <td><span>317</span><span>09/04</span></td>
 <td><span>+80</span><span>+33.76</span><span>%</span></td>
 <td><span>14,561,700</span><span>株</span></td></tr>
</table>"""


def test_ranking():
    print("Yahoo!ファイナンス ランキング")
    soup = BeautifulSoup(RANKING_HTML, "html.parser")
    rows = []
    for tr in soup.find_all("tr"):
        cells = tr.find_all(["th", "td"])
        if len(cells) < 3:
            continue
        r = _parse_row(cells, len(rows) + 1)
        if r:
            rows.append(r)

    check("ヘッダ行を除いて3行", len(rows), 3)
    # 順位を株価と、社名の「(株)」を出来高と取り違えないこと
    check("社名に(株)を含む行", (rows[0]["code"], rows[0]["name"], rows[0]["price"],
                          rows[0]["metric"]),
          ("8918", "(株)ランド", 11.0, 371104600.0))
    check("マイナスの符号", (rows[1]["change"], rows[1]["change_pct"]), (-386.0, -21.69))
    check("英字を含む新形式コード", (rows[2]["code"], rows[2]["change_pct"]), ("607A", 33.76))
    check("市場区分", [r["market"] for r in rows], ["東証STD", "東証GRT", "東証GRT"])


# ==================== CNBC ====================
def test_cnbc():
    print("\nCNBC クォート")
    check("カンマ付き", _num("7,718.60"), 7718.60)
    check("パーセント", _num("-0.38%"), -0.38)
    check("UNCH は欠損", _num("UNCH"), None)

    # 市場が閉じていると change が UNCH になるので前日終値から補う
    closed = _quote({"symbol": ".N225", "last": "65,020.94", "change": "UNCH",
                     "change_pct": "UNCH", "previous_day_closing": "64,800.00"})
    check("UNCH を前日終値から補完", (round(closed["change"], 2), round(closed["change_pct"], 3)),
          (220.94, 0.341))
    after = _quote({"symbol": "9502.T", "last": "2,835.50", "open": "2,839.00", "high": "2,868.00", "low": "2,813.50",
                    "volume": "4,479,100", "previous_day_closing": "2,839.00", "last_time": "2026-09-28T15:30:00.000+0900"})
    check("引け後のクォート: 出来高と最後の約定の時刻（当日の日足の代わりに使う）",
          (after["volume"], after["last_time"], after["asof"]), (4479100.0, "2026-09-28T15:30:00.000+0900", "2026-09-28"))

    # CNBC の change_pct は基準がずれることがあるので必ず再計算する
    odd = _quote({"symbol": "US2Y", "last": "4.374%", "change": "+0.04",
                  "change_pct": "-0.0781%", "previous_day_closing": "4.334%"})
    check("矛盾した change_pct を再計算", round(odd["change_pct"], 3), 0.923)


# ==================== TDnet ====================
def test_tdnet():
    print("\nTDnet 適時開示")
    check("5桁コードを4桁に", _normalize_code("72030"), "7203")
    check("英字入りコード", _normalize_code("607A0"), "607A")
    check("業績予想の修正",
          _classify("2027年１月期第２四半期および通期連結業績予想の修正に関するお知らせ"),
          "業績予想の修正")
    check("決算短信", _classify("2026年10月期 第3四半期決算短信〔日本基準〕（連結）"), "決算短信")
    check("自己株式取得", _classify("自己株式の取得に関するお知らせ"), "自己株式取得")
    check("対象外は None", _classify("代表取締役の異動に関するお知らせ"), None)

    # ETF は名称にも表題にも ETF の語が無いことがある（Global X など）ので
    # ブランド名の先頭一致と、期間を日付範囲で書く決算短信の形式でも判定する
    period = "2026年7月期（2026年1月25日～2026年7月24日）決算短信"
    check("Global X（名称に ETF の語なし）", _is_fund("ＧＸウラニウム", period), True)
    check("期間が日付範囲の決算短信", _is_fund("なんとかファンド", period), True)
    check("iFree の分配金", _is_fund("ｉＦＦリート", "iFreeETFの収益分配金分配のお知らせ"), True)
    check("NEXT FUNDS", _is_fund("ＮＦ・日経225", "決算短信"), True)
    check("事業会社の決算短信は残す",
          _is_fund("萩原工業", "2026年10月期 第3四半期決算短信〔日本基準〕（連結）"), False)
    check("事業会社の業績修正は残す",
          _is_fund("旭コンクリ", "2027年3月期第２四半期（中間期）及び通期業績予想の修正に関するお知らせ"),
          False)
    check("紛らわしい社名は落とさない",
          _is_fund("シンプレクスＨＤ", "2026年3月期 第2四半期決算短信〔日本基準〕（連結）"), False)


# ==================== スロットの補正 ====================
def test_slot():
    from datetime import datetime, timedelta, timezone

    from dashboard.build import adjust_slot, resolve_slot

    JST = timezone(timedelta(hours=9))
    at = lambda h, m: datetime(2026, 9, 7, h, m, tzinfo=JST)   # noqa: E731

    print("\nスロットの補正")
    check("定刻の前場はそのまま", adjust_slot("zenba", at(12, 5)), "zenba")
    check("12:40 の追い取りもそのまま", adjust_slot("zenba", at(12, 40)), "zenba")
    check("14:59 まではまだ前場", adjust_slot("zenba", at(14, 59)), "zenba")
    # GitHub の cron が数時間遅れた場合。大引けの値を前場タブに入れない
    check("15:00 以降の前場は大引に倒す", adjust_slot("zenba", at(17, 36)), "taibike")
    check("寄り前は遅れても寄り前", adjust_slot("preopen", at(10, 30)), "preopen")
    check("大引はそのまま", adjust_slot("taibike", at(18, 5)), "taibike")

    from datetime import date

    from dashboard.build import insurance_target
    # 前の日の保険が深夜に発火した場合。今日の大引として保存しない（2026-09-30 00:41 の実測）
    check("深夜の大引の保険は前の日の大引", insurance_target("taibike", at(0, 41)), ("taibike", date(2026, 9, 6)))
    check("深夜の前場の保険も前の日の大引", insurance_target("zenba", at(2, 10)), ("taibike", date(2026, 9, 6)))
    check("夕方の大引の保険は今日", insurance_target("taibike", at(18, 5)), ("taibike", date(2026, 9, 7)))
    check("遅れた前場の保険は今日の大引", insurance_target("zenba", at(17, 59)), ("taibike", date(2026, 9, 7)))
    check("寄り前の保険は今日", insurance_target("preopen", at(7, 35)), ("preopen", date(2026, 9, 7)))

    check("auto 07:05", resolve_slot(at(7, 5)), "preopen")
    check("auto 12:05", resolve_slot(at(12, 5)), "zenba")
    check("auto 17:35", resolve_slot(at(17, 35)), "taibike")


# ==================== 相場振り返り記事（Yahoo AIマーケット） ====================
ARTICLE_HTML = """<html><body>
<article>
<div>マーケットAIトピックス</div>
<div>市場心理</div>
<h1>日経平均+2.21%でAI関連主導の戻り</h1>
<span>9/7 11:55更新</span>
<div>影響銘柄</div>
<span>アドテスト</span><span>レーザテク</span><span>東エレク</span>
<p>東京市場は指数高とAIテーマが相場を牽引。</p>
<p>日経平均は+2.21%（66,460.11円）と大幅高で、TOPIX（+0.62%）を上回る伸び。</p>
</article>
</body></html>"""


def test_rerun_carry_over():
    from dashboard.build import carry_over

    print("\n[同じ区分の取り直しで情報を減らさない]")
    before = {"sectors33": {"rows": [{"sector": "銀行業", "change_pct": 1.2}] * 33},
              "tables": {"value": {"rows": [{"code": "7203"}]}, "gainer": {"rows": [{"code": "1111"}]}},
              "kabutan": {"articles": [{"headline": "本日の【業種】騰落ランキング ＝ 大引け"}, {"headline": "A"}]}}
    now = {"sectors33": None, "tables": {"value": {"rows": [{"code": "9984"}]}, "gainer": {"rows": []}},
           "kabutan": {"articles": [{"headline": "A"}, {"headline": "B"}]}}
    kept = carry_over(now, before)
    check("東証33業種が消えたら前回を使う", len(now["sectors33"]["rows"]), 33)
    check("今回取れた表は上書きしない", now["tables"]["value"]["rows"][0]["code"], "9984")
    check("今回空だった表は前回を使う", now["tables"]["gainer"]["rows"][0]["code"], "1111")
    check("記事は前回にあって今回落ちたものを足す", [a["headline"] for a in now["kabutan"]["articles"]],
          ["A", "B", "本日の【業種】騰落ランキング ＝ 大引け"])
    check("引き継いだ区画を返す", kept, ["sectors33", "tables.gainer", "kabutan.articles+1"])
    check("前回が無ければ何もしない", carry_over({"sectors33": None}, None), [])
    now = {"press": {"headlines": [{"title": "新しい", "published": "2026-09-25T23:00+09:00"}], "official": [], "articles": []}}
    before = {"press": {"headlines": [{"title": "新しい", "published": "2026-09-25T23:00+09:00"},
                                      {"title": "窓から落ちた", "published": "2026-09-25T08:00+09:00"}],
                        "official": [{"title": "総裁会見", "published": "2026-09-25T15:30+09:00"}],
                        "articles": [{"headline": "〔東京株式〕続伸"}]}}
    kept = carry_over(now, before)
    check("報道・公的機関も取れなかった分を前回から引き継ぐ（重複させない）",
          ([h["title"] for h in now["press"]["headlines"]], len(now["press"]["official"]), len(now["press"]["articles"])),
          (["新しい", "窓から落ちた"], 1, 1))

    # 寄り前の市況タブの先頭に出す、前営業日の大引の振り返り
    from dashboard.build import prev_review
    rv = {"headline": "急落の翌日", "sections": [{"title": "流れ", "body": "…"}]}
    prev = {"date": "2026-10-16", "slots": {"taibike": {"data": {"ai_review": rv}}}}
    check("寄り前: 前営業日の大引の振り返りに日付を付ける", prev_review(prev, date(2026, 10, 19), {}),
          dict(rv, date="2026-10-16"))
    check("寄り前: 前営業日に振り返りが無ければ出さない", prev_review({"date": "2026-10-16", "slots": {}}, date(2026, 10, 19), {}), None)
    check("寄り前の取り直し: 前回の分を引き継ぐ",
          prev_review({"date": "2026-10-19", "slots": {}}, date(2026, 10, 19), {"prev_review": {"date": "2026-10-16"}}),
          {"date": "2026-10-16"})

    # 大引の保険: その日の大引が既にあっても、注文が前の営業日の引けのまま（当日の日足が未着だった）なら取り直す
    from dashboard import build as build_mod, commentary, store
    from dashboard.thermo_run import next_weekday
    tb = {"indices": {"nikkei": {"stale": False}}, "thermo": {"swing": {"asof": "2026-09-25"}}}
    orig = store.load_latest
    try:
        store.load_latest = lambda: {"date": "2026-09-28", "slots": {"taibike": {"data": tb}, "zenba": {"data": {}}}}
        check("大引の注文が前の営業日の引けのままなら、保険の実行で取り直す", build_mod.already_done("taibike", date(2026, 9, 28)), False)
        tb["thermo"]["swing"]["asof"] = "2026-09-28"
        check("当日の引けの注文が出ていれば、保険の実行は見送る", build_mod.already_done("taibike", date(2026, 9, 28)), True)
        tb["thermo"]["swing"]["asof"] = "2026-09-18"
        tb["indices"]["nikkei"]["stale"] = True
        check("休場日は取り直しても変わらないので見送る", build_mod.already_done("taibike", date(2026, 9, 28)), True)
        check("前場・寄り前は、その日の区分があれば見送る（従来どおり）",
              (build_mod.already_done("zenba", date(2026, 9, 28)), build_mod.already_done("preopen", date(2026, 9, 28))),
              (True, False))
    finally:
        store.load_latest = orig
    check("注文が有効な日は次の平日（金曜の引け → 月曜）", (next_weekday("2026-09-25"), next_weekday("2026-09-28")),
          ("2026-09-28", "2026-09-29"))
    th = {"temp": 50, "zone": "中立", "n": 8, "tailwind": 3, "headwind": 2, "guide": "中立の帯",
          "swing": {"asof": "2026-09-25", "orders": [{"code": "9502", "name": "中部電"}],
                    "verify": {"all": {"n": 10, "win": 80}, "account": {"cagr": 30.0, "dd": -10.0, "slot": 10.0}}}}
    stale_body = commentary.thermo_section(th, "taibike", "2026-09-28")["body"]
    fresh_body = commentary.thermo_section(th, "preopen", "2026-09-28")["body"]
    check("大引で注文が前の営業日の引けのままなら、注文として書かず「日足がそろい次第」と書く",
          ("日足がそろい次第" in stale_body, "中部電" in stale_body, "中部電" in fresh_body), (True, False, True))
    check("見立てに口座の伸び（資金の10%ずつ）も添える", "資金の10%ずつ本番どおりに置いた口座は年率 +30.0%" in fresh_body, True)


def test_news():
    print("\nYahoo AIマーケット記事")
    art = _parse_article(ARTICLE_HTML, "https://finance.yahoo.co.jp/news/ai-market/detail/2956")
    check("先頭のボイラープレートを除去", art is not None and "マーケットAIトピックス" not in art["body"],
          True)
    check("category", art["category"], "市場心理")
    check("headline", art["headline"], "日経平均+2.21%でAI関連主導の戻り")
    check("timestamp", art["timestamp"], "9/7 11:55更新")
    check("本文に影響銘柄と数値が両方入る",
          ("影響銘柄" in art["body"] and "66,460.11円" in art["body"]), True)


# ==================== 株探ニュース（配信先経由） ====================
from datetime import date, datetime, timedelta, timezone  # noqa: E402

from dashboard.sources.kabutan_news import (  # noqa: E402
    parse_sector_ranking, parse_yahoo_article, select_headlines,
)
from dashboard import ledger as ledger_mod, themes as themes_mod, trend  # noqa: E402

# Actions 上で実測した Yahoo!ファイナンス記事ページの <article> 構造を写したもの
KABUTAN_ARTICLE_HTML = """<html><body><article>
<h1>本日の【増資・売り出し】銘柄　(17日大引け後 発表分)</h1>
<time>18:40</time><span>配信</span>
<div>現在値</div>
<dl><dt>ＮＡＮＯＨＤ</dt><dd>99</dd><dd>+3</dd></dl>
<p>Cyntecを割当先とする313万9700株の第三者割当増資を実施する。発行価格は99円。</p>
<p>[2026年9月17日]</p>
<p>株探ニュース（minkabu PRESS）</p>
<p>株探ニュース</p>
<div>関連ニュース</div><a>ＮＡＮＯＨＤの【トレンドシグナル】はこちらから</a>
<p>最終更新: 9/17(木) 18:40</p>
</article></body></html>"""

SECTOR_BODY = (
    "・15時35分現在の東証プライム市場における業種別の騰落率ランキング\n"
    "●東証33業種　　　　　　　　値上がり：　28 業種　　値下がり：　 5 業種\n"
    "東証プライム：1548銘柄　　値上がり：1285 銘柄　　値下がり： 233 銘柄　　変わらず他：　30 銘柄\n"
    "東証33業種　　　 前日比率　 【株価】上昇率／下落率　上位3銘柄\n"
    "海運業　　　　　 　 +3.09 　商船三井<9104>、川崎汽<9107>、郵船<9101>"
    "その他製品　　　 　 +2.88 　任天堂<7974>、タカラトミー<7867>、ミズノ<8022>"
    "医薬品　　　　　 　 +2.61 　ネクセラ<4565>、住友ファーマ<4506>、東和薬品<4553>"
    "鉄鋼　　　　　　 　 +2.26 　菱製鋼<5632>、合同鉄<5410>、日本製鉄<5401>"
    "保険業　　　　　 　 +2.12 　東京海上<8766>、アニコムＨＤ<8715>、ＳＯＭＰＯ<8630>"
    "銀行業　　　　　 　 +1.90 　ちゅうぎん<5832>、めぶきＦＧ<7167>、ひろぎん<7337>"
    "電気・ガス業　　 　 +1.75 　北海電<9509>、東電ＨＤ<9501>、九州電<9508>"
    "建設業　　　　　 　 +1.60 　誠建設<8995>、大末建<1814>、東急建<1720>"
    "小売業　　　　　 　 +1.55 　ＧＥＮＤＡ<9166>、ヨネックス<7906>、しまむら<8227>"
    "食料品　　　　　 　 +1.40 　神戸物産<3038>、明治ＨＤ<2269>、味の素<2802>"
    "陸運業　　　　　 　 +1.30 　東急<9005>、京成<9009>、ＪＲ東日本<9020>"
    "不動産業　　　　 　 +1.25 　霞ヶ関Ｃ<3498>、レオパレス<8848>、三井不<8801>"
    "化学　　　　　　 　 +1.10 　三菱ケミＧ<4188>、レゾナック<4004>、信越化<4063>"
    "機械　　　　　　 　 +1.00 　クボテック<7709>、芝浦機<6104>、ダイキン<6367>"
    "情報・通信業　　 　 +0.95 　ＮＴＴ<9432>、ＫＤＤＩ<9433>、ＳＢ<9434>"
    "サービス業　　　 　 +0.90 　ベイカレント<6532>、リクルート<6098>、ＳＭＳ<2175>"
    "卸売業　　　　　 　 +0.85 　三菱商<8058>、三井物<8031>、伊藤忠<8001>"
    "輸送用機器　　　 　 +0.60 　トヨタ<7203>、ホンダ<7267>、三菱自<7211>"
    "精密機器　　　　 　 +0.50 　ＨＯＹＡ<7741>、テルモ<4543>、オリンパス<7733>"
    "その他金融業　　 　 +0.40 　オリックス<8591>、三菱ＨＣ<8593>、ＪＰＸ<8697>"
    "証券、商品先物取引業 　 -0.30 　野村<8604>、大和<8601>、ＳＢＩ<8473>"
    "電気機器　　　　 　 -0.55 　太陽誘電<6976>、イビデン<4062>、ＴＤＫ<6762>"
    "非鉄金属　　　　 　 -1.94 　三井金属<5706>、ＪＸ金属<5016>、住友鉱<5713>"
    "鉱業　　　　　　 　 -2.10 　ＩＮＰＥＸ<1605>、石油資源<1662>、三井松島<1518>"
)


def test_kabutan():
    print("\n株探ニュース（配信先経由）")
    art = parse_yahoo_article(KABUTAN_ARTICLE_HTML, "https://finance.yahoo.co.jp/news/detail/x")
    check("見出し", art["headline"], "本日の【増資・売り出し】銘柄　(17日大引け後 発表分)")
    check("時刻", art["timestamp"], "18:40")
    check("本文は株価引用ブロックを飛ばして始まる", art["body"].startswith("Cyntec"), True)
    check("末尾の定型（日付・配信元）を落とす", ("株探ニュース" in art["body"] or "[2026年" in art["body"]), False)

    sec = parse_sector_ranking(SECTOR_BODY)
    check("33業種を全部読める（サンプルは24業種）", sec is not None and len(sec["rows"]), 24)
    check("上昇トップ", sec["rows"][0]["sector"], "海運業")
    check("上昇トップの率", sec["rows"][0]["change_pct"], 3.09)
    check("上位銘柄", sec["rows"][0]["leaders"][0], {"name": "商船三井", "code": "9104"})
    check("下落トップ", sec["rows"][-1]["sector"], "鉱業")
    check("証券の表記ゆれを正規化", any(r["sector"] == "証券・商品先物取引業" for r in sec["rows"]), True)
    check("値上がり/値下がり業種数", (sec.get("up"), sec.get("down")), (28, 5))
    check("プライム全体の上昇/下落", sec.get("prime"), {"total": 1548, "up": 1285, "down": 233})

    jst = timezone(timedelta(hours=9))
    now = datetime(2026, 9, 17, 16, 45, tzinfo=jst)
    heads = [
        {"title": "話題株ピックアップ【夕刊】（1）：ＧＥＮＤＡ、任天堂、三菱重", "published": "2026-09-17T15:43+09:00"},
        {"title": "話題株ピックアップ【昼刊】：ＧＥＮＤＡ、ヨネックス、みずほＦＧ", "published": "2026-09-17T11:37+09:00"},
        {"title": "【↑】日経平均 大引け｜ 続伸、半導体失速もバリュー株が買われる (9月17日)", "published": "2026-09-17T16:33+09:00"},
        {"title": "話題株ピックアップ【夕刊】（1）：古い", "published": "2026-09-10T15:43+09:00"},
        {"title": "関係ない記事", "published": "2026-09-17T12:00+09:00"},
    ]
    picked = select_headlines(heads, "taibike", now=now)
    check("大引: 夕刊が先頭、古いものと無関係は落ちる",
          [h["title"].startswith("話題株ピックアップ【夕刊】") or h["title"].startswith("【↑】日経平均") for h in picked]
          + [len(picked)], [True, True, 2])
    picked = select_headlines(heads, "zenba", now=now)
    check("前場: 昼刊が先頭", picked[0]["title"].startswith("話題株ピックアップ【昼刊】"), True)


# ==================== ランキングの別レイアウト ====================
YTD_HTML = """<table><tr><th>順位</th><th>名称</th><th>取引値</th><th>前営業日までの年初来高値</th><th>高値</th></tr>
<tr><td>1</td><td><a>金下建設(株)</a><span>1897</span><span>東証STD</span><span>掲示板</span></td>
<td><span>3,700</span><span>15:30</span></td><td><span>3,575</span><span>2026/08/07</span></td><td><span>3,700</span></td></tr>
<tr><td>2</td><td><a>(NEXT FUNDS)情報通信</a><span>1626</span><span>東証ETF</span><span>掲示板</span></td>
<td><span>50,200</span><span>15:30</span></td><td><span>49,520</span><span>2026/09/15</span></td><td><span>50,200</span></td></tr>
</table>"""
VOL_HTML = """<table><tr><th>順位</th><th>名称</th><th>取引値</th><th>出来高</th><th>前日出来高</th><th>出来高増加率</th></tr>
<tr><td>1</td><td><a>(株)テスト</a><span>7777</span><span>東証PRM</span><span>掲示板</span></td>
<td><span>1,234</span><span>15:30</span></td><td><span>120,049</span><span>株</span></td><td><span>147</span><span>株</span></td><td><span>816.660</span><span>倍</span></td></tr>
</table>"""


def test_ranking_layouts():
    print("\nランキングの別レイアウト")
    rows = [tr.find_all(["th", "td"]) for tr in BeautifulSoup(YTD_HTML, "html.parser").find_all("tr")]
    r = _parse_row(rows[1], 1, "ytd_high")
    check("年初来高値: 取引値", r["price"], 3700.0)
    check("年初来高値: 前営業日までの高値を metric に", r["metric"], 3575.0)
    check("年初来高値: 上抜け幅を change_pct に", r["change_pct"], 3.5)
    r2 = _parse_row(rows[2], 2, "ytd_high")
    check("ETF は market で識別できる", r2["market"], "東証ETF")
    rows = [tr.find_all(["th", "td"]) for tr in BeautifulSoup(VOL_HTML, "html.parser").find_all("tr")]
    r = _parse_row(rows[1], 1, "vol_surge")
    check("出来高急増: 倍率", r["metric"], 816.66)
    check("出来高急増: 出来高と前日出来高", (r["volume"], r["prev_volume"]), (120049.0, 147.0))


# ==================== テーマ・台帳・時間軸（合成データ） ====================
THEMES = {"themes": ["電線", "半導体"], "stocks": {
    "5803": {"name": "フジクラ", "themes": ["電線"]},
    "5802": {"name": "住友電気工業", "themes": ["電線"]},
    "8035": {"name": "東京エレクトロン", "themes": ["半導体"]},
}}


def _payload():
    return {
        "tables": {
            "value": {"rows": [
                {"rank": 1, "code": "5803", "name": "フジクラ(株)", "price": 8120.0, "change_pct": 4.0},
                {"rank": 2, "code": "5802", "name": "住友電気工業(株)", "price": 3000.0, "change_pct": 2.0},
                {"rank": 3, "code": "8035", "name": "東京エレクトロン(株)", "price": 30000.0, "change_pct": -1.0},
                {"rank": 4, "code": "9999", "name": "(株)未知", "price": 500.0, "change_pct": 9.0},
            ]},
            "gainer": {"rows": [
                {"rank": 1, "code": "9999", "name": "(株)未知", "price": 500.0, "change_pct": 9.0},
                {"rank": 2, "code": "5803", "name": "フジクラ(株)", "price": 8120.0, "change_pct": 4.0},
            ]},
            "kessan_after": {"rows": [
                {"code": "2788", "name": "アップル", "title": "通期業績予想の修正（増配）に関するお知らせ",
                 "time": "15:30", "category": "業績予想の修正"},
            ]},
        },
        "streaks": [{"code": "5803", "name": "フジクラ(株)", "days": 4, "change_pct": 4.0}],
        "ranking_delta": {"new": [{"code": "9999", "name": "(株)未知", "rank": 4, "change_pct": 9.0}], "rank_up": []},
    }


def test_themes_ledger_trend():
    print("\nテーマ・台帳・時間軸")
    flow = themes_mod.theme_flow(_payload()["tables"], THEMES, prev_top=[{"theme": "半導体"}])
    check("テーマ上位の先頭は電線（2銘柄）", (flow["top"][0]["theme"], flow["top"][0]["count"]), ("電線", 2))
    check("電線の平均騰落", flow["top"][0]["avg_pct"], 3.0)
    check("電線は昨日の上位に無かった（初動）", flow["top"][0]["was_top"], False)
    check("履歴が無い日は初動と言わない", themes_mod.theme_flow(_payload()["tables"], THEMES, None)["top"][0]["was_top"], True)
    check("辞書に無い銘柄を unknown_codes に残す", [u["code"] for u in flow["unknown_codes"]], ["9999"])
    streaks = themes_mod.theme_streaks(flow["top"], [[{"theme": "電線"}], [{"theme": "電線"}], [{"theme": "半導体"}]])
    check("電線は3日連続（今日含む）", streaks[0], {"theme": "電線", "days": 3})

    hist = [
        {"date": "2026-09-16", "taibike": {"value_rows": [{"code": "2788", "name": "アップル", "change_pct": 3.0}],
                                          "after_hours": [], "sectors": [{"sector": "電気機器", "avg_pct": 1.0}]}},
        {"date": "2026-09-15", "taibike": {"value_rows": [], "sectors": [{"sector": "電気機器", "avg_pct": -0.5}],
                                          "after_hours": [{"code": "2788", "name": "アップル",
                                                           "title": "業績予想の上方修正", "category": "業績予想の修正"}]}},
    ]
    sig = ledger_mod.detect_signals(_payload(), hist, THEMES, flow)
    by = {c["code"]: c for c in sig}
    check("資金流入の継続 + 上昇率×売買代金 + テーマ初動 が重なる",
          sorted(by["5803"]["signals"]), sorted(["資金流入の継続", "上昇率×売買代金", "テーマ初動"]))
    check("上方修正 + 修正後に資金流入", sorted(by["2788"]["signals"]), sorted(["上方修正・増配", "修正後に資金流入"]))
    check("新規流入 + 上昇率×売買代金", sorted(by["9999"]["signals"]), sorted(["新規の資金流入", "上昇率×売買代金"]))

    led = ledger_mod.update(date(2026, 9, 17), _payload(), hist, THEMES, flow, lambda codes: {}, 64000.0,
                            ledger={"entries": [], "stats": {}})
    codes = {e["code"] for e in led["entries"]}
    check("スコア2以上の候補が台帳に載る", {"5803", "2788", "9999"} <= codes, True)
    e = next(x for x in led["entries"] if x["code"] == "5803")
    check("フラグ時点の株価と日経を記録", (e["price_at_flag"], e["nikkei_at_flag"]), (8120.0, 64000.0))
    # 翌営業日以降の追跡: 5営業日後に d1/d5 が埋まり、20日で閉じる
    hist2 = [{"date": f"2026-09-{d:02d}", "taibike": {"value_rows": []}} for d in (24, 23, 22, 21, 18, 17, 16, 15)]
    led2 = ledger_mod.update(date(2026, 9, 25), {"tables": {}, "streaks": [], "ranking_delta": {}}, hist2, THEMES,
                             None, lambda codes: {"5803": 8932.0}, 65280.0, ledger=led)
    e = next(x for x in led2["entries"] if x["code"] == "5803")
    check("6営業日後: d1 と d5 が埋まる（+10%）", (e["track"]["d1"], e["track"]["d5"]), (10.0, 10.0))
    check("日経比の超過リターン", e["track"]["excess"], 8.0)
    check("成績: シグナル別の d5 中央値", led2["stats"]["by_signal"][0]["d5_median"], 10.0)

    tr = trend.sector_trend([{"sector": "電気機器", "avg_pct": 2.0}], hist)
    check("業種の5日累積（当日+履歴2日）", tr["rows"][0]["d5"], 2.5)
    check("反発の読み（当日プラス・20日マイナス→なし、20日プラス）", tr["rows"][0]["label"], "続伸（トレンド）")

    # 指数の時間軸: 履歴は新しい順。日経と TOPIX を別々に積む
    ihist = [
        {"date": "2026-09-17", "taibike": {"indices": {"nikkei": {"close": 64000.0}, "topix": {"close": 4000.0}}}},
        {"date": "2026-09-16", "zenba": {"indices": {"nikkei": {"close": 63000.0}, "topix": {"close": 3900.0}}}},
        {"date": "2026-09-15", "taibike": {"indices": {"nikkei": {"close": 62000.0}, "topix": {"close": 3800.0}}}},
    ]
    itr = trend.index_trend(ihist, 65000.0, {"nikkei": {"close": 65000.0}, "topix": {"close": 4100.0}})
    check("系列は古い順（当日を末尾に足す）", itr["series"], [62000.0, 63000.0, 64000.0, 65000.0])
    check("トップレベルは従来どおり日経", itr["d5"], None)
    check("日経と TOPIX が並ぶ", [r["key"] for r in itr["indices"]], ["nikkei", "topix"])
    check("TOPIX の系列も当日まで", itr["indices"][1]["series"], [3800.0, 3900.0, 4000.0, 4100.0])


# ==================== 相場温度計（逆張りガード） ====================
def _bdays(n, start="2026-01-05"):
    from datetime import date, timedelta
    d, out = date.fromisoformat(start), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _path(dates, start, end, wiggle=0.0):
    """start から end へ等比で動く系列。wiggle は交互の揺れ（RSI を 100 に張り付かせない）。"""
    n = len(dates)
    out = []
    for i, d in enumerate(dates):
        v = start * (end / start) ** (i / (n - 1))
        out.append((d, round(v * (1 + (wiggle if i % 2 else -wiggle)), 4)))
    return out


def _macro(hot: bool):
    ds = _bdays(160)
    up = hot
    return {
        "nikkei": _path(ds, 50000, 65000 if up else 38000, 0.002),
        "nkvi": [(d, 16.0 if up else 40.0) for d in ds],
        "vix": [(d, 12.0 if up else 33.0) for d in ds],
        "spx": _path(ds, 6000, 7500 if up else 4800),
        "sox": _path(ds, 8000, 12000 if up else 5200),
        "usdjpy": _path(ds, 140, 160 if up else 125),
        "us10y": _path(ds, 5.5 if up else 3.5, 3.5 if up else 5.5),
        "jp10y": _path(ds, 2.5 if up else 1.0, 1.0 if up else 2.5),
        "wti": _path(ds, 110, 60) if up else _path(ds, 60, 110),
    }


def test_thermo():
    from dashboard import thermo as T
    from dashboard import bars as B

    print("\n[相場温度計]")
    check("帯: 高いほど+（順向き）", T.band(80, (25, 35, 65, 75))["score"], 2)
    check("帯: 低いほど+（逆向き、VIX 12）", T.band(12, (13, 16, 22, 30), -1)["score"], 2)
    check("帯: 中立", T.band(50, (25, 35, 65, 75))["score"], 0)
    check("RSI: 一方的な上昇は100", T.rsi([float(i) for i in range(1, 40)]), 100.0)
    check("RSI: 交互の上下は50付近", 45 <= T.rsi([100 + (1 if i % 2 else -1) for i in range(60)]) <= 55, True)

    for hot in (True, False):
        m = _macro(hot)
        ds = [d for d, _ in m["nikkei"]]
        extras = {
            "eps": [(d, 3000 * (1.0015 if hot else 0.9985) ** i) for i, d in enumerate(ds[-30:])],
            "revisions": [(d, 3 if hot else 0, 0 if hot else 3) for d in ds[-20:]],
            "news": [(d, 20 if hot else 1, 1 if hot else 20) for d in ds[-3:]],
            "breadth": [(d, 160 if hot else 50, 60 if hot else 170) for d in ds[-25:]],
        }
        mt = T.market_thermo(m, extras=extras)
        name = "全部追い風" if hot else "全部向かい風"
        check(f"{name}: 8軸すべて採点", mt["n"], 8)
        check(f"{name}: 一致度", mt["consensus"], "全面追い風" if hot else "全面向かい風")
        check(f"{name}: 帯", mt["zone"], "過熱" if hot else "総悲観")

    # 材料が欠けた軸は温度から外し、5軸未満なら温度を出さない
    thin = {k: v for k, v in _macro(True).items() if k in ("nikkei", "wti")}
    mt = T.market_thermo(thin)
    check("5軸未満は温度なし", (mt["temp"], mt["zone"]), (None, "材料不足"))

    # 先読みしない: 海外系列は判定日の当日を使わない
    m = {"nikkei": [("2026-01-05", 100.0), ("2026-01-06", 101.0)],
         "wti": [("2026-01-05", 60.0), ("2026-01-06", 999.0)]}
    check("upto strict は当日を除く", T.upto(m["wti"], "2026-01-06", strict=True), [60.0])
    check("upto は当日を含む", T.upto(m["wti"], "2026-01-06"), [60.0, 999.0])

    # バックテスト: 温度帯ごとの日数の合計 = 全日数
    import math
    ds = _bdays(260)
    base = _macro(True)
    long = {}
    for k, s in base.items():
        vals = [v for _, v in s]
        long[k] = [(d, vals[i % len(vals)] * (1 + 0.05 * math.sin(i / 11))) for i, d in enumerate(ds)]
    bt = T.backtest(long, horizons=(20, 60), warmup=80)
    check("バックテスト: 帯の日数の合計が全日数", sum(z["days"] for z in bt["zones"]), bt["all"]["days"])
    check("バックテスト: 60日後が無い末尾は数えない", bt["all"]["n60"] <= bt["all"]["days"] - 60, True)

    # 開示の方向
    check("方向: 上方修正", T.disclosure_dir({"category": "業績予想の修正", "title": "通期業績予想の上方修正に関するお知らせ"}), "up")
    check("方向: 表題に無い", T.disclosure_dir({"category": "業績予想の修正", "title": "業績予想の修正に関するお知らせ"}), None)
    check("方向: 両方書いてある", T.disclosure_dir({"category": "業績予想の修正", "title": "上方修正及び下方修正"}), None)
    check("方向: 増配", T.disclosure_dir({"category": "配当予想の修正", "title": "配当予想の修正（増配）"}), "up")
    ev = T.material_events([{"code": "1111", "name": "A", "category": "業績予想の修正", "title": "上方修正", "time": "15:30"},
                            {"code": "2222", "name": "B", "category": "業績予想の修正", "title": "下方修正", "time": "13:00"}],
                           "2026-09-10")
    check("引け後かどうか", [e["after"] for e in ev], [True, False])

    # 出尽くし: 引け後の上方修正の翌日から下げた／場中の下方修正の前日比で下げ止まった
    prices = {("1111", "2026-09-10", False): 1000, ("1111", "2026-09-12", False): 960,
              ("2222", "2026-09-10", True): 500, ("2222", "2026-09-12", False): 505}
    got = T.exhaustion(ev, lambda c, d, b: prices.get((c, d, b)), "2026-09-12")
    check("好材料出尽くし", got[0]["label"], "好材料出尽くし")
    check("悪材料出尽くし（アク抜け）", got[1]["label"], "悪材料出尽くし（アク抜け）")
    prices[("2222", "2026-09-12", False)] = 700      # 下方修正のあと +40%（TOB など別の材料）
    got = T.exhaustion(ev, lambda c, d, b: prices.get((c, d, b)), "2026-09-12")
    check("開示後の急騰は出尽くしと呼ばない", got[1]["label"], "開示後に急変（別の材料の可能性）")

    # 個別株の分類
    check("高値掴み注意（RSI 80）", "高値掴み注意" in T.stock_class({"rsi": 80, "dev25": 5, "r5": 3}), True)
    check("買う側の分類は出さない（短期の押し目買いのルールに一本化）",
          T.stock_class({"rsi": 42, "dev25": -3, "r5": -4, "r60": 15, "ma25": 1100, "ma75": 1000, "d1": -0.5}), [])
    check("売られすぎ・下げ止まり", T.stock_class({"rsi": 25, "dev25": -12, "d1": 1.2})[0], "売られすぎ・下げ止まり")

    # 見出しの論調（1見出しで強気・弱気は1回ずつ）
    tone = T.headline_tone(["半導体株が急騰、最高値を更新", "銀行株が急落", "日経平均は小動き"], ["半導体", "銀行"])
    check("論調: 強気1・弱気1", (tone["pos"], tone["neg"]), (1, 1))
    check("論調: テーマ別", (tone["themes"]["半導体"], tone["themes"]["銀行"]), ([1, 0], [0, 1]))

    # 日足のつなぎ目: 分割で過去値が変われば取り直す
    old = [("2026-09-01", 1000.0), ("2026-09-02", 1010.0)]
    merged, refetch = B.merge_series(old, [("2026-09-02", 1010.0), ("2026-09-03", 1020.0)])
    check("日足: 末尾をつなぐ", (merged[-1], refetch), (("2026-09-03", 1020.0), False))
    merged, refetch = B.merge_series(old, [("2026-09-02", 505.0), ("2026-09-03", 510.0)])
    check("日足: 分割（過去値が半分）を検出", refetch, True)

    # 提案の記録: 5営業日たったら d5 が埋まる。同じ提案は20営業日のあいだ記録し直さない
    track = {}
    ds = _bdays(7, "2026-09-01")
    track = T.track_update(track, ds[0], [{"kind": "押し目候補", "key": "1111", "name": "A", "price": 100}],
                           lambda e: None, 1000)
    for d in ds[1:6]:
        track = T.track_update(track, d, [{"kind": "押し目候補", "key": "1111", "name": "A", "price": 100}],
                               lambda e: 5.0, 1010)
    check("記録は1件（20営業日は記録し直さない）", len(track["entries"]), 1)
    check("d5 と日経比", (track["entries"][0]["d5"], track["entries"][0]["x5"]), (5.0, 4.0))
    check("種類別の成績", track["stats"][0]["d5_median"], 5.0)

    # 業種: 中期上昇＋足元の調整は「押し目」、短期急騰は「過熱」
    check("業種: 押し目", T.sector_class({"rsi": 45, "dev25": -3, "dev75": 4, "r20": -2, "r60": 8, "heat": -1.2, "d1": -0.3}), "押し目")
    check("業種: 過熱", T.sector_class({"rsi": 78, "dev25": 9, "dev75": 12, "r20": 10, "r60": 20, "heat": 2.5}), "過熱")
    fit = T.macro_fit("銀行", {"jp10y": {"raw": 20, "unit": "bp", "norm": 1.33}})
    check("マクロ感応度: 国内金利上昇は銀行に追い風", fit["label"], "追い風")


def _swing_bars(n=260, start=1000.0, drift=0.003, vol_shares=2_000_000, dips=(), start_date="2025-01-06"):
    """上昇が続く日足（始値は前日終値、高安は ±1%）。dips は最後に足す日ごとの騰落率（%）。"""
    ds = _bdays(n + len(dips), start_date)
    out, c = [], start
    for k, d in enumerate(ds):
        prev = c
        c = c * (1 + drift) if k < n else c * (1 + dips[k - n] / 100)
        out.append((d, prev, max(prev, c) * 1.01, min(prev, c) * 0.99, c, vol_shares))
    return out


def test_swing():
    from dashboard import swing as W

    print("\n[短期の押し目買い（作戦の中心のルール）]")
    check("呼値: 3000円以下は1円で切り下げ", W.tick_down(2792.7), 2792)
    check("呼値: 5000円以下は5円（売りは切り上げ）", (W.tick_down(3547), W.tick_up(3547)), (3545, 3550))
    check("呼値: 3万円以下は10円", W.tick_down(12345), 12340)
    check("キャッシュの行を詰める（欠けた日は飛ばす、出来高は100株単位）",
          W.compact(["2026-01-05", "2026-01-06", "2026-01-07"], [[10, 11, 9, 10.5, 3], None, [10, 12, 10, 11, 4]]),
          [("2026-01-05", 10.0, 11.0, 9.0, 10.5, 300), ("2026-01-07", 10.0, 12.0, 10.0, 11.0, 400)])

    # 入口: 上昇トレンド（終値>200日線、50日線>200日線）で 2日RSI<10、売買代金30億円以上、300円以上
    up = _swing_bars(dips=(-2.0, -2.0))
    ind = W.indicators(up)
    i = len(up) - 1
    check("上昇トレンド中に2日続けて押すと入口", (W.is_signal(ind, i), ind["rsi"][i] < 10), (True, True))
    check("押す前（上昇が続く日）は入口でない", W.is_signal(ind, i - 2), False)
    thin = W.indicators(_swing_bars(vol_shares=300_000, dips=(-2.0, -2.0)))
    check("売買代金が30億円に満たないと入口にしない", W.is_signal(thin, i), False)
    cheap = W.indicators(_swing_bars(start=100.0, vol_shares=50_000_000, dips=(-2.0, -2.0)))
    check("300円未満の低位株は入口にしない", W.is_signal(cheap, i), False)
    down = W.indicators(_swing_bars(drift=-0.003, dips=(-2.0, -2.0)))
    check("下落トレンドの押しは入口にしない", W.is_signal(down, i), False)
    check("200日線が引けるまでは判定しない", W.is_signal(W.indicators(up[:150]), 149), False)

    # 次の終値がいくら未満なら入口か（RSI の漸化式を解いた境目）
    base = _swing_bars()
    bi = W.indicators(base)
    p = W.trigger_price(bi, len(base) - 1)
    d_next = _bdays(1, "2026-12-01")[0]
    below = W.indicators(base + [(d_next, p, p, p * 0.999, p * 0.999, 2_000_000)])
    above = W.indicators(base + [(d_next, p, p * 1.001, p, p * 1.001, 2_000_000)])
    check("境目の少し下で引ければ 2日RSI<10", below["rsi"][-1] < 10 <= above["rsi"][-1], True)
    row = W.today_row(bi)
    check("まだ押していない銘柄は「待つ」と境目の価格", (row["state"], row["trig"] < row["price"]), ("wait", True))
    check("入口の日は「注文対象」", W.today_row(ind)["state"], "signal")

    # 注文: 翌日だけ有効の指値（終値−0.5ATR）、損切りは指値−3ATR、売りの目安は直近3日と指値の平均（下限は指値+0.2%）
    o = W.order_of(ind)
    c, atr = ind["c"][i], ind["atr"][i]
    check("指値は終値−0.5ATR（呼値で切り下げ）", o["limit"], W.tick_down(c - 0.5 * atr))
    check("損切りは指値−3ATR", o["stop"], W.tick_down(o["limit"] - 3 * atr))
    check("売りの下限は指値+0.2%（呼値で切り上げ）、売りの目安はその下限より下にしない",
          (o["floor"], o["sell"] >= o["floor"]), (W.tick_up(o["limit"] * 1.002), True))
    check("注文が出ない日は None", W.order_of(bi), None)

    # 約定と手仕舞いの再現
    limit = c - 0.5 * atr
    nd = _bdays(14, "2026-06-01")

    def after_bars(*bars):
        return up + [(nd[k], *b, 2_000_000) for k, b in enumerate(bars)]

    def after(*bars):
        return W.indicators(after_bars(*bars))

    check("翌日の安値が指値に届かなければ約定しない",
          W.simulate(after((c, c * 1.01, limit + 1, c)), i)["filled"], False)
    r = W.simulate(after((limit - 5, limit, limit - 8, limit - 2)), i)
    check("寄りが指値より下なら寄りで約定し、まだ結果が出ていない", (r["entry"], r.get("open")), (round(limit - 5, 2), True))
    sl = (sum(ind["c"][i - 2:i + 1]) + (limit - 2)) / 4          # 約定日の翌日の売り指値
    r = W.simulate(after((limit, limit + 1, limit - 1, limit - 2), (limit - 1, sl + 5, limit - 3, sl + 2)), i)
    check("翌日に高値が売り指値に届けば、売り指値で売る", (r["why"], r["exit"]), ("sell", round(sl, 2)))
    check("損益は売買コスト0.1%を引いた率", r["ret"], round((sl / limit - 1) * 100 - 0.1, 2))
    stop = limit - 3 * atr
    r = W.simulate(after((limit, limit + 1, limit - 1, limit - 2), (stop - 10, stop - 5, stop - 20, stop - 15)), i)
    check("寄りで損切りを割っていれば寄りで売る（窓開け）", (r["why"], r["exit"]), ("stop", round(stop - 10, 2)))
    r = W.simulate(after((limit, limit + 1, limit - 1, limit - 2), (limit - 2, sl + 5, stop - 1, limit)), i)
    check("同じ日に損切りと売り指値の両方に届いたら、損切りを先に数える", r["why"], "stop")
    drift = [(limit * (1 - 0.003 * k), limit * (1 - 0.003 * k) * 1.0005, limit * (1 - 0.003 * (k + 1)),
              limit * (1 - 0.003 * (k + 1))) for k in range(12)]
    r = W.simulate(after(*drift), i)
    check("10営業日で売れなければ引けで売る", (r["why"], r["days"]), ("time", 11))
    # 売り指値の下限: 直近4日の平均が約定値より下にあるうちは、平均に届いても売らない（小さな損を確定させない）
    L = limit
    dip = [(L, L + 1, L - 1, L - 2), (L * 0.98, L * 0.985, L * 0.97, L * 0.97), (L * 0.97, L * 0.975, L * 0.965, L * 0.97),
           (L * 0.97, L * 0.975, L * 0.965, L * 0.97), (L * 0.975, L * 0.99, L * 0.97, L * 0.985),
           (L * 0.99, L * 1.01, L * 0.985, L * 1.0)]
    di = after(*dip)
    check("4日の平均（約定値より下）に高値が届いた日は売らない",
          (W.sell_level(di, i + 5) < L, di["h"][i + 5] >= W.sell_level(di, i + 5), W.sell_level(di, i + 5, L) > di["h"][i + 5]),
          (True, True, True))
    r = W.simulate(di, i)
    check("約定値+0.2% に届いた日に、その値で売る（コストを引いて +0.1%）",
          (r["why"], r["exit"], r["ret"], r["days"]), ("sell", round(L * 1.002, 2), 0.1, 6))
    st = W.summarize([{"ret": 0.1, "days": 6, "why": "sell"}, {"ret": 2.0, "days": 3, "why": "sell"},
                      {"ret": -7.0, "days": 4, "why": "stop"}])
    check("成績: 小さな勝ち（+0.5%以下）と大きな負け（−5%以下）の割合", (st["win"], st["small"], st["big_loss"]), (67, 33, 33))
    check("成績: 翌日までに終わった割合と、1回の平均を保有日数で割った値", (st["d2"], st["per_day"]),
          (0, round((-4.9 / 3) / (13 / 3), 2)))

    # 口座の再現（本番どおりの置き方）: 引けで資金の10%ずつ注文を置き、約定しなければ資金は翌日に戻る
    ad = _bdays(6, "2026-07-01")
    win10 = {"filled": True, "entry": 100.0, "out": ad[3], "ret": 10.0}
    miss = {"filled": False}
    px = {("A", ad[1]): 105.0, ("A", ad[2]): 108.0, ("A", ad[3]): 110.1}
    acc = W.account(ad, {ad[0]: [{"code": "A", "res": win10}, {"code": "B", "res": miss}]}, lambda c, d: px.get((c, d)))
    check("口座: 約定した注文だけを持ち、約定しなかった注文の資金は翌日に現金へ戻る（10%で +10% → 資産 +1%）",
          (acc["final"], acc["n"], acc["win"], acc["slot"]), (1.01, 1, 100, 10.0))
    flat = {"filled": True, "entry": 100.0, "out": ad[2], "ret": 0.0}
    a2 = W.account(ad, {ad[0]: [{"code": str(k), "res": flat} for k in range(8)]}, lambda c, d: 100.0)
    check("口座: 1日5件まで", a2["n"], 5)
    a3 = W.account(ad, {ad[0]: [{"code": c, "res": flat} for c in ("1", "2", "3")]}, lambda c, d: 100.0,
                   {"1": "電力", "2": "電力", "3": "電力"})
    check("口座: 同じ業種は2銘柄まで", a3["n"], 2)
    hold = {"filled": True, "entry": 100.0, "out": ad[4], "ret": 5.0}
    a4 = W.account(ad, {ad[0]: [{"code": "1", "res": hold}], ad[1]: [{"code": "1", "res": flat}]}, lambda c, d: 100.0)
    check("口座: 保有中の銘柄には重ねて置かない", a4["n"], 1)
    trk = {"orders": [{"asof": ad[0], "code": "A", "done": True, "filled": True, "entry": 100.0, "out": ad[3], "ret": 10.0},
                      {"asof": ad[0], "code": "B", "done": True, "filled": False},
                      {"asof": ad[4], "code": "C", "done": False}]}
    pa = W.paper_account(trk, ad, lambda c, d: px.get((c, d)))
    check("注文の実績を口座に: 約定しなかった注文と結果が未確定の注文は資金を縛らない", (pa["final"], pa["n"], pa["from"]),
          (1.01, 1, ad[0]))

    # 並べ方: 25日線からの下離れが大きい順、1日5銘柄まで、同じ業種は2銘柄まで
    rows = [{"code": str(1000 + k), "dev25": -k} for k in range(8)]
    sector = {"1007": "電力", "1006": "電力", "1005": "電力"}
    picked, rest, skip = W.rank_orders(rows, sector)
    check("下離れの大きい順・同じ業種は2つまで", [r["code"] for r in picked], ["1007", "1006", "1004", "1003", "1002"])
    check("上限や業種で外れたものは次点", [r["code"] for r in rest][:2], ["1005", "1001"])

    # 業種の中での位置: 業種（自分を除いた中央値）の20日騰落と、業種との差で押しの形を決める
    check("業種ぐるみの押し（業種 −5% 以下）", W.peer_class(-6.0, -1.0), "dip")
    check("業種ぐるみの押しで、業種の中でも下げが大きい", W.peer_class(-6.0, -7.0), "dip_lag")
    check("出遅れの押し（業種は +3% 以上、自分は −5pt 以上遅れ）", W.peer_class(4.0, -6.0), "lag")
    check("業種の上げに沿った押しは見送り", W.peer_class(4.0, -2.0), "hot")
    check("業種がふつうなら、ふつうの押し", W.peer_class(0.0, -9.0), "plain")
    check("比べる業種が無ければ none", W.peer_class(None, None), "none")
    groups = W.peer_groups(["1", "2", "3", "4", "5", "6"],
                           {"1": {"themes": ["半導体", "AI"]}, "2": {"themes": ["半導体"]}, "3": {"themes": ["半導体"]},
                            "4": {"themes": ["半導体"]}, "5": {"themes": ["電線"]}},
                           {"5": "非鉄", "6": "機械"})
    check("グループ: 主テーマで束ね、4銘柄に満たないグループは使わない", groups,
          {"1": "半導体", "2": "半導体", "3": "半導体", "4": "半導体"})
    ctx = W.peer_context({"1": -20.0, "2": -8.0, "3": -6.0, "4": -10.0}, groups)
    check("業種は自分を除いた中央値・差は自分との差", (ctx["1"]["g20"], ctx["1"]["rel20"], ctx["1"]["cls"]),
          (-8.0, -12.0, "dip_lag"))
    check("自分を除くと3銘柄に満たない日は比べない", W.peer_context({"1": -20.0, "2": -8.0, "3": -6.0}, groups), {})
    board = W.peer_board(ctx, {"1": -20.0, "2": -8.0, "3": -6.0, "4": -10.0}, groups)
    check("業種の中の位置: 業種ぐるみの下げと、業種との差の順", (board[0]["kind"], board[0]["g20"],
                                                   [m["code"] for m in board[0]["members"]]),
          ("dip", -9.0, ["1", "4", "2", "3"]))
    rows = [{"code": "2001", "dev25": -3.0, "peer": {"cls": "hot", "rel20": 1.0}},
            {"code": "2002", "dev25": -3.0, "peer": {"cls": "lag", "rel20": -8.0}},
            {"code": "2003", "dev25": -6.0, "peer": None}]
    picked, rest, skip = W.rank_orders(rows, {})
    check("見送りの形は注文にも次点にも入れず、並べ方は下離れ＋業種より遅れている分",
          ([r["code"] for r in picked], [r["code"] for r in skip]), (["2002", "2003"], ["2001"]))

    # アプリが出した注文の実績: 記録して、結果が出たら凍結する
    done = after((limit, limit + 1, limit - 1, limit - 2), (limit - 1, sl + 5, limit - 3, sl + 2))
    orders = [{"asof": up[i][0], "code": "1111", "name": "A", "limit": W.tick_down(limit), "stop": 1}]
    tr = W.paper_update({}, nd[1], orders, lambda code: done)
    check("注文の実績: 売りまで済んだ1件", (tr["stats"]["n"], tr["stats"]["win"], tr["orders"][0]["why"]), (1, 100, "sell"))
    tr2 = W.paper_update(tr, nd[2], orders, lambda code: None)
    check("注文の実績: 同じ注文は二重に記録せず、結果は凍結", (len(tr2["orders"]), tr2["orders"][0]["ret"]),
          (1, tr["orders"][0]["ret"]))
    held = W.paper_update({"orders": [
        {"asof": "2026-01-05", "code": "9001", "filled": True, "entry": 100.0, "last": 110.0, "open": True, "done": False},
        {"asof": "2026-01-05", "code": "9002", "filled": True, "entry": 200.0, "last": 190.0, "open": True, "done": False}]},
        "2026-01-06", [], lambda code: None)
    check("注文の実績: 保有中の含み（結果が出た回だけでは見えない分）を並べる",
          (held["stats"]["open"], held["stats"]["open_avg"], held["stats"]["open_up"]), (2, 2.5, 1))
    pend = W.paper_update({}, up[i][0], orders, lambda code: ind)
    check("注文の実績: 翌日の日足がまだ無ければ未確定", (pend["orders"][0]["done"], pend["stats"]["n"]), (False, 0))

    # ルールの検証: 1回ごとの成績と、比べる相手（翌日の寄りで買って5営業日後に売る）
    v = W.verify({"1111": after_bars((limit, limit + 1, limit - 1, limit - 2), (limit - 1, sl + 5, limit - 3, sl + 2)),
                  "2222": _swing_bars(drift=-0.003)})
    check("検証: 約定して結果が出た売買を数える", (v["all"]["n"], v["all"]["win"]), (1, 100))
    check("検証: 比べる相手がある", v["base"]["n"] > 0, True)
    check("検証: 同じ期間に本番どおりに置いた口座の再現も出す（資金の10%ずつ）",
          (v["account"]["n"], v["account"]["slot"], v["account"]["final"] > 1), (1, 10.0, True))
    # 業種と比べる検証: 同じ業種の3銘柄が20日で +4% ほど上げ、自分（+1% ほど）も業種並みの押しは見送りに数える
    sig_bars = after_bars((limit, limit + 1, limit - 1, limit - 2), (limit - 1, sl + 5, limit - 3, sl + 2))
    peers = {c: _swing_bars(n=len(sig_bars), drift=0.002) for c in ("3001", "3002", "3003")}
    grp = {c: "テスト" for c in ("1111", "3001", "3002", "3003")}
    vg = W.verify({"1111": sig_bars, **peers}, groups=grp)
    check("検証: 業種の上げに沿った押しは注文に数えず、見送りの成績に", (vg["all"].get("n", 0), vg["skipped"]["n"]), (0, 1))


def _mid_bars(post=()):
    """1年上げた（+0.4%/日×250）あと、15日で −14% 調整し、8日戻して、2日続けて押した日足（最後が中期の押しの日）。"""
    return _swing_bars(n=0, dips=tuple([0.4] * 250 + [-1.0] * 15 + [0.5] * 8 + [-2.0, -2.0] + list(post)))


def test_mid():
    from dashboard import swing as W
    from dashboard import thermo_run as TR

    print("\n[中期の押し目（大きなトレンドの中の1〜3か月の調整）]")
    bars = _mid_bars()
    ind = W.indicators(bars)
    i = len(bars) - 1
    st = W.mid_state(ind, i)
    c = ind["c"]
    check("形の材料: 60日高値・高値からの営業日数・下げ・調整の安値・12か月の強さ",
          (st["hi"], st["age"], round(st["dd"], 1), st["low"], round(st["mom"], 1), st["up"]),
          (c[249], 25, round((c[i] / c[249] - 1) * 100, 1), min(c[249:]), round((c[i - 20] / c[i - 250] - 1) * 100, 1), True))
    check("250営業日に満たなければ材料を出さない", W.mid_state(ind, 240), None)
    check("強さの順位（0 = 最も弱い、1 = 最も強い）", W.mid_ranks({"A": 80.0, "B": 5.0, "C": -3.0, "D": None}),
          {"C": 0.0, "B": 0.5, "A": 1.0})
    check("中期の形: 強さ上位1/3・上昇トレンド・高値から20〜59営業日・−10%以下", W.is_mid_shape(st, 0.9), True)
    check("強さが上位1/3に入らなければ形にしない", W.is_mid_shape(st, 0.5), False)
    check("高値から20営業日に満たない（調整が短い）なら形にしない", W.is_mid_shape({**st, "age": 19}, 0.9), False)
    check("高値から60営業日を超えたら形にしない", W.is_mid_shape({**st, "age": 60}, 0.9), False)
    check("高値から −10% まで下げていなければ形にしない", W.is_mid_shape({**st, "dd": -9.0}, 0.9), False)
    check("200日線の下（大きなトレンドが崩れた）なら形にしない", W.is_mid_shape({**st, "up": False}, 0.9), False)
    check("中期の形で 2日RSI<10 まで押した日が入口", (ind["rsi"][i] < 10, W.is_mid_signal(ind, i, st, 0.9)), (True, True))
    check("押していない日は入口にしない", W.is_mid_signal(ind, i - 2, W.mid_state(ind, i - 2), 0.9), False)

    o = W.mid_order_of(ind, st)
    atr = ind["atr"][i]
    check("注文: 指値は短期と同じ（終値−0.5ATR）、損切りは min(調整の安値, 指値) − 1ATR",
          (o["limit"], o["stop"], o["hold"]), (W.tick_down(c[i] - 0.5 * atr), W.tick_down(min(st["low"], o["limit"]) - atr), 60))

    # 約定と手仕舞い: 売り指値は置かず、損切りか60営業日目の引け
    lim = c[i] - 0.5 * atr
    nd = _bdays(70, "2026-06-01")

    def after(*bs):
        return W.indicators(bars + [(nd[k], *b, 2_000_000) for k, b in enumerate(bs)])
    stop = min(st["low"], lim) - atr
    r = W.simulate_mid(after((lim, lim + 1, lim - 1, lim), *[(lim * 1.1, lim * 1.12, lim * 1.09, lim * 1.11)] * 3), i, st["low"])
    check("大きく上げても売り指値では売らない（まだ結果が出ていない）", (r["filled"], r.get("open"), round(r["stop"], 2)),
          (True, True, round(stop, 2)))
    r = W.simulate_mid(after((lim, lim + 1, lim - 1, lim), (stop - 5, stop - 2, stop - 9, stop - 3)), i, st["low"])
    check("寄りで損切りを割っていれば寄りで売る", (r["why"], r["exit"]), ("stop", round(stop - 5, 2)))
    r = W.simulate_mid(after((lim, lim + 1, lim - 1, lim), (lim, lim + 2, stop - 1, lim)), i, st["low"])
    check("場中に損切りを割ったら損切りの価格で", (r["why"], r["exit"]), ("stop", round(stop, 2)))
    flat = [(lim, lim * 1.01, lim * 0.995, lim * 1.005)] * 62
    r = W.simulate_mid(after(*flat), i, st["low"])
    check("60営業日たったら引けで売る", (r["why"], r["days"], r["exit"]), ("time", 61, round(lim * 1.005, 2)))
    check("中期の注文で翌日の安値が指値に届かなければ約定しない",
          W.simulate_mid(after((c[i], c[i] * 1.01, lim + 1, c[i])), i, st["low"])["filled"], False)
    check("押し待ちの価格でも大きなトレンドが保たれるか", (W.mid_holds_at(ind, i, c[i] * 0.99), W.mid_holds_at(ind, i, 1.0)),
          (True, False))

    # 口座: 中期は短期より先に、中期の保有と置いた注文が6件になるまで。業種の上限は短期だけで数える
    ad = _bdays(6, "2026-07-01")
    flat_res = {"filled": True, "entry": 100.0, "out": ad[4], "ret": 0.0}
    mid_on = {ad[0]: [{"code": f"M{k}", "res": flat_res} for k in range(8)]}
    a = W.account(ad, {ad[0]: [{"code": "M0", "res": flat_res}]}, lambda c_, d: 100.0, mid_on=mid_on)
    check("口座: 中期は6件まで・同じ銘柄に短期の注文を重ねない", (a["mid_n"], a["n"]), (6, 0))
    a = W.account(ad, {ad[0]: [{"code": "S1", "res": flat_res}, {"code": "S2", "res": flat_res}, {"code": "S3", "res": flat_res}]},
                  lambda c_, d: 100.0, {"M0": "電力", "M1": "電力", "S1": "電力", "S2": "電力", "S3": "電力"},
                  mid_on={ad[0]: [{"code": "M0", "res": flat_res}, {"code": "M1", "res": flat_res}]})
    check("口座: 業種の上限（2銘柄）は短期の保有だけで数える", (a["mid_n"], a["n"]), (2, 2))

    # 注文の実績: 調整の安値を覚えておき、同じ simulate_mid で測る
    done = after((lim, lim + 1, lim - 1, lim), (stop - 5, stop - 2, stop - 9, stop - 3))
    mo = [{"asof": bars[i][0], "code": "7777", "name": "M", "limit": W.tick_down(lim), "stop": 1, "low": st["low"]}]
    tr = W.paper_update({}, nd[1], mo, lambda code: done, mid=True)
    check("中期の注文の実績: 損切りまで済んだ1件", (tr["stats"]["n"], tr["orders"][0]["why"], tr["orders"][0]["low"]),
          (1, "stop", st["low"]))

    # 検証: 中期の形の押しは中期で数え、短期の成績と注文には入れない。比べる相手と、以前の置き方の口座も出す
    post = [-1.5] + [0.3] * 70                       # 翌日に指値まで下げて約定し、そのあと60営業日持つ
    strong = _mid_bars(post)
    weak = {k: _swing_bars(n=len(strong), drift=0.0, vol_shares=4_000_000) for k in ("8001", "8002")}   # 売買代金40億円（下限30億円）
    v = W.verify({"7777": strong, **weak})
    sig_day = strong[i][0]
    check("検証: 中期の押しを中期の成績に数える（60営業日で手仕舞い）", (v["mid"]["all"]["n"], v["mid"]["all"]["times"]), (1, 100))
    check("検証: 比べる相手（調整の条件なしの強い銘柄の押し）も同じ出口で", v["mid"]["base"]["all"]["n"] >= 1, True)
    check("検証: 口座は短期と中期を合わせ、以前の置き方（短期だけ）も並べる",
          (v["account"]["mid_n"], v["account_prev"]["mid_n"], v["account_prev"]["n"] >= 1), (1, 0, True))

    # 売買タブの注文: 中期の形の押しは中期の注文にだけ出し、短期の注文・もうすぐには出さない
    rows = {}
    inds = {"7777": ind, **{k: W.indicators(b[:len(bars)]) for k, b in weak.items()}}
    for k, x in inds.items():
        rows[k] = W.today_row(x)
    blk = TR.swing_block({"dates": [b[0] for b in bars], "stocks": {}}, rows, lambda code: inds.get(code),
                         {"7777": "中期株"}, {})
    check("売買タブ: 中期の注文に出し、短期の注文には出さない",
          ([o["code"] for o in blk["mid"]["orders"]], [o["code"] for o in blk["orders"]], blk["mid"]["orders"][0]["asof"]),
          (["7777"], [], sig_day))
    check("銘柄ごとの位置に中期の形を書き足す", (rows["7777"]["mid"]["st"], rows["7777"]["mid"]["age"]), ("signal", 25))


def test_ohlc_cache():
    from datetime import date as _date
    from dashboard import bars as B
    from dashboard.sources.cnbc import parse_ohlc

    print("\n[四本値の日足キャッシュ]")
    got = parse_ohlc({"barData": {"priceBars": [
        {"open": "10", "high": "12", "low": "9", "close": "11", "volume": 1200, "tradeTime": "20260105000000"},
        {"open": None, "high": None, "low": None, "close": "11.5", "volume": None, "tradeTime": "20260106000000"},
        {"close": "0", "tradeTime": "20260107000000"}]}})
    check("四本値: 欠けた始値・高安は終値で埋め、終値0の日は捨てる",
          got, [("2026-01-05", 10.0, 12.0, 9.0, 11.0, 1200), ("2026-01-06", 11.5, 11.5, 11.5, 11.5, 0)])

    ds = _bdays(20, "2026-03-02")
    data = {"macro": {"nikkei": {"d": ds, "c": [1.0] * 20}}, "dates": [], "stocks": {}}
    ohlc = {"dates": [], "stocks": {}}
    calls = []

    def fetch_ohlc(sym, start, end):
        calls.append(start)
        return [(d, 100.0, 101.0, 99.0, 100.0 + k, 1000) for k, d in enumerate(ds)]
    B.update_stocks(data, ["1111"], None, _date(2026, 3, 27), ohlc=ohlc, fetch_ohlc=fetch_ohlc)
    check("四本値から終値も作る（1回の取得で両方）", (data["stocks"]["1111"][-1], len(calls)), (119.0, 1))
    check("四本値は [始値, 高値, 安値, 終値, 出来高(100株)]", ohlc["stocks"]["1111"][-1], [100.0, 101.0, 99.0, 119.0, 10])

    def tail(sym, start, end):
        calls.append(start)
        return [(d, 100.0, 101.0, 99.0, 100.0 + k, 1000) for k, d in enumerate(ds)][-8:]

    def split(sym, start, end):
        calls.append(start)
        return [(d, 50.0, 51.0, 49.0, (100.0 + k) / 2, 1000) for k, d in enumerate(ds)]
    # 取り直し不要な長さ（600営業日）の履歴を持っている銘柄
    ohlc["dates"] = _bdays(600, "2023-12-01")[:-20] + ds
    ohlc["stocks"]["1111"] = [[100.0, 101.0, 99.0, 100.0, 10]] * 580 + [[100.0, 101.0, 99.0, 100.0 + k, 10] for k in range(20)]
    calls.clear()
    got, ok, full = B._fetch_ohlc_merged("1111", B.ohlc_map(ohlc, "1111"), tail, _date(2026, 3, 27))
    check("四本値: 分割が無ければ末尾だけ取ってつなぐ", (full, len(calls), calls[0].isoformat(), len(got)),
          (False, 1, ds[-8], 600))
    calls.clear()
    got, ok, full = B._fetch_ohlc_merged("1111", B.ohlc_map(ohlc, "1111"), split, _date(2026, 3, 27))
    check("四本値: 過去値が半分になっていたら（分割）全期間を取り直す", (full, len(calls), got[ds[-1]][3]), (True, 2, 59.5))

    # 大引の時点で日足に当日の分が無いとき、引け後のクォートから当日の日足を足す（その日の引けで翌営業日の注文を出す）
    dd = {"macro": {"nikkei": {"d": ["2026-09-24", "2026-09-25"], "c": [66000.0, 66364.2]}},
          "dates": ["2026-09-24", "2026-09-25"], "stocks": {"9502": [2869, 2839], "7203": [3000, 2989.5]}}
    oo = {"dates": ["2026-09-24", "2026-09-25"],
          "stocks": {"9502": [[2894.5, 2904, 2842, 2869, 35706], [2896.5, 2899, 2826.5, 2839, 36141]],
                     "7203": [[3010, 3020, 2990, 3000, 1000], [3000, 3005, 2980, 2989.5, 1000]]}}
    qs = {"9502": {"last": 2835.5, "open": 2839.0, "high": 2868.0, "low": 2813.5, "volume": 4479100.0,
                   "last_time": "2026-09-28T15:30:00.000+0900"},
          "7203": {"last": 2986.5, "open": 3003.0, "high": 3024.0, "low": 2986.5, "volume": 100.0,
                   "last_time": "2026-09-28T14:10:00.000+0900"}}
    n = B.append_today(dd, oo, "2026-09-28", 65877.62, qs)
    check("引け後のクォート（15:30 の約定）から当日の日足を足す（出来高は100株単位）",
          (n, oo["dates"][-1], oo["stocks"]["9502"][-1], dd["dates"][-1], dd["stocks"]["9502"][-1]),
          (1, "2026-09-28", [2839.0, 2868.0, 2813.5, 2835.5, 44791], "2026-09-28", 2835.5))
    check("引けより前で止まったクォートの銘柄は空け、日付の軸（日経平均）に当日の終値を足す",
          (oo["stocks"]["7203"][-1], dd["stocks"]["7203"][-1], dd["macro"]["nikkei"]["d"][-1], dd["macro"]["nikkei"]["c"][-1]),
          (None, None, "2026-09-28", 65877.62))
    check("日足に当日の分があれば何もしない", B.append_today(dd, oo, "2026-09-28", 65877.62, qs), 0)
    check("日経平均の当日の終値が無ければ何もしない",
          B.append_today({"macro": {"nikkei": {"d": ["2026-09-25"], "c": [1.0]}}}, {}, "2026-09-28", None, qs), 0)


def test_ledger_stats():
    print("\n[台帳の成績と価格の取り足し]")
    hist = [{"date": f"2026-09-{d:02d}", "taibike": {"value_rows": []}} for d in (16, 15, 14, 11, 10, 9)]
    payload = {"tables": {"kessan_after": {"rows": [
        {"code": "2788", "name": "アップル", "category": "業績予想の修正", "time": "15:30",
         "title": "業績予想の上方修正及び増配に関するお知らせ"}]}}, "streaks": [], "ranking_delta": {}}
    led = ledger_mod.update(date(2026, 9, 17), payload, hist, THEMES, None, lambda codes: {"2788": 500.0}, 64000.0,
                            ledger={"entries": [], "stats": {}})
    e = led["entries"][0]
    check("開示だけで載った銘柄も当日の価格を取り足す", e["price_at_flag"], 500.0)

    led = ledger_mod.update(date(2026, 9, 17), payload, hist, THEMES, None, lambda codes: {}, 64000.0,
                            ledger={"entries": [], "stats": {}})
    hist2 = [{"date": "2026-09-17", "taibike": {"value_rows": []}}] + hist
    led = ledger_mod.update(date(2026, 9, 18), {"tables": {}, "streaks": [], "ranking_delta": {}}, hist2, THEMES,
                            None, lambda codes: {"2788": 520.0}, 64500.0, ledger=led)
    e = led["entries"][0]
    check("価格が後から取れたら、その日を起点にし直す",
          (e["price_at_flag"], e.get("track_from"), e["track"]["d1"]), (520.0, "2026-09-18", None))

    # 休場日の実行は営業日に数えない（同じ価格で「1営業日たった」としない）
    hol = [{"date": "2026-09-22", "taibike": {"value_rows": [], "indices": {"nikkei": {"close": 1, "stale": True}}}},
           {"date": "2026-09-21", "taibike": {"value_rows": [], "indices": {"nikkei": {"close": 1, "stale": True}}}},
           {"date": "2026-09-18", "taibike": {"value_rows": [], "indices": {"nikkei": {"close": 1}}}}]
    led = ledger_mod.update(date(2026, 9, 18), payload, hol[2:] + hist, THEMES, None, lambda codes: {"2788": 500.0},
                            64000.0, ledger={"entries": [], "stats": {}})
    led = ledger_mod.update(date(2026, 9, 22), {"tables": {}, "streaks": [], "ranking_delta": {},
                                                "indices": {"nikkei": {"close": 1, "stale": True}}}, hol + hist, THEMES,
                            None, lambda codes: {"2788": 500.0}, 64000.0, ledger=led)
    check("休場日の実行では進めない", (led["entries"][0]["track"]["days"], led["entries"][0]["track"]["d1"]), (0, None))
    led = ledger_mod.update(date(2026, 9, 24), {"tables": {}, "streaks": [], "ranking_delta": {}}, hol + hist, THEMES,
                            None, lambda codes: {"2788": 510.0}, 64000.0, ledger=led)
    check("休場日を挟んでも翌営業日が d1", (led["entries"][0]["track"]["days"], led["entries"][0]["track"]["d1"]), (1, 2.0))

    # 日足での測り直し: 見つけた日の終値と、ちょうど h 営業日後の終値
    cal = _bdays(8, "2026-09-01")
    closes = {d: 100.0 + i * 2 for i, d in enumerate(cal)}               # 毎営業日 +2円
    nk = {d: 1000.0 + i * 10 for i, d in enumerate(cal)}                 # 毎営業日 +1%
    led = {"entries": [{"code": "1111", "first_seen": cal[1], "signals": ["A"], "status": "watching",
                        "track": {"d1": 0.0, "d5": -3.0}}]}
    ledger_mod.retrack(led, cal, lambda c, d: closes.get(d), nk.get)
    tr = led["entries"][0]["track"]
    check("測り直し: d1 は1営業日後の終値", tr["d1"], round((104 / 102 - 1) * 100, 2))
    check("測り直し: d5 は5営業日後の終値、日経比も同じ日", (tr["d5"], tr["x5"]),
          (round((112 / 102 - 1) * 100, 2), round((112 / 102 - 1) * 100 - (1060 / 1010 - 1) * 100, 2)))
    check("測り直し: 20営業日に満たなければ d20 は空・追跡中", (tr["d20"], led["entries"][0]["status"], tr["days"]), (None, "watching", 6))
    led["entries"][0]["first_seen"] = cal[5]
    ledger_mod.retrack(led, cal, lambda c, d: closes.get(d), nk.get)
    check("測り直し: 誤って埋まった d5 を消す", led["entries"][0]["track"]["d5"], None)

    entries = [{"signals": ["A"], "track": {"d5": 4.0, "x5": 2.0, "d20": 6.0, "x20": 1.0}},
               {"signals": ["A"], "track": {"d5": -2.0, "x5": -3.0}},
               {"signals": ["A", "B"], "track": {"d5": 1.0, "x5": 0.5}},
               {"signals": ["B"], "track": {"d5": None}}]
    st = ledger_mod.compute_stats(entries, "2026-09-25")
    a = next(r for r in st["by_signal"] if r["signal"] == "A")
    check("成績: 件数・d5中央値・日経比の中央値・日経に勝った割合",
          (a["count"], a["d5_median"], a["x5_median"], a["beat5"]), (3, 1.0, 0.5, 0.67))
    check("成績: 20日後", (a["n20"], a["d20_median"]), (1, 6.0))
    check("成績: 件数が少ないと enough=False", a["enough"], False)
    check("成績: 全体", st["overall"]["count"], 3)


# ==================== 報道・公的機関（株探以外の情報源） ====================
from dashboard.sources import press as press_mod  # noqa: E402
from dashboard.sources.kabutan_news import parse_yahoo_list  # noqa: E402

# Google ニュース RSS の実物の形（<source url> が配信元ドメイン。媒体名の表記は取得ごとに揺れる）
GN_RSS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>
<item><title>東京株式市場・大引け＝5日続伸、半導体関連株けん引 - ロイター</title><link>https://news.google.com/rss/articles/A</link>
<pubDate>Fri, 25 Sep 2026 07:14:00 GMT</pubDate><description>&lt;a href="x"&gt;y&lt;/a&gt;</description>
<source url="https://jp.reuters.com">ロイター</source></item>
<item><title>ＮＹ外為市場＝円急伸 - jp.reuters.com</title><link>https://news.google.com/rss/articles/B</link>
<pubDate>Fri, 25 Sep 2026 19:21:00 GMT</pubDate><source url="https://jp.reuters.com">jp.reuters.com</source></item>
<item><title>634A.T - | Stock Price &amp; Latest News | Reuters - ロイター</title><link>https://news.google.com/rss/articles/C</link>
<pubDate>Fri, 25 Sep 2026 07:13:00 GMT</pubDate><source url="https://jp.reuters.com">ロイター</source></item>
<item><title>ゴルフ＝世界選抜が米国に5戦全勝 - ロイター</title><link>https://news.google.com/rss/articles/D</link>
<pubDate>Fri, 25 Sep 2026 09:31:00 GMT</pubDate><source url="https://jp.reuters.com">ロイター</source></item>
<item><title>ロイターによると円急伸 - 転載サイト</title><link>https://news.google.com/rss/articles/E</link>
<pubDate>Fri, 25 Sep 2026 10:00:00 GMT</pubDate><source url="https://example.com">転載サイト</source></item>
<item><title>【コラム】英国におにぎり旋風、本場の味にはまだ遠く - ロイター</title><link>https://news.google.com/rss/articles/G</link>
<pubDate>Fri, 25 Sep 2026 10:00:00 GMT</pubDate><source url="https://jp.reuters.com">ロイター</source></item>
<item><title>BNP PARIBAS EASY II WORLD AC - ロイター</title><link>https://news.google.com/rss/articles/H</link>
<pubDate>Fri, 25 Sep 2026 10:00:00 GMT</pubDate><source url="https://jp.reuters.com">ロイター</source></item>
<item><title>東京株式市場・前場＝古い記事 - ロイター</title><link>https://news.google.com/rss/articles/F</link>
<pubDate>Tue, 22 Sep 2026 03:00:00 GMT</pubDate><source url="https://jp.reuters.com">ロイター</source></item>
</channel></rss>"""

JIJI_RSS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>
<item><title>◎〔米株式〕ダウ４日ぶり反発、４７８ドル高☆差替 - sp.m.jiji.com</title><link>https://news.google.com/a</link>
<pubDate>Fri, 25 Sep 2026 20:59:00 GMT</pubDate><source url="https://sp.m.jiji.com">sp.m.jiji.com</source></item>
<item><title>株式会社AITechと伏見工業株式会社、AI認識システムを共同開発 - 時事ドットコム</title><link>https://news.google.com/b</link>
<pubDate>Fri, 25 Sep 2026 21:16:00 GMT</pubDate><source url="https://www.jiji.com">時事ドットコム</source></item>
<item><title>米金利が高止まり＝早期利上げ観測 - 時事エクイティ</title><link>https://news.google.com/c</link>
<pubDate>Fri, 25 Sep 2026 15:17:00 GMT</pubDate><source url="https://equity.jiji.com">時事エクイティ</source></item>
</channel></rss>"""

# FRB の RSS は先頭に BOM があり、値が CDATA
FED_RSS = ("\ufeff<?xml version=\"1.0\" encoding=\"utf-8\" ?><rss version=\"2.0\"><channel>"
           "<item><title>Federal Reserve issues FOMC statement</title>"
           "<link><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/monetary20260916a.htm]]></link>"
           "<pubDate><![CDATA[Wed, 16 Sep 2026 18:00:00 GMT]]></pubDate></item></channel></rss>").encode("utf-8")

BOJ_RSS = """<?xml version="1.0" encoding="UTF-8" ?><rss version="2.0"><channel>
<item><title>共通担保資金供給オペレーションの運用について</title><pubDate>Fri, 25 Sep 2026 17:00:00 +0900</pubDate>
<link>http://www.boj.or.jp/a.pdf</link></item>
<item><title>【記者会見】植田総裁（9月18日分）</title><pubDate>Thu, 24 Sep 2026 15:20:00 +0900</pubDate>
<link>http://www.boj.or.jp/b.htm</link></item>
<item><title>【対談】現代美術家 vs 審議委員（広報誌「にちぎん」）</title><pubDate>Fri, 25 Sep 2026 14:00:00 +0900</pubDate>
<link>http://www.boj.or.jp/c.htm</link></item>
</channel></rss>"""

YAHOO_LIST_HTML = """<ul>
<li><a href="/news/detail/aaa">〔NY外為〕円急伸、一時156円台＝再度の日米協調介入警戒（25日） 9/26 時事通信</a></li>
<li><a href="/news/detail/bbb">「検証！ハイライト銘柄」山一電機：２４日に急伸 8:56 ウエルスアドバイザー</a></li>
<li><a href="/news/detail/ccc">二面性持つ今年のスイスフラン【フィスコ・コラム】 9:00 フィスコ</a></li>
<li><a href="/news/detail/ddd">時事通信の報道を受けて 9:10 サーチナ</a></li>
</ul>"""

JIJI_PAYWALL_HTML = """<html><body><article>
<h1>〔米国金融証券週報・展望〕住宅ローン金利7％超え＝不動産市場のさらなる逆風に</h1>
<p>【ニューヨーク時事＝岩崎万季】ニューヨーク金融市場は波乱に満ちた1週間となった。...</p>
<p>続きをお読みいただくには、VIP倶楽部の登録が必要です。</p>
<p>初月無料＋1,500円相当プレゼント</p>
</article></body></html>"""

WA_HTML = """<html><body><article>
<h1>「検証！ハイライト銘柄」山一電機：２４日に急伸し１カ月ぶり高値</h1>
<time>8:56</time>
<p>半導体検査用ソケットの山一電機<6941>が２４日に大幅続伸し、１カ月ぶりの水準を回復した。</p>
<p>提供：ウエルスアドバイザー社</p>
<p>ウエルスアドバイザー</p>
<div>関連ニュース</div>
</article></body></html>"""


def test_press():
    print("\n報道・公的機関（株探以外）")
    jst = timezone(timedelta(hours=9))
    now = datetime(2026, 9, 26, 7, 10, tzinfo=jst)    # 土曜の朝
    feed = {"key": "reuters", "label": "ロイター", "kind": "press", "max": 15, "hosts": ["jp.reuters.com"]}
    items = press_mod.parse_rss(GN_RSS)
    check("Google ニュース RSS を読める", len(items), 8)
    check("配信元ドメインを取れる", items[0]["source_host"], "jp.reuters.com")
    check("description の HTML は要約にしない", items[0]["summary"], "")
    rows = press_mod.select_feed_items(items, feed, now)
    check("媒体名の表記ゆれ（ロイター / jp.reuters.com）の両方を採り、株価ページ・スポーツ・論説・転載・古い記事を落とす",
          [r["title"] for r in rows], ["ＮＹ外為市場＝円急伸", "東京株式市場・大引け＝5日続伸、半導体関連株けん引"])
    check("時刻は JST", rows[0]["published"], "2026-09-26T04:21+09:00")

    jiji = {"key": "jiji", "label": "時事通信", "kind": "press", "max": 12, "hosts": ["equity.jiji.com", "sp.m.jiji.com"]}
    rows = press_mod.select_feed_items(press_mod.parse_rss(JIJI_RSS), jiji, now)
    check("時事: www.jiji.com のプレスリリース転載を落とし、速報記号・差替を外す",
          [r["title"] for r in rows], ["〔米株式〕ダウ４日ぶり反発、４７８ドル高", "米金利が高止まり＝早期利上げ観測"])

    fed = {"key": "fed", "label": "FRB", "kind": "official", "max": 6}
    fitems = press_mod.parse_rss(FED_RSS)
    check("BOM 付き・CDATA の RSS を読める", (len(fitems), fitems[0]["url"].endswith("/monetary20260916a.htm")), (1, True))
    check("公的機関の窓は 72 時間（10日前の発表は落とす）", press_mod.select_feed_items(fitems, fed, now), [])
    check("月曜は週末をまたぐので窓を 48 時間延ばす",
          press_mod.window_hours("press", datetime(2026, 9, 28, 7, 10, tzinfo=jst)), 78)

    boj = {"key": "boj", "label": "日本銀行", "kind": "official", "max": 8,
           "include": r"総裁|審議委員|決定会合", "exclude": r"にちぎん|【対談】"}
    rows = press_mod.select_feed_items(press_mod.parse_rss(BOJ_RSS), boj, now)
    check("日銀: 定例の事務連絡と広報誌を落とし、総裁会見を残す", [r["title"] for r in rows], ["【記者会見】植田総裁（9月18日分）"])

    providers = ("時事通信", "トレーダーズ・ウェブ", "ウエルスアドバイザー")
    lst = parse_yahoo_list(YAHOO_LIST_HTML, providers)
    check("Yahoo 一覧: 許可リストの配信元だけ（末尾で照合。見出し中の媒体名では拾わない）",
          [(r["provider"], r["time"]) for r in lst], [("時事通信", "9/26"), ("ウエルスアドバイザー", "8:56")])
    check("Yahoo 一覧: 見出しから日付を外す", lst[0]["title"], "〔NY外為〕円急伸、一時156円台＝再度の日米協調介入警戒（25日）")

    art = parse_yahoo_article(JIJI_PAYWALL_HTML, "u", provider="時事通信")
    check("有料記事は続きの案内の手前で切って partial", (art["body"].startswith("【ニューヨーク時事"), art.get("partial"),
                                                   "VIP" in art["body"]), (True, True, False))
    art = parse_yahoo_article(WA_HTML, "u", provider="ウエルスアドバイザー", source="ウエルスアドバイザー（旧モーニングスター）")
    check("末尾の「提供：〇〇社」と配信元名を落とす", art["body"].endswith("回復した。"), True)
    check("配信元の表示名", art["source"], "ウエルスアドバイザー（旧モーニングスター）（Yahoo!ファイナンス配信）")

    many = [{"title": f"〔東京株式〕記事{i}", "provider": "時事通信", "url": str(i)} for i in range(8)]
    many += [{"title": "香港大引け", "provider": "トレーダーズ・ウェブ", "url": "h"}]
    picked = press_mod.pick_articles(many, 4)
    check("1つの配信元に偏らない（上限は limit の半分）", sum(r["provider"] == "時事通信" for r in picked), 2)

    pr = {"headlines": [{"title": "日経平均が続伸", "source_key": "nikkei"}, {"title": "円相場が上昇", "source_key": "nhk"}],
          "official": [{"title": "総裁記者会見"}], "articles": [{"headline": "〔NY株式〕反発"}]}
    check("論調に数えるのは日本語の報道だけ（NHK・公的機関は数えない）", press_mod.tone_titles(pr), ["日経平均が続伸", "〔NY株式〕反発"])


def test_names():
    import tempfile
    from dashboard import names as N
    from dashboard.sources.yahoojp import stock_name_from_title

    print("\n[社名（日本語）]")
    check("銘柄ページの題名から社名だけ（(株) を外す）",
          stock_name_from_title("(株)アシックス【7936】：株価・株式情報（夜間PTS含む） - Yahoo!ファイナンス"), "アシックス")
    check("（株）が後ろ・全角英数は半角に", stock_name_from_title("ＳＷＣＣ（株）【5805】：株価"), "SWCC")
    check("英語の社名は日本語ではない", (N.has_japanese("ASICS Corporation"), N.has_japanese("スクウェア・エニックス")), (False, True))
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "names.json")
        calls = []
        got = N.resolve(["999A", "998A"], fetch=lambda c: calls.append(c) or ("テスト社" if c == "999A" else None), path=path)
        check("手元に無い社名だけ取りに行き、取れたものを返す", (got, calls), ({"999A": "テスト社"}, ["999A", "998A"]))
        calls.clear()
        again = N.resolve(["999A"], fetch=lambda c: calls.append(c), path=path)
        check("取れた社名はキャッシュから（二度取りに行かない）", (again, calls), ({"999A": "テスト社"}, []))
        boom = N.resolve(["997A"], fetch=lambda c: 1 / 0, path=path)
        check("取得で例外が出ても止めない", boom, {})


# ==================== 業種の強弱（sectors.py） ====================
def test_sectors():
    from dashboard import sectors as X
    from dashboard import thermo_run as R

    print("\n[業種の強弱]")
    check("順位は同じ値を平均の順位に（pandas の rank(pct=True) と同じ）",
          X.pct_rank({"a": 1.0, "b": 1.0, "c": 2.0}), {"a": 0.5, "b": 0.5, "c": 1.0})
    check("4象限（強さ・勢いが真ん中より上か下か）",
          [X.quad_of(0.9, 0.9), X.quad_of(0.9, 0.1), X.quad_of(0.1, 0.9), X.quad_of(0.1, 0.1), X.quad_of(None, 0.5)],
          ["lead", "fade", "turn", "lag", None])
    check("段階（上位1/5 は 0.8 より上、下位1/5 は 0.2 以下）",
          [X.tier_of(0.85), X.tier_of(0.8), X.tier_of(0.5), X.tier_of(0.21), X.tier_of(0.2)],
          ["strong", "up", "mid", "down", "weak"])

    # 10業種 × 4銘柄。業種 i は毎日 (i−5)×0.05% ずつ動く（強さの順が決まっている）。銘柄ごとに小さな揺れ
    n, G = 320, 10
    dates = [f"d{t:03d}" for t in range(n)]
    closes, vols, groups = {}, {}, {}
    for g in range(G):
        for k in range(4):
            code = f"S{g}_{k}"
            px, arr = 1000.0, []
            for t in range(n):
                px *= 1 + (g - 5) * 0.0005 + (0.004 if (t + k + g) % 3 == 0 else -0.002)
                arr.append(px)
            closes[code] = arr
            vols[code] = [1000 + (500 if (g == 9 and t >= n - 5) else 0) for t in range(n)]
            groups[code] = f"G{g}"
    P = X.Panel(dates, closes, groups)
    check("200日線が引けるまでは順位を付けない", P.at(150), {})
    now = P.at(n - 1)
    order = sorted(now, key=lambda g: now[g]["rank"])
    check("強い順（毎日上げる業種が1位、毎日下げる業種が最下位）", (order[0], order[-1]), ("G9", "G0"))
    check("強さは4つの順位の平均（最も強い業種が最大、0〜1）",
          (max(now, key=lambda g: now[g]["score"]), all(0 < v["score"] <= 1 for v in now.values())), ("G9", True))

    # 先読みしない: t より後の値を変えても、t の強さは変わらない
    t = 260
    cl2 = {c: a[:t + 1] + [x * (3.0 if c.startswith("S0") else 0.3) for x in a[t + 1:]] for c, a in closes.items()}
    P2 = X.Panel(dates, cl2, groups)
    check("t 日目の強さは t 日目の引けまでで決まる",
          {g: round(v["score"], 6) for g, v in P2.at(t).items()} == {g: round(v["score"], 6) for g, v in P.at(t).items()}, True)
    check("先の成績は翌営業日の引けから20日（最後の21日は測れない）", (P.fwd("G9", n - 21), P.fwd("G9", n - 22) is not None),
          (None, True))

    # 分割の取りこぼし（1日で10倍）は捨て、その日の業種の値動きはほかの銘柄で測る
    cl3 = {c: list(a) for c, a in closes.items()}
    cl3["S3_0"] = [x * (10 if i >= 100 else 1) for i, x in enumerate(cl3["S3_0"])]
    P3 = X.Panel(dates, cl3, groups)
    others = [(cl3[f"S3_{k}"][100] / cl3[f"S3_{k}"][99] - 1) * 100 for k in (1, 2, 3)]
    got = (P3.idx["G3"][100] / P3.idx["G3"][99] - 1) * 100
    check("1日の騰落が50%を超える値は捨てる", round(got, 6), round(sum(others) / 3, 6))

    v = X.verify(P)
    check("検証: 強さの上位1/5 は下位1/5 より先の成績が良い（強さが続く作り）",
          (v["top"]["avg"] > v["bottom"]["avg"], v["beat"], v["dates"] > 5), (True, 100, True))
    events = [{"code": "S9_0", "dir": "up"}, {"code": "S9_1", "dir": "down"}, {"code": "S9_2", "dir": "flat"},
              {"code": "ZZZ", "dir": "up"}]
    b = X.board(dates, closes, vols, groups, {"S9_0": "電気機器", "S9_1": "電気機器", "S9_2": "機械"}, events, panel=P)
    top = b["rows"][0]
    check("一覧は強い順・1位は先行か一服", ([r["rank"] for r in b["rows"]] == list(range(1, G + 1)), top["g"], top["tier"]),
          (True, "G9", "strong"))
    check("業種の中の多数派の日経の業種と、米国の連想の業種名", (top["sector"], top["link"]), ("電気機器", "電気機器（半導体・電子部品）"))
    check("業績修正は上方・下方だけ数える", top["rev"], [1, 1])
    check("売買代金の増え方（直近5日だけ増えた業種は市場より多い）", top["flow"] > 1.0, True)
    check("構成銘柄は20日の騰落の順", [m["r20"] for m in top["members"]] == sorted([m["r20"] for m in top["members"]], reverse=True), True)
    check("軌跡は直近10営業日", len(top["trail"]), X.TRAIL)
    brief = R._strength_brief({**b, "verify": v})
    check("要約: 上位5と下位5（下位は弱い順）", (brief["top"][0]["g"], brief["bottom"][0]["g"], len(brief["top"])), ("G9", "G0", 5))
    check("日足がそろわなければ一覧を出さない", X.board(dates[:50], {c: a[:50] for c, a in closes.items()}, {}, groups), None)
def test_hold():
    from dashboard import hold as HD, swing as W
    from dashboard.thermo_run import _hd_brief, hold_block

    print("\n[保有株の売り時（持つ・売る・売り方・値段の線）]")
    check("20日 +12% は勝ち → 持つ", HD.classify(12.0, 50.0), ("win", "hold"))
    check("20日 +12%・5日線から +2.5ATR は伸びすぎ → 持つ（伸びすぎ）", HD.classify(12.0, 95.0, 2.5), ("win", "hot"))
    check("20日 −25% は急落 → 今は売らない（2日RSI によらない）", HD.classify(-25.0, 5.0), ("crash", "wait"))
    check("20日 −8%・2日RSI 5 は負けの押した日 → 売り指値で", HD.classify(-8.0, 5.0), ("lose", "trim_limit"))
    check("20日 −8%・2日RSI 92 は負けの戻った日 → 売り時", HD.classify(-8.0, 92.0), ("lose", "trim_now"))
    check("20日 −8%・2日RSI 80 は戻り切っていない → 減らす候補", HD.classify(-8.0, 80.0), ("lose", "trim"))
    check("20日 +3% は中立（様子見）。伸びすぎでも中立は中立", HD.classify(3.0, 40.0, 3.0), ("flat", "flat"))
    check("境目: 20日 −5% ちょうどは負け、+10% ちょうどは勝ち、2日RSI 90 ちょうどは戻った日",
          (HD.classify(-5.0, 40.0)[0], HD.classify(10.0, 40.0)[0], HD.classify(-8.0, 90.0)[1]), ("lose", "win", "trim_now"))
    check("20日の騰落が無ければ判定しない", HD.classify(None, 40.0), (None, None))

    # 上昇が続いたあと、最後に下げる日足
    bars = _swing_bars(n=60, drift=0.004, dips=(-3.0, -3.0, -3.0, -3.0))
    ind = W.indicators(bars)
    row = HD.today_row(ind, -2.0)
    i = len(bars) - 1
    want_sell = W.tick_up(sum(b[4] for b in bars[-4:]) / 4)
    check("売り指値 = 直近4日の終値の平均（呼値で切り上げ）", (row["sell"], HD.sell_limit(ind, i)), (want_sell, want_sell))
    check("判定は20日の騰落と2日RSI と5日線からの離れから",
          (row["cls"], row["v"]), HD.classify(HD.ret_n(ind, i), ind["rsi"][i], HD.z5(ind, i)))
    check("最新の日付と終値・全銘柄の平均", (row["asof"], row["c"], row["mk"]), (bars[-1][0], bars[-1][4], -2.0))
    check("日足が短すぎれば判定しない", HD.today_row(W.indicators(bars[:15])), None)
    check("thermo.json の hd は必要な項目だけ", sorted(_hd_brief(row)),
          sorted(["asof", "c", "cls", "v", "r20", "rsi2", "r5", "dd60", "atr", "sell", "z5", "mk", "panic", "lines"]))
    check("2日RSI の境目の値段: 10 なら押し目買いの入口の値段（swing.trigger_price）と同じ",
          round(HD.rsi_price(ind, i, 10.0), 6), round(W.trigger_price(ind, i), 6))

    def next_ind(p):
        return W.indicators(bars + [("2099-01-01", p, p, p, p, bars[-1][5])])
    pb = HD.rsi_price(ind, i, HD.BOUNCE_RSI)
    check("戻りの線: その終値で引けると2日RSI がちょうど 90",
          round(next_ind(pb)["rsi"][-1], 4), HD.BOUNCE_RSI)
    ph = HD.z5_price(ind, i, HD.HOT_Z)
    ind2 = next_ind(ph)
    check("伸びすぎの線: その終値で引けると (終値−5日線)/ATR が +2（ATR は今日の値）",
          round((ind2["c"][-1] - sum(ind2["c"][-5:]) / 5) / ind["atr"][i], 6), HD.HOT_Z)
    check("線は今日の値段の上下に並ぶ（崩れ < 終値 < 戻り・伸びすぎ）",
          row["lines"]["brk"] < row["c"] < min(row["lines"]["bounce"], row["lines"]["hot"]), True)
    # 相場ぐるみの急落: 全銘柄の平均が −1.5% 以下の日に、5日線から −2ATR 以上崩れた
    crash = _swing_bars(n=60, drift=0.004, dips=(-12.0,))
    ci = W.indicators(crash)
    check("相場ぐるみの急落の日に崩れた → panic", (HD.today_row(ci, -2.5)["panic"], HD.today_row(ci, -0.5)["panic"]),
          (HD.z5(ci, len(crash) - 1) <= HD.BRK_Z, False))

    am = HD.intraday(1000, 960, 940, nk_prev=40000, nk_last=39600)
    check("前場: 窓・前日比・日経・日経との差", (am["gap"], am["move"], am["nk"], am["ex"]), (-4.0, -6.0, -1.0, -5.0))
    check("前場: 前日の終値が無ければ出さない", HD.intraday(None, 960, 940), None)

    # 全銘柄の平均: 30銘柄未満の日は出さない
    flat = _swing_bars(n=120, drift=0.0)
    up = _swing_bars(n=120, drift=0.01)
    inds = {"1111": W.indicators(flat), "2222": W.indicators(up)}
    check("全銘柄の平均: 銘柄が少ない日は出さない", HD.market_moves(inds, min_tv=0), {})
    many = {str(k): W.indicators(up) for k in range(30)}
    mv = HD.market_moves(many, min_tv=0)
    check("全銘柄の平均: そろって +1% なら +1%", round(mv[up[40][0]], 6), round((up[40][4] / up[39][4] - 1) * 100, 6))

    # 検証: 先読みしない（最後の20日は数えない）・前半と後半に分ける・平均的な銘柄（横ばい）と比べる
    moves = {b[0]: 0.0 for b in flat}
    v = HD.verify(inds, moves, min_tv=0)
    check("検証: 最後の20営業日は20日後の結果が無いので数えない", v["to"], flat[-1 - HD.H][0])
    n_all = v["v"]["all"]["20"][0]["n"] + v["v"]["all"]["20"][1]["n"]
    check("検証: 形ごとの件数の合計 = 全体", sum(v["v"][k]["20"][0]["n"] + v["v"][k]["20"][1]["n"] for k in HD.CLASSES), n_all)
    check("検証: 判定ごとの件数の合計 = 全体", sum(v["v"][k]["20"][0]["n"] + v["v"][k]["20"][1]["n"] for k in HD.VERDICTS), n_all)
    check("検証: 平均が横ばいなら、上げ続けた銘柄（勝ち）の差はプラス", v["v"]["win"]["20"][1]["avg"] > 0, True)
    check("検証: 5・10・20日の3つ", sorted(v["v"]["all"]), ["10", "20", "5"])
    check("検証: 前半と後半を split の日で分ける", v["split"] > v["from"] and v["split"] <= v["to"], True)
    blk = hold_block(inds, moves, {"2222": HD.today_row(inds["2222"])})
    check("hold ブロック: 判定の一言・検証・研究の値", sorted(blk), sorted(["rules", "verdicts", "classes", "verify", "research", "exits", "pm"]))
    check("出口の研究の値は、3つの買い方 × 前半・後半", all(len(r["diff"][k]) == 2 for r in blk["exits"]["rows"] for k in ("all", "chase", "dip")), True)
    check("採った出口（撤退ライン・売り時）は、3つの買い方の前半・後半すべてで「持ち続ける」以上（差 −0.05pt まで）",
          all(x >= -0.05 for r in blk["exits"]["rows"] if r["adopt"] for k in ("all", "chase", "dip") for x in r["diff"][k]), True)
    check("判定の一言には、取る行動（持つ・売る・減らす）がある", sorted({x["act"] for x in HD.VERDICTS.values()}), ["hold", "sell", "trim"])


# ==================== 混み合いの印・主役の入れ替わり ====================
def test_crowd():
    from dashboard import crowd as CW
    from dashboard.thermo_run import _crowd_brief

    print("\n[急騰して混み合った銘柄の印・主役の入れ替わり]")
    n = 60
    dates = [f"2026-08-{d:02d}" if d <= 31 else f"2026-09-{d - 31:02d}" for d in range(1, n + 1)]

    def stock(price=1000.0, vol=10000, moves=None, vols=None):
        """moves: {日の位置: 前日比%}、vols: {日の位置: 出来高}。それ以外は動かない"""
        rows, c = [], price
        for i in range(n):
            pc = c
            c = pc * (1 + (moves or {}).get(i, 0.0) / 100)
            rows.append([pc, max(pc, c), min(pc, c), c, (vols or {}).get(i, vol)])
        return rows

    last = n - 1
    # A: 最後の3日で +4%・+4%・+3.5%（3日で約 +12%）、最後の日の出来高は 3倍 → 印
    # B: 同じ上げでも出来高は平常 → 印なし。C: 出来高は多いが上げは小さい → 印なし
    stocks = {"1001": stock(moves={last - 2: 4, last - 1: 4, last: 3.5}, vols={last: 30000}),
              "1002": stock(moves={last - 2: 4, last - 1: 4, last: 3.5}),
              "1003": stock(moves={last: 2}, vols={last: 30000})}
    for k in range(20):
        stocks[f"2{k:03d}"] = stock()
    rows = CW.today_rows(dates, stocks)
    check("3日で +10% 以上・出来高1.5倍以上の銘柄だけ印が付く", sorted(rows), ["1001"])
    check("印の中身: 3日の騰落・出来高の倍数・最新の日付", (rows["1001"]["asof"], rows["1001"]["r3"] > 11.5, rows["1001"]["vr"]),
          (dates[last], True, 3.0))
    check("境目: 3日で +9.9% は印なし", CW.is_hot({"r3": 9.9, "vr": 3.0}), False)
    check("境目: 出来高 1.49 倍は印なし", CW.is_hot({"r3": 12.0, "vr": 1.49}), False)
    check("日付が短すぎれば印は出ない", CW.today_rows(dates[:10], {c: v[:10] for c, v in stocks.items()}), {})

    mk = CW.market_returns(dates, stocks)
    check("市場の代わり = その日の全銘柄の前日比の中央値（動かない銘柄が大半なら 0）", (mk[0], mk[last]), (0.0, 0.0))

    # 検証: 印が付いた日の翌日の結果で数える（最後の日は結果が無いので数えない）。前半・後半に分ける
    big = {}
    for k in range(40):
        # 4日おきに急騰して出来高が膨らみ、翌日は市場より −4%（弱い側の尾）
        mv, vv = {}, {}
        for d in range(30 + k % 3, n - 2, 6):
            mv[d - 2], mv[d - 1], mv[d], mv[d + 1] = 4, 4, 3.5, -4
            vv[d] = 40000
        big[f"3{k:03d}"] = stock(moves=mv, vols=vv)
    for k in range(60):
        big[f"4{k:03d}"] = stock()
    ver = CW.verify(dates, big)
    check("検証: 最後の日は翌日が無いので数えない", ver["to"], dates[n - 2])
    check("検証: 前半と後半の2つ", all(len(v) == 2 for v in ver["cls"].values()), True)
    hot = [x for x in ver["cls"]["hot"] if x]
    check("検証: 印が付いた翌日は市場より3%以上弱い割合が高い（全銘柄より）",
          all(x["weak"] > a["weak"] for x, a in zip(ver["cls"]["hot"], ver["cls"]["all"]) if x and a), True)
    check("検証: 件数が少なすぎる側は None（30件未満）", CW._agg([1.0] * 29), None)
    check("検証: 日数が少なすぎれば None", CW.verify(dates[:20], {c: v[:20] for c, v in stocks.items()}), None)

    # 主役の入れ替わり: 前の営業日に市場を大きく上回った銘柄が今日は置き去り・出遅れが買われた銘柄
    names = {"5001": "主役", "5002": "出遅れ", "5003": "変わらず"}
    rot = {"5001": stock(price=2000, vol=100000, moves={last - 1: 6, last: -2}),
           "5002": stock(price=2000, vol=100000, moves={last - 1: -1, last: 5}),
           "5003": stock(price=2000, vol=100000, moves={last - 1: 6, last: 1})}
    for k in range(20):
        rot[f"6{k:03d}"] = stock(price=2000, vol=100000)
    r = CW.rotation(dates, rot, names, {"5001": {"themes": ["電線"]}, "5002": {"themes": ["半導体"]}})
    check("入れ替わり: 置き去りは前日の主役だけ、買われたのは前日の出遅れだけ",
          ([x["code"] for x in r["out"]], [x["code"] for x in r["into"]]), (["5001"], ["5002"]))
    check("入れ替わり: 銘柄名・テーマ・前日→今日の対市場の差", (r["out"][0]["name"], r["out"][0]["th"], r["out"][0]["prev"], r["out"][0]["now"]),
          ("主役", ["電線"], 6.0, -2.0))
    check("入れ替わり: テーマ別の件数", sorted((t["theme"], t["out"], t["into"]) for t in r["themes"]), [("半導体", 0, 1), ("電線", 1, 0)])
    thin = {c: stock(price=100, vol=10, moves=v and {last - 1: 6, last: -2}) for c, v in [("7001", 1)]}
    thin.update({f"8{k:03d}": stock() for k in range(20)})
    check("入れ替わり: 売買代金の少ない銘柄は出さない（20日平均 20億円未満）", CW.rotation(dates, thin, {}, {})["out"], [])

    blk, hrows = CW.block(dates, stocks, {}, {})
    check("crowd ブロック: 規則・検証・入れ替わり・印の数", sorted(blk), sorted(["rules", "verify", "rotation", "n"]))
    check("要約（Routine が読む）: ウォッチに該当した銘柄・入れ替わり・検証", sorted(_crowd_brief({**blk, "watch": []})),
          sorted(["rule", "n_flagged", "verify", "big", "watch", "rotation"]))
    check("crowd が無ければ要約も無い", _crowd_brief(None), None)


# ==================== マクロ環境 ====================
TW_TABLE_HTML = """<html><body><article>
<h1>FF金利織り込み度＝日本時間30日現在（10月、12月開催分）</h1>
<time>13:15</time><span>配信</span>
<p>FF金利誘導目標レンジ 3.75－4.00％</p>
<p>■FOMC FF金利公表予定日 2026年10月28日</p>
<p>現在　1週間前　1カ月前</p>
<p>3.75-4.00%織り込み度　49.6　 44.6%　 52.7%</p>
<p>※数字は四捨五入をしているため、若干のずれが生じる場合がございます。</p>
<p>越後</p>
<div>関連ニュース</div>
</article></body></html>"""


def test_macro():
    print("\nマクロ環境")
    from dashboard import macro as M, build as B

    days = [f"2025-{m:02d}-{d:02d}" for m in range(1, 13) for d in range(1, 29)][:300]
    rate = {"d": days, "c": [4.0 + i * 0.002 for i in range(300)]}              # じり高（最後が最高）
    yen = {"d": days, "c": [150.0] * 299 + [151.5]}
    bm = {"us10y": rate, "usdjpy": yen}

    xs = M.series(bm, "us10y", {"us10y": {"last": 5.0, "asof": days[-1]}})
    check("クォートは同じ日付なら置き換える", (len(xs), xs[-1][1]), (300, 5.0))
    xs = M.series(bm, "us10y", {"us10y": {"last": 5.0, "asof": "2026-01-05"}})
    check("クォートの日付が新しければ足す", (len(xs), xs[-1]), (301, ("2026-01-05", 5.0)))

    spec = next(s for s in M.MACRO_VIEW if s["key"] == "us10y")
    r = M.view_row(spec, M.series(bm, "us10y"))
    check("金利の変化は bp（20日 +4bp）", (r["d1"], r["d20"]), (0, 4))
    check("約3年の最高は1年以上の系列だけ・最後が最高なら high", r["record"], "high")
    check("20日 +4bp は閾値 20bp に届かない（局面にしない）", r["trend"], None)
    short = M.view_row(spec, list(zip(days[:30], rate["c"][:30])))
    check("1年に満たない系列では最高と言わない", short["record"], None)
    fx = M.view_row(next(s for s in M.MACRO_VIEW if s["key"] == "usdjpy"), M.series(bm, "usdjpy"))
    check("為替は %（前日 +1.0%）", fx["d1"], 1.0)

    steep = {"us2y": {"d": days, "c": [3.5] * 279 + [3.5 + i * 0.03 for i in range(21)]},
             "us10y": {"d": days, "c": [4.0] * 279 + [4.0 + i * 0.01 for i in range(21)]}}
    rows = [M.view_row(s, M.series(steep, s["key"])) for s in M.MACRO_VIEW if s["key"] in steep]
    by = {x["key"]: x for x in rows}
    check("2年 +60bp・10年 +20bp", (by["us2y"]["d20"], by["us10y"]["d20"]), (60, 20))
    check("2年主導の上昇はベア・フラット化と読む", "ベア・フラット" in (M._curve_read(60, 20) or ""), True)
    check("差が小さければ曲線の読みを書かない", M._curve_read(30, 25), None)
    check("見出しは流れの大きい順（米金利上昇）", M.headline(rows).startswith("米金利上昇"), True)
    sp = {x["key"]: x for x in M.spreads(steep, None)}
    check("長短差の20日の変化（bp）", sp["us_curve"]["d20"], -40)

    press = {"official": [{"title": "外国為替平衡操作の実施状況", "source": "財務省", "published": "2026-09-30T19:00+09:00"},
                          {"title": "[JPX総研]J-LENS の機能追加", "source": "日本取引所グループ", "published": "2026-09-30T18:00+09:00"}],
             "headlines": [{"title": "円相場、反発 米長期金利が低下", "source": "日本経済新聞", "published": "2026-09-30T17:00+09:00"},
                           {"title": "ＮＹ外為市場＝ドル上昇、介入警戒", "source": "ロイター", "published": "2026-09-30T06:00+09:00"},
                           {"title": "日銀、利上げ観測", "source": "ブルームバーグ", "published": "2026-09-30T08:00+09:00"}],
             "wire": [{"title": "【指標】8月南アフリカPPI（前月比） -0.4％、予想 +0.2％ほか", "kind": "result", "published": "2026-09-30T18:30"},
                      {"title": "【指標】9月中国製造業PMI 50.1、予想 50.1", "kind": "result", "published": "2026-09-30T10:31"}]}
    items = M.source_items(press, {"headlines": [{"title": "円相場、反発 米長期金利が低下", "source": "株探"}]})
    check("同じ見出しは1本に数える（公的機関2・報道3・短信2、株探の重複1本は落とす）", len(items), 7)
    tps = {t["key"]: t for t in M.topics(items)}
    check("全角の「ＮＹ外為」も半角にそろえて為替に数える", tps["fx"]["n"], 3)
    check("「米長期金利」は国内金利（日銀）に数えない", [x["title"] for x in tps["boj"]["_all"]], ["日銀、利上げ観測"])
    check("公的機関の発表を先頭に", tps["fx"]["items"][0]["source"], "財務省")
    news = M._news_section(M.topics(items), press)
    check("公的機関の発表はマクロの話題に当たるものだけ（取引所の案内は挙げない）", "J-LENS" in "".join(news), False)
    check("指標は日米・中国・欧州を先に（新興国は後ろ）、末尾の「ほか」を重ねない",
          [x for x in news if x.startswith("発表された")][0],
          "発表された経済指標（トレーダーズ・ウェブの短信）は 9月中国製造業PMI 50.1、予想 50.1、8月南アフリカPPI（前月比） -0.4％、予想 +0.2％")

    view = M.build(steep, None, press, None)
    check("文章は金利・ニュースの論点（為替・商品の系列が無ければその節を出さない）",
          [x["title"] for x in view["commentary"]["sections"]], ["金利", "ニュースの論点"])
    check("話題の内部用の全件は出力に入れない", any("_all" in t for t in view["topics"]), False)

    jst = timezone(timedelta(hours=9))
    now = datetime(2026, 9, 30, 19, 55, tzinfo=jst)
    check("一覧の時刻: 当日の時:分", press_mod.list_time("19:50", now), "2026-09-30T19:50+09:00")
    check("一覧の時刻: いまより先の時:分は前日", press_mod.list_time("23:30", now), "2026-09-29T23:30+09:00")
    check("一覧の時刻: 月/日", press_mod.list_time("9/29", now), "2026-09-29")
    found = [{"title": "【指標】9月中国製造業PMI 50.1、予想 50.1", "provider": "トレーダーズ・ウェブ", "time": "10:31", "url": "a"},
             {"title": "【要人発言】経済財政相「認識の齟齬はない」", "provider": "トレーダーズ・ウェブ", "time": "18:53", "url": "b"},
             {"title": "【指標発表予定】20:00　米MBA住宅ローン申請指数", "provider": "トレーダーズ・ウェブ", "time": "19:45", "url": "c"},
             {"title": "【指標】古い指標", "provider": "トレーダーズ・ウェブ", "time": "9/20", "url": "d"},
             {"title": "〔東京外為〕ドル、156円台後半", "provider": "時事通信", "time": "17:11", "url": "e"}]
    wire = press_mod.pick_wire(found, now)
    check("短信: 型を分け、新しい順、鮮度の窓の外と他社・短信以外を落とす",
          [(w["kind"], w["url"]) for w in wire], [("schedule", "c"), ("remarks", "b"), ("result", "a")])

    art = parse_yahoo_article(TW_TABLE_HTML, "u", provider="トレーダーズ・ウェブ")
    check("トレーダーズ・ウェブの表は「配信」の次の行から読む（表の頭を落とさない）",
          art["body"].split("\n")[0], "FF金利誘導目標レンジ 3.75－4.00％")
    check("末尾の担当者の名字の行を落とす", art["body"].endswith("場合がございます。"), True)
    art = parse_yahoo_article(KABUTAN_ARTICLE_HTML, "u")
    check("株探の記事は従来どおり（現在値の引用ブロックを飛ばす）", art["body"].startswith("Cyntecを割当先"), True)

    before = {"press": {"wire": [{"title": "【指標】A", "published": "2026-09-30T10:00"}],
                        "macro_articles": [{"headline": "30日の欧米イベントスケジュール", "body": "…"}]}}
    now_p = {"press": {"wire": [], "macro_articles": []}}
    kept = B.carry_over(now_p, before)
    check("取り直しで短信とマクロの本文を減らさない", (len(now_p["press"]["wire"]), len(now_p["press"]["macro_articles"]),
                                              sorted(kept)), (1, 1, ["press.macro_articles+1", "press.wire+1"]))


# ==================== 決算から読む ====================
# IDEC の業績予想の修正（2026-10-02）の PDF を pypdf で読んだ形。日本語の字の間に空白が入り、行は途中で折り返す
REVISION_PDF = """業績予想の修正に関するお知らせ
1.2027 年3 月期 通期連結業績予想数値の修正（2026 年4 月1 日～2027 年3 月 31 日）
 売上高  営 業 利 益  経常利益
前 回 発 表 予 想 (A)  75,500 7,200 6,750 6,000 203.25
今 回 修 正 予 想 (B)  85,000 9,400 8,950 8,600 290.46
増  減  額 （ B - A ） +9,500 +2,200 +2,200 +2,600 -
増 減 率 （ ％ ）  +12.6% +30.6% +32.6% +43.3% -
修正の理由
当期における世界経済は、先行き不透明な状況が続いている一方で、AIやデジタル関連分野を中心とした設備投
資需要が拡大しております。
このような事業環境のもと、半導体、ロボット、工作機械関連等の需要が堅調に推移し、売上高は当初想定を上回る見
込みとなりました。
2.2027 年3 月期仕向地別売上高
国内売上高 25,400 30,100
（注）本資料に記載されている業績見通し等は、当社が現時点で入手している情報に基づいております。
以 上"""

# 決算短信: 1ページ目の要約 → 目次 → 定性的情報（概況・業績予想の説明）
TANSHIN_PDF = """2026年11月期 第３四半期決算短信〔日本基準〕（非連結）
（１）経営成績(累計) (％表示は、対前年同四半期増減率)
○添付資料の目次
１．経営成績等の概況 ……………………………………２
（１）当四半期累計期間の経営成績の概況 ……………………２
（３）業績予想などの将来予測情報に関する説明 ……………２
北恵株式会社(9872) 2026年11月期 第３四半期決算短信
2
１．経営成績等の概況
（１）当四半期累計期間の経営成績の概況
住宅関連業界におきましては、新設着工戸数は前年同期を上回りつつあります。しかしながら、住宅ローン金利は日銀の利上げを背景に上昇基
調にあり、住宅取得マインドに与える影響も大きく、引き続き注視していく必要があります。
売上高 百万円 44,311
（２）当四半期累計期間の財政状態の概況
総資産は前期末に比べて増加しました。
（３）業績予想などの将来予測情報に関する説明
2025年12月26日発表の通期の業績予想に変更はありません。
２．四半期財務諸表及び主な注記"""

KABUTAN_FLASH_BODY = """ＩＤＥＣ<6652>[東証Ｐ] が10月2日大引け後(16:30)に業績修正を発表。27年3月期の連結経常利益を従来予想の67.5億円→89.5億円(前期は65.6億円)に32.6％上方修正した。
株探ニュース（minkabu PRESS）
ＩＤＥＣとよく比較される銘柄：富士電機<6504>、山洋電<6516>、ダイヘン<6622>、オムロン<6645>、ミネベア<6479>※この記事は企業が公開した数値データを基に作成しています。"""

WEEKLY_SCHEDULE = """●10月 5日――――――――――――　 14銘柄　発表予定<1376>カネコ種 [東Ｓ]<2753>あみやき [東Ｐ]
●10月 6日――――――――――――　 2銘柄　発表予定<1377>サカタタネ [東Ｐ]<9861>吉野家ＨＤ [東Ｐ]"""
SURPRISE_BODY = """ＩＤＥＣ<6652>[東証Ｐ] 　　 今期経常を33％上方修正
◆四半期(3ヵ月)【大幅増益】で着地した銘柄（サプライズ順）
北恵<9872>[東証Ｓ] 　　　　 12-8月期(3Q累計)経常が3％増益で着地
２）10月5日の決算発表銘柄（予定）　★は注目決算
◆本決算：
★<3498>霞ヶ関Ｃ [東Ｐ] 　　(前回15:30)
◆第1四半期決算：<1376>カネコ種 [東Ｓ] 　　(前回13:00)
合計14社
●「株探」では、株価、PER、決算ポイントを併記した<9999>ダミー"""


def test_earnings():
    import json
    import tempfile
    from datetime import date as _date
    from dashboard import earnings as E
    from dashboard.sources import kabutan_news as kn, tdnet as td
    print("\n決算から読む")

    ex = td.extract_explanations(REVISION_PDF)
    check("修正の理由: 折り返しをつないで文で読む", ex.get("reason", "").startswith(
        "当期における世界経済は、先行き不透明な状況が続いている一方で、AIやデジタル関連分野を中心とした設備投資需要が拡大しております。"), True)
    check("修正の理由: 次の節（2.）・注記・以上の手前で切る", ("仕向地" in ex["reason"], "以上" in ex["reason"]), (False, False))
    check("修正の向き: 増減率の利益の列が＋なら上向き", ex.get("dir"), "up")
    check("修正の向き: △は下向き", td.revision_dir("増減率（％）△3.1% △20.5% △18.2% △30.0%"), "down")
    check("修正の向き: 読めなければ None", td.revision_dir("増減率（％）－ － －"), None)
    sub = td.extract_explanations("増減率（％）△3.0 - △5.6\n修正の理由\n１. 連結業績\n春夏プロパー商戦が低迷し、利益面で予想を下回る見込\nみとなりました。\n２. 個別業績\n連結と同様です。\n以上")
    check("修正の理由: 直後の小見出し（１. 連結業績）は飛ばし、次の小見出しで切る",
          sub.get("reason"), "春夏プロパー商戦が低迷し、利益面で予想を下回る見込みとなりました。")
    check("修正の向き: 列が欠けた増減率（△3.0 - △5.6）", sub.get("dir"), "down")
    for head in ("（３）修正の理由", "２．業績予想の修正理由", "２. 業績予想修正の理由", "Ⅱ．修正の理由", "３．理由", "１.配当予想の修正理由"):
        got = td.extract_explanations(f"{head}\n需要が想定を上回りました。\n（４）その他")
        check(f"修正の理由の見出しの書き方: {head}", got.get("reason"), "需要が想定を上回りました。")
    check("本文の中の「〜の理由」は見出しにしない",
          td.extract_explanations("１．決算短信の開示が期末後50日を超過した理由及び今後の決算開示につきまして\n監査が遅れました。").get("reason"), None)
    check("字の間の空白を詰める", td.clean_pdf_text("営 業 利 益\n2026 年10 月2 日"), "営業利益\n2026年10月2日")

    ex = td.extract_explanations(TANSHIN_PDF)
    check("決算短信: 目次を飛ばして経営成績の概況を読む", ex.get("overview", "").startswith("住宅関連業界におきましては"), True)
    check("決算短信: 表の行（文でない行）は落とす", "44,311" in ex.get("overview", ""), False)
    check("決算短信: 業績予想の説明", ex.get("outlook"), "2025年12月26日発表の通期の業績予想に変更はありません。")

    for text, want in [("ＩＤＥＣ、今期経常を33％上方修正", "up"),
                       ("ヤマトインタ、前期経常を一転赤字に下方修正", "down"),
                       ("福島印刷、今期経常は42％減益、前期配当増額も今期減配", "down"),
                       ("瑞光、上期経常が赤字転落で着地・6-8月期は93％減益", "down"),
                       ("オプトエレ、6-8月期(3Q)最終は黒字浮上", "up"),
                       ("ＫＴＫ、今期経常は3％増で3期連続最高益、1円増配へ", "up"),
                       ("上期経常は赤字縮小で着地", "up"),
                       ("2026年8月期 決算短信〔日本基準〕(連結)", None),
                       ("配当予想の修正（増配）に関するお知らせ", "up")]:
        check(f"見出しの向き: {text}", E.headline_dir(text), want)

    check("よく比較される銘柄", kn.parse_peers(KABUTAN_FLASH_BODY)[:2],
          [{"name": "富士電機", "code": "6504"}, {"name": "山洋電", "code": "6516"}])
    check("決算速報の本文は数字の段落だけ", kn.flash_body(KABUTAN_FLASH_BODY).endswith("32.6％上方修正した。"), True)
    today = _date(2026, 10, 2)
    sched = kn.parse_schedule(WEEKLY_SCHEDULE, today)
    check("来週の決算予定: 日付ごとに読む", (sched["2753"]["date"], sched["9861"]["date"], len(sched)),
          ("2026-10-05", "2026-10-06", 4))
    sched = kn.parse_schedule(SURPRISE_BODY, today)
    check("サプライズ決算の後半: 日付の見出しより前（発表済み）と合計の後ろは読まない",
          sorted(sched), ["1376", "3498"])
    check("年をまたぐ予定は翌年", kn.parse_schedule("●1月 8日――――　<1301>極洋 [東Ｐ]", _date(2026, 12, 20))["1301"]["date"],
          "2027-01-08")
    html = 'x,\\"industry\\":{\\"industryName\\":\\"電気機器\\",\\"industryLink\\":\\"/search/qi/?ids=3650\\"}'
    check("銘柄ページの業種", kn.parse_stock_news(html, ("株探ニュース",))["industry"], "電気機器")
    check("一覧の時刻: 当日は時:分", E._same_day("16:35", "2026-10-02", "2026-10-02"), True)
    check("一覧の時刻: 前日以前は月/日（寄り前に前日の分を読む）", E._same_day("10/2", "2026-10-02", "2026-10-05"), True)
    check("一覧の時刻: 別の日は読まない", E._same_day("9/30", "2026-10-02", "2026-10-02"), False)

    rows = [
        {"code": "7777", "name": "テスト短信", "title": "2026年8月期 決算短信", "time": "15:30", "category": "決算短信", "pdf": "p3"},
        {"code": "6652", "name": "ＩＤＥＣ", "title": "業績予想の修正に関するお知らせ", "time": "16:30", "category": "業績予想の修正", "pdf": "p1"},
        {"code": "6652", "name": "ＩＤＥＣ", "title": "配当予想の修正（増配）に関するお知らせ", "time": "16:30", "category": "配当予想の修正", "pdf": "p2"},
        {"code": "8888", "name": "自社株", "title": "自己株式の取得状況", "time": "15:00", "category": "自己株式取得"},
        {"code": "6501", "name": "日立", "title": "2027年3月期 第2四半期決算短信", "time": "15:00", "category": "決算短信", "pdf": "p4"},
        {"code": "6594", "name": "ニデック", "title": "（訂正）2026年3月期 決算短信の一部訂正について", "time": "15:00", "category": "決算短信"},
    ]
    groups = E.prioritize(E.group_rows(rows), {"6501"})
    check("会社ごとにまとめ、修正 → 追っている銘柄の短信 → ほかの短信の順（訂正は読まない）", [g["code"] for g in groups], ["6652", "6501", "7777"])
    check("同じ会社の開示はまとめる", groups[0]["kinds"], ["業績予想の修正", "配当予想の修正"])

    news = {"6652": {"industry": "電気機器", "items": [
        {"url": "u1", "title": "【決算速報】ＩＤＥＣ、今期経常を33％上方修正", "time": "16:35", "provider": "株探ニュース"},
        {"url": "u2", "title": "ＩＤＥＣ、２７年３月期の連結純利益予想を８６億円に上方修正", "time": "16:40", "provider": "ウエルスアドバイザー"},
        {"url": "u3", "title": "採れたて株価材料　ファストリ", "time": "16:41", "provider": "時事通信"},
        {"url": "u4", "title": "【決算速報】ＩＤＥＣ、古い決算", "time": "9/30", "provider": "株探ニュース"}]}}
    themes = {"stocks": {"6652": {"name": "ＩＤＥＣ", "themes": ["ロボット"]},
                         "6506": {"name": "安川電", "themes": ["ロボット"]}}}
    members = {"6506": {"sector": "電気機器", "name": "安川電"}, "6501": {"sector": "電気機器", "name": "日立"}}
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "earnings.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"log": [{"date": "2026-09-30", "code": "6504", "name": "富士電機", "industry": "電気機器",
                                "themes": [], "dir": "up", "head": "富士電機、上期を上方修正"},
                               {"date": "2026-09-30", "code": "6506", "name": "安川電", "industry": "電気機器",
                                "themes": ["ロボット"], "dir": "up", "head": "安川電、上方修正"}],
                       "schedule": {"6645": {"date": "2026-10-08", "name": "オムロン"},
                                    "6516": {"date": "2026-09-01", "name": "山洋電"}}}, f)
        out = E.build(
            "taibike", today, rows, "2026-10-02", "今日の開示", focus={"6501"}, themes=themes, members=members,
            articles=[{"headline": "来週の決算発表予定", "body": WEEKLY_SCHEDULE}],
            quotes_of=lambda codes: {c: {"change_pct": 1.0, "last": 100.0} for c in codes},
            closes_of=lambda code: {f"2026-09-{i:02d}": 100.0 + i for i in range(1, 30)} if code == "6504" else {},
            fetch_news=lambda c: news.get(c),
            fetch_article=lambda u: {"body": KABUTAN_FLASH_BODY} if u == "u1" else None,
            fetch_pdf=lambda u: {"p1": REVISION_PDF, "p4": TANSHIN_PDF}.get(u),
            extract=td.extract_explanations, names_of=lambda: {}, path=path)
        idec = out["items"][0]
        check("1社の材料: 決算速報（当日の分だけ）", idec["flash"]["headline"], "ＩＤＥＣ、今期経常を33％上方修正")
        check("1社の材料: 修正の理由と出所の PDF", (idec["reason"][:8], idec["reason_pdf"]), ("当期における世界", "p1"))
        check("1社の材料: 業種と向き", (idec["industry"], idec["dir"]), ("電気機器", "up"))
        check("1社の材料: 他社の見出し（まとめ記事は除く）", [x["url"] for x in idec["press"]], ["u2"])
        peers = idec["peers"]
        check("類似銘柄: 株探の比較銘柄 → テーマ → 225の同じ業種、で6銘柄まで",
              [(p["code"], p["src"][:4]) for p in peers],
              [("6504", "株探の比"), ("6516", "株探の比"), ("6622", "株探の比"), ("6645", "株探の比"), ("6479", "株探の比"),
               ("6506", "テーマ:")])
        check("類似銘柄: 最近の決算の向き（記録から）", peers[0].get("last", {}).get("dir"), "up")
        check("類似銘柄: 20日の騰落（日足キャッシュ）", peers[0].get("r20"), round((129 / 109 - 1) * 100, 1))
        check("類似銘柄: 次の決算予定（過ぎた予定は出さない）", (peers[3].get("next"), peers[1].get("next")), ("2026-10-08", None))
        hitachi = out["items"][1]
        check("決算短信: 概況と業績予想の説明", (hitachi["overview"][:6], hitachi["outlook"][:4]), ("住宅関連業界", "2025"))
        check("決算速報が無い会社は表題から向き", hitachi["dir"], None)
        check("読んだ数と全体", (out["n_read"], out["n_total"]), (3, 3))
        ind = {r["key"]: r for r in out["wind"]["industries"]}
        check("風向き: 業種ごとに読んだ開示の向きを数える（記録の分も）", (ind["電気機器"]["up"], ind["電気機器"]["lean"]), (3, "up"))
        check("風向き: 件数が少ない業種は出さない", "その他" in ind, False)
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
        check("記録: 今日の分を足す", sorted(e["code"] for e in st["log"] if e["date"] == "2026-10-02"), ["6501", "6652", "7777"])
        check("記録: 決算予定を足し、過ぎた予定を捨てる", ("2753" in st["schedule"], "6516" in st["schedule"]), (True, False))
        out2 = E.build("taibike", today, [], "2026-10-02", "今日の開示", focus=set(), themes=themes, members=members,
                       articles=[], quotes_of=lambda c: {}, closes_of=lambda c: {}, fetch_news=lambda c: None,
                       fetch_article=lambda u: None, fetch_pdf=lambda u: None, extract=td.extract_explanations, path=path)
        check("開示が無ければ None（画面は出さない）", out2, None)


def test_picks():
    from dashboard import picks as P, swing as W
    print("\n[買う候補に添える決算の材料]")
    log = [
        {"date": "2026-09-01", "code": "1111", "name": "自社", "dir": "down", "themes": ["半導体"], "head": "下方修正", "peers": []},
        {"date": "2026-10-01", "code": "2222", "name": "同業A", "dir": "up", "themes": ["半導体"], "peers": ["1111", "3333"]},
        {"date": "2026-10-02", "code": "4444", "name": "同業B", "dir": "up", "themes": ["半導体"], "peers": []},
        {"date": "2026-10-02", "code": "5555", "name": "別業種", "dir": "down", "themes": ["銀行"], "peers": []},
    ]
    themes_of = {"1111": ["半導体"], "3333": ["電子部品"], "6666": ["半導体"]}
    c = P.context("1111", log, themes_of, "2026-10-03", {"1111": {"date": "2026-10-09"}})
    check("自社の決算（45暦日以内）があれば、その向きが決算の向き", (c["t"], c["own"]["date"]), ("down", "2026-09-01"))
    check("類似銘柄に挙げた会社と、同じテーマの会社を数える（別のテーマは数えない）",
          ([b["code"] for b in c["by"]], c["up"], c["down"]), (["4444", "2222"], 2, 0))
    check("類似銘柄経由とテーマ経由を区別する", {b["code"]: b["via"] for b in c["by"]}, {"4444": "テーマ: 半導体", "2222": "類似銘柄"})
    check("次の決算日（今日以降）", c["next"], "2026-10-09")
    c3 = P.context("3333", log, themes_of, "2026-10-03")
    check("連想が1件だけなら向きを付けない", (c3["t"], c3["up"]), (None, 1))
    check("連想が上向き2件（下向きの2倍以上）なら上向き", P.context("6666", log, themes_of, "2026-10-03")["t"], "up")
    check("自社の決算が45暦日より前なら自社の決算として見ない", P.context("1111", log, themes_of, "2026-10-20")["own"], None)
    check("材料が何も無ければ None", P.context("9999", log, themes_of, "2026-10-03"), None)

    thermo = {"swing": {"asof": "2026-10-02", "orders": [{"code": "1111"}], "more": [], "near": [], "mid": {"orders": [], "near": []}},
              "stocks": {
                  "1111": {"n": "自社", "price": 1000, "sw": {"st": "signal", "tv": 50, "up": True}},
                  "6666": {"n": "上昇・流動性あり", "price": 2000, "sw": {"st": "wait", "tv": 80, "up": True, "to": -2.0}},
                  "7777": {"n": "商い不足", "price": 2000, "sw": {"st": "thin", "tv": 5, "up": True}},
                  "8888": {"n": "下落トレンド", "price": 2000, "sw": {"st": "out", "tv": 80, "up": False}},
              }}
    for code in ("7777", "8888"):
        themes_of[code] = ["半導体"]
    out = P.build(thermo, {"log": log, "schedule": {}}, {"stocks": {k: {"themes": v} for k, v in themes_of.items()}}, "2026-10-03")
    check("候補（注文）の銘柄には決算の材料が付く", out["earn"]["1111"]["t"], "down")
    check("決算の連想の監視: 上向き・上昇トレンド・売買代金の条件を満たす銘柄だけ（注文の銘柄は出さない）",
          [x["code"] for x in out["watch"]], ["6666"])
    check("流動性の下限は押し目買いと同じ", W.LIQ_MIN, 30.0)

    track = {"orders": [{"asof": "2026-10-02", "code": "1111"}, {"asof": "2026-10-01", "code": "2222"}],
             "mid": {"orders": [{"asof": "2026-10-02", "code": "6666"}]}}
    check("出した日の注文にだけ決算の向きを書き残す", (P.tag_track(track, "2026-10-02", out["earn"]),
          track["orders"][0].get("earn"), "earn" in track["orders"][1], track["mid"]["orders"][0].get("earn")), (True, "down", False, "up"))
    check("書き残すのは1回だけ", P.tag_track(track, "2026-10-02", {}), False)


FLASH_NACHI = """不二越<6474>[東証Ｐ] が10月5日大引け後(15:30)に決算を発表。26年11月期第3四半期累計(25年12月-26年8月)の連結経常利益は前年同期比2.1倍の108億円に急拡大し、通期計画の133億円に対する進捗率は81.8％に達し、5年平均の69.0％も上回った。
会社側が発表した第3四半期累計の実績と据え置いた通期計画に基づいて、当社が試算した9-11月期(4Q)の連結経常利益は前年同期比24.8％減の24.2億円に減る計算になる。
直近3ヵ月の実績である6-8月期(3Q)の連結経常利益は前年同期比2.2倍の47.4億円に急拡大し、売上営業利益率は前年同期の4.1％→6.9％に改善した。"""
FLASH_KANEKO = """カネコ種苗<1376>[東証Ｓ] が10月5日後場(13:00)に決算を発表。27年5月期第1四半期(6-8月)の連結経常利益は前年同期比12.3％増の4.9億円に伸び、通期計画の21億円に対する進捗率は5年平均の18.3％を上回る23.5％に達した。"""
FLASH_KARURA = """カルラ<2789>[東証Ｓ] が10月5日大引け後(15:30)に決算を発表。27年2月期第2四半期累計(3-8月)の連結最終利益は前年同期比66.1％減の8300万円に大きく落ち込み、従来予想の1億6600万円を下回って着地。
併せて、通期の同利益を従来予想の1億5400万円→6600万円(前期は2億3900万円)に57.1％下方修正し、減益率が35.6％減→72.4％減に拡大する見通しとなった。
会社側が発表した上期実績と通期計画に基づいて、当社が試算した9-2月期(下期)の連結最終損益は1700万円の赤字(前年同期は600万円の赤字)に赤字幅が拡大する計算になる。
直近3ヵ月の実績である6-8月期(2Q)の連結最終利益は前年同期比59.4％減の6700万円に大きく落ち込み、売上営業利益率は前年同期の8.3％→5.8％に悪化した。"""


def test_flash_metrics():
    from dashboard import earnings as E
    print("\n[決算速報の数字と印]")
    m = E.flash_metrics(FLASH_NACHI)
    check("累計の前年比（2.1倍 → +110%）・進捗率と5年平均・据え置き",
          (m.get("y"), m.get("pg"), m.get("pa"), m.get("pn"), m.get("kp")), (110.0, 81.8, 69.0, 5, True))
    check("残りの期間の試算と直近3か月・利益率", (m.get("rest"), m.get("q"), m.get("om")), (-24.8, 120.0, [4.1, 6.9]))
    keys = [n["k"] for n in E.flash_notes(m)]
    check("印: 進捗が平均を上回る・残りは減益の計画・加速・利益率の改善", keys, ["prog_hi", "rest_down", "accel", "opm"])
    m = E.flash_metrics(FLASH_KANEKO)
    check("進捗率が「5年平均の18.3％を上回る23.5％」の語順でも読む", (m.get("pg"), m.get("pa")), (23.5, 18.3))
    m = E.flash_metrics(FLASH_KARURA)
    check("修正率は下方なら負・残りの期間が赤字の試算", (m.get("rv"), m.get("rest_loss"), m.get("y"), m.get("q")), (-57.1, True, -66.1, -59.4))
    notes = {n["k"]: n["t"] for n in E.flash_notes(m)}
    check("減益どうしの比べ方: 直近3か月 −59.4%（累計 −66.1%）は「減益幅が縮小」とは言わない（差が10pt未満なら印なし）", "decel" in notes or "accel" in notes, False)
    check("利益率の悪化", notes.get("opm"), "利益率 8.3%→5.8% に悪化")
    q = E.flash_notes({"y": 4.2, "q": -66.4})
    check("累計は増益で直近3か月が減益 → 「減益に転じた」", q[0]["t"], "直近3か月 -66.4%（累計 +4.2%）で減益に転じた")
    check("数字が無い本文は空", E.flash_metrics("ＨＥＮＮＧＥ<4475>[東証Ｇ] が配当修正を発表。年間配当を6円→11円に増額修正した。"), {})
    check("決算速報の本文がこの会社のものか（先頭の社名<コード>）",
          (E._is_own_flash("クリエイトＳＤホールディングス<3148>[東証Ｐ] が…", "7679"), E._is_own_flash(FLASH_NACHI, "6474"), E._is_own_flash("古い型", "1111")),
          (False, True, True))


def test_reactions():
    from dashboard import earnings as E
    print("\n[決算への株価の反応]")
    store = {"log": [
        {"date": "2026-10-02", "time": "15:30", "code": "1111", "dir": "up", "head": "上方修正", "peers": ["2222", "3333"]},
        {"date": "2026-10-02", "time": "13:00", "code": "4444", "dir": "down", "peers": []},
        {"date": "2026-10-05", "time": "09:00", "code": "5555", "dir": "down", "head": "下方修正", "peers": ["2222"]},
        {"date": "2026-10-05", "time": "16:00", "code": "6666", "dir": "up", "peers": []},
    ]}
    check("反応の日: 前営業日の引け後と今日の場中だけ（前営業日の場中・今日の引け後は対象外）",
          sorted(E.due_codes(store, "2026-10-05", "2026-10-02")), ["1111", "2222", "3333", "5555"])
    quotes = {"1111": {"change_pct": -3.0, "asof": "2026-10-05"}, "2222": {"change_pct": 2.0}, "3333": {"change_pct": 0.0},
              "5555": {"change_pct": 1.5, "asof": "2026-10-04"}}
    done = E.record_reactions(store, "2026-10-05", "2026-10-02", quotes, 1.0)
    check("前日比・市場との差・類似銘柄の平均（市場との差）を書く。古い気配の銘柄は書かない",
          ([e["code"] for e in done], store["log"][0]["rx"]), (["1111"], {"d": "2026-10-05", "r": -3.0, "ex": -4.0, "m": 1.0, "p": 0.0, "pn": 2}))
    check("反応の分類", (E.react_class("up", -4.0), E.react_class("down", 2.5), E.react_class("up", 1.0), E.react_class(None, 3.0)),
          ("good_down", "bad_up", "flat", "up"))
    check("市場の値が無い日（休場）は書かない", E.record_reactions({"log": [dict(store["log"][2])]}, "2026-10-05", "2026-10-02", quotes, None), [])
    rows = E.reaction_rows(store["log"], "2026-10-05")
    check("今日の反応の行", (rows[0]["code"], rows[0]["cls"]), ("1111", "good_down"))
    st = E.react_stats(store["log"])
    check("向きごとの集計（自社と類似銘柄）", (st["up"]["n"], st["up"]["self"]["avg"], st["up"]["peers"]["avg"], "down" in st), (1, -4.0, 0.0, False))
    s2 = {"log": [dict(store["log"][0])]}
    E.update_log(s2, [{"code": "1111", "name": "A", "time": "15:30", "dir": "up", "metrics": {"pg": 80.0, "pa": 70.0, "om": [1, 2]}}],
                 "2026-10-02", __import__("datetime").date(2026, 10, 5))
    check("同じ日の読み直しで反応を消さない・数字の要約を残す（画面用の項目は残さない）",
          (s2["log"][0].get("rx", {}).get("ex"), s2["log"][0].get("m"), s2["log"][0].get("time")), (-4.0, {"pg": 80.0, "pa": 70.0}, "15:30"))


def test_after_close_move():
    from dashboard import earnings as E
    print("\n[引け後の開示は、その日の値動きで評価しない]")
    items = [{"code": "6323", "time": "15:30", "dir": "up", "peers": [{"code": "6104", "name": "A"}]},
             {"code": "9999", "time": "13:00", "dir": "up", "peers": []}]
    quotes = {"6323": {"change_pct": -1.0}, "6104": {"change_pct": -4.4}, "9999": {"change_pct": 3.0}}
    E.enrich_peers(items, quotes, lambda c: {}, {}, [], "2026-10-08")
    check("15:30 以降の開示は after_close（値動きは開示前）、場中の開示はその日の反応",
          (items[0]["after_close"], items[1]["after_close"], items[0]["move"]["pct"]), (True, False, -1.0))


def test_newsflow():
    from dashboard import newsflow as N
    print("\n[ニュースから読む（値動きと材料の突き合わせ）]")
    t = N.norm
    check("カタカナの社名の後ろにカタカナ・英字が続けば別の語", (N.has_word(t("フリーランス特集"), t("フリー")),
          N.has_word(t("クリエイトＳＤホールディングス"), t("クリエイト")), N.has_word(t("フリーが急伸"), t("フリー"))), (False, False, True))
    check("カタカナの社名の後ろの漢字は「株」などだけ許す", (N.has_word(t("トヨタ株が上昇"), t("トヨタ")), N.has_word(t("フリー素材"), t("フリー"))), (True, False))
    check("英字の社名は前後が英字なら当てない", (N.has_word(t("IHIが反発"), t("IHI")), N.has_word(t("XIHIZ"), t("IHI"))), (True, False))
    check("社名の照合用の表記（(株)・ホールディングス・Ｇ－ を外す。3文字未満は捨てる）",
          (N.aliases("キオクシアホールディングス"), N.aliases("Ｇ－ＨＥＮＮＧＥ"), N.aliases("日立")),
          (["キオクシアホールディングス", "キオクシア"], ["G-HENNGE", "HENNGE"], []))
    idx = N.name_index({"5408": "中山製鋼所", "6146": "ディスコ"})
    check("見出しのコード表記（[5408]）と社名", (N.codes_in("中山製鋼所[5408]：臨時報告書", idx, {"5408"}), N.codes_in("ディスコが高い", idx, {"6146"})),
          (["5408"], ["6146"]))
    items = [{"title": "Ａ社が急伸、新製品", "media": "株探", "url": "u1", "t": "15:00"},
             {"title": "Ａ社、新製品を発表", "media": "ロイター", "url": "u2", "t": "14:00"},
             {"title": "本日のランキング【値上がり率】", "media": "株探", "url": "u3", "t": "15:10"},
             {"title": "話題株ピックアップ：Ａ社、Ｂ社", "media": "株探", "url": "u4", "t": "15:20"}]
    idx = N.name_index({"1111": "Ａ社です", "2222": "Ｂ社です", "3333": "Ｃ社です", "4444": "Ｄ社です"})
    idx += [("A社", "1111"), ("B社", "2222")]
    by = N.match_all(items, idx, {"1111", "2222", "3333", "4444"})
    check("一覧・ランキングの見出しは数えない", (by.get("1111"), by.get("2222")), ([0, 1, 3], [3]))
    cands = N.pick_movers({"value": {"rows": [{"code": "1111", "name": "Ａ社", "change_pct": 5.0}, {"code": "9999", "name": "ＮＥＸＴ　ＦＵＮＤＳ 日経平均", "change_pct": 5.0},
                                              {"code": "5555", "name": "小動き", "change_pct": 2.5}]},
                           "gainer": {"rows": [{"code": "7777", "name": "低位", "change_pct": 30.0, "price": 40, "market": "東証GRT"},
                                               {"code": "8888", "name": "名証", "change_pct": 20.0, "price": 500, "market": "名証NXT"}]}},
                          [{"code": "2222", "name": "Ｂ社", "change_pct": 4.5, "sector": "機械"}, {"code": "3333", "name": "Ｃ社", "change_pct": 6.0, "sector": "機械"},
                           {"code": "4444", "name": "Ｄ社", "change_pct": -4.0, "sector": "銀行"}], [], mkt=1.0)
    check("市場との差で選ぶ（+2.5% は市場+1%なら選ばない）・ETF・低位株・東証以外は除く",
          [c["code"] for c in cands], ["1111", "3333", "4444", "2222"])
    arts = [{"title": "大引け概況", "media": "トレーダーズ・ウェブ", "url": "a1",
             "body": "△Ｄ社です<4444>[東証Ｐ]\n不正会計の疑いが報じられたＤ社です<4444>が急落。\nＡ社です<1111>、Ｂ社です<2222>、Ｃ社です<3333>などが上昇。"}]
    disc = [{"code": "1111", "title": "新製品に関するお知らせ", "category": None, "time": "13:00", "when": "今日"},
            {"code": "3333", "title": "自己株式の取得状況に関するお知らせ", "category": "自己株式取得", "time": "15:00"}]
    pct_of = {"1111": 5.0, "2222": 4.5, "3333": 6.0, "4444": -4.0, "6666": 4.0, "7777": 3.5}
    group_of = {"2222": "機械（業種）", "3333": "機械（業種）", "6666": "機械（業種）", "7777": "機械（業種）", "4444": "銀行（業種）"}
    mv = N.movers(cands, items, by, disc, {}, pct_of, group_of, {}, 1.0, arts, {c: [N.norm(n)] for c, n in
                                                                              (("1111", "Ａ社です"), ("2222", "Ｂ社です"), ("3333", "Ｃ社です"), ("4444", "Ｄ社です"))})
    kind = {r["code"]: r["kind"] for r in mv["rows"]}
    check("開示あり／報道あり（記事の理由の文・まとめ記事の見出し）／業種ぐるみ（定例の開示は材料にしない）", kind,
          {"1111": "disc", "3333": "group", "4444": "news", "2222": "news"})
    d = next(r for r in mv["rows"] if r["code"] == "4444")
    check("記事の1文: 同じ記事の中でも、一覧の行より理由を書いた文", (d["said"][0]["text"], d["said"][0]["list"]),
          ("不正会計の疑いが報じられたＤ社です<4444>が急落。", False))
    b2 = next(r for r in mv["rows"] if r["code"] == "2222")
    check("名前が並んだだけの文は理由にしない（list）", [x["list"] for x in b2["said"]], [True])
    c3 = next(r for r in mv["rows"] if r["code"] == "3333")
    check("業種ぐるみ: 自分を除いた仲間の平均（市場との差）", (c3["grp"]["g"], c3["grp"]["avg"], c3["grp"]["n"]), ("機械", 3.0, 3))
    bz = N.buzz(items, by, {"1111": "Ａ社"}, {"1111": 5.0}, {})
    check("話題の銘柄: 何媒体が報じたか（2媒体以上）", [(b["code"], b["media"]) for b in bz], [("1111", ["株探", "ロイター"])])
    cnt = N.theme_counts([{"title": "半導体株に買い"}, {"title": "AI関連が高い"}, {"title": "AIRが上場"}], {}, {}, ["半導体", "AI"])
    check("テーマの語で見出しを数える（「AIR」は AI に数えない）", cnt, {"半導体": 1, "AI": 1})
    rows = N.theme_rows({"半導体": 8, "AI": 2}, [{"半導体": 2}, {"半導体": 4}, {"半導体": 3}, {}], {"半導体": 3.2})
    check("過去3日以上あれば平均と倍率", (rows[0]["theme"], rows[0]["avg"], rows[0]["ratio"], rows[0]["move"]), ("半導体", 3.0, 2.7, 3.2))
    check("市場の値（225採用の中央値）", N.market_move([{"change_pct": x} for x in [1.0] * 30 + [3.0] * 31]), 3.0)


def _spill_ohlc(n=80, jump_day=None):
    import random
    rnd = random.Random(1)
    dates = [f"d{i:03d}" for i in range(n)]
    stocks = {}
    for code in ("1001", "1002", "1003", "1004", "2001", "2002", "2003"):
        p, rows = 1000.0, []
        for t in range(n):
            r = rnd.uniform(-0.004, 0.004)
            v = 300000
            if jump_day is not None and t == jump_day and code == "1001":
                r, v = 0.09, 1200000
            p *= 1 + r
            rows.append([p, p * 1.01, p * 0.99, p, v])
        stocks[code] = rows
    return dates, stocks


def test_spill():
    from dashboard import spill as SP
    print("\n[同業の急騰と動かなかった仲間（連想の検証）]")
    groups = {"1001": "電線", "1002": "電線", "1003": "電線", "1004": "電線", "2001": "銀行", "2002": "銀行", "2003": "銀行"}
    names = {c: f"銘柄{c}" for c in groups}
    dates, stocks = _spill_ohlc(80, jump_day=79)
    rows = SP.today(dates, stocks, groups, names)
    check("今日の急騰（市場との差+5%以上・出来高2倍）と、同じグループで動かなかった仲間",
          (len(rows), rows[0]["kind"], rows[0]["g"], [e["code"] for e in rows[0]["ev"]], sorted(m["code"] for m in rows[0]["mates"])),
          (1, "up", "電線", ["1001"], ["1002", "1003", "1004"]))
    dates, stocks = _spill_ohlc(160, jump_day=100)
    v = SP.verify(dates, stocks, groups)
    check("検証: 急騰の日の仲間と全銘柄を数える（先読みしない: 結果は t+h の引け）",
          (v["events"], v["lag"][1][0]["n"], v["ev"][1][0]["n"]), ([0, 1], 3, 1))
    dates2, stocks2 = _spill_ohlc(160, jump_day=159)
    check("最終日の急騰は先の値が無いので検証に入らない", SP.verify(dates2, stocks2, groups)["events"], [0, 0])
    check("売買代金の下限は押し目買いと同じ", SP.LIQ, __import__("dashboard.swing", fromlist=["LIQ_MIN"]).LIQ_MIN)


def test_picks_materials():
    from dashboard import picks as P
    print("\n[材料の監視（決算・進捗・ニュース・同業の急騰）]")
    nf = {"movers": {"rows": [
        {"code": "1111", "kind": "news", "pct": 5.0, "ex": 4.0, "said": [{"text": "新製品が好評", "list": False}], "news": []},
        {"code": "2222", "kind": "news", "pct": 3.0, "ex": 2.0, "said": [], "news": [{"title": "話題株ピックアップ：Ｂ", "roundup": True}]},
        {"code": "3333", "kind": "group", "pct": 4.0, "ex": 3.0},
        {"code": "4444", "kind": "disc", "pct": -5.0, "ex": -6.0, "disc": [{"title": "下方修正"}]}]},
        "buzz": [{"code": "5555", "media": ["ロイター", "日本経済新聞"], "items": [{"title": "Ｅ社が買収"}]}]}
    sp = {"today": [{"kind": "up", "g": "電線", "ev": [{"name": "Ｆ社", "d1": 9.0}], "mates": [{"code": "6666", "d1": 0.5}, {"code": "8888", "d1": 0.2}]}],
          "verify": {"hs": [1, 5, 20], "split": "x", "from": "a", "to": "b", "lag": [[{}, {"avg": 0.4, "n": 100}, {}], [{}, {"avg": 1.1, "n": 120}, {}]],
                     "base": [[{}, {"avg": 0.5}, {}], [{}, {"avg": 0.6}, {}]]}}
    m = P.material_reasons(nf, sp)
    check("今日の開示・報道で市場より上げた銘柄（下げた銘柄・業種ぐるみは材料にしない）", sorted(m), ["1111", "2222", "5555", "6666", "8888"])
    check("理由の文を使い、まとめ記事だけなら「話題株に挙がった」", (m["1111"][0]["t"], m["2222"][0]["t"]),
          ("今日 +5.0%・記事: 新製品が好評", "今日 +3.0%・株探の話題株に挙がった"))
    check("同業の急騰に動かなかった仲間", m["6666"][0]["t"], "同じ電線のＦ社が+9.0%の日に+0.5%")
    log = [{"date": "2026-10-01", "code": "6666", "dir": None, "m": {"pg": 80.0, "pa": 70.0, "kp": True}, "peers": []}]
    check("進捗率が過去の平均を5pt以上上回る", P._prog("6666", log, "2026-10-05"), {"date": "2026-10-01", "pg": 80.0, "pa": 70.0, "kp": True})
    thermo = {"swing": {"asof": "2026-10-05", "orders": [], "more": [], "near": [], "mid": {"orders": [], "near": []}}, "spill": sp,
              "stocks": {"6666": {"n": "仲間", "price": 1000, "sw": {"st": "wait", "tv": 50, "up": True, "to": -3.0}},
                         "1111": {"n": "Ａ", "price": 1000, "sw": {"st": "wait", "tv": 50, "up": True, "to": -9.0}},
                         "7777": {"n": "商い不足", "price": 1000, "sw": {"st": "thin", "tv": 5, "up": True}},
                         "8888": {"n": "境目", "price": 1000, "sw": {"st": "wait", "tv": 50, "up": True, "to": -2.0, "ok": False}}}}
    out = P.build(thermo, {"log": log, "schedule": {}}, {"stocks": {}}, "2026-10-05", nf)
    check("材料の数が多い順（仲間は 同業＋進捗 の2つ）、流動性の低い銘柄・押すとトレンドが割れる銘柄は出さない", [(x["code"], x["kinds"]) for x in out["watch"]],
          [("6666", ["prog", "spill"]), ("1111", ["news"])])
    check("当てになるかの材料（同業の急騰の検証の5日後）", out["proof"]["spill"]["lag"], [0.4, 1.1])


def test_supply():
    from datetime import date

    from dashboard import supply as SU
    from dashboard.sources import margin as MS
    from dashboard.thermo_run import _supply_brief, margin_update

    print("\n[需給: 上値のしこり・信用残]")
    # 上値のしこり: 安値〜高値に出来高を均等に割り振る
    rows = [[100, 120, 100, 110, 10], [100, 100, 100, 100, 10]]       # 1日目は 100〜120、2日目は 100 ちょうど
    above, vwap = SU._above(rows, 110)
    check("110円より上 = 1日目の半分（5）÷ 合計20 = 25%", round(above, 1), 25.0)
    check("平均の値段は (高+安+終)/3 の出来高加重", round(vwap, 2), round(((330 / 3) * 10 + 100 * 10) / 20, 2))
    check("安値が今の値段より上の日は全部が上", round(SU._above([[130, 140, 130, 135, 10]], 110)[0], 1), 100.0)
    check("分類の境目", (SU.cls_of(29.9), SU.cls_of(30), SU.cls_of(50), SU.cls_of(70), SU.cls_of(100)),
          ("light", "mid", "heavy", "heavier", "heavier"))

    # 半年 1000円で大量に売買 → 800円まで下げた銘柄はしこりが多い。壁は 1000円のあたり
    n = SU.VP_N + SU.H + 60
    dates = [f"d{i:04d}" for i in range(n)]
    heavy = [[1000, 1010, 990, 1000, 1000]] * 100 + [[p, p + 5, p - 5, p, 100] for p in range(990, 800, -10)]
    heavy = heavy[:SU.VP_N]
    pr = SU.profile(heavy)
    check("高値圏で売買が多く、下げた銘柄はしこりが多い", (pr["cls"], pr["above"] > 80, pr["gap"] < -10), ("heavier", True, True))
    check("壁は今の値段から +15% の中で出来高の厚い帯（無ければ None）",
          SU.profile(heavy)["wall"] is None or SU.profile(heavy)["wall"]["lo"] >= 800, True)
    light = [[p, p + 5, p - 5, p, 1000] for p in range(500, 500 + SU.VP_N * 5, 5)]
    check("上げ続けた銘柄はしこりが軽い", SU.profile(light)["cls"], "light")
    check("日足が足りない銘柄は出さない", SU.profile(light[:SU.VP_MIN - 1]), None)
    near = [[1000, 1000, 1000, 1000, 100]] * 60 + [[1100, 1105, 1095, 1100, 900]] * 40 + [[1000, 1000, 1000, 1000, 100]] * 20
    w = SU.profile(near)["wall"]
    check("すぐ上で出来高が厚い価格帯が壁（今から +10% 前後）", (w is not None and 1050 <= w["hi"] <= 1110, w and w["to"] > 0), (True, True))

    # 検証: 先読みしない（t の引けまでで分類、結果は t+H）。短すぎれば None
    stocks = {f"{k:04d}": [[1000 + k, 1010 + k, 990 + k, 1000 + k, 100]] * n for k in range(25)}
    v = SU.verify(dates, stocks)
    check("検証は前半・後半と全部を出す", (v["h"], sorted(v["cls"]), len(v["cls"]["all"])), (SU.H, ["all", "heavier", "heavy", "light", "mid"], 2))
    check("動かない銘柄ばかりなら対市場は 0", v["cls"]["all"][0]["avg"], 0.0)
    check("日数が足りなければ検証しない", SU.verify(dates[:50], {c: a[:50] for c, a in stocks.items()}), None)

    # 信用残: Yahoo の信用残の時系列の表（2026-10-10 の実測の見出し・並び。新しい順、分割は調整していない）
    def table(rows, heads=("日付", "売残", "買残", "売残増減", "買残増減", "信用倍率")):
        th = "".join(f"<th>{x}</th>" for x in heads)
        body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
        return (f"<html><body><button>信用残時系列</button><table aria-label=\"信用残時系列のテーブル\">"
                f"<thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></body></html>")
    kx = [("2026/10/2", "2,575,900", "41,467,700", "1,739,500", "27,537,800", "16.10"),
          ("2026/9/25", "836,400", "13,929,900", "68,600", "443,400", "16.65"),
          ("2026/9/18", "767,800", "13,486,500", "69,700", "-456,500", "17.57"),
          ("2026/9/11", "698,100", "13,943,000", "-316,300", "436,300", "19.97"),
          ("2026/9/4", "1,014,400", "13,506,700", "0", "0", "13.31")]
    rows = MS.parse_history(table(kx))
    check("時系列の表: 新しい順に日付・買残・売残・増減・倍率", rows[0], {"date": "2026-10-02", "buy": 41467700, "sell": 2575900,
                                                       "buy_chg": 27537800, "sell_chg": 1739500, "ratio": 16.1})
    check("時系列の表: 週の数", len(rows), 5)
    check("見出しの名前で列を決める（順が変わっても読める）",
          MS.parse_history(table([("2,575,900", "2026/10/2", "41,467,700")], heads=("売残", "日付", "買残")))[0]["buy"], 41467700)
    check("表が無いページは []", MS.parse_history("<html><body>株価時系列</body></html>"), [])

    # 分割の補正: キオクシアは 2026-09-29 に 1:3 分割。10/2 の買残 +2,754万株 は株数が3倍に見えただけ
    st = {}
    SU.merge_margin(st, "285A", rows, "2026-10-07")
    adj, splits = SU.adjust_splits(st["stocks"]["285A"]["hist"])
    check("買残と売残が同じ週に3倍・倍率ほぼ同じ → 分割（1:3）", splits, [{"date": "2026-10-02", "k": 3}])
    check("分割より前の週を3倍して今の株数にそろえる", adj[-2]["buy"], 13929900 * 3)
    check("前週比は補正した前の週と比べる（実質は減った）", SU.margin_row(st["stocks"]["285A"], None, [])["buy_chg"], 41467700 - 13929900 * 3)
    check("分割の週は「1週で急増」と言わない", [n["k"] for n in SU.margin_row(st["stocks"]["285A"], None, [])["notes"]].count("jump"), 0)
    check("本当に買残だけが増えた週は分割にしない（売残が同じ倍率でない）",
          SU.adjust_splits([{"date": "2026-09-25", "buy": 1000, "sell": 500}, {"date": "2026-10-02", "buy": 3000, "sell": 520}])[1], [])
    check("売残が 0 の銘柄は確かめられないので補正しない",
          SU.adjust_splits([{"date": "2026-09-25", "buy": 1000, "sell": 0}, {"date": "2026-10-02", "buy": 3000, "sell": 0}])[1], [])

    # 週ごとの履歴と、取り直す銘柄の決め方
    st = {}
    SU.merge_margin(st, "5803", [{"date": "2026-09-04", "buy": 10_000_000, "sell": 2_000_000}], "2026-09-09")
    rec = {"date": "2026-10-02", "buy": 19554400, "sell": 2028600, "buy_chg": -3360300, "sell_chg": 983200, "ratio": 9.64}
    SU.merge_margin(st, "5803", [rec], "2026-10-07")
    check("同じ日付は差し替え、日付順", [x["date"] for x in st["stocks"]["5803"]["hist"]], ["2026-09-04", "2026-10-02"])
    check("取り直し: 前回から3日たたない銘柄は取らない", SU.due(st, "5803", "2026-10-09"), False)
    check("取り直し: 残高が7日以内なら取らない", SU.due(st, "5803", "2026-10-08", every=1), False)
    check("取り直し: 残高が古く3日たてば取る", SU.due(st, "5803", "2026-10-12"), True)
    check("取り直し: 一度も取っていない銘柄は取る", SU.due(st, "9999", "2026-10-10"), True)

    ohlc_dates = [f"2026-09-{d:02d}" for d in range(1, 31)] + [f"2026-10-{d:02d}" for d in range(1, 10)]
    s5803 = [[1000, 1000, 1000, 1000 - i * 10, 20000] for i in range(len(ohlc_dates))]   # 下げ続ける。出来高 200万株/日
    m = SU.margin_row(st["stocks"]["5803"], s5803, ohlc_dates)
    check("買残は20日平均の出来高の何日分か", m["days"], round(19554400 / 2_000_000, 1))
    check("4週の買残の増減と株価", (m["w"], m["buy_w"], m["px_w"] < -5), (4, 95.5, True))
    check("下げの中で買残が増えた・取組が重い・買い長を一言に（4週あいているので1週の急増は数えない）", sorted(n["k"] for n in m["notes"]), ["days", "long", "trap"])
    check("1週で買残 +30% 以上は急増",
          [n["k"] for n in SU.margin_notes({"buy": 13000, "buy_chg": 3000})], ["jump"])
    check("警告は研究で前半・後半とも弱かった1週の急増だけ。向きがそろわない形・未確認の形は情報", {n["k"]: n["tone"] for n in m["notes"]},
          {"days": "info", "long": "info", "trap": "info"})
    check("一言に研究の値（勝った割合 前半／後半と全体）を添える", "51／52%（全体 57／54%）" in SU.margin_notes({"buy": 13000, "buy_chg": 3000})[0]["t"], True)
    check("信用倍率 0.8 倍は売り長", [n["k"] for n in SU.margin_notes({"ratio": 0.8})], ["short"])

    calls = []

    def fake(code):
        calls.append(code)
        return [{"date": "2026-10-02", "buy": 1000, "sell": 500}] if code != "0002" else []
    ms = {}
    got = margin_update(ms, ["0001", "0002", "0003"], {"0001"}, fake, "2026-10-10", limit=2)
    check("取り直しは上限まで。表が無い銘柄も取りに行った日を残す", (got, calls, ms["stocks"]["0002"]["fetched"]),
          ((1, 2, False), ["0001", "0002"], "2026-10-10"))
    calls.clear()
    blocked = margin_update({}, [f"{k:04d}" for k in range(10)], set(), lambda c: calls.append(c), "2026-10-10", give_up=3)
    check("届かない応答が3回続いたら打ち切る（遮断されたまま叩き続けない）", (blocked, len(calls)), ((0, 3, True), 3))

    sup, jk, mg = SU.block(dates, stocks, ms)
    check("block(verify=False) は検証を数え直さない", SU.block(dates, stocks, ms, verify=False)[0]["verify"], None)

    # 大引の最後: 信用残を取り直して thermo.json の mg・supply を書き直す（ファイルは差し替えて試す）
    import dashboard.thermo_run as TR
    files = {TR.THERMO_PATH: {"stocks": {"0001": {"n": "A", "jk": {"above": 60.0}, "sw": {"tv": 50}}, "0002": {"n": "B", "sw": {"tv": 80}}},
                              "swing": {"orders": [{"code": "0001"}]}, "supply": {"n": 2, "verify": {"x": 1}}},
             TR.MARGIN_PATH: {}}
    saved = {}
    orig = (TR._read, TR._write, TR.bars_mod.load_ohlc, TR.store.load_watchlist)
    TR._read = lambda path, default: files.get(path, default)
    TR._write = lambda path, data, indent=None: saved.__setitem__(path, data)
    TR.bars_mod.load_ohlc = lambda: {"dates": dates, "stocks": {}}
    TR.store.load_watchlist = lambda: {"codes": ["0002"]}
    try:
        seen = []
        br = TR.refresh_margin(date(2026, 10, 9), {"indices": {"nikkei": {"close": 1}}},
                               fetch_margin=lambda c: seen.append(c) or [{"date": "2026-10-02", "buy": 3000, "sell": 1000}])
        skip = TR.refresh_margin(date(2026, 10, 12), {"indices": {"nikkei": {"close": 1, "stale": True}}}, fetch_margin=lambda c: 1 / 0)
    finally:
        TR._read, TR._write, TR.bars_mod.load_ohlc, TR.store.load_watchlist = orig
    th2 = saved.get(TR.THERMO_PATH) or {}
    check("取りに行く順: ウォッチ → 注文 → 売買代金の大きい順", seen, ["0002", "0001"])
    check("thermo.json の銘柄に mg、supply の数を差し替え、検証は残す",
          ((th2["stocks"]["0001"].get("mg") or {}).get("buy"), th2["supply"]["n_margin"], th2["supply"]["verify"]), (3000, 2, {"x": 1}))
    check("要約: 注文の銘柄（しこり・信用残）", [x["code"] for x in br["orders"]], ["0001"])
    check("休場日は取りに行かない", skip, None)
    check("block: しこりと信用残の数", (sup["n"], sup["n_margin"], sup["margin_asof"]), (25, 1, "2026-10-02"))
    br = _supply_brief({**sup, "watch": [{"code": "0001"}]}, {"0001": {"n": "A", "mg": mg["0001"]}}, ["0001", "0001"])
    check("Routine の要約: ウォッチと注文（重複しない）", (len(br["watch"]), len(br["orders"]), br["watch"][0]["mg"]["buy"]), (1, 1, 1000))


def _xlsx(sheets: list[list[list]]) -> bytes:
    """テスト用の最小の xlsx（インライン文字列）を作る。"""
    import io
    import zipfile
    from xml.sax.saxutils import escape

    def ref(r, c):
        name = ""
        c += 1
        while c:
            c, m = divmod(c - 1, 26)
            name = chr(65 + m) + name
        return f"{name}{r + 1}"
    buf = io.BytesIO()
    z = zipfile.ZipFile(buf, "w")
    z.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets>'
               + "".join(f'<sheet name="s{i}" sheetId="{i + 1}"/>' for i in range(len(sheets))) + "</sheets></workbook>")
    for i, rows in enumerate(sheets):
        xml = ['<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>']
        for r, row in enumerate(rows):
            xml.append(f'<row r="{r + 1}">')
            for c, v in enumerate(row):
                if v is None:
                    continue
                if isinstance(v, (int, float)):
                    xml.append(f'<c r="{ref(r, c)}"><v>{v}</v></c>')
                else:
                    xml.append(f'<c r="{ref(r, c)}" t="inlineStr"><is><t>{escape(str(v))}</t></is></c>')
            xml.append("</row>")
        xml.append("</sheetData></worksheet>")
        z.writestr(f"xl/worksheets/sheet{i + 1}.xml", "".join(xml))
    z.close()
    return buf.getvalue()


def test_phase():
    import random

    from dashboard import phase as PH
    from dashboard.sources import jpx

    print("\n[局面と対処・JPX の需給]")
    # JPX 信用取引現在高（2026-10-09 の実物の行の並び。列 [4]=売残 [6]=買残、株数の次の行が金額）
    blob = _xlsx([[["x"]], [
        [None, "46304.0"],
        [None, None, None, None, "二市場", None, None, None, "東京"],
        [None, "制度信用取引残高", "自己", "株数Shs.", "76217.0", "-3701.0", "1590.0", "495.0"],
        [None, "信用取引残高合計\nTotal Outstanding Margin Trading", None, "株数Shs.", "366905.0", "12518.0", "3830621.0", "65049.0"],
        [None, None, None, "金額Val.", "762053.0", "11327.0", "6708057.0", "184505.0"],
    ]])
    check("信用残: 合計の行の金額・株数", jpx.parse_margin(blob, "20261009"),
          {"date": "2026-10-09", "sell_sh": 366905.0, "sell": 762053.0, "buy_sh": 3830621.0, "buy": 6708057.0})
    check("信用残: 表が無ければ None", jpx.parse_margin(_xlsx([[["a", "b"]]]), "20261009"), None)
    # 投資部門別（見出し3段。海外投資家は法人＋個人、個人は現金＋信用。値は千円 → 億円）
    def blk(sell, buy):
        return [sell, buy, buy - sell, sell + buy]
    head = [["投資部門別"], [None, None, None, "自己", None, None, None, None, None, None, None, "委託"],
            [None, None, None, "自己", None, None, None, None, None, None, None, "個人", None, None, None, None, None, None, None,
             "海外投資家", None, None, None, None, None, None, None, "証券会社", None, None, None, "法人"],
            [None, None, None, "現金", None, None, None, "信用", None, None, None, "現金", None, None, None, "信用", None, None, None,
             "法人", None, None, None, "個人", None, None, None, "証券会社", None, None, None, "投資信託", None, None, None, "事業法人", None, None, None, "金融機関"],
            [None, None, None, None, None, None, None, None, None, None, None, None, None, None, None, None, None, None, None,
             None, None, None, None, None, None, None, None, None, None, None, None, None, None, None, None, None, None, None, None,
             "生保・損保", None, None, None, "信託銀行"],
            ["年月週", "市場", "株数／金額"]]
    vals = blk(100, 50) + blk(10, 0) + blk(200, 100) + blk(0, 300) + blk(1000, 2000) + blk(5, 7) + blk(0, 0) + blk(40, 10) + blk(0, 60) + blk(0, 0) + blk(80, 20)
    vals = [v * 100000 for v in vals]
    rows = head + [["2026101", "東証プライム\nTSE Prime Market", "株数 Shares"] + [0] * len(vals),
                   [None, None, "金額 Value"] + vals]
    got = jpx.parse_investors(_xlsx([rows]), "20261005", "20261009")
    check("投資部門別: 海外＝法人＋個人・個人＝現金＋信用・自己＝現金＋信用・信託銀行（億円）",
          {k: got.get(k) for k in ("foreign", "indiv", "prop", "trust", "fund", "corp")} if got else None,
          {"foreign": 1002.0, "indiv": 200.0, "prop": -60.0, "trust": -60.0, "fund": -30.0, "corp": 60.0})

    # 局面: 合成の日経（緩やかな上げ）に、急落 → 翌日反発 を置く
    random.seed(1)
    rows, c = [], 10000.0
    from datetime import date, timedelta
    d0 = date(2000, 1, 3)
    days = []
    while len(days) < 400:
        if d0.weekday() < 5:
            days.append(d0.isoformat())
        d0 += timedelta(days=1)
    for i, d in enumerate(days):
        r = 0.001 + random.uniform(-0.008, 0.008)
        if i in (300, 350):
            r = -0.05                                   # 急落
        if i in (301, 351):
            r = 0.01                                    # 翌日の反発
        o = c
        c = c * (1 + r)
        rows.append([d, o, max(o, c) * 1.002, min(o, c) * 0.998, c])
    spx = [[d, 100.0 + i * 0.01 - (2.0 if i >= 351 else 0)] for i, d in enumerate(days)]   # 反発の日（351）の夜に約 −2%
    S = PH.Series(rows, spx)
    check("急落の判定（−5%）", (PH.is_crash(S, 300), PH.is_crash(S, 299)), (True, False))
    check("翌日の反発", PH.is_rebound(S, 301), True)
    check("反発の夜の米国（351の夜に 103.5 → 101.5 で −1.9%）", round(S.us_after(351), 1), -1.9)
    ev = PH.events(S, PH.PATTERNS["failed"][0])
    check("急落→反発→米国安 の出来事は 351 の1回", [S.d[i] for i in ev], [days[351]])
    cut = PH.Series(rows[:302], spx)
    st = cut and PH.state(cut, None)
    check("大引: 反発の日は primary=rebound、米国はまだ", (st["primary"], st["us"], st["crash"]["days"]), ("rebound", None, 1))
    st2 = PH.state(cut, -1.5)
    check("寄り前: 米国 −1.5% なら failed", (st2["primary"], "failed" in st2["keys"]), ("failed", True))
    check("寄り前: 米国 +0.8% なら反発のまま（rebound_up）", ("rebound_up" in PH.state(cut, 0.8)["keys"], PH.state(cut, 0.8)["primary"]), (True, "rebound"))
    lad = {x["key"]: x["price"] for x in PH.ladder(cut)}
    check("はしご: 急落の値段 = 引け × 0.97", lad["crash"], int(round(cut.c[-1] * 0.97)))
    s24 = sum(cut.c[-24:])
    x = lad["extended"]
    check("はしご: 伸びすぎの値段で引けると 25日線 +8% ちょうど", round((x / ((s24 + x) / 25) - 1) * 100, 1), 8.0)
    # 答え合わせ: 記録して、あとの日足で実際を埋める
    log = PH.log_update([], cut, st, {"rebound": {"all": {"n": 5, "r20": 1.0}}}, record=True)
    check("答え合わせ: 局面の日を1件記録", (len(log), log[0]["key"], log[0]["expect"]["n"]), (1, "rebound", 5))
    log = PH.log_update(log, PH.Series(rows[:330], spx), None, None, record=False)
    a = log[0]["actual"]
    check("答え合わせ: 翌朝の窓・5日後・20日後が埋まる", all(k in a for k in ("gap", "r5", "r20", "low_broken")), True)
    check("平常の日は記録しない", len(PH.log_update([], cut, {**st, "primary": "normal"}, {}, record=True)), 0)
    # 信用買残の形（1週で −5%以下＝投げ、26週で +25%以上かつ4週で増＝積み上がり）
    mg = [{"date": (date(2020, 1, 3) + timedelta(weeks=k)).isoformat(), "buy": 100 + k, "sell": 10} for k in range(30)]
    check("積み上がり", PH.margin_now(mg)["flags"], ["tsumi"])
    mg[-1]["buy"] = mg[-2]["buy"] * 0.94
    check("投げ（1週で −6%）", "nage" in PH.margin_now(mg)["flags"], True)
    ex = PH.exposure(PH.Series(rows, spx))
    check("口座の出し入れ: 3つのやり方", sorted(ex), ["hold", "trend", "trim"])
    # 長い日足の更新: 大引のクォートで今日を足す（CNBC が取れないとき）
    long = {"n225": [r[:5] for r in rows[:10]], "spx": [x[:2] for x in spx[:10]]}
    pay = {"indices": {"nikkei": {"asof": "2099-01-05", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "stale": False}}}
    PH.update_long(long, pay, "taibike", today="2099-01-05")
    check("長い日足: 大引のクォートで今日を足す", long["n225"][-1], ["2099-01-05", 1, 2, 0.5, 1.5])
    PH.update_long(long, {"indices": {"nikkei": {**pay["indices"]["nikkei"], "asof": "2099-01-06", "stale": True}}}, "taibike", today="2099-01-06")
    check("長い日足: 休場日（stale）は足さない", long["n225"][-1][0], "2099-01-05")


# ==================== 夜間の値動き（DESIGN.md 30章） ====================
def test_overnight():
    print("\n夜間の値動き")
    from datetime import datetime, timedelta, timezone
    from dashboard import analyze, overnight as O
    JST = timezone(timedelta(hours=9))

    q = _quote({"symbol": "NVDA", "last": "180.00", "previous_day_closing": "182.00",
                "ExtendedMktQuote": {"type": "POST_MKT", "last": "169.20", "change": "-10.80",
                                     "last_time": "2026-10-15T18:08:00.000-0400"}})
    check("時間外: 通常取引の終値との差を出し直す", (round(q["ext"]["pct"], 2), q["ext"]["type"]), (-6.0, "POST_MKT"))
    check("時間外が無ければ ext を付けない", "ext" in _quote({"symbol": ".SPX", "last": "7,000"}), False)

    cash = {"change_pct": 0.5, "last_time": "2026-10-15T17:16:00.000-0400"}
    check("先物: 次の取引日のセッション（18:10 ET）は前日比がそのまま引け後",
          O.futures_post({"change_pct": -1.2, "last_time": "2026-10-15T18:10:00.000-0400"}, cash), -1.2)
    check("先物: 引け後〜休止（17:00 ET）は現物のその日の分を除く",
          round(O.futures_post({"change_pct": -0.5, "last_time": "2026-10-15T17:00:00.000-0400"}, cash), 2), -1.0)
    check("先物: 週明けの再開（日曜 18:05 ET）は金曜の清算値からの動き",
          O.futures_post({"change_pct": -2.1, "last_time": "2026-10-18T18:05:00.000-0400"}, cash), -2.1)

    now = datetime(2026, 10, 16, 7, 12, tzinfo=JST)

    def nq(sym, chg, ext, t="2026-10-15T18:08:00.000-0400"):
        return {"symbol": sym, "last": 100.0, "change_pct": chg,
                "ext": {"last": 100 * (1 + ext / 100), "pct": ext, "last_time": t}}
    us = {"spx": {"change_pct": 0.3, "asof": "2026-10-15"}, "ndq": {"change_pct": 0.1, "asof": "2026-10-15"},
          "sox": {"change_pct": -0.9, "asof": "2026-10-15"}}
    fut = O.pick_futures({"@NQ.1": {"symbol": "@NQ.1", "last": 24000, "change_pct": -1.5,
                                    "last_time": "2026-10-15T18:10:00.000-0400"}})
    check("先物は候補の表記のうち返ったものを使う", fut["nq"]["symbol"], "@NQ.1")
    ov = O.collect(fut, {"SPY": nq("SPY", 0.3, -0.9), "SMH": nq("SMH", -1.0, -3.2), "NVDA": nq("NVDA", -1.5, -6.1),
                         "QQQ": nq("QQQ", 0.1, -1.8, "2026-10-13T19:00:00.000-0400")}, us, now, "2026-10-15", 64000.0)
    check("引け後: ETF の時間外を先に、古い時間外（QQQ）は使わず先物で",
          ({k: v["pct"] for k, v in ov["post"].items()}, ov["post"]["ndq"]["src"].startswith("NASDAQ100先物")),
          ({"spx": -0.9, "sox": -3.2, "ndq": -1.5}, True))
    check("米国の夜の合計（終値 + 引け後）", ov["total"], {"spx": -0.6, "ndq": -1.4, "sox": -4.1})
    check("大きく動いた・下げ", (ov["level"], ov["dir"], ov["moved"]), ("big", -1, ["nvda"]))
    ov_hol = O.collect({}, {}, {**us, "spx": {"change_pct": 0.3, "asof": "2026-10-14"}}, now, "2026-10-15", 64000.0)
    check("米国の終値は東京の前の引けより後に終わった分だけ（米国の休場明けは 0）", ov_hol["cash"]["spx"], 0.0)
    check("値段が取れなければ none", ov_hol["level"], "none")
    nk_ok = O.collect(O.pick_futures({"@NK.1": {"symbol": "@NK.1", "last": 63000, "change_pct": -1.0,
                                                "last_time": "2026-10-16T06:50:00.000+0900"}}), {}, us, now, "2026-10-15", 64000.0)
    nk_bad = O.collect(O.pick_futures({"@NK.1": {"symbol": "@NK.1", "last": 420, "change_pct": -1.0,
                                                 "last_time": "2026-10-16T06:50:00.000+0900"}}), {}, us, now, "2026-10-15", 64000.0)
    check("日経平均先物: 前日の終値との差（桁違いの値は使わない）", (nk_ok["nk"]["gap_pct"], nk_bad["nk"]), (-1.56, None))

    hs = O.match_headlines([("海外", [
        {"title": "Nvidia shares slide after hours as DeepSeek unveils new model", "published": "2026-10-16T06:40+09:00", "source": "CNBC"},
        {"title": "生成AIの新モデルで半導体株が時間外で下落", "published": "2026-10-16T05:00+09:00", "source": "ロイター"},
        {"title": "MAINSTREET retail update", "published": "2026-10-16T05:00+09:00", "source": "CNBC"},
        {"title": "エヌビディアが新製品", "published": "2026-10-15T12:00+09:00", "source": "日経"}])],
        O.since_of("2026-10-15", now), now, ["nvda"])
    check("見出し: 動いた銘柄の社名が先、語の途中の AI には当てない、東京の前の引けより前は捨てる",
          [(x["source"], x["names"]) for x in hs], [("CNBC", ["nvda"]), ("ロイター", [])])

    m = O.fit([(x / 10, x / 10 + (x % 7 - 3) / 5, 0.1 + 0.9 * x / 10 + 0.6 * ((x % 7 - 3) / 5)) for x in range(-100, 100)])
    check("回帰: 窓 = a + bm×S&P500 + bs×(SOX − S&P500) を取り戻す",
          (round(m["a"], 3), round(m["bm"], 3), round(m["bs"], 3), round(m["r2"], 3)), (0.1, 0.9, 0.6, 1.0))
    nights = O.us_nights(["2026-10-14", "2026-10-15", "2026-10-16"],
                         {"d": ["2026-10-13", "2026-10-14", "2026-10-15"], "c": [100, 101, 99.99]},
                         {"d": ["2026-10-13", "2026-10-14", "2026-10-15"], "c": [100, 95, 95]})
    check("米国の夜: 東京の朝より前に終わった米国の日付だけ（10/15 の朝は 10/14 の米国）",
          {k: (round(v[0], 2), round(v[1], 2)) for k, v in nights.items()}, {"2026-10-15": (1.0, -5.0), "2026-10-16": (-1.0, 0.0)})

    st = lambda avg, f=60, n=10: {"n": n, "nights": 25, "avg": avg, "win": 90, "worst": -9.0, "fill": f, "signals": 20}
    rs = {"hold": {"shock": {"all": {"n": 9, "nights": 25, "gap": -2, "oc": 0.3, "oc_up": 55, "o5": 2},
                             "first": {"oc": 0.2}, "second": {"oc": 0.4}}, "all": {"all": {"oc": 0.0, "o5": 0.8}}},
          "orders": {"rows": {"shock": {"all": st(3.0), "first": st(2.0), "second": st(4.0)},
                              "other": {"all": st(1.0, 30), "first": st(1.4, 30), "second": st(0.9, 30)},
                              "surge": {"all": st(1.1, 20), "first": st(1.0, 20), "second": st(1.2, 20)}}}}
    pb = O.playbook({"level": "big", "dir": -1}, rs)
    check("対処（下げ）: 前半・後半とも寄りから引けが上なら投げない・注文は取り消さない",
          [(p["who"], p["text"][:12]) for p in pb], [("持ち株", "寄りの成行で慌てて売らな"), ("注文", "押し目買いのルールの指値"), ("買い", "候補・並び順は変えていな")])
    rs["orders"]["rows"]["shock"]["second"] = st(0.5)
    check("対処（下げ）: 片方の半分で負けたら取り消さないとは言わない",
          O.playbook({"level": "big", "dir": -1}, rs)[1]["text"].startswith("押し目買い"), False)
    check("対処: 静かな夜は出さない", O.playbook({"level": "quiet", "dir": -1}, rs), [])
    check("対処（上げ）: 約定しにくいことを数字で", O.playbook({"level": "big", "dir": 1}, rs)[0]["text"][:35],
          "上げの夜の翌朝は買いの指値に届きにくい（約定 20%、ほかの朝 30%")

    io = analyze.implied_open({"spx_pct": 0.3, "sox_pct": -0.9, "usdjpy_pct": 0.0}, 64000.0, None,
                              {"spx": {"pct": -1.0}, "sox": {"pct": -3.0}})
    check("想定オープン: 引け後の動きを同じ係数で足す",
          (round(io["gap_pct"], 3), round(io["close_only_pct"], 3), io["contributions"][-1]["driver"]), (-1.36, -0.06, "SOX の引け後"))
    io_f = analyze.implied_open({"spx_pct": 0.3}, 64000.0, {"last": 63000, "symbol": "@NK.1", "asof": "10/16 06:50"}, None)
    check("想定オープン: 先物があれば先物、モデルは参考に残す", (io_f["method"], round(io_f["model"]["gap_pct"], 3)), ("futures", 0.165))


# ==================== 経済指標（indicators.py。DESIGN.md 31章） ====================
# 2026-10-23〜26 の実物（トレーダーズ・ウェブの短信・一覧・予定と、株探の週の予定）を写したもの
W_PMI = {"title": "【指標】10月米製造業PMI速報値 56.0、予想 55.5ほか", "kind": "result", "url": "u1",
         "published_at": "2026-10-23T22:45",
         "body": "10月米サービス部門PMI速報値 57.9、予想 58.0\n10月米総合PMI速報値 57.6、予想 57.4\n"
                 "※タイトルおよび上記に表示した内容が下記の経済指標の結果です。\n"
                 "10月米製造業購買担当者景気指数（PMI）速報値〔予想 55.5〕 （前回発表値 55.9）\n"
                 "10月米サービス部門購買担当者景気指数（PMI）速報値〔予想 58.0〕 （前回発表値 58.8）\n"
                 "10月米総合購買担当者景気指数（PMI）速報値〔予想 57.4〕 （前回発表値 58.4）"}
W_CA = {"title": "【指標】8月カナダ小売売上高（前月比） +1.2％、予想 +1.3％ほか", "kind": "result", "url": "u2",
        "published_at": "2026-10-23T21:31",
        "body": "8月カナダ小売売上高（自動車を除く、前月比） +1.2％、予想 +1.1％\n※タイトルおよび上記に表示した内容が下記の経済指標の結果です。\n"
                "8月カナダ小売売上高（前月比）〔予想 +1.3％〕 （前回発表値 -0.8％・改）\n"
                "8月カナダ小売売上高（自動車を除く、前月比）〔予想 +1.1％〕 （前回発表値 -0.8％・改）"}
W_JP = {"title": "【指標】8月景気先行指数・改定値 118.0、前回 118.0ほか", "kind": "result", "url": "u3",
        "published_at": "2026-10-26T14:00",
        "body": "8月景気一致指数・改定値 118.8、前回 118.7\n※タイトルおよび上記に表示した内容が下記の経済指標の結果です。\n"
                "8月景気先行指数・改定値〔予想 -〕 （前回発表値 118.0）\n8月景気一致指数・改定値〔予想 -〕 （前回発表値 118.7）"}
W_SCHED = {"title": "【指標発表予定】22:45　10月米製造業PMI速報値など", "kind": "schedule", "url": "u4",
           "published_at": "2026-10-23T22:30",
           "body": "○22:45　10月米製造業購買担当者景気指数（PMI）速報値\n前回値　55.9\n予想　　55.5\n重要度　中\n"
                   "○22:45　10月米サービス部門購買担当者景気指数（PMI）速報値\n前回値　58.8\n予想　　58.0\n重要度　中"}
A_EVENTS = {"headline": "26日のイベントスケジュール（時間は日本時間）", "url": "x1",
            "body": "＜国内＞\n○14:00　◇　8月景気動向指数改定値\n＜海外＞\n○18:00　◎　10月独Ifo企業景況感指数（予想：89.9）\n"
                    "○27日02:00　◎　米財務省、2年債入札\n○ニュージーランド（労働の日）、休場\n※重要度、高は☆、中は◎、低◇とする。"}
A_LIST = {"headline": "欧米市場の主な経済指標・23日", "url": "x2",
          "body": "＜発表値＞　　　＜前回発表値＞\n9月英小売売上高（自動車燃料含む）\n（前月比）　 　▲0.4％　　　　　0.7％・改\n"
                  "10月米製造業購買担当者景気指数（PMI）速報値\n56.0　　　　　　　55.9\nロシア中銀、政策金利\n14.00％で据え置き　　　14.00％\n"
                  "※改は改定値、▲はマイナスを表す。"}
A_WEEK = {"headline": "今週の【重要イベント】FOMC、米個人所得、日銀金融政策決定会合 (10月26日～11月1日)", "url": "k1",
          "body": "―――――――――――――――――――10月27日 (火) ――\n◆国内経済\n・9月企業向けサービス価格指数 (8:50)\n◆国際経済ｅｔｃ\n"
                  "★FOMC (米連邦公開市場委員会) 1日目\n★米国10月コンファレンスボード消費者信頼感指数 (23:00)\n【海外決算】\n"
                  "[米]ビザ、コカ・コーラ/[欧]NXPセミコンダクターズ\n"
                  "―――――――――――――――――――10月28日 (水) ――\n◆国際経済ｅｔｃ\n★FOMC (米連邦公開市場委員会) 、終了後に政策金利を発表 (29日3:00)\n"
                  "【海外決算】\n[米]★アルファベット、★マイクロソフト、GEベルノバ\n◆新規上場、市場変更 など\n〇ＧＡ　ｔｅｃｈｎｏｌｏｇｉｅｓ<3491>：東証Ｇ→東証Ｐ"}


def test_indicators():
    from datetime import datetime, timedelta, timezone
    from dashboard import indicators as I
    print("経済指標（結果・予想・前回・向き・予定・反応）")
    JST = timezone(timedelta(hours=9))
    now = datetime(2026, 10, 26, 16, 45, tzinfo=JST)
    pmi = I.parse_result_wire(W_PMI)
    check("短信: 表題と本文の頭の3本を読む", [(r["name"], r["actual"], r["forecast"], r["prior"]) for r in pmi],
          [("10月米製造業PMI速報値", "56.0", "55.5", "55.9"), ("10月米サービス部門PMI速報値", "57.9", "58.0", "58.8"),
           ("10月米総合PMI速報値", "57.6", "57.4", "58.4")])
    check("短信: 上振れ・下振れと向き（PMI は景気）", [(r["surprise"], r["tone"], r["country"], r["at"]) for r in pmi],
          [("up", "strong", "米", "2026-10-23T22:45"), ("down", "weak", "米", "2026-10-23T22:45"), ("up", "strong", "米", "2026-10-23T22:45")])
    ca = I.parse_result_wire(W_CA)
    check("短信: カナダの小売・前回は改定・発表時刻は5分に丸める", [(r["country"], r["actual"], r["prior"], r["revised"], r["at"]) for r in ca],
          [("カナダ", "+1.2%", "-0.8%", True, "2026-10-23T21:30"), ("カナダ", "+1.2%", "-0.8%", True, "2026-10-23T21:30")])
    jp = I.parse_result_wire(W_JP)
    check("短信: 予想の無い国内の指標（前回と並ぶ・向きは付けない）", [(r["country"], r["forecast"], r["prior"], r["surprise"]) for r in jp],
          [("日本", None, "118.0", None), ("日本", None, "118.7", None)])
    pol = I.parse_result_wire({"title": "【指標】ロシア中銀、政策金利を14.00％で据え置き　予想通り", "url": "u", "published_at": "2026-10-23T19:30"})
    fomc = I.parse_policy("FOMC、FFレート誘導目標3.75-4.00％に引き上げ、 予想通り", "2026-09-17T03:00", {})
    check("政策金利: 中銀・据え置き・予想通り", (pol[0]["country"], pol[0]["actual"], pol[0]["decision"], pol[0]["surprise"]),
          ("ロシア", "14.00%", "据え置き", "inline"))
    check("政策金利: FOMC の誘導目標の幅", (fomc["country"], fomc["actual"], fomc["decision"]), ("米", "3.75-4.00%", "引き上げ"))
    check("国・地域の判定", [I.country_of(x) for x in ("前週分の米新規失業保険申請件数", "7-9月期中国GDP（前期比）", "5－7月英失業率（ILO方式）",
                                                    "10月ユーロ圏製造業PMI速報値", "9月全国CPI（生鮮食料品除く総合、前年比）", "日銀短観（9月調査）大企業製造業・業況判断DI",
                                                    "4-6月期NZ・GDP（前期比）", "英中銀MPC")],
          ["米", "中国", "英", "ユーロ圏", "日本", "日本", "NZ", "英"])
    check("向きの表（物価・失業・政策を先に）", [I.classify(x) for x in ("9月米PCEデフレーター（前年比）", "9月米個人消費支出", "6－8月英失業率", "9月米CPI",
                                                               "FOMC FFレート誘導目標", "7月米貿易収支", "8月米非農業部門雇用者数変化")],
          ["inflation", "growth", "labor_inv", "inflation", "policy", "other", "growth"])
    check("失業率の上振れは景気が弱い方向・物価の下振れは物価が低い方向", (I.tone_of("labor_inv", "up"), I.tone_of("inflation", "down")), ("weak", "cool"))
    check("数の読み", [I.to_num(x) for x in ("+1.2％", "▲0.4％", "±0.0％", "19.4万件", "-886億ドル", "3.75-4.00％", "なし")],
          [1.2, -0.4, 0.0, 19.4, -886.0, 4.0, None])
    sch = I.parse_schedule_wire(W_SCHED)
    check("予定の短信: 時刻・予想・前回値・重要度", [(s["at"], s["forecast"], s["prior"], s["imp"]) for s in sch],
          [("2026-10-23T22:45", "55.5", "55.9", "中"), ("2026-10-23T22:45", "58.0", "58.8", "中")])
    ev = I.parse_event_schedule(A_EVENTS, now)
    check("イベントスケジュール: 翌日の時刻・重要度・予想・休場の行",
          [(e.get("at"), e.get("imp"), e.get("forecast"), bool(e.get("note"))) for e in ev],
          [("2026-10-26T14:00", "低", None, False), ("2026-10-26T18:00", "中", "89.9", False), ("2026-10-27T02:00", "中", None, False),
           (None, None, None, True)])
    lst = I.parse_result_list(A_LIST, now)
    check("主な経済指標の一覧: 名前＋型・▲・改定・政策金利", [(r["name"], r["actual"], r["prior"], r["revised"], r.get("decision")) for r in lst],
          [("9月英小売売上高(自動車燃料含む)(前月比)", "-0.4%", "0.7%", True, None),
           ("10月米製造業購買担当者景気指数(PMI)速報値", "56.0", "55.9", False, None), ("ロシア中銀、政策金利", "14.00%", "14.00%", False, "据え置き")])
    hist = I.update({}, {"wire_bodies": [W_PMI, W_CA, W_JP, W_SCHED], "macro_articles": [A_EVENTS, A_LIST]}, [A_WEEK], now)
    names = sorted(r["name"] for r in hist["rows"].values())
    check("一覧の指標は、同じ日に短信の記録があれば重ねない（英小売とロシアだけ足す）",
          [n for n in names if "PMI" in n or "小売" in n or "ロシア" in n],
          ["10月米サービス部門PMI速報値", "10月米総合PMI速報値", "10月米製造業PMI速報値", "8月カナダ小売売上高(前月比)",
           "8月カナダ小売売上高(自動車を除く、前月比)", "9月英小売売上高(自動車燃料含む)(前月比)", "ロシア中銀、政策金利"])
    man = next(r for r in hist["rows"].values() if r["name"] == "10月米製造業PMI速報値")
    check("予定と突き合わせて重要度を付ける", man.get("imp"), "中")
    check("読んだ短信は seen に残す（次から本文を読み直さない）", sorted(I.known_urls(hist)), ["u1", "u2", "u3", "u4"])
    wk = hist.get("week") or {}
    check("株探の週の予定: 日付・★・時刻・★の海外決算だけ", [(d["date"], [(i["star"], i["name"][:12], i.get("time")) for i in d["items"]]) for d in wk.get("days") or []],
          [("2026-10-27", [(False, "9月企業向けサービス価格", "8:50"), (True, "FOMC (米連邦公開市", None), (True, "米国10月コンファレンス", "23:00")]),
           ("2026-10-28", [(True, "FOMC (米連邦公開市", "29日3:00"), (True, "[米] アルファベット、", None)])])
    # 反応: 22:45 にドル円が 0.3円跳ねた（ふだんの15分は 0.01円ほど）
    T = int(datetime(2026, 10, 23, 22, 45, tzinfo=JST).timestamp())
    bars = []
    for day in range(12, -1, -1):
        base = T - day * 86400
        for k in range(-30, 30):
            t = base + k * 300
            px = 150.0 + (0.01 if k % 2 else 0.0) + (0.3 if day == 0 and k >= 0 else 0.0)
            bars.append((t, px, px, px, px))
    bars.sort()
    rx = I.react_at("2026-10-23T22:45", {"usdjpy": bars}, now)
    check("反応: 発表時刻の値から15分後・60分後と、ふだんの倍率", (rx["moves"]["usdjpy"]["d15"], rx["level"], rx["moves"]["usdjpy"]["ratio"] >= 3),
          (0.29, "big", True))
    check("反応: 15分後がまだなら測らない", I.react_at("2026-10-26T16:40", {"usdjpy": bars}, now), None)
    hist["react"] = {"2026-10-23T22:45": rx}
    since, until = I.windows("preopen", datetime(2026, 10, 26, 7, 10, tzinfo=JST), "2026-10-23")
    v = I.view(hist, "preopen", datetime(2026, 10, 26, 7, 10, tzinfo=JST), since, until)
    check("寄り前の窓: 前営業日の引けから、予定は今からの分（結果が出た 14:00 の景気動向指数は外す）",
          (since, [s["name"] for s in v["schedule"] if not s.get("note")][:2]), ("2026-10-23T15:30", ["10月独Ifo企業景況感指数", "米財務省、2年債入札"]))
    check("見出し: 主要国の上振れ・下振れと向き、反応が大きかった時刻",
          v["headline"].startswith("米3本（上振れ2・下振れ1｜景気 強2・弱1）") and "22:45" in v["headline"], True)
    st = I.stats(hist, now)
    check("記録: 時刻ごとに向きをまとめ（強2・弱1 → 強い方向）、15分の動きを数える", [(r["tone"], r["n"]) for r in st["rows"]][:2], [("strong", 1), ("weak", 0)])
    check("要約の行: 結果・予想・前回と向き", any("10月米製造業PMI速報値 56.0（予想 55.5） 前回55.9 重要度中［上振れ・景気が強い方向］" in x
                                         for x in I.lines_for_brief(v)), True)


def test_attrib():
    from datetime import datetime, timedelta, timezone
    from dashboard import attrib as A
    from dashboard.sources.nikkei225 import parse_weights
    print("値動きの分解（寄与度・時間の流れ・大きく動いた時間）")
    JST = timezone(timedelta(hours=9))
    body = ("26日の日経平均株価は前週末比503.51円（-0.80％）安の6万2189.65円と3日続落し取引を終了した。 "
            "日経平均マイナス寄与度は274円の押し下げでアドテスト<6857>がトップ。以下、東エレク<8035>が175.97円、ファストリ<9983>が153.72円と並んだ。 "
            "プラス寄与度トップは豊田通商<8015>で、日経平均を20.23円押し上げ。次いで三菱商<8058>が19.72円と続いた。 業種別では33業種中22業種が値上がり。")
    check("株探の寄与度（下げの日）", A.parse_contrib_text(body),
          {"6857": -274.0, "8035": -175.97, "9983": -153.72, "8015": 20.23, "8058": 19.72})
    up = ("日経平均プラス寄与度は310円の押し上げでアドテスト<6857>がトップ。以下、東エレク<8035>が120.5円と並んだ。 "
          "マイナス寄与度トップはファストリ<9983>で、日経平均を30.1円押し下げ。次いでＫＤＤＩ<9433>が5.2円と続いた。")
    check("株探の寄与度（上げの日・順序が逆）", A.parse_contrib_text(up), {"6857": 310.0, "8035": 120.5, "9983": -30.1, "9433": -5.2})
    arts = [{"headline": "15時の日経平均は271円安の6万2421円、アドテストが239.48円押し下げ", "timestamp": "15:01", "body": body},
            {"headline": "日経平均26日大引け＝3日続落、503円安の6万2189円", "timestamp": "15:32", "body": body, "url": "k"}]
    check("大引は大引けの記事だけ（毎時の記事は使わない）", (A.kabutan_contrib(arts, "taibike") or {}).get("at"), "15:32")
    check("前場は前引けの記事が無ければ使わない", A.kabutan_contrib(arts, "zenba"), None)
    csv = ("日付,コード,社名,業種,セクター,ウエート\n" + "\n".join(f'"2026/09/30","{1000 + i}","社{i}","業{i % 3}","x","{0.44:.4f}%"' for i in range(220))
           + '\n"本資料は日経の著作物であり…"\n')
    w = parse_weights(csv.encode("cp932"))
    check("ウエートの CSV（Shift_JIS・注記の行は捨てる）", (w["date"], len(w["rows"]), w["rows"][0]["weight"]), ("2026-09-30", 220, 0.44))
    # 合成の指数: 株価 = 100、係数はウエート ∝ 係数 × 株価。指数の前日比をちょうど寄与の合計にする
    bars = {"dates": ["2026-09-30"], "stocks": {r["code"]: [100.0] for r in w["rows"]}}
    f = A.factors(w, bars)
    cons = [{"code": r["code"], "name": r["name"], "sector": r["sector"], "price": 101.0 if i < 10 else 100.0, "change": 1.0 if i < 10 else 0.0,
             "change_pct": 1.0 if i < 10 else 0.0} for i, r in enumerate(w["rows"])]
    idx = {"close": 22000.0 * (1 + 10 / 22000), "change": 22000.0 * 10 / 22000}    # 10銘柄が +1% → 指数は +10/220 %
    c = A.contrib(cons, idx, f, None)
    check("寄与度の合計 = 指数の前日比（係数が正しければ誤差 0）", (round(c["sum"], 1), c["residual"]), (round(idx["change"], 1), 0.0))
    check("上位3銘柄と残り", (c["top3"]["rest_n"], round(c["top3"]["yen"] + c["top3"]["rest"], 1)), (217, round(idx["change"], 1)))
    kab = {"rows": {"1000": round(next(r for r in c["pos"] if r["code"] == "1000")["yen"] * 1.1, 2)}}
    c2 = A.contrib(cons, idx, f, kab)
    r1000 = next(r for r in c2["pos"] if r["code"] == "1000")
    check("株探の公表値がある銘柄はその値（出所の印）", (r1000["src"], r1000["yen"]), ("kabutan", kab["rows"]["1000"]))
    cal = A.update_calib({}, [dict(r1000, est=10.0, yen=9.0)], "2026-09-30", "2026-10-26")
    check("株探との比を記録し、係数を直す（キャップ調整のずれ）", (cal["ratio"]["1000"]["r"], round(A.calibrated(f, cal, "2026-09-30")["1000"] / f["1000"], 2),
                                                round(A.calibrated(f, cal, "2026-10-30")["1000"] / f["1000"], 2)), (0.9, 0.9, 1.0))
    # 時間の流れ: 前日 100 → 寄り 99 → 前引け 98.5 → 後場寄り 98.7 → 引け 99.2
    day = "2026-10-26"
    def t(hm):
        return int(datetime.fromisoformat(f"{day}T{hm}").replace(tzinfo=JST).timestamp())
    nk5 = []
    px = 99.0
    for m in range(0, 150, 5):
        o = px
        px = 99.0 - 0.5 * (m / 145) if m < 60 else 98.7 - 0.2 * ((m - 60) / 85)
        nk5.append((t(f"{9 + (m // 60):02d}:{m % 60:02d}"), o, max(o, px), min(o, px), px))
    nk5[-1] = (nk5[-1][0], nk5[-1][1], nk5[-1][2], min(nk5[-1][3], 98.5), 98.5)
    px = 98.7
    for m in range(0, 180, 5):
        o = px
        px = 98.7 + 0.5 * (m / 175)
        nk5.append((t(f"{12 + (30 + m) // 60:02d}:{(30 + m) % 60:02d}"), o, max(o, px), min(o, px), px))
    path = A.session_path(nk5, day, 100.0, 99.2, "taibike")
    check("時間の流れ: 窓・前場・昼休み・後場", [(g["key"], g["yen"]) for g in path["legs"]], [("gap", -1.0), ("am", -0.5), ("lunch", 0.2), ("pm", 0.5)])
    jump = [(t(f"10:{m:02d}"), 100.0, 100.0, 100.0, 100.0) for m in range(0, 30, 5)]
    jump += [(t(f"10:{m:02d}"), 100.0 - (m - 25) * 0.12, 100.0, 99.0, 100.0 - (m - 25) * 0.12) for m in range(30, 50, 5)]
    sw = A.swings(jump, day, "zenba")
    check("大きく動いた時間: 0.3% 以上の区間を、重ならないように大きい順", [(s["from_t"], s["to_t"]) for s in sw][:1], [("10:20", "10:50")])
    ev = A.events_for(day, {"headlines": [{"published": f"{day}T09:12+09:00", "title": "〔東京株式〕下落＝米国株安で", "source": "時事通信"},
                                          {"published": f"{day}T09:14+09:00", "title": "米半導体大手、売上見通しを下方修正", "source": "ロイター"}]},
                      {}, [{"time": "09:15", "code": "1000", "name": "社0", "category": "業績予想の修正"}], [], {"1000"})
    s0 = {"t0": t("09:10"), "t1": t("09:25")}
    A.attach_events([s0], ev)
    check("同じ時間の出来事: 開示を先に、相場そのものを伝える定時の記事は後ろ", [e["kind"] for e in s0["events"]], ["開示", "報道", "報道"])
    check("定時の記事は最後", s0["events"][-1]["text"].startswith("時事通信: 〔東京株式〕"), True)


def test_technical():
    """テクニカル（DESIGN.md 37章）: 指標の計算・形の判定・節目・市場の内部・財務省の週次・日銀と FOMC の日程。"""
    print("\n[テクニカル・一次情報]")
    import math
    from dashboard import macro_flow, technical as T
    from dashboard.sources import official as O
    # 上げ続けて最後に急落する系列: 上昇の並び → 最後は −2σ 割れ・RSI 低下
    rows, p = [], 1000.0
    for i in range(400):
        p *= 1.003 + (0.004 * math.sin(i / 9) if i < 300 else 0)
        rows.append([f"D{i:04d}", p, p * 1.01, p * 0.99, p])
    for k in range(3):
        p *= 0.94
        rows.append([f"D{400 + k:04d}", p * 1.05, p * 1.06, p, p])
    S = T.Ind(rows)
    check("RSI は 0〜100", all(0 <= v <= 100 for v in S.rsi if v is not None), True)
    check("急落で RSI が30未満", S.rsi[-1] < 30, True)
    check("急落で −2σ を下回る", S.c[-1] < S.bb_lo[-1], True)
    check("上げの途中は上昇の並び", S.order(390), "up")
    check("雲は26日前の先行スパン", (S.cloud_top[300], S.cloud_bot[300]) ==
          (max(S.span_a[274], S.span_b[274]), min(S.span_a[274], S.span_b[274])), True)
    out = T.build({"n225": rows})
    st = out["state"]
    check("見出しに線と雲とRSI", out["headline"], "日経は200日線の上・雲の下。RSI 17（売られすぎの域）")
    check("節目は高い順・今の値の ±12%", all(a["price"] >= b["price"] for a, b in zip(out["levels"], out["levels"][1:]))
          and all(abs(x["dist"]) <= T.LEVEL_RANGE for x in out["levels"]), True)
    check("いまの形に −2σ割れ", "bb_lo" in [a["key"] for a in out["active"]], True)
    check("形の数", len(out["research"]["signals"]), len(T.SIGNALS))
    check("先の雲は26日分", len(st["ahead"]), T.ICHI_K)
    check("図は130日", len(out["chart"]["c"]), T.CHART_DAYS)
    # 市場の内部: 3銘柄 × 300日（上げ・下げ・横ばい）
    n = 300
    ohlc = {"dates": [f"D{i:04d}" for i in range(n)], "stocks": {}}
    for j, g in enumerate((1.003, 0.997, 0.995)):
        for k in range(10):
            c = 100.0
            rws = []
            for i in range(n):
                c *= g * (1 + 0.001 * ((i + k) % 3 - 1))
                rws.append([c, c, c, c, 100])
            ohlc["stocks"][f"{j}{k:03d}"] = rws
    br = T.breadth(ohlc)
    check("市場の内部は数えられない（50銘柄未満）", br, None)
    for j in range(3):
        for k in range(10, 20):
            ohlc["stocks"][f"{j}{k:03d}"] = ohlc["stocks"][f"{j}{k - 10:03d}"]
    br = T.breadth(ohlc)
    check("25日線の上は上げの銘柄（1/3）", br["p25"], 33)
    check("新高値は上げの銘柄・新安値は下げの銘柄", (br["nh"], br["nl"]), (20, 40))
    # 財務省の週次（Shift_JIS・全角の数字。年をまたぐ週）
    csv_text = ("期間,a\n"
                "2025．12．28〜 1．3,\"1,000 \",\"900 \",100 ,1,1,50 ,0,0,0,0,0,\"5,000 \",\"5,200 \",\"-200 \",1,1,300 ,0,0,0,0,0\n"
                "2026．1．4〜1．10,1,1,-5 ,1,1,-7 ,0,0,0,0,0,10,4,6 ,1,1,9 ,0,0,0,0,0\n")
    mw = O.parse_mof_week(csv_text)
    check("財務省の週次: 年をまたぐ週の終わり", mw[0]["end"], "2026-01-03")
    check("財務省の週次: 列", (mw[0]["nr_stock"], mw[0]["nr_bond"], mw[0]["res_stock"], mw[0]["res_bond"]), (-200.0, 300.0, 100.0, 50.0))
    check("財務省の週次: 2週", len(mw), 2)
    boj = O.parse_boj("<h3>2026年</h3><table><caption>2026年 表 2026年 金融政策決定会合</caption><tr><td>1月22日（木）・23日（金）</td></tr>"
                      "<tr><td>4月30日（木）・5月1日（金）</td></tr></table>")
    check("日銀の会合", boj, [{"start": "2026-01-22", "end": "2026-01-23"}, {"start": "2026-04-30", "end": "2026-05-01"}])
    fomc = O.parse_fomc("<h4>2024 FOMC Meetings</h4><p>April/May 30-1</p><p>June 11-12*</p><h4>2025 FOMC Meetings</h4><p>January 28-29</p>")
    check("FOMC の日程（月をまたぐ回・見通しの印）", [(x["start"], x["end"], x["sep"]) for x in fomc],
          [("2024-04-30", "2024-05-01", False), ("2024-06-11", "2024-06-12", True), ("2025-01-28", "2025-01-29", False)])
    mv = macro_flow.meetings_view({"boj": boj, "fomc": fomc}, "2026-01-20")
    check("次の日銀はあと3日", (mv["boj"]["end"], mv["boj"]["days"]), ("2026-01-23", 3))
    check("FOMC が先に無ければ出さない", "fomc" in mv, False)


def test_primary_more():
    """空売り集計・無担保コール・休業日・政策金利の目安・規模別・銘柄のテクニカル（DESIGN.md 38章）。"""
    print("\n[空売り・政策金利・規模別・休業日]")
    from dashboard import macro_flow as M, technical as T
    from dashboard.sources import jpx, official as O
    txt = ("空売り集計（日次）\n2026/11/20\n売買代金\n(a)\n比率\n2026年11月20日 5,856,806 61.5% 2,854,594 30.0% 810,075 8.5% 9,521,475\n（注１）")
    r = jpx.parse_short_text(txt)
    check("空売り集計: 比率は規制あり＋なし", (r["date"], r["ratio"], r["total"]), ("2026-11-20", 38.5, 9521475.0))
    check("空売り集計: 読めない文字", jpx.parse_short_text("月間 2026年10月 1 2 3"), None)
    h = O.parse_jpx_holidays("<td>2026/11/23（月）</td><td>勤労感謝の日</td><td>2026/09/22（火）</td><td>休日※</td><td>2027/01/02（土）</td><td>休業日</td>")
    check("JPX の休業日", h, {"2026-11-23": "勤労感謝の日", "2026-09-22": "休日", "2027-01-02": "休業日"})
    check("無担保コールの平均", O.parse_call_xlsx([[["無担保コール"], [None, "平均\nAverage", "1.228"], [None, "最高", "1.25"]]]), 1.228)
    days = [f"2026-{m:02d}-{d:02d}" for m in range(1, 12) for d in range(1, 29)][:260]
    bm = {"jp6m": {"d": days, "c": [1.45] * 260}, "jp2y": {"d": days, "c": [1.70] * 240 + [1.85] * 20},
          "us6m": {"d": days, "c": [3.9] * 260}, "us2y": {"d": days, "c": [3.6] * 260}}
    pv = M.policy_view(bm, {"call": [{"date": "2026-01-01", "rate": 1.25}], "effr": [{"date": "2026-01-01", "rate": 3.88, "lo": 3.75, "hi": 4.0}]})
    jp, us = pv["rows"]
    check("日本: 2年 − コール = +0.60%（約2回の利上げ）・20日で +15bp", (jp["rows"][1]["spread"], jp["rows"][1]["hikes"], jp["rows"][1]["d20"]), (0.6, 2.4, 15))
    check("米国: 2年 − EFFR = −0.28%（約1回の利下げ）", (us["rows"][1]["spread"], us["rows"][1]["hikes"]), (-0.28, -1.1))
    check("見込みの文", "日本は2年で約2回分の利上げ" in pv["text"] and "米国は2年で約1回分の利下げ" in pv["text"], True)
    tp = [100 + i * 0.1 for i in range(100)]
    sm = [100 + i * 0.3 for i in range(100)]
    ss = M.size_style({"topix": {"d": days[:100], "c": tp}, "small": {"d": days[:100], "c": sm}, "core30": {"d": days[:100], "c": tp}})
    by = {r["key"]: r for r in ss["rows"]}
    check("規模別: 小型が TOPIX を上回る", by["small"]["rel20"] > 0 and abs(by["core30"]["rel20"]) < 1e-9, True)
    check("規模別の文", "小型が強い" in ss["text"], True)
    sv = M.short_view({"short": [{"date": days[i], "ratio": 42.0 if i % 2 else 34.0, "total": 9e6} for i in range(30)]},
                      [[d, 1, 1, 1, 100 + i] for i, d in enumerate(days[:60])])
    check("空売り比率の分け方（40%以上・35%未満）", (sv["research"]["high"]["n"], sv["research"]["low"]["n"], sv["research"]["base"]["n"]), (15, 15, 30))
    rows = [[100 + i, 101 + i, 99 + i, 100.5 + i, 1000] for i in range(260)]
    tk = T.stock_tech(rows)
    check("銘柄のテクニカル: 上げ続けた銘柄は上昇の並び・雲の上・1年の高値の近く",
          (tk["order"], tk["kumo"], tk["pos52"] >= 95, tk["dev200"] > 0), ("up", "above", True, True))
    check("銘柄のテクニカル: 足りなければ出さない", T.stock_tech(rows[:50]), None)


def test_recap():
    """市況のまとめ記事（recap.py）: 選び方・本文の整え方・書き出し・本日のポイント・個別の材料（実測の形）。"""
    print("\n[市況のまとめ記事]")
    from dashboard import recap
    kabu = ("大引け\u300060482.35(前日比 +716.39 、 +1.20％ )\n売買高\u3000\u300033億2595万株 (東証プライム概算)\n"
            "-----------------------------------------------------------------\n■本日のポイント\n"
            "１．日経平均は716円高と続伸、今月8日以来の6万円台回復\n２．前日の米株式市場では、NYダウやナスダック指数が大幅高\n"
            "■東京市場概況\n前日の米国市場では、NYダウは前日比1057ドル高と大幅続伸した。\n"
            "個別銘柄では、アドバンテスト<\n6857\n>やソフトバンクグループ<\n9984\n>が高い。\n■個別材料株\n"
            "△ダブスタ <\n3925\n> [東証Ｐ]\n多数の新規顧客獲得で27年3月期業績予想を上方修正。\n"
            "▼シンバイオ <\n4582\n> [東証Ｇ]\n今期業績下方修正を嫌気。\n"
            "東証プライムの値上がり率上位10傑は(1)インテリＷ <\n4847\n>。\n株探ニュース\n関連リンク\nなにか (12/18)\n12/18(金) 16:44")
    jiji = ("【プライム】日経平均株価の終値は前日比716円39銭高の6万0482円35銭、TOPIXは28．41ポイント高の3844．38と、ともに続伸。"
            "米国による中国への半導体輸出規制が強化されるとの警戒感がいったん和らぎ、関連株を買い戻す動きが続いた。\n"
            "63％の銘柄が値上がりした。（了）\n時事通信\n関連リンク\n〔欧州株式〕軒並み反発（17日）")
    trd = ("18日の日経平均は大幅続伸。終値は716円高の60482円。米国株の大幅高を好感して、寄り付きから400円を超える上昇。\n"
           "上期が営業黒字に転換したアスクル<\n2678\n>が急伸。\n日経平均\n60482.35\u3000+716.39\n先物\n60520\u3000+620\n関連リンク")
    strat = trd.split("\n日経平均\n")[0] + "\nAI関連は買い先行後に失速する銘柄が多かった。ゲーム株の動きが良かった。"
    pick = ("> \u3000720円\n■アスクル <\n2678\n> \u30001,225円\u3000  +62 円 (+5.3％)\u3000\u300011:30現在\n"
            "アスクル<\n2678\n>は４日ぶりに反発している。前日に発表した決算で営業損益が黒字に転換したことが好感された。\n"
            "■キオクシア <\n285A\n> \u300012,000円\u3000  -380 円 (-3.1％)\u3000\u300011:30現在\n"
            "キオクシアホールディングス<\n285A\n>が軟調。米マイクロンの時間外の下落を嫌気した売りが出ている。\n")
    kb = {"articles": [
        {"headline": "【↑】日経平均 大引け｜ 続伸、AI・半導体関連が買われ6万円台回復 (12月18日)", "body": kabu, "url": "k1",
         "category": "株探", "published_at": "2026-12-18T16:20"},
        {"headline": "話題株ピックアップ【夕刊】（1）：アスクル、キオクシア", "body": pick, "url": "k2", "category": "株探",
         "published_at": "2026-12-18T16:30"},
        {"headline": "日経平均18日前引け＝続伸、586円高の6万352円", "body": "x" * 200, "url": "k3", "category": "株探",
         "published_at": "2026-12-18T11:32"}]}
    pr = {"articles": [
        {"headline": "〔東京株式〕続伸＝半導体に買い（18日前場）", "body": jiji, "url": "p0", "provider": "時事通信", "published_at": "2026-12-18T11:39"},
        {"headline": "〔東京株式〕続伸＝買い戻し広がる（18日）", "body": jiji, "url": "p1", "provider": "時事通信", "published_at": "2026-12-18T15:41"},
        {"headline": "大引け概況－日経平均は大幅続伸\u3000アスクルが急伸", "body": trd, "url": "p2", "provider": "トレーダーズ・ウェブ",
         "published_at": "2026-12-18T15:50"},
        {"headline": "明日の戦略－6万円台を回復", "body": strat, "url": "p3", "provider": "トレーダーズ・ウェブ", "published_at": "2026-12-18T16:45"},
        {"headline": "１８日大引けの日経平均株価＝７１６円高", "body": "短い", "url": "p4", "provider": "ウエルスアドバイザー",
         "published_at": "2026-12-18T15:31"},
        {"headline": "〔東京株式〕続落（17日）", "body": jiji, "url": "p5", "provider": "時事通信", "published_at": "2026-12-17T15:41"}]}
    r = recap.build("taibike", kb, pr, "2026-12-18")
    check("大引の記事だけを型の順に（前引け・前場・前日の記事・数字だけの速報は選ばない）",
          [(a["outlet"], a["kind"]) for a in r["articles"]],
          [("株探", "大引け"), ("株探", "話題株"), ("トレーダーズ・ウェブ", "大引け概況"), ("トレーダーズ・ウェブ", "明日の戦略"), ("時事通信", "東京株式")])
    a0 = r["articles"][0]
    check("株探の大引けは本日のポイントを書き出しの代わりに", (a0["lead"], a0["points"]),
          ("", ["日経平均は716円高と続伸、今月8日以来の6万円台回復", "前日の米株式市場では、NYダウやナスダック指数が大幅高"]))
    check("時事は【プライム】を外し、数字だけの1文目に理由の2文目を足す",
          r["articles"][4]["lead"].endswith("関連株を買い戻す動きが続いた。") and not r["articles"][4]["lead"].startswith("【"), True)
    check("書き出しは理由の語がある文まで", r["articles"][2]["lead"], "18日の日経平均は大幅続伸。米国株の大幅高を好感して、寄り付きから400円を超える上昇。")
    check("明日の戦略は大引け概況と同じ文を飛ばす", r["articles"][3]["lead"], "AI関連は買い先行後に失速する銘柄が多かった。ゲーム株の動きが良かった。")
    st = {x["code"]: x for x in r["stocks"]}
    check("個別材料株（△▼）と話題株（理由の文・騰落率）", sorted(st), ["2678", "285A", "3925", "4582"])
    check("話題株は「反発している。」でなく理由の文", (st["2678"]["why"], st["2678"]["pct"], st["285A"]["up"]),
          ("前日に発表した決算で営業損益が黒字に転換したことが好感された。", 5.3, False))
    check("個別材料株の向き", (st["3925"]["up"], st["4582"]["up"], st["4582"]["why"]), (True, False, "今期業績下方修正を嫌気。"))
    txt = recap.clean(trd)
    check("本文の整え: コードは (2678)、数字の表と関連リンクは落とす", ("アスクル(2678)" in txt, "60520" in txt, "関連リンク" in txt), (True, False, False))
    z = recap.build("zenba", kb, pr, "2026-12-18")
    check("前場は前引けと前場の〔東京株式〕", [(a["outlet"], a["kind"]) for a in z["articles"]], [("株探", "前引け"), ("時事通信", "東京株式")])
    check("記事が無ければ None", recap.build("preopen", {}, {}, "2026-12-18"), None)


def test_story_shape():
    """相場の解説（ai_commentary）の差し込み: 節の種類・支え／重し・注目銘柄・各社の見方の整え方と警告（DESIGN.md 42章）。"""
    print("\n[相場の解説の差し込み]")
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
    import ai_write
    refs = {"K1": {"title": "株探: 日経平均大引け", "url": "https://example.com/k1"}}
    v = {"headline": "見出し", "gist": "要は",
         "sections": [{"kind": "flow", "title": "概況", "body": "寄りから上げた。\n後場は伸び悩んだ。"},
                      {"kind": "bogus", "title": "謎", "body": "本文。だから様子を見る。"}],
         "factors": {"up": ["米株高", ""], "down": ["海外勢の売り"], "x": ["捨てる"]},
         "points": [{"title": "アドテスト高", "body": "理由", "codes": ["6857"], "src": "K1"}, {"title": "", "body": ""}],
         "views": [{"src": "K1", "text": "米株高が主因と見た"}]}
    out, warn = ai_write.shape_story(v, refs)
    check("知らない kind は外す", [x.get("kind") for x in out["sections"]], ["flow", None])
    check("支え／重しは空を落とす", out["factors"], {"up": ["米株高"], "down": ["海外勢の売り"]})
    check("注目銘柄の崩れた項目を捨てる", len(out["points"]), 1)
    check("各社の見方に媒体名", out["views"][0]["outlet"], "株探")
    check("だからの文を警告", any("だから" in w for w in warn), True)
    check("知らない kind を警告", any("bogus" in w for w in warn), True)
    _, warn2 = ai_write.shape_story({"sections": [{"title": "a", "body": "b"}]}, {})
    check("kind が無ければ警告", any("kind" in w for w in warn2), True)


def test_compare():
    """買い候補の2つの仕組みを同じ物差しで測る（DESIGN.md 41章）。翌営業日の寄りで買い、h 営業日目の引けで売る。"""
    print("\n[買い候補の比べ]")
    from dashboard import compare as CP
    dates = [f"2026-12-{d:02d}" for d in range(1, 16)]
    # A: 寄り100・毎日+1の引け、B: 寄り100・引け99、225の平均用に C を100銘柄
    stocks = {"A": [[100, 0, 0, 100 + i, 1] for i in range(15)], "B": [[100, 0, 0, 99, 1] for _ in range(15)]}
    for k in range(100):
        stocks[f"C{k}"] = [[100, 0, 0, 100, 1] for _ in range(15)]
    bars = CP.Bars({"dates": dates, "stocks": stocks})
    # 12/01 の引けで出た候補 → 12/02 の寄り100で買い、5営業日目＝12/06 の引け 105 で売る（コスト0.1%）
    check("5営業日目の引けで売る", round(CP.forward(bars, "A", "2026-12-01", 5), 2), 4.9)
    check("日足が足りなければ測らない", CP.forward(bars, "A", "2026-12-12", 5), None)
    members = [f"C{k}" for k in range(100)]
    ev = CP.evaluate(bars, members,
                     [{"asof": "2026-12-01", "code": "A", "term": "short"}, {"asof": "2026-12-01", "code": "B", "term": "short"}],
                     [{"asof": "2026-12-01", "code": "B", "term": "mid"}, {"asof": "2026-12-12", "code": "A", "term": "short"}])
    o, n = ev["summary"]["oshime"]["h5"], ev["summary"]["n225"]["h5"]
    check("押し目: 2件のうち1勝", (o["n"], o["win"]), (2, 50))
    check("225の平均（横ばい）との差", o["excess"], round(((4.9) + (-1.1)) / 2, 2))
    check("225の形: 結果の出ていない候補は待ち", (n["n"], n["pending"]), (1, 1))
    check("両方に出た銘柄（同じ日・同じコード）", ev["summary"]["overlap"], 1)
    track = {"orders": [{"asof": "2026-12-09", "code": "X"}, {"asof": "2026-12-10", "code": "A", "done": True, "filled": True, "ret": 2.0},
                        {"asof": "2026-12-11", "code": "B", "done": True, "filled": False}],
             "mid": {"orders": [{"asof": "2026-12-11", "code": "C0", "filled": True, "done": False}]}}
    rows = CP.oshime_rows(track, "2026-12-10")
    check("押し目の候補は比べ始めた日から", [(r["code"], r["term"]) for r in rows], [("A", "short"), ("B", "short"), ("C0", "mid")])
    own = CP.oshime_own(track, "2026-12-10")
    check("押し目のルールどおり: 約定率と保有中", (own["n"], own["fill"], own["open"]), (1, 67, 1))


def test_institutional():
    """機関投資家の視点（DESIGN.md 43章）: EPS/PER分解・JPX6主体・還元集計・4象限・受け皿銘柄・点検・size_style rel1/rel5。"""
    print("\n[機関投資家の視点]")
    from dashboard import institutional as INS, macro_flow as MF

    # macro_flow.size_style の rel1/rel5
    ds = [f"2026-01-{i + 1:02d}" for i in range(75)]
    bm = {
        "topix": {"d": ds, "c": [100.0 + i * 0.5 for i in range(75)]},
        "small": {"d": ds, "c": [100.0 + i * 1.0 for i in range(75)]},
        "nikkei": {"d": ds, "c": [1000.0 * (1.005 ** i) for i in range(75)]},
    }
    sz = MF.size_style(bm)
    sm = next(r for r in sz["rows"] if r["key"] == "small")
    check("規模別: rel1/rel5 を含む", (sm["rel1"] > 0, sm["rel5"] > 0, sm["rel20"] > 0, sm["rel60"] > 0), (True, True, True, True))

    # valuation（EPS/PER分解）
    per_map = {d: 15.0 + (0.05 if i >= 55 else 0.0) for i, d in enumerate(ds)}
    val = INS.valuation(bm, per_map)
    check("EPS/PER分解: 20日業績主導を判定", (val["horizons"][2]["days"], val["horizons"][2]["driver"], val["n_days"]), (20, "eps", 75))

    # players（JPX6主体）
    inv = [
        {"start": "2026-12-07", "end": "2026-12-11", "foreign": -3000.0, "trust": 2000.0, "corp": 2500.0, "fund": 100.0, "prop": 0.0, "indiv": 1000.0},
        {"start": "2026-12-14", "end": "2026-12-18", "foreign": -4000.0, "trust": 1500.0, "corp": 2800.0, "fund": 200.0, "prop": 100.0, "indiv": -2000.0},
    ]
    pl = INS.players({"investors": inv})
    check("JPX6主体: 新しい順・連続売り・4週累計",
          (pl["asof"], pl["streaks"]["foreign"], pl["sums4"]["foreign"], pl["sums4"]["corp"]),
          ("2026-12-18", {"n": 2, "dir": "sell"}, -7000.0, 5300.0))

    # actions（株主還元・業績修正集計＋重複排除）
    hist = [{"date": "2026-12-29", "taibike": {"after_hours": [
        {"code": "1111", "name": "強社", "category": "自己株式取得", "title": "自己株式取得に係る事項の決定"},
        {"code": "1111", "name": "強社", "category": "自己株式取得", "title": "自己株式取得に係る事項の決定"},
        {"code": "2222", "name": "配社", "category": "配当予想の修正", "title": "期末配当予想の修正（増配）"},
        {"code": "3333", "name": "減社", "category": "配当予想の修正", "title": "期末配当予想の修正（減配）"},
    ]}}]
    act = INS.actions_view(hist, {}, "taibike", {"1111": "ITサービス", "2222": "ITサービス", "3333": "半導体"},
                           stocks={"1111": {"n": "強社", "r20": 10.0, "sw": {"tv": 50.0}}})
    check("株主還元集計: 重複排除と増配/減配の分別",
          (act["totals"]["buyback"], act["totals"]["div_up"], act["by_group"]["ITサービス"]["buyback"], act["by_group"]["ITサービス"]["div_up"]),
          (1, 1, 1, 1))

    # sectors / vehicles / traps
    strength = {
        "asof": "2026-12-30", "n": 2,
        "rows": [
            {"g": "ITサービス", "n": 5, "rank": 1, "rank5": 2, "rank20": 8, "score": 95, "mom": 90, "quad": "lead",
             "d1": 1.0, "rs5": 3.0, "rs10": 5.0, "rs20": 12.0, "rs60": 25.0, "rs120": 35.0, "br50": 80, "flow": 1.4,
             "rev": [2, 0], "link": None, "trail": [[80, 70], [95, 90]],
             "members": [{"code": "1111", "name": "強社"}, {"code": "1112", "name": "小社"}, {"code": "1113", "name": "急騰社"}]},
            {"g": "半導体", "n": 5, "rank": 2, "rank5": 1, "rank20": 1, "score": 20, "mom": 70, "quad": "turn",
             "d1": 2.0, "rs5": 4.0, "rs10": 6.0, "rs20": -10.0, "rs60": -30.0, "rs120": -25.0, "br50": 50, "flow": 1.1,
             "rev": [0, 1], "link": "電気機器（半導体・電子部品）", "trail": [[25, 40], [20, 70]], "members": [{"code": "4444", "name": "半社"}]},
        ],
        "verify": {"from": "2025-01-01", "to": "2026-12-01", "dates": 50, "h": 20,
                   "top": {"avg": 2.0, "pos": 55}, "bottom": {"avg": -1.0, "pos": 40}, "beat": 68,
                   "quad": {"lead": {"avg": 1.5, "pos": 52}, "turn": {"avg": -1.1, "pos": 41}}},
    }
    stocks = {
        "1111": {"n": "強社", "price": 1000, "d1": 1.0, "r5": 3.0, "r20": 10.0, "r60": 20.0, "from_hi": -2.0, "sw": {"tv": 50.0}},
        "1112": {"n": "小社", "price": 500, "d1": 5.0, "r5": 8.0, "r20": 15.0, "r60": 30.0, "from_hi": 0.0, "sw": {"tv": 5.0}},
        "1113": {"n": "急騰社", "price": 3000, "d1": 10.0, "r5": 40.0, "r20": 150.0, "r60": 180.0, "from_hi": 0.0, "sw": {"tv": 40.0}},
        "4444": {"n": "半社", "price": 2000, "d1": 2.0, "r5": 4.0, "r20": -8.0, "r60": -25.0, "from_hi": -35.0,
                 "sw": {"tv": 200.0}, "jk": {"above": 75.0}, "mg": {"ratio": 5.0, "days": 2.0, "w": 4, "buy_w": 20.0}},
    }
    sec = INS.sectors_view(strength, act["by_group"])
    check("4象限: 改善帯と順位急上昇を抽出", (sec["bounce_trap"], sec["rising"]), (["半導体"], ["ITサービス"]))
    veh = INS.vehicles_view(sec, strength, stocks, {"1111": 1.5, "1112": 2.0, "1113": 2.5, "4444": 1.1}, act)
    check("受け皿銘柄: 30億未満と極端急騰を除外し流入/流出を分離",
          ([x["code"] for x in veh["inflow"]], [x["code"] for x in veh["outflow"]], "しこり75%" in veh["outflow"][0]["tags"]),
          (["1111"], ["4444"], True))
    full = INS.build("preopen", ds[-1], {"macro_flow": {"size": sz}, "sector_outlook": {"tailwind": [{"sector": "電気機器（半導体・電子部品）", "score": 0.5}], "headwind": []}},
                     thermo={"strength": strength, "stocks": stocks}, flows={"investors": inv}, bars_macro=bm, per_map=per_map, history_days=hist)
    check("思い込み点検: 改善帯と主体逆行を検出", (len(full["traps"]) >= 2, "半導体" in full["traps"][0], bool(full["short_term"]["us_pulse"]["weak_tw"])), (True, True, True))


if __name__ == "__main__":
    test_names()
    test_ranking()
    test_cnbc()
    test_tdnet()
    test_slot()
    test_rerun_carry_over()
    test_news()
    test_kabutan()
    test_ranking_layouts()
    test_themes_ledger_trend()
    test_thermo()
    test_swing()
    test_mid()
    test_hold()
    test_crowd()
    test_ohlc_cache()
    test_ledger_stats()
    test_press()
    test_macro()
    test_sectors()
    test_earnings()
    test_flash_metrics()
    test_reactions()
    test_after_close_move()
    test_picks()
    test_newsflow()
    test_spill()
    test_picks_materials()
    test_supply()
    test_phase()
    test_overnight()
    test_indicators()
    test_attrib()
    test_technical()
    test_primary_more()
    test_recap()
    test_compare()
    test_story_shape()
    test_institutional()
    print()
    if failures:
        print(f"❌ {len(failures)} 件失敗: {', '.join(failures)}")
        sys.exit(1)
    print("✅ すべて通過")
