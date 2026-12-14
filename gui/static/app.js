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
  keep_intermediate: false, tunables: '', build: ''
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
}

/* --- Presets & Phone Backup API --- */
async function refreshPresetsList(selectName = '') {
  try {
    PRESETS = await (await fetch('/api/presets')).json();
  } catch(e) { PRESETS = []; }
  const sel = document.getElementById('preset_select');
  sel.innerHTML = '';
  const def = document.createElement('option');
  def.value = '';
  def.textContent = PRESETS.length ? '— выбрать пресет —' : '— нет пресетов —';
  sel.appendChild(def);
  for (const p of PRESETS) {
    const o = document.createElement('option');
    o.value = p.name;
    o.textContent = `${p.name} (${p.changes} изм.)`;
    if (selectName && p.name === selectName) o.selected = true;
    sel.appendChild(o);
  }
}

function onPresetSelected() {
  const val = document.getElementById('preset_select').value;
  if (val) document.getElementById('preset_name').value = val;
}

async function saveCurrentAsPreset() {
  const name = document.getElementById('preset_name').value.trim();
  if (!name) { alert('Введите имя пресета в поле рядом'); return; }
  const presetBase = {};
  for (const k of BASE_PRESET_KEYS) presetBase[k] = BASE[k];
  try {
    const r = await fetch('/api/presets/save', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, sha: SCHEMA.sha, VALUES, BASE: presetBase })
    });
    const j = await r.json();
    if (!j.ok) { alert('Ошибка: ' + j.error); return; }
    await refreshPresetsList(j.name);
    flashSaved();
  } catch(e) { alert('Ошибка сохранения: ' + e); }
}

async function applySelectedPreset() {
  const name = document.getElementById('preset_select').value;
  if (!name) { alert('Выберите пресет из списка'); return; }
  try {
    const r = await fetch('/api/presets/load', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name })
    });
    const j = await r.json();
    if (!j.ok) { alert('Ошибка: ' + j.error); return; }
    const p = j.preset;
    VALUES = p.VALUES ? { ...p.VALUES } : {};
    if (p.BASE) {
      for (const k of BASE_PRESET_KEYS) {
        if (k in p.BASE) BASE[k] = p.BASE[k];
      }
    }
    saveState();
    updateModCount();
    renderActiveTab();
    renderSweepPanel();
  } catch(e) { alert('Ошибка загрузки: ' + e); }
}

async function deleteSelectedPreset() {
  const name = document.getElementById('preset_select').value;
  if (!name) return;
  if (!confirm(`Удалить пресет «${name}» с диска?`)) return;
  try {
    await fetch('/api/presets/delete', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name })
    });
    document.getElementById('preset_name').value = '';
    await refreshPresetsList();
  } catch(e) { alert('Ошибка удаления: ' + e); }
}

async function exportPhoneBackup() {
  const name = document.getElementById('preset_name').value.trim() ||
               document.getElementById('preset_select').value || '';
  try {
    const r = await fetch('/api/phone/export', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, VALUES, BASE })
    });
    const j = await r.json();
    if (!j.ok) { alert('Ошибка экспорта: ' + j.error); return; }
    // Ensure main_preferences float seekbars always contain a decimal point (.0)
    // so BackupRestoreUtil.putJsonValueToEditor stores them as Float in SharedPreferences.
    let jsonText = JSON.stringify(j.data, null, 2);
    jsonText = jsonText.replace(
      /"(pref_(?:noise|merge|sharpness|saturation|contrast|shadows)_seekbar_key)":\s*(-?\d+)(?=[,\s\r\n}])/g,
      '"$1": $2.0'
    );
    const blob = new Blob([jsonText], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = j.filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  } catch (e) {
    alert('Ошибка экспорта: ' + e);
  }
}

async function importPhoneBackup(inputEl) {
  const file = inputEl.files && inputEl.files[0];
  inputEl.value = '';
  if (!file) return;
  try {
    const text = await file.text();
    const backup = JSON.parse(text);
    const r = await fetch('/api/phone/import', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ backup })
    });
    const j = await r.json();
    if (!j.ok) { alert('Ошибка импорта: ' + j.error); return; }
    VALUES = j.VALUES || {};
    if (j.BASE) {
      BASE = { ...BASE, ...j.BASE };
    }
    saveState();
    updateModCount();
    renderActiveTab();
    renderSweepPanel();
    const st = document.getElementById('status');
    st.className = 'ok';
    st.textContent = `Импортирован ${file.name} (осн.: ${j.imported_main}, tunable: ${Object.keys(VALUES).length} изм.)`;
  } catch (e) {
    alert('Ошибка чтения JSON бэкапа: ' + e);
  }
}

/* --- Main Sliders & Tunables --- */
function getMainSliders() {
  return (SCHEMA.main_sliders && SCHEMA.main_sliders.length) ? SCHEMA.main_sliders : [];
}

function isMainSliderModified(s) {
  const raw = BASE[s.id];
  const val = (raw === '' || raw === null || raw === undefined || !Number.isFinite(Number(raw))) ? s.default : Number(raw);
  return Math.abs(val - s.default) > 1e-6;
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

/* --- Adaptive Sweep Generator --- */
function getSweepDescriptor() {
  if (!SWEEP.target || !SWEEP.key) return null;
  if (SWEEP.target === 'main') {
    const s = getMainSliders().find(x => x.id === SWEEP.key);
    if (!s) return null;
    const raw = BASE[s.id];
    const current = (raw === '' || raw === null || raw === undefined || !Number.isFinite(Number(raw))) ? s.default : Number(raw);
    return {
      target: 'main', key: s.id, name: s.id, title: s.title_ru, stage: s.target,
      type: 'DECIMAL', min: s.min, max: s.max, step: s.step, default: s.default, current
    };
  }
  const f = getField(SWEEP.key);
  if (!f || f.type === 'FILE') return null;
  const current = (f.key in VALUES) ? VALUES[f.key] : f.default;
  const name = f.target === 'esd4d' ? f.name : `${f.group}_${f.name}`;
  return {
    target: f.target, key: f.key, name, title: f.title, stage: f.target.toUpperCase(),
    type: f.type, min: f.min, max: f.max, step: f.step, default: f.default,
    choices: f.choices, current
  };
}

function stepDecimals(step) {
  const s = String(step ?? '');
  const m = s.match(/e-(\d+)$/i);
  if (m) return Number(m[1]);
  const dot = s.indexOf('.');
  return dot === -1 ? 0 : s.length - dot - 1;
}

function computeSweepValues(desc) {
  if (!desc) return [];
  if (desc.type === 'BOOLEAN') return ['false', 'true'];
  if (desc.type === 'CHOICE') return (desc.choices || []).map(c => String(c.value));

  const min = Number(desc.min);
  const max = Number(desc.max);
  const total = max - min;
  if (!(total > 0)) return [String(min)];

  const pct = Math.max(1, Math.min(100, Number(SWEEP.pct) || 100));
  const count = Math.max(2, Math.min(30, Math.round(Number(SWEEP.count) || 5)));
  const cur = Math.max(min, Math.min(max, Number.isFinite(Number(desc.current)) ? Number(desc.current) : Number(desc.default)));

  const width = total * (pct / 100.0);
  let start = cur - width / 2.0;
  let end = cur + width / 2.0;
  if (start < min) {
    end = Math.min(max, end + (min - start));
    start = min;
  }
  if (end > max) {
    start = Math.max(min, start - (end - max));
    end = max;
  }

  const step = desc.step > 0 ? Number(desc.step) : (desc.type === 'INTEGER' ? 1 : total / 100.0);
  const decimals = desc.type === 'INTEGER'
    ? 0
    : Math.max(stepDecimals(step), stepDecimals(desc.default), stepDecimals(min), stepDecimals(max));

  const out = [];
  const seen = new Set();
  for (let i = 0; i < count; i++) {
    const rawT = start + (i / (count - 1)) * (end - start);
    let snapped = Math.round(rawT / step) * step;
    if (desc.type !== 'INTEGER') snapped = Number(snapped.toFixed(decimals));
    if (snapped < min) snapped = min;
    if (snapped > max) snapped = max;
    const str = desc.type === 'INTEGER' ? String(Math.round(snapped)) : String(snapped);
    if (!seen.has(str)) {
      seen.add(str);
      out.push(str);
    }
  }
  return out;
}

function selectSweep(target, key) {
  if (SWEEP.target === target && SWEEP.key === key) {
    clearSweep();
    return;
  }
  SWEEP.target = target;
  SWEEP.key = key;
  renderActiveTab();
  renderSweepPanel();
}

function clearSweep() {
  SWEEP.target = null;
  SWEEP.key = null;
  renderActiveTab();
  renderSweepPanel();
}

function updateSweepParams() {
  const pctEl = document.getElementById('sweep_pct');
  const cntEl = document.getElementById('sweep_count');
  if (pctEl) SWEEP.pct = Math.max(1, Math.min(100, Number(pctEl.value) || 100));
  if (cntEl) SWEEP.count = Math.max(2, Math.min(30, Math.round(Number(cntEl.value) || 5)));
  const desc = getSweepDescriptor();
  const vals = computeSweepValues(desc);
  document.getElementById('sweep_preview').textContent = `Значения (${vals.length}): ${vals.join(', ')}`;
  document.getElementById('run_sweep').textContent = `🧪 Запустить автотест (${vals.length} фото)`;
}

function renderSweepPanel() {
  const panel = document.getElementById('sweep_panel');
  const desc = getSweepDescriptor();
  if (!desc) {
    panel.style.display = 'none';
    return;
  }
  panel.style.display = 'block';
  document.getElementById('sweep_title').textContent = desc.title;

  const isNumeric = desc.type === 'INTEGER' || desc.type === 'DECIMAL';
  const note = desc.stage === 'ESD4D' ? 'слияние + пост на каждом шаге' : 'слияние 1 раз + N раз пост';
  document.getElementById('sweep_meta').innerHTML =
    `<span class="tag-pill">${esc(desc.stage)}</span>` +
    `<span class="ctrl-key">${esc(desc.name)} · ${note}</span>`;

  const ctrlBox = document.getElementById('sweep_controls');
  if (isNumeric) {
    ctrlBox.style.display = 'grid';
    ctrlBox.innerHTML = `
      <div class="sweep-field">
        <label>Диапазон от [${desc.min}..${desc.max}] (%)</label>
        <input type="number" id="sweep_pct" min="1" max="100" step="5" value="${SWEEP.pct}" oninput="updateSweepParams()">
      </div>
      <div class="sweep-field">
        <label>Кол-во значений (шаг ${desc.step})</label>
        <input type="number" id="sweep_count" min="2" max="30" step="1" value="${SWEEP.count}" oninput="updateSweepParams()">
      </div>`;
  } else {
    ctrlBox.style.display = 'none';
    ctrlBox.innerHTML = '';
  }

  const vals = computeSweepValues(desc);
  document.getElementById('sweep_preview').textContent = `Значения (${vals.length}): ${vals.join(', ')}`;
  document.getElementById('run_sweep').textContent = `🧪 Запустить автотест (${vals.length} фото)`;
}

/* --- Tabs Rendering --- */
function renderTabs() {
  const hasOther = SCHEMA.fields.some(f => fieldTabId(f.category) === 'other');
  const tabs = [...TAB_GROUPS];
  if (hasOther) tabs.push({ id: 'other', label: '⚙ Прочее', cats: [] });

  const container = document.getElementById('tabs');
  container.innerHTML = '';
  for (const t of tabs) {
    const btn = document.createElement('button');
    btn.className = 'tab' + (activeTab === t.id ? ' active' : '');
    const cnt = modifiedInTab(t.id);
    btn.innerHTML = t.label + (cnt ? ` <span class="cnt">${cnt}</span>` : '');
    btn.onclick = () => { activeTab = t.id; saveState(); renderTabs(); renderActiveTab(); };
    container.appendChild(btn);
  }
}

function plural(n, one, few, many) {
  const m10 = n % 10, m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few;
  return many;
}

function renderIOTab(box) {
  const burstOptions = BURSTS.length
    ? BURSTS.map(b => `<option value="${esc(b.path)}" ${BASE.burst_pick === b.path ? 'selected' : ''}>${esc(b.name)} — ${b.frames} ${plural(b.frames,'кадр','кадра','кадров')}, ${b.mb} МБ (${esc(b.where)})</option>`).join('')
    : '<option value="">— архивы не найдены, укажите путь вручную ниже —</option>';

  const slidersHtml = getMainSliders().map(s => {
    const raw = BASE[s.id];
    const val = (raw === '' || raw === null || raw === undefined || !Number.isFinite(Number(raw))) ? s.default : Number(raw);
    const mod = Math.abs(val - s.default) > 1e-6;
    const isSweep = SWEEP.target === 'main' && SWEEP.key === s.id;
    return `
      <div class="ctrl ${mod ? 'modified' : ''} ${isSweep ? 'sweep-selected' : ''}" id="ctrl_main_${s.id}">
        <div class="ctrl-head">
          <div>
            <div class="ctrl-label">${esc(s.title_ru)} (${esc(s.flag)})</div>
            <div class="ctrl-meta"><span class="tag-pill">${esc(s.target)}</span><span class="ctrl-key">${esc(s.title_en)} (${s.min}..${s.max}, дефолт ${s.default})</span></div>
          </div>
          <div class="ctrl-actions">
            <button class="sweep-btn ${isSweep ? 'active' : ''}" title="Выбрать для автотеста" onclick="selectSweep('main', '${s.id}')">🧪</button>
            <button class="reset-btn" title="Сбросить к ${s.default}" onclick="setMainSliderVal('${s.id}', ${s.default}, true)">↺</button>
          </div>
        </div>
        <div class="slider-row">
          <input type="range" min="${s.min}" max="${s.max}" step="${s.step}" value="${val}"
            oninput="setMainSliderVal('${s.id}', this.value, false)">
          <input type="number" class="num-box" min="${s.min}" max="${s.max}" step="${s.step}" value="${val}"
            onchange="setMainSliderVal('${s.id}', this.value, true)">
        </div>
      </div>`;
  }).join('');

  box.innerHTML = `
    <div class="group-title">Источник бёрста</div>
    <div class="ctrl">
      <label class="ctrl-label">Найденные бёрсты</label>
      <div style="margin-top:6px"><select id="base_burst_pick" onchange="BASE.burst_pick=this.value;saveState()">${burstOptions}</select></div>
      <label class="ctrl-label" style="display:block;margin-top:10px">…или путь вручную (пусто = папка burst/)</label>
      <div style="margin-top:5px"><input type="text" id="base_burst" value="${esc(BASE.burst)}" placeholder="burst/ или путь к .zip" oninput="BASE.burst=this.value;saveState()"></div>
      <label class="ctrl-label" style="display:block;margin-top:10px">Папка результатов (-o)</label>
      <div style="margin-top:5px"><input type="text" id="base_out" value="${esc(BASE.out)}" oninput="BASE.out=this.value;saveState()"></div>
    </div>

    <div class="group-title">Основные ползунки камеры (автоматически из preferences.xml)</div>
    <div class="grid-2">${slidersHtml}</div>

    <div class="group-title">Базовые параметры запуска</div>
    <div class="grid-2">
      <div class="ctrl">
        <div class="ctrl-label">Выравнивание (--motion)</div>
        <div style="margin-top:6px"><select onchange="BASE.motion=this.value;saveState()">
          ${['halide','flownet','off'].map(m => `<option value="${m}" ${BASE.motion===m?'selected':''}>${m}</option>`).join('')}
        </select></div>
      </div>
      <div class="ctrl">
        <div class="ctrl-label">CFA-паттерн (--cfa)</div>
        <div style="margin-top:6px"><select onchange="BASE.cfa=this.value;saveState()">
          <option value="" ${BASE.cfa===''?'selected':''}>Авто из EXIF</option>
          <option value="0" ${BASE.cfa==='0'?'selected':''}>0 — RGGB</option>
          <option value="1" ${BASE.cfa==='1'?'selected':''}>1 — GRBG</option>
          <option value="2" ${BASE.cfa==='2'?'selected':''}>2 — GBRG</option>
          <option value="3" ${BASE.cfa==='3'?'selected':''}>3 — BGGR</option>
        </select></div>
      </div>
      <div class="ctrl">
        <div class="ctrl-label">Поворот (--rotation)</div>
        <div style="margin-top:6px"><select onchange="BASE.rotation=this.value;saveState()">
          <option value="" ${BASE.rotation===''?'selected':''}>Без поворота</option>
          ${['0','90','180','270'].map(r => `<option value="${r}" ${BASE.rotation===r?'selected':''}>${r}°</option>`).join('')}
        </select></div>
      </div>
    </div>

    <div class="group-title">Модель шума и опции</div>
    <div class="grid-2">
      <div class="ctrl">
        <div class="ctrl-label">Шум S / O (--noise)</div>
        <div style="display:flex;gap:6px;margin-top:6px">
          <input type="text" value="${esc(BASE.noise_s)}" placeholder="S (из EXIF)" oninput="BASE.noise_s=this.value;saveState()">
          <input type="text" value="${esc(BASE.noise_o)}" placeholder="O (из EXIF)" oninput="BASE.noise_o=this.value;saveState()">
        </div>
      </div>
      <div class="ctrl">
        <div class="ctrl-label">Индекс NoiseProfile</div>
        <div style="margin-top:6px"><input type="text" value="${esc(BASE.noise_profile_occurrence)}" placeholder="авто (или 0 / 1)" oninput="BASE.noise_profile_occurrence=this.value;saveState()"></div>
      </div>
    </div>

    <div class="grid-2">
      ${renderBoolCard('Откл. адаптивный шум (--fixed-noise)', BASE.fixed_noise, "BASE.fixed_noise=this.checked;saveState()")}
      ${renderBoolCard('HDR Gain Map (--gainmap)', BASE.gainmap, "BASE.gainmap=this.checked;saveState()")}
      ${renderBoolCard('Сохранять _work (--keep-intermediate)', BASE.keep_intermediate, "BASE.keep_intermediate=this.checked;saveState()")}
    </div>

    <div class="group-title">Ручные дополнения (опционально)</div>
    <div class="ctrl">
      <label class="ctrl-label">Доп. строки для esd4d tunables и путь --build</label>
      <textarea style="margin-top:6px;min-height:58px;font-family:var(--mono);font-size:12px" placeholder="key=value" oninput="BASE.tunables=this.value;saveState()">${esc(BASE.tunables)}</textarea>
      <input type="text" style="margin-top:6px" value="${esc(BASE.build)}" placeholder="Каталог сборки (пусто = build/esd4d)" oninput="BASE.build=this.value;saveState()">
    </div>
  `;
}

function renderBoolCard(label, checked, onchangeJs) {
  return `
    <div class="ctrl" style="display:flex;justify-content:space-between;align-items:center;gap:10px">
      <div class="ctrl-label">${label}</div>
      <label class="switch"><input type="checkbox" ${checked ? 'checked' : ''} onchange="${onchangeJs}"><span class="slider-sw"></span></label>
    </div>`;
}

function renderActiveTab() {
  const box = document.getElementById('tab_body');
  const q = document.getElementById('search').value.trim().toLowerCase();

  if (activeTab === '__io__' && !q && !onlyModified) {
    renderIOTab(box);
    return;
  }

  let list = SCHEMA.fields;
  if (q || onlyModified) {
    list = list.filter(f => {
      if (onlyModified && !(f.key in VALUES)) return false;
      if (q) {
        const hay = `${f.title} ${f.name} ${f.key} ${f.category} ${f.description}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  } else {
    list = list.filter(f => fieldTabId(f.category) === activeTab);
  }

  if (!list.length) {
    box.innerHTML = `<div class="empty-preview">${SCHEMA.fields.length ? 'Ничего не найдено по фильтру' : 'Схема настроек ещё не загружена'}</div>`;
    return;
  }

  const sections = {};
  for (const f of list) {
    const sec = `${f.category} · ${f.group}`;
    (sections[sec] = sections[sec] || []).push(f);
  }

  let html = '';
  for (const [sec, items] of Object.entries(sections)) {
    html += `<div class="group-title">${esc(sec)}</div>`;
    for (const f of items) {
      const mod = f.key in VALUES;
      const val = mod ? VALUES[f.key] : f.default;
      const targetTag = f.target === 'esd4d' ? 'ESD4D' : 'POST';
      const isSweep = SWEEP.target === f.target && SWEEP.key === f.key;
      const canSweep = f.type !== 'FILE';
      const sweepBtn = canSweep
        ? `<button class="sweep-btn ${isSweep ? 'active' : ''}" title="Выбрать для автотеста" onclick="selectSweep('${f.target}', '${f.key}')">🧪</button>`
        : '';

      let controlHtml = '';
      if (f.type === 'BOOLEAN') {
        controlHtml = `<label class="switch"><input type="checkbox" ${val ? 'checked' : ''} onchange="onFieldChange('${f.key}', this.checked)"><span class="slider-sw"></span></label>`;
      } else if (f.type === 'CHOICE') {
        const opts = f.choices.map(c => `<option value="${esc(c.value)}" ${String(val)===String(c.value)?'selected':''}>${esc(c.label)} (${esc(c.value)})</option>`).join('');
        controlHtml = `<div style="margin-top:8px"><select onchange="onFieldChange('${f.key}', this.value)">${opts}</select></div>`;
      } else if (f.type === 'INTEGER' || f.type === 'DECIMAL') {
        controlHtml = `
          <div class="slider-row">
            <input type="range" min="${f.min}" max="${f.max}" step="${f.step}" value="${val}"
              oninput="onSliderInput('${f.key}', this.value)">
            <input type="number" class="num-box" min="${f.min}" max="${f.max}" step="${f.step}" value="${val}"
              onchange="onFieldChange('${f.key}', this.value)">
          </div>`;
      } else {
        controlHtml = `<div style="margin-top:8px"><input type="text" value="${esc(val)}" placeholder="Путь к файлу..." onchange="onFieldChange('${f.key}', this.value)"></div>`;
      }

      if (f.type === 'BOOLEAN') {
        html += `
          <div class="ctrl ${mod ? 'modified' : ''} ${isSweep ? 'sweep-selected' : ''}" data-key="${f.key}">
            <div class="ctrl-head">
              <div>
                <div class="ctrl-label">${esc(f.title)}</div>
                <div class="ctrl-meta"><span class="tag-pill">${targetTag}</span><span class="ctrl-key">${esc(f.key)}</span></div>
              </div>
              <div class="ctrl-actions">
                ${sweepBtn}
                <button class="reset-btn" title="Сбросить к ${esc(f.default)}" onclick="resetField('${f.key}')">↺</button>
                ${controlHtml}
              </div>
            </div>
            ${f.description ? `<p class="ctrl-desc">${esc(f.description)}</p>` : ''}
          </div>`;
      } else {
        html += `
          <div class="ctrl ${mod ? 'modified' : ''} ${isSweep ? 'sweep-selected' : ''}" data-key="${f.key}">
            <div class="ctrl-head">
              <div>
                <div class="ctrl-label">${esc(f.title)}</div>
                <div class="ctrl-meta"><span class="tag-pill">${targetTag}</span><span class="ctrl-key">${esc(f.key)}</span></div>
              </div>
              <div class="ctrl-actions">
                ${sweepBtn}
                <button class="reset-btn" title="Сбросить к ${esc(f.default)}" onclick="resetField('${f.key}')">↺</button>
              </div>
            </div>
            ${controlHtml}
            ${f.description ? `<p class="ctrl-desc">${esc(f.description)}</p>` : ''}
          </div>`;
      }
    }
  }
  box.innerHTML = html;
}

function getField(key) { return SCHEMA.fields.find(f => f.key === key); }
function onSliderInput(key, val) {
  const f = getField(key);
  if (f) setFieldVal(key, val, f);
}
function onFieldChange(key, val) {
  const f = getField(key);
  if (f) setFieldVal(key, val, f);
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
function refreshSchema() { loadSchema(true); }

async function loadBursts() {
  try {
    BURSTS = await (await fetch('/api/bursts')).json();
    if (BURSTS.length && (!BASE.burst_pick || !BURSTS.some(b => b.path === BASE.burst_pick))) {
      BASE.burst_pick = BURSTS[0].path;
    }
  } catch (e) {}
}

function collectPayload() {
  const esd4d_tunables = {};
  const post_prefs = {};
  for (const [key, val] of Object.entries(VALUES)) {
    const f = getField(key);
    if (!f) continue;
    let strVal = String(val);
    if (f.type === 'BOOLEAN') strVal = val ? 'true' : 'false';
    if (f.target === 'esd4d') esd4d_tunables[key] = strVal;
    else post_prefs[key] = strVal;
  }
  const payload = {
    burst: BASE.burst || BASE.burst_pick,
    out: BASE.out, motion: BASE.motion,
    cfa: BASE.cfa, rotation: BASE.rotation,
    noise_s: BASE.noise_s, noise_o: BASE.noise_o,
    noise_profile_occurrence: BASE.noise_profile_occurrence,
    fixed_noise: BASE.fixed_noise, gainmap: BASE.gainmap,
    keep_intermediate: BASE.keep_intermediate,
    tunables: BASE.tunables, build: BASE.build,
    esd4d_tunables, post_prefs
  };
  for (const s of getMainSliders()) {
    payload[s.id] = BASE[s.id];
  }
  return payload;
}

function setButtonsBusy(isBusy) {
  busy = isBusy;
  document.getElementById('run').disabled = isBusy;
  const swBtn = document.getElementById('run_sweep');
  if (swBtn) swBtn.disabled = isBusy;
}

async function startJob(payload) {
  if (busy) return;
  setButtonsBusy(true);
  const st = document.getElementById('status');
  st.className = '';
  st.textContent = 'Запуск…';
  document.getElementById('log').textContent = '';
  document.getElementById('cmd').textContent = '…';

  let j;
  try {
    const r = await fetch('/api/run', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    j = await r.json();
  } catch (e) { j = { ok: false, error: String(e) }; }

  if (!j.ok) {
    st.className = 'err';
    st.textContent = 'Ошибка: ' + j.error;
    document.getElementById('cmd').textContent = '—';
    setButtonsBusy(false);
    return;
  }
  document.getElementById('cmd').textContent = j.cmd;
  poll();
}

function runPipeline() {
  startJob(collectPayload());
}

function runSweep() {
  const desc = getSweepDescriptor();
  if (!desc) return;
  const values = computeSweepValues(desc);
  if (!values.length) {
    alert('Не удалось сформировать список тестовых значений');
    return;
  }
  const payload = collectPayload();
  payload.sweep = {
    target: desc.target,
    key: desc.key,
    name: desc.name,
    values
  };
  startJob(payload);
}

async function poll() {
  let s;
  try { s = await (await fetch('/api/status')).json(); }
  catch (e) { setTimeout(poll, 1000); return; }

  const logEl = document.getElementById('log');
  logEl.textContent = s.log || '(пусто)';
  logEl.scrollTop = logEl.scrollHeight;

  const st = document.getElementById('status');
  if (s.running) {
    st.className = '';
    st.textContent = `Обработка… ${s.elapsed_s} с`;
    setTimeout(poll, 700);
    return;
  }
  if (s.code === 0) {
    st.className = 'ok';
    st.textContent = `Готово за ${s.elapsed_s} с`;
    if (s.sweep) showSweepResults(s.sweep);
    else showResults(s.files, s.exif);
  } else {
    st.className = 'err';
    st.textContent = `Ошибка (код ${s.code})`;
  }
  setButtonsBusy(false);
}

function showExif(exifText) {
  const exifPanel = document.getElementById('exif_panel');
  const exifBox = document.getElementById('exif_box');
  if (exifText) {
    exifBox.textContent = exifText;
    exifPanel.style.display = 'block';
  } else {
    exifPanel.style.display = 'none';
  }
}

function showResults(files, exifText) {
  const box = document.getElementById('results');
  box.innerHTML = '';
  showExif(exifText);
  if (!files || !files.length) {
    box.innerHTML = '<div class="empty-preview">Выходные файлы не найдены</div>';
    return;
  }
  const links = document.createElement('div');
  links.className = 'file-links';
  for (const f of files) {
    const url = '/api/file?n=' + encodeURIComponent(f) + '&t=' + Date.now();
    if (/\.(jpe?g|png)$/i.test(f)) {
      const img = document.createElement('img');
      img.className = 'preview-img';
      img.src = url;
      img.title = 'Нажмите, чтобы открыть в новой вкладке в полном размере';
      img.onclick = () => window.open(url, '_blank');
      box.appendChild(img);
    }
    const a = document.createElement('a');
    a.className = 'file-chip';
    a.href = url; a.download = f;
    a.textContent = '⬇ ' + f;
    links.appendChild(a);
  }
  box.appendChild(links);
}

function showSweepResults(sweep) {
  const box = document.getElementById('results');
  box.innerHTML = '';
  const items = sweep.items || [];
  if (!items.length) {
    showExif('');
    box.innerHTML = '<div class="empty-preview">Результаты автотеста не найдены</div>';
    return;
  }

  showExif(items[0].exif || '');

  const folderEl = document.createElement('div');
  folderEl.className = 'sweep-folder';
  folderEl.textContent = `📁 ${sweep.folder} (${items.length} фото)`;
  box.appendChild(folderEl);

  const grid = document.createElement('div');
  grid.className = 'sweep-grid';
  for (const item of items) {
    const url = '/api/file?n=' + encodeURIComponent(item.rel_path) + '&t=' + Date.now();
    const card = document.createElement('div');
    card.className = 'sweep-card';

    const img = document.createElement('img');
    img.src = url;
    img.title = `${sweep.name} = ${item.value} (клик — открыть в полном размере)`;
    img.onclick = () => window.open(url, '_blank');
    card.appendChild(img);

    const foot = document.createElement('div');
    foot.className = 'sweep-card-foot';

    const valSpan = document.createElement('span');
    valSpan.className = 'sweep-card-val';
    valSpan.textContent = `${sweep.name} = ${item.value}`;
    foot.appendChild(valSpan);

    const btns = document.createElement('div');
    btns.className = 'sweep-card-btns';

    const exifBtn = document.createElement('button');
    exifBtn.className = 'sweep-mini-btn';
    exifBtn.textContent = 'EXIF';
    exifBtn.title = 'Показать EXIF этого варианта';
    exifBtn.onclick = () => showExif(item.exif || '');
    btns.appendChild(exifBtn);

    const dl = document.createElement('a');
    dl.className = 'sweep-mini-btn';
    dl.href = url;
    dl.download = item.file;
    dl.textContent = '⬇';
    dl.title = item.file;
    btns.appendChild(dl);

    foot.appendChild(btns);
    card.appendChild(foot);
    grid.appendChild(card);
  }
  box.appendChild(grid);
}

(async function init() {
  await loadState();
  await refreshPresetsList();
  await loadBursts();
  await loadSchema(false);
})();