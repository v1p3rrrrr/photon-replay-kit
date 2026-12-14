const STORAGE_KEY = 'photon_replay_studio_v3';
const BASE_PRESET_KEYS = [
  'motion', 'merge_strength', 'denoise_strength',
  'sharpness', 'saturation', 'contrast', 'shadows',
  'cfa', 'rotation', 'noise_s', 'noise_o', 'noise_profile_occurrence',
  'fixed_noise', 'gainmap', 'keep_intermediate', 'tunables'
];

let SCHEMA = { sha: '', source: '', fields: [], main_sliders: [], warnings: [] };
let BURSTS = [];
let PRESETS = [];
let VALUES = {};
let BASE = {
  burst_pick: '', burst: '', out: 'out', motion: 'halide',
  merge_strength: 0, denoise_strength: 0,
  sharpness: 0.20, saturation: 1.0, contrast: 0.0, shadows: 0.0,
  cfa: '', rotation: '', noise_s: '', noise_o: '',
  noise_profile_occurrence: '', fixed_noise: false, gainmap: false,
  keep_intermediate: false, tunables: '', build: '',
  exp_sec_tunable: true, exp_sec_settings: true, exp_sec_per_lens: false, exp_sec_noise: false
};
let SWEEP = { target: null, key: null, pct: 100, count: 5 };
let activeTab = '__io__';
let onlyModified = false;
let busy = false;
let saveTimer = null;

const TAB_GROUPS = [
  { id: '__io__',       label: '📁 Бёрст и I/O',     cats: [] },
  { id: 'align_merge',  label: '⚡ Слияние (ESD4D)', cats: ['Alignment', 'Merge'] },
  { id: 'color_tone',   label: '🎨 Цвет и Тон',      cats: ['Color & Tone', 'Auto Exposure', 'LLF'] },
  { id: 'denoise',      label: '✨ Шумодав',         cats: ['Denoise', 'Demosaic', 'Bayer2Float', 'ABLC'] },
  { id: 'detail',       label: '🔍 Детали и Кроп',   cats: ['Capture Deconvolution', 'Unsharp mask', 'Sharpening', 'Upscale'] },
];

function esc(s) {
  return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function plural(n, one, few, many) {
  const m10 = n % 10, m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few;
  return many;
}

function flashSaved() {
  const el = document.getElementById('save_ind');
  el.classList.add('show');
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove('show'), 1400);
}

function saveState() {
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify({ VALUES, BASE, activeTab })); } catch(e) {}
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    try {
      await fetch('/api/state', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ VALUES, BASE, activeTab })
      });
      flashSaved();
    } catch(e) {}
  }, 250);
}

async function loadState() {
  let loaded = false;
  try {
    const r = await fetch('/api/state');
    const disk = await r.json();
    if (disk && (disk.VALUES || disk.BASE)) {
      if (disk.VALUES) VALUES = disk.VALUES;
      if (disk.BASE) BASE = { ...BASE, ...disk.BASE };
      if (disk.activeTab) activeTab = disk.activeTab;
      loaded = true;
    }
  } catch(e) {}
  if (!loaded) {
    try {
      const s = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}');
      if (s.VALUES) VALUES = s.VALUES;
      if (s.BASE) BASE = { ...BASE, ...s.BASE };
      if (s.activeTab) activeTab = s.activeTab;
    } catch(e) {}
  }
  for (const id of ['exp_sec_tunable', 'exp_sec_settings', 'exp_sec_per_lens', 'exp_sec_noise']) {
    const el = document.getElementById(id);
    if (el) el.checked = Boolean(BASE[id]);
  }
}

function getMainSliders() {
  return (SCHEMA.main_sliders && SCHEMA.main_sliders.length) ? SCHEMA.main_sliders : [];
}

function isMainSliderModified(s) {
  const raw = BASE[s.id];
  const val = (raw === '' || raw === null || raw === undefined || !Number.isFinite(Number(raw))) ? s.default : Number(raw);
  return Math.abs(val - s.default) > 1e-6;
}

function getField(key) {
  return SCHEMA.fields.find(f => f.key === key);
}

function fieldTabId(cat) {
  for (const g of TAB_GROUPS) {
    if (g.cats.includes(cat)) return g.id;
  }
  return 'other';
}

function modifiedInTab(tabId) {
  if (tabId === '__io__') {
    return getMainSliders().filter(isMainSliderModified).length;
  }
  return SCHEMA.fields.filter(f => f.key in VALUES && fieldTabId(f.category) === tabId).length;
}

function updateModCount() {
  const n = Object.keys(VALUES).length + getMainSliders().filter(isMainSliderModified).length;
  document.getElementById('mod_count').textContent = n;
  renderTabs();
}

function setFieldVal(key, rawVal, field) {
  let val = rawVal;
  if (field.type === 'INTEGER' || field.type === 'DECIMAL') {
    let num = Number(val);
    if (!Number.isFinite(num)) num = field.default;
    if (field.min !== undefined) num = Math.max(field.min, num);
    if (field.max !== undefined) num = Math.min(field.max, num);
    val = field.type === 'INTEGER' ? Math.round(num) : Number(num.toFixed(6));
  } else if (field.type === 'BOOLEAN') {
    val = Boolean(val);
  }

  const isDef = (val === field.default) || (field.type === 'DECIMAL' && Math.abs(val - field.default) < 1e-7);
  if (isDef) delete VALUES[key];
  else VALUES[key] = val;

  saveState();
  updateModCount();

  const card = document.querySelector(`.ctrl[data-key="${key}"]`);
  if (card) {
    card.classList.toggle('modified', key in VALUES);
    const rng = card.querySelector('input[type=range]');
    const num = card.querySelector('input[type=number]');
    if (rng && document.activeElement !== rng) rng.value = val;
    if (num && document.activeElement !== num) num.value = val;
  }
  if (SWEEP.key === key) renderSweepPanel();
}

function setMainSliderVal(id, rawVal, commitRender = false) {
  const s = getMainSliders().find(x => x.id === id);
  if (!s) return;
  let num = Number(rawVal);
  if (!Number.isFinite(num)) num = s.default;
  num = Math.max(s.min, Math.min(s.max, num));
  num = Number(num.toFixed(6));
  BASE[id] = num;
  saveState();
  updateModCount();
  const card = document.getElementById('ctrl_main_' + id);
  if (card) {
    card.classList.toggle('modified', isMainSliderModified(s));
    const rng = card.querySelector('input[type=range]');
    const box = card.querySelector('input[type=number]');
    if (rng && document.activeElement !== rng) rng.value = num;
    if (box && document.activeElement !== box) box.value = num;
  }
  if (SWEEP.key === id) renderSweepPanel();
  if (commitRender) renderActiveTab();
}

function onSliderInput(key, val) {
  const f = getField(key);
  if (f) setFieldVal(key, val, f);
}

function onFieldChange(key, val) {
  const f = getField(key);
  if (f) setFieldVal(key, val, f);
}

function resetField(key) {
  delete VALUES[key];
  saveState();
  updateModCount();
  renderActiveTab();
  if (SWEEP.key === key) renderSweepPanel();
}

function resetAllTunables() {
  VALUES = {};
  for (const s of getMainSliders()) {
    BASE[s.id] = s.default;
  }
  BASE.motion = 'halide';
  BASE.fixed_noise = false;
  BASE.noise_s = '';
  BASE.noise_o = '';
  saveState();
  updateModCount();
  renderActiveTab();
  renderSweepPanel();
}

function toggleOnlyModified() {
  onlyModified = !onlyModified;
  document.getElementById('btn_only_mod').classList.toggle('active', onlyModified);
  renderActiveTab();
}

async function loadSchema(refresh = false) {
  const badge = document.getElementById('schema_badge');
  badge.textContent = refresh ? 'Обновление из PhotonCamera…' : 'Загрузка схемы…';
  try {
    const r = await fetch(refresh ? '/api/schema/refresh' : '/api/schema', { method: refresh ? 'POST' : 'GET' });
    SCHEMA = await r.json();
    for (const s of getMainSliders()) {
      if (BASE[s.id] === undefined || BASE[s.id] === '' || BASE[s.id] === null) {
        BASE[s.id] = s.default;
      }
    }
    if (SCHEMA.fields && SCHEMA.fields.length) {
      const shaLabel = SCHEMA.sha ? SCHEMA.sha.slice(0, 7) : 'cache';
      badge.textContent = `Photon ${shaLabel} · ${getMainSliders().length} осн. + ${SCHEMA.fields.length} tunable (${SCHEMA.source})`;
    } else {
      badge.textContent = `Схема не загружена (${SCHEMA.error || 'нет сети'})`;
    }
    const warnBox = document.getElementById('schema_warnings');
    if (warnBox) {
      const warns = (SCHEMA.warnings || []).concat(SCHEMA.warning ? [SCHEMA.warning] : []);
      if (warns.length) {
        warnBox.innerHTML = '<b>⚠ Требуется проверка совместимости с PhotonCamera:</b><ul>' +
          warns.map(w => `<li>${esc(w)}</li>`).join('') + '</ul>';
        warnBox.style.display = 'block';
      } else {
        warnBox.style.display = 'none';
      }
    }
  } catch (e) {
    badge.textContent = 'Ошибка загрузки схемы';
  }
  updateModCount();
  renderActiveTab();
  renderSweepPanel();
}

function refreshSchema() {
  loadSchema(true);
}

async function loadBursts() {
  try {
    BURSTS = await (await fetch('/api/bursts')).json();
    if (BURSTS.length && (!BASE.burst_pick || !BURSTS.some(b => b.path === BASE.burst_pick))) {
      BASE.burst_pick = BURSTS[0].path;
    }
  } catch (e) {}
}