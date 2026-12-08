// PQSB Desktop shell. Plain script, no build step. Every value written to the page goes through
// textContent: nothing from the engine or from a file is ever parsed as HTML.
'use strict';

const T = window.__TAURI__;
const invoke = (cmd, args) => T.core.invoke(cmd, args);
const $ = (id) => document.getElementById(id);

function el(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === 'class') e.className = v; else e.setAttribute(k, v);
  }
  for (const k of kids) e.append(k);
  return e;
}
function fill(node, ...kids) { node.replaceChildren(...kids); }
function facts(node, pairs) {
  fill(node, ...pairs.flatMap(([k, v]) => [el('dt', null, k), el('dd', null, v instanceof Node ? v : String(v ?? ''))]));
}
function badge(kind, text) { return el('span', { class: 'badge ' + kind }, text); }
function showError(node, e) { node.textContent = String(e && e.message ? e.message : e); node.classList.remove('hidden'); }
function rate(r) { return r >= 1e9 ? (r / 1e9).toFixed(2) + ' billion tries/s' : (r / 1e6).toFixed(1) + ' million tries/s'; }
function appendLog(node, line) {
  node.classList.remove('hidden');
  node.textContent += line + '\n';
  node.scrollTop = node.scrollHeight;
}

// ---------------------------------------------------------------- navigation
const loaded = {};
function show(view) {
  for (const t of document.querySelectorAll('.tab')) t.classList.toggle('active', t.dataset.view === view);
  for (const v of document.querySelectorAll('.view')) v.classList.toggle('active', v.id === 'view-' + view);
  if (!loaded[view] && loaders[view]) { loaded[view] = true; loaders[view](); }
}
for (const t of document.querySelectorAll('.tab')) t.addEventListener('click', () => show(t.dataset.view));

// ---------------------------------------------------------------- vaults: upstream's page, framed
async function loadVaults() {
  try {
    $('vaults-frame').src = await invoke('vaults_url');
  } catch (e) {
    $('vaults-frame').classList.add('hidden');
    showError($('vaults-error'), 'The engine did not start: ' + e);
  }
}

// ---------------------------------------------------------------- backend
let status = null;
function drawBackend(s) {
  status = s;
  const hw = s.hw;
  facts($('hw'), [
    ['System', hw.os + ' / ' + hw.arch],
    ['CPU', hw.cpu_brand + ', ' + hw.cores + ' cores'],
    ['SHA-256 instructions', hw.cpu_sha ? 'yes' : 'no'],
    ['GPU', hw.gpus.length ? hw.gpus.map((g) => g.name + ' (' + g.api.toUpperCase() + (g.memory ? ', ' + g.memory : '') + ')').join('; ') : 'none a solver build can use'],
    ['Consensus verifier', s.verifier ? 'built in (Bitcoin Core\'s consensus library checks every spend)' : 'MISSING: mainnet spends are refused'],
  ]);
  fill($('builds').tBodies[0], ...s.builds.map((b) => el('tr', null,
    el('td', { class: 'mono' }, b.name), el('td', null, b.what),
    el('td', null, b.present ? badge('ok', 'included') : badge('no', 'not in this build')),
    el('td', null, b.runnable ? badge('ok', 'yes') : badge('no', 'no')))));
  fill($('plan'), el('strong', null, s.plan_label), ' — ' + s.plan.reason + '.');
  $('nav-plan').textContent = 'Signing with: ' + s.plan_label;
  const options = [['auto', 'Automatic (the fastest known)']];
  const gpu = s.allowed.find((n) => n === 'search' || n === 'search_metal');
  const sha = s.allowed.find((n) => n === 'search_armsha_cpu' || n === 'search_shani_cpu');
  if (gpu && sha) options.push(['hybrid', gpu + ' and ' + sha + ' at once']);
  for (const n of s.allowed) options.push([n, n + ' alone']);
  fill($('choice'), ...options.map(([v, label]) => el('option', { value: v }, label)));
  $('choice').value = options.some(([v]) => v === s.choice) ? s.choice : 'auto';
  const m = s.measurement;
  if (m) {
    const parts = [];
    if (m.gpu) parts.push(m.gpu[0] + ': ' + rate(m.gpu[1]));
    if (m.cpu) parts.push(m.cpu[0] + ': ' + rate(m.cpu[1]));
    if (m.both) parts.push('both at once: ' + rate(m.both));
    $('measured').textContent = parts.join('  ·  ') + '  (SegWit, level 80, ' + new Date(m.at * 1000).toLocaleString() + ')';
  }
}
async function loadBackend() {
  try { drawBackend(await invoke('backend_status')); } catch (e) { showError($('backend-error'), e); }
}
$('apply').addEventListener('click', async () => {
  $('apply-msg').textContent = '';
  $('apply').disabled = true;
  try {
    drawBackend(await invoke('backend_set', { choice: $('choice').value }));
    $('apply-msg').textContent = 'Applied.';
    $('backend-error').classList.add('hidden');
  } catch (e) { showError($('backend-error'), e); }
  $('apply').disabled = false;
});
$('bench').addEventListener('click', async () => {
  $('bench').disabled = true;
  $('bench-log').textContent = '';
  try {
    drawBackend(await invoke('backend_benchmark', { seconds: 5 }));
    $('backend-error').classList.add('hidden');
  } catch (e) { showError($('backend-error'), e); }
  $('bench').disabled = false;
});

// ---------------------------------------------------------------- proofs
async function loadProofs() {
  const c = await invoke('lean_coverage');
  $('lean-what').textContent = c.what_is_checked;
  $('lean-source').textContent = 'Source: ' + c.source + (c.pqsb_commit ? ' at ' + c.pqsb_commit : '') + '.';
  for (const lock of ['segwit', 'legacy']) {
    fill($('lean-' + lock).tBodies[0], ...c.levels.filter((l) => l.lock === lock).map((l) => el('tr', null,
      el('td', { class: 'num' }, l.level + ' bits'),
      el('td', null, l.status === 'lean' ? badge('ok', 'Lean-checked') : badge('no', 'not Lean-checked')),
      el('td', { class: 'mono' }, l.theorems.join(', ') || '—'),
      el('td', { class: 'muted' }, l.note))));
  }
  $('lean-opt').textContent = c.optimized.note;
}

// ---------------------------------------------------------------- fast locks
async function loadFast() {
  let info;
  try { info = await invoke('opt_info'); } catch (e) { info = { available: false, backends: [], reason: String(e) }; }
  facts($('opt-info'), [
    ['Available here', info.available ? 'yes' : 'no'],
    ['Backends', (info.backends || []).join(', ') || 'none'],
    ...(info.reason ? [['Note', info.reason]] : []),
  ]);
  fill($('opt-backend'), ...(info.backends || []).map((b) => el('option', { value: b }, b)));
  $('opt-run').disabled = !info.available || !(info.backends || []).length;
}
$('opt-run').addEventListener('click', async () => {
  $('opt-run').disabled = true;
  $('opt-log').textContent = '';
  try {
    const code = await invoke('opt_run', { args: ['demo', '--kind', $('opt-kind').value, '--backend', $('opt-backend').value] });
    appendLog($('opt-log'), code === 0 ? '[finished]' : '[ended with code ' + code + ']');
  } catch (e) { appendLog($('opt-log'), 'error: ' + e); }
  $('opt-run').disabled = false;
});

// ---------------------------------------------------------------- about
async function loadAbout() {
  const b = await invoke('build_info');
  facts($('build'), [
    ['PQSB Desktop', b.version + ' (' + b.os + ' / ' + b.arch + ')'],
    ['Engine', b.engine_error ? 'NOT FOUND: ' + b.engine_error : b.engine_dir],
    ['Python', b.python ? b.python + ' (' + b.python_source + ')' : '—'],
    ['Consensus verifier', b.verifier ? 'present' : 'missing'],
  ]);
  const m = b.manifest || {};
  const rows = [];
  const walk = (prefix, v) => {
    if (v && typeof v === 'object' && !Array.isArray(v)) for (const [k, x] of Object.entries(v)) walk(prefix ? prefix + '.' + k : k, x);
    else rows.push([prefix, Array.isArray(v) ? v.join(', ') : v]);
  };
  walk('', m);
  facts($('upstream'), rows.length ? rows : [['manifest', 'the engine has no manifest.json']]);
}

const loaders = { vaults: loadVaults, backend: loadBackend, proofs: loadProofs, fast: loadFast, about: loadAbout };

T.event.listen('bench-log', (e) => appendLog($('bench-log'), e.payload));
T.event.listen('opt-log', (e) => appendLog($('opt-log'), e.payload));

loaded.vaults = true;
loadVaults();
invoke('backend_status').then((s) => { $('nav-plan').textContent = 'Signing with: ' + s.plan_label; }).catch(() => {});
