/* マーケット — 日本株の今日を1枚で。
   画面は 総覧（開いて10秒で相場が分かる1枚）・分析（章ごとに 結論 → 数字 → 図 → 読み）・ニュース の3つと、
   どこからでも開く銘柄シート。保有株・注文の管理は持たない（2026-12 の作り直し。DESIGN.md 39章）。

   約束（CLAUDE.md）:
   - DOM は textContent で組む。記事はスクレイピング由来なので innerHTML は使わない（図も createElementNS で組む）。
   - 上昇は赤（.up）、下落は青（.down）。
   - 分析値は「予測」と言わない。寄りの目安・温度・局面・連想は決めた規則で並べたもの。
   - 1枚のカードの失敗で画面を消さない（safe）。?check で全画面・全章・全区分を描いて、描けなかったカードを一覧にする。
   - 取得は fetchJson（no-cache）。サービスワーカーの控え（market-v2）で先に描いてから差し替える（prime）。 */
(() => {
'use strict';

/* ==================== 小さな道具 ==================== */
const $ = (id) => document.getElementById(id);
const isNum = (v) => typeof v === 'number' && Number.isFinite(v);
const SVGNS = 'http://www.w3.org/2000/svg';

function add(el, kids) {
  if (kids == null || kids === false) return el;
  (Array.isArray(kids) ? kids.flat(Infinity) : [kids]).forEach((k) => {
    if (k == null || k === false || k === '') return;
    el.appendChild(typeof k === 'string' || typeof k === 'number' ? document.createTextNode(String(k)) : k);
  });
  return el;
}
function h(tag, attrs, kids) {
  const el = document.createElement(tag);
  Object.entries(attrs || {}).forEach(([k, v]) => {
    if (v == null || v === false) return;
    if (k === 'class') el.className = v;
    else if (k === 'text') el.textContent = String(v);
    else if (k === 'style') el.style.cssText = v;
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? '' : String(v));
  });
  return add(el, kids);
}
function sv(tag, attrs, kids) {
  const el = document.createElementNS(SVGNS, tag);
  Object.entries(attrs || {}).forEach(([k, v]) => {
    if (v == null || v === false) return;
    if (k === 'text') el.textContent = String(v);
    else el.setAttribute(k, String(v));
  });
  (kids || []).forEach((k) => k && el.appendChild(k));
  return el;
}

const fmt = (v, d = 0) => isNum(v) ? v.toLocaleString('ja-JP', { minimumFractionDigits: d, maximumFractionDigits: d }) : '—';
const sign = (v) => (v > 0 ? '+' : v < 0 ? '-' : '±');
const sgn = (v, d = 0) => isNum(v) ? (v === 0 ? '0' : sign(v) + fmt(Math.abs(v), d)) : '—';
const pct = (v, d = 2) => isNum(v) ? sgn(v, d) + '%' : '—';
const tone = (v) => (!isNum(v) || Math.abs(v) < 1e-9 ? 'flat' : v > 0 ? 'up' : 'down');
const md = (iso) => { const m = /(\d{4})-(\d{2})-(\d{2})/.exec(iso || ''); return m ? `${+m[2]}/${+m[3]}` : ''; };
const hm = (iso) => { const m = /T(\d{2}):(\d{2})/.exec(iso || ''); return m ? `${+m[1]}:${m[2]}` : ''; };
const clean = (name) => String(name || '').normalize('NFKC').replace(/\(株\)|（株）|株式会社|ホールディングス$/g, '').replace(/^\s+|\s+$/g, '') || String(name || '');
const trunc = (s, n) => { s = String(s || ''); return s.length > n ? s.slice(0, n - 1) + '…' : s; };
const arr = (v) => (Array.isArray(v) ? v : []);
const todayIso = () => new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10);

/* 符号つきの数字は赤青、単位つきの数字は太字にして、文章から数字を拾いやすくする（innerHTML を使わない） */
const RICH = /((?<![\d年月日A-Za-z.])[+\-−]\d[\d,]*(?:\.\d+)?(?:%|円|bp|ドル|倍|pt|ポイント)?)|(\d[\d,]*(?:\.\d+)?(?:%|円|bp|ドル|倍|兆円|億円|万円|ポイント|pt|銘柄|件|回))/g;
function rich(text) {
  const out = [];
  const s = String(text || '');
  let last = 0;
  s.replace(RICH, (m, signed, unit, off) => {
    if (off > last) out.push(document.createTextNode(s.slice(last, off)));
    if (signed) out.push(h('b', { class: /^[\-−]/.test(m) ? 'down' : 'up', text: m }));
    else out.push(h('b', { text: m }));
    last = off + m.length;
    return m;
  });
  if (last < s.length) out.push(document.createTextNode(s.slice(last)));
  return out;
}
/* 文章の最後の「だから〜」を結論として分ける */
function splitSo(text) {
  const s = String(text || '').trim();
  const parts = s.split(/(?<=。)/);
  const lastP = parts[parts.length - 1] || '';
  if (parts.length > 1 && /^\s*だから/.test(lastP)) {
    return [parts.slice(0, -1).join('').trim(), lastP.replace(/^\s*だから[、,]?\s*/, '').trim()];
  }
  return [s, null];
}

/* ==================== 状態 ==================== */
const SLOTS = ['preopen', 'zenba', 'taibike'];
const SLOT_LABEL = { preopen: '寄り前', zenba: '前場', taibike: '大引' };
const S = {
  data: null, weekly: null, n225: null, thermo: null, bars: null,
  slot: null, view: 'overview', chapter: null, lastChapter: null, slotPinned: null,
  movTab: 'value', newsFilter: 'all', newsQuery: '', newsLimit: 40,
  macroTab: 'link', chTocOpen: false,
  instFlowTab: 'jpx', instSecTab: 'split', instVehTab: 'inflow',
  offline: false, loadedKey: null, jump: null,
};
let jumpObserver = null;
const ERRS = [];
const entry = (s) => ((S.data && S.data.slots) || {})[s] || null;
const sd = (s) => { const e = entry(s || S.slot); return (e && e.data) || null; };
const latestSlot = () => {
  let best = null, bt = '';
  SLOTS.forEach((s) => { const e = entry(s); if (e && (e.updated_at || '') >= bt) { best = s; bt = e.updated_at || ''; } });
  return best;
};
/* いまの区分に無ければ、新しい区分から探す（世界の市場・マクロなど区分をまたいで同じもの） */
function pick(key, slot) {
  const own = sd(slot);
  if (own && own[key]) return own[key];
  const order = [latestSlot(), 'taibike', 'zenba', 'preopen'];
  for (const s of order) { const d = sd(s); if (d && d[key]) return d[key]; }
  return null;
}

/* ==================== 部品 ==================== */
function safe(name, fn) {
  try { return fn(); } catch (e) {
    ERRS.push({ name, msg: String((e && e.message) || e) });
    if (window.console) console.error(name, e);
    return h('div', { class: 'card card--err', text: `「${name}」を描けませんでした（データの形が変わった可能性があります）` });
  }
}
const safeAll = (list) => list.map(([name, fn]) => safe(name, fn)).filter(Boolean);

function card(title, kids, opts = {}) {
  const head = title ? h('div', { class: 'card__head' }, [
    h('h2', { class: 'card__title', text: title }),
    opts.meta ? h('span', { class: 'card__meta', text: opts.meta }) : null,
    opts.more ? h('button', { class: 'card__more', type: 'button', text: opts.more[0], onclick: opts.more[1] }) : null,
  ]) : null;
  return h('section', { class: 'card' + (opts.cls ? ' ' + opts.cls : ''), id: opts.id || null }, [
    head, kids, opts.foot ? h('div', { class: 'card__foot', text: opts.foot }) : null]);
}
const empty = (text) => h('div', { class: 'empty', text });
const badge = (text, cls = '') => h('span', { class: 'badge' + (cls ? ' badge--' + cls : ''), text });
const toneBadge = (t) => (t === 'positive' ? 'up' : t === 'negative' ? 'down' : 'plain');
function kpi(label, val, sub, t, subT) {
  return h('div', { class: 'kpi' }, [
    h('div', { class: 'kpi__label', text: label }),
    h('div', { class: 'kpi__val num' + (t ? ' ' + t : ''), text: val }),
    sub ? h('div', { class: 'kpi__sub num' + (subT ? ' ' + subT : ''), text: sub }) : null]);
}
function soLine(text) { return text ? h('div', { class: 'so' }, h('span', {}, rich(text))) : null; }

/* 章の読み物: 番号つきの節。最後の「だから」は結論の行に */
function readList(sections, opts = {}) {
  const secs = arr(sections).filter((s) => s && (s.title || s.body));
  if (!secs.length) return null;
  return h('div', { class: 'read' }, secs.map((s, i) => {
    const [body, so] = splitSo(s.body || s.text || '');
    return h('div', { class: 'read__sec' }, [
      s.title ? h('h3', { class: 'read__title' }, [opts.noNum ? null : h('span', { class: 'read__no num', text: String(i + 1) }), h('span', { text: s.title })]) : null,
      body ? h('p', { class: 'read__body' }, rich(body)) : null,
      soLine(so),
      s.codes ? stockChips(s.codes) : null,
    ]);
  }));
}
function sourcesBlock(sources) {
  const list = arr(sources).filter((s) => s && s.url);
  if (!list.length) return null;
  return h('details', { class: 'src' }, [
    h('summary', { text: `出典 ${list.length}本` }),
    h('ol', {}, list.map((s) => h('li', {}, h('a', { href: s.url, target: '_blank', rel: 'noopener', text: s.title || s.url })))),
  ]);
}

/* ---- 銘柄の名前 ---- */
const NAME_CACHE = new Map();
function stockInfo(code) {
  const c = String(code || '');
  const out = { code: c, name: null, sector: null, price: null, pct: null };
  const n = S.n225 && arr(S.n225.components).find((x) => x.code === c);
  if (n) { out.name = n.name; out.sector = n.sector; }
  // いまの区分までの値だけを使う（寄り前に、その日の大引の騰落を混ぜない）
  const upto = SLOTS.indexOf(S.slot);
  SLOTS.slice(0, upto < 0 ? SLOTS.length : upto + 1).forEach((s) => {
    const d = sd(s);
    if (!d) return;
    const con = arr(d.constituents).find((x) => x.code === c);
    if (con) { out.name = out.name || con.name; out.sector = out.sector || con.sector; out.price = con.price; out.pct = con.change_pct; }
    Object.values(d.tables || {}).forEach((t) => arr(t && t.rows).forEach((r) => {
      if (r.code !== c) return;
      out.name = out.name || clean(r.name);
      if (isNum(r.price)) out.price = r.price;
      if (isNum(r.change_pct)) out.pct = r.change_pct;
    }));
    const mv = d.newsflow && d.newsflow.movers && arr(d.newsflow.movers.rows).find((x) => x.code === c);
    if (mv) { out.name = out.name || mv.name; if (isNum(mv.pct) && !isNum(out.pct)) out.pct = mv.pct; }
  });
  const t = S.thermo && S.thermo.stocks && S.thermo.stocks[c];
  const latest = S.slot === latestSlot();
  if (t) { out.name = out.name || t.n; out.sector = out.sector || t.s; if (latest && !isNum(out.price)) out.price = t.price; if (latest && !isNum(out.pct)) out.pct = t.d1; }
  if (!out.name && NAME_CACHE.has(c)) out.name = NAME_CACHE.get(c);
  if (out.name) out.name = clean(out.name);
  return out;
}
const nameOf = (code) => stockInfo(code).name || String(code);
function stockChips(codes) {
  const list = arr(codes).filter(Boolean);
  if (!list.length) return null;
  return h('div', { class: 'stockchips' }, list.map((c) => {
    const info = stockInfo(c);
    return h('button', { class: 'stockchip', type: 'button', onclick: () => openStock(c) }, [
      h('span', { text: info.name || c }),
      isNum(info.pct) ? h('span', { class: 'num ' + tone(info.pct), text: pct(info.pct, 1) }) : null]);
  }));
}

/* ==================== 図 ==================== */
function scaleY(vals, top, bottom, padRatio = 0.08) {
  const v = vals.filter(isNum);
  let lo = Math.min(...v), hi = Math.max(...v);
  if (!(hi > lo)) { hi = lo + 1; lo -= 1; }
  const pad = (hi - lo) * padRatio;
  lo -= pad; hi += pad;
  return { lo, hi, y: (x) => bottom - ((x - lo) / (hi - lo)) * (bottom - top) };
}
function pathOf(vals, x, y) {
  let d = '', pen = false;
  vals.forEach((v, i) => {
    if (!isNum(v)) { pen = false; return; }
    d += `${pen ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
    pen = true;
  });
  return d;
}
const COLOR = (t) => (t === 'up' ? 'var(--up)' : t === 'down' ? 'var(--down)' : 'var(--muted)');

/* 小さな線（タイル・目次） */
function spark(vals, w = 96, hgt = 28, opts = {}) {
  const v = arr(vals).filter(isNum);
  if (v.length < 2) return null;
  const sc = scaleY(v, 2, hgt - 2, 0.04);
  const x = (i) => (i / (v.length - 1)) * w;
  const t = opts.tone || tone(v[v.length - 1] - v[0]);
  const kids = [];
  if (isNum(opts.base) && opts.base > sc.lo && opts.base < sc.hi) {
    kids.push(sv('line', { x1: 0, x2: w, y1: sc.y(opts.base), y2: sc.y(opts.base), stroke: 'var(--line)', 'stroke-dasharray': '2 2' }));
  }
  kids.push(sv('path', { d: pathOf(v, x, sc.y), fill: 'none', stroke: COLOR(t), 'stroke-width': 1.6, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }));
  kids.push(sv('circle', { cx: x(v.length - 1), cy: sc.y(v[v.length - 1]), r: 2.2, fill: COLOR(t) }));
  return sv('svg', { viewBox: `0 0 ${w} ${hgt}`, width: w, height: hgt, class: 'tile__spark', 'aria-hidden': 'true' }, kids);
}

/* 1日の流れ（前日の終値からの騰落率。0 より上は赤、下は青） */
function intradayChart(line, opts = {}) {
  const pts = arr(line).filter((p) => p && isNum(p.v));
  if (pts.length < 2) return null;
  const W = 340, H = opts.h || 120, L = 4, R = 40, T = 8, B = 18;
  const tmin = (t) => { const [a, b] = String(t).split(':').map(Number); return a * 60 + b; };
  const t0 = 9 * 60, t1 = 15 * 60 + 30;
  const x = (t) => L + ((Math.min(Math.max(tmin(t), t0), t1) - t0) / (t1 - t0)) * (W - L - R);
  const vals = pts.map((p) => p.v).concat([0]);
  const sc = scaleY(vals, T, H - B);
  const y0 = sc.y(0);
  const d = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p.t).toFixed(1)},${sc.y(p.v).toFixed(1)}`).join('');
  const area = `${d}L${x(pts[pts.length - 1].t).toFixed(1)},${y0.toFixed(1)}L${x(pts[0].t).toFixed(1)},${y0.toFixed(1)}Z`;
  const id = 'clip' + Math.random().toString(36).slice(2, 8);
  const last = pts[pts.length - 1];
  const kids = [
    sv('defs', {}, [
      sv('clipPath', { id: id + 'a' }, [sv('rect', { x: 0, y: 0, width: W, height: y0 })]),
      sv('clipPath', { id: id + 'b' }, [sv('rect', { x: 0, y: y0, width: W, height: H })]),
    ]),
    // 昼休み
    sv('rect', { x: x('11:30'), y: T, width: Math.max(0, x('12:30') - x('11:30')), height: H - B - T, fill: 'var(--surface-2)' }),
    sv('line', { x1: L, x2: W - R, y1: y0, y2: y0, stroke: 'var(--muted)', 'stroke-dasharray': '3 3', 'stroke-width': 0.8 }),
    sv('text', { x: W - R + 4, y: y0 + 3, text: '前日' }),
    sv('path', { d: area, fill: 'var(--up)', opacity: 0.12, 'clip-path': `url(#${id}a)` }),
    sv('path', { d: area, fill: 'var(--down)', opacity: 0.12, 'clip-path': `url(#${id}b)` }),
    sv('path', { d, fill: 'none', stroke: 'var(--up)', 'stroke-width': 1.8, 'clip-path': `url(#${id}a)`, 'stroke-linejoin': 'round' }),
    sv('path', { d, fill: 'none', stroke: 'var(--down)', 'stroke-width': 1.8, 'clip-path': `url(#${id}b)`, 'stroke-linejoin': 'round' }),
    sv('circle', { cx: x(last.t), cy: sc.y(last.v), r: 3, fill: COLOR(tone(last.v)) }),
    sv('text', { x: W - R + 4, y: sc.y(last.v) + 3, text: pct(last.v, 2), style: `fill:${COLOR(tone(last.v))};font-weight:700` }),
  ];
  ['9:00', '11:30', '12:30', '15:30'].forEach((t) => kids.push(sv('text', { x: x(t), y: H - 4, 'text-anchor': t === '9:00' ? 'start' : 'middle', text: t })));
  return sv('svg', { viewBox: `0 0 ${W} ${H}`, class: 'fig', role: 'img', 'aria-label': '1日の値動き' }, kids);
}

/* 日足の図（終値・移動平均・ボリンジャー） */
function priceChart(ch, opts = {}) {
  const c = arr(ch && ch.c);
  if (c.length < 5) return null;
  const n = c.length;
  const W = 340, H = opts.h || 170, L = 2, R = 46, T = 8, B = 16;
  const series = [c, arr(ch.ma25), arr(ch.ma75), arr(ch.ma200), arr(ch.bb_up), arr(ch.bb_lo)];
  const sc = scaleY(series.flat().filter(isNum), T, H - B, 0.03);
  const x = (i) => L + (i / (n - 1)) * (W - L - R);
  const kids = [];
  const up = arr(ch.bb_up), lo = arr(ch.bb_lo);
  if (up.length === n && lo.length === n) {
    let d = '';
    up.forEach((v, i) => { if (isNum(v)) d += `${d ? 'L' : 'M'}${x(i).toFixed(1)},${sc.y(v).toFixed(1)}`; });
    for (let i = n - 1; i >= 0; i--) if (isNum(lo[i])) d += `L${x(i).toFixed(1)},${sc.y(lo[i]).toFixed(1)}`;
    if (d) kids.push(sv('path', { d: d + 'Z', fill: 'var(--accent)', opacity: 0.07 }));
  }
  [[ch.ma200, '#9aa1ad', 1.2], [ch.ma75, '#c48a2c', 1.2], [ch.ma25, '#2fa36b', 1.2], [c, 'var(--text)', 1.7]].forEach(([s, col, w]) => {
    if (arr(s).length === n) kids.push(sv('path', { d: pathOf(s, x, sc.y), fill: 'none', stroke: col, 'stroke-width': w, 'stroke-linejoin': 'round' }));
  });
  const lastV = c[n - 1];
  kids.push(sv('circle', { cx: x(n - 1), cy: sc.y(lastV), r: 3, fill: 'var(--text)' }));
  kids.push(sv('text', { x: W - R + 4, y: sc.y(lastV) + 3, text: fmt(lastV, 0), style: 'fill:var(--text);font-weight:700' }));
  // 縦の目盛り（上と下）
  kids.push(sv('text', { x: W - R + 4, y: T + 8, text: fmt(sc.hi, 0) }));
  kids.push(sv('text', { x: W - R + 4, y: H - B, text: fmt(sc.lo, 0) }));
  const d = arr(ch.d);
  if (d.length === n) {
    [0, Math.floor(n / 2), n - 1].forEach((i, k) => kids.push(sv('text', { x: x(i), y: H - 3, 'text-anchor': k === 0 ? 'start' : k === 2 ? 'end' : 'middle', text: md(d[i]) })));
  }
  return sv('svg', { viewBox: `0 0 ${W} ${H}`, class: 'fig', role: 'img', 'aria-label': '日足' }, kids);
}
function lineChart(vals, opts = {}) {
  const v = arr(vals);
  if (v.filter(isNum).length < 2) return null;
  const W = 340, H = opts.h || 120, R = 46, T = 8, B = 16;
  const sc = scaleY(v.filter(isNum).concat(isNum(opts.base) ? [opts.base] : []), T, H - B, 0.05);
  const x = (i) => (i / (v.length - 1)) * (W - R);
  const t = opts.tone || tone(v[v.length - 1] - v[0]);
  const kids = [];
  (opts.bands || []).forEach(([a, b, col]) => {
    const y1 = sc.y(Math.min(Math.max(b, sc.lo), sc.hi)), y2 = sc.y(Math.min(Math.max(a, sc.lo), sc.hi));
    kids.push(sv('rect', { x: 0, y: y1, width: W - R, height: Math.max(0, y2 - y1), fill: col, opacity: 0.1 }));
  });
  if (isNum(opts.base)) kids.push(sv('line', { x1: 0, x2: W - R, y1: sc.y(opts.base), y2: sc.y(opts.base), stroke: 'var(--muted)', 'stroke-dasharray': '3 3', 'stroke-width': 0.8 }));
  kids.push(sv('path', { d: pathOf(v, x, sc.y), fill: 'none', stroke: COLOR(t), 'stroke-width': 1.7, 'stroke-linejoin': 'round' }));
  const li = v.length - 1;
  const yLast = sc.y(v[li]) + 3;
  const yHi = T + 8, yLo = H - B;
  kids.push(sv('circle', { cx: x(li), cy: sc.y(v[li]), r: 3, fill: COLOR(t) }));
  kids.push(sv('text', { x: W - R + 4, y: yLast, text: opts.fmtLast ? opts.fmtLast(v[li]) : fmt(v[li], opts.d || 0), style: `fill:${COLOR(t)};font-weight:700` }));
  if (Math.abs(yLast - yHi) >= 12) {
    kids.push(sv('text', { x: W - R + 4, y: yHi, text: opts.fmtLast ? opts.fmtLast(sc.hi) : fmt(sc.hi, opts.d || 0) }));
  }
  if (Math.abs(yLast - yLo) >= 12) {
    kids.push(sv('text', { x: W - R + 4, y: yLo, text: opts.fmtLast ? opts.fmtLast(sc.lo) : fmt(sc.lo, opts.d || 0) }));
  }
  if (opts.dates && opts.dates.length === v.length) {
    [0, li].forEach((i, k) => kids.push(sv('text', { x: x(i), y: H - 3, 'text-anchor': k ? 'end' : 'start', text: md(opts.dates[i]) })));
  }
  return sv('svg', { viewBox: `0 0 ${W} ${H}`, class: 'fig', role: 'img', 'aria-label': opts.label || '推移' }, kids);
}

/* 温度のメーター（0〜100。左が冷え・右が熱） */
function gauge(temp, size = 132) {
  const W = size, R = size / 2 - 8, cx = size / 2, cy = size / 2 + 4;
  const ang = (t) => Math.PI * (1 - Math.min(Math.max(t, 0), 100) / 100);
  const pt = (t, r) => [cx + r * Math.cos(ang(t)), cy - r * Math.sin(ang(t))];
  const arc = (a, b, col) => {
    const [x1, y1] = pt(a, R), [x2, y2] = pt(b, R);
    return sv('path', { d: `M${x1},${y1}A${R},${R} 0 0 1 ${x2},${y2}`, fill: 'none', stroke: col, 'stroke-width': 10, 'stroke-linecap': 'butt' });
  };
  const kids = [arc(0, 30, 'var(--down)'), arc(30.8, 69.2, 'var(--line)'), arc(70, 100, 'var(--up)')];
  if (isNum(temp)) {
    const [nx, ny] = pt(temp, R - 14);
    kids.push(sv('line', { x1: cx, y1: cy, x2: nx, y2: ny, stroke: 'var(--text)', 'stroke-width': 3, 'stroke-linecap': 'round' }));
    kids.push(sv('circle', { cx, cy, r: 5, fill: 'var(--text)' }));
  }
  return sv('svg', { viewBox: `0 0 ${W} ${size / 2 + 12}`, width: W, height: size / 2 + 12, 'aria-hidden': 'true' }, kids);
}

/* 横棒（0 を中心に左右）。rows: [{label, v, text, onclick}] */
function divBars(rows, opts = {}) {
  const list = rows.filter((r) => isNum(r.v));
  if (!list.length) return null;
  const max = opts.max || Math.max(...list.map((r) => Math.abs(r.v)), 0.0001);
  return h('div', { class: 'bars' }, list.map((r) => {
    const w = Math.min(Math.abs(r.v) / max, 1) * 50;
    const fill = h('i', { class: 'bar__fill', style: `${r.v >= 0 ? 'left:50%' : `left:${50 - w}%`};width:${w}%;background:${COLOR(tone(r.v))}` });
    return h(r.onclick ? 'button' : 'div', { class: 'bar' + (r.onclick ? ' bar--btn' : ''), type: r.onclick ? 'button' : null, onclick: r.onclick || null }, [
      h('span', { class: 'bar__label', text: r.label }),
      h('span', { class: 'bar__track' }, fill),
      h('span', { class: 'bar__val num ' + tone(r.v), text: r.text != null ? r.text : pct(r.v) }),
    ]);
  }));
}

/* 業種のタイル（騰落率で色の濃さを変える） */
function heatCell(name, v, onclick) {
  const a = isNum(v) ? Math.min(Math.abs(v) / 3, 1) : 0;
  const col = v > 0 ? 'var(--up)' : v < 0 ? 'var(--down)' : 'var(--muted)';
  const strong = a > 0.5;
  return h('button', {
    class: 'heat__cell', type: 'button', onclick,
    style: `background:color-mix(in srgb, ${col} ${Math.round(8 + a * 78)}%, var(--surface));color:${strong ? '#fff' : 'var(--text)'}`,
  }, [h('span', { class: 'heat__name', text: name }), h('span', { class: 'heat__pct num', text: pct(v, 2) })]);
}

/* ==================== データの読み方 ==================== */
function slotTime(s) { const e = entry(s); return e ? hm(e.updated_at) : ''; }
function nikkei(slot) {
  const d = sd(slot);
  if (!d) return null;
  if (d.indices && d.indices.nikkei) return d.indices.nikkei;
  return null;
}
/* 今日のひとこと（区分ごとにいちばん新しい読み） */
function heroText(slot) {
  const d = sd(slot) || {};
  if (slot === 'taibike' && d.ai_review && d.ai_review.headline) return { src: d.ai_review, kind: '大引の振り返り', ch: 'summary' };
  if (d.ai_commentary && d.ai_commentary.headline) return { src: d.ai_commentary, kind: SLOT_LABEL[slot] + 'の見立て', ch: 'move' };
  if (d.commentary && d.commentary.headline) {
    const secs = arr(d.commentary.sections);
    return { src: { headline: d.commentary.headline, gist: (secs[0] || {}).body || '' }, kind: '自動の要約', ch: 'move' };
  }
  return null;
}
/* 振り返り: 大引ならその日の、寄り前・前場なら前営業日の大引の分 */
function reviewOf(slot) {
  const d = sd(slot) || {};
  if (d.ai_review && d.ai_review.headline) return { r: d.ai_review, label: '大引の振り返り' };
  if (slot !== 'taibike') {
    const pre = sd('preopen');
    if (pre && pre.prev_review && pre.prev_review.headline) return { r: pre.prev_review, label: '前営業日の大引の振り返り' };
  }
  return null;
}
const MOVER_KIND = { disc: ['開示', 'disc'], news: ['報道', 'news'], group: ['業種ぐるみ', 'grp'], none: ['材料は見当たらない', ''] };
function moverReason(row) {
  if (!row) return null;
  const k = MOVER_KIND[row.kind] || null;
  let text = '';
  if (row.kind === 'disc') text = (arr(row.disc)[0] || {}).title || '';
  else if (row.kind === 'news') text = (arr(row.news)[0] || {}).title || (arr(row.said).find((s) => !s.list) || {}).text || '';
  else if (row.kind === 'group' && row.grp) text = `${row.grp.g}が平均 ${pct(row.grp.avg, 1)}（${arr(row.grp.names).slice(0, 3).join('・')}）`;
  return k ? { tag: k[0], cls: k[1], text } : null;
}
function moversMap(slot) {
  const m = new Map();
  const d = sd(slot);
  arr(d && d.newsflow && d.newsflow.movers && d.newsflow.movers.rows).forEach((r) => m.set(r.code, r));
  return m;
}

function markOv(el, id, order) {
  if (!el) return null;
  if (id) el.id = id;
  if (order) el.style.order = String(order);
  return el;
}
const OV_JUMPS = [
  ['story', '解説'],
  ['ov-world', '市場'],
  ['ov-state', '状態'],
  ['ov-sector', '業種'],
  ['ov-movers', '銘柄'],
  ['ov-cand', '候補'],
  ['ov-news', 'ニュース'],
  ['ov-cal', '予定'],
];
function renderOverview() {
  const slot = S.slot;
  if (!sd(slot)) return [noSlotCard()];
  const hero = markOv(safe('ひとこと', () => heroCard(slot)), 'ov-hero', 1);
  const idx = markOv(safe('日経平均', () => (slot === 'preopen' ? openCard(slot) : indexCard(slot))), 'ov-index', 2);
  const story = markOv(safe('相場の解説', () => storyCard(slot)), 'story', 3);
  const world = markOv(safe('世界の市場', () => worldCard(slot)), 'ov-world', 4);
  const state = markOv(safe('相場の状態', () => stateCard(slot)), 'ov-state', 5);
  const sector = markOv(safe('業種', () => (slot === 'preopen' ? usSectorCard(slot) : sectorHeatCard(slot))), 'ov-sector', 6);
  const movers = markOv(safe('動いた銘柄', () => moversCard(slot)), 'ov-movers', 7);
  const cand = markOv(safe('買い候補', () => candidatesCard(slot)), 'ov-cand', 8);
  const news = markOv(safe('ニュースの要点', () => newsTopicsCard(slot)), 'ov-news', 9);
  const cal = markOv(safe('これからの予定', () => scheduleCard(slot)), 'ov-cal', 10);
  const chs = markOv(safe('分析を読む', () => chapterListCard(slot)), 'ov-chapters', 11);
  return [
    h('div', { class: 'ov' }, [
      h('div', { class: 'ov__top' }, [hero, idx].filter(Boolean)),
      h('div', { class: 'ov__body' }, [
        h('div', { class: 'ov__main' }, [story, sector, movers, cand].filter(Boolean)),
        h('div', { class: 'ov__side' }, [world, state, news, cal, chs].filter(Boolean)),
      ]),
    ]),
  ];
}
function noSlotCard() {
  const have = SLOTS.filter((s) => entry(s));
  return card(null, [
    empty(have.length ? `${SLOT_LABEL[S.slot] || ''}のデータはまだありません` : 'データを読み込めませんでした'),
    ...have.map((s) => h('button', { class: 'linkbtn', type: 'button', text: `${SLOT_LABEL[s]}（${slotTime(s)}）を見る`, onclick: () => setSlot(s, true) })),
  ]);
}

function heroCard(slot) {
  const t = heroText(slot);
  const d = sd(slot);
  const th = d.thermo, ph = d.phase, rk = d.risk;
  const chips = [];
  if (ph && ph.label) chips.push(badge('局面 ' + ph.label, toneBadge(ph.tone)));
  if (th && isNum(th.temp)) chips.push(badge(`温度 ${th.temp}・${th.zone || ''}`, 'plain'));
  if (rk && rk.label) chips.push(badge(rk.label, toneBadge(rk.tone)));
  if (d.divergence && d.divergence.label && slot !== 'preopen') chips.push(badge('日経とTOPIX ' + d.divergence.label, 'plain'));
  if (!t) return card(null, [empty('まだ今日の見立てがありません'), h('div', { class: 'chips' }, chips)], { cls: 'hero' });
  const [body, so] = splitSo(t.src.gist || '');
  const when = hm(t.src.generated_at) || slotTime(slot);
  return h('section', { class: 'card hero' }, [
    h('div', { class: 'hero__kicker' }, [badge(t.kind), when ? h('span', { text: when + ' 作成' }) : null]),
    h('h2', { class: 'hero__title', text: t.src.headline }),
    body ? h('p', { class: 'hero__gist' }, rich(body)) : null,
    soLine(so),
    chips.length ? h('div', { class: 'chips' }, chips) : null,
    t.ch === 'summary' ? h('button', { class: 'linkbtn', type: 'button', text: '振り返りを読む', onclick: () => go('analysis', t.ch) })
      : sd(slot).ai_commentary === t.src || d.recap ? h('button', { class: 'linkbtn', type: 'button', text: '相場の解説を読む', onclick: scrollToStory })
        : h('button', { class: 'linkbtn', type: 'button', text: '値動きの読みを読む', onclick: () => go('analysis', t.ch) }),
  ]);
}

function indexCard(slot) {
  const d = sd(slot);
  const nk = nikkei(slot);
  if (!nk) return card('日経平均', empty('指数を取得できませんでした'));
  const stale = nk.stale || (nk.asof && S.data.date && nk.asof !== S.data.date);
  const t = tone(nk.change_pct);
  const why = d.why || {};
  const line = why.path && why.path.line;
  const chart = intradayChart(line) || lineChart(arr(d.index_trend && d.index_trend.series), { label: '日経平均の推移' });
  const st = (d.phase && d.phase.state) || {};
  const notes = [];
  if (isNum(d.index_trend && d.index_trend.d5)) notes.push(`5日 ${pct(d.index_trend.d5)}`);
  if (isNum(st.dev25)) notes.push(`25日線から ${pct(st.dev25, 1)}`);
  if (isNum(st.from_high)) notes.push(`高値から ${pct(st.from_high, 1)}`);
  const sub = [];
  const ix = d.indices || {};
  if (ix.topix) sub.push(['TOPIX', ix.topix.close, ix.topix.change_pct, 2]);
  const growth = arr(why.world).find((w) => w.key === 'growth');
  if (growth) sub.push(['グロース250', growth.last, growth.pct, 2]);
  if (ix.jpx400 && sub.length < 3) sub.push(['JPX日経400', ix.jpx400.close, ix.jpx400.change_pct, 0]);
  const core = arr(why.world).find((w) => w.key === 'core30');
  if (core && sub.length < 3) sub.push(['Core30', core.last, core.pct, 2]);
  return h('section', { class: 'card' }, [
    h('div', { class: 'idx__top' }, [
      h('div', {}, [
        h('div', { class: 'idx__label', text: `日経平均・${slot === 'zenba' ? '前引け' : '大引け'}${stale ? '（前営業日の値）' : ''}` }),
        h('div', { class: 'idx__price num', text: fmt(nk.close, 2) }),
        h('div', { class: 'idx__chg num ' + t, text: `${sgn(nk.change, 0)}円  ${pct(nk.change_pct)}` }),
      ]),
      d.breadth ? h('div', { style: 'text-align:right' }, [
        h('div', { class: 'idx__label', text: '値上がり／値下がり' }),
        h('div', { class: 'num', style: 'font-size:18px;font-weight:800' }, [h('span', { class: 'up', text: String(d.breadth.up) }), ' / ', h('span', { class: 'down', text: String(d.breadth.down) })]),
        h('div', { class: 'idx__note', text: '225銘柄' }),
      ]) : null,
    ]),
    chart ? h('div', { class: 'idx__chart' }, chart) : null,
    rangeBar(nk),
    notes.length ? h('div', { class: 'idx__note', style: 'margin-top:8px', text: notes.join('　') }) : null,
    sub.length ? h('div', { class: 'subidx' }, sub.map(([l, v, p, dd]) => h('div', { class: 'subidx__item' }, [
      h('div', { class: 'subidx__label', text: l }),
      h('div', { class: 'subidx__val num', text: fmt(v, dd) }),
      h('div', { class: 'subidx__chg num ' + tone(p), text: pct(p) })]))) : null,
  ]);
}
function rangeBar(nk) {
  if (!isNum(nk.high) || !isNum(nk.low) || !(nk.high > nk.low)) return null;
  const prev = isNum(nk.change) ? nk.close - nk.change : null;
  const lo = Math.min(nk.low, prev || nk.low), hi = Math.max(nk.high, prev || nk.high);
  const p = (v) => ((v - lo) / (hi - lo)) * 100;
  const dots = [];
  if (isNum(prev)) dots.push(h('i', { class: 'range__dot', style: `left:${p(prev)}%;background:var(--muted)`, title: '前日の終値' }));
  if (isNum(nk.open)) dots.push(h('i', { class: 'range__dot', style: `left:${p(nk.open)}%;background:var(--surface);border-color:var(--text-2)`, title: '始値' }));
  dots.push(h('i', { class: 'range__dot', style: `left:${p(nk.close)}%;background:${COLOR(tone(nk.change_pct))}`, title: '終値' }));
  return h('div', { class: 'range' }, [
    h('div', { class: 'range__bar' }, [h('i', { class: 'range__fill', style: `left:${p(nk.low)}%;width:${p(nk.high) - p(nk.low)}%;background:var(--line)` }), ...dots]),
    h('div', { class: 'range__labels num' }, [h('span', { text: `安値 ${fmt(nk.low, 0)}` }), h('span', { text: `始値 ${fmt(nk.open, 0)}` }), h('span', { text: `高値 ${fmt(nk.high, 0)}` })]),
  ]);
}

/* 寄り前: 寄りの目安（先物ベース／簡易推計。予測ではない） */
function openCard(slot) {
  const d = sd(slot);
  const io = d.implied_open;
  const prev = d.carryover && d.carryover.prev_session && d.carryover.prev_session.indices && d.carryover.prev_session.indices.nikkei;
  const prevClose = (io && io.prev_close) || (prev && prev.close);
  const fut = arr(d.overnight && d.overnight.futures).find((f) => f.key === 'nk');
  const kids = [];
  if (io && isNum(io.gap_pct)) {
    const est = isNum(prevClose) ? prevClose * (1 + io.gap_pct / 100) : null;
    const model = io.model || io;
    const contribs = arr(model.contributions).filter((c) => c && isNum(c.value));
    kids.push(h('div', { class: 'idx__top' }, [
      h('div', {}, [
        h('div', { class: 'idx__label', text: '日経平均・寄りの目安' }),
        h('div', { class: 'idx__price num ' + tone(io.gap_pct), text: pct(io.gap_pct) }),
        h('div', { class: 'idx__chg num', text: est ? `およそ ${fmt(est, 0)}円（${sgn(io.gap, 0)}円）` : '' }),
      ]),
      prev ? h('div', { style: 'text-align:right' }, [
        h('div', { class: 'idx__label', text: `前日の終値 ${md(prev.asof)}` }),
        h('div', { class: 'num', style: 'font-size:18px;font-weight:800', text: fmt(prev.close, 0) }),
        h('div', { class: 'num ' + tone(prev.change_pct), style: 'font-weight:800;font-size:14px', text: pct(prev.change_pct) }),
      ]) : null,
    ]));
    if (contribs.length) {
      kids.push(h('div', { class: 'idx__subhead', text: io.method === 'futures' ? '参考：米株・為替の簡易モデル寄与' : '目安への寄与' }));
      kids.push(divBars(contribs.map((c) => ({ label: c.driver, v: c.value, text: pct(c.value) }))));
    }
    const movesText = contribs.map((c) => `${c.driver} ${c.display}`).join('・');
    let noteText = '';
    if (io.method === 'futures') {
      const head = isNum(io.futures_last) ? `日経平均先物（${fmt(io.futures_last, 0)}${io.asof ? '・' + io.asof : ''}）と前日終値の差です。` : '日経平均先物と前日終値の差です。';
      const modInfo = isNum(model.gap_pct) ? `参考の簡易モデル推計は ${pct(model.gap_pct)}` + (movesText ? `（元の値動き: ${movesText}）` : '') + '。' : '';
      noteText = `${head}${modInfo}予測ではありません。`;
    } else {
      const f = model.formula ? `${model.formula}。` : '';
      noteText = `${io.method_label || '簡易推計'}: ${f}米国株と為替を機械的に当てはめた目安で、予測ではありません。` + (movesText ? `（元の値動き: ${movesText}）` : '');
    }
    kids.push(h('p', { class: 'note', text: noteText }));
  } else if (prev) {
    kids.push(h('div', { class: 'idx__label', text: `前営業日の日経平均（${md(prev.asof)}）` }), h('div', { class: 'idx__price num', text: fmt(prev.close, 2) }),
      h('div', { class: 'idx__chg num ' + tone(prev.change_pct), text: `${sgn(prev.change, 0)}円  ${pct(prev.change_pct)}` }));
  } else return card('寄りの目安', empty('まだ計算できていません'));
  if ((!io || io.method !== 'futures') && fut && fut.fresh && isNum(fut.last)) {
    kids.push(h('p', { class: 'note', text: `日経平均先物 ${fmt(fut.last, 0)}（${fut.time}）` }));
  }
  const ps = d.carryover && d.carryover.prev_session;
  if (ps && ps.why) kids.push(h('p', { class: 'note', text: '前営業日: ' + ps.why }));
  return h('section', { class: 'card' }, kids);
}

/* 相場の解説（DESIGN.md 40・42章）: 証券会社の引け後レポートの形。この1枚を読めば、その日の相場で何が起き、なぜ起き、
   何を意味し、次に何が控えているかを人に説明できるように。Routine の ai_commentary を全文で
   （相場概況 → 材料と背景 → 物色とテーマ＋注目銘柄 → 各社の見方 → アナリストの視点＋支え／重し → 今後の焦点）。
   まだ無ければ、各社の市況記事の書き出し・株探の本日のポイント・記事が挙げた材料株を、記事の言葉のまま出所つきで並べる。
   どちらも無ければルールベースの要約。 */
const STORY_TITLE = { preopen: '寄り前の解説', zenba: '前場の解説', taibike: '今日の相場の解説' };
/* 節の種類（Routine が kind で書く）と区分ごとの名前。この順に並べる */
const STORY_KINDS = ['flow', 'drivers', 'sectors', 'view', 'ahead'];
const STORY_KIND_LABEL = {
  taibike: { flow: '相場概況', drivers: '材料と背景', sectors: '物色とテーマ', view: 'アナリストの視点', ahead: '今後の焦点' },
  zenba: { flow: '前場の概況', drivers: '材料と背景', sectors: '物色とテーマ', view: 'アナリストの視点', ahead: '後場の焦点' },
  preopen: { flow: '海外市場', drivers: '材料と背景', sectors: '日本株への響き', view: 'アナリストの視点', ahead: '今日の焦点' },
};
function scrollToStory() {
  const el = document.getElementById('story');
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
}
/* レポートの1節: 種類の札 → 見出し（節の結論）→ 段落。「だから」の枠は出さない（見出しが結論を言う。42章） */
function reportSec(s, label) {
  const paras = String(s.body || s.text || '').split(/\n+/).map((x) => x.trim()).filter(Boolean);
  return h('div', { class: 'rpt' }, [
    label ? h('div', { class: 'rpt__kind', text: label }) : null,
    s.title ? h('h3', { class: 'rpt__title', text: s.title }) : null,
    ...paras.map((x) => h('p', { class: 'rpt__body' }, rich(x))),
    s.codes ? stockChips(s.codes) : null,
  ]);
}
/* 支えになる材料／重しになる材料（レポートの強気材料・弱気材料の欄） */
function storyFactors(f) {
  const col = (list, title, cls) => (arr(list).length ? h('div', { class: 'sfac sfac--' + cls }, [
    h('div', { class: 'sfac__title', text: title }),
    h('ul', { class: 'sfac__list' }, arr(list).map((x) => h('li', {}, rich(x)))),
  ]) : null);
  const kids = [col(f && f.up, '支えになる材料', 'up'), col(f && f.down, '重しになる材料', 'down')].filter(Boolean);
  return kids.length ? h('div', { class: 'sfacs' }, kids) : null;
}
function storyCard(slot) {
  const d = sd(slot);
  const ac = d.ai_commentary && arr(d.ai_commentary.sections).length ? d.ai_commentary : null;
  const rc = d.recap || {};
  const arts = arr(rc.articles);
  const sub = (text) => h('div', { class: 'story__sub', text });
  const kids = [];
  let meta = '', foot = '';
  if (ac) {
    const hero = heroText(slot);
    // 見出しだけ（要は・だからは出さない。寄り前・前場はひとことが同じ見出しなので出さない）
    if (!hero || hero.src !== ac) kids.push(h('h3', { class: 'story__head', text: ac.headline }));
    const labels = STORY_KIND_LABEL[slot] || STORY_KIND_LABEL.taibike;
    const rank = (s) => { const i = STORY_KINDS.indexOf(s.kind); return i < 0 ? 2.5 : i; };
    const secs = arr(ac.sections).map((s, i) => ({ s, i })).sort((x, y) => rank(x.s) - rank(y.s) || x.i - y.i).map((x) => x.s);
    const hasKind = secs.some((s) => STORY_KINDS.includes(s.kind));
    let viewsDone = false;
    const addViews = () => {
      if (viewsDone) return;
      viewsDone = true;
      if (arr(ac.views).length) kids.push(sub('各社の見方'), storyViews(ac.views));
      else if (arts.length) kids.push(sub('各社の市況記事'), h('div', {}, arts.map((a) => newsRow({ title: a.title, url: a.url, t: a.at, source: `${a.outlet}・${a.kind}` }))));
    };
    let pointsDone = false;
    const addPoints = () => {
      if (pointsDone) return;
      pointsDone = true;
      if (arr(ac.points).length) kids.push(sub('注目銘柄'), storyPoints(ac.points));
    };
    let factorsDone = false;
    const addFactors = () => {
      if (factorsDone) return;
      factorsDone = true;
      const f = storyFactors(ac.factors);
      if (f) kids.push(f);
    };
    secs.forEach((s) => {
      if (s.kind === 'view' || s.kind === 'ahead') { addPoints(); addViews(); }
      if (s.kind === 'ahead') addFactors();
      kids.push(reportSec(s, hasKind ? labels[s.kind] : null));
      if (s.kind === 'sectors') addPoints();
      if (s.kind === 'view') addFactors();
    });
    addPoints(); addViews(); addFactors();
    kids.push(sourcesBlock(ac.sources));
    const ai = String(ac.method || '').split(' ')[0] || 'AI';
    meta = `${ai} の解説・${hm(ac.generated_at) || slotTime(slot)}`;
    foot = `各社の市況記事・報道・取得したデータを ${ai} が突き合わせて書いた解説です。理由は記事が伝えたもの、読みは ${ai} の見方で、予測ではありません。`;
  } else if (arts.length) {
    kids.push(h('p', { class: 'note', style: 'margin:0 0 4px', text: 'AI の読みはまだありません。各社の市況記事の書き出しを、記事の言葉のまま並べています。' }));
    kids.push(h('div', { class: 'views' }, arts.map((a) => h('div', { class: 'view' }, [
      h('div', { class: 'view__who' }, [badge(a.outlet, 'plain'), h('span', { text: [a.kind, hm(a.at)].filter(Boolean).join('・') })]),
      h('a', { class: 'view__title', href: a.url, target: '_blank', rel: 'noopener', text: a.title }),
      // 記事の言葉のまま（銭・全角の小数点など記事の数字の書き方を崩さないよう rich は通さない）
      a.lead ? h('p', { class: 'view__text', text: a.lead }) : null,
      arr(a.points).length ? h('ul', { class: 'bullets', style: 'margin-top:8px' }, a.points.map((x) => h('li', { text: x }))) : null,
    ]))));
    if (arr(rc.stocks).length) kids.push(sub('記事が挙げた材料株（株探）'), storyStocks(rc.stocks));
    meta = '記事から（自動）';
    foot = '株探・トレーダーズ・ウェブ・時事通信・ウエルスアドバイザーの市況記事から、書き出しと理由の1文を機械で取り出したものです。';
  } else {
    const secs = arr(d.commentary && d.commentary.sections);
    if (!secs.length) return null;
    kids.push(readList(secs));
    meta = '自動の要約';
  }
  return card(STORY_TITLE[slot] || '相場の解説', kids, { id: 'story', cls: 'story', meta, foot });
}
function storyPoints(points) {
  return h('div', { class: 'pts' }, arr(points).map((p) => h('div', { class: 'pt' }, [
    h('h3', { class: 'pt__title', text: p.title }),
    h('p', { class: 'pt__body' }, rich(p.body)),
    stockChips(p.codes),
    p.source && p.source.url ? h('a', { class: 'pt__src', href: p.source.url, target: '_blank', rel: 'noopener', text: '出典: ' + trunc(p.source.title, 48) }) : null,
  ])));
}
function storyViews(views) {
  return h('div', { class: 'views' }, arr(views).map((v) => h('div', { class: 'view' }, [
    h('div', { class: 'view__who' }, [v.outlet ? badge(v.outlet, 'plain') : null,
      v.url ? h('a', { href: v.url, target: '_blank', rel: 'noopener', text: trunc(v.title || '記事', 40) }) : null]),
    h('p', { class: 'view__text' }, rich(v.text)),
  ])));
}
function storyStocks(rows) {
  return h('div', { class: 'rows' }, arr(rows).slice(0, 10).map((x) => h('button', { class: 'row', type: 'button', onclick: () => openStock(x.code, x.name) }, [
    h('div', { class: 'row__name' }, [clean(x.name), h('span', { class: 'row__code', text: x.code })]),
    h('div', { class: 'row__right' }, h('div', { class: 'row__pct num ' + (x.up ? 'up' : 'down'), text: isNum(x.pct) ? pct(x.pct, 1) : (x.up ? '上げ' : '下げ') })),
    h('div', { class: 'row__why', text: x.why }),
  ])));
}

function worldCard(slot) {
  const us = pick('us', slot) || {};
  const mv = arr((pick('macro_view', slot) || {}).rows);
  const row = (k) => mv.find((r) => r.key === k);
  const tiles = [];
  const usAsof = (us.spx && us.spx.asof) || '';
  [['spx', 'S&P500'], ['ndq', 'NASDAQ'], ['sox', 'SOX半導体']].forEach(([k, l]) => {
    const q = us[k];
    if (q) tiles.push({ label: l, val: fmt(q.last, q.last > 1000 ? 0 : 2), chg: q.change_pct, chgText: pct(q.change_pct), series: q.series, asof: md(q.asof) });
  });
  [['usdjpy', 'ドル円', 2], ['us10y', '米10年', 3], ['jp10y', '日本10年', 3], ['wti', '原油WTI', 2], ['gold', '金', 0]].forEach(([k, l, dd]) => {
    const r = row(k);
    if (!r) return;
    const rate = r.unit === '%';
    tiles.push({ label: l, val: fmt(r.last, rate ? 2 : dd) + (rate ? '%' : ''), chg: r.d1, chgText: rate ? `${sgn(r.d1, 0)}bp` : pct(r.d1), series: r.spark, invertTone: false });
  });
  const vix = us.vix;
  if (vix) tiles.push({ label: 'VIX', val: fmt(vix.last, 1), chg: vix.change_pct, chgText: pct(vix.change_pct, 1), series: vix.series, asof: md(vix.asof) });
  if (!tiles.length) return card('世界の市場', empty('取得できませんでした'));
  return card('世界の市場', h('div', { class: 'tiles' }, tiles.map((t) => h('div', { class: 'tile' }, [
    h('div', { class: 'tile__label', text: t.label }),
    h('div', { class: 'tile__val num', text: t.val }),
    h('div', { class: 'tile__chg num ' + tone(t.chg), text: t.chgText }),
    spark(arr(t.series).slice(-40), 96, 22),
  ]))), { meta: usAsof ? `米国は ${md(usAsof)} の引け` : null, more: ['マクロ', () => go('analysis', 'macro')] });
}

function stateCard(slot) {
  const d = sd(slot);
  const th = d.thermo || {};
  const ph = d.phase || {};
  const tech = d.technical || {};
  const st = tech.state || {};
  const br = tech.breadth || {};
  const stats = [];
  if (ph.label) stats.push(['局面', ph.label, ph.state && isNum(ph.state.dev25) ? `25日線から ${pct(ph.state.dev25, 1)}` : '']);
  if (isNum(st.rsi)) stats.push(['RSI(14)', String(Math.floor(st.rsi)), st.rsi >= 70 ? '買われすぎの域' : st.rsi <= 30 ? '売られすぎの域' : '中立の範囲']);
  if (isNum(br.p25)) stats.push(['25日線より上', br.p25 + '%', `${br.n || 510}銘柄中`]);
  if (isNum(br.ratio)) stats.push(['騰落レシオ', fmt(br.ratio, 0), '25日']);
  const left = h('div', { class: 'gauge' }, [gauge(th.temp), h('div', { class: 'gauge__num num', text: isNum(th.temp) ? String(th.temp) : '—' }), h('div', { class: 'gauge__zone', text: `相場温度・${th.zone || '—'}` })]);
  const kids = [h('div', { class: 'state' }, [left, h('div', { class: 'stats' }, stats.slice(0, 4).map(([l, v, s]) => h('div', { class: 'stat' }, [
    h('div', { class: 'stat__label', text: l }), h('div', { class: 'stat__val', text: v }), s ? h('div', { class: 'stat__sub', text: s }) : null])))])];
  const b = d.breadth;
  const prime = d.sectors33 && d.sectors33.prime;
  const bar = (up, down, label) => {
    const tot = up + down || 1;
    return h('div', { class: 'breadth' }, [
      h('div', { class: 'breadth__bar' }, [h('i', { style: `width:${(up / tot) * 100}%;background:var(--up)` }), h('i', { style: `width:${(down / tot) * 100}%;background:var(--down)` })]),
      h('div', { class: 'breadth__labels num' }, [h('span', { class: 'up', text: `上昇 ${fmt(up)}` }), h('span', { class: 'muted', text: label }), h('span', { class: 'down', text: `下落 ${fmt(down)}` })]),
    ]);
  };
  if (prime && isNum(prime.up)) kids.push(bar(prime.up, prime.down, `東証プライム ${fmt(prime.total)}銘柄`));
  else if (b && isNum(b.up)) kids.push(bar(b.up, b.down, '日経225'));
  if (slot === 'preopen' && d.risk && arr(d.risk.reasons).length) {
    kids.push(h('ul', { class: 'bullets', style: 'margin-top:12px' }, arr(d.risk.reasons).slice(0, 3).map((r) => h('li', {}, rich(r)))));
  }
  const tp = isNum(th.temp_before) ? `10営業日前は ${th.temp_before}` : '';
  return card('相場の状態', kids, { meta: tp, more: ['温度と局面', () => go('analysis', 'temp')] });
}

function sectorHeatCard(slot) {
  const d = sd(slot);
  const rows = arr(d.sectors33 && d.sectors33.rows);
  if (!rows.length) {
    const jp = arr(d.sectors_jp);
    if (!jp.length) return card('業種', empty('業種の騰落を取得できませんでした'));
    return card('業種（225の平均）', h('div', { class: 'heat' }, jp.map((r) => heatCell(r.sector, r.avg_pct, () => go('analysis', 'sector')))), { more: ['くわしく', () => go('analysis', 'sector')] });
  }
  const s33 = d.sectors33;
  return card('東証33業種', [
    h('div', { class: 'heat' }, rows.map((r) => heatCell(r.sector.replace(/業$/, '').replace('・', '・'), r.change_pct, () => go('analysis', 'sector')))),
    h('div', { class: 'heat__legend' }, [h('span', { text: `上昇 ${s33.up ?? '—'}業種` }), h('span', { text: s33.timestamp ? s33.timestamp + ' 時点' : '' }), h('span', { text: `下落 ${s33.down ?? '—'}業種` })]),
  ], { more: ['くわしく', () => go('analysis', 'sector')] });
}
function usSectorCard(slot) {
  const d = sd(slot);
  const us = Object.values(d.sectors_us || {}).filter((r) => isNum(r.change_pct)).sort((a, b) => b.change_pct - a.change_pct);
  const so = d.sector_outlook || {};
  const kids = [];
  if (us.length) kids.push(h('div', { class: 'heat' }, us.map((r) => heatCell(r.label, r.change_pct, () => go('analysis', 'sector')))));
  const col = (title, list, cls) => h('div', {}, [h('div', { class: 'col__title ' + cls, text: title }),
    ...arr(list).slice(0, 4).map((r) => h('div', { style: 'font-size:13.5px;line-height:1.7', text: r.sector }))]);
  if (arr(so.tailwind).length || arr(so.headwind).length) {
    kids.push(h('div', { class: 'cols2', style: 'margin-top:12px' }, [col('追い風になりやすい', so.tailwind, 'up'), col('重くなりやすい', so.headwind, 'down')]));
    kids.push(h('p', { class: 'note', text: '米国の業種の動きを日本の業種に当てはめた連想で、予測ではありません。' }));
  }
  if (!kids.length) return card('米国の業種', empty('取得できませんでした'));
  return card('米国の業種と日本への連想', kids, { more: ['くわしく', () => go('analysis', 'sector')] });
}

function moverRows(rows, slot, n = 6) {
  const mm = moversMap(slot);
  return h('div', { class: 'rows' }, rows.slice(0, n).map((r) => {
    const why = moverReason(mm.get(r.code));
    return h('button', { class: 'row', type: 'button', onclick: () => openStock(r.code, r.name) }, [
      h('div', { class: 'row__name' }, [clean(r.name), h('span', { class: 'row__code', text: r.code })]),
      h('div', { class: 'row__right' }, [
        h('div', { class: 'row__pct num ' + tone(r.change_pct), text: pct(r.change_pct) }),
        isNum(r.price) ? h('div', { class: 'row__price num', text: fmt(r.price, r.price < 1000 && r.price % 1 ? 1 : 0) + '円' }) : null]),
      why && (why.text || why.cls) ? h('div', { class: 'row__why' }, [h('span', { class: 'tag tag--' + (why.cls || 'none'), text: why.tag }), h('span', { text: trunc(why.text, 60) })]) : null,
    ]);
  }));
}
function moversCard(slot) {
  const d = sd(slot);
  if (slot === 'preopen') {
    const list = arr(d.carryover && d.carryover.after_hours_kessan);
    if (!list.length) return null;
    return card('前営業日の引け後の開示', h('div', { class: 'rows' }, list.slice(0, 6).map((r) => h('button', { class: 'row', type: 'button', onclick: () => openStock(r.code, r.name) }, [
      h('div', { class: 'row__name' }, [clean(r.name), h('span', { class: 'row__code', text: r.code })]),
      h('div', { class: 'row__right' }, h('span', { class: 'tag tag--disc', text: r.category || '開示' })),
      h('div', { class: 'row__why', text: trunc(r.title, 70) })]))), { meta: `${list.length}件`, more: ['決算と材料', () => go('analysis', 'material')] });
  }
  const tabs = [['value', '売買代金'], ['gainer', '値上がり'], ['loser', '値下がり']];
  const t = d.tables || {};
  const body = h('div', {});
  const draw = () => {
    body.textContent = '';
    const tb = t[S.movTab];
    body.appendChild(tb && arr(tb.rows).length ? moverRows(arr(tb.rows), slot) : empty('取得できませんでした'));
  };
  const seg = h('div', { class: 'seg', role: 'tablist' }, tabs.map(([k, l]) => h('button', {
    class: 'seg__btn', type: 'button', role: 'tab', 'aria-selected': String(S.movTab === k), text: l,
    onclick: (e) => { S.movTab = k; seg.querySelectorAll('.seg__btn').forEach((b) => b.setAttribute('aria-selected', String(b === e.currentTarget))); draw(); },
  })));
  draw();
  return card('動いた銘柄', [seg, body], { more: ['注目銘柄', () => go('analysis', 'stocks')], foot: '材料の照合は開示・見出し・記事の本文に社名かコードが出たかを機械で見たもの。見当たらないのは、見出しに名前が無いだけのこともあります。' });
}

function newsTopicsCard(slot) {
  const an = (sd(slot) || {}).ai_news || pick('ai_news', slot);
  const topics = arr(an && an.topics);
  if (topics.length) {
    return card('ニュースの要点', topics.slice(0, 3).map((t) => h('div', { class: 'topic' }, [
      h('h3', { class: 'topic__title', text: t.title }),
      stockChips(t.codes),
    ])), { more: ['ニュース', () => go('news')] });
  }
  const list = newsItems(slot).slice(0, 5);
  if (!list.length) return null;
  return card('ニュース', h('div', {}, list.map(newsRow)), { more: ['すべて', () => go('news')] });
}

function scheduleCard(slot) {
  const mf = pick('macro_flow', slot) || {};
  const mt = mf.meetings || {};
  const ind = pick('indicators', slot) || {};
  const kids = [];
  ['fomc', 'boj'].forEach((k) => {
    const m = mt[k];
    if (!m || !isNum(m.days) || m.days < 0 || m.days > 30) return;
    kids.push(h('div', { class: 'event' }, [
      h('div', { class: 'event__days num' }, [m.days === 0 ? '今日' : String(m.days), m.days ? h('small', { text: '日後' }) : null]),
      h('div', { class: 'event__what' }, [m.label, h('small', { text: `${md(m.start)}〜${md(m.end)}・結果は日本時間 ${md(m.jp_result)}` })]),
    ]));
  });
  const now = new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 16);
  const sched = arr(ind.schedule).filter((e) => !e.done && (e.at || '') >= now.slice(0, 13) && (e.imp === '高' || e.imp === '中'))
    .sort((a, b) => (a.at || '').localeCompare(b.at || '')).slice(0, 6);
  if (sched.length) {
    kids.push(h('div', { class: 'cal' }, sched.map((e) => h('div', { class: 'cal__row' }, [
      h('div', { class: 'cal__when num' }, [h('b', { text: hm(e.at) }), md(e.at)]),
      h('div', { class: 'cal__what' }, [e.imp === '高' ? h('span', { class: 'star', text: '★' }) : null, e.name,
        e.forecast && !String(e.name).includes('予想') ? h('small', { text: `予想 ${e.forecast}${e.prior ? '・前回 ' + e.prior : ''}` }) : null]),
    ]))));
  }
  if (!kids.length) return null;
  return card('これからの予定', kids, { more: ['指標', () => go('analysis', 'macro')] });
}

function chapterListCard(slot) {
  const rows = CHAPTERS.map((c) => {
    const head = safeHead(c, slot);
    if (!head) return null;
    return h('button', { class: 'row', type: 'button', onclick: () => go('analysis', c.id) }, [
      h('div', { style: 'min-width:0' }, [
        h('div', { class: 'tocitem__kicker' }, [h('span', { class: 'tocitem__no', text: c.name })]),
        h('div', { style: 'font-weight:700;font-size:14.5px;line-height:1.5', text: head.headline || '' })]),
      h('div', { class: 'row__right muted', style: 'font-size:20px', text: '›' }),
    ]);
  }).filter(Boolean);
  if (!rows.length) return null;
  return card('分析を読む', h('div', { class: 'rows' }, rows));
}

/* 買い候補: 2つの仕組み（押し目と225の形）を並べる。1か月比べてから絞る（DESIGN.md 41章） */
function candidatesCard(slot) {
  const d = sd(slot);
  const c = d && d.compare;
  if (!c || !c.asof) return null;
  const osh = arr(c.oshime), n225 = arr(c.n225);
  const inN = new Set(n225.map((p) => p.code)), inO = new Set(osh.map((p) => p.code));
  const aiWhy = {};
  // 押し目の理由（ai_picks）は、候補と同じ日の分だけ使う。前場は寄り前に書いた分を見る（区分より後の値は混ぜない）
  SLOTS.slice(0, SLOTS.indexOf(slot) + 1).forEach((s) => {
    const a = (sd(s) || {}).ai_picks;
    if (a && a.asof === c.asof) arr(a.items).forEach((p) => { aiWhy[p.code] = p.why; });
  });
  const rows = (list, whyOf, other) => h('div', { class: 'rows' }, list.map((p) => {
    const info = stockInfo(p.code);
    const why = whyOf(p);
    return h('button', { class: 'row', type: 'button', onclick: () => openStock(p.code, p.name) }, [
      h('div', { class: 'row__name' }, [info.name || clean(p.name || '') || p.code, h('span', { class: 'row__code', text: p.code })]),
      h('div', { class: 'row__right' }, [other.has(p.code) ? h('span', { class: 'tag tag--grp', text: '両方', style: 'margin-right:4px' }) : null,
        h('span', { class: 'tag', text: p.term === 'mid' ? '中期' : '短期' })]),
      why ? h('div', { class: 'row__why', text: trunc(why, 72) }) : null]);
  }));
  const block = (title, list, whyOf, other, none) => h('div', { class: 'cand' }, [
    h('h3', { class: 'cand__title', text: `${title}　${list.length}銘柄` }),
    list.length ? rows(list, whyOf, other) : empty(none)]);
  const s = c.summary || {};
  const line = (label, x) => (x && x.n ? `${label} ${x.n}件・平均${pct(x.avg, 1)}・勝ち${x.win}%` : `${label} 結果はまだ`);
  return card('買い候補', [
    block('押し目', osh, (p) => aiWhy[p.code] || '', inN, 'この日は候補なし'),
    block('225の形', n225, (p) => p.pattern_name || '', inO, c.n225_recorded ? 'この日は候補なし' : 'この日の記録なし'),
    h('p', { class: 'note', text: `2つの仕組みを${md(c.start)}から比べています。翌日の寄りで買い5営業日目の引けで売ると、${line('押し目', (s.oshime || {}).h5)}、${line('225の形', (s.n225 || {}).h5)}。` }),
  ], { meta: `${md(c.asof)}の引けで出た候補`, more: ['比べた成績', () => go('analysis', 'stocks')],
    foot: `どちらも機械がルールで選んだ銘柄で、売買の推奨ではありません。${md(c.decide_on)}ごろに成績を比べて、どちらを残すか決めます。` });
}

/* ==================== 分析（章） ==================== */
const CHAPTERS = [
  { id: 'summary', name: '振り返り', head: summaryHead, body: summaryBody },
  { id: 'move', name: '値動き', head: moveHead, body: moveBody, fig: moveFig },
  { id: 'sector', name: '業種とテーマ', head: sectorHead, body: sectorBody, fig: sectorFig },
  { id: 'material', name: '決算と材料', head: materialHead, body: materialBody },
  { id: 'macro', name: 'マクロと指標', head: macroHead, body: macroBody, fig: macroFig },
  { id: 'tech', name: 'テクニカル', head: techHead, body: techBody, fig: techFig },
  { id: 'temp', name: '温度と局面', head: tempHead, body: tempBody, fig: tempFig },
  { id: 'stocks', name: '注目銘柄', head: stocksHead, body: stocksBody },
  { id: 'weekly', name: '週報', head: weeklyHead, body: weeklyBody, fig: weeklyFig, noSlot: true },
];
const chapterById = (id) => CHAPTERS.find((c) => c.id === id);
function safeHead(c, slot) {
  try { return c.head(slot); } catch (e) { ERRS.push({ name: c.name + 'の頭', msg: String(e.message || e) }); return null; }
}

function activeChapterId(slot) {
  if (S.chapter && chapterById(S.chapter)) return S.chapter;
  if (S.lastChapter && chapterById(S.lastChapter) && safeHead(chapterById(S.lastChapter), slot)) return S.lastChapter;
  const first = CHAPTERS.find((c) => safeHead(c, slot));
  return first ? first.id : CHAPTERS[0].id;
}
function chapterRailItems(slot, activeId, onPick) {
  return CHAPTERS.map((c, i) => {
    const head = safeHead(c, slot);
    let fig = null;
    if (head && c.fig) { try { fig = c.fig(slot); } catch (e) { fig = null; } }
    return h('button', {
      class: 'tocitem' + (head ? '' : ' tocitem--off') + (c.id === activeId ? ' is-active' : ''),
      type: 'button',
      'aria-current': c.id === activeId ? 'true' : null,
      onclick: () => { S.chTocOpen = false; onPick(c.id); },
    }, [
      h('div', { style: 'min-width:0' }, [
        h('div', { class: 'tocitem__kicker' }, [h('span', { class: 'tocitem__no', text: String(i + 1).padStart(2, '0') }), h('span', { text: c.name })]),
        h('div', { class: 'tocitem__title', text: head ? head.headline : 'この区分にはありません' })]),
      fig ? h('div', { class: 'tocitem__fig' }, fig) : null,
    ]);
  });
}
function buildChapterPane(c, slot) {
  const head = safeHead(c, slot);
  const out = [];
  if (!head) {
    const alt = SLOTS.filter((s) => s !== slot && entry(s) && safeHead(c, s));
    out.push(card(null, [empty(`${c.name}は${SLOT_LABEL[slot]}にはありません`),
      ...alt.map((s) => h('button', { class: 'linkbtn', type: 'button', text: `${SLOT_LABEL[s]}の${c.name}を見る`, onclick: () => setSlot(s, true) }))]));
  } else {
    out.push(safe(c.name + 'の頭', () => chapterHead(c, head)));
    safeAll(c.body(slot) || []).forEach((n) => out.push(n));
  }
  out.push(chapterNav(c));
  return out;
}
function renderAnalysisView(slot, forceChapterId) {
  const activeId = forceChapterId || activeChapterId(slot);
  S.lastChapter = activeId;
  const c = chapterById(activeId) || CHAPTERS[0];
  const pickCh = (id) => { S.lastChapter = id; go('analysis', id, true); };

  const pillScroll = h('div', { class: 'chbar__scroll', role: 'tablist', 'aria-label': '分析の章' }, CHAPTERS.map((ch) => {
    const has = !!safeHead(ch, slot);
    const sel = ch.id === activeId;
    return h('button', {
      class: 'chbar__btn' + (has ? '' : ' is-off'),
      type: 'button',
      role: 'tab',
      'aria-selected': String(sel),
      text: ch.name,
      onclick: () => { S.chTocOpen = false; pickCh(ch.id); },
    });
  }));
  const pillBar = h('div', { class: 'chbar' }, [
    pillScroll,
    h('button', {
      class: 'chbar__toc',
      type: 'button',
      'aria-expanded': String(!!S.chTocOpen),
      text: S.chTocOpen ? '閉じる' : '一覧',
      onclick: () => { S.chTocOpen = !S.chTocOpen; render(); },
    }),
  ]);
  const mobileToc = S.chTocOpen ? h('div', { class: 'toc an-mobile-toc' }, chapterRailItems(slot, activeId, pickCh)) : null;
  const rail = h('aside', { class: 'an-rail', 'aria-label': '章の一覧' }, [
    h('div', { class: 'an-rail__head', text: `${SLOT_LABEL[slot] || ''}の分析・全${CHAPTERS.length}章` }),
    h('div', { class: 'toc' }, chapterRailItems(slot, activeId, pickCh)),
  ]);
  const body = h('div', { class: 'an-body' }, buildChapterPane(c, slot));
  requestAnimationFrame(() => {
    const sel = pillBar.querySelector('[aria-selected="true"]');
    if (sel && sel.scrollIntoView) { try { sel.scrollIntoView({ inline: 'center', block: 'nearest' }); } catch (e) {} }
  });
  return [h('div', { class: 'an' }, [pillBar, mobileToc, rail, body].filter(Boolean))];
}
function renderAnalysis() {
  return renderAnalysisView(S.slot, null);
}
function renderChapter() {
  return renderAnalysisView(S.slot, S.chapter);
}
function chapterHead(c, head) {
  const [gist, so0] = splitSo(head.gist || '');
  const so = head.so || so0;
  return h('section', { class: 'card chhead' }, [
    h('div', { class: 'chhead__kicker' }, [h('span', { class: 'tocitem__no', text: c.name }), head.when ? h('span', { text: head.when }) : null, head.badge || null]),
    h('h2', { class: 'chhead__title', text: head.headline }),
    gist ? h('p', { class: 'chhead__gist' }, rich(gist)) : null,
    soLine(so),
    arr(head.kpis).length ? h('div', { class: 'kpis' }, head.kpis.filter(Boolean)) : null,
  ]);
}
function chapterNav(c) {
  const i = CHAPTERS.indexOf(c);
  const prev = CHAPTERS[i - 1], next = CHAPTERS[i + 1];
  return h('div', { class: 'next' }, [
    h('button', { class: 'next__btn', type: 'button', disabled: !prev, onclick: () => prev && go('analysis', prev.id, true) }, prev ? [h('small', { text: '‹ 前の章' }), h('span', { text: prev.name })] : null),
    h('button', { class: 'next__btn next__btn--r', type: 'button', disabled: !next, onclick: () => next && go('analysis', next.id, true) }, next ? [h('small', { text: '次の章 ›' }), h('span', { text: next.name })] : null),
  ]);
}
const whenOf = (slot, iso) => `${SLOT_LABEL[slot]} ${hm(iso) || slotTime(slot)}`;
function nkKpi(slot) {
  const nk = nikkei(slot);
  return nk ? kpi('日経平均', fmt(nk.close, 0), `${sgn(nk.change, 0)}円 ${pct(nk.change_pct)}`, tone(nk.change_pct)) : null;
}

/* ---- 1. 振り返り ---- */
function summaryHead(slot) {
  const rv = reviewOf(slot);
  if (!rv) return null;
  const d = sd(slot) || {};
  const th = d.thermo || {};
  const ph = d.phase || {};
  return {
    headline: rv.r.headline, gist: rv.r.gist, when: `${rv.label}・${md(rv.r.generated_at)} ${hm(rv.r.generated_at)}`,
    kpis: [nkKpi(slot), ph.label ? kpi('局面', ph.label, ph.headline ? trunc(ph.headline.replace(ph.label, ''), 14) : '') : null,
      isNum(th.temp) ? kpi('温度', String(th.temp), th.zone) : null],
  };
}
function summaryBody(slot) {
  const r = reviewOf(slot).r;
  return [
    ['構え', () => (arr(r.plan).length ? card('次の営業日の構え', h('div', { class: 'ifs' }, r.plan.map((p) => {
      const m = /^もし(.+?)(なら|たら|れば)[、,](.*)$/.exec(p);
      return h('div', { class: 'if' }, [h('span', { class: 'if__mark', text: 'もし' }),
        h('div', { class: 'if__body' }, m ? [h('b', {}, rich(m[1] + m[2])), h('br'), ...rich(m[3])] : rich(p.replace(/^もし/, '')))]);
    }))) : null)],
    ['読み', () => card('読み', readList(r.sections))],
    ['教訓', () => (arr(r.lessons).length || arr(r.checks).length ? card('覚えておくこと', [
      arr(r.lessons).length ? h('div', { class: 'col__title', text: '教訓' }) : null,
      arr(r.lessons).length ? h('ul', { class: 'bullets' }, r.lessons.map((l) => h('li', {}, rich(l)))) : null,
      arr(r.checks).length ? h('div', { class: 'col__title', style: 'margin-top:14px', text: '次に確かめること' }) : null,
      arr(r.checks).length ? h('ul', { class: 'bullets' }, r.checks.map((l) => h('li', {}, rich(l)))) : null,
    ]) : null)],
    ['出典', () => (arr(r.sources).length ? card(null, sourcesBlock(r.sources)) : null)],
  ];
}

/* ---- 2. 値動き ---- */
function moveHead(slot) {
  const d = sd(slot);
  if (!d) return null;
  const ac = d.ai_commentary;
  const base = ac && ac.headline ? ac : d.commentary ? { headline: d.commentary.headline, gist: (arr(d.commentary.sections)[0] || {}).body } : null;
  if (!base) return null;
  if (slot === 'preopen') {
    const us = d.us || {};
    const io = d.implied_open;
    return {
      headline: base.headline, gist: base.gist, when: whenOf(slot, base.generated_at),
      kpis: [io ? kpi('寄りの目安', pct(io.gap_pct), '米国株と為替から', tone(io.gap_pct)) : null,
        us.spx ? kpi('S&P500', pct(us.spx.change_pct), md(us.spx.asof), tone(us.spx.change_pct)) : null,
        us.sox ? kpi('SOX半導体', pct(us.sox.change_pct), md(us.sox.asof), tone(us.sox.change_pct)) : null],
    };
  }
  const path = d.why && d.why.path;
  const leg = (k) => path && arr(path.legs).find((l) => l.key === k);
  const gap = leg('gap'), am = leg('am'), pm = leg('pm');
  return {
    headline: base.headline, gist: base.gist, when: whenOf(slot, base.generated_at),
    kpis: [nkKpi(slot), gap ? kpi('寄りの窓', sgn(gap.yen, 0) + '円', pct(gap.pct), tone(gap.yen)) : null,
      am ? kpi('前場', sgn(am.yen, 0) + '円', pct(am.pct), tone(am.yen)) : null,
      pm ? kpi('後場', sgn(pm.yen, 0) + '円', pct(pm.pct), tone(pm.yen)) : null],
  };
}
function moveFig(slot) {
  const d = sd(slot);
  const line = d && d.why && d.why.path && d.why.path.line;
  if (line && line.length > 2) return spark(line.map((p) => p.v), 96, 44, { base: 0 });
  if (slot === 'preopen' && d.us && d.us.spx) return spark(d.us.spx.series, 96, 44);
  return null;
}
function moveBody(slot) {
  const d = sd(slot);
  if (slot === 'preopen') {
    return [
      ['米国', () => usCard(d)],
      ['夜間', () => overnightCard(d)],
      ['読み', () => storyLink(slot)],
    ];
  }
  const why = d.why || {};
  return [
    ['1日の流れ', () => flowCard(d)],
    ['寄与', () => contribCard(why)],
    ['読み', () => storyLink(slot)],
    ['5日の寄与', () => periodCard(why)],
    ['世界', () => worldTable(why.world)],
  ];
}
/* 値動きの読みは総覧の「相場の解説」に1か所だけ置き、章からはそこへ跳ぶ（1つの情報は1か所。DESIGN.md 40章） */
function storyLink(slot) {
  const d = sd(slot);
  const ac = d.ai_commentary || {};
  const n = arr(ac.sections).length, np = arr(ac.points).length, nv = arr(ac.views).length;
  const what = n ? [`解説 ${n}節`, np ? `注目銘柄 ${np}` : '', nv ? `各社の見方 ${nv}` : ''].filter(Boolean).join('・')
    : arr(d.recap && d.recap.articles).length ? `各社の市況記事 ${d.recap.articles.length}本` : '';
  if (!what) return null;
  return card('読み', [
    h('p', { class: 'read__body', style: 'margin:0', text: `${what}は、総覧の「${STORY_TITLE[slot] || '相場の解説'}」にまとめています。` }),
    h('button', { class: 'linkbtn', type: 'button', text: '総覧で読む', onclick: () => { S.jump = 'story'; go('overview'); } }),
  ]);
}
function flowCard(d) {
  const path = d.why && d.why.path;
  if (!path) return null;
  const chart = intradayChart(path.line, { h: 150 });
  const legs = arr(path.legs);
  return card('1日の流れ', [
    chart,
    legs.length ? h('div', { style: 'margin-top:12px' }, divBars(legs.map((l) => ({ label: l.label.replace(/（.+）/, ''), v: l.yen, text: sgn(l.yen, 0) + '円' })))) : null,
    h('p', { class: 'note', text: [path.high ? `高値 ${fmt(path.high.v, 0)}（${path.high.t}）` : '', path.low ? `安値 ${fmt(path.low.v, 0)}（${path.low.t}）` : ''].filter(Boolean).join('　') }),
    d.session_shift && d.session_shift.verdict ? soLine(d.session_shift.verdict) : null,
  ]);
}
function contribCard(why) {
  const c = why.contrib;
  if (!c) return null;
  const rows = arr(c.pos).slice(0, 5).concat(arr(c.neg).slice(0, 5)).sort((a, b) => b.yen - a.yen)
    .map((r) => ({ label: clean(r.name), v: r.yen, text: sgn(r.yen, 0) + '円', onclick: () => openStock(r.code, r.name) }));
  const secs = arr(c.sectors_pos).slice(0, 3).concat(arr(c.sectors_neg).slice(0, 3)).sort((a, b) => b.yen - a.yen)
    .map((r) => ({ label: r.sector, v: r.yen, text: sgn(r.yen, 0) + '円' }));
  return card('日経平均を動かした銘柄', [
    why.headline ? h('p', { class: 'read__body', style: 'margin:0 0 12px' }, rich(why.headline)) : null,
    divBars(rows),
    secs.length ? h('div', { class: 'col__title', style: 'margin-top:14px', text: '業種で見ると' }) : null,
    secs.length ? divBars(secs) : null,
  ], { foot: '寄与度は日経平均の値幅のうち各銘柄が占めた分（円）。公表のウエートからの推計を含みます。' });
}
function periodCard(why) {
  const p = arr(why.period)[0];
  if (!p) return null;
  const rows = arr(p.pos).slice(0, 4).concat(arr(p.neg).slice(0, 4)).sort((a, b) => b.yen - a.yen)
    .map((r) => ({ label: clean(r.name), v: r.yen, text: sgn(r.yen, 0) + '円', onclick: () => openStock(r.code, r.name) }));
  return card(`${p.days}日の寄与`, [divBars(rows)], { meta: `${md(p.from)}→${md(p.to)}  ${sgn(p.actual, 0)}円` });
}
function worldTable(world) {
  const w = arr(world).filter((x) => x.region !== 'style');
  if (!w.length) return null;
  return card('アジア・欧州', h('div', { class: 'tiles' }, w.map((x) => h('div', { class: 'tile' }, [
    h('div', { class: 'tile__label', text: x.label }), h('div', { class: 'tile__val num', text: fmt(x.last, 0) }),
    h('div', { class: 'tile__chg num ' + tone(x.pct), text: pct(x.pct) }), x.asof && x.asof !== S.data.date ? h('span', { class: 'tile__asof', text: md(x.asof) }) : null]))));
}
function usCard(d) {
  const us = d.us || {};
  const keys = ['dji', 'spx', 'ndq', 'sox', 'rut', 'vix'];
  const rows = keys.map((k) => us[k]).filter(Boolean);
  if (!rows.length) return null;
  const sec = Object.values(d.sectors_us || {}).filter((r) => isNum(r.change_pct)).sort((a, b) => b.change_pct - a.change_pct);
  return card('米国の引け', [
    h('div', { class: 'tiles' }, rows.map((q) => h('div', { class: 'tile' }, [
      h('div', { class: 'tile__label', text: q.label }), h('div', { class: 'tile__val num', text: fmt(q.last, q.last > 1000 ? 0 : 2) }),
      h('div', { class: 'tile__chg num ' + tone(q.change_pct), text: pct(q.change_pct) }), spark(arr(q.series).slice(-20), 96, 22)]))),
    sec.length ? h('div', { class: 'col__title', style: 'margin-top:14px', text: '米国の業種（ETF）' }) : null,
    sec.length ? divBars(sec.map((r) => ({ label: r.label, v: r.change_pct }))) : null,
  ], { meta: us.spx ? md(us.spx.asof) + ' の引け' : null });
}
function overnightCard(d) {
  const o = d.overnight;
  if (!o) return null;
  const fut = arr(o.futures).filter((f) => isNum(f.last));
  return card('夜間の値動き', [
    o.headline ? h('p', { class: 'read__body', style: 'margin:0' }, rich(o.headline)) : null,
    fut.length ? h('table', { class: 'table', style: 'margin-top:10px' }, [
      h('thead', {}, h('tr', {}, [h('th', { text: '先物' }), h('th', { text: '値' }), h('th', { text: '引け後' }), h('th', { text: '時刻' })])),
      h('tbody', {}, fut.map((f) => h('tr', {}, [h('td', { text: f.label }), h('td', { class: 'num', text: fmt(f.last, 0) }),
        h('td', { class: 'num ' + tone(f.post), text: pct(f.post) }), h('td', { class: 'num muted', text: f.time || '' })]))),
    ]) : null,
  ], { foot: '米国の引け後の先物・時間外の動き。寄りの窓の目安で、注文の条件ではありません。' });
}

/* ---- 3. 業種とテーマ ---- */
function sectorHead(slot) {
  const d = sd(slot);
  if (!d) return null;
  const rows = arr(d.sectors33 && d.sectors33.rows);
  if (rows.length) {
    const top = rows.slice(0, 3).map((r) => r.sector.replace(/業$/, '')), bot = rows.slice(-3).reverse().map((r) => r.sector.replace(/業$/, ''));
    const s = d.sectors33;
    const tf = arr(d.theme_flow && d.theme_flow.top).slice(0, 3).map((t) => t.theme);
    return {
      headline: `強い: ${top.join('・')}／弱い: ${bot.join('・')}`,
      gist: tf.length ? `売買代金・値上がりの上位に多かったテーマは ${tf.join('・')}。上位と下位の差は ${fmt(rows[0].change_pct - rows[rows.length - 1].change_pct, 1)}ポイント。` : '',
      when: whenOf(slot, null),
      kpis: [kpi('上昇業種', `${s.up ?? '—'}/33`, `下落 ${s.down ?? '—'}`, tone((s.up || 0) - (s.down || 0))),
        s.prime ? kpi('プライム上昇', fmt(s.prime.up), `下落 ${fmt(s.prime.down)}`, tone(s.prime.up - s.prime.down)) : null,
        kpi('首位', rows[0].sector.replace(/業$/, ''), pct(rows[0].change_pct), 'up'),
        kpi('最下位', rows[rows.length - 1].sector.replace(/業$/, ''), pct(rows[rows.length - 1].change_pct), 'down')],
    };
  }
  const so = d.sector_outlook;
  if (so && (arr(so.tailwind).length || arr(so.headwind).length)) {
    return {
      headline: `米国からの連想: 追い風 ${arr(so.tailwind).slice(0, 3).map((r) => r.sector).join('・')}`,
      gist: `重くなりやすいのは ${arr(so.headwind).slice(0, 3).map((r) => r.sector).join('・')}。米国の業種ETFの動きを日本の業種に当てはめた連想で、予測ではない。`,
      when: whenOf(slot, null), kpis: [],
    };
  }
  return null;
}
function sectorFig(slot) {
  const d = sd(slot);
  const rows = arr(d && d.sectors33 && d.sectors33.rows);
  if (!rows.length) return null;
  const W = 96, H = 44, n = rows.length, bw = W / n;
  const max = Math.max(...rows.map((r) => Math.abs(r.change_pct)), 0.1);
  return sv('svg', { viewBox: `0 0 ${W} ${H}`, width: W, height: H, 'aria-hidden': 'true' }, rows.map((r, i) => {
    const hgt = (Math.abs(r.change_pct) / max) * (H / 2 - 2);
    return sv('rect', { x: i * bw + 0.3, y: r.change_pct >= 0 ? H / 2 - hgt : H / 2, width: Math.max(bw - 0.6, 0.5), height: Math.max(hgt, 0.5), fill: COLOR(tone(r.change_pct)) });
  }));
}
function sectorBody(slot) {
  const d = sd(slot);
  const rows = arr(d.sectors33 && d.sectors33.rows);
  return [
    ['33業種', () => (rows.length ? card('東証33業種の騰落', divBars(rows.map((r) => ({ label: r.sector, v: r.change_pct })))) : null)],
    ['米国の業種', () => (slot === 'preopen' ? usSectorCard(slot) : null)],
    ['連想の内訳', () => outlookCard(d.sector_outlook)],
    ['時間軸', () => trendCard(d.sector_trend)],
    ['テーマ', () => themeCard(d.theme_flow, slot)],
    ['機関視点へ', () => card(null, [
      h('p', { class: 'read__body', style: 'margin:0', text: '41業種の中長期4象限ローテーションと大口資金の偏り・改善帯（反発注意）は「機関視点」にまとめています。' }),
      h('button', { class: 'linkbtn', type: 'button', text: '機関視点で見る', onclick: () => go('institutional') }),
    ])],
  ];
}
function outlookCard(so) {
  if (!so || !(arr(so.tailwind).length || arr(so.headwind).length)) return null;
  const rows = (list) => h('div', { class: 'rows' }, arr(list).slice(0, 6).map((r) => h('div', { class: 'row', style: 'cursor:default' }, [
    h('div', { class: 'row__name', text: r.sector }), h('div', { class: 'row__right num ' + tone(r.score), text: sgn(r.score, 2) }),
    h('div', { class: 'row__why', text: arr(r.drivers).map((x) => `${x.driver} ${x.display}`).join('・') })])));
  return card('米国からの連想（内訳）', [h('div', { class: 'col__title up', text: '追い風' }), rows(so.tailwind), h('div', { class: 'col__title down', style: 'margin-top:12px', text: '向かい風' }), rows(so.headwind)],
    { foot: '米国の業種ETF・金利・VIXの動きを、決めた対応表で日本の業種に当てはめた点数。並び順の目安で、予測ではありません。' });
}
function trendCard(st) {
  const rows = arr(st && st.rows);
  if (!rows.length) return null;
  const cell = (v) => h('td', { class: 'num ' + tone(v), text: pct(v, 1) });
  return card('業種の時間軸（225の業種）', h('table', { class: 'table' }, [
    h('thead', {}, h('tr', {}, [h('th', { text: '業種' }), h('th', { text: '今日' }), h('th', { text: '5日' }), h('th', { text: '20日' })])),
    h('tbody', {}, rows.map((r) => h('tr', {}, [h('td', { class: 'l' }, [r.sector, r.label ? h('div', { class: 'muted', style: 'font-size:11px', text: r.label.replace(/（.+）/, '') }) : null]), cell(r.d0), cell(r.d5), cell(r.d20)]))),
  ]), { meta: '5日の順' });
}
function themeCard(tf, slot) {
  const top = arr(tf && tf.top);
  if (!top.length) return null;
  return card('資金が集まったテーマ', h('div', { class: 'rows' }, top.map((t) => h('div', { class: 'row', style: 'cursor:default' }, [
    h('div', { class: 'row__name' }, ['#' + t.theme, h('span', { class: 'row__code', text: `${t.count}銘柄` })]),
    h('div', { class: 'row__right num ' + tone(t.avg_pct), text: '平均 ' + pct(t.avg_pct, 1) }),
    h('div', { class: 'row__why', text: arr(t.names).slice(0, 4).map(clean).join('・') }),
  ]))), { foot: '売買代金・値上がり・年初来高値の上位に出た銘柄を、テーマ辞書で束ねたもの。' });
}

/* ---- 4. 決算と材料 ---- */
function materialHead(slot) {
  const d = sd(slot);
  if (!d) return null;
  const ae = d.ai_earnings, an = d.ai_news;
  const mv = d.newsflow && d.newsflow.movers;
  const ds = d.disclosure_summary;
  const head = (ae && ae.headline) || (ds && ds.headline) || (an && an.headline);
  if (!head) return null;
  const winds = arr(ae && ae.winds).map((w) => w.title).filter(Boolean);
  return {
    headline: head,
    gist: winds.length ? winds.join('。') + '。' : '',
    when: whenOf(slot, (an || ae || {}).generated_at),
    kpis: [ds ? kpi('開示', `${ds.total}件`, arr(ds.items).slice(0, 2).map((i) => `${i.label}${i.count}`).join('・')) : null,
      d.earnings ? kpi('読んだ決算', `${d.earnings.n_read}件`, d.earnings.scope || '') : null,
      mv && isNum(mv.n) ? kpi('大きく動いた', `${mv.n}銘柄`, `材料なし ${mv.none ?? '—'}`) : null],
  };
}
function materialBody(slot) {
  const d = sd(slot);
  const an = d.ai_news || {}, ae = d.ai_earnings || {};
  return [
    ['決算の風向き', () => (arr(ae.winds).length ? card('決算の風向き', readList(ae.winds, { noNum: true })) : null)],
    ['決算の読み', () => earningsItems(ae)],
    ['動いた理由', () => moverReasonsCard(d, slot)],
    ['開示', () => disclosureCard(d)],
    ['ニュースへ', () => (arr(an.topics).length ? card(null, h('button', { class: 'linkbtn', style: 'margin:0', type: 'button', text: `ニュースの読み（${an.topics.length}本）はニュースの画面に`, onclick: () => go('news') })) : null)],
    ['出典', () => (arr(ae.sources).length ? card(null, sourcesBlock(ae.sources)) : null)],
  ];
}
function earningsItems(ae) {
  const items = arr(ae && ae.items);
  if (!items.length) return null;
  return card('決算を1社ずつ', h('div', { class: 'read' }, items.map((it) => {
    const info = stockInfo(it.code);
    return h('div', { class: 'read__sec' }, [
      h('button', { class: 'stockchip', type: 'button', style: 'margin-bottom:6px', onclick: () => openStock(it.code) }, [h('b', { text: info.name || it.code }), h('span', { class: 'muted', text: it.code }),
        isNum(info.pct) ? h('span', { class: 'num ' + tone(info.pct), text: pct(info.pct, 1) }) : null]),
      it.read ? h('p', { class: 'read__body' }, rich(it.read)) : null,
      it.wind ? h('p', { class: 'read__body', style: 'margin-top:6px' }, rich(it.wind)) : null,
      it.next ? h('p', { class: 'note' }, rich(it.next)) : null,
    ]);
  })));
}
function moverReasonsCard(d, slot) {
  const rows = arr(d.newsflow && d.newsflow.movers && d.newsflow.movers.rows);
  if (!rows.length) return null;
  return card('大きく動いた銘柄と材料', h('div', { class: 'rows' }, rows.slice(0, 14).map((r) => {
    const why = moverReason(r);
    return h('button', { class: 'row', type: 'button', onclick: () => openStock(r.code, r.name) }, [
      h('div', { class: 'row__name' }, [clean(r.name), h('span', { class: 'row__code', text: r.src || r.code })]),
      h('div', { class: 'row__right' }, [h('div', { class: 'row__pct num ' + tone(r.pct), text: pct(r.pct) }), isNum(r.ex) ? h('div', { class: 'row__price num', text: `市場差 ${pct(r.ex, 1)}` }) : null]),
      why ? h('div', { class: 'row__why' }, [h('span', { class: 'tag tag--' + (why.cls || 'none'), text: why.tag }), h('span', { text: trunc(why.text, 70) })]) : null,
    ]);
  })), { foot: '市場より大きく動いた銘柄を、開示（コード）と見出し・記事の本文（社名かコード）に機械で突き合わせたもの。理由の断定ではありません。' });
}
function disclosureCard(d) {
  const t = d.tables || {};
  const list = arr(t.kessan_after && t.kessan_after.rows).concat(arr(t.kessan_intraday && t.kessan_intraday.rows));
  if (!list.length) return null;
  return card('決算・業績修正の開示', h('div', { class: 'rows' }, list.slice(0, 12).map((r) => h('button', { class: 'row', type: 'button', onclick: () => openStock(r.code, r.name) }, [
    h('div', { class: 'row__name' }, [clean(r.name), h('span', { class: 'row__code', text: r.code })]),
    h('div', { class: 'row__right' }, [h('span', { class: 'tag tag--disc', text: r.category || '開示' }), h('div', { class: 'row__price', text: r.time || '' })]),
    h('div', { class: 'row__why', text: trunc(r.title, 80) })]))), { meta: `${list.length}件` });
}

/* ---- 5. マクロと指標 ---- */
function macroHead(slot) {
  const d = sd(slot);
  const am = d && d.ai_macro;
  const mv = (d && d.macro_view) || pick('macro_view', slot);
  if (!(am && am.headline) && !(mv && mv.headline)) return null;
  const rows = arr(mv && mv.rows);
  const r = (k) => rows.find((x) => x.key === k);
  const k = (key, label) => { const x = r(key); if (!x) return null; const rate = x.unit === '%'; return kpi(label, fmt(x.last, 2) + (rate ? '%' : ''), rate ? `前日 ${sgn(x.d1, 0)}bp` : `前日 ${pct(x.d1)}`, null, tone(x.d1)); };
  return {
    headline: (am && am.headline) || mv.headline, gist: (am && am.gist) || '', when: whenOf(slot, am && am.generated_at),
    kpis: [k('usdjpy', 'ドル円'), k('us10y', '米10年'), k('jp10y', '日本10年'), k('wti', '原油WTI')],
  };
}
function macroFig(slot) {
  const mv = pick('macro_view', slot);
  const r = arr(mv && mv.rows).find((x) => x.key === 'usdjpy');
  return r ? spark(r.spark, 96, 44) : null;
}
function macroBody(slot) {
  const d = sd(slot);
  const am = d.ai_macro || {};
  const mv = d.macro_view || pick('macro_view', slot) || {};
  const mf = d.macro_flow || pick('macro_flow', slot) || {};
  const ind = d.indicators || pick('indicators', slot) || {};
  return [
    ['金利・為替・商品', () => macroTable(mv)],
    ['マクロの流れ', () => macroFlowCard(mf)],
    ['機関視点へ', () => card(null, [
      h('p', { class: 'read__body', style: 'margin:0', text: '海外投資家・投資主体別の売買動向（JPX・財務省）と空売り比率は「機関視点」にまとめています。' }),
      h('button', { class: 'linkbtn', type: 'button', text: '機関視点で見る', onclick: () => go('institutional') }),
    ])],
    ['読み', () => (arr(am.sections).length ? card('読み', readList(am.sections)) : (mv.commentary ? card('読み', readList(mv.commentary.sections)) : null))],
    ['会合', () => scheduleCard(slot)],
    ['指標の結果', () => indicatorCard(ind)],
    ['出典', () => (arr(am.sources).length ? card(null, sourcesBlock(am.sources)) : null)],
  ];
}
function macroFlowCard(mf) {
  if (!mf) return null;
  const tabs = [];
  if (mf.link && arr(mf.link.rows).length) tabs.push(['link', '連動']);
  if (mf.real && isNum(mf.real.nom)) tabs.push(['real', '実質金利']);
  if (mf.policy && arr(mf.policy.rows).length) tabs.push(['policy', '政策金利']);
  if (!tabs.length) return null;
  if (!tabs.some(([k]) => k === S.macroTab)) S.macroTab = tabs[0][0];
  const body = h('div', {});
  const drawTab = () => {
    body.textContent = '';
    const k = S.macroTab;
    if (k === 'link') {
      const lk = mf.link;
      if (lk.headline) body.appendChild(h('p', { class: 'read__body', style: 'margin:0 0 10px' }, rich(lk.headline)));
      body.appendChild(h('table', { class: 'table' }, [
        h('thead', {}, h('tr', {}, [h('th', { text: '相手' }), h('th', { text: '60日' }), h('th', { text: '1年' }), h('th', { text: '変化' })])),
        h('tbody', {}, arr(lk.rows).map((r) => h('tr', {}, [
          h('td', { class: 'l', text: r.label }),
          h('td', { class: 'num ' + tone(r.c60), text: sgn(r.c60, 2) }),
          h('td', { class: 'num muted', text: sgn(r.c250, 2) }),
          h('td', { class: 'muted', style: 'font-size:12px', text: r.shift || '—' }),
        ]))),
      ]));
      body.appendChild(h('p', { class: 'note', text: '日経平均の日次騰落との相関係数（相関は原因とは限りません）。' }));
    } else if (k === 'real') {
      const rl = mf.real;
      body.appendChild(h('div', { class: 'kpis', style: 'margin-top:0' }, [
        kpi('米10年 名目', fmt(rl.nom, 2) + '%', md(rl.asof)),
        kpi('実質金利', fmt(rl.real, 2) + '%', `20日 ${sgn(rl.real_d20, 0)}bp`, null, tone(rl.real_d20)),
        kpi('期待インフレ', fmt(rl.be, 2) + '%', `20日 ${sgn(rl.be_d20, 0)}bp`, null, tone(rl.be_d20)),
      ]));
      if (rl.text) body.appendChild(h('p', { class: 'note' }, rich(rl.text)));
    } else if (k === 'policy') {
      const po = mf.policy;
      if (po.text) body.appendChild(h('p', { class: 'read__body', style: 'margin:0 0 8px' }, rich(po.text)));
      const rows = [];
      arr(po.rows).forEach((g) => arr(g.rows).forEach((r) => rows.push({ g: g.label, ...r })));
      if (rows.length) {
        body.appendChild(h('table', { class: 'table' }, [
          h('thead', {}, h('tr', {}, [h('th', { text: '国・期間' }), h('th', { text: '金利' }), h('th', { text: '差' }), h('th', { text: '回数目安' })])),
          h('tbody', {}, rows.map((r) => h('tr', {}, [
            h('td', { class: 'l', text: `${r.g} ${r.leg || ''}` }),
            h('td', { class: 'num', text: isNum(r.rate) ? fmt(r.rate, 2) + '%' : '—' }),
            h('td', { class: 'num ' + tone(r.spread), text: isNum(r.spread) ? sgn(r.spread, 2) + '%' : '—' }),
            h('td', { class: 'num', text: isNum(r.hikes) ? fmt(r.hikes, 1) + '回' : '—' }),
          ]))),
        ]));
      }
      body.appendChild(h('p', { class: 'note', text: '短期国債 − 政策金利の実勢を 0.25% で割った目安で、織り込み確率ではありません。' }));
    }
  };
  const seg = h('div', { class: 'seg seg--wrap', role: 'tablist' }, tabs.map(([k, l]) => h('button', {
    class: 'seg__btn', type: 'button', role: 'tab', 'aria-selected': String(S.macroTab === k), text: l,
    onclick: (e) => {
      S.macroTab = k;
      seg.querySelectorAll('.seg__btn').forEach((b) => b.setAttribute('aria-selected', String(b === e.currentTarget)));
      drawTab();
    },
  })));
  drawTab();
  return card('マクロの流れ', [seg, body]);
}
function macroTable(mv) {
  const rows = arr(mv.rows);
  if (!rows.length) return null;
  return card('金利・為替・商品', [
    h('table', { class: 'table' }, [
      h('thead', {}, h('tr', {}, [h('th', { text: '' }), h('th', { text: '今' }), h('th', { text: '前日' }), h('th', { text: '20日' }), h('th', { text: '1年の位置' })])),
      h('tbody', {}, rows.map((r) => {
        const rate = r.unit === '%';
        const ch = (v) => h('td', { class: 'num ' + tone(v), text: rate ? `${sgn(v, 0)}bp` : pct(v, 1) });
        return h('tr', {}, [h('td', { class: 'l', text: r.label }), h('td', { class: 'num', style: 'font-weight:700', text: fmt(r.last, rate ? 2 : (r.digits > 2 ? 2 : r.digits)) + (rate ? '%' : '') }),
          ch(r.d1), ch(r.d20), h('td', {}, isNum(r.pos) ? h('div', { class: 'pos', title: `${r.pos}%` }, h('i', { style: `left:${r.pos}%` })) : null)]);
      })),
    ]),
    arr(mv.spreads).length ? h('p', { class: 'note', text: arr(mv.spreads).map((s) => `${s.label} ${fmt(s.last, 2)}%（20日 ${sgn(s.d20, 0)}bp）`).join('　') }) : null,
  ], { foot: '1年の位置は、この1年の安値（左）〜高値（右）のどこにいるか。金利の変化は bp（0.01%）。' });
}
function indicatorCard(ind) {
  const rows = arr(ind.rows);
  if (!rows.length) return null;
  return card('経済指標の結果', [
    ind.headline ? h('p', { class: 'read__body', style: 'margin:0 0 8px' }, rich(ind.headline)) : null,
    h('div', { class: 'rows' }, rows.slice(0, 12).map((r) => h('div', { class: 'row', style: 'cursor:default' }, [
      h('div', { class: 'row__name', style: 'white-space:normal', text: `${r.country || ''} ${r.name}` }),
      h('div', { class: 'row__right' }, [h('div', { class: 'row__pct num ' + (r.surprise === 'up' ? 'up' : r.surprise === 'down' ? 'down' : ''), text: r.actual || '—' }),
        h('div', { class: 'row__price', text: `予想 ${r.forecast || '—'}` })]),
      h('div', { class: 'row__why muted', text: `${md(r.at)} ${hm(r.at)}・前回 ${r.prior || '—'}${r.surprise === 'up' ? '・予想より上' : r.surprise === 'down' ? '・予想より下' : ''}` }),
    ]))),
  ], { foot: '色は予想より上（赤）か下（青）か。景気・相場の良し悪しではありません。' });
}

/* ---- 6. テクニカル ---- */
function techHead(slot) {
  const t = (sd(slot) || {}).technical;
  if (!t || !t.headline) return null;
  const st = t.state || {}, br = t.breadth || {}, nt = t.topix && t.topix.nt;
  const lastRead = arr(t.reading)[0];
  const ma25 = arr(st.mas).find((m) => m.n === 25);
  const sos = arr(t.reading).map((r) => splitSo(r.text)[1]).filter(Boolean);
  return {
    headline: t.headline, gist: '', so: sos.slice(0, 2).join(' '), when: `${md(t.asof)}の引けまで`,
    kpis: [isNum(st.rsi) ? kpi('RSI(14)', String(Math.floor(st.rsi)), `${st.rsi_days || ''}日目`) : null,
      ma25 ? kpi('25日線から', pct(ma25.dev, 1), ma25.slope === 'up' ? '線は上向き' : '線は下向き', tone(ma25.dev)) : null,
      isNum(br.p25) ? kpi('線より上の銘柄', br.p25 + '%', `25日線・約${br.n}`) : null,
      nt ? kpi('NT倍率', fmt(nt.now, 2), `20日 ${sgn(nt.d20, 2)}`) : null],
  };
}
function techFig(slot) {
  const t = (sd(slot) || {}).technical;
  return t && t.chart ? spark(arr(t.chart.c).slice(-90), 96, 44) : null;
}
function techBody(slot) {
  const t = sd(slot).technical;
  return [
    ['日足', () => card('日経平均の日足（約半年）', [priceChart(t.chart),
      h('div', { class: 'legend' }, [h('span', {}, [h('i', { style: 'background:var(--text)' }), '終値']), h('span', {}, [h('i', { style: 'background:#2fa36b' }), '25日線']),
        h('span', {}, [h('i', { style: 'background:#c48a2c' }), '75日線']), h('span', {}, [h('i', { style: 'background:#9aa1ad' }), '200日線']), h('span', {}, [h('i', { style: 'background:var(--accent);opacity:.3;height:8px' }), '±2σ'])]),
      rsiChart(t.chart)])],
    ['節目', () => levelsCard(t, sd(slot).phase)],
    ['読み', () => card('読み', readList(t.reading))],
    ['形', () => (arr(t.active).length ? card('いま入っている形', h('ul', { class: 'bullets' }, t.active.map((a) => h('li', {}, rich(a.text || a.label || String(a)))))) : null)],
  ];
}
function rsiChart(ch) {
  const r = arr(ch && ch.rsi);
  if (r.filter(isNum).length < 5) return null;
  return h('div', { style: 'margin-top:10px' }, [h('div', { class: 'col__title', text: 'RSI(14)' }),
    lineChart(r, { h: 64, base: 50, tone: 'flat', bands: [[70, 100, 'var(--up)'], [0, 30, 'var(--down)']], label: 'RSI' })]);
}
function levelsCard(t, ph) {
  const st = t.state || {};
  const now = st.close;
  const lv = arr(t.levels).map((l) => ({ price: l.price, label: l.label }));
  arr(ph && ph.ladder).forEach((l) => { if (l.key !== 'ma25') lv.push({ price: l.price, label: l.text, phase: true }); });
  if (!lv.length || !isNum(now)) return null;
  lv.push({ price: now, label: '今', now: true });
  lv.sort((a, b) => b.price - a.price);
  return card('上と下の節目', h('div', { class: 'ladder' }, lv.map((l) => h('div', { class: 'ladder__row' + (l.now ? ' ladder__row--now' : '') }, [
    h('span', { class: 'ladder__price num', text: fmt(l.price, 0) }),
    h('span', { style: l.now ? 'font-weight:800' : '', text: l.label }),
    h('span', { class: 'ladder__dist num ' + (l.now ? '' : tone(l.price - now)), text: l.now ? '' : pct(((l.price - now) / now) * 100, 1) }),
  ]))), { foot: '移動平均・一目均衡表・ボリンジャー・切りのいい値・局面の境目を並べたもの。線を割った・超えたで売買の判定は出しません。' });
}

/* ---- 7. 温度と局面 ---- */
function tempHead(slot) {
  const d = sd(slot) || {};
  const th = d.thermo, ph = d.phase;
  if (!th && !ph) return null;
  const parts = [];
  if (th && isNum(th.temp_before)) parts.push(`相場温度は10営業日前の ${th.temp_before} から ${th.temp} へ。`);
  if (th && arr(th.improving).length) parts.push(`よくなった軸: ${th.improving.join('・')}。`);
  if (th && arr(th.worsening).length) parts.push(`悪くなった軸: ${th.worsening.join('・')}。`);
  return {
    headline: ph && ph.headline ? `${th && isNum(th.temp) ? `温度 ${th.temp}（${th.zone}）・` : ''}${ph.headline}` : `温度 ${th.temp}（${th.zone}）`,
    gist: parts.join(''), when: whenOf(slot, null),
    kpis: [th && isNum(th.temp) ? kpi('相場温度', String(th.temp), th.zone) : null, th ? kpi('追い風・向かい風', `${th.tailwind}・${th.headwind}`, `${th.n}つの軸のうち`) : null,
      ph && ph.label ? kpi('局面', ph.label) : null, ph && ph.state && isNum(ph.state.from_high) ? kpi('高値から', pct(ph.state.from_high, 1), md(ph.state.high_date), 'down') : null],
  };
}
function tempFig(slot) {
  const th = (sd(slot) || {}).thermo;
  return th && isNum(th.temp) ? gauge(th.temp, 84) : null;
}
function tempBody(slot) {
  const d = sd(slot);
  const th = d.thermo || {}, ph = d.phase || {};
  return [
    ['8つの軸', () => (arr(th.factors).length ? card('温度の8つの軸', [
      h('div', { style: 'display:flex;justify-content:center;position:relative' }, [gauge(th.temp, 170)]),
      h('div', { class: 'gauge__num num', style: 'text-align:center;font-size:38px', text: String(th.temp) }),
      h('div', { class: 'gauge__zone', style: 'text-align:center;margin-bottom:12px', text: th.zone }),
      ...th.factors.map((f) => h('div', { class: 'factor' }, [
        h('div', {}, [h('div', { class: 'factor__name', text: f.label }),
          h('div', { class: 'factor__score' }, [-2, -1, 1, 2].map((v) => h('i', { style: (v < 0 ? f.score <= v : f.score >= v) ? `background:${v < 0 ? 'var(--down)' : 'var(--up)'}` : '' }))),
          h('div', { class: 'muted', style: 'font-size:11px;margin-top:2px', text: f.change || '' })]),
        h('div', { class: 'factor__text' }, rich(f.text))])),
    ], { foot: '温度は逆張りの物差しで、予測ではありません。帯の境目と過去の成績は thermo.py の定数どおり。赤は相場に追い風、青は向かい風の軸。' }) : null)],
    ['局面', () => (ph.headline ? card('局面', [
      h('p', { class: 'read__body', style: 'margin:0' }, rich(ph.headline)),
      arr(ph.playbook).length ? h('ul', { class: 'bullets', style: 'margin-top:12px' }, ph.playbook.filter((p) => p.who !== '全体' || true).map((p) => h('li', {}, [h('b', { text: p.who + '　' }), ...rich(p.text)]))) : null,
    ], { foot: '局面は日経平均の値動きだけで決めた形（急落・伸びすぎなど）。過去の同じ形の分布で、予測でも注文の条件でもありません。' }) : null)],
    ['節目', () => (arr(ph.ladder).length ? card('局面が変わる値段', h('div', { class: 'ladder' }, ph.ladder.map((l) => h('div', { class: 'ladder__row' }, [
      h('span', { class: 'ladder__price num', text: fmt(l.price, 0) }), h('span', { text: l.text }),
      h('span', { class: 'ladder__dist num ' + tone(l.price - (ph.state || {}).close), text: isNum((ph.state || {}).close) ? pct(((l.price - ph.state.close) / ph.state.close) * 100, 1) : '' })])))) : null)],
  ];
}

/* ---- 8. 注目銘柄 ---- */
function stocksHead(slot) {
  const d = sd(slot);
  if (!d) return null;
  const v = arr(d.tables && d.tables.value && d.tables.value.rows);
  const picks = arr(d.ai_picks && d.ai_picks.items);
  if (!v.length && !picks.length) return null;
  return {
    headline: v.length ? `売買代金の首位は ${clean(v[0].name)}（${pct(v[0].change_pct)}）` : `押し目の候補 ${picks.length}銘柄`,
    gist: arr(d.streaks).length ? `${arr(d.streaks).slice(0, 4).map((s) => clean(s.name)).join('・')} は${d.streaks[0].days}営業日続けて売買代金の上位にいる。` : '',
    when: whenOf(slot, null), kpis: [],
  };
}
function stocksBody(slot) {
  const d = sd(slot);
  const t = d.tables || {};
  const tableCard = (key, title, extra) => {
    const rows = arr(t[key] && t[key].rows);
    return rows.length ? card(title, moverRows(rows, slot, 10), { meta: extra || '' }) : null;
  };
  return [
    ['売買代金', () => tableCard('value', '売買代金の上位')],
    ['買い候補の成績', () => compareCard(d)],
    ['年初来高値', () => tableCard('ytd_high', '年初来高値を更新', `${arr(t.ytd_high && t.ytd_high.rows).length}銘柄`)],
    ['出来高急増', () => tableCard('vol_surge', '出来高が急に増えた')],
  ];
}
/* 買い候補を出す2つの仕組み（押し目と225の形）を同じ物差しで比べた成績。候補そのものは総覧の「買い候補」に置く（DESIGN.md 41章） */
function compareCard(d) {
  const c = d && d.compare;
  const s = c && c.summary;
  if (!s || !s.oshime || !s.n225) return null;
  const o = s.oshime, n = s.n225;
  const cell = (v, f) => h('td', { class: 'num ' + (f === 'pct' ? tone(v) : ''), text: v == null ? '—' : f === 'pct' ? pct(v, 2) : f === 'rate' ? `${v}%` : String(v) });
  const row = (label, a, b, f) => h('tr', {}, [h('td', { class: 'l', text: label }), cell(a, f), cell(b, f)]);
  const sub = (label) => h('tr', {}, [h('td', { class: 'l', style: 'font-weight:800;padding-top:14px', text: label }), h('td', {}), h('td', {})]);
  const hz = (k, label) => {
    const x = o[k] || {}, y = n[k] || {};
    return [sub(label), row('結果が出た候補', x.n, y.n), row('勝ち（プラス）の割合', x.win, y.win, 'rate'), row('平均', x.avg, y.avg, 'pct'),
      row('中央値', x.med, y.med, 'pct'), row('いちばん悪い回', x.worst, y.worst, 'pct'), row('225の平均との差', x.excess, y.excess, 'pct')];
  };
  const ow = o.own || {}, nw = n.own || {};
  return card('2つの買い候補の成績', [
    h('table', { class: 'table' }, [
      h('thead', {}, h('tr', {}, [h('th', { text: '' }), h('th', { text: '押し目' }), h('th', { text: '225の形' })])),
      h('tbody', {}, [
        row('候補を出した日', o.days, n.days), row('候補の数（短期）', o.short, n.short), row('候補の数（中期）', o.mid, n.mid),
        ...hz('h5', '翌日の寄りで買い、5営業日目の引けで売る'),
        ...hz('h10', '同じく10営業日目の引けで売る'),
        sub('それぞれのルールどおり（参考）'), row('手仕舞いまで済んだ回', ow.n, nw.n), row('勝ちの割合', ow.win, nw.win, 'rate'),
        row('平均', ow.avg, nw.avg, 'pct'), row('まだ持っている回', ow.open, nw.open), row('注文が約定した割合', ow.fill, null, 'rate'),
      ]),
    ]),
    h('p', { class: 'note', text: `同じ日に両方の候補に出た銘柄は${s.overlap || 0}回。${md(c.start)}の候補から数えて、${md(c.decide_on)}ごろにどちらを残すか決めます。225の形の判定に使う形の一覧は${md(c.patterns_updated_at)}に探し直したものです。` }),
  ], { meta: `${md(c.last_bar)}の引けまで`,
    foot: '上の2つの物差しは両方に同じものを当てています（売買コスト0.1%を引く。225の平均は採用銘柄を同じ金額ずつ持った場合）。ルールどおりの成績は、押し目は翌日だけ有効の指値・損切り・売り指値で、225の形はページの手仕舞いの目安どおりに候補の引けの値段から測ったもので、物差しが違うので並べて比べません。押し目は225以外の銘柄からも選びます。' });
}

/* ---- 9. 週報 ---- */
function weeklyFig() {
  const m = S.weekly && S.weekly.metrics;
  const days = arr(m && m.days);
  if (days.length < 2) return null;
  const nk = [0, ...days.map((d) => d.nk_cum)];
  const tp = [0, ...days.map((d) => d.tp_cum)];
  const vals = nk.concat(tp).filter(isNum);
  if (vals.length < 2) return null;
  const W = 96, H = 44, sc = scaleY(vals, 4, H - 4, 0.08);
  const x = (i) => (i / (nk.length - 1)) * (W - 4) + 2;
  const nkTone = tone(nk[nk.length - 1]);
  return sv('svg', { viewBox: `0 0 ${W} ${H}`, width: W, height: H, 'aria-hidden': 'true' }, [
    sv('line', { x1: 2, x2: W - 2, y1: sc.y(0), y2: sc.y(0), stroke: 'var(--line)', 'stroke-dasharray': '2 2', 'stroke-width': 0.9 }),
    sv('path', { d: pathOf(tp, x, sc.y), fill: 'none', stroke: 'var(--accent)', 'stroke-width': 1.4, 'stroke-dasharray': '3 2', 'stroke-linejoin': 'round' }),
    sv('path', { d: pathOf(nk, x, sc.y), fill: 'none', stroke: COLOR(nkTone), 'stroke-width': 1.8, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }),
    sv('circle', { cx: x(nk.length - 1), cy: sc.y(nk[nk.length - 1]), r: 2.3, fill: COLOR(nkTone) }),
  ]);
}
function weeklyHead() {
  const w = S.weekly;
  if (!w || !w.headline) return null;
  const m = w.metrics || null;
  const p = m && m.period;
  const when = p && p.start && p.end ? `${md(p.start)}〜${md(p.end)}（${p.n_days}営業日）` : `${md(w.week_end)}までの週`;
  if (!m) return { headline: w.headline, gist: '', when };

  const days = arr(m.days);
  const lastDay = days[days.length - 1] || null;
  const ix = m.indices || {};
  const nk = ix.nikkei || {};
  const tp = ix.topix || {};
  const th = m.thermo || {};
  const ea = m.earnings || {};
  const kpis = [];
  if (isNum(nk.wk_pct)) kpis.push(kpi('日経平均（週）', pct(nk.wk_pct, 2), isNum(nk.end) ? `${fmt(nk.end, 0)}円 (${sgn(nk.wk_chg, 0)})` : '', tone(nk.wk_pct)));
  if (isNum(tp.wk_pct)) kpis.push(kpi('TOPIX（週）', pct(tp.wk_pct, 2), isNum(tp.end) ? `${fmt(tp.end, 0)} (${sgn(tp.wk_chg, 0)})` : '', tone(tp.wk_pct)));
  if (lastDay && isNum(lastDay.temp)) {
    const sub = isNum(th.prev_temp) ? `${lastDay.zone || ''}（前週 ${th.prev_temp}→${lastDay.temp}）` : (lastDay.zone || '');
    kpis.push(kpi('相場温度', String(lastDay.temp), sub));
  }
  if (isNum(ea.total) && ea.total > 0) {
    kpis.push(kpi('決算の風向き', `上${ea.up} / 下${ea.down}`, `読んだ${ea.total}件`));
  } else if (days.length) {
    const upDays = days.filter((d) => isNum(d.up) && isNum(d.down) && d.up > d.down).length;
    kpis.push(kpi('値上がり優勢', `${upDays}/${days.length}日`, '日経225の騰落数'));
  }
  return {
    headline: w.headline,
    gist: '',
    when,
    badge: lastDay && isNum(lastDay.temp) ? badge(`温度 ${lastDay.temp}・${lastDay.zone || ''}`, 'plain') : null,
    kpis,
  };
}
function weeklyIndexChart(days, prevDate) {
  if (days.length < 1) return null;
  const nk = [0, ...days.map((d) => d.nk_cum)];
  const tp = [0, ...days.map((d) => d.tp_cum)];
  const labels = [prevDate ? `前週` : '基準', ...days.map((d) => `${md(d.date)}(${d.dow || ''})`)];
  const vals = nk.concat(tp).filter(isNum);
  if (vals.length < 2) return null;
  const W = 340, H = 164, L = 14, R = 64, T = 14, B = 24;
  const sc = scaleY(vals, T, H - B, 0.14);
  const x = (i) => L + (i / (nk.length - 1)) * (W - L - R);
  const y0 = sc.y(0);
  const lastI = nk.length - 1;
  const nkLast = nk[lastI], tpLast = tp[lastI];
  const nkT = tone(nkLast);
  let yNkLbl = sc.y(nkLast) + 3;
  let yTpLbl = isNum(tpLast) ? sc.y(tpLast) + 3 : null;
  if (isNum(yTpLbl) && Math.abs(yNkLbl - yTpLbl) < 14) {
    if (yNkLbl <= yTpLbl) { yNkLbl -= 7; yTpLbl += 7; }
    else { yNkLbl += 7; yTpLbl -= 7; }
  }
  yNkLbl = Math.max(T + 4, Math.min(H - B, yNkLbl));
  if (isNum(yTpLbl)) yTpLbl = Math.max(T + 4, Math.min(H - B, yTpLbl));

  const nkPath = pathOf(nk, x, sc.y);
  const area = nk.every(isNum) ? `${nkPath}L${x(lastI).toFixed(1)},${y0.toFixed(1)}L${x(0).toFixed(1)},${y0.toFixed(1)}Z` : null;
  const kids = [
    sv('line', { x1: L, x2: W - R, y1: y0, y2: y0, stroke: 'var(--muted)', 'stroke-dasharray': '3 3', 'stroke-width': 0.9 }),
    sv('text', { x: L - 3, y: y0 + 3, 'text-anchor': 'end', text: '0' }),
    area ? sv('path', { d: area, fill: COLOR(nkT), opacity: 0.08 }) : null,
    sv('path', { d: pathOf(tp, x, sc.y), fill: 'none', stroke: 'var(--accent)', 'stroke-width': 1.8, 'stroke-dasharray': '4 3', 'stroke-linejoin': 'round' }),
    sv('path', { d: nkPath, fill: 'none', stroke: COLOR(nkT), 'stroke-width': 2.2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }),
  ];
  nk.forEach((v, i) => { if (isNum(v)) kids.push(sv('circle', { cx: x(i), cy: sc.y(v), r: i === lastI ? 3.5 : 2.3, fill: COLOR(nkT) })); });
  tp.forEach((v, i) => { if (isNum(v)) kids.push(sv('circle', { cx: x(i), cy: sc.y(v), r: i === lastI ? 3.2 : 2, fill: 'var(--accent)' })); });
  kids.push(sv('text', { x: W - R + 6, y: yNkLbl, text: `日経 ${pct(nkLast, 2)}`, style: `fill:${COLOR(nkT)};font-weight:800;font-size:9px` }));
  if (isNum(tpLast) && isNum(yTpLbl)) {
    kids.push(sv('text', { x: W - R + 6, y: yTpLbl, text: `TPX ${pct(tpLast, 2)}`, style: 'fill:var(--accent);font-weight:800;font-size:9px' }));
  }
  labels.forEach((lb, i) => {
    const anchor = i === 0 ? 'start' : i === lastI ? 'end' : 'middle';
    const shortLb = i === 0 ? lb : lb.replace(/^\d+\//, (m) => m).replace(/\((.)\)/, '$1');
    kids.push(sv('text', { x: x(i), y: H - 5, 'text-anchor': anchor, text: shortLb, style: 'font-size:8.4px' }));
  });
  return sv('svg', { viewBox: `0 0 ${W} ${H}`, class: 'fig', role: 'img', 'aria-label': '日経平均とTOPIXの週間累積推移' }, kids.filter(Boolean));
}
function weeklyDaysBoard(days) {
  if (!days.length) return null;
  const maxNk = Math.max(...days.map((d) => Math.abs(d.nk_pct || 0)), 0.5);
  return h('div', { class: 'wk-days' }, [
    h('div', { class: 'wk-day wk-day--head' }, [
      h('span', { text: '日付' }),
      h('span', { text: '日経' }),
      h('span', { text: 'TOPIX' }),
      h('span', { text: '225騰落' }),
      h('span', { style: 'text-align:right', text: '温度' }),
    ]),
    ...days.map((d) => {
      const w = isNum(d.nk_pct) ? Math.min(Math.abs(d.nk_pct) / maxNk, 1) * 50 : 0;
      const tot = (d.up || 0) + (d.down || 0) + (d.flat || 0);
      const upW = tot ? ((d.up || 0) / tot) * 100 : 0;
      const dnW = tot ? ((d.down || 0) / tot) * 100 : 0;
      return h('div', { class: 'wk-day' }, [
        h('span', { class: 'wk-day__d num', text: `${md(d.date)}(${d.dow || ''})` }),
        h('div', { class: 'wk-day__nk' }, [
          h('span', { class: 'wk-day__pct num ' + tone(d.nk_pct), text: pct(d.nk_pct, 2) }),
          h('span', { class: 'wk-day__bar' }, h('i', { style: `${(d.nk_pct || 0) >= 0 ? 'left:50%' : `left:${50 - w}%`};width:${w}%;background:${COLOR(tone(d.nk_pct))}` })),
        ]),
        h('span', { class: 'wk-day__tp num ' + tone(d.tp_pct), text: pct(d.tp_pct, 2) }),
        h('div', { class: 'wk-day__br' }, [
          h('span', { class: 'wk-day__brbar' }, [
            h('i', { style: `width:${upW}%;background:var(--up)` }),
            h('i', { style: `width:${dnW}%;background:var(--down)` }),
          ]),
          h('span', { class: 'wk-day__brtxt num', text: isNum(d.up) && isNum(d.down) ? `${d.up}/${d.down}` : '—' }),
        ]),
        h('span', { class: 'wk-day__temp num', text: isNum(d.temp) ? String(d.temp) : '—' }),
      ]);
    }),
  ]);
}
function weeklyGapChart(gap) {
  const rows = arr(gap && gap.rows);
  if (!rows.length) return null;
  const W = 340, H = 160, L = 18, R = 10, T = 20, B = 42;
  const vals = rows.flatMap((r) => [r.est, r.act, 0]).filter(isNum);
  const sc = scaleY(vals, T, H - B, 0.16);
  const y0 = sc.y(0);
  const slotW = (W - L - R) / rows.length;
  const bw = Math.min(18, slotW * 0.30);
  const kids = [
    sv('line', { x1: L, x2: W - R, y1: y0, y2: y0, stroke: 'var(--line)', 'stroke-width': 1.1 }),
    sv('text', { x: L - 4, y: y0 + 3, 'text-anchor': 'end', text: '0' }),
  ];
  rows.forEach((r, i) => {
    const cx = L + slotW * (i + 0.5);
    const drawBar = (v, xPos, fill, textColor) => {
      if (!isNum(v)) return;
      const yv = sc.y(v);
      const top = Math.min(yv, y0);
      const hgt = Math.max(Math.abs(yv - y0), 1.5);
      kids.push(sv('rect', { x: xPos, y: top, width: bw, height: hgt, rx: 2, fill }));
      const ly = v >= 0 ? top - 3 : top + hgt + 9;
      kids.push(sv('text', { x: xPos + bw / 2, y: ly, 'text-anchor': 'middle', text: sgn(v, 2), style: `fill:${textColor};font-size:7.6px;font-weight:700` }));
    };
    drawBar(r.est, cx - bw - 2, 'var(--muted)', 'var(--muted)');
    drawBar(r.act, cx + 2, COLOR(tone(r.act)), COLOR(tone(r.act)));
    kids.push(sv('text', { x: cx, y: H - 24, 'text-anchor': 'middle', text: `${md(r.date)}(${r.dow || ''})`, style: 'font-size:9px;fill:var(--text-2);font-weight:700' }));
    kids.push(sv('text', {
      x: cx, y: H - 10, 'text-anchor': 'middle',
      text: `${r.match ? '○' : '×'} ${sgn(r.diff, 2)}`,
      style: `font-size:8.6px;font-weight:700;fill:${r.match ? 'var(--up)' : 'var(--down)'}`,
    }));
  });
  return h('div', {}, [
    h('div', { class: 'legend', style: 'margin:0 0 6px' }, [
      h('span', {}, [h('i', { style: 'background:var(--muted);height:8px' }), '寄り前の想定']),
      h('span', {}, [h('i', { style: 'background:var(--up);height:8px' }), '実際の寄り（プラス）']),
      h('span', {}, [h('i', { style: 'background:var(--down);height:8px' }), '実際の寄り（マイナス）']),
    ]),
    sv('svg', { viewBox: `0 0 ${W} ${H}`, class: 'fig', role: 'img', 'aria-label': '寄り前の想定と実際の寄りの比較' }, kids),
  ]);
}
function weeklyMacroTable(rows) {
  const list = arr(rows).filter((r) => r && isNum(r.last));
  if (!list.length) return null;
  const drawGroup = (items, title) => {
    if (!items.length) return null;
    const maxChg = Math.max(...items.map((r) => Math.abs(r.chg || 0)), 0.1);
    return h('div', { class: 'wk-mgroup' }, [
      h('div', { class: 'col__title', text: title }),
      h('table', { class: 'table wk-mtable' }, [
        h('thead', {}, h('tr', {}, [
          h('th', { text: '指標' }),
          h('th', { text: '週末値' }),
          h('th', { text: '5日変化' }),
          h('th', { text: '推移' }),
        ])),
        h('tbody', {}, items.map((r) => {
          const isRate = r.group === 'rate';
          const digits = isRate ? 3 : (r.key === 'copper' ? 3 : 2);
          const chgText = isNum(r.chg)
            ? (r.chg_unit === 'bp' ? `${sgn(r.chg, 1)}bp` : pct(r.chg, 2))
            : '—';
          const w = isNum(r.chg) ? Math.min(Math.abs(r.chg) / maxChg, 1) * 50 : 0;
          return h('tr', {}, [
            h('td', { class: 'l wk-mname', text: r.label }),
            h('td', { class: 'num', style: 'font-weight:700', text: `${fmt(r.last, digits)}${r.unit || ''}` }),
            h('td', {}, h('div', { class: 'wk-mchg' }, [
              h('span', { class: 'num ' + tone(r.chg), style: 'font-weight:800', text: chgText }),
              h('span', { class: 'wk-mbar' }, h('i', { style: `${(r.chg || 0) >= 0 ? 'left:50%' : `left:${50 - w}%`};width:${w}%;background:${COLOR(tone(r.chg))}` })),
            ])),
            h('td', { class: 'wk-mini' }, spark(r.spark, 52, 20, { tone: tone(r.chg) }) || h('span', { class: 'muted', text: '—' })),
          ]);
        })),
      ]),
    ]);
  };
  return h('div', { class: 'wk-mgroups' }, [
    drawGroup(list.filter((r) => r.group === 'rate'), '金利（5日変化: bp）'),
    drawGroup(list.filter((r) => r.group !== 'rate'), '為替・商品（5日変化: %）'),
  ].filter(Boolean));
}
function stackedSplitBars(rows) {
  const list = arr(rows).filter((r) => r && ((r.up || 0) + (r.down || 0)) > 0);
  if (!list.length) return null;
  const maxTot = Math.max(...list.map((r) => (r.up || 0) + (r.down || 0)), 1);
  return h('div', { class: 'wk-splits' }, list.map((r) => {
    const up = r.up || 0, dn = r.down || 0;
    const upW = (up / maxTot) * 100;
    const dnW = (dn / maxTot) * 100;
    return h('div', { class: 'wk-split' }, [
      h('span', { class: 'wk-split__lbl', text: r.industry }),
      h('span', { class: 'wk-split__bar' }, [
        up ? h('i', { style: `width:${upW}%;background:var(--up)` }) : null,
        dn ? h('i', { style: `width:${dnW}%;background:var(--down)` }) : null,
      ]),
      h('span', { class: 'wk-split__val num' }, [
        h('span', { class: 'up', text: `上${up}` }),
        h('span', { class: 'muted', text: '・' }),
        h('span', { class: 'down', text: `下${dn}` }),
      ]),
    ]);
  }));
}
function weeklyTempChart(series) {
  const pts = arr(series).filter((p) => p && isNum(p.temp));
  if (pts.length < 2) return null;
  const W = 340, H = 124, L = 26, R = 16, T = 16, B = 22;
  const y = (v) => H - B - (Math.min(Math.max(v, 0), 100) / 100) * (H - T - B);
  const x = (i) => L + 10 + (i / (pts.length - 1)) * (W - L - R - 18);
  const kids = [
    sv('rect', { x: L, y: y(100), width: W - L - R, height: y(70) - y(100), fill: 'var(--up)', opacity: 0.09 }),
    sv('rect', { x: L, y: y(30), width: W - L - R, height: y(0) - y(30), fill: 'var(--down)', opacity: 0.09 }),
    sv('line', { x1: L, x2: W - R, y1: y(70), y2: y(70), stroke: 'var(--up)', opacity: 0.35, 'stroke-dasharray': '2 2', 'stroke-width': 0.8 }),
    sv('line', { x1: L, x2: W - R, y1: y(50), y2: y(50), stroke: 'var(--muted)', 'stroke-dasharray': '3 3', 'stroke-width': 0.9 }),
    sv('line', { x1: L, x2: W - R, y1: y(30), y2: y(30), stroke: 'var(--down)', opacity: 0.35, 'stroke-dasharray': '2 2', 'stroke-width': 0.8 }),
    sv('text', { x: L - 5, y: y(70) + 3, 'text-anchor': 'end', text: '70', style: 'font-size:8.5px' }),
    sv('text', { x: L - 5, y: y(50) + 3, 'text-anchor': 'end', text: '50', style: 'font-size:8.5px' }),
    sv('text', { x: L - 5, y: y(30) + 3, 'text-anchor': 'end', text: '30', style: 'font-size:8.5px' }),
    sv('text', { x: W - R - 2, y: y(88), 'text-anchor': 'end', text: '過熱帯', style: 'font-size:8px;fill:var(--up);opacity:.8' }),
    sv('text', { x: W - R - 2, y: y(10), 'text-anchor': 'end', text: '冷え帯', style: 'font-size:8px;fill:var(--down);opacity:.8' }),
    sv('path', { d: pathOf(pts.map((p) => p.temp), x, y), fill: 'none', stroke: 'var(--accent)', 'stroke-width': 2.2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }),
  ];
  pts.forEach((p, i) => {
    const px = x(i), py = y(p.temp);
    const col = p.temp >= 70 ? 'var(--up)' : p.temp <= 30 ? 'var(--down)' : 'var(--accent)';
    kids.push(sv('circle', { cx: px, cy: py, r: p.prev ? 3 : 3.6, fill: p.prev ? 'var(--surface)' : col, stroke: col, 'stroke-width': 1.8 }));
    kids.push(sv('text', { x: px, y: py - 8, 'text-anchor': 'middle', text: String(p.temp), style: 'fill:var(--text);font-weight:800;font-size:10px' }));
    kids.push(sv('text', { x: px, y: H - 5, 'text-anchor': 'middle', text: p.prev ? '前週' : `${md(p.date)}(${p.dow || ''})`, style: 'font-size:8.4px' }));
  });
  return sv('svg', { viewBox: `0 0 ${W} ${H}`, class: 'fig', role: 'img', 'aria-label': '相場温度の推移' }, kids);
}
function weeklyParagraphs(text) {
  const s = String(text || '').trim();
  if (!s) return [];
  const sents = s.split(/(?<=。)/).map((x) => x.trim()).filter(Boolean);
  const paras = [];
  let buf = '';
  sents.forEach((st) => {
    if (buf && (buf.length + st.length > 220 || buf.length >= 170)) {
      paras.push(buf);
      buf = st;
    } else {
      buf += st;
    }
  });
  if (buf) paras.push(buf);
  return paras.map((p) => h('p', { class: 'read__body wk-para' }, rich(p)));
}
function weeklyReading(sec, opts = {}) {
  if (!sec || (!sec.body && !sec.text)) return null;
  const [body, so] = splitSo(sec.body || sec.text || '');
  const out = [];
  if (opts.hasFig && so) out.push(soLine(so));

  if (opts.mode === 'numbered') {
    const parts = body.split(/(?:^|(?<=。|\s))(\d+)\.\s*/).filter((x) => x !== '');
    const items = [];
    for (let i = 0; i + 1 < parts.length; i += 2) {
      if (/^\d+$/.test(parts[i])) items.push([parts[i], parts[i + 1].trim()]);
    }
    if (items.length >= 2) {
      out.push(h('div', { class: 'wk-items' }, items.map(([no, txt]) => {
        const m = /^([^:：]+)[:：]\s*([\s\S]*)$/.exec(txt);
        return h('div', { class: 'wk-item' }, [
          h('span', { class: 'read__no num', text: no }),
          h('div', { class: 'wk-item__body' }, m
            ? [h('div', { class: 'wk-item__title', text: m[1].trim() }), h('p', { class: 'read__body' }, rich(m[2].trim()))]
            : [h('p', { class: 'read__body' }, rich(txt))]),
        ]);
      })));
      if (!opts.hasFig && so) out.push(soLine(so));
      return h('div', { class: opts.hasFig ? 'wk-read' : '' }, out);
    }
  }
  if (opts.mode === 'bullets') {
    const items = body.split(/(?:^|(?<=。|\s))・\s*/).map((x) => x.trim()).filter(Boolean);
    if (items.length >= 2) {
      out.push(h('ul', { class: 'wk-bullets' }, items.map((txt) => {
        const m = /^([^:：]+)[:：]\s*([\s\S]*)$/.exec(txt);
        return h('li', {}, m
          ? [h('b', { class: 'wk-bullet__title', text: m[1].trim() + '：' }), ...rich(m[2].trim())]
          : rich(txt));
      })));
      if (!opts.hasFig && so) out.push(soLine(so));
      return h('div', { class: opts.hasFig ? 'wk-read' : '' }, out);
    }
  }
  weeklyParagraphs(body).forEach((p) => out.push(p));
  if (!opts.hasFig && so) out.push(soLine(so));
  return out.length ? h('div', { class: opts.hasFig ? 'wk-read' : '' }, out) : null;
}
function weeklyBody() {
  const w = S.weekly;
  if (!w) return [];
  const m = w.metrics || null;
  const secs = arr(w.sections).filter((s) => s && (s.title || s.body));
  const used = new Set();
  const takeSec = (re) => {
    const idx = secs.findIndex((s, i) => !used.has(i) && re.test(String(s.title || '')));
    if (idx < 0) return null;
    used.add(idx);
    return secs[idx];
  };

  if (!m) return [['週報', () => card(null, readList(secs))]];

  const sMove = takeSec(/指数|物色/);
  const sMacro = takeSec(/マクロ/);
  const sLedger = takeSec(/候補|台帳/);
  const sGap = takeSec(/想定/);
  const sSwing = takeSec(/注文|温度/);
  const sEarn = takeSec(/決算/);
  const sFlow = takeSec(/局面|需給/);
  const sLesson = takeSec(/教訓/);
  const sNext = takeSec(/来週|注目/);

  const days = arr(m.days);
  const p = m.period || {};
  const ix = m.indices || {};
  const nk = ix.nikkei || {};
  const tp = ix.topix || {};
  const ct = m.contrib || {};
  const sc = m.sectors || {};
  const mac = arr(m.macro);
  const gap = m.gap || {};
  const th = m.thermo || {};
  const led = m.ledger || {};
  const sw = m.swing || {};
  const ea = m.earnings || {};
  const fl = m.flows || {};

  const navDefs = [];
  const addNav = (id, label) => navDefs.push([id, label]);

  const cards = [];
  if (days.length) addNav('wk-move', '値動き');
  if (arr(ct.pos).length || arr(ct.neg).length || arr(sc.top).length || arr(sc.bot).length || sMove) addNav('wk-sector', '物色・寄与');
  if (mac.length || sMacro) addNav('wk-macro', 'マクロ');
  if (arr(gap.rows).length || sGap) addNav('wk-gap', '想定と実際');
  if ((ea.total || 0) > 0 || sEarn) addNav('wk-earn', '決算');
  if ((led.overall && led.overall.count) || arr(led.by_signal).length || sLedger) addNav('wk-ledger', '候補');
  if (arr(th.series).length || arr(sw.week_closed).length || (sw.cum && sw.cum.n) || sSwing) addNav('wk-swing', '注文・温度');
  if (fl.investors || fl.margin || fl.short || sFlow) addNav('wk-flow', '局面・需給');
  if (sLesson) addNav('wk-lesson', '教訓');
  if (sNext || arr(ea.next_schedule).length) addNav('wk-next', '来週');

  if (navDefs.length >= 2) {
    cards.push(['移動バー', () => h('div', { class: 'wk-nav', role: 'navigation', 'aria-label': '週報の項目' }, navDefs.map(([id, lb]) => h('button', {
      class: 'wk-nav__btn', type: 'button', text: lb,
      onclick: () => { const el = document.getElementById(id); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' }); },
    })))]);
  }

  // 1. 1週間の値動き
  cards.push(['1週間の値動き', () => {
    if (!days.length) return null;
    const rangeTxt = [
      isNum(nk.high) ? `高値 ${fmt(nk.high, 0)}円（${md(nk.high_date)}）` : '',
      isNum(nk.low) ? `安値 ${fmt(nk.low, 0)}円（${md(nk.low_date)}）` : '',
    ].filter(Boolean).join('　');
    return card('1週間の値動き', [
      weeklyIndexChart(days, p.prev),
      h('div', { class: 'legend' }, [
        h('span', {}, [h('i', { style: `background:${COLOR(tone(nk.wk_pct))}` }), '日経平均（前週末=0%）']),
        h('span', {}, [h('i', { style: 'background:var(--accent);border-top:2px dashed var(--accent);height:0' }), 'TOPIX']),
      ]),
      rangeTxt ? h('p', { class: 'note', text: `日経レンジ: ${rangeTxt}` }) : null,
      h('div', { style: 'margin-top:12px' }, weeklyDaysBoard(days)),
    ], { id: 'wk-move', cls: 'wk-card', meta: p.prev ? `${md(p.prev)} 終値比` : '' });
  }]);

  // 2. 物色と寄与
  cards.push(['物色と寄与', () => {
    const cRows = arr(ct.pos).concat(arr(ct.neg)).sort((a, b) => (b.yen || 0) - (a.yen || 0))
      .map((r) => ({ label: clean(r.name), v: r.yen, text: sgn(r.yen, 0) + '円', onclick: r.code ? () => openStock(r.code, r.name) : null }));
    const sTop = arr(sc.top), sBot = arr(sc.bot);
    const sRows = sTop.concat(sBot).sort((a, b) => (b.pct || 0) - (a.pct || 0))
      .map((r) => ({ label: String(r.sector || '').replace(/業$/, ''), v: r.pct, text: pct(r.pct, 2) }));
    const hasFig = cRows.length > 0 || sRows.length > 0;
    if (!hasFig && !sMove) return null;
    return card('物色と寄与', [
      cRows.length ? h('div', { class: 'col__title', text: '日経平均 5日の寄与（銘柄）' }) : null,
      cRows.length ? divBars(cRows) : null,
      cRows.length ? h('p', { class: 'note', text: ct.source === 'period' ? '公表ウエートから機械算出した5日間の寄与度（円）。' : '各日の大引寄与上位6銘柄の5日合算（参考値）。' }) : null,
      sRows.length ? h('div', { class: 'col__title', style: cRows.length ? 'margin-top:14px' : '', text: `業種5日騰落（${sc.kind === '33' ? '東証33業種' : '225業種'}・上位/下位）` }) : null,
      sRows.length ? divBars(sRows) : null,
      sRows.length ? h('p', { class: 'note', text: '5営業日の日次騰落率を複利でつないだ値。' }) : null,
      weeklyReading(sMove, { hasFig }),
    ].filter(Boolean), { id: 'wk-sector', cls: 'wk-card' });
  }]);

  // 3. マクロの1週間
  cards.push(['マクロの1週間', () => {
    if (!mac.length && !sMacro) return null;
    return card('マクロの1週間', [
      weeklyMacroTable(mac),
      weeklyReading(sMacro, { hasFig: mac.length > 0 }),
    ].filter(Boolean), { id: 'wk-macro', cls: 'wk-card', meta: p.prev ? `${md(p.prev)}比` : '' });
  }]);

  // 4. 想定と実際
  cards.push(['想定と実際', () => {
    const hasFig = arr(gap.rows).length > 0;
    if (!hasFig && !sGap) return null;
    return card('想定と実際', [
      hasFig ? h('div', { class: 'kpis', style: 'margin:0 0 12px' }, [
        kpi('向きが一致', `${gap.match_n ?? 0}/${gap.total ?? 0}日`, '符号が同じ日'),
        kpi('平均誤差', isNum(gap.mae) ? `${fmt(gap.mae, 2)}pt` : '—', '絶対値の平均'),
        kpi('想定＞実際', `${gap.over_n ?? 0}/${gap.total ?? 0}日`, '高めに見た日'),
      ]) : null,
      hasFig ? weeklyGapChart(gap) : null,
      hasFig ? h('p', { class: 'note', text: '寄り前の想定は先物や米株・為替から出した目安であり、予測ではありません。' }) : null,
      weeklyReading(sGap, { hasFig }),
    ].filter(Boolean), { id: 'wk-gap', cls: 'wk-card' });
  }]);

  // 5. 決算の風向き
  cards.push(['決算の風向き', () => {
    const tot = ea.total || 0;
    const hasFig = tot > 0;
    if (!hasFig && !sEarn) return null;
    const upW = tot ? ((ea.up || 0) / tot) * 100 : 0;
    const noW = tot ? ((ea.none || 0) / tot) * 100 : 0;
    const dnW = tot ? ((ea.down || 0) / tot) * 100 : 0;
    const notable = arr(ea.notable_up).concat(arr(ea.notable_down));
    return card('決算の風向き', [
      hasFig ? h('div', { class: 'breadth', style: 'margin-top:0' }, [
        h('div', { class: 'breadth__bar' }, [
          ea.up ? h('i', { style: `width:${upW}%;background:var(--up)` }) : null,
          ea.none ? h('i', { style: `width:${noW}%;background:var(--line)` }) : null,
          ea.down ? h('i', { style: `width:${dnW}%;background:var(--down)` }) : null,
        ].filter(Boolean)),
        h('div', { class: 'breadth__labels num' }, [
          h('span', { class: 'up', text: `上向き ${ea.up || 0}` }),
          h('span', { class: 'muted', text: `判定なし ${ea.none || 0}` }),
          h('span', { class: 'down', text: `下向き ${ea.down || 0}` }),
        ]),
      ]) : null,
      (ea.up_rx && isNum(ea.up_rx.avg)) || (ea.down_rx && isNum(ea.down_rx.avg))
        ? h('div', { class: 'kpis', style: 'margin-top:12px' }, [
          ea.up_rx && isNum(ea.up_rx.avg) ? kpi('上向きの反応平均', pct(ea.up_rx.avg, 2), `${ea.up_rx.n}件・うちマイナス${ea.up_rx.neg_n}件`, tone(ea.up_rx.avg)) : null,
          ea.down_rx && isNum(ea.down_rx.avg) ? kpi('下向きの反応平均', pct(ea.down_rx.avg, 2), `${ea.down_rx.n}件・うちプラス${ea.down_rx.pos_n}件`, tone(ea.down_rx.avg)) : null,
        ].filter(Boolean)) : null,
      arr(ea.by_industry).length ? h('div', { class: 'col__title', style: 'margin-top:14px', text: '業種別の向き' }) : null,
      arr(ea.by_industry).length ? stackedSplitBars(ea.by_industry) : null,
      notable.length ? h('div', { class: 'col__title', style: 'margin-top:14px', text: '反応が大きかった主な決算（市場差）' }) : null,
      notable.length ? h('div', { class: 'stockchips' }, notable.map((it) => h('button', {
        class: 'stockchip', type: 'button', onclick: () => openStock(it.code, it.name),
      }, [
        h('span', { class: 'tag ' + (it.dir === 'up' ? 'badge--up' : 'badge--down'), text: it.dir === 'up' ? '上' : '下' }),
        h('span', { text: clean(it.name) }),
        h('span', { class: 'num ' + tone(it.ex), text: pct(it.ex, 1) }),
      ]))) : null,
      hasFig ? h('p', { class: 'note', text: '読んだ開示の集計であり、全開示の集計ではありません。' }) : null,
      weeklyReading(sEarn, { hasFig }),
    ].filter(Boolean), { id: 'wk-earn', cls: 'wk-card', meta: tot ? `${tot}件` : '' });
  }]);

  // 6. 候補の成績（発掘台帳）
  cards.push(['候補の成績', () => {
    const ov = led.overall || {};
    const sigs = arr(led.by_signal).filter((r) => isNum(r.x5_median));
    const hasFig = isNum(ov.count) || sigs.length > 0;
    if (!hasFig && !sLedger) return null;
    return card('候補の成績（発掘台帳）', [
      hasFig ? h('div', { class: 'kpis', style: 'margin:0 0 12px' }, [
        isNum(led.week_count) ? kpi('今週フラグ', `${led.week_count}銘柄`, arr(led.week_by_signal).slice(0, 1).map((x) => `${x.signal}${x.count}`).join('')) : null,
        isNum(ov.d5_median) ? kpi('累計5日後', pct(ov.d5_median, 2), `${ov.count}件・上昇${Math.round((ov.hit_rate || 0) * 100)}%`, tone(ov.d5_median)) : null,
        isNum(ov.x5_median) ? kpi('市場との差', pct(ov.x5_median, 2), `勝ち${Math.round((ov.beat5 || 0) * 100)}%`, tone(ov.x5_median)) : null,
      ].filter(Boolean)) : null,
      sigs.length ? h('div', { class: 'col__title', text: 'シグナル別 5日後の市場差（累計中央値）' }) : null,
      sigs.length ? divBars(sigs.map((r) => ({
        label: `${r.signal} (${r.count})`,
        v: r.x5_median,
        text: pct(r.x5_median, 2),
      }))) : null,
      sigs.length ? h('p', { class: 'note', text: `累計 ${md(led.asof)} 時点。件数5件以上を表示。括弧内は件数。` }) : null,
      weeklyReading(sLedger, { hasFig }),
    ].filter(Boolean), { id: 'wk-ledger', cls: 'wk-card' });
  }]);

  // 7. 注文の成績と相場温度
  cards.push(['注文の成績と温度', () => {
    const tempPts = arr(th.series);
    const closed = arr(sw.week_closed);
    const cum = sw.cum || {};
    const mid = sw.mid || {};
    const vf = sw.verify || {};
    const pa = sw.paper_acc || {};
    const curve = arr(pa.curve);
    const hasFig = tempPts.length >= 2 || closed.length > 0 || isNum(cum.n) || curve.length >= 2;
    if (!hasFig && !sSwing) return null;

    const compRows = [];
    const cell = (val, cls) => h('td', { class: 'num' + (cls ? ' ' + cls : ''), text: val });
    if (isNum(cum.n) || isNum(vf.n)) {
      compRows.push(h('tr', {}, [h('td', { class: 'l', text: '件数' }), cell(isNum(cum.n) ? `${cum.n}件` : '—'), cell(isNum(vf.n) ? `${vf.n}回` : '—'), cell('—')]));
      compRows.push(h('tr', {}, [h('td', { class: 'l', text: '勝ちの割合' }), cell(isNum(cum.win_rate) ? `${cum.win_rate}%` : '—'), cell(isNum(vf.win) ? `${vf.win}%` : '—'), cell(isNum(vf.base_win) ? `${vf.base_win}%` : '—')]));
      compRows.push(h('tr', {}, [h('td', { class: 'l', text: '平均' }), cell(pct(cum.avg, 2), tone(cum.avg)), cell(pct(vf.avg, 2), tone(vf.avg)), cell(pct(vf.base_avg, 2), tone(vf.base_avg))]));
      compRows.push(h('tr', {}, [h('td', { class: 'l', text: '口座の倍率' }), cell(isNum(pa.final) ? `${fmt(pa.final, 3)}倍` : '—', tone(isNum(pa.final) ? pa.final - 1 : null)), cell(isNum(vf.acc_final) ? `${fmt(vf.acc_final, 3)}倍` : '—', tone(isNum(vf.acc_final) ? vf.acc_final - 1 : null)), cell('—')]));
      compRows.push(h('tr', {}, [h('td', { class: 'l', text: '最大目減り' }), cell(isNum(pa.dd) ? pct(pa.dd, 1) : '—', 'down'), cell(isNum(vf.acc_dd) ? pct(vf.acc_dd, 1) : '—', 'down'), cell('—')]));
    }
    return card('注文の成績と相場温度', [
      tempPts.length >= 2 ? h('div', { class: 'col__title', text: '相場温度の推移（0〜100）' }) : null,
      tempPts.length >= 2 ? weeklyTempChart(tempPts) : null,
      closed.length ? h('div', { class: 'col__title', style: 'margin-top:14px', text: `今週決済された短期注文（${closed.length}件）` }) : null,
      closed.length ? divBars(closed.map((o) => ({
        label: `${clean(o.name)}${o.why === 'stop' ? ' [損切]' : ''}`,
        v: o.ret,
        text: pct(o.ret, 2),
        onclick: o.code ? () => openStock(o.code, o.name) : null,
      }))) : null,
      compRows.length ? h('div', { class: 'col__title', style: 'margin-top:14px', text: '実績と検証の比較' }) : null,
      compRows.length ? h('table', { class: 'table' }, [
        h('thead', {}, h('tr', {}, [h('th', { text: '' }), h('th', { text: '実績' }), h('th', { text: '検証' }), h('th', { text: '基準*' })])),
        h('tbody', {}, compRows),
      ]) : null,
      curve.length >= 2 ? h('div', { style: 'margin-top:12px' }, [
        h('div', { class: 'col__title', text: '実績口座の資産推移（開始=1.000）' }),
        lineChart(curve.map((pt) => pt[1]), {
          h: 96, base: 1.0, dates: curve.map((pt) => pt[0]),
          fmtLast: (v) => fmt(v, 3), tone: tone(curve[curve.length - 1][1] - 1.0), label: '実績口座の資産推移',
        }),
      ]) : null,
      (isNum(cum.open) || isNum(mid.n)) ? h('p', { class: 'note', text: `保有中（短期）: ${cum.open ?? 0}件${isNum(cum.open_avg) ? `（含み平均 ${pct(cum.open_avg, 2)}）` : ''}　／　中期: 決済${mid.n ?? 0}件${isNum(mid.avg) ? `（平均 ${pct(mid.avg, 2)}）` : ''}・保有中${mid.open ?? 0}件${isNum(mid.open_avg) ? `（含み平均 ${pct(mid.open_avg, 2)}）` : ''}` }) : null,
      hasFig ? h('p', { class: 'note', text: '*基準は同じ銘柄を毎日買って5日後に売った場合。検証には生存者の偏り（今の採用銘柄で計測）があり、急落に弱い点に注意。温度は逆張りの物差しで、注文の条件には使っていません。' }) : null,
      weeklyReading(sSwing, { hasFig }),
    ].filter(Boolean), { id: 'wk-swing', cls: 'wk-card' });
  }]);

  // 8. 局面と需給の振り返り
  cards.push(['局面と需給の振り返り', () => {
    const inv = fl.investors;
    const mg = fl.margin;
    const sh = fl.short;
    const mgWeeks = arr(mg && mg.weeks);
    const hasPhase = days.some((d) => d.phase_label);
    const hasFig = hasPhase || (inv && arr(inv.rows).length) || mgWeeks.length >= 2 || !!sh;
    if (!hasFig && !sFlow) return null;
    const phaseItems = [];
    if (th.prev_phase) phaseItems.push({ label: '前週', phase: th.prev_phase, normal: /平常/.test(th.prev_phase) });
    days.forEach((d) => {
      if (d.phase_label) phaseItems.push({ label: `${md(d.date)}(${d.dow || ''})`, phase: d.phase_label, normal: d.phase === 'normal' || /平常/.test(d.phase_label) });
    });
    return card('局面と需給の振り返り', [
      phaseItems.length ? h('div', { class: 'col__title', text: '局面の推移' }) : null,
      phaseItems.length ? h('div', { class: 'wk-phases' }, phaseItems.map((it) => h('div', { class: 'wk-phase' + (it.normal ? '' : ' wk-phase--alert') }, [
        h('span', { class: 'wk-phase__d num', text: it.label }),
        h('span', { class: 'wk-phase__t', text: it.phase }),
      ]))) : null,
      inv && arr(inv.rows).length ? h('div', { style: 'margin-top:14px' }, [
        h('div', { class: 'col__title', text: `投資部門別の売買差引（プライム・${md(inv.end)}週）` }),
        divBars(inv.rows.map((r) => ({ label: r.label, v: r.val, text: sgn(r.val, 0) + '億' }))),
      ]) : null,
      mg && mgWeeks.length >= 2 ? h('div', { style: 'margin-top:14px' }, [
        h('div', { class: 'col__title', text: `信用買残の12週推移（JPX・${md(mg.latest_date)}時点）` }),
        h('div', { class: 'kpis', style: 'margin:6px 0 8px' }, [
          kpi('信用買残', isNum(mg.latest_tril) ? `${fmt(mg.latest_tril, 2)}兆円` : '—', isNum(mg.ratio) ? `倍率 ${fmt(mg.ratio, 1)}倍` : ''),
          isNum(mg.chg_1w) ? kpi('1週前比', pct(mg.chg_1w, 1), '投げ目安 -5%', tone(mg.chg_1w)) : null,
          isNum(mg.chg_4w) ? kpi('4週前比', pct(mg.chg_4w, 1), '直近1か月', tone(mg.chg_4w)) : null,
        ].filter(Boolean)),
        lineChart(mgWeeks.map((x) => x.buy_tril), {
          h: 92, dates: mgWeeks.map((x) => x.date),
          fmtLast: (v) => fmt(v, 2) + '兆', tone: tone(mg.chg_4w), label: '信用買残の推移',
        }),
      ]) : null,
      sh ? h('div', { class: 'kpis', style: 'margin-top:12px' }, [
        kpi('空売り比率', isNum(sh.ratio) ? `${fmt(sh.ratio, 1)}%` : '—', isNum(sh.avg5) ? `5日平均 ${fmt(sh.avg5, 1)}%` : ''),
        isNum(sh.value_tril) ? kpi('東証売買代金', `${fmt(sh.value_tril, 2)}兆円`, md(sh.latest_date)) : null,
      ].filter(Boolean)) : null,
      hasFig ? h('p', { class: 'note', text: '海外投資家の売り越しを売る理由として使う根拠は確認されていません。空売り比率の検証は1年だけで「売りが溜まった＝上がる」とは言えません。' }) : null,
      weeklyReading(sFlow, { hasFig }),
    ].filter(Boolean), { id: 'wk-flow', cls: 'wk-card' });
  }]);

  // 9. 今週の教訓
  cards.push(['今週の教訓', () => (sLesson ? card('今週の教訓', weeklyReading(sLesson, { mode: 'numbered' }), { id: 'wk-lesson', cls: 'wk-card' }) : null)]);

  // 10. 来週の注目
  cards.push(['来週の注目', () => {
    const sched = arr(ea.next_schedule);
    if (!sNext && !sched.length) return null;
    return card('来週の注目', [
      sched.length ? h('div', { class: 'wk-sched' }, sched.map((it) => h('div', { class: 'wk-sched__item' }, [
        h('span', { class: 'badge badge--plain num', text: `${md(it.date)} ${it.count}件` }),
        arr(it.names).length ? h('span', { class: 'muted', style: 'font-size:12px', text: it.names.join('・') }) : null,
      ]))) : null,
      weeklyReading(sNext, { mode: 'bullets', hasFig: sched.length > 0 }),
    ].filter(Boolean), { id: 'wk-next', cls: 'wk-card' });
  }]);

  // 11. その他の節（未使用のセクションを落とさず表示）
  const rest = secs.filter((_, i) => !used.has(i));
  if (rest.length) cards.push(['その他の総括', () => card('その他の総括', readList(rest))]);

  return cards;
}

/* ==================== 機関視点 ==================== */
const INST_JUMPS = [
  ['inst-head', '結論'],
  ['inst-short', '短期'],
  ['inst-flow', '主体'],
  ['inst-style', '器・EPS'],
  ['inst-map', '4象限'],
  ['inst-veh', '受け皿'],
  ['inst-trap', '点検'],
];
const QUAD_BADGE = { lead: 'up', fade: 'plain', turn: 'warn', lag: 'down' };
const okuFmt = (v, withSign = true) => {
  if (!isNum(v)) return '—';
  const sg = withSign ? (v > 0 ? '+' : v < 0 ? '-' : '±') : (v < 0 ? '-' : '');
  const a = Math.abs(v);
  return a >= 10000 ? `${sg}${(a / 10000).toFixed(2)}兆` : `${sg}${fmt(a, 0)}億`;
};
/* 区分より後の値を混ぜずに ai_institutional を取る（前場は大引を参照せず寄り前の分を使う） */
function aiInstOf(slot) {
  const cur = (sd(slot) || {}).ai_institutional;
  if (cur && cur.headline) return { a: cur, label: SLOT_LABEL[slot] };
  if (slot !== 'preopen') {
    const pre = (sd('preopen') || {}).ai_institutional;
    if (pre && pre.headline) return { a: pre, label: '寄り前' };
  }
  return null;
}
function instOf(slot) {
  return (sd(slot) || {}).institutional || null;
}
function renderInstitutional() {
  const slot = S.slot;
  if (!sd(slot)) return [noSlotCard()];
  const ins = instOf(slot);
  const mf = (sd(slot) || {}).macro_flow || pick('macro_flow', slot) || {};
  if (!ins && !mf.foreign && !mf.short && !mf.size) {
    return [card('機関視点', empty('この区分の機関視点データはまだありません'))];
  }
  const head = markOv(safe('機関視点の結論', () => instHeadCard(slot, ins || {}, mf)), 'inst-head', 1);
  const shortC = markOv(safe('短期の資金シフト', () => instShortCard(slot, ins || {}, mf)), 'inst-short', 2);
  const flowC = markOv(safe('投資主体別の資金フロー', () => instFlowCard(ins || {}, mf)), 'inst-flow', 3);
  const styleC = markOv(safe('株高の中身と器', () => instStyleCard(ins || {}, mf)), 'inst-style', 4);
  const mapC = markOv(safe('資金シフト地図', () => instMapCard(ins || {})), 'inst-map', 5);
  const vehC = markOv(safe('受け皿銘柄', () => instVehicleCard(ins || {})), 'inst-veh', 6);
  const trapC = markOv(safe('思い込み点検', () => instTrapCard(slot, ins || {})), 'inst-trap', 7);
  return [h('div', { class: 'inst' }, [
    head,
    h('div', { class: 'inst__grid' }, [
      h('div', { class: 'inst__main' }, [shortC, mapC, vehC].filter(Boolean)),
      h('div', { class: 'inst__side' }, [flowC, styleC, trapC].filter(Boolean)),
    ]),
  ].filter(Boolean))];
}

function instTermBox(kindLabel, cls, sec) {
  if (!sec || (!sec.title && !sec.body)) return null;
  const [body, so] = splitSo(sec.body || '');
  return h('div', { class: 'inst-term ' + cls }, [
    h('div', { class: 'inst-term__kicker' }, badge(kindLabel, cls === 'inst-term--short' ? 'up' : '')),
    sec.title ? h('h3', { class: 'inst-term__title', text: sec.title }) : null,
    body ? h('p', { class: 'inst-term__body' }, rich(body)) : null,
    soLine(so),
  ]);
}

function instHeadCard(slot, ins, mf) {
  const ai = aiInstOf(slot);
  const pl = ins.players || {};
  const val = ins.valuation || {};
  const sec = ins.sectors || {};
  const sh = (ins.short_term && ins.short_term.short) || mf.short || {};
  const szRows = arr(mf.size && mf.size.rows);
  const valRow = szRows.find((r) => r.key === 'value'), groRow = szRows.find((r) => r.key === 'growth');
  const topSec = arr(sec.rows)[0];

  const kpis = [];
  if (pl.sums4 && isNum(pl.sums4.foreign)) {
    const fSt = pl.streaks && pl.streaks.foreign;
    kpis.push(kpi('海外勢（4週）', okuFmt(pl.sums4.foreign), fSt ? `${fSt.n}週連続${fSt.dir === 'buy' ? '買' : '売'}` : '東証プライム', tone(pl.sums4.foreign)));
  }
  if (valRow && groRow && isNum(valRow.rel20) && isNum(groRow.rel20)) {
    const gap = valRow.rel20 - groRow.rel20;
    const dom = gap >= 0 ? 'バリュー' : 'グロース';
    kpis.push(kpi('優位スタイル', dom, `20日差 ${sgn(Math.abs(gap), 1)}pt`));
  }
  if (topSec) {
    kpis.push(kpi('強さ1位', trunc(topSec.g, 8), `${topSec.quad_label || ''} 60日${pct(topSec.rs60, 0)}`, 'up'));
  }
  if (isNum(sh.ratio)) {
    kpis.push(kpi('空売り比率', fmt(sh.ratio, 1) + '%', `5日平均 ${isNum(sh.r5) ? fmt(sh.r5, 1) + '%' : '—'}`));
  } else if (val.horizons && arr(val.horizons).length) {
    const h20 = arr(val.horizons).find((x) => x.days === 20) || val.horizons[val.horizons.length - 1];
    kpis.push(kpi(`予想EPS(${h20.days}日)`, pct(h20.eps_pct, 1), h20.driver === 'eps' ? '業績主導' : 'PER主導', tone(h20.eps_pct)));
  }

  let headline = '', gist = '', when = md(ins.asof) ? `${md(ins.asof)}時点` : '';
  let dual = null, shifts = null, src = null;
  if (ai) {
    const a = ai.a;
    headline = a.headline;
    gist = a.gist || '';
    const aiName = String(a.method || '').split(' ')[0] || 'AI';
    when = `${aiName}・${ai.label} ${hm(a.generated_at) || ''}`.trim();
    dual = h('div', { class: 'inst-dual' }, [
      instTermBox('短期（今日〜数日）', 'inst-term--short', a.short_term),
      instTermBox('中長期（数週〜数か月）', 'inst-term--mid', a.mid_term),
    ].filter(Boolean));
    if (arr(a.shifts).length) {
      shifts = h('div', { style: 'margin-top:12px' }, [
        h('div', { class: 'col__title', text: '配分が動く条件（もし〜なら）' }),
        h('div', { class: 'ifs' }, arr(a.shifts).map((p) => {
          const m = /^もし(.+?)(なら|たら|れば)[、,](.*)$/.exec(p);
          return h('div', { class: 'if' }, [h('span', { class: 'if__mark', text: 'もし' }),
            h('div', { class: 'if__body' }, m ? [h('b', {}, rich(m[1] + m[2])), h('br'), ...rich(m[3])] : rich(p.replace(/^もし/, '')))]);
        })),
      ]);
    }
    src = sourcesBlock(a.sources);
  } else {
    headline = topSec
      ? `資金は${arr(sec.overweight).slice(0, 2).join('・')}に傾き、${arr(sec.underweight).slice(0, 2).join('・')}は下位`
      : (pl.headline || val.headline || '機関投資家の資金配分');
    gist = [pl.headline, val.headline].filter(Boolean).join('。') + (pl.headline || val.headline ? '。' : '');
    when = [when, '自動集計'].filter(Boolean).join('・');
  }
  const [gBody, gSo] = splitSo(gist);
  return h('section', { class: 'card chhead' }, [
    h('div', { class: 'chhead__kicker' }, [badge('機関視点', ''), when ? h('span', { text: when }) : null]),
    h('h2', { class: 'chhead__title', text: headline }),
    gBody ? h('p', { class: 'chhead__gist' }, rich(gBody)) : null,
    soLine(gSo),
    kpis.length ? h('div', { class: 'kpis' }, kpis) : null,
    dual,
    shifts,
    src,
  ]);
}

function instShortCard(slot, ins, mf) {
  const st = ins.short_term || {};
  const sh = st.short || mf.short || null;
  const rot = st.rotation || null;
  const up = st.us_pulse || null;
  const sp = st.session_pulse || null;
  const sec = ins.sectors || {};
  const byG = new Map(arr(sec.rows).map((r) => [r.g, r]));
  const kids = [];

  if (sh && isNum(sh.ratio)) {
    kids.push(h('div', { class: 'kpis', style: 'margin-top:0;margin-bottom:10px' }, [
      kpi('空売り比率', fmt(sh.ratio, 1) + '%', md(sh.date)),
      kpi('5日平均', isNum(sh.r5) ? fmt(sh.r5, 1) + '%' : '—', isNum(sh.rank) ? `1年の${sh.rank}%位置` : ''),
      isNum(sh.total) ? kpi('東証売買代金', fmt(sh.total / 1e6, 2) + '兆', isNum(sh.total_ratio) ? `20日比 ${sh.total_ratio}%` : (sh.total_avg20 ? `20日比 ${Math.round(sh.total / sh.total_avg20 * 100)}%` : '')) : null,
    ].filter(Boolean)));
  }

  if (up) {
    const grpList = (title, list, cls) => h('div', { class: 'inst-box' }, [
      h('div', { class: 'inst-box__title' }, [h('span', { class: cls, text: title })]),
      arr(list).length
        ? h('div', { class: 'inst-box__list' }, arr(list).map((x) => h('div', { style: 'font-size:13px;line-height:1.5' }, [
          h('b', { text: x.g }), `（${x.rank}位・${x.quad}）`, h('span', { class: 'num ' + tone(x.us_score), text: ` 米${sgn(x.us_score, 2)}` })])))
        : h('div', { class: 'muted', style: 'font-size:12.5px', text: '該当なし' }),
    ]);
    kids.push(h('div', { class: 'col__title', text: '米国の風 × 日本の中長期強弱（寄り前）' }));
    if (arr(up.strong_tw).length || arr(up.weak_tw).length || arr(up.strong_hw).length) {
      kids.push(h('div', { class: 'inst-split', style: 'margin-bottom:10px' }, [
        grpList('強い業種 × 米追風', up.strong_tw, 'up'),
        grpList('弱い業種 × 米追風（短期反発の種）', up.weak_tw, ''),
      ]));
      if (arr(up.strong_hw).length) kids.push(grpList('強い業種 × 米向風（押し目・利益確定の点検）', up.strong_hw, 'down'));
    } else {
      kids.push(h('div', { class: 'inst-split', style: 'margin-bottom:10px' }, [
        h('div', { class: 'inst-box' }, [
          h('div', { class: 'inst-box__title' }, h('span', { class: 'up', text: '相対的に底堅い（連想上位）' })),
          ...arr(up.tw_top).map((x) => h('div', { style: 'font-size:13px' }, [x.sector.replace(/（.+）/, ''), ' ', h('span', { class: 'num ' + tone(x.score), text: sgn(x.score, 2) })])),
        ]),
        h('div', { class: 'inst-box' }, [
          h('div', { class: 'inst-box__title' }, h('span', { class: 'down', text: '重くなりやすい（連想下位）' })),
          ...arr(up.hw_bot).map((x) => h('div', { style: 'font-size:13px' }, [x.sector.replace(/（.+）/, ''), ' ', h('span', { class: 'num ' + tone(x.score), text: sgn(x.score, 2) })])),
        ]),
      ]));
    }
  }

  if (sp) {
    if (arr(sp.top3).length || arr(sp.bot3).length) {
      kids.push(h('div', { class: 'inst-split', style: 'margin-bottom:10px' }, [
        h('div', { class: 'inst-box' }, [
          h('div', { class: 'inst-box__title' }, h('span', { class: 'up', text: '当日33業種 上位' })),
          ...arr(sp.top3).map((x) => h('div', { style: 'font-size:13px;display:flex;justify-content:space-between' }, [x.sector, h('b', { class: 'num up', text: pct(x.pct, 2) })])),
        ]),
        h('div', { class: 'inst-box' }, [
          h('div', { class: 'inst-box__title' }, h('span', { class: 'down', text: '当日33業種 下位' })),
          ...arr(sp.bot3).map((x) => h('div', { style: 'font-size:13px;display:flex;justify-content:space-between' }, [x.sector, h('b', { class: 'num down', text: pct(x.pct, 2) })])),
        ]),
      ]));
    }
    if (arr(sp.new_value).length || arr(sp.rank_up).length) {
      const chips = (lst, labelFn) => h('div', { class: 'stockchips' }, arr(lst).slice(0, 6).map((x) => h('button', {
        class: 'stockchip', type: 'button', onclick: () => openStock(x.code, x.name),
      }, [clean(x.name), h('span', { class: 'muted', text: labelFn(x) }), isNum(x.pct) ? h('span', { class: 'num ' + tone(x.pct), text: pct(x.pct, 1) }) : null])));
      if (arr(sp.new_value).length) {
        kids.push(h('div', { class: 'col__title', style: 'margin-top:8px', text: '売買代金ランキングの新顔' }));
        kids.push(chips(sp.new_value, (x) => `${x.rank}位`));
      }
      if (arr(sp.rank_up).length) {
        kids.push(h('div', { class: 'col__title', style: 'margin-top:8px', text: '売買代金 順位急上昇' }));
        kids.push(chips(sp.rank_up, (x) => `${x.prev_rank}→${x.rank}`));
      }
    }
  }

  if (arr(sec.rising).length || arr(sec.falling).length) {
    const mk = (title, list, cls) => h('div', { class: 'inst-box' }, [
      h('div', { class: 'inst-box__title' }, h('span', { class: cls, text: title })),
      arr(list).length ? h('div', { class: 'inst-box__list' }, arr(list).slice(0, 5).map((g) => {
        const r = byG.get(g) || {};
        return h('div', { style: 'font-size:12.5px;display:flex;justify-content:space-between;gap:6px' }, [
          h('span', { text: `${g}` }),
          h('span', { class: 'num muted', text: `${r.rank20 || r.rank5 || '—'}→${r.rank || '—'}位` }),
        ]);
      })) : h('div', { class: 'muted', style: 'font-size:12px', text: '該当なし' }),
    ]);
    kids.push(h('div', { class: 'col__title', style: 'margin-top:10px', text: '順位が急に動いた業種（5〜20日）' }));
    kids.push(h('div', { class: 'inst-split' }, [
      mk('急浮上（資金流入の初動候補）', sec.rising, 'up'),
      mk('急落（資金流出の点検）', sec.falling, 'down'),
    ]));
  }

  if (rot && (arr(rot.out).length || arr(rot.into).length)) {
    kids.push(h('div', { class: 'col__title', style: 'margin-top:12px', text: `日次の主役入れ替わり（${md(rot.prev)} → ${md(rot.asof)}）` }));
    if (arr(rot.themes).length) {
      kids.push(h('div', { class: 'chips', style: 'margin-top:0;margin-bottom:8px' }, arr(rot.themes).slice(0, 6).map((t) => badge(
        `${t.theme} 抜${t.out}/入${t.into}`, t.out > t.into ? 'down' : t.into > t.out ? 'up' : 'plain'))));
    }
    const rChips = (title, lst, cls) => h('div', { class: 'inst-box' }, [
      h('div', { class: 'inst-box__title' }, h('span', { class: cls, text: title })),
      h('div', { class: 'inst-box__list' }, arr(lst).slice(0, 5).map((x) => h('button', {
        class: 'row', type: 'button', style: 'padding:5px 2px', onclick: () => openStock(x.code, x.name),
      }, [
        h('div', { class: 'row__name', style: 'font-size:13px' }, [clean(x.name), x.th && x.th[0] ? h('span', { class: 'row__code', text: '#' + x.th[0] }) : null]),
        h('div', { class: 'row__right num ' + tone(x.now), style: 'font-size:12px;font-weight:700', text: `${pct(x.prev, 0)}→${pct(x.now, 0)}` }),
      ]))),
    ]);
    kids.push(h('div', { class: 'inst-split' }, [
      rChips(`前日の主役→置き去り(${rot.n_out || arr(rot.out).length})`, rot.out, 'down'),
      rChips(`出遅れ→買われた(${rot.n_into || arr(rot.into).length})`, rot.into, 'up'),
    ]));
  }
  if (!kids.length) return null;
  return card('短期の資金シフト（毎日更新）', kids, {
    meta: slot === 'preopen' ? '寄り前点検' : `${SLOT_LABEL[slot]}更新`,
    foot: '空売り比率は需給の事実で「売りが溜まった＝上がる」とは限りません（検証は1年のみ）。主役の入れ替わりは対市場（全銘柄中央値）との差で、明日の予測ではありません。',
  });
}

function instFlowCard(ins, mf) {
  const pl = ins.players;
  const fo = mf.foreign;
  const tabs = [];
  if (pl && arr(pl.rows).length) tabs.push(['jpx', '東証6主体（JPX）']);
  if (fo && arr(fo.weeks).length) tabs.push(['mof', '海外勢長期（財務省）']);
  if (!tabs.length) return null;
  if (!tabs.some(([k]) => k === S.instFlowTab)) S.instFlowTab = tabs[0][0];
  const body = h('div', {});
  const draw = () => {
    body.textContent = '';
    if (S.instFlowTab === 'jpx' && pl) {
      if (pl.headline) body.appendChild(h('p', { class: 'read__body', style: 'margin:0 0 10px;font-size:14px' }, rich(pl.headline)));
      const labels = arr(pl.labels);
      const shortLab = { foreign: '海外', trust: '信託', corp: '法人', fund: '投信', prop: '自己', indiv: '個人' };
      const bars = labels.map(({ key, label }) => {
        const v = (pl.sums4 || {})[key];
        const st = (pl.streaks || {})[key];
        const tag = st && st.n >= 2 ? `(${st.n}週${st.dir === 'buy' ? '買' : '売'})` : '';
        return { label: (shortLab[key] || label) + tag, v, text: okuFmt(v) };
      });
      body.appendChild(divBars(bars));
      const rows = arr(pl.rows).slice(0, 6);
      if (rows.length) {
        body.appendChild(h('div', { class: 'inst-tblwrap', style: 'margin-top:12px' }, h('table', { class: 'table table--narrow' }, [
          h('thead', {}, h('tr', {}, [h('th', { text: '週' }), h('th', { text: '海外' }), h('th', { text: '信託' }), h('th', { text: '法人' }), h('th', { text: '個人' })])),
          h('tbody', {}, rows.map((r) => h('tr', {}, [
            h('td', { class: 'l num muted', text: md(r.end) }),
            ...['foreign', 'trust', 'corp', 'indiv'].map((k) => h('td', { class: 'num ' + tone(r[k]), text: okuFmt(r[k]) })),
          ]))),
        ])));
      }
      body.appendChild(h('p', { class: 'note', text: `東証プライムの投資部門別差引（直近${pl.n_weeks || 4}週累計。信託銀行は年金等、事業法人は自社株買いを含みます）。` }));
    } else if (S.instFlowTab === 'mof' && fo) {
      if (fo.headline) body.appendChild(h('p', { class: 'read__body', style: 'margin:0 0 8px;font-size:14px' }, rich(fo.headline)));
      if (isNum(fo.res_bond4) || isNum(fo.nr_bond4)) {
        body.appendChild(h('div', { class: 'kpis', style: 'margin:0 0 10px' }, [
          kpi('海外株(4週)', okuFmt(fo.s4), isNum(fo.rank) ? `3年 ${fo.rank}%位置` : '', tone(fo.s4)),
          kpi('年初来累計', okuFmt(fo.ytd), '', tone(fo.ytd)),
          isNum(fo.res_bond4) ? kpi('日本勢外債(4週)', okuFmt(fo.res_bond4), '+は円売り側', tone(fo.res_bond4)) : null,
        ].filter(Boolean)));
      }
      const wks = arr(fo.weeks).slice(-12);
      if (wks.length) {
        const rows = wks.map((w) => {
          const v = isNum(w.v) ? w.v : isNum(w.stock) ? w.stock : isNum(w.val) ? w.val : isNum(w.net) ? w.net : null;
          return { label: md(w.end || w.d || w.date || ''), v, text: isNum(v) ? okuFmt(v) : '—' };
        });
        if (rows.some((r) => isNum(r.v))) body.appendChild(divBars(rows.reverse()));
      }
      if (fo.evidence) body.appendChild(h('p', { class: 'note' }, rich(fo.evidence)));
      body.appendChild(h('p', { class: 'note', text: '財務省「対外・対内証券売買契約等（週次）」。売り越しが偏った週のあとも日経は弱くなく、売り越しを売る理由とする根拠は過去データにありません。' }));
    }
  };
  const seg = h('div', { class: 'seg', role: 'tablist' }, tabs.map(([k, l]) => h('button', {
    class: 'seg__btn', type: 'button', role: 'tab', 'aria-selected': String(S.instFlowTab === k), text: l,
    onclick: (e) => {
      S.instFlowTab = k;
      seg.querySelectorAll('.seg__btn').forEach((b) => b.setAttribute('aria-selected', String(b === e.currentTarget)));
      draw();
    },
  })));
  draw();
  return card('投資主体別の資金フロー', [seg, body], {
    meta: pl && pl.asof ? `${md(pl.asof)}週まで` : (fo && fo.asof ? `${md(fo.asof)}週まで` : ''),
  });
}

function instStyleCard(ins, mf) {
  const val = ins.valuation;
  const sz = mf.size;
  if (!val && (!sz || !arr(sz.rows).length)) return null;
  const kids = [];
  if (val) {
    const hs = arr(val.horizons);
    kids.push(h('div', { class: 'col__title', text: '株高の中身（予想EPS vs PER 分解）' }));
    kids.push(h('div', { class: 'kpis', style: 'margin-top:0;margin-bottom:8px' }, [
      kpi('日経PER', fmt(val.per, 2) + '倍', isNum(val.per_pos) ? `蓄積内 ${val.per_pos}%位置` : ''),
      kpi('予想EPS', fmt(val.eps, 1) + '円', `${val.n_days}日分`),
    ]));
    if (hs.length) {
      kids.push(h('div', { class: 'inst-tblwrap' }, h('table', { class: 'table table--narrow' }, [
        h('thead', {}, h('tr', {}, [h('th', { text: '期間' }), h('th', { text: '日経' }), h('th', { text: 'EPS(業績)' }), h('th', { text: 'PER(倍率)' }), h('th', { text: '主因' })])),
        h('tbody', {}, hs.map((r) => h('tr', {}, [
          h('td', { class: 'l num', text: `${r.days}営業日` }),
          h('td', { class: 'num ' + tone(r.nk_pct), text: pct(r.nk_pct, 1) }),
          h('td', { class: 'num ' + tone(r.eps_pct), text: pct(r.eps_pct, 1) }),
          h('td', { class: 'num ' + tone(r.per_pct), text: pct(r.per_pct, 1) }),
          h('td', { text: r.driver === 'eps' ? '業績' : '倍率' }),
        ]))),
      ])));
    }
    if (arr(val.spark_eps).length > 3 || arr(val.spark_per).length > 3) {
      kids.push(h('div', { class: 'inst-mini' }, [
        h('div', { class: 'inst-mini__item' }, [
          h('div', { class: 'inst-mini__head' }, ['予想EPS推移', h('b', { class: 'num', text: fmt(val.eps, 0) })]),
          spark(val.spark_eps, 130, 32),
        ]),
        h('div', { class: 'inst-mini__item' }, [
          h('div', { class: 'inst-mini__head' }, ['PER推移', h('b', { class: 'num', text: fmt(val.per, 2) })]),
          spark(val.spark_per, 130, 32),
        ]),
      ]));
    }
  }
  if (sz && arr(sz.rows).length) {
    kids.push(h('div', { class: 'col__title', style: val ? 'margin-top:16px' : '', text: 'お金が入っている「器」（TOPIX対比pt）' }));
    if (sz.text) kids.push(h('p', { class: 'note', style: 'margin:0 0 8px' }, rich(sz.text)));
    kids.push(h('div', { class: 'inst-tblwrap' }, h('table', { class: 'table table--narrow' }, [
      h('thead', {}, h('tr', {}, [h('th', { text: '区分' }), h('th', { text: '5日差' }), h('th', { text: '20日差' }), h('th', { text: '60日差' }), h('th', { text: '60日比' })])),
      h('tbody', {}, arr(sz.rows).map((r) => h('tr', {}, [
        h('td', { class: 'l', text: r.label.replace(/（.+）/, '') }),
        h('td', { class: 'num ' + tone(r.rel5), text: isNum(r.rel5) ? sgn(r.rel5, 1) : '—' }),
        h('td', { class: 'num ' + tone(r.rel20), text: isNum(r.rel20) ? sgn(r.rel20, 1) : '—' }),
        h('td', { class: 'num ' + tone(r.rel60), text: isNum(r.rel60) ? sgn(r.rel60, 1) : '—' }),
        h('td', {}, h('span', { class: 'spark-cell' }, spark(arr(r.spark), 54, 18))),
      ]))),
    ])));
  }
  return card('株高の中身と「お金の器」', kids, {
    meta: val ? `${md(val.asof)}まで` : (sz ? `${md(sz.asof)}まで` : ''),
    foot: '日経平均の指数ベースPERから予想EPSを逆算。器（スタイル・規模）はTOPIXに対する超過リターン（ポイント）で、プラスほど資金が寄っている側。',
  });
}

function quadChart(rows) {
  const list = arr(rows).filter((r) => isNum(r.score) && isNum(r.mom));
  if (list.length < 4) return null;
  const W = 360, H = 278, L = 28, R = 14, T = 20, B = 34;
  const x = (v) => L + (Math.max(0, Math.min(100, v)) / 100) * (W - L - R);
  const y = (v) => T + (1 - Math.max(0, Math.min(100, v)) / 100) * (H - T - B);
  const mx = x(50), my = y(50);
  const n = list.length;
  const kids = [
    // 4象限の薄い背景
    sv('rect', { x: mx, y: T, width: W - R - mx, height: my - T, fill: 'var(--up)', opacity: 0.06 }),
    sv('rect', { x: L, y: T, width: mx - L, height: my - T, fill: 'var(--warn)', opacity: 0.07 }),
    sv('rect', { x: L, y: my, width: mx - L, height: H - B - my, fill: 'var(--down)', opacity: 0.06 }),
    sv('rect', { x: mx, y: my, width: W - R - mx, height: H - B - my, fill: 'var(--muted)', opacity: 0.04 }),
    // 枠・中央線
    sv('rect', { x: L, y: T, width: W - L - R, height: H - T - B, fill: 'none', stroke: 'var(--line)', 'stroke-width': 1 }),
    sv('line', { x1: mx, x2: mx, y1: T, y2: H - B, stroke: 'var(--muted)', 'stroke-dasharray': '3 3', 'stroke-width': 0.9 }),
    sv('line', { x1: L, x2: W - R, y1: my, y2: my, stroke: 'var(--muted)', 'stroke-dasharray': '3 3', 'stroke-width': 0.9 }),
    // 象限ラベル（枠の外に配置して点・ラベルとの重なりを防ぐ）
    sv('text', { x: W - R - 2, y: T - 6, 'text-anchor': 'end', class: 'quad__lbl', style: 'fill:var(--up)', text: '先行（主力）' }),
    sv('text', { x: L + 2, y: T - 6, 'text-anchor': 'start', class: 'quad__lbl', style: 'fill:var(--warn)', text: '改善（反発注意）' }),
    sv('text', { x: L + 2, y: H - B + 13, 'text-anchor': 'start', class: 'quad__lbl', style: 'fill:var(--down)', text: '出遅れ（弱い）' }),
    sv('text', { x: W - R - 2, y: H - B + 13, 'text-anchor': 'end', class: 'quad__lbl', text: '一服（押し目待ち）' }),
    // 軸ラベル
    sv('text', { x: (L + W - R) / 2, y: H - 6, 'text-anchor': 'middle', text: '← 弱い　中期の強さ（0〜100）　強い →' }),
    sv('text', { x: 10, y: (T + H - B) / 2, 'text-anchor': 'middle', transform: `rotate(-90 10 ${(T + H - B) / 2})`, text: '短期の勢い（10日）' }),
  ];
  const colorOf = (q) => (q === 'lead' ? 'var(--up)' : q === 'lag' ? 'var(--down)' : q === 'turn' ? 'var(--warn)' : 'var(--muted)');
  const important = new Set();
  list.slice(0, 5).forEach((r) => important.add(r.g));
  list.slice(-5).forEach((r) => important.add(r.g));
  list.filter((r) => (r.rank20 && Math.abs(r.rank20 - r.rank) >= 8) || /半導体|電線|AI/.test(r.g)).slice(0, 4).forEach((r) => important.add(r.g));

  // 10日の軌跡（注目業種のみ）
  list.forEach((r) => {
    if (!important.has(r.g)) return;
    const tr = arr(r.trail).filter((p) => Array.isArray(p) && isNum(p[0]) && isNum(p[1]));
    if (tr.length < 2) return;
    const d = tr.map((p, i) => `${i ? 'L' : 'M'}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join('');
    kids.push(sv('path', { d, fill: 'none', stroke: colorOf(r.quad), 'stroke-width': 1.4, opacity: 0.45, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }));
  });
  // 点
  const placed = [];
  list.forEach((r) => {
    const cx = x(r.score), cy = y(r.mom), imp = important.has(r.g);
    kids.push(sv('circle', { cx, cy, r: imp ? 4.6 : 3, fill: colorOf(r.quad), opacity: imp ? 0.95 : 0.55, stroke: 'var(--surface)', 'stroke-width': imp ? 1.2 : 0.6 },
      [sv('title', { text: `${r.rank}位 ${r.g}（${r.quad_label}・強さ${r.score}・勢い${r.mom}）` })]));
  });
  // ラベル（文字幅と左右の向きを考慮して重なり回避）
  const estW = (t) => [...t].reduce((s, ch) => s + (ch.charCodeAt(0) < 128 ? 6.2 : 9.8), 0);
  const hitBox = (x0, x1, ly) => placed.some(([a0, a1, py]) => x0 < a1 + 4 && x1 > a0 - 4 && Math.abs(py - ly) < 11);
  list.filter((r) => important.has(r.g)).slice(0, 12).forEach((r) => {
    const label = trunc(r.g, 8);
    const w = estW(label);
    const cx = x(r.score), cy = y(r.mom);
    const prefRight = r.score > 68;
    const dirs = prefRight ? [true, false] : [false, true];
    const dyList = [0, 12, -12, 24, -24, 36];
    let best = null;
    for (const dy of dyList) {
      for (const right of dirs) {
        let lx = right ? cx - 6 : cx + 6;
        let x0 = right ? lx - w : lx;
        let x1 = right ? lx : lx + w;
        if (x0 < L + 2) { lx += (L + 2 - x0); x0 = L + 2; x1 = x0 + w; }
        if (x1 > W - R - 2) { lx -= (x1 - (W - R - 2)); x1 = W - R - 2; x0 = x1 - w; }
        const ly = Math.max(T + 13, Math.min(H - B - 6, cy - 4 + dy));
        if (!hitBox(x0, x1, ly)) { best = { lx, ly, x0, x1, right }; break; }
      }
      if (best) break;
    }
    if (!best) {
      const right = prefRight;
      const lx = right ? cx - 6 : cx + 6;
      const ly = Math.max(T + 13, Math.min(H - B - 6, cy - 4));
      best = { lx, ly, x0: right ? lx - w : lx, x1: right ? lx : lx + w, right };
    }
    placed.push([best.x0, best.x1, best.ly]);
    kids.push(sv('text', { x: best.lx, y: best.ly, 'text-anchor': best.right ? 'end' : 'start', class: 'quad__ptlbl', text: label }));
  });
  return h('div', { class: 'quad-wrap' }, sv('svg', { viewBox: `0 0 ${W} ${H}`, class: 'quad', role: 'img', 'aria-label': '41業種の4象限資金シフト地図' }, kids));
}

function instSectorRow(r) {
  const mv = isNum(r.rank20) && r.rank20 !== r.rank ? `${r.rank20}→${r.rank}位` : `${r.rank}位`;
  const retTxt = Array.isArray(r.ret) && (r.ret[0] || r.ret[1]) ? `還元:自${r.ret[0]}/増${r.ret[1]}` : '';
  const revTxt = Array.isArray(r.rev) && (r.rev[0] || r.rev[1]) ? `修正:上${r.rev[0]}/下${r.rev[1]}` : '';
  return h('div', { class: 'sec-row' }, [
    h('div', { class: 'sec-row__l' }, [
      h('div', { class: 'sec-row__name' }, [r.g, badge(r.quad_label || r.quad, QUAD_BADGE[r.quad] || 'plain')]),
      h('div', { class: 'sec-row__sub num' }, [[mv, `5日${pct(r.rs5, 1)}`, isNum(r.flow) ? `代金${fmt(r.flow, 2)}倍` : '', isNum(r.br50) ? `50日線上${r.br50}%` : '', revTxt, retTxt].filter(Boolean).join('・')]),
    ]),
    h('div', { class: 'sec-row__r' }, [
      h('div', { class: 'num ' + tone(r.rs60), style: 'font-weight:800;font-size:14.5px', text: pct(r.rs60, 1) }),
      h('div', { class: 'muted', style: 'font-size:11px', text: '60日市場差' }),
    ]),
  ]);
}

function instMapCard(ins) {
  const sec = ins.sectors;
  if (!sec || !arr(sec.rows).length) return null;
  const byG = new Map(arr(sec.rows).map((r) => [r.g, r]));
  const body = h('div', {});
  const draw = () => {
    body.textContent = '';
    const k = S.instSecTab;
    if (k === 'split') {
      const ov = arr(sec.overweight).map((g) => byG.get(g)).filter(Boolean);
      const un = arr(sec.underweight).map((g) => byG.get(g)).filter(Boolean);
      body.appendChild(h('div', { class: 'inst-split' }, [
        h('div', { class: 'inst-box' }, [
          h('div', { class: 'inst-box__title' }, h('span', { class: 'up', text: '上位（資金流入・主力側）' })),
          ...ov.map(instSectorRow),
        ]),
        h('div', { class: 'inst-box' }, [
          h('div', { class: 'inst-box__title' }, h('span', { class: 'down', text: '下位（資金流出・調整側）' })),
          ...un.map(instSectorRow),
        ]),
      ]));
    } else if (k === 'turn') {
      const tr = arr(sec.bounce_trap).map((g) => byG.get(g)).filter(Boolean);
      body.appendChild(h('p', { class: 'note', style: 'margin:0 0 8px', text: '中期（60〜120日）は弱いのに直近10日だけ反発している業種。過去検証では「改善」帯の20日後は市場を下回っており、短期反発だけで復活と見なさない点検対象です。' }));
      body.appendChild(tr.length ? h('div', {}, tr.map(instSectorRow)) : empty('該当する業種はありません'));
    } else {
      body.appendChild(h('div', { class: 'inst-tblwrap' }, h('table', { class: 'table table--narrow' }, [
        h('thead', {}, h('tr', {}, [h('th', { text: '業種' }), h('th', { text: '帯' }), h('th', { text: '5日差' }), h('th', { text: '60日差' }), h('th', { text: '代金' }), h('th', { text: '50線上' })])),
        h('tbody', {}, arr(sec.rows).map((r) => h('tr', {}, [
          h('td', { class: 'l', text: `${r.rank}. ${r.g}` }),
          h('td', {}, badge(r.quad_label || '', QUAD_BADGE[r.quad] || 'plain')),
          h('td', { class: 'num ' + tone(r.rs5), text: pct(r.rs5, 1) }),
          h('td', { class: 'num ' + tone(r.rs60), text: pct(r.rs60, 1) }),
          h('td', { class: 'num', text: isNum(r.flow) ? fmt(r.flow, 2) : '—' }),
          h('td', { class: 'num', text: isNum(r.br50) ? r.br50 + '%' : '—' }),
        ]))),
      ])));
    }
  };
  const tabs = [['split', '上位 vs 下位'], ['turn', `改善(注意) ${arr(sec.bounce_trap).length}`], ['all', `全${sec.n}業種`]];
  const seg = h('div', { class: 'seg', role: 'tablist' }, tabs.map(([k, l]) => h('button', {
    class: 'seg__btn', type: 'button', role: 'tab', 'aria-selected': String(S.instSecTab === k), text: l,
    onclick: (e) => {
      S.instSecTab = k;
      seg.querySelectorAll('.seg__btn').forEach((b) => b.setAttribute('aria-selected', String(b === e.currentTarget)));
      draw();
    },
  })));
  draw();
  const kids = [quadChart(sec.rows), seg, body];
  const v = sec.verify;
  if (v && v.quad) {
    kids.push(h('div', { class: 'col__title', style: 'margin-top:12px', text: `過去の検証（${md(v.from)}〜${md(v.to)}・次の${v.h || 20}営業日の市場差）` }));
    kids.push(h('div', { class: 'quad-verify' }, [['lead', '先行'], ['fade', '一服'], ['lag', '出遅れ'], ['turn', '改善']].map(([qk, ql]) => {
      const qv = v.quad[qk] || {};
      return h('div', { class: 'quad-verify__cell' }, [h('span', { text: ql }), h('b', { class: 'num ' + tone(qv.avg), text: isNum(qv.avg) ? pct(qv.avg, 1) : '—' })]);
    })));
    if (v.top && v.bottom && isNum(v.beat)) {
      kids.push(h('p', { class: 'note', text: `強さ上位1/5は ${pct(v.top.avg, 1)}（勝率${v.top.pos}%）・下位1/5は ${pct(v.bottom.avg, 1)}（上位が勝った日 ${v.beat}%）。予測ではなく値動きの分布です。` }));
    }
  }
  return card('セクター資金シフト地図（4象限）', kids, {
    meta: `${md(sec.asof)}・${sec.n}業種`,
    more: ['今日の33業種', () => go('analysis', 'sector')],
    foot: '強さは60/120日市場差・200日線・50日線上割合、勢いは10日市場差で機械的に分類。線は直近10営業日の軌跡。注文の条件には使っていません。',
  });
}

function instVehicleRow(x, side) {
  const subs = [];
  if (isNum(x.tv)) subs.push(`代金${fmt(x.tv, 0)}億`);
  if (isNum(x.r5)) subs.push(`5日${pct(x.r5, 1)}`);
  if (isNum(x.r60)) subs.push(`60日${pct(x.r60, 1)}`);
  if (side === 'outflow' && isNum(x.from_hi)) subs.push(`高値比${pct(x.from_hi, 0)}`);
  if (side === 'outflow' && isNum(x.mg_ratio)) subs.push(`信用${fmt(x.mg_ratio, 1)}倍`);
  return h('button', { class: 'row', type: 'button', onclick: () => openStock(x.code, x.name) }, [
    h('div', { class: 'row__name' }, [clean(x.name), h('span', { class: 'row__code', text: `${x.code}・${x.group}` })]),
    h('div', { class: 'row__right' }, [
      h('div', { class: 'row__pct num ' + tone(x.r20), text: `20日 ${pct(x.r20, 1)}` }),
      isNum(x.price) ? h('div', { class: 'row__price num', text: fmt(x.price, 0) + '円' }) : null,
    ]),
    h('div', { class: 'row__why', style: 'flex-direction:column;gap:3px;align-items:flex-start' }, [
      arr(x.tags).length ? h('div', { class: 'tags' }, arr(x.tags).map((t) => h('span', { class: 'tag ' + (/注意|しこり|買残/.test(t) ? 'tag--grp' : /自社株|増配|上方/.test(t) ? 'tag--disc' : 'tag--news'), text: t }))) : null,
      subs.length ? h('div', { class: 'muted num', style: 'font-size:11.5px', text: subs.join('・') }) : null,
    ]),
  ]);
}

function instVehicleCard(ins) {
  const v = ins.vehicles || {};
  const act = ins.actions || {};
  const inf = arr(v.inflow), outf = arr(v.outflow), rets = arr(act.recent_returns);
  if (!inf.length && !outf.length && !rets.length) return null;
  const body = h('div', {});
  const draw = () => {
    body.textContent = '';
    const k = S.instVehTab;
    if (k === 'inflow') {
      body.appendChild(inf.length ? h('div', { class: 'rows' }, inf.map((x) => instVehicleRow(x, 'inflow'))) : empty('該当する銘柄がありません'));
    } else if (k === 'outflow') {
      body.appendChild(outf.length ? h('div', { class: 'rows' }, outf.map((x) => instVehicleRow(x, 'outflow'))) : empty('該当する銘柄がありません'));
    } else {
      const tt = act.totals || {};
      const tg = arr(act.top_groups);
      if (tt.days) {
        body.appendChild(h('p', { class: 'note', style: 'margin:0 0 8px', text: `直近${tt.days}営業日のTDnet開示: 自社株買い ${tt.buyback || 0}件・増配 ${tt.div_up || 0}件・業績上方 ${tt.rev_up || 0}件・下方 ${tt.rev_down || 0}件。` }));
      }
      if (tg.length) {
        body.appendChild(h('div', { class: 'chips', style: 'margin:0 0 10px' }, tg.map((g) => badge(`${g.g} 自${g.buyback}/増${g.div_up}`, 'plain'))));
      }
      body.appendChild(rets.length ? h('div', { class: 'rows' }, rets.map((x) => h('button', {
        class: 'row', type: 'button', onclick: () => openStock(x.code, x.name),
      }, [
        h('div', { class: 'row__name' }, [clean(x.name), h('span', { class: 'row__code', text: `${x.code}${x.group ? '・' + x.group : ''}` })]),
        h('div', { class: 'row__right' }, [badge(x.kind_label, 'disc'), h('div', { class: 'row__price num', text: md(x.date) })]),
        h('div', { class: 'row__why', text: trunc(x.title, 64) }),
      ]))) : empty('直近の自社株買い・増配の開示はありません'));
    }
  };
  const tabs = [['inflow', `流入側 ${inf.length}`], ['outflow', `流出・調整側 ${outf.length}`], ['returns', '株主還元']];
  const seg = h('div', { class: 'seg', role: 'tablist' }, tabs.map(([k, l]) => h('button', {
    class: 'seg__btn', type: 'button', role: 'tab', 'aria-selected': String(S.instVehTab === k), text: l,
    onclick: (e) => {
      S.instVehTab = k;
      seg.querySelectorAll('.seg__btn').forEach((b) => b.setAttribute('aria-selected', String(b === e.currentTarget)));
      draw();
    },
  })));
  draw();
  return card('大口が入りやすい「受け皿銘柄」', [seg, body], {
    meta: `代金${fmt(v.min_tv || 30, 0)}億以上`,
    foot: '機関投資家が売買できる流動性を基準に、強い／弱いセクターの代表銘柄を機械的に並べた観察リストです。売買推奨・注文条件ではありません（買い候補は総覧を参照）。',
  });
}

function instTrapCard(slot, ins) {
  const ai = aiInstOf(slot);
  const items = ai && arr(ai.a.traps).length ? arr(ai.a.traps) : arr(ins.traps);
  if (!items.length) return null;
  return card('思い込み点検（執着ブレーキ）', h('ul', { class: 'bullets' }, items.map((t) => h('li', {}, rich(t)))), {
    cls: 'inst-trap-card',
    meta: ai && arr(ai.a.traps).length ? 'AI点検' : '自動点検',
    foot: '過去の成功体験や短期反発への期待から、地合いと逆のセクター・スタイルに偏っていないかを確かめる点検欄です。',
  });
}

/* ==================== ニュース ==================== */
const NEWS_FILTERS = [['all', 'すべて'], ['market', '市況'], ['kabutan', '株探'], ['official', '公的機関'], ['overseas', '海外']];
function newsItems(slot) {
  const d = sd(slot) || {};
  const out = [];
  const seen = new Set();
  const push = (x, cat) => {
    if (!x || !x.title) return;
    const key = x.title.replace(/\s+/g, '').slice(0, 40);
    if (seen.has(key)) return;
    seen.add(key);
    out.push({ title: x.title, url: x.url, source: x.source || '', t: x.published || '', cat });
  };
  const p = d.press || {};
  arr(p.headlines).forEach((x) => push(x, 'market'));
  arr(d.kabutan && d.kabutan.headlines).forEach((x) => push(x, 'kabutan'));
  arr(p.official).forEach((x) => push(x, 'official'));
  arr(p.overseas).forEach((x) => push(x, 'overseas'));
  return out.sort((a, b) => (b.t || '').localeCompare(a.t || ''));
}
function newsRow(n) {
  return h('a', { class: 'nitem', href: n.url, target: '_blank', rel: 'noopener' }, [
    h('span', { class: 'nitem__time num', text: hm(n.t) || '' }),
    h('span', {}, [h('div', { class: 'nitem__title', text: n.title }), h('div', { class: 'nitem__src', text: n.source.replace(/（見出し）/, '') })]),
  ]);
}
function renderNews() {
  const slot = S.slot;
  const an = (sd(slot) || {}).ai_news || pick('ai_news', slot);
  const hasAi = !!(an && arr(an.topics).length);
  const side = hasAi ? safe('ニュースの要点', () => card('要点', [
    an.headline ? h('h2', { class: 'hero__title', style: 'font-size:18px', text: an.headline }) : null,
    readList(an.topics),
  ], { meta: hm(an.generated_at) ? hm(an.generated_at) + ' 作成' : '', cls: 'nw-side' })) : null;

  const main = safe('見出し', () => {
    const all = newsItems(slot);
    const metaEl = h('span', { class: 'card__meta' });
    const listWrap = h('div', { style: 'margin-top:6px' });
    const moreWrap = h('div', {});
    const searchInput = h('input', {
      type: 'search',
      class: 'nw-search__input',
      placeholder: '銘柄・キーワードで絞り込む',
      value: S.newsQuery || '',
      'aria-label': 'ニュースを絞り込む',
      autocomplete: 'off',
    });
    const filterBtns = [];
    const filters = h('div', { class: 'filters' }, NEWS_FILTERS.map(([k, l]) => {
      const btn = h('button', {
        class: 'filter', type: 'button', 'aria-pressed': String(S.newsFilter === k),
        text: `${l}${k === 'all' ? '' : ' ' + all.filter((n) => n.cat === k).length}`,
        onclick: () => { S.newsFilter = k; S.newsLimit = 40; drawList(); },
      });
      filterBtns.push([k, btn]);
      return btn;
    }));
    const drawList = () => {
      filterBtns.forEach(([k, btn]) => btn.setAttribute('aria-pressed', String(S.newsFilter === k)));
      const q = String(S.newsQuery || '').normalize('NFKC').toLowerCase().trim();
      let list = S.newsFilter === 'all' ? all : all.filter((n) => n.cat === S.newsFilter);
      if (q) list = list.filter((n) => (n.title + ' ' + n.source).normalize('NFKC').toLowerCase().includes(q));
      metaEl.textContent = `${list.length}本`;
      listWrap.textContent = '';
      moreWrap.textContent = '';
      const rows = [];
      let lastDay = '';
      list.slice(0, S.newsLimit).forEach((n) => {
        const day = md(n.t);
        if (day && day !== lastDay) { if (lastDay) rows.push(h('div', { class: 'nitem__day', text: day })); lastDay = day; }
        rows.push(newsRow(n));
      });
      listWrap.appendChild(rows.length ? h('div', {}, rows) : empty(q ? '条件に合う見出しはありません' : '見出しがありません'));
      if (list.length > S.newsLimit) {
        moreWrap.appendChild(h('button', {
          class: 'more', type: 'button',
          text: `もっと見る（あと ${list.length - S.newsLimit}本）`,
          onclick: () => { S.newsLimit += 60; drawList(); },
        }));
      }
    };
    searchInput.addEventListener('input', () => { S.newsQuery = searchInput.value; S.newsLimit = 40; drawList(); });
    drawList();
    return h('section', { class: 'card nw-main' }, [
      h('div', { class: 'card__head' }, [h('h2', { class: 'card__title', text: '見出し' }), metaEl]),
      h('div', { class: 'nw-search' }, searchInput),
      filters,
      listWrap,
      moreWrap,
      h('div', { class: 'card__foot', text: '信頼できる配信元（通信社・全国紙・公共放送・公的機関・市況ベンダー）の見出しだけを集めています。' }),
    ]);
  });
  return [h('div', { class: 'nw' + (side ? ' nw--split' : '') }, [side, main].filter(Boolean))];
}

/* ==================== 銘柄シート・検索 ==================== */
let sheetCode = null;
async function openStock(code, name) {
  if (!code) return;
  if (name) NAME_CACHE.set(String(code), clean(name));
  sheetCode = String(code);
  $('sheet').classList.remove('sheet--tall');
  drawStock();
  showSheet();
  const need = [];
  if (!S.thermo) need.push(fetchJson('data/thermo.json').then((t) => { S.thermo = t; }));
  if (!S.bars) need.push(fetchJson('data/cache/bars.json').then((b) => { S.bars = b; }));
  if (need.length) { await Promise.all(need); if (sheetCode === String(code) && $('sheet').open) drawStock(); }
}
function stockView(code) {
  const info = stockInfo(code);
  const t = (S.thermo && S.thermo.stocks && S.thermo.stocks[code]) || null;
  const kids = [];
  kids.push(h('div', { class: 'sh__head' }, [
    h('div', { style: 'min-width:0' }, [h('h2', { class: 'sh__name', text: info.name || code }),
      h('div', { class: 'sh__sub', text: [code, info.sector, t && arr(t.th).length ? '#' + t.th.join(' #') : ''].filter(Boolean).join('・') })]),
    h('button', { class: 'sh__close', type: 'button', 'aria-label': '閉じる', text: '✕', onclick: closeSheet }),
  ]));
  if (isNum(info.price)) {
    kids.push(h('div', { class: 'sh__price' }, [h('b', { class: 'num', text: fmt(info.price, info.price % 1 ? 1 : 0) + '円' }),
      isNum(info.pct) ? h('span', { class: 'num ' + tone(info.pct), text: pct(info.pct) }) : null]));
  }
  // 既存データ内の日経寄与度・買い候補該当をコンパクトに1行表示（区分までの値）
  const curD = sd(S.slot) || {};
  const metaChips = [];
  const contrib = curD.why && curD.why.contrib;
  if (contrib) {
    const cr = arr(contrib.pos).concat(arr(contrib.neg)).find((r) => r && r.code === code);
    if (cr && isNum(cr.yen)) metaChips.push(badge(`日経寄与 ${sgn(cr.yen, 0)}円`, cr.yen > 0 ? 'up' : cr.yen < 0 ? 'down' : 'plain'));
  }
  const cmp = curD.compare;
  if (cmp) {
    const oshHit = arr(cmp.oshime).find((p) => p && p.code === code);
    const nHit = arr(cmp.n225).find((p) => p && p.code === code);
    if (oshHit) metaChips.push(badge(`押し目候補（${oshHit.term === 'mid' ? '中期' : '短期'}）`, 'plain'));
    if (nHit) metaChips.push(badge(`225の形候補${nHit.pattern_name ? '・' + nHit.pattern_name : ''}`, 'plain'));
  }
  if (metaChips.length) kids.push(h('div', { class: 'chips', style: 'margin-top:8px' }, metaChips));

  const bars = S.bars && S.bars.stocks && S.bars.stocks[code];
  if (bars && bars.length > 5) kids.push(h('div', { class: 'sh__block' }, [h('h3', { text: '約半年の終値' }), lineChart(bars, { dates: S.bars.dates && S.bars.dates.slice(-bars.length), h: 130, label: '株価の推移' })]));
  else if (!S.bars) kids.push(h('p', { class: 'note', text: '図を読み込み中…' }));
  if (t) {
    kids.push(h('div', { class: 'kpis', style: 'margin-top:12px' }, [
      kpi('5日', pct(t.r5, 1), '', tone(t.r5)), kpi('20日', pct(t.r20, 1), '', tone(t.r20)), kpi('60日', pct(t.r60, 1), '', tone(t.r60)),
      kpi('25日線から', pct(t.dev25, 1), '', tone(t.dev25)), kpi('RSI(14)', fmt(t.rsi, 0)), kpi('高値から', pct(t.from_hi, 1), '', tone(t.from_hi))]));
  }
  // この銘柄について、今日の材料・読み
  const notes = [];
  SLOTS.slice().reverse().forEach((s) => {
    const d = sd(s);
    if (!d) return;
    const mv = d.newsflow && d.newsflow.movers && arr(d.newsflow.movers.rows).find((r) => r.code === code);
    const why = moverReason(mv);
    if (why && why.text && !notes.some((n) => n.text === why.text)) notes.push({ tag: why.tag, cls: why.cls, text: why.text, s });
    arr(d.ai_news && d.ai_news.topics).forEach((tp) => { if (arr(tp.codes).includes(code) && !notes.some((n) => n.text === tp.title)) notes.push({ tag: 'ニュースの読み', cls: 'news', text: tp.title, body: tp.body, s }); });
    arr(d.ai_earnings && d.ai_earnings.items).forEach((it) => { if (it.code === code && !notes.some((n) => n.text === it.read)) notes.push({ tag: '決算', cls: 'disc', text: it.read, body: it.wind, s }); });
    arr(d.ai_picks && d.ai_picks.items).forEach((p) => { if (p.code === code && !notes.some((n) => n.text === p.why)) notes.push({ tag: '押し目の候補', cls: 'grp', text: p.why, s }); });
  });
  if (notes.length) {
    kids.push(h('div', { class: 'sh__block' }, [h('h3', { text: '今日の材料と読み' }), ...notes.slice(0, 6).map((n) => h('div', { class: 'read__sec', style: 'padding:8px 0' }, [
      h('div', { class: 'row__why', style: 'margin-bottom:4px' }, [h('span', { class: 'tag tag--' + (n.cls || 'none'), text: n.tag }), h('span', { class: 'muted', text: SLOT_LABEL[n.s] })]),
      h('p', { class: 'read__body', style: 'font-size:14px;line-height:1.65' }, rich(n.text)),
      n.body ? h('p', { class: 'note' }, rich(n.body)) : null]))]));
  }
  kids.push(h('div', { class: 'sh__links' }, [
    h('a', { href: `https://kabutan.jp/stock/?code=${encodeURIComponent(code)}`, target: '_blank', rel: 'noopener', text: '株探で見る' }),
    h('a', { href: `https://finance.yahoo.co.jp/quote/${encodeURIComponent(code)}.T`, target: '_blank', rel: 'noopener', text: 'Yahoo!で見る' }),
  ]));
  return h('div', {}, kids);
}
function drawStock() {
  const body = $('sheetBody');
  body.textContent = '';
  body.appendChild(safe('銘柄シート', () => stockView(sheetCode)));
}
function searchIndex() {
  const m = new Map();
  arr(S.n225 && S.n225.components).forEach((c) => m.set(c.code, { code: c.code, name: c.name, full: c.full_name || '' }));
  Object.entries((S.thermo && S.thermo.stocks) || {}).forEach(([c, t]) => { if (!m.has(c)) m.set(c, { code: c, name: t.n, full: '' }); });
  SLOTS.forEach((s) => Object.values((sd(s) || {}).tables || {}).forEach((t) => arr(t && t.rows).forEach((r) => { if (r.code && !m.has(r.code)) m.set(r.code, { code: r.code, name: clean(r.name), full: r.name }); })));
  return [...m.values()];
}
function openSearch() {
  sheetCode = null;
  const body = $('sheetBody');
  body.textContent = '';
  const input = h('input', { type: 'search', placeholder: '社名かコード（例: トヨタ・7203）', autocomplete: 'off', enterkeyhint: 'search', 'aria-label': '銘柄を探す' });
  const list = h('div', { class: 'rows', style: 'margin-top:8px' });
  const norm = (s) => String(s || '').normalize('NFKC').toLowerCase();
  const draw = () => {
    list.textContent = '';
    const q = norm(input.value.trim());
    const idx = searchIndex();
    const hits = q ? idx.filter((x) => x.code.toLowerCase().startsWith(q) || norm(x.name).includes(q) || norm(x.full).includes(q)).slice(0, 30)
      : arr(((sd(S.slot) || {}).tables || {}).value && sd(S.slot).tables.value.rows).slice(0, 10).map((r) => ({ code: r.code, name: clean(r.name) }));
    if (!hits.length) { list.appendChild(empty(q ? '見つかりませんでした' : '社名かコードを入れてください')); return; }
    if (!q) list.appendChild(h('div', { class: 'col__title', style: 'margin:6px 0 0', text: '売買代金の上位' }));
    hits.forEach((x) => {
      const info = stockInfo(x.code);
      list.appendChild(h('button', { class: 'row', type: 'button', onclick: () => openStock(x.code, x.name) }, [
        h('div', { class: 'row__name' }, [info.name || x.name, h('span', { class: 'row__code', text: x.code })]),
        h('div', { class: 'row__right num ' + tone(info.pct), text: isNum(info.pct) ? pct(info.pct) : '' })]));
    });
  };
  input.addEventListener('input', draw);
  body.appendChild(h('div', {}, [
    h('div', { class: 'sh__head', style: 'margin-bottom:10px' }, [h('h2', { class: 'sh__name', text: '銘柄を探す' }), h('button', { class: 'sh__close', type: 'button', 'aria-label': '閉じる', text: '✕', onclick: closeSheet })]),
    h('div', { class: 'search' }, input), list]));
  draw();
  $('sheet').classList.add('sheet--tall');
  showSheet();
  setTimeout(() => input.focus(), 60);
  if (!S.thermo) fetchJson('data/thermo.json').then((t) => { S.thermo = t; if ($('sheet').open && !sheetCode) draw(); });
}
function showSheet() {
  const sh = $('sheet');
  if (!sh.open) {
    try { sh.showModal(); } catch (e) { sh.setAttribute('open', ''); }
    try { history.pushState({ sheet: 1 }, ''); } catch (e) { /* 非対応環境は無視 */ }
  }
  $('sheetBody').scrollTop = 0;
}
function closeSheet() {
  const sh = $('sheet');
  if (!sh.open) return;
  if (history.state && history.state.sheet) history.back();
  else sh.close();
}

/* ==================== 画面の切り替え ==================== */
const VIEW_TITLE = { overview: '総覧', analysis: '分析', chapter: '分析', institutional: '機関視点', news: 'ニュース' };
function parseHash() {
  const p = (location.hash || '').replace(/^#\/?/, '').split('/');
  if (p[0] === 'analysis' && p[1] && chapterById(p[1])) return { view: 'chapter', chapter: p[1] };
  if (p[0] === 'analysis') return { view: 'analysis' };
  if (p[0] === 'institutional') return { view: 'institutional' };
  if (p[0] === 'news') return { view: 'news' };
  return { view: 'overview' };
}
let navDepth = 0;
function go(view, chapter, replace) {
  const hash = '#/' + view + (chapter ? '/' + chapter : '');
  if (location.hash === hash) { S.jump = null; window.scrollTo({ top: 0 }); return; }
  if (replace) { history.replaceState(null, '', hash); onRoute(); }
  else { navDepth++; location.hash = hash; }
}
function onRoute() {
  const sh = $('sheet');
  if (sh.open) sh.close();
  const r = parseHash();
  S.view = r.view;
  S.chapter = r.chapter || null;
  render();
  // 章から総覧の1枚へ跳ぶとき（storyLink）は、描いたあとでその1枚まで送る
  const jump = S.jump && document.getElementById(S.jump);
  S.jump = null;
  if (jump) jump.scrollIntoView({ block: 'start' });
  else window.scrollTo({ top: 0, behavior: 'instant' });
}
function setSlot(s, pin) {
  if (!entry(s)) return;
  S.slot = s;
  if (pin) S.slotPinned = `${s}|${slotStamp()}`;
  try { sessionStorage.setItem('mk.slot', S.slotPinned || ''); } catch (e) { /* 非対応環境は無視 */ }
  render();
}
const slotStamp = () => { const ls = latestSlot(); return ls ? `${ls}@${(entry(ls) || {}).updated_at || ''}` : ''; };
/* 区分の初期値はいちばん新しい区分。自分で選んだ区分は、次の更新が来るまでだけ覚える */
function defaultSlot() {
  let saved = '';
  try { saved = sessionStorage.getItem('mk.slot') || ''; } catch (e) { /* 非対応環境は無視 */ }
  const [s, stamp] = saved.split('|');
  if (s && entry(s) && stamp === slotStamp()) { S.slotPinned = saved; return s; }
  S.slotPinned = null;
  return latestSlot() || 'taibike';
}

function drawSlotBar() {
  const bar = $('slotBar');
  const c = S.view === 'chapter' ? chapterById(S.chapter) : null;
  bar.hidden = !S.data || (c && c.noSlot);
  bar.textContent = '';
  if (bar.hidden) return;
  SLOTS.forEach((s) => {
    const e = entry(s);
    const hasAi = !!(e && e.data && e.data.ai_commentary && arr(e.data.ai_commentary.sections).length);
    bar.appendChild(h('button', { class: 'slot', type: 'button', role: 'tab', 'aria-selected': String(S.slot === s), disabled: !e, onclick: () => setSlot(s, true) }, [
      h('b', { text: SLOT_LABEL[s] }),
      h('small', {}, [
        e ? hm(e.updated_at) : 'まだ',
        e ? h('span', { class: 'slot__ai' + (hasAi ? ' is-ai' : ''), text: hasAi ? 'AI' : '自動' }) : null,
      ]),
    ]));
  });
}
function drawJumpBar() {
  if (jumpObserver) { jumpObserver.disconnect(); jumpObserver = null; }
  const bar = $('jumpBar');
  if (!bar) return;
  const jumpList = S.view === 'overview' ? OV_JUMPS : S.view === 'institutional' ? INST_JUMPS : null;
  if (!jumpList || !sd(S.slot)) {
    bar.hidden = true;
    bar.textContent = '';
    return;
  }
  const hits = jumpList.filter(([id]) => document.getElementById(id));
  if (hits.length < 2) {
    bar.hidden = true;
    bar.textContent = '';
    return;
  }
  bar.textContent = '';
  const btnMap = new Map();
  hits.forEach(([id, label], idx) => {
    const btn = h('button', {
      class: 'jumper__btn' + (idx === 0 ? ' is-active' : ''),
      type: 'button',
      text: label,
      onclick: () => {
        const target = document.getElementById(id);
        if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      },
    });
    btnMap.set(id, btn);
    bar.appendChild(btn);
  });
  bar.hidden = false;
  if ('IntersectionObserver' in window) {
    jumpObserver = new IntersectionObserver((entries) => {
      const vis = entries.filter((x) => x.isIntersecting).sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
      if (!vis) return;
      btnMap.forEach((b, id) => b.classList.toggle('is-active', id === vis.target.id));
    }, { rootMargin: '-120px 0px -55% 0px', threshold: [0.1, 0.35] });
    hits.forEach(([id]) => {
      const el = document.getElementById(id);
      if (el) jumpObserver.observe(el);
    });
  }
}
function render() {
  const main = $('main');
  const isCh = S.view === 'chapter';
  const curView = isCh ? 'analysis' : S.view;
  $('viewTitle').textContent = VIEW_TITLE[S.view] || '総覧';
  $('backBtn').hidden = true;
  document.querySelectorAll('.tabs__btn, .top__navbtn').forEach((b) => {
    if (b.dataset.view === curView) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  });
  if (!S.data) return;
  const dt = S.data.date ? new Date(S.data.date + 'T00:00:00+09:00') : null;
  $('headDate').textContent = dt ? dt.toLocaleDateString('ja-JP', { month: 'numeric', day: 'numeric', weekday: 'short', timeZone: 'Asia/Tokyo' }) : '';
  drawSlotBar();
  const fn = { overview: renderOverview, analysis: renderAnalysis, chapter: renderChapter, institutional: renderInstitutional, news: renderNews }[S.view] || renderOverview;
  let nodes;
  try { nodes = fn(); } catch (e) {
    ERRS.push({ name: VIEW_TITLE[S.view], msg: String((e && e.message) || e) });
    nodes = [h('div', { class: 'card card--err', text: 'この画面を描けませんでした' })];
  }
  main.textContent = '';
  main.appendChild(h('div', { class: 'view' }, nodes));
  drawJumpBar();
  updateFresh();
  $('footMeta').textContent = 'データ生成: ' + (S.data.generated_at || '—').replace('T', ' ').slice(0, 16);
}
function updateFresh() {
  const e = entry(S.slot);
  const upd = e ? e.updated_at : (S.data && S.data.generated_at);
  const el = $('fresh');
  const oldDay = S.data && S.data.date && S.data.date !== todayIso();
  const label = upd ? (oldDay ? `${md(S.data.date)} ${hm(upd)} 更新` : `${hm(upd)} 更新`) : '—';
  $('freshText').textContent = label + (S.offline ? '・圏外' : '');
  const age = upd ? (Date.now() - new Date(upd).getTime()) / 3600e3 : null;
  el.className = 'fresh' + (isNum(age) ? (age < 12 && !oldDay ? ' is-fresh' : ' is-stale') : '');
}

/* ==================== 取得 ==================== */
let fromCache = false;
async function fetchJson(path) {
  try {
    const res = await fetch(path, { cache: 'no-cache' });
    if (!res.ok) return null;
    if (path === CORE[0]) fromCache = res.headers.get('X-Md-Offline') === '1';
    return await res.json();
  } catch (e) { return null; }
}
const SW_CACHE = 'market-v2';     // sw.js の CACHE と同じ名前
async function cachedJson(path) {
  try {
    if (!('caches' in window)) return null;
    const c = await caches.open(SW_CACHE);
    const res = await c.match(new URL(path, location.href).href.split('?')[0]);
    return res ? await res.json() : null;
  } catch (e) { return null; }
}
const CORE = ['data/latest.json', 'data/weekly.json', 'data/nikkei225.json'];
const coreKey = (l, w) => [l && l.generated_at, w && w.generated_at].join('|');
function applyCore([latest, weekly, n225]) {
  S.loadedKey = coreKey(latest, weekly);
  if (latest) S.data = latest;
  if (weekly) S.weekly = weekly;
  if (n225) S.n225 = n225;
  if (!S.data) S.data = { slots: {} };
  if (!S.slotPinned || S.slotPinned.split('|')[1] !== slotStamp() || !entry(S.slot)) S.slot = defaultSlot();
}
async function prime() {
  const got = await Promise.all(CORE.map(cachedJson));
  if (S.loadedKey || !got[0]) return;
  applyCore(got);
  render();
}
async function load(force) {
  const btn = $('refreshBtn');
  if (force && btn) btn.classList.add('is-busy');
  try {
    const got = await Promise.all(CORE.map(fetchJson));
    const was = S.offline;
    S.offline = !got[0] || fromCache;
    if (!got[0]) {
      if (!S.data) { S.data = { slots: {} }; $('headDate').textContent = 'データを読み込めませんでした'; render(); }
      else if (was !== S.offline) updateFresh();
      return;
    }
    if (!force && coreKey(got[0], got[1]) === S.loadedKey) { if (was !== S.offline) updateFresh(); return; }
    const y = window.scrollY;
    const first = !S.loadedKey;
    applyCore(got);
    S.thermo = null; S.bars = null;          // 銘柄シートの材料は開くときに読み直す
    render();
    if (!first) window.scrollTo({ top: y });
  } finally {
    if (btn) btn.classList.remove('is-busy');
  }
}

/* ==================== 自己点検（?check） ==================== */
async function selfCheck() {
  const rows = [];
  const run = (label, fn) => {
    ERRS.length = 0;
    let fatal = null, chars = 0;
    try { fn(); chars = $('main').textContent.length; } catch (e) { fatal = String((e && e.message) || e); }
    rows.push({ label, chars, errs: ERRS.map((x) => `${x.name}: ${x.msg}`).concat(fatal ? ['画面ごと: ' + fatal] : []) });
  };
  S.thermo = await fetchJson('data/thermo.json');
  S.bars = await fetchJson('data/cache/bars.json');
  const keep = S.slot;
  SLOTS.filter((s) => entry(s)).forEach((s) => {
    S.slot = s;
    [['overview', null], ['analysis', null], ['institutional', null], ['news', null]].forEach(([v]) => run(`${VIEW_TITLE[v]}（${SLOT_LABEL[s]}）`, () => { S.view = v; render(); }));
    CHAPTERS.forEach((c) => run(`章: ${c.name}（${SLOT_LABEL[s]}）`, () => { S.view = 'chapter'; S.chapter = c.id; render(); }));
  });
  S.slot = keep;
  const codes = [...new Set(SLOTS.flatMap((s) => arr(((sd(s) || {}).tables || {}).value && sd(s).tables.value.rows).slice(0, 5).map((r) => r.code))
    .concat(arr((sd('taibike') || {}).ai_picks && sd('taibike').ai_picks.items).map((p) => p.code)))].slice(0, 12);
  codes.forEach((c) => {
    ERRS.length = 0;
    const el = safe('銘柄シート ' + c, () => stockView(c));
    rows.push({ label: `銘柄シート: ${c}`, chars: el.textContent.length, errs: ERRS.map((x) => `${x.name}: ${x.msg}`) });
  });
  const bad = rows.filter((r) => r.errs.length);
  window.__check = { ok: !bad.length, bad, rows };
  S.view = 'overview';
  render();
  const main = $('main');
  main.textContent = '';
  main.appendChild(card('自己点検', [
    h('p', { class: 'check__sum ' + (bad.length ? 'down' : 'up'), text: bad.length ? `描けなかったカードが ${bad.length}面にあります` : 'すべての画面・章・区分・銘柄シートを描けました' }),
    h('table', { class: 'table' }, h('tbody', {}, rows.map((r) => h('tr', {}, [
      h('td', { class: 'l' }, [r.label, ...r.errs.map((e) => h('div', { class: 'down', style: 'font-size:11px', text: e }))]),
      h('td', { class: 'num', text: `${fmt(r.chars)}字` })])))),
  ], { meta: `${rows.length}面` }));
}

/* ==================== 起動 ==================== */
function boot() {
  document.querySelectorAll('.tabs__btn, .top__navbtn').forEach((b) => b.addEventListener('click', () => go(b.dataset.view)));
  $('backBtn').addEventListener('click', () => { if (navDepth > 0) { navDepth--; history.back(); } else go('overview', null, true); });
  $('searchBtn').addEventListener('click', openSearch);
  const rf = $('refreshBtn');
  if (rf) rf.addEventListener('click', () => load(true));
  const sh = $('sheet');
  sh.addEventListener('click', (e) => { if (e.target === sh) closeSheet(); });
  sh.addEventListener('cancel', (e) => { e.preventDefault(); closeSheet(); });
  window.addEventListener('popstate', () => { if (sh.open && !(history.state && history.state.sheet)) sh.close(); });
  window.addEventListener('hashchange', onRoute);
  window.addEventListener('scroll', () => document.querySelector('.top').classList.toggle('is-scrolled', window.scrollY > 4), { passive: true });
  document.addEventListener('keydown', (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const tag = (document.activeElement && document.activeElement.tagName) || '';
    if (/INPUT|TEXTAREA|SELECT/.test(tag) || sh.open) return;
    if (e.key === '/') { e.preventDefault(); openSearch(); }
    else if (e.key === '1') go('overview');
    else if (e.key === '2') go('analysis');
    else if (e.key === '3') go('institutional');
    else if (e.key === '4') go('news');
    else if ((e.key === '[' || e.key === ']') && (S.view === 'analysis' || S.view === 'chapter')) {
      const cur = activeChapterId(S.slot);
      const i = CHAPTERS.findIndex((c) => c.id === cur);
      const next = CHAPTERS[i + (e.key === ']' ? 1 : -1)];
      if (next) go('analysis', next.id, true);
    }
  });
  if (history.state && history.state.sheet) { try { history.replaceState(null, ''); } catch (e) { /* 非対応環境は無視 */ } }
  const r = parseHash();
  S.view = r.view; S.chapter = r.chapter || null;
  render();
  const checking = /[?&]check\b/.test(location.search);
  if (!checking) prime();
  const first = load();
  if (checking) { first.then(selfCheck); return; }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
  setInterval(() => { if (!document.hidden) load(); }, 5 * 60 * 1000);
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => { /* 未対応・ローカル環境は無視 */ });
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
else boot();
})();
