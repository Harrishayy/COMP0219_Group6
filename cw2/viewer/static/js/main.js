// CW2 run viewer: the CW1 bench's look for the Pi's recorded tunnel runs. Two pages:
//   Runs  (key 1) a tile per recording and a table of what changed between them
//   Watch (key 2) one recording: the Pi's video with the tracked ball ringed, the moment's readings, and the
//                 whole run as a tape (tunnel vs camera, ball shift) that you click to jump
// Data comes from serve.py (/api/runs, /api/run/<stamp>, /video/<stamp>.mp4). Routes: #runs, #watch/<stamp>.
import { h, fill, setText, setTone, $ } from './dom.js';

const VW = 666, VH = 494;                 // the Pi records video at half the tracker's 1332 × 990
const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const sg = (v, d = 2) => (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(d);
const fx = (v, d = 2) => (v == null || !isFinite(v) ? '–' : (v < 0 ? '−' : '') + Math.abs(v).toFixed(d));
const clock = (e, tenths = false) => {
  const d = new Date(e * 1000);
  const s = d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  return tenths ? `${s}.${Math.floor((e % 1) * 10)}` : s;
};
const runTitle = (r) => `${r.name || 'Recording'} · ${clock(r.t0).slice(0, 5)}`;
const toneMse = (m) => (m == null ? 'idle' : m < 0.5 ? 'ok' : m < 2 ? 'warn' : 'bad');
const verdict = (r) => !r.score ? ['idle', r.truth_files.length ? 'not in 2–10 m/s' : 'no tunnel data']
  : r.score.mse < 0.5 ? ['ok', 'on target'] : r.score.mse < 2 ? ['warn', 'needs a fit'] : ['bad', 'far off'];
const pill = (tone, word) => h(`span.pill.${tone}`, h('span.dot'), word);
const bs = (a, v, k) => { let lo = 0, hi = a.length - 1; if (!a.length || v <= a[0][k]) return 0; if (v >= a[hi][k]) return hi; while (hi - lo > 1) { const m = (lo + hi) >> 1; if (a[m][k] <= v) lo = m; else hi = m; } return lo; };

let RUNS = [], ROOT = '', cur = null, page = 'runs';
const cache = new Map();

// ------------------------------------------------------------------------------------------ shell
const tabRuns = h('button.tab', { type: 'button', title: 'Runs (key 1)', onclick: () => go('runs') }, 'Runs', h('kbd', '1'));
const watchBadge = h('span.c');
const tabWatch = h('button.tab', { type: 'button', title: 'Watch (key 2)', onclick: () => go('watch') }, 'Watch', watchBadge, h('kbd', '2'));
const tabCompare = h('button.tab', { type: 'button', title: 'Compare (key 3)', onclick: () => go('compare') }, 'Compare', h('kbd', '3'));
const rootLabel = h('span.faint.mono');
const stripWrap = h('div.wrap');
const strip = h('div.overview', { role: 'region', 'aria-label': 'Readings', hidden: true }, stripWrap);
const pages = h('div.wrap', { id: 'pages' });
document.body.append(
  h('header.topbar', h('div.wrap',
    h('div.brand', h('img', { src: 'img/favicon.svg', width: 28, height: 28, alt: '' }), h('b', 'Aircam'), h('span', 'Coursework 2 · camera vs tunnel')),
    h('nav.tabs', { 'aria-label': 'Pages' }, tabRuns, h('span.sep', { 'aria-hidden': 'true' }), tabWatch, tabCompare),
    h('div.topbar-end', rootLabel, h('button.btn.sm', { type: 'button', title: 'Look for new recordings', onclick: () => refresh() }, 'Reload'))),
  strip),
  h('main.main', pages));

function go(p, stamp) {
  const s = stamp || cur || RUNS.find((r) => r.video === 'ready')?.stamp || RUNS[0]?.stamp;
  location.hash = p === 'watch' && s ? `watch/${s}` : p === 'compare' ? 'compare' : 'runs';
}
function route() {
  const m = location.hash.match(/^#watch\/(\d{8}_\d{6})$/);
  if (m && RUNS.some((r) => r.stamp === m[1])) { page = 'watch'; cur = m[1]; } else if (location.hash.startsWith('#watch') && RUNS.length) { go('watch'); return; } else page = location.hash === '#compare' ? 'compare' : 'runs';
  tabRuns.toggleAttribute('aria-current', page === 'runs');
  tabWatch.toggleAttribute('aria-current', page === 'watch');
  tabCompare.toggleAttribute('aria-current', page === 'compare');
  const r = RUNS.find((x) => x.stamp === cur);
  setText(watchBadge, r ? (r.name || r.stamp.slice(9, 13)) : '');
  watchBadge.className = `c ${r ? toneMse(r.score?.mse) : ''}`;
  if (page === 'watch') return renderWatch(cur);
  W.stop(); strip.hidden = true;
  if (page === 'runs') renderRuns(); else renderCompare();
}
window.addEventListener('hashchange', route);
document.addEventListener('keydown', (e) => {
  if (e.target.closest('input, select, textarea') || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === '1') go('runs');
  else if (e.key === '2') go('watch');
  else if (e.key === '3') go('compare');
  else if (page === 'watch') W.key(e);
});

async function refresh() {
  fill(pages, h('p.faint', 'Reading the recordings…'));
  try {
    const j = await (await fetch('/api/runs')).json();
    RUNS = j.runs; ROOT = j.root; cache.clear();
    setText(rootLabel, ROOT);
  } catch (err) {
    fill(pages, h('div.page', h('div.page-head', h('h1', 'No server'), h('p.intro', 'Start it from cw2/: python3 viewer/serve.py, then reload.'))));
    return;
  }
  route();
}

// ------------------------------------------------------------------------------------------ Runs
function renderRuns() {
  if (!RUNS.length) {
    fill(pages, h('div.page', h('div.page-head', h('h1', 'Runs'),
      h('p.intro', `No frames_*.csv under ${ROOT}. Copy a run from the Pi (track_ball.py --record writes ~/track_ball_runs) into it and press Reload.`))));
    return;
  }
  const withVideo = RUNS.filter((r) => r.video === 'ready').length;
  const tiles = RUNS.map(runTile);
  fill(pages, h('div.page.screen',
    h('div.slim-head', h('h1', 'Runs'), h('span.part', `${RUNS.length} recordings in ${ROOT} · ${withVideo} with video · scored as the demo: nearest camera line within 150 ms of each tunnel line in 2–10 m/s`)),
    h('div.runs-grid', tiles.map((t) => t.el))));
  requestAnimationFrame(() => tiles.forEach((t) => t.draw()));
}

function runTile(r) {
  const [tone, word] = verdict(r);
  const cell = (label, value, unit, note, t) => h(`div.readout${t ? '.' + t : ''}`, h('span.label', label), h('div.value', value, h('span.unit', unit)), h('span.note', note || ''));
  const s = r.score;
  const chart = h('div.chart.spark');
  const canvas = h('canvas'); chart.append(canvas);
  const el = h('section.tile', { 'aria-label': runTitle(r) },
    h('header.tile-head',
      h('button.tile-title', { type: 'button', onclick: () => go('watch', r.stamp) }, h('h2', runTitle(r))),
      h('span.spacer'), pill(tone, word)),
    h('div.tile-readouts',
      cell('MSE', s ? fx(s.mse, 2) : '–', 'm²/s²', s ? `${s.n} lines` : '', toneMse(s?.mse)),
      cell('Bias', s ? sg(s.bias) : '–', 'm/s', s ? `σ ${fx(s.sd)}` : ''),
      cell('Scored', fx(r.scored_s, 0), 's', '2–10 m/s'),
      cell('Video', r.vframes ? Math.round(100 * r.vframes / r.frames) : '–', r.vframes ? '%' : '', { ready: 'ready', converting: 'converting…', missing: 'not copied', 'no-ffmpeg': 'needs ffmpeg', none: 'not recorded' }[r.video])),
    h('div.tile-chart', h('div.tile-chart-head', h('span.label', `${fx(r.dur, 0)} s · tunnel and camera`)), chart),
    h('p.tile-note', r.note || ''),
    h('footer.tile-foot', h('button.tile-next', { type: 'button', onclick: () => go('watch', r.stamp) },
      h('span.label', r.video === 'ready' ? 'Watch' : 'Open'), h('span.tile-next-title', r.video === 'ready' ? 'Video, tape and the moment →' : 'Tape and the moment →'))));
  const draw = () => drawTrace(canvas, r.spark_truth, r.spark, r.dur, r.lost_after);
  new ResizeObserver(draw).observe(chart);
  return { el, draw };
}

function renderCompare() {
  fill(pages, h('div.page.screen',
    h('div.slim-head', h('h1', 'Compare'), h('span.part', 'What the Pi measured at rest in each recording, and how each scores. Click a row to watch it.')),
    h('section.tile.fill', h('div.runs-table-wrap', compareTable()))));
}

function compareTable() {
  const rows = RUNS.map((r) => {
    const hd = r.header || {}, s = r.score, l = r.score_lag;
    return h('tr', { onclick: () => go('watch', r.stamp), title: 'Watch this run' },
      h('td', runTitle(r)),
      h('td.num', hd.rest_x ? `${Math.round(hd.rest_x)}, ${Math.round(hd.rest_y)}` : '–'),
      h('td.num', hd.ball_px ? fx(+hd.ball_px, 0) : '–'),
      h('td.num', hd.mm_per_px ? fx(+hd.mm_per_px, 3) : '–'),
      h('td.num', hd.K ? fx(+hd.K, 2) : '–'),
      h('td.num', hd.ARM_MM ? fx(+hd.ARM_MM, 0) : '–'),
      h('td.num', fx(r.fps, 0)),
      h('td.num', r.vframes ? `${Math.round(100 * r.vframes / r.frames)} %` : '–'),
      h('td.num', r.vdas_zero == null ? '–' : fx(r.vdas_zero, 1)),
      h('td.num', s ? fx(s.mse, 2) : '–'),
      h('td.num', s ? `${fx(s.mse_gain, 2)} (×${fx(s.gain, 2)})` : '–'),
      h('td.num', l ? `${fx(l.mse, 2)} at ${sg(l.lag, 2)} s` : '–'));
  });
  return h('table.table.runs-table',
    h('thead', h('tr', ['Recording', 'Rest x, y px', 'Ball px', 'mm / px', 'K', 'Arm mm', 'Tracked /s', 'Video kept', 'VDAS zero Pa', 'MSE', 'MSE, gain only', 'MSE, best lag']
      .map((t, i) => h(i ? 'th.num' : 'th', t)))),
    h('tbody', rows));
}

// ------------------------------------------------------------------------------------------ charts
function sizeCanvas(c) {
  const dpr = Math.min(2, window.devicePixelRatio || 1), w = c.clientWidth, hgt = c.clientHeight;
  if (c.width !== Math.round(w * dpr) || c.height !== Math.round(hgt * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(hgt * dpr); }
  const ctx = c.getContext('2d'); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, w, hgt);
  return [ctx, w, hgt];
}
function line(ctx, pts, X, Y, color, width) {
  if (!pts.length) return;
  ctx.beginPath(); ctx.strokeStyle = color; ctx.lineWidth = width; ctx.lineJoin = 'round';
  pts.forEach((p, i) => (i ? ctx.lineTo(X(p[0]), Y(p[1])) : ctx.moveTo(X(p[0]), Y(p[1]))));
  ctx.stroke();
}
function drawTrace(c, truth, cam, dur, lost) {
  const [ctx, w, hh] = sizeCanvas(c);
  if (!w) return;
  const L = 26, R = 6, T = 6, B = 16, vmax = Math.min(22, Math.max(12, ...cam.map((p) => p[1])));
  const X = (t) => L + Math.max(0, Math.min(dur, t)) / dur * (w - L - R), Y = (v) => T + (1 - Math.min(v, vmax) / vmax) * (hh - T - B);
  ctx.fillStyle = css('--accent-soft'); ctx.fillRect(L, Y(10), w - L - R, Y(2) - Y(10));
  if (lost) { ctx.fillStyle = css('--bad-soft'); ctx.fillRect(X(lost), T, w - R - X(lost), hh - T - B); }
  ctx.font = `11px ${css('--mono')}`; ctx.fillStyle = css('--ink-3'); ctx.textAlign = 'right';
  [0, 10, 20].filter((v) => v <= vmax).forEach((v) => { ctx.fillText(v, L - 4, Y(v) + 4); });
  line(ctx, cam, X, Y, css('--s-preview'), 1.2);
  line(ctx, truth, X, Y, css('--s-truth'), 1.8);
}

// ------------------------------------------------------------------------------------------ Watch
const W = (() => {
  let R = null, gaps = [], lastKey = '', raf = 0, pressed = false, X = () => 0;
  const vid = h('video', { muted: true, playsInline: true, preload: 'auto' });
  const ov = h('canvas'), msg = h('p.vmsg');
  const tapeCanvas = h('canvas'), ph = h('div.ph'), tape = h('div.tape', { title: 'Click or drag to jump' }, tapeCanvas, ph);
  const playBtn = h('button.btn.primary.sm', { type: 'button', onclick: () => toggle() }, 'Play');
  const rate = h('select.select', { 'aria-label': 'Speed', onchange: () => setRate() },
    [['0.25', '¼× real time'], ['0.5', '½×'], ['1', '1× real time'], ['2', '2×'], ['4', '4×']].map(([v, t]) => h('option', { value: v, selected: v === '1' }, t)));
  const bri = h('input', { type: 'range', min: '1', max: '3', step: '0.1', value: '1.6', 'aria-label': 'Brightness', oninput: () => { vid.style.filter = `brightness(${bri.value})`; } });
  vid.style.filter = 'brightness(1.6)';
  const ring = h('input', { type: 'checkbox', checked: true, onchange: () => { lastKey = ''; } });
  const cells = {};
  const cell = (k, label, unit, big) => { const v = h('span'), n = h('span.note'); cells[k] = { el: h(`div.readout${big ? '.big' : ''}`, h('span.label', label), h('div.value', v, h('span.unit', unit)), n), v, n }; return cells[k].el; };
  const moment = h('div.readouts.moment',
    cell('err', 'Camera − tunnel', 'm/s', true), cell('tru', 'Tunnel (VDAS)', 'm/s'), cell('cam', 'Camera as run', 'm/s'),
    cell('unc', 'Pi uncertainty', '± m/s'), cell('sh', 'Ball shift', 'mm'), cell('wd', 'Ball width', 'px'), cell('xy', 'Ball centre', 'px'), cell('clk', 'Pi clock', ''), cell('fr', 'Video frame', ''));
  const bandsBody = h('tbody'), files = h('ul.results-file-list'), barHead = h('h2'), barPill = h('span'), barNote = h('p.note');
  const select = h('select.select', { 'aria-label': 'Recording', onchange: () => go('watch', select.value) });

  vid.addEventListener('loadeddata', () => { setText(msg, ''); setRate(); lastKey = ''; });
  vid.addEventListener('error', () => { if (vid.getAttribute('src')) setText(msg, 'The video did not load. The tape and readings still work.'); });
  vid.addEventListener('play', () => setText(playBtn, 'Pause'));
  vid.addEventListener('pause', () => setText(playBtn, 'Play'));
  const fromX = (e) => { const b = tape.getBoundingClientRect(); seekT((e.clientX - b.left - 34) / (b.width - 44) * R.dur); };
  tape.addEventListener('pointerdown', (e) => { if (!R) return; pressed = true; tape.setPointerCapture(e.pointerId); vid.pause(); fromX(e); });
  tape.addEventListener('pointermove', (e) => { if (pressed && R) fromX(e); });
  tape.addEventListener('pointerup', () => { pressed = false; });
  new ResizeObserver(() => drawTape()).observe(tape);

  const hasVideo = () => R && R.video === 'ready' && R.vmap.length;
  const lerp = (a, b, ka, kb, v) => (b[ka] === a[ka] ? a[kb] : a[kb] + (v - a[ka]) / (b[ka] - a[ka]) * (b[kb] - a[kb]));
  const tOfFrame = (f) => { const m = R.vmap, i = bs(m, f, 0); return lerp(m[i], m[Math.min(i + 1, m.length - 1)], 0, 1, f); };
  const frameOfT = (t) => { const m = R.vmap, i = bs(m, t, 1); return lerp(m[i], m[Math.min(i + 1, m.length - 1)], 1, 0, t); };
  const frameNow = () => Math.max(0, Math.min(R.vframes - 1, Math.floor(vid.currentTime * R.video_fps)));
  let tNoVideo = 0;
  const now = () => (hasVideo() ? tOfFrame(frameNow()) : tNoVideo);
  function seekT(t) {
    t = Math.max(0, Math.min(R.dur, t));
    if (hasVideo()) vid.currentTime = (Math.round(frameOfT(t)) + 0.5) / R.video_fps; else { tNoVideo = t; lastKey = ''; }
  }
  function setRate() { if (hasVideo()) vid.playbackRate = Math.min(16, Math.max(0.0625, +rate.value * (R.vframes / R.dur) / R.video_fps)); }
  function toggle() { if (!hasVideo()) return; if (vid.paused) { setRate(); vid.play().catch(() => {}); } else vid.pause(); }
  function stepF(n) { if (!hasVideo()) return seekT(now() + n / 120); vid.pause(); vid.currentTime = (Math.max(0, Math.min(R.vframes - 1, frameNow() + n)) + 0.5) / R.video_fps; }
  function nextMiss() {
    const t0 = now() + 0.5, end = R.lost_after || R.dur;
    const hit = R.cam.find((c) => { if (c[0] < t0 || c[0] > end) return false; const tr = truAt(c[0]); return tr && tr[1] >= 2 && tr[1] <= 10 && Math.abs(c[1] - tr[1]) > 1.5; });
    if (hit) { vid.pause(); seekT(hit[0]); } else setText(msg, 'No more misses over 1.5 m/s after this point.');
  }
  const camAt = (t) => R.cam[bs(R.cam, t, 0)];
  const truAt = (t) => (R.truth.length ? R.truth[bs(R.truth, t, 0)] : null);

  function drawTape() {
    if (!R) return;
    const [ctx, w, hh] = sizeCanvas(tapeCanvas);
    if (!w) return;
    const L = 34, Rr = 10, T = 8, B = 22, split = Math.round((hh - T - B) * 0.64), dur = R.dur;
    const vmax = Math.min(22, Math.max(12, ...R.cam.map((c) => c[1]))), smax = Math.max(5, ...R.cam.map((c) => c[2]));
    X = (t) => L + Math.max(0, Math.min(dur, t)) / dur * (w - L - Rr);
    const Y = (v) => T + split - Math.min(v, vmax) / vmax * split, S0 = T + split + 16, SH = hh - B - S0, Ys = (v) => S0 + SH - v / smax * SH;
    ctx.fillStyle = css('--accent-soft'); ctx.fillRect(L, Y(10), w - L - Rr, Y(2) - Y(10));
    ctx.strokeStyle = css('--grid'); ctx.lineWidth = 1;
    ctx.font = `11px ${css('--mono')}`; ctx.fillStyle = css('--ink-3'); ctx.textAlign = 'right';
    [0, 5, 10, 15, 20].filter((v) => v <= vmax).forEach((v) => { ctx.beginPath(); ctx.moveTo(L, Y(v) + 0.5); ctx.lineTo(w - Rr, Y(v) + 0.5); ctx.stroke(); ctx.fillText(v, L - 5, Y(v) + 4); });
    ctx.fillText(Math.round(smax), L - 5, Ys(smax) + 8); ctx.fillText('0', L - 5, Ys(0));
    ctx.fillStyle = css('--warn-soft'); gaps.forEach(([a, b]) => ctx.fillRect(X(a), T + split - 5, Math.max(1, X(b) - X(a)), 5));
    if (R.lost_after) { ctx.fillStyle = css('--bad-soft'); ctx.fillRect(X(R.lost_after), T, w - Rr - X(R.lost_after), hh - B - T); ctx.fillStyle = css('--bad'); ctx.fillText('tracking lost', w - Rr - 4, T + 12); }
    const step = Math.max(1, Math.floor(R.cam.length / (w * 1.5))), pc = R.cam.filter((c, i) => i % step === 0);
    line(ctx, pc.map((c) => [c[0], c[1]]), X, Y, css('--s-preview'), 1.2);
    line(ctx, R.truth, X, Y, css('--s-truth'), 2);
    line(ctx, pc.map((c) => [c[0], c[2]]), X, Ys, css('--ink-3'), 1.2);
    ctx.fillStyle = css('--ink-3'); ctx.textAlign = 'left';
    ctx.fillText('m/s', L + 4, T + 10); ctx.fillText('shift, mm', L + 4, S0 + 8);
    const n = w < 600 ? 3 : 8;
    for (let i = 0; i <= n; i++) { const t = dur * i / n; ctx.textAlign = i === 0 ? 'left' : i === n ? 'right' : 'center'; ctx.fillText(clock(R.t0 + t), X(t), hh - 6); }
    lastKey = '';
  }

  function drawOverlay(t) {
    const [ctx, w, hh] = sizeCanvas(ov);
    if (!ring.checked || !w) return;
    const sx = w / VW, sy = hh / VH, r0 = R.cam[0];
    ctx.strokeStyle = css('--surface'); ctx.lineWidth = 1.5;
    const rx = r0[3] / 2 * sx, ry = r0[4] / 2 * sy;
    ctx.beginPath(); ctx.moveTo(rx - 9, ry); ctx.lineTo(rx + 9, ry); ctx.moveTo(rx, ry - 9); ctx.lineTo(rx, ry + 9); ctx.stroke();
    const k = camAt(t);
    if (Math.abs(k[0] - t) > 0.2) return;
    ctx.strokeStyle = R.lost_after && t >= R.lost_after ? css('--bad') : css('--wire-blue'); ctx.lineWidth = 2.5;
    ctx.beginPath(); ctx.arc(k[3] / 2 * sx, k[4] / 2 * sy, Math.max(4, k[5] / 2 * sx), 0, Math.PI * 2); ctx.stroke();
  }

  function tick() {
    raf = requestAnimationFrame(tick);
    if (!R || (hasVideo() && vid.readyState < 1)) return;
    const f = hasVideo() ? frameNow() : -1, t = now();
    const key = `${f}|${t}|${ov.clientWidth}|${ring.checked}`;
    if (key === lastKey) return;
    lastKey = key;
    ph.style.left = `${X(t)}px`;
    if (hasVideo()) drawOverlay(t);
    const k = camAt(t), tr = truAt(t);
    setText(cells.cam.v, fx(k[1])); setText(cells.tru.v, tr ? fx(tr[1]) : '–');
    if (tr) { const d = k[1] - tr[1], a = Math.abs(d); setText(cells.err.v, sg(d)); setTone(cells.err.el, a < 0.5 ? 'ok' : a < 1.5 ? 'warn' : 'bad'); setText(cells.err.n, tr[1] >= 2 && tr[1] <= 10 ? 'in the scored band' : 'outside 2–10 m/s'); }
    else { setText(cells.err.v, '–'); setTone(cells.err.el, null); setText(cells.err.n, 'no tunnel reading'); }
    setText(cells.unc.v, k[6] ? fx(k[6]) : '–');
    setText(cells.sh.v, fx(k[2], 1));
    setText(cells.wd.v, fx(k[5] * 2, 0)); setText(cells.wd.n, `${sg((k[5] / R.cam[0][5] - 1) * 100, 1)} % from rest`);
    setText(cells.xy.v, `${Math.round(k[3])}, ${Math.round(k[4])}`); setText(cells.xy.n, `rest ${Math.round(R.cam[0][3])}, ${Math.round(R.cam[0][4])}`);
    setText(cells.clk.v, clock(R.t0 + t, true)); setText(cells.clk.n, `${fx(t, 1)} s in`);
    const skip = gaps.some(([a, b]) => t >= a && t <= b);
    setText(cells.fr.v, hasVideo() ? `${(f + 1).toLocaleString('en-GB')}` : '–');
    setText(cells.fr.n, hasVideo() ? `of ${R.vframes.toLocaleString('en-GB')}${skip ? ' · video skipping here' : ''}` : 'no video');
    if (R.lost_after && t >= R.lost_after) setText(cells.cam.n, 'tracking lost'); else setText(cells.cam.n, '');
  }

  function strip_(r) {
    const s = r.score, l = r.score_lag;
    const ov_ = (label, value, unit, note, tone) => h(`div.ov${tone ? '.' + tone : ''}`, h('span.label', label), h('span.value', value, h('span.unit', unit)), h('span.note', note || ''));
    fill(stripWrap,
      ov_('MSE', s ? fx(s.mse) : '–', 'm²/s²', 'as logged', toneMse(s?.mse)),
      ov_('Bias', s ? sg(s.bias) : '–', 'm/s'),
      ov_('σ', s ? fx(s.sd) : '–', 'm/s'),
      ov_('Gain only', s ? fx(s.mse_gain) : '–', 'm²/s²', s ? `×${fx(s.gain)}` : ''),
      ov_('Best lag', l ? fx(l.mse) : '–', 'm²/s²', l ? `${sg(l.lag)} s` : ''),
      ov_('Scored', fx(r.scored_s, 0), 's'),
      ov_('Video kept', r.vframes ? Math.round(100 * r.vframes / r.frames) : '–', '%'),
      ov_('VDAS zero', r.vdas_zero == null ? '–' : fx(r.vdas_zero, 1), 'Pa', '', r.vdas_zero != null && Math.abs(r.vdas_zero) > 2 ? 'bad' : null));
    strip.hidden = false;
  }

  function load(r) {
    R = r;
    gaps = [];
    for (let i = 1; i < r.vmap.length; i++) { const df = r.vmap[i][0] - r.vmap[i - 1][0], dt = r.vmap[i][1] - r.vmap[i - 1][1]; if (dt > df / 120 * 1.6 + 0.02) gaps.push([r.vmap[i - 1][1], r.vmap[i][1]]); }
    strip_(r);
    const [tone, word] = verdict(r);
    setText(barHead, runTitle(r)); fill(barPill, pill(tone, word));
    setText(barNote, r.note || '');
    const hd = r.header || {};
    fill(notes, h('dl.kv',
      [['Recorded', `${clock(r.t0)} · ${fx(r.dur, 0)} s`], ['Frames tracked', `${r.frames.toLocaleString('en-GB')} at ${fx(r.fps, 0)} /s${r.lost_frames ? ` · ${r.lost_frames} without a ball` : ''}`],
       ['Video frames', r.vframes ? `${r.vframes.toLocaleString('en-GB')} (${Math.round(100 * r.vframes / r.frames)} %)` : 'none'],
       ['Law', hd.K ? `K ${fx(+hd.K)} · arm ${hd.ARM_MM} mm · β ${hd.BETA ?? '–'}` : '–'],
       ['Rest', hd.rest_x ? `${hd.rest_x}, ${hd.rest_y} px · ball ${hd.ball_px} px · ${hd.mm_per_px} mm/px` : '–'],
       ['Camera', hd.exposure_us ? `${hd.exposure_us} µs · gain ${hd.gain} · ${hd.fps} fps` : '–'],
       ['Tunnel', `${r.truth_files.join(', ') || 'no file'} · VDAS zero ${r.vdas_zero == null ? '–' : fx(r.vdas_zero, 1) + ' Pa'}`],
       ['Fit hints', r.score ? `gain only ×${fx(r.score.gain)} → MSE ${fx(r.score.mse_gain)} · best lag ${sg(r.score_lag.lag)} s → MSE ${fx(r.score_lag.mse)}` : '–'],
       ['Note', r.note || '–']].map(([k, v]) => [h('dt', k), h('dd', v)])));
    fill(select, RUNS.map((x) => h('option', { value: x.stamp, selected: x.stamp === r.stamp }, `${runTitle(x)}${x.video === 'ready' ? '' : ' (no video)'}`)));
    fill(bandsBody, r.score?.bands?.length ? r.score.bands.map((b) => h('tr', h('td', `${b.lo}–${b.hi} m/s`), h('td.num', b.n), h('td.num', sg(b.bias)), h('td.num', h(`span.${b.rms < 0.7 ? 'ok' : b.rms < 1.4 ? 'warn' : 'bad'}`, fx(b.rms)))))
      : h('tr', h('td', { colSpan: 4 }, 'No tunnel lines in 2–10 m/s.')));
    fill(files, r.files.map((f) => h('li', h('span.label', f.path.split('/').pop().split('_')[0]), h('span.path.mono', { title: f.path }, f.path), h('span.faint.mono', `${(f.bytes / 1e6).toFixed(1)} MB`))));
    vid.pause(); tNoVideo = 0;
    const why = { converting: 'Making a playable copy of the video with ffmpeg (a minute or so). Reload when it is done.', missing: 'The video is on the Pi only: copy video_*.avi beside the frames file.', 'no-ffmpeg': 'Install ffmpeg (brew install ffmpeg) to play the Pi’s .avi.', none: 'This recording has no video. The tape and readings still work.' }[r.video];
    if (hasVideo()) { setText(msg, 'Loading the video…'); vid.src = `/video/${r.stamp}.mp4`; } else { vid.removeAttribute('src'); vid.load(); setText(msg, why || ''); }
    drawTape();
    if (!raf) raf = requestAnimationFrame(tick);
  }

  const side = {};
  const sideBtns = h('div.segmented', { role: 'tablist' });
  const sideBody = h('div.side-body');
  const notes = h('div.notes');
  const panels = {
    moment: ['Moment', moment],
    speed: ['By speed', h('table.table.runs-table', h('thead', h('tr', h('th', 'Tunnel'), h('th.num', 'Lines'), h('th.num', 'Bias'), h('th.num', 'RMS'))), bandsBody)],
    files: ['Files', h('div.results-files', files)],
    notes: ['Notes', notes],
  };
  function showSide(k) {
    side.cur = k;
    [...sideBtns.children].forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.k === k)));
    fill(sideBody, panels[k][1]);
  }
  Object.entries(panels).forEach(([k, [label]]) => sideBtns.append(h('button', { type: 'button', dataset: { k }, onclick: () => showSide(k) }, label)));
  showSide('moment');
  side.show = showSide;

  const el = h('div.page.watch',
    h('section.tile.watch-bar', h('header.tile-head', barHead, barPill, h('span.faint.bar-note', barNote), h('span.spacer'), select)),
    h('section.tile.watch-video',
      h('div.vstage', h('div.vbox', vid, ov, msg)),
      h('div.results-controls',
        h('button.btn.sm', { type: 'button', onclick: () => seekT(now() - 1) }, '−1 s'),
        h('button.btn.sm', { type: 'button', onclick: () => stepF(-1) }, '−1 frame'),
        playBtn,
        h('button.btn.sm', { type: 'button', onclick: () => stepF(1) }, '+1 frame'),
        h('button.btn.sm', { type: 'button', onclick: () => seekT(now() + 1) }, '+1 s'),
        h('button.btn.sm', { type: 'button', onclick: () => nextMiss(), title: 'Next moment in 2–10 m/s more than 1.5 m/s off' }, 'Next miss'),
        h('span.spacer'), rate,
        h('label.check', 'Brightness', bri), h('label.check', ring, 'Ring'))),
    h('section.tile.watch-side', h('header.tile-head', sideBtns), sideBody,
      h('p.keys', h('kbd', 'Space'), ' play · ', h('kbd', '←'), h('kbd', '→'), ' frame · ', h('kbd', ','), h('kbd', '.'), ' 1 s · ', h('kbd', 'N'), ' next miss · ', h('kbd', 'M'), h('kbd', 'S'), h('kbd', 'F'), ' panels · ', h('kbd', '1'), h('kbd', '2'), h('kbd', '3'), ' pages')),
    h('section.tile.watch-tape',
      h('div.tile-chart', h('div.legend',
        h('span', h('span.sw', { style: { background: 'var(--s-truth)' } }), 'Tunnel'),
        h('span', h('span.sw', { style: { background: 'var(--s-preview)' } }), 'Camera as run'),
        h('span', h('span.sw', { style: { background: 'var(--ink-3)' } }), 'Ball shift'),
        h('span', h('span.sw.blk', { style: { background: 'var(--accent-soft)' } }), 'Scored 2–10 m/s'),
        h('span', h('span.sw.blk', { style: { background: 'var(--warn-soft)' } }), 'Video skipped'),
        h('span', h('span.sw.blk', { style: { background: 'var(--bad-soft)' } }), 'Tracking lost'),
        h('span.faint', 'click or drag to jump')), tape)));

  return {
    el, load,
    stop() { vid.pause(); },
    key(e) {
      if (!R) return;
      const k = e.key.toLowerCase(), act = { ' ': toggle, arrowleft: () => stepF(-1), arrowright: () => stepF(1), ',': () => seekT(now() - 1), '.': () => seekT(now() + 1), n: nextMiss,
        m: () => side.show('moment'), s: () => side.show('speed'), f: () => side.show('files') }[k];
      if (act) { e.preventDefault(); act(); }
    },
  };
})();

async function renderWatch(stamp) {
  if (!pages.contains(W.el)) fill(pages, W.el);
  let r = cache.get(stamp);
  if (!r) {
    try { r = await (await fetch(`/api/run/${stamp}`)).json(); } catch { return; }
    if (r.video === 'ready') cache.set(stamp, r);
  }
  if (cur === stamp && page === 'watch') W.load(r);
}

refresh();
