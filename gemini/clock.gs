/**
 * 時計（Claude Routine の代わり）。Google Apps Script に貼って使う。
 * 5分おきに東京の時刻を見て、時間になった区分の GitHub ワークフロー（gemini.yml）を起動する。
 *
 * 準備:
 *   1. プロジェクトの設定 → スクリプト プロパティ に GITHUB_TOKEN を追加する
 *      （GitHub の Fine-grained token。対象はこのリポジトリだけ、権限は Actions: Read and write）
 *   2. 関数 setup を1回だけ実行して、権限を許可する
 */
const REPO = 'tonpe3141-ctrl/kabutan-digest';

// 曜日は 1=月 … 7=日。from を過ぎて until までの間に、1日1回だけ起動する（失敗したら5分後にやり直す）
const PLAN = [
  { slot: 'preopen', days: [1, 2, 3, 4, 5], from: '07:10', until: '08:40' },
  { slot: 'zenba',   days: [1, 2, 3, 4, 5], from: '11:55', until: '12:25' },
  { slot: 'taibike', days: [1, 2, 3, 4, 5], from: '16:45', until: '18:30' },
  { slot: 'weekly',  days: [5],             from: '17:10', until: '20:00' },
];

function setup() {
  ScriptApp.getProjectTriggers().forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('tick').timeBased().everyMinutes(5).create();
  check();
}

/** トークンが正しいかを確かめる（何も起動しない）。 */
function check() {
  const res = github_('get', '/actions/workflows/gemini.yml');
  if (res.getResponseCode() !== 200) {
    throw new Error('GitHub に届きません: ' + res.getResponseCode() + ' ' + res.getContentText().slice(0, 200));
  }
  console.log('OK: gemini.yml を確認しました');
}

function tick() {
  const now = new Date();
  const day = Number(Utilities.formatDate(now, 'Asia/Tokyo', 'u'));
  const hm = Utilities.formatDate(now, 'Asia/Tokyo', 'HH:mm');
  const date = Utilities.formatDate(now, 'Asia/Tokyo', 'yyyy-MM-dd');
  const props = PropertiesService.getScriptProperties();

  PLAN.forEach(p => {
    if (p.days.indexOf(day) < 0 || hm < p.from || hm > p.until) return;
    if (props.getProperty('done_' + p.slot) === date) return;
    const res = github_('post', '/actions/workflows/gemini.yml/dispatches',
                        { ref: 'main', inputs: { slot: p.slot } });
    const code = res.getResponseCode();
    if (code >= 200 && code < 300) {
      props.setProperty('done_' + p.slot, date);
      console.log('起動しました: ' + p.slot);
    } else if (props.getProperty('mailed') !== date) {
      // 起動できないと気づけないので、1日1回だけ自分にメールする
      props.setProperty('mailed', date);
      MailApp.sendEmail(Session.getEffectiveUser().getEmail(), 'マーケットの時計が起動に失敗しました',
                        p.slot + ': HTTP ' + code + '\n' + res.getContentText().slice(0, 300) +
                        '\n\nGITHUB_TOKEN の期限を確認してください。');
    }
  });
}

function github_(method, path, body) {
  const token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (!token) throw new Error('スクリプト プロパティに GITHUB_TOKEN がありません');
  const options = {
    method: method,
    headers: { Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json' },
    muteHttpExceptions: true,
  };
  if (body) {
    options.contentType = 'application/json';
    options.payload = JSON.stringify(body);
  }
  return UrlFetchApp.fetch('https://api.github.com/repos/' + REPO + path, options);
}
