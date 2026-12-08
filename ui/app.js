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
      el('td', null, l.status === 'lean' ? badge('ok', 'Lean-checked') : l.status === 'lean-local' ? badge('warn', 'Lean-checked here, not reviewed upstream') : badge('no', 'not Lean-checked')),
      el('td', { class: 'mono' }, l.theorems.join(', ') || '—'),
      el('td', { class: 'muted' }, l.note))));
  }
  $('lean-opt').textContent = c.optimized.note;
  $('lean-opt-formula').textContent = c.optimized.formula ? 'Arithmetic only (' + c.optimized.formula.theorems.join(', ') + '): ' + c.optimized.formula.note : '';
}

// ---------------------------------------------------------------- fast locks
let optInfo = { available: false, backends: [] };
let optVault = null;          // the name of the vault the forms below act on
let optBusy = false;

async function loadFast() {
  let info;
  try { info = await invoke('opt_info'); } catch (e) { info = { available: false, backends: [], reason: String(e) }; }
  optInfo = info;
  const detail = info.wallet_detail || {};
  const wallet = (kind) => {
    const d = detail[kind];
    if (!d) return 'not in this build';
    return d.backends && d.backends.length ? 'on, regtest only (' + d.backends.join(', ') + '); checked against the consensus library'
      : 'off: ' + d.reason;
  };
  facts($('opt-info'), [
    ['Available here', info.available ? 'yes' : 'no'],
    ['Solvers built', (info.backends || []).join(', ') || 'none'],
    ['Lean proof', 'none, for any of these locks'],
    ['Legacy vaults', wallet('legacy')],
    ['SegWit vaults', wallet('segwit')],
    ...(info.reason && info.reason !== 'ok' ? [['Note', info.reason]] : []),
  ]);
  // start on a lock that has a solver here
  const kinds = info.backends_by_kind || {};
  if (!(kinds[$('opt-kind').value] || []).length) for (const o of $('opt-kind').options) if ((kinds[o.value] || []).length) { $('opt-kind').value = o.value; break; }
  for (const o of $('opt-kind').options) o.disabled = !(kinds[o.value] || []).length;
  fillOptBackends();
  const on = (info.wallet || []).includes('legacy');
  $('opt-wallet').classList.toggle('hidden', !on);
  $('opt-wallet-off').classList.toggle('hidden', on);
  if (!on) {
    $('opt-wallet-off').textContent = 'Vaults are not offered here: ' + ((detail.legacy && !(detail.legacy.backends || []).length && detail.legacy.reason)
      || (info.verifier === false ? 'the consensus library (qsb_verify) is not built, and nothing is signed without it.' : info.reason || 'the fast locks are not built.'));
    return;
  }
  fill($('opt-new-profile'), ...(info.profiles || []).map((p) => el('option', { value: p }, p)));
  await loadOptVaults();
}
function fillOptBackends() {
  const by = (optInfo.backends_by_kind || {})[$('opt-kind').value] || [];
  fill($('opt-backend'), ...by.map((b) => el('option', { value: b }, b)));
  $('opt-run').disabled = optBusy || !by.length;
}
$('opt-kind').addEventListener('change', fillOptBackends);

async function loadOptVaults() {
  let got;
  try { got = await invoke('opt_vaults'); } catch (e) { appendLog($('opt-log'), 'error: ' + e); return; }
  $('opt-dir').textContent = got.dir;
  const rows = (got.vaults || []).map((v) => {
    if (v.error) return el('tr', null, el('td', { class: 'mono' }, v.name), el('td', { colspan: '4' }, 'unreadable: ' + v.error));
    const open = el('button', { class: 'btn' }, v.spent_by ? 'Show its spend' : 'Fund or spend');
    open.addEventListener('click', () => selectOptVault(v));
    return el('tr', null, el('td', { class: 'mono' }, v.name), el('td', null, v.profile + ' (' + v.kind + ')'), el('td', null, v.network),
      el('td', null, v.spent_by ? badge('no', 'spent') : badge('ok', 'unspent')), el('td', null, v.kind === 'legacy' ? open : ''));
  });
  fill($('opt-vaults').tBodies[0], ...(rows.length ? rows : [el('tr', null, el('td', { colspan: '5', class: 'muted' }, 'No vaults yet.'))]));
  if (optVault) {
    const v = (got.vaults || []).find((x) => x.name === optVault);
    if (v && !v.error) selectOptVault(v); else { optVault = null; $('opt-act').classList.add('hidden'); }
  }
}
function selectOptVault(v) {
  optVault = v.name;
  $('opt-act').classList.remove('hidden');
  $('opt-act-name').textContent = v.name;
  $('opt-act-spent').classList.toggle('hidden', !v.spent_by);
  $('opt-act-open').classList.toggle('hidden', !!v.spent_by);
  $('opt-act-hex').textContent = v.spent_by ? 'txid ' + v.spent_by + '\n\n' + v.spend_hex : '';
  $('opt-s-once').checked = false;
  optButtons();
}
function optButtons() {
  for (const id of ['opt-new', 'opt-fund']) $(id).disabled = optBusy;
  $('opt-spend').disabled = optBusy || !$('opt-s-once').checked;
  $('opt-run').disabled = optBusy || !$('opt-backend').options.length;
}
$('opt-s-once').addEventListener('change', optButtons);

// One run of pqsb_opt.py; its lines arrive as `opt-log` events. Returns the exit code, or null if it did not run.
async function optDo(cmd, args) {
  if (optBusy) return null;
  optBusy = true; optButtons();
  $('opt-log').textContent = '';
  let code = null;
  try {
    code = await invoke(cmd, args);
    appendLog($('opt-log'), code === 0 ? '[finished]' : '[ended with code ' + code + ': nothing was signed]');
  } catch (e) { appendLog($('opt-log'), 'error: ' + e); }
  optBusy = false; optButtons();
  return code;
}
function sats(id) {
  const t = $(id).value.trim().replace(/[,_ ]/g, '');
  return /^\d{1,16}$/.test(t) ? Number(t) : null;
}
$('opt-run').addEventListener('click', () => optDo('opt_run', { args: ['demo', '--kind', $('opt-kind').value, '--backend', $('opt-backend').value] }));
$('opt-new').addEventListener('click', async () => {
  const name = $('opt-new-name').value.trim();
  if (!/^[A-Za-z0-9_-]{1,40}$/.test(name)) { $('opt-log').textContent = ''; appendLog($('opt-log'), 'A vault name is 1 to 40 letters, digits, - or _.'); return; }
  const code = await optDo('opt_wallet', { action: 'new', params: { name, profile: $('opt-new-profile').value } });
  if (code === 0) { optVault = name; $('opt-new-name').value = ''; }
  await loadOptVaults();
});
$('opt-fund').addEventListener('click', () => optDo('opt_wallet', { action: 'fundtx', params: {
  name: optVault, input: $('opt-f-input').value.trim(), input_sats: sats('opt-f-sats'), value: sats('opt-f-value'),
  fee: sats('opt-f-fee'), change: $('opt-f-change').value.trim() } }));
$('opt-spend').addEventListener('click', async () => {
  await optDo('opt_wallet', { action: 'spend', params: {
    name: optVault, funding_hex: $('opt-s-funding').value.replace(/\s+/g, ''), to: $('opt-s-to').value.trim(), fee: sats('opt-s-fee') } });
  await loadOptVaults();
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
