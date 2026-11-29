/* CPU Load Keeper dashboard - framework-free, talks to the local service API. */
'use strict';

const S = { token: null, status: null, noticeSeq: null, page: null, pageTimer: null, hoverX: null, providers: null,
            aiCfg: null, runId: null, session: null, showBeats: false };
const $ = (s, el = document) => el.querySelector(s);
const view = $('#view');
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/* ------------------------------------------------------------------ token, theme, api */
(function init() {
  const m = location.hash.match(/token=([^&]+)/);
  if (m) {
    sessionStorage.setItem('clk-token', decodeURIComponent(m[1]));
    const p = (location.hash.match(/[&#]p=(\w+)/) || [])[1] || 'overview';
    history.replaceState(null, '', location.pathname + '#/' + p);
  }
  S.token = sessionStorage.getItem('clk-token');
  applyTheme(localStorage.getItem('clk-theme') || 'auto');
  $('#theme-btn').addEventListener('click', () => {
    const order = ['auto', 'light', 'dark'];
    const next = order[(order.indexOf(localStorage.getItem('clk-theme') || 'auto') + 1) % 3];
    localStorage.setItem('clk-theme', next);
    applyTheme(next);
    if (S.page === 'overview' && S.status) drawChart(S.status);
  });
})();

function applyTheme(t) {
  if (t === 'auto') document.documentElement.removeAttribute('data-theme');
  else document.documentElement.setAttribute('data-theme', t);
  $('#theme-btn').textContent = 'Theme: ' + t[0].toUpperCase() + t.slice(1);
}

async function api(path, method = 'GET', body) {
  const opts = { method, headers: { 'X-Auth-Token': S.token || '' } };
  if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  const r = await fetch(path, opts);
  let data = null;
  try { data = await r.json(); } catch (e) { /* empty */ }
  if (!r.ok) { const e = new Error((data && data.error) || r.statusText); e.status = r.status; throw e; }
  return data;
}

async function act(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg, '', 'info'); await poll(); return r; }
  catch (e) { toast('Could not complete that', e.message, 'error'); }
}

/* ------------------------------------------------------------------ formatting */
const pad = n => String(n).padStart(2, '0');
function fmtTime(iso, withDate) {
  if (!iso) return '—';
  const d = new Date(iso), now = new Date();
  const same = d.toDateString() === now.toDateString();
  const t = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (same && !withDate) return t;
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: d.getFullYear() !== now.getFullYear() ? 'numeric' : undefined }) + ' ' + t;
}
function dur(sec) {
  sec = Math.max(0, Math.round(sec));
  const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  if (m) return `${m}m ${pad(s)}s`;
  return `${s}s`;
}
const ago = iso => iso ? dur((Date.now() - new Date(iso)) / 1000) + ' ago' : '—';
const pct = (v, d = 0) => v == null ? '—' : `${Number(v).toFixed(d)}%`;
const lvl = (c, p) => `${c} core${c === 1 ? '' : 's'} @ ${p}%`;
const modeName = m => ({ collective: 'Collective', per_core: 'Per core', fixed: 'Fixed' }[m] || m);
function md(text) {
  const blocks = esc(text || '').split(/```/);
  return blocks.map((b, i) => {
    if (i % 2) return `<pre>${b.replace(/^\w*\n/, '')}</pre>`;
    return b.split(/\n{2,}/).map(par => {
      const lines = par.split('\n');
      const inline = s => s.replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/^#+\s*(.*)$/, '<b>$1</b>');
      if (lines.every(l => /^\s*([-*]|\d+\.)\s+/.test(l) || !l.trim()))
        return '<ul>' + lines.filter(l => l.trim()).map(l => `<li>${inline(l.replace(/^\s*([-*]|\d+\.)\s+/, ''))}</li>`).join('') + '</ul>';
      return `<p>${lines.map(inline).join('<br>')}</p>`;
    }).join('');
  }).join('');
}
function setHTML(el, html) { if (el && el._h !== html) { el.innerHTML = html; el._h = html; } }
const TONE_ICON = { good: '✓', warning: '!', critical: '✕', neutral: '•', accent: '●' };
const pill = (text, tone = '', icon) => `<span class="pill ${tone}">${icon || TONE_ICON[tone] ? `<span class="i" aria-hidden="true">${icon || TONE_ICON[tone]}</span>` : ''}${esc(text)}</span>`;

/* ------------------------------------------------------------------ toasts & tooltip */
function toast(title, text, level = 'info') {
  const el = document.createElement('div');
  el.className = `toast ${level}`;
  el.innerHTML = `<b>${esc(title)}</b>${text ? `<div class="muted">${esc(text)}</div>` : ''}`;
  $('#toasts').appendChild(el);
  setTimeout(() => el.remove(), level === 'error' ? 9000 : 6000);
}
const tip = $('#tooltip');
function showTip(html, x, y) {
  tip.innerHTML = html; tip.hidden = false;
  const r = tip.getBoundingClientRect();
  tip.style.left = Math.min(window.innerWidth - r.width - 8, x + 14) + 'px';
  tip.style.top = Math.max(8, y - r.height - 10) + 'px';
}
const hideTip = () => { tip.hidden = true; };

/* ------------------------------------------------------------------ polling */
async function poll() {
  if (!S.token) return locked('This window was opened without its access key.');
  try {
    const s = await api('/api/status');
    S.status = s;
    $('#conn').className = 'conn ok';
    $('#conn-text').textContent = `Service running · v${s.version}`;
    $('#brand-sub').textContent = s.dev ? 'Developer mode' : 'Freeze protection';
    const nf = $('#nav-freezes'); nf.hidden = !s.prompt; nf.textContent = '1';
    const na = $('#nav-ai'); const pend = s.ai ? s.ai.pending_changes : 0;
    na.hidden = !(pend || (s.ai && s.ai.running)); na.textContent = s.ai && s.ai.running ? '…' : pend;
    if (S.noticeSeq === null) S.noticeSeq = s.notice_seq;
    else if (s.notice_seq > S.noticeSeq) {
      const ns = await api(`/api/notices?after=${S.noticeSeq}`);
      ns.forEach(n => toast(n.title, n.text, n.level === 'warning' ? 'warning' : 'info'));
      S.noticeSeq = s.notice_seq;
    }
    if (S.page === 'overview') updateOverview(s);
  } catch (e) {
    if (e.status === 401) return locked('The access key is no longer valid (the service was reinstalled).');
    $('#conn').className = 'conn bad';
    $('#conn-text').textContent = 'Service not reachable';
  }
}
function locked(msg) {
  document.body.innerHTML = `<div class="locked"><div class="card"><img src="icon.svg" width="48" alt=""><h1 style="margin:12px 0 8px">CPU Load Keeper</h1>
    <p class="muted">${esc(msg)}</p><p>Open the dashboard from the tray icon, the Start menu / app menu, or run <code>cpuloadkeeper dashboard</code>.</p></div></div>`;
}

/* ------------------------------------------------------------------ router */
const PAGES = { overview: renderOverview, ladder: renderLadder, powerups: renderPowerups, ai: renderAI, activity: renderActivity, settings: renderSettings };
function route() {
  const p = (location.hash.match(/^#\/(\w+)/) || [])[1];
  const page = PAGES[p] ? p : 'overview';
  S.page = page;
  clearInterval(S.pageTimer); S.pageTimer = null; hideTip();
  document.querySelectorAll('.rail a').forEach(a => a.classList.toggle('active', a.dataset.page === page));
  view.scrollTop = 0;
  PAGES[page]();
}
window.addEventListener('hashchange', route);
document.addEventListener('click', e => { const g = e.target.closest('[data-go]'); if (g) location.hash = g.dataset.go; });

/* ================================================================== OVERVIEW */
function renderOverview() {
  view.innerHTML = `
  <div class="page-head"><div><h1>Overview</h1><div class="sub">Live protection status of this computer</div></div></div>
  <div id="ov-banner"></div>
  <section class="card hero">
    <div>
      <div class="eyebrow">Currently keeping</div>
      <div class="big" id="ov-level">—</div>
      <div class="meta" id="ov-pills"></div>
      <div class="help" id="ov-explain" style="margin-top:10px;max-width:720px"></div>
    </div>
    <div class="btns">
      <button class="primary" id="b-freeze">I just had a freeze</button>
      <div style="display:flex;gap:8px"><button id="b-up" style="flex:1">Raise load</button><button id="b-down" style="flex:1">Lower load</button></div>
      <button id="b-pause">Pause for 30 minutes</button>
    </div>
  </section>
  <div class="grid tiles section" id="ov-tiles"></div>
  <div class="grid cols-2 section">
    <section class="card"><div class="card-head"><h2 id="ch-title">CPU over the last 10 minutes</h2><div class="right legend" id="ch-legend"></div></div>
      <div class="chart" id="ov-chart"></div><div class="help" id="ch-help" style="margin-top:8px"></div></section>
    <section class="card"><div class="card-head"><h2>Loaded CPUs</h2><div class="right legend">
      <span><i class="sw box s1"></i>Other programs</span><span><i class="sw box s2"></i>Keeper</span><span><i class="sw dash"></i>Target</span></div></div>
      <div class="wbars" id="ov-workers"></div><div class="help" id="ov-wh" style="margin-top:12px"></div></section>
  </div>
  <div class="grid cols-2 section">
    <section class="card"><div class="card-head"><h2>Programs using the CPU</h2><div class="right help" id="ov-top-h"></div></div><div id="ov-top"></div></section>
    <section class="card" id="ov-ai"></section>
  </div>`;
  $('#b-freeze').onclick = () => {
    if (confirm('Record a freeze at the current level and raise the load one step?\n\nUse this when the laptop froze but recovered by itself. Forced power-offs are detected automatically at the next start.'))
      act(() => api('/api/freeze', 'POST', {}), 'Freeze recorded');
  };
  $('#b-up').onclick = () => act(() => api('/api/escalate', 'POST', {}));
  $('#b-down').onclick = () => act(() => api('/api/stepdown', 'POST', {}));
  $('#b-pause').onclick = () => act(() => S.status && S.status.paused_until ? api('/api/resume', 'POST', {}) : api('/api/pause', 'POST', { minutes: 30 }));
  const ch = $('#ov-chart');
  ch.addEventListener('mousemove', e => { S.hoverX = e.clientX - ch.getBoundingClientRect().left; drawHover(e); });
  ch.addEventListener('mouseleave', () => { S.hoverX = null; hideTip(); const g = $('#hover', ch); if (g) g.innerHTML = ''; });
  window.onresize = () => S.page === 'overview' && S.status && drawChart(S.status);
  if (S.status) updateOverview(S.status);
}

function updateOverview(s) {
  const [cores, p] = s.level;
  $('#ov-level').textContent = s.level_name;
  const state = s.paused_until ? pill(`Paused until ${fmtTime(s.paused_until)}`, 'warning')
    : s.yielding > 0.5 ? pill(`Yielding ${Math.round(s.yielding * 100)}% to other programs`, 'accent', '●')
    : pill('Protecting', 'good');
  const prev = s.previous_powerup || {};
  setHTML($('#ov-pills'), [pill(`${modeName(s.mode)} mode`, 'accent', '◆'), state,
    pill(`Previous power-up: ${prev.label || '—'}`, prev.tone === 'critical' ? 'critical' : prev.tone === 'good' ? 'good' : prev.tone === 'warning' ? 'warning' : '')].join(''));
  const need = (cores * p / s.logical_cpus).toFixed(1);
  setHTML($('#ov-explain'), s.mode === 'collective'
    ? `Collective mode: the computer as a whole must keep at least <b>${cores} × ${p}%</b> of one CPU busy (${need}% of all ${s.logical_cpus} logical CPUs). Load from other programs counts; the keeper only fills the gap and runs at idle priority, so other programs always come first.`
    : s.mode === 'per_core' ? `Per-core mode: each loaded CPU is topped up to <b>${p}%</b>. The keeper runs at idle priority, so other programs always come first.`
    : `Fixed mode: the keeper always adds <b>${p}%</b> on ${cores} CPU${cores > 1 ? 's' : ''}, at idle priority.`);
  $('#b-pause').textContent = s.paused_until ? 'Resume now' : 'Pause for 30 minutes';
  $('#b-up').disabled = !s.next_level;

  const keeper = s.workers.length ? s.workers.reduce((a, w) => a + (w.duty || 0), 0) / s.workers.length : 0;
  const tiles = [
    ['CPU now', pct(s.cpu_total), `all ${s.logical_cpus} logical CPUs`],
    ['Keeper load per CPU', pct(keeper), s.yielding > 0.05 ? `yielding ${Math.round(s.yielding * 100)}% to other load` : `on ${s.workers.length} loaded CPU${s.workers.length === 1 ? '' : 's'}`],
    ['Running for', dur((Date.now() - new Date(s.session_start)) / 1000), `powered up ${fmtTime(s.boot)}`],
    ['Last report', s.last_report ? ago(s.last_report) : 'pending', `every ${s.report_interval_minutes} min · next ${fmtTime(s.next_report)}`],
    ['Stalls this session', String(s.stalls), s.stalls ? `longest ${s.longest_stall}s` : 'no unresponsive periods'],
    ['Freezes recorded', String(s.total_freezes), s.next_level_name ? `next step: ${s.next_level_name}` : 'top of the ladder'],
  ];
  setHTML($('#ov-tiles'), tiles.map(([l, v, h]) => `<div class="tile"><div class="label">${esc(l)}</div><div class="value">${esc(v)}</div><div class="hint">${esc(h)}</div></div>`).join(''));

  // freeze confirmation banner
  const pr = s.prompt;
  setHTML($('#ov-banner'), pr ? `<div class="banner warning"><div class="icon" aria-hidden="true">⚠</div><div class="body">
      <h3>The previous power-up did not end normally — ${esc(pr.label)}</h3>
      <div class="muted" style="margin-top:4px">Started ${esc(fmtTime(pr.prev_start, true))}, last alive ${esc(fmtTime(pr.last_alive, true))}, load was ${esc(lvl(...pr.level))}.
      ${pr.to ? `The load was raised to <b>${esc(lvl(...pr.to))}</b>.` : 'The load was not changed.'}</div>
      <div class="help" style="margin-top:4px">${esc(pr.details)}</div>
      <div class="btns"><button class="primary" id="pr-yes">Yes, it froze</button><button id="pr-no">No, it wasn't a freeze${pr.to ? ' (undo)' : ''}</button></div></div></div>` : '');
  if (pr) {
    $('#pr-yes').onclick = () => act(() => api('/api/prompt', 'POST', { was_freeze: true }), 'Thanks - kept as a freeze');
    $('#pr-no').onclick = () => act(() => api('/api/prompt', 'POST', { was_freeze: false }), 'Undone');
  }

  // workers
  setHTML($('#ov-workers'), s.workers.map(w => {
    const duty = w.duty || 0, usage = w.usage;
    const other = usage == null ? 0 : Math.max(0, usage - duty);
    const k = Math.min(duty, 100 - other);
    return `<div class="wbar" data-tip="${esc(`${w.cpu == null ? 'Unpinned worker' : 'CPU ' + w.cpu}|${usage == null ? '' : usage}|${other.toFixed(0)}|${duty.toFixed(0)}`)}">
      <div class="name">${w.cpu == null ? 'Worker' : 'CPU ' + w.cpu}</div>
      <div class="track">${other > 0.5 ? `<div class="seg s1" style="left:0;width:${other}%"></div>` : ''}
        ${k > 0.3 ? `<div class="seg s2 ${other > 0.5 ? '' : 'only'}" style="left:${other}%;width:${k}%"></div>` : ''}
        <div class="tmark" style="left:calc(${p}% - 1px)"></div></div>
      <div class="num">${usage == null ? pct(duty) + ' keeper' : pct(usage) + ' busy'}</div></div>`;
  }).join('') || '<div class="empty">No load workers (paused).</div>');
  document.querySelectorAll('#ov-workers .wbar').forEach(el => {
    el.onmousemove = e => { const [n, u, o, d] = el.dataset.tip.split('|');
      showTip(`<div class="tt-head">${esc(n)}</div>${u ? `<div class="tt-row">Busy<b>${u}%</b></div>` : ''}
        <div class="tt-row"><i class="sw box s1" style="display:inline-block;width:10px;height:10px;border-radius:3px;background:var(--series-1)"></i>Other programs<b>${o}%</b></div>
        <div class="tt-row"><i style="display:inline-block;width:10px;height:10px;border-radius:3px;background:var(--series-2)"></i>Keeper<b>${d}%</b></div>
        <div class="tt-row">Target<b>${p}%</b></div>`, e.clientX, e.clientY); };
    el.onmouseleave = hideTip;
  });
  setHTML($('#ov-wh'), s.mode === 'collective' ? 'In collective mode the keeper only fills what other programs leave missing, so its share drops to zero while you work.' : '');

  // top processes
  setHTML($('#ov-top-h'), s.last_report ? `from the report at ${fmtTime(s.last_report)}` : `collected with each report`);
  setHTML($('#ov-top'), (s.top_processes || []).length ? `<table><thead><tr><th>Program</th><th class="num">CPU (of one core)</th></tr></thead><tbody>${
    s.top_processes.map(t => `<tr><td>${esc(t.name)} <span class="muted">#${t.pid}</span></td><td class="num">${pct(t.cpu, 1)}</td></tr>`).join('')}</tbody></table>`
    : `<div class="empty">The busiest programs are listed after the first report (every ${s.report_interval_minutes} min).</div>`);

  // AI mini card
  const a = s.ai || {};
  setHTML($('#ov-ai'), `<div class="card-head"><h2>AI assistant</h2><div class="right">${a.running ? '<span class="spin"></span> analyzing' : a.enabled && a.configured ? pill(`${a.provider} · ${a.model}`, 'accent', '✦') : pill('Not set up', '')}</div></div>
    ${!a.configured || !a.enabled ? `<p class="muted">Connect Claude, ChatGPT, Gemini or another AI model. It reads the reports, finds out why the laptop freezes, tunes the settings and can propose code changes for you to approve.</p><button class="primary" data-go="#/ai">Set up the AI assistant</button>`
    : `${a.last_run ? `<div class="help">Last analysis ${esc(ago(a.last_run.finished || a.last_run.started))} · ${esc(a.last_run.status)}</div><div class="md" style="margin-top:6px;max-height:150px;overflow:auto">${md((a.last_run.summary || a.last_run.error || '').slice(0, 900))}</div>` : '<p class="muted">No analysis yet.</p>'}
       <div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap"><button class="primary" data-go="#/ai">${a.pending_changes ? `Review ${a.pending_changes} proposed change${a.pending_changes > 1 ? 's' : ''}` : 'Open the AI assistant'}</button></div>`}`);

  drawChart(s);
}

/* ------------------------------------------------------------------ chart */
function chartSeries(s) {
  const [cores, p] = s.level, n = s.logical_cpus;
  const coll = s.mode === 'collective';
  const rows = (s.samples || []).map(x => ({
    t: x.t * 1000,
    m: coll ? x.total : (x.loaded ?? x.total),
    k: coll ? x.own : Math.min(100, x.own * n / cores),
  }));
  return { rows, coll, target: coll ? cores * p / n : p,
           mName: coll ? 'Whole computer' : 'Loaded CPUs (avg)', kName: 'Keeper', tName: coll ? 'Required' : 'Target' };
}
function niceMax(v) { const steps = [5, 10, 20, 25, 40, 50, 60, 80, 100]; return steps.find(x => x >= v) || 100; }

function drawChart(s) {
  const el = $('#ov-chart'); if (!el) return;
  const { rows, target, mName, kName, tName, coll } = chartSeries(s);
  $('#ch-title').textContent = coll ? 'Whole-computer CPU, last 10 minutes' : 'Loaded CPUs, last 10 minutes';
  setHTML($('#ch-legend'), `<span><i class="sw s1"></i>${mName}</span><span><i class="sw s2"></i>${kName}</span><span><i class="sw dash"></i>${tName}</span>`);
  setHTML($('#ch-help'), coll ? `${tName} = ${s.level[0]} × ${s.level[1]}% of one CPU spread over ${s.logical_cpus} logical CPUs = ${target.toFixed(1)}% of the whole computer.` : '');
  const W = Math.max(320, el.clientWidth), H = 230, m = { l: 40, r: 110, t: 12, b: 26 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  if (rows.length < 2) { el.innerHTML = `<div class="empty" style="height:${H}px">Collecting samples…</div>`; return; }
  const t1 = rows[rows.length - 1].t, t0 = t1 - 600000;
  const ymax = niceMax(Math.max(target * 1.3, ...rows.map(r => Math.max(r.m || 0, r.k || 0))) * 1.08);
  const X = t => m.l + (t - t0) / (t1 - t0) * iw, Y = v => m.t + ih - (v / ymax) * ih;
  const path = key => rows.filter(r => r.t >= t0 && r[key] != null).map((r, i) => `${i ? 'L' : 'M'}${X(r.t).toFixed(1)},${Y(r[key]).toFixed(1)}`).join('');
  const ticks = [0, .25, .5, .75, 1].map(f => f * ymax);
  const mins = [10, 8, 6, 4, 2, 0];
  const last = rows[rows.length - 1];
  let y1 = Y(last.m || 0), y2 = Y(last.k || 0);
  if (Math.abs(y1 - y2) < 14) { if (y1 <= y2) y2 = y1 + 14; else y1 = y2 + 14; }
  const area = path('m') + `L${X(t1).toFixed(1)},${Y(0)}L${X(rows.find(r => r.t >= t0).t).toFixed(1)},${Y(0)}Z`;
  el._rows = rows; el._geo = { X, Y, t0, t1, m, iw, ih, H }; el._names = { mName, kName, tName, target };
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(mName)} and keeper CPU over the last 10 minutes">
    ${ticks.map(v => `<line class="gridline" x1="${m.l}" x2="${m.l + iw}" y1="${Y(v)}" y2="${Y(v)}"/><text class="tick" x="${m.l - 8}" y="${Y(v) + 4}" text-anchor="end">${Math.round(v)}%</text>`).join('')}
    <line class="axis" x1="${m.l}" x2="${m.l + iw}" y1="${Y(0)}" y2="${Y(0)}"/>
    ${mins.map(mm => `<text class="tick" x="${X(t1 - mm * 60000)}" y="${H - 6}" text-anchor="middle">${mm ? '−' + mm + ' min' : 'now'}</text>`).join('')}
    <path class="area1" d="${area}"/>
    <line class="target" x1="${m.l}" x2="${m.l + iw}" y1="${Y(target)}" y2="${Y(target)}"/>
    <path class="line s1" d="${path('m')}"/><path class="line s2" d="${path('k')}"/>
    <text class="dlabel" x="${m.l + iw + 8}" y="${y1 + 4}">${esc(mName.split(' ')[0])} ${pct(last.m)}</text>
    <text class="dlabel" x="${m.l + iw + 8}" y="${y2 + 4}">Keeper ${pct(last.k)}</text>
    <text class="tick halo" x="${m.l + iw - 4}" y="${Y(target) - 7}" text-anchor="end">${tName} ${target.toFixed(1)}%</text>
    <g id="hover"></g></svg>`;
  if (S.hoverX != null) drawHover({ clientX: el.getBoundingClientRect().left + S.hoverX, clientY: el.getBoundingClientRect().top + 60, synthetic: true });
}

function drawHover(e) {
  const el = $('#ov-chart'); const rows = el && el._rows; if (!rows) return;
  const { X, Y, t0, t1, m, iw, H } = el._geo, nm = el._names;
  const x = e.clientX - el.getBoundingClientRect().left;
  if (x < m.l || x > m.l + iw) { hideTip(); $('#hover', el).innerHTML = ''; return; }
  const t = t0 + (x - m.l) / iw * (t1 - t0);
  let best = rows[0];
  for (const r of rows) if (Math.abs(r.t - t) < Math.abs(best.t - t)) best = r;
  const bx = X(best.t);
  $('#hover', el).innerHTML = `<line class="cross" x1="${bx}" x2="${bx}" y1="${m.t}" y2="${H - m.b}"/>
    <circle class="dot1" cx="${bx}" cy="${Y(best.m || 0)}" r="5"/><circle class="dot2" cx="${bx}" cy="${Y(best.k || 0)}" r="5"/>`;
  if (!e.synthetic) {
    const d = new Date(best.t);
    showTip(`<div class="tt-head">${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}</div>
      <div class="tt-row"><i style="display:inline-block;width:10px;height:3px;background:var(--series-1)"></i>${esc(nm.mName)}<b>${pct(best.m, 1)}</b></div>
      <div class="tt-row"><i style="display:inline-block;width:10px;height:3px;background:var(--series-2)"></i>${esc(nm.kName)}<b>${pct(best.k, 1)}</b></div>
      <div class="tt-row">${esc(nm.tName)}<b>${pct(nm.target, 1)}</b></div>`, e.clientX, e.clientY);
  }
}

/* ================================================================== LADDER */
const ST = { stable: ['✓', 'Stable'], froze: ['✕', 'Froze'], testing: ['◐', 'Testing'], untested: ['·', 'Untested'] };
async function renderLadder() {
  view.innerHTML = `<div class="page-head"><div><h1>Load ladder</h1><div class="sub">Every load the keeper can use, and how each one went. After a freeze the keeper climbs to the next untried step.</div></div></div>
    <section class="card"><div class="card-head"><h2>Levels</h2><div class="right legend">
      ${Object.entries(ST).map(([k, [i, l]]) => `<span class="pill ${k === 'stable' ? 'good' : k === 'froze' ? 'critical' : k === 'testing' ? 'accent' : ''}"><span class="i">${i}</span>${l}</span>`).join('')}
      <span class="pill" style="outline:2px solid var(--accent)">Current</span></div></div><div id="ladder" class="ladder"></div>
      <div class="help" style="margin-top:10px">Click a level to switch to it. Rows add one more CPU; columns raise the percent per CPU.</div></section>
    <section class="card"><div class="card-head"><h2>Loads tried</h2></div><div class="scroll" id="ladder-table"></div></section>`;
  let levels;
  try { levels = await api('/api/levels'); } catch (e) { return toast('Could not load levels', e.message, 'error'); }
  const allCores = [...new Set(levels.map(l => l.cores))].sort((a, b) => a - b);
  const usedMax = Math.max(1, ...levels.filter(l => l.sessions || l.runtime_hours || l.current).map(l => l.cores));
  const cores = S.ladderAll ? allCores : allCores.filter(c => c <= usedMax + 1);
  if (cores.length < allCores.length || S.ladderAll) {
    const more = document.createElement('button');
    more.className = 'small'; more.style.marginTop = '10px';
    more.textContent = S.ladderAll ? 'Show fewer rows' : `Show all ${allCores.length} core rows`;
    more.onclick = () => { S.ladderAll = !S.ladderAll; renderLadder(); };
    $('#ladder').after(more);
  }
  const pcts = [...new Set(levels.map(l => l.percent))].sort((a, b) => a - b);
  const by = Object.fromEntries(levels.map(l => [`${l.cores}x${l.percent}`, l]));
  const g = $('#ladder');
  g.style.gridTemplateColumns = `max-content repeat(${pcts.length}, minmax(74px, 1fr))`;
  let html = '<div></div>' + pcts.map(p => `<div class="hdr">${p}%</div>`).join('');
  for (const c of cores) {
    html += `<div class="rowh">${c} core${c > 1 ? 's' : ''}</div>`;
    for (const p of pcts) {
      const l = by[`${c}x${p}`];
      if (!l) { html += '<div></div>'; continue; }
      const [icon, label] = ST[l.status];
      html += `<button class="cell ${l.status} ${l.current ? 'current' : ''}" data-c="${c}" data-p="${p}" aria-label="${esc(l.name)}: ${label}${l.current ? ', current' : ''}">
        <span class="st"><span aria-hidden="true">${icon}</span>${l.current ? 'Current' : label}${l.freezes > 1 ? ` ×${l.freezes}` : ''}</span>
        <span class="rt">${l.runtime_hours > 0 ? dur(l.runtime_hours * 3600) : ''}</span></button>`;
    }
  }
  g.innerHTML = html;
  g.querySelectorAll('.cell').forEach(b => {
    const l = by[`${b.dataset.c}x${b.dataset.p}`];
    b.onmousemove = e => showTip(`<div class="tt-head">${esc(l.name)}</div><div class="tt-row">Status<b>${ST[l.status][1]}</b></div>
      <div class="tt-row">Runtime<b>${dur(l.runtime_hours * 3600)}</b></div><div class="tt-row">Times used<b>${l.sessions}</b></div>
      <div class="tt-row">Freezes<b>${l.freezes}</b></div><div class="tt-row">Stalls<b>${l.stalls}</b></div>`, e.clientX, e.clientY);
    b.onmouseleave = hideTip;
    b.onclick = () => { if (!l.current && confirm(`Switch the load to ${l.name}?`)) act(() => api('/api/level', 'POST', { cores: l.cores, percent: l.percent }), `Now keeping ${l.name}`).then(renderLadder); };
  });
  const tried = levels.filter(l => l.sessions || l.runtime_hours || l.current);
  $('#ladder-table').innerHTML = `<table><thead><tr><th>Level</th><th>Status</th><th class="num">Runtime</th><th class="num">Times used</th><th class="num">Freezes</th><th class="num">Stalls</th><th class="num">Dismissed</th><th>First used</th><th>Last freeze</th></tr></thead><tbody>
    ${tried.map(l => `<tr><td><b>${esc(l.name)}</b>${l.current ? ' ' + pill('current', 'accent', '●') : ''}</td><td>${pill(ST[l.status][1], l.status === 'stable' ? 'good' : l.status === 'froze' ? 'critical' : l.status === 'testing' ? 'accent' : '', ST[l.status][0])}</td>
      <td class="num">${dur(l.runtime_hours * 3600)}</td><td class="num">${l.sessions}</td><td class="num">${l.freezes}</td><td class="num">${l.stalls}</td><td class="num">${l.dismissed_freezes}</td>
      <td>${esc(fmtTime(l.first_used, true))}</td><td>${esc(fmtTime(l.last_freeze, true))}</td></tr>`).join('')}</tbody></table>`;
}

/* ================================================================== POWER-UPS */
async function renderPowerups() {
  view.innerHTML = `<div class="page-head"><div><h1>Power-ups</h1><div class="sub">Every time this computer was switched on, and how it ended</div></div>
    <div class="actions"><button id="dl-report">Download full report</button></div></div>
    <div class="grid tiles" id="pu-tiles"></div>
    <div class="split section"><section class="card"><div class="scroll" id="pu-list"><div class="empty"><span class="spin"></span></div></div></section>
    <section class="card" id="pu-detail"><div class="empty">Select a power-up to see its details.</div></section></div>`;
  $('#dl-report').onclick = downloadReport;
  let list;
  try { list = await api('/api/history'); } catch (e) { return toast('Could not load history', e.message, 'error'); }
  const freezes = list.filter(s => s.ended_in_freeze).length;
  const longest = Math.max(0, ...list.map(s => s.duration_s));
  $('#pu-tiles').innerHTML = [['Power-ups recorded', list.length, ''], ['Ended in a freeze', freezes, list.length > 1 ? `${Math.round(freezes / Math.max(1, list.length - 1) * 100)}% of finished power-ups` : ''],
    ['Longest run', dur(longest), ''], ['Stalls', list.reduce((a, s) => a + s.stalls, 0), 'unresponsive periods, all power-ups']]
    .map(([l, v, h]) => `<div class="tile"><div class="label">${l}</div><div class="value">${esc(v)}</div><div class="hint">${esc(h)}</div></div>`).join('');
  $('#pu-list').innerHTML = list.length ? `<table><thead><tr><th>Started</th><th>Ran for</th><th>How it ended</th><th>Load</th><th class="num">Reports</th><th class="num">Stalls</th></tr></thead><tbody>
    ${list.map(s => `<tr class="click" data-sid="${esc(s.sid)}"><td>${esc(fmtTime(s.start, true))}</td><td>${dur(s.duration_s)}</td>
      <td>${s.current ? pill('Running now', 'accent', '●') : pill(s.label + (s.freeze_dismissed ? ' (dismissed)' : ''), s.tone === 'neutral' ? '' : s.tone)}</td>
      <td>${esc(s.levels_used.join(', '))}</td><td class="num">${s.heartbeats}</td><td class="num">${s.stalls}</td></tr>`).join('')}</tbody></table>` : '<div class="empty">No power-ups recorded yet.</div>';
  const pick = tr => { document.querySelectorAll('#pu-list tr.sel').forEach(x => x.classList.remove('sel')); tr.classList.add('sel'); showSession(list.find(s => s.sid === tr.dataset.sid)); };
  document.querySelectorAll('#pu-list tr.click').forEach(tr => tr.onclick = () => pick(tr));
  const first = $('#pu-list tr.click'); if (first) pick(first);
}

async function showSession(s) {
  S.session = s;
  const box = $('#pu-detail');
  box.innerHTML = `<div class="card-head"><h2>${esc(fmtTime(s.start, true))}</h2><div class="right">${s.current ? pill('Running now', 'accent', '●') : pill(s.label, s.tone === 'neutral' ? '' : s.tone)}</div></div>
    <dl class="kv"><dt>Powered up</dt><dd>${esc(fmtTime(s.boot, true))}</dd><dt>Last alive</dt><dd>${esc(fmtTime(s.last_alive, true))}</dd>
    <dt>Ran for</dt><dd>${dur(s.duration_s)}</dd><dt>End marker</dt><dd>${esc(s.end_reason || 'none (did not shut down normally)')}</dd>
    <dt>Load</dt><dd>${esc(s.levels_used.join(' → '))}</dd><dt>Reports</dt><dd>${s.heartbeats}${s.avg_cpu != null ? ` · average CPU ${s.avg_cpu}%` : ''}</dd>
    <dt>Stalls</dt><dd>${s.stalls}${s.stalls ? ` · longest ${s.longest_stall}s` : ''}</dd><dt>System</dt><dd>${esc(s.platform || '—')} · v${esc(s.version || '?')}</dd></dl>
    ${s.details ? `<div class="banner ${s.ended_in_freeze ? 'critical' : 'info'}" style="margin:14px 0 0"><div class="body"><b>Evidence</b><div class="muted">${esc(s.details)}</div></div></div>` : ''}
    <div class="card-head" style="margin:18px 0 8px"><h3>Timeline</h3><label class="right help"><input type="checkbox" id="show-beats" ${S.showBeats ? 'checked' : ''}> show reports</label></div>
    <div class="scroll" style="max-height:420px" id="pu-tl"><div class="empty"><span class="spin"></span></div></div>`;
  $('#show-beats').onchange = e => { S.showBeats = e.target.checked; showSession(s); };
  try {
    const evs = (await api(`/api/session/${encodeURIComponent(s.sid)}`)).filter(e => S.showBeats || e.type !== 'heartbeat');
    $('#pu-tl').innerHTML = evs.length ? `<ul class="timeline">${evs.map(e => `<li class="ev-${esc(e.type.split('_')[0])}"><span class="t">${esc(fmtTime(e.t))}</span><span><span class="ty">${esc(e.type.replace(/_/g, ' '))}</span> <span class="muted">${esc(evText(e))}</span></span></li>`).join('')}</ul>` : '<div class="empty">No events.</div>';
  } catch (e) { $('#pu-tl').innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}

function evText(e) {
  const skip = new Set(['t', 'type', 'sid']);
  if (e.type === 'heartbeat') return `${lvl(e.cores, e.percent)} · CPU ${e.cpu_total}% · keeper ${e.keeper_duty}% · battery ${e.battery ?? '—'}${e.ac ? ' (AC)' : ''}`;
  if (e.type === 'level_change') return `${lvl(e.from_cores, e.from_percent)} → ${lvl(e.to_cores, e.to_percent)} · ${e.reason}`;
  if (e.type === 'freeze') return `${e.source} · ${e.cls}${e.to_cores ? ` · raised to ${lvl(e.to_cores, e.to_percent)}` : ''}`;
  return Object.entries(e).filter(([k]) => !skip.has(k)).map(([k, v]) => `${k}=${typeof v === 'object' ? JSON.stringify(v) : v}`).join(' · ').slice(0, 400);
}

async function downloadReport() {
  try {
    const r = await api('/api/report');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([r.text], { type: 'text/plain' }));
    a.download = `cpu-load-keeper-report-${new Date().toISOString().slice(0, 10)}.txt`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  } catch (e) { toast('Could not create the report', e.message, 'error'); }
}

/* ================================================================== AI */
async function renderAI() {
  view.innerHTML = `<div class="page-head"><div><h1>AI assistant</h1><div class="sub">Connect an AI model of your choice. It reads the reports, diagnoses the freezes, tunes the settings and proposes code changes.</div></div>
    <div class="actions"><label class="toggle" style="border:0;padding:0;align-items:center"><span class="switch"><input type="checkbox" id="ai-enabled"><span></span></span><b>Enabled</b></label></div></div>
    <div class="split"><div>
      <section class="card" id="ai-ask"></section>
      <section class="card" id="ai-run" hidden></section>
      <section class="card" id="ai-changes"></section>
      <section class="card" id="ai-history"></section>
    </div><div>
      <section class="card" id="ai-provider"></section>
      <section class="card" id="ai-perms"></section>
      <section class="card" id="ai-followups"></section>
    </div></div>`;
  try {
    [S.providers, S.aiCfg] = await Promise.all([S.providers || api('/api/ai/providers'), api('/api/ai/config')]);
  } catch (e) { return toast('Could not load AI settings', e.message, 'error'); }
  $('#ai-enabled').checked = !!S.aiCfg.enabled;
  $('#ai-enabled').onchange = e => saveAI({ enabled: e.target.checked }, e.target.checked ? 'AI assistant enabled' : 'AI assistant disabled');
  renderProvider(); renderPerms(); renderAsk(); renderChanges(); renderRuns(); renderFollowups();
  const running = S.status && S.status.ai && S.status.ai.running_id;
  if (running) watchRun(running);
}

async function saveAI(changes, msg) {
  try { S.aiCfg = await api('/api/ai/config', 'PUT', changes); if (msg) toast(msg); renderAsk(); return true; }
  catch (e) { toast('Could not save', e.message, 'error'); return false; }
}

function renderProvider() {
  const c = S.aiCfg, prov = S.providers.find(p => p.id === c.provider) || S.providers[0];
  const groups = { cloud: 'Cloud AI services', local: 'Running on this computer', custom: 'Custom' };
  const box = $('#ai-provider');
  box.innerHTML = `<div class="card-head"><h2>Provider</h2><div class="right">${c.configured ? pill('Connected', 'good') : pill('Not set up', 'warning')}</div></div>
    <div style="display:grid;gap:14px">
    <label class="field"><span>AI service</span><select id="p-prov">${Object.entries(groups).map(([g, gl]) => `<optgroup label="${gl}">${S.providers.filter(p => p.group === g).map(p => `<option value="${p.id}" ${p.id === prov.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</optgroup>`).join('')}</select></label>
    <label class="field" id="p-key-f"><span>API key</span><input type="password" id="p-key" autocomplete="off" placeholder="${c.has_key ? esc(c.key_hint) + ' (saved - type to replace)' : 'Paste your API key'}">
      <span class="help" id="p-key-help"></span></label>
    <label class="field" id="p-url-f"><span>Endpoint URL</span><input type="text" id="p-url" value="${esc(c.base_url)}"><span class="help" id="p-url-help"></span></label>
    <label class="field"><span>Model</span><div style="display:flex;gap:8px"><input type="text" id="p-model" list="p-models" value="${esc(c.model)}" placeholder="choose or type a model"><button id="p-fetch" style="white-space:nowrap">Fetch models</button></div>
      <datalist id="p-models"></datalist><span class="help" id="p-model-help"></span></label>
    <label class="field" id="p-effort-f"><span>Thinking effort</span><select id="p-effort">${['low', 'medium', 'high', 'xhigh', 'max'].map(e => `<option ${e === c.effort ? 'selected' : ''}>${e}</option>`).join('')}</select>
      <span class="help">Higher effort = more thorough analysis, more tokens.</span></label>
    <div style="display:flex;gap:8px"><button class="primary" id="p-save">Save</button><button id="p-test">Test connection</button></div>
    <div class="help">Uses your own API key and is billed by your provider. Chat subscriptions (ChatGPT Plus, Claude Pro, Gemini Advanced) do not include API access; create an API key on the provider's site. The key is stored encrypted on this computer and never shown again.</div></div>`;
  const sync = () => {
    const p = S.providers.find(x => x.id === $('#p-prov').value);
    $('#p-key-f').style.display = p.key_required || p.group !== 'local' ? '' : 'none';
    $('#p-key-help').innerHTML = p.key_url ? `Get a key: <a href="${esc(p.key_url)}" target="_blank" rel="noopener">${esc(p.key_url.replace(/^https:\/\//, ''))}</a>${p.key_required ? '' : ' (optional)'}` : (p.key_required ? '' : 'Optional for this provider.');
    $('#p-url').placeholder = p.base_url_hint || p.base_url || '';
    $('#p-url-help').textContent = p.base_url_required ? 'Required for this provider.' : `Leave empty to use ${p.base_url || 'the default endpoint'}.`;
    $('#p-effort-f').style.display = p.kind === 'anthropic' ? '' : 'none';
    $('#p-models').innerHTML = (p.models || []).map(m => `<option value="${esc(m)}">`).join('');
    $('#p-model-help').textContent = p.model_hint ? `Use ${p.model_hint}.` : p.models && p.models.length ? `Suggested: ${p.models[0]}. Or press "Fetch models" for the full list.` : 'Press "Fetch models" to load the models your key can use.';
  };
  $('#p-prov').onchange = () => {
    const p = S.providers.find(x => x.id === $('#p-prov').value);
    $('#p-model').value = p.default_model || '';
    $('#p-url').value = '';
    sync();
  };
  sync();
  const form = () => {
    const d = { provider: $('#p-prov').value, model: $('#p-model').value.trim(), base_url: $('#p-url').value.trim(), effort: $('#p-effort').value };
    const k = $('#p-key').value.trim();
    if (k) d.api_key = k;
    return d;
  };
  $('#p-fetch').onclick = async () => {
    const b = $('#p-fetch'); b.disabled = true; b.innerHTML = '<span class="spin"></span>';
    try {
      const r = await api('/api/ai/models', 'POST', form());
      $('#p-models').innerHTML = r.models.map(m => `<option value="${esc(m)}">`).join('');
      $('#p-model-help').textContent = `${r.models.length} models available - start typing to pick one.`;
      if (!$('#p-model').value && r.models.length) $('#p-model').value = r.models[0];
      toast('Connected', `${r.models.length} models found`);
    } catch (e) { toast('Could not connect', e.message, 'error'); }
    b.disabled = false; b.textContent = 'Fetch models';
  };
  $('#p-test').onclick = $('#p-fetch').onclick;
  $('#p-save').onclick = async () => {
    const d = form();
    if (await saveAI(d, 'AI provider saved')) { $('#p-key').value = ''; renderProvider(); }
  };
}

function renderPerms() {
  const c = S.aiCfg;
  const T = (k, title, help) => `<div class="toggle"><div class="txt"><b>${title}</b><div class="help">${help}</div></div><span class="switch"><input type="checkbox" data-k="${k}" ${c[k] ? 'checked' : ''}><span></span></span></div>`;
  $('#ai-perms').innerHTML = `<div class="card-head"><h2>What the AI may do</h2></div>
    ${T('auto_analyze_on_freeze', 'Analyze automatically after a freeze', 'Starts an analysis a few minutes after a freeze is detected.')}
    ${T('allow_settings_changes', 'Change settings and load level', 'Thresholds, ladder steps, mode. Always kept within safe limits.')}
    ${T('allow_code_changes', 'Propose code changes', 'Every change is compiled and tested on a copy first.')}
    ${T('require_approval', 'Ask me before applying code changes', 'Recommended. When off, changes that pass the tests are applied automatically (rolled back automatically if the service fails to start).')}
    <div class="form-grid" style="margin-top:12px"><label class="field"><span>Max steps per analysis</span><input type="number" min="5" max="100" data-n="max_steps" value="${c.max_steps}"></label>
    <label class="field"><span>Max automatic analyses per day</span><input type="number" min="1" max="50" data-n="max_runs_per_day" value="${c.max_runs_per_day}"></label></div>`;
  $('#ai-perms').querySelectorAll('input[data-k]').forEach(i => i.onchange = () => saveAI({ [i.dataset.k]: i.checked }, 'Saved'));
  $('#ai-perms').querySelectorAll('input[data-n]').forEach(i => i.onchange = () => saveAI({ [i.dataset.n]: +i.value }, 'Saved'));
}

function renderAsk() {
  const c = S.aiCfg, ready = c.enabled && c.configured;
  const sugg = ['Why does my laptop freeze? Analyze all reports.', 'Can the load be lowered safely?', 'Check the effect of the last change.', 'Review the last week and tune the settings.'];
  $('#ai-ask').innerHTML = `<div class="card-head"><h2>Ask the AI</h2><div class="right">${ready ? pill(`${c.provider} · ${c.model}`, 'accent', '✦') : ''}</div></div>
    ${ready ? '' : `<div class="banner info" style="margin-bottom:12px"><div class="body">${!c.configured ? 'Choose a provider, model and API key on the right, then save.' : 'Turn on <b>Enabled</b> (top right) to use the assistant.'}</div></div>`}
    <textarea id="ask-text" placeholder="What should the AI look at? Leave empty for a general analysis."></textarea>
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin:8px 0 12px">${sugg.map(s => `<button class="small ghost" data-s="${esc(s)}" style="border:1px solid var(--border)">${esc(s)}</button>`).join('')}</div>
    <button class="primary" id="ask-go" ${ready ? '' : 'disabled'}>Analyze now</button>`;
  $('#ai-ask').querySelectorAll('[data-s]').forEach(b => b.onclick = () => { $('#ask-text').value = b.dataset.s; });
  $('#ask-go').onclick = async () => {
    try { const r = await api('/api/ai/run', 'POST', { prompt: $('#ask-text').value }); watchRun(r.id); }
    catch (e) { toast('Could not start', e.message, 'error'); }
  };
}

function watchRun(id) {
  S.runId = id;
  const box = $('#ai-run'); box.hidden = false;
  const draw = async () => {
    if (S.page !== 'ai' || S.runId !== id) return;
    let r;
    try { r = await api(`/api/ai/runs/${id}`); } catch (e) { return; }
    const running = r.status === 'running';
    box.innerHTML = `<div class="card-head"><h2>${running ? '<span class="spin"></span> Analyzing…' : 'Analysis'}</h2>
      <div class="right">${pill(r.status, r.status === 'done' ? 'good' : r.status === 'failed' ? 'critical' : 'accent')}<span class="help">${esc(r.model || '')} · ${(r.tokens.input + r.tokens.output).toLocaleString()} tokens</span>
      ${running ? `<button class="small" id="run-cancel">Stop</button>` : `<button class="small ghost" id="run-close">Close</button>`}</div></div>
      ${r.error ? `<div class="banner critical"><div class="body">${esc(r.error)}</div></div>` : ''}
      ${!running && r.summary ? `<div class="md" style="margin-bottom:12px">${md(r.summary)}</div>` : ''}
      <details ${running ? 'open' : ''}><summary class="help">${r.steps.length} steps</summary><div class="steps" style="margin-top:10px">${r.steps.slice(1).map(st => st.role === 'tool'
        ? `<div class="step"><div class="who">Tool · ${esc(st.tool)}${st.error ? ' · error' : ''}</div><details><summary>${esc(JSON.stringify(st.args).slice(0, 160))}</summary><pre>${esc(st.result)}</pre></details></div>`
        : `<div class="step assistant"><div class="who">AI</div><div class="md">${md(st.text)}</div></div>`).join('')}</div></details>`;
    const cb = $('#run-cancel'); if (cb) cb.onclick = () => api(`/api/ai/runs/${id}/cancel`, 'POST', {});
    const cl = $('#run-close'); if (cl) cl.onclick = () => { S.runId = null; box.hidden = true; };
    if (running) setTimeout(draw, 2000); else { renderChanges(); renderRuns(); renderFollowups(); }
  };
  draw();
}

function diffHTML(d) {
  return `<div class="diff">${esc(d).split('\n').map(l => `<div class="${l.startsWith('+++') || l.startsWith('---') ? 'file' : l.startsWith('@@') ? 'hunk' : l.startsWith('+') ? 'add' : l.startsWith('-') ? 'del' : ''}">${l || ' '}</div>`).join('')}</div>`;
}
const CH_TONE = { awaiting_approval: 'warning', applied: 'accent', verified: 'good', tests_failed: 'critical', rolled_back: 'critical', rejected: '', reverted: '' };
async function renderChanges() {
  const box = $('#ai-changes'); if (!box) return;
  let list; try { list = await api('/api/ai/changes'); } catch (e) { return; }
  box.innerHTML = `<div class="card-head"><h2>Code changes</h2><div class="right help">Every applied change keeps a backup and can be reverted.</div></div>
    ${list.length ? list.slice(0, 15).map(c => `<div class="change" data-id="${esc(c.id)}"><div class="card-head" style="margin-bottom:6px"><h3>${esc(c.title)}</h3>
      <div class="right">${pill(c.status.replace(/_/g, ' '), CH_TONE[c.status] ?? '')}<span class="help">${esc(fmtTime(c.created, true))}</span></div></div>
      <div class="md">${md(c.rationale)}</div><div class="help"><b>Expected effect:</b> ${esc(c.expected_effect)}</div>
      <div class="help" style="margin-top:4px">Files: ${esc(c.files.map(f => f.path).join(', '))} · Tests: ${c.tests && c.tests.passed ? '✓ passed' : '✕ failed'}</div>
      <details style="margin-top:8px"><summary class="help">Show the change</summary><div class="diffbox" style="margin-top:8px"><span class="spin"></span></div>
        ${c.tests && !c.tests.passed ? `<pre class="mono" style="white-space:pre-wrap">${esc(c.tests.steps.map(s => s.step + ': ' + s.output).join('\n\n'))}</pre>` : ''}</details>
      <div style="display:flex;gap:8px;margin-top:10px">${c.status === 'awaiting_approval' ? `<button class="primary" data-a="approve">Approve and apply</button><button data-a="reject">Reject</button>` : ''}
        ${['applied', 'verified'].includes(c.status) ? `<button class="danger" data-a="revert">Revert</button>` : ''}</div></div>`).join('')
      : '<div class="empty">No code changes yet. When the AI finds a problem in the program logic, it proposes a change here for your approval.</div>'}`;
  box.querySelectorAll('.change').forEach(el => {
    const id = el.dataset.id;
    el.querySelector('details').ontoggle = async ev => { if (ev.target.open) { const c = await api(`/api/ai/changes/${id}`); el.querySelector('.diffbox').innerHTML = diffHTML(c.diff); } };
    el.querySelectorAll('[data-a]').forEach(b => b.onclick = async () => {
      const a = b.dataset.a;
      if (a !== 'reject' && !confirm(a === 'approve' ? 'Apply this change? The service restarts (a few seconds). It is rolled back automatically if it fails to start.' : 'Revert this change? The service restarts.')) return;
      try { await api(`/api/ai/changes/${id}/${a}`, 'POST', {}); toast(a === 'reject' ? 'Change rejected' : 'Done - the service is restarting', '', 'info'); }
      catch (e) { toast('Could not ' + a, e.message, 'error'); }
      setTimeout(renderChanges, a === 'reject' ? 100 : 6000);
    });
  });
}

async function renderRuns() {
  const box = $('#ai-history'); if (!box) return;
  let runs; try { runs = await api('/api/ai/runs?limit=30'); } catch (e) { return; }
  box.innerHTML = `<div class="card-head"><h2>Past analyses</h2></div>${runs.length ? `<table><thead><tr><th>When</th><th>Trigger</th><th>Result</th><th>Actions</th></tr></thead><tbody>
    ${runs.map(r => `<tr class="click" data-id="${esc(r.id)}"><td>${esc(fmtTime(r.started, true))}</td><td>${esc(r.trigger)}</td><td>${pill(r.status, r.status === 'done' ? 'good' : r.status === 'failed' ? 'critical' : '')}</td>
      <td class="help">${esc((r.actions || []).map(a => a.type === 'settings' ? 'settings' : a.type === 'code_change' ? 'code change' : a.type).join(', ') || '—')}</td></tr>`).join('')}</tbody></table>`
    : '<div class="empty">No analyses yet.</div>'}`;
  box.querySelectorAll('tr.click').forEach(tr => tr.onclick = () => { watchRun(tr.dataset.id); $('#ai-run').scrollIntoView({ behavior: 'smooth' }); });
}

async function renderFollowups() {
  const box = $('#ai-followups'); if (!box) return;
  let fs; try { fs = await api('/api/ai/followups'); } catch (e) { return; }
  box.innerHTML = `<div class="card-head"><h2>Scheduled check-ups</h2></div>${fs.length ? fs.map(f => `<div class="toggle"><div class="txt"><b>${esc(fmtTime(f.due, true))}</b><div class="help">${esc(f.note)}</div></div><button class="small ghost" data-id="${esc(f.id)}">Cancel</button></div>`).join('')
    : '<div class="help">The AI schedules check-ups after it changes something, to verify the effect in the logs later.</div>'}`;
  box.querySelectorAll('[data-id]').forEach(b => b.onclick = async () => { await api(`/api/ai/followups/${b.dataset.id}`, 'DELETE'); renderFollowups(); });
}

/* ================================================================== ACTIVITY */
async function renderActivity() {
  view.innerHTML = `<div class="page-head"><div><h1>Activity log</h1><div class="sub">Everything the service recorded, newest first</div></div>
    <div class="actions"><select id="ev-type" style="width:200px"><option value="">All events</option></select><input type="search" id="ev-q" placeholder="Search" style="width:200px"><button id="ev-refresh">Refresh</button></div></div>
    <section class="card"><div class="scroll" style="max-height:calc(100vh - 210px)" id="ev-list"><div class="empty"><span class="spin"></span></div></div></section>`;
  let evs = [];
  const draw = () => {
    const t = $('#ev-type').value, q = $('#ev-q').value.toLowerCase();
    const rows = evs.filter(e => (!t || e.type === t) && (!q || JSON.stringify(e).toLowerCase().includes(q))).slice(0, 800);
    $('#ev-list').innerHTML = rows.length ? `<table><thead><tr><th>Time</th><th>Event</th><th>Details</th></tr></thead><tbody>${rows.map(e => {
      const tone = ['freeze', 'error', 'code_change_rolled_back'].includes(e.type) ? 'critical' : e.type === 'stall' ? 'warning' : e.type.startsWith('session') ? 'accent' : e.type.startsWith('code_change') || e.type.startsWith('ai_') ? 'good' : '';
      return `<tr><td style="white-space:nowrap">${esc(fmtTime(e.t, true))}</td><td>${pill(e.type.replace(/_/g, ' '), tone, ' ')}</td><td class="muted" style="word-break:break-word">${esc(evText(e))}</td></tr>`;
    }).join('')}</tbody></table>` : '<div class="empty">No matching events.</div>';
  };
  const load = async () => {
    try { evs = await api('/api/events?limit=2000'); } catch (e) { return toast('Could not load events', e.message, 'error'); }
    const types = [...new Set(evs.map(e => e.type))].sort(), sel = $('#ev-type'), cur = sel.value;
    sel.innerHTML = '<option value="">All events</option>' + types.map(t => `<option ${t === cur ? 'selected' : ''}>${esc(t)}</option>`).join('');
    draw();
  };
  $('#ev-type').onchange = draw; $('#ev-q').oninput = draw; $('#ev-refresh').onclick = load;
  load();
}

/* ================================================================== SETTINGS */
const GROUPS = [
  ['Load', 'How much load is kept, and how', ['mode', 'start_percent', 'step_percent', 'max_percent', 'max_cores', 'prefer_physical_cores', 'pin_workers']],
  ['Freeze detection', 'What counts as a freeze, and what happens after one', ['stall_log_seconds', 'stall_freeze_seconds', 'escalate_on_long_stall', 'auto_escalate_on_unclean_shutdown', 'ask_after_unclean_shutdown', 'treat_bugcheck_as_freeze', 'stable_hours']],
  ['Reporting', '', ['report_interval_minutes', 'api_port']],
];
const LABELS = { mode: 'Load mode', start_percent: 'Start load (% per CPU)', step_percent: 'Step after a freeze (%)', max_percent: 'Max load per CPU (%)', max_cores: 'Max CPUs to load',
  prefer_physical_cores: 'Use one thread per physical core first', pin_workers: 'Pin each worker to its own CPU', stall_log_seconds: 'Log a stall after (seconds)',
  stall_freeze_seconds: 'Count a stall as a freeze after (seconds)', escalate_on_long_stall: 'Raise the load after a long stall', auto_escalate_on_unclean_shutdown: 'Raise the load after a forced power-off',
  ask_after_unclean_shutdown: 'Ask me to confirm detected freezes', treat_bugcheck_as_freeze: 'Count crashes (blue screen / kernel panic) as freezes', stable_hours: 'Mark a level stable after (hours)',
  report_interval_minutes: 'Report every (minutes)', api_port: 'Dashboard port' };
async function renderSettings() {
  let cfg;
  try { cfg = await api('/api/settings'); } catch (e) { return toast('Could not load settings', e.message, 'error'); }
  const v = cfg.values, d = cfg.descriptions, b = cfg.bounds;
  const field = k => {
    const val = v[k];
    if (typeof val === 'boolean') return `<div class="toggle"><div class="txt"><b>${LABELS[k] || k}</b><div class="help">${esc(d[k] || '')}</div></div><span class="switch"><input type="checkbox" data-k="${k}" ${val ? 'checked' : ''}><span></span></span></div>`;
    if (k === 'mode') return `<label class="field"><span>${LABELS[k]}</span><select data-k="mode">${[['collective', 'Collective - all programs count, keeper fills the gap (recommended)'], ['per_core', 'Per core - top up each loaded CPU'], ['fixed', 'Fixed - always add the load']].map(([m, l]) => `<option value="${m}" ${m === val ? 'selected' : ''}>${l}</option>`).join('')}</select><span class="help">${esc(d[k])}</span></label>`;
    const [lo, hi] = b[k] || [1, k === 'max_cores' ? cfg.logical_cpus : 9999];
    return `<label class="field"><span>${LABELS[k] || k}</span><input type="number" data-k="${k}" min="${lo}" max="${hi}" value="${val}"><span class="help">${esc(d[k] || '')}</span></label>`;
  };
  const s = S.status || {};
  view.innerHTML = `<div class="page-head"><div><h1>Settings</h1><div class="sub">Changes apply immediately</div></div><div class="actions"><button class="primary" id="set-save">Save changes</button></div></div>
    ${GROUPS.map(([t, sub, keys]) => `<section class="card"><div class="card-head"><h2>${t}</h2><span class="help">${sub}</span></div>
      <div class="form-grid">${keys.filter(k => typeof v[k] !== 'boolean').map(field).join('')}</div>
      <div style="margin-top:8px">${keys.filter(k => typeof v[k] === 'boolean').map(field).join('')}</div></section>`).join('')}
    <section class="card"><div class="card-head"><h2>Service</h2></div>
      <dl class="kv"><dt>Version</dt><dd>${esc(s.version)}</dd><dt>System</dt><dd>${esc(s.platform)} · ${esc(cfg.logical_cpus)} logical CPUs</dd>
      <dt>Data folder</dt><dd class="mono">${esc(cfg.data_dir)}</dd><dt>Session</dt><dd class="mono">${esc(s.session_id)}</dd></dl>
      <div style="display:flex;gap:8px;margin-top:14px;flex-wrap:wrap"><button id="svc-report">Download full report</button><button id="svc-restart">Restart service</button>
      <button class="danger" id="svc-stop">Stop protection until next boot</button></div>
      <div class="help" style="margin-top:8px">The service starts automatically at every boot. Stopping it is recorded as a deliberate stop, not a freeze.</div></section>`;
  $('#set-save').onclick = async () => {
    const ch = {};
    view.querySelectorAll('[data-k]').forEach(i => { const k = i.dataset.k; const val = i.type === 'checkbox' ? i.checked : i.type === 'number' ? +i.value : i.value; if (val !== v[k]) ch[k] = val; });
    if (!Object.keys(ch).length) return toast('Nothing to save');
    try { const r = await api('/api/settings', 'PUT', ch); toast('Settings saved', Object.keys(r.changed).join(', ')); renderSettings(); }
    catch (e) { toast('Could not save', e.message, 'error'); }
  };
  $('#svc-report').onclick = downloadReport;
  $('#svc-restart').onclick = () => act(() => api('/api/service/restart', 'POST', {}), 'Restarting…');
  $('#svc-stop').onclick = () => { if (confirm('Stop the CPU load until the next boot? The laptop may freeze again while the CPU is idle.')) act(() => api('/api/service/stop', 'POST', {}), 'Protection stopped'); };
}

/* ------------------------------------------------------------------ start */
route();
poll();
setInterval(poll, 1500);
