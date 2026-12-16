const STORAGE_KEY = 'photon_replay_studio_v7';
const BASE_PRESET_KEYS = [
  'merge_strength', 'denoise_strength',
  'sharpness', 'saturation', 'contrast', 'shadows',
  'cfa', 'rotation', 'noise_s', 'noise_o', 'noise_profile_occurrence',
  'fixed_noise', 'gainmap', 'keep_intermediate', 'step_timeout', 'tunables'
];

let SCHEMA = { sha: '', source: '', fields: [], main_sliders: [], warnings: [] };
let BURSTS = [];
let PRESETS = [];
let VALUES = {};
let FAVORITES = [];
let BASE = {
  burst_pick: '', burst: '', out: 'out',
  merge_strength: 0, denoise_strength: 0,
  sharpness: 0.20, saturation: 1.0, contrast: 0.0, shadows: 0.0,
  cfa: '', rotation: '', noise_s: '', noise_o: '',
  noise_profile_occurrence: '', fixed_noise: false, gainmap: false,
  keep_intermediate: false, step_timeout: 90, tunables: '', build: '',
  exp_sec_tunable: true, exp_sec_settings: true, exp_sec_per_lens: false, exp_sec_noise: false
};
let UI = {
  lang: 'ru',
  viewMode: 'single',
  inspTab: 'exif',
  inspHeight: 220,
  inspCollapsed: false,
  expandedViewer: false,
  dockCollapsed: false,
  showHistogram: true,
};
let SWEEP = { target: null, key: null, min: '', max: '', count: 5, valuesText: '' };
let HISTORY = [];
let LAST_RUN = {
  out_dir: '', stem: '', burst_path: '', ref_jpg_name: '',
  files: [], exif: '', camera: null, sweep: null
};
let COMPARE = {
  slots: [],
  mode: 'grid',
  wipePos: 0.5,
  wipeA: 0,
  wipeB: 1,
};

let activeNav = '__STAND__';
let stageFilter = 'all';
let busy = false;
let schemaLoading = false;
let saveTimer = null;

function esc(s) {
  return String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function showToast(msg, level = 'info') {
  const box = document.getElementById('toast_box');
  if (!box) return;
  const cls = level === 'success' ? 'alert-success'
            : level === 'error' ? 'alert-error'
            : level === 'warning' ? 'alert-warning' : 'alert-info';
  const el = document.createElement('div');
  el.className = `alert ${cls} py-2 px-3.5 text-sm shadow-lg pointer-events-auto`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => { el.remove(); }, 2800);
}

async function copyToClipboard(text, okMsg) {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    showToast(okMsg || t('toast.copied_out'), 'success');
  } catch (e) {
    const ta = document.createElement('textarea');
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    ta.remove();
    showToast(okMsg || t('toast.copied_out'), 'success');
  }
}

async function openFolderPath(path) {
  if (!path) return;
  try {
    const r = await fetch('/api/open-folder', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path })
    });
    const j = await r.json();
    if (!j.ok) showToast(j.error || 'Error', 'error');
  } catch (e) {
    showToast(String(e), 'error');
  }
}

function flashSaved() {
  const el = document.getElementById('save_ind');
  if (!el) return;
  el.classList.remove('opacity-0');
  el.classList.add('opacity-100');
  clearTimeout(el._t);
  el._t = setTimeout(() => {
    el.classList.remove('opacity-100');
    el.classList.add('opacity-0');
  }, 1300);
}

function saveState() {
  const payload = {
    VALUES,
    BASE,
    activeTab: activeNav,
    FAVORITES,
    UI,
    SWEEP: { count: SWEEP.count }
  };
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(payload)); } catch (e) {}
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    try {
      await fetch('/api/state', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      flashSaved();
    } catch (e) {}
  }, 250);
}

function normalizeNavFromDisk(savedTab) {
  if (!savedTab || savedTab === '__ALL__' || savedTab === '__io__') return '__STAND__';
  if (savedTab === '__STAND__' || savedTab === '__FAV__' || savedTab === '__MOD__') return savedTab;
  if (savedTab.startsWith('cat:')) return savedTab;
  return '__STAND__';
}

async function loadState() {
  let loaded = false;
  try {
    const r = await fetch('/api/state');
    const disk = await r.json();
    if (disk && (disk.VALUES || disk.BASE)) {
      if (disk.VALUES) VALUES = disk.VALUES;
      if (disk.BASE) BASE = { ...BASE, ...disk.BASE };
      activeNav = normalizeNavFromDisk(disk.activeTab);
      if (Array.isArray(disk.FAVORITES)) FAVORITES = disk.FAVORITES;
      if (disk.UI && typeof disk.UI === 'object') UI = { ...UI, ...disk.UI };
      if (disk.SWEEP && Number.isFinite(Number(disk.SWEEP.count))) {
        SWEEP.count = Math.max(2, Math.min(30, Math.round(Number(disk.SWEEP.count))));
      }
      loaded = true;
    }
  } catch (e) {}
  if (!loaded) {
    try {
      const s = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}');
      if (s.VALUES) VALUES = s.VALUES;
      if (s.BASE) BASE = { ...BASE, ...s.BASE };
      activeNav = normalizeNavFromDisk(s.activeTab);
      if (Array.isArray(s.FAVORITES)) FAVORITES = s.FAVORITES;
      if (s.UI && typeof s.UI === 'object') UI = { ...UI, ...s.UI };
      if (s.SWEEP && Number.isFinite(Number(s.SWEEP.count))) {
        SWEEP.count = Math.max(2, Math.min(30, Math.round(Number(s.SWEEP.count))));
      }
    } catch (e) {}
  }
  if (!['exif', 'log', 'cmd'].includes(UI.inspTab)) UI.inspTab = 'exif';
  applyI18n();
  syncAllStaticInputs();
  applyUiLayoutState();
}

function syncAllStaticInputs() {
  const mapChk = [
    ['exp_sec_tunable', BASE.exp_sec_tunable],
    ['exp_sec_settings', BASE.exp_sec_settings],
    ['exp_sec_per_lens', BASE.exp_sec_per_lens],
    ['exp_sec_noise', BASE.exp_sec_noise],
  ];
  for (const [id, v] of mapChk) {
    const el = document.getElementById(id);
    if (el) el.checked = Boolean(v);
  }
}

function setViewMode(mode) {
  UI.viewMode = mode;
  for (const m of ['single', 'compare', 'sweep', 'history']) {
    const el = document.getElementById('view_' + m);
    const tab = document.getElementById('vtab_' + m);
    if (el) el.classList.toggle('hidden', m !== mode);
    if (tab) tab.classList.toggle('tab-active', m === mode);
  }
  if (mode === 'compare' && typeof onEnterCompareView === 'function') onEnterCompareView();
  if (mode === 'single' && typeof singleZoomFit === 'function') setTimeout(() => singleZoomFit(false), 20);
  saveState();
}

function updateExpandButtons() {
  const expanded = document.body.classList.contains('viewer-expanded');
  const expIcon = document.getElementById('expand_viewer_icon');
  const expLbl = document.getElementById('expand_viewer_lbl');
  const expBtn = document.getElementById('btn_expand_viewer');
  if (expIcon) expIcon.innerHTML = icon(expanded ? 'minimize' : 'maximize');
  if (expLbl) expLbl.textContent = t(expanded ? 'dock.collapse' : 'dock.expand');
  if (expBtn) {
    expBtn.classList.toggle('btn-primary', expanded);
    expBtn.classList.toggle('btn-ghost', !expanded);
  }

  const dockHidden = document.body.classList.contains('dock-collapsed');
  const dIcon = document.getElementById('dock_toggle_icon');
  const dLbl = document.getElementById('dock_toggle_lbl');
  if (dIcon) dIcon.innerHTML = icon(dockHidden ? 'panelRightOpen' : 'panelRightClose');
  if (dLbl) dLbl.textContent = t(dockHidden ? 'top.dock_show' : 'top.dock_hide');
}

function toggleExpandedViewer(forceState = null) {
  const next = forceState !== null ? Boolean(forceState) : !document.body.classList.contains('viewer-expanded');
  if (next && document.body.classList.contains('dock-collapsed')) {
    document.body.classList.remove('dock-collapsed');
    UI.dockCollapsed = false;
  }
  document.body.classList.toggle('viewer-expanded', next);
  UI.expandedViewer = next;
  updateExpandButtons();
  if (typeof onViewportResized === 'function') setTimeout(onViewportResized, 30);
  saveState();
}

function toggleRightDock(forceState = null) {
  const next = forceState !== null ? Boolean(forceState) : !document.body.classList.contains('dock-collapsed');
  if (next && document.body.classList.contains('viewer-expanded')) {
    document.body.classList.remove('viewer-expanded');
    UI.expandedViewer = false;
  }
  document.body.classList.toggle('dock-collapsed', next);
  UI.dockCollapsed = next;
  updateExpandButtons();
  if (typeof onViewportResized === 'function') setTimeout(onViewportResized, 30);
  saveState();
}

function setInspectorTab(tab) {
  UI.inspTab = tab;
  for (const tKey of ['exif', 'log', 'cmd']) {
    const pane = document.getElementById('insp_' + tKey);
    const btn = document.getElementById('itab_' + tKey);
    if (pane) pane.classList.toggle('hidden', tKey !== tab);
    if (btn) btn.classList.toggle('tab-active', tKey === tab);
  }
  if (UI.inspCollapsed) toggleInspectorCollapse(false);
  saveState();
}

function toggleInspectorCollapse(forceState = null) {
  const next = forceState !== null ? Boolean(forceState) : !UI.inspCollapsed;
  UI.inspCollapsed = next;
  const panel = document.getElementById('inspector_panel');
  const iconEl = document.getElementById('insp_collapse_icon');
  if (panel) panel.classList.toggle('is-collapsed', next);
  if (iconEl) iconEl.innerHTML = icon(next ? 'chevronUp' : 'chevronDown');
  if (typeof onViewportResized === 'function') setTimeout(onViewportResized, 30);
  saveState();
}

function applyUiLayoutState() {
  setViewMode(UI.viewMode || 'single');
  setInspectorTab(UI.inspTab || 'exif');
  const panel = document.getElementById('inspector_panel');
  if (panel && UI.inspHeight) {
    panel.style.height = Math.max(100, Math.min(540, Number(UI.inspHeight))) + 'px';
  }
  if (UI.inspCollapsed) {
    if (panel) panel.classList.add('is-collapsed');
    const iconEl = document.getElementById('insp_collapse_icon');
    if (iconEl) iconEl.innerHTML = icon('chevronUp');
  }
  if (UI.dockCollapsed) document.body.classList.add('dock-collapsed');
  if (UI.expandedViewer) document.body.classList.add('viewer-expanded');
  updateExpandButtons();
}

function initInspectorResizer() {
  const resizer = document.getElementById('inspector_resizer');
  const panel = document.getElementById('inspector_panel');
  if (!resizer || !panel) return;
  resizer.addEventListener('mousedown', (e) => {
    e.preventDefault();
    if (UI.inspCollapsed) toggleInspectorCollapse(false);
    const startY = e.clientY;
    const startH = panel.getBoundingClientRect().height;
    const onMove = (mv) => {
      const nextH = Math.max(100, Math.min(window.innerHeight * 0.62, startH + (startY - mv.clientY)));
      panel.style.height = Math.round(nextH) + 'px';
      UI.inspHeight = Math.round(nextH);
      if (typeof onViewportResized === 'function') onViewportResized();
    };
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      saveState();
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  });
}

function renderSysMetrics(m, warn = false) {
  const box = document.getElementById('sys_metrics_box');
  const cpuRamEl = document.getElementById('sys_cpu_ram');
  const vramRow = document.getElementById('sys_vram_row');
  const vramEl = document.getElementById('sys_vram');
  if (!box || !cpuRamEl) return;

  if (m) {
    const cpuTxt = m.cpu_pct !== null && m.cpu_pct !== undefined ? `${m.cpu_pct}%` : '—';
    const ramTxt = (m.ram_used_gb !== null && m.ram_total_gb !== null)
      ? `${m.ram_used_gb}/${m.ram_total_gb}G`
      : '—';
    cpuRamEl.textContent = `CPU ${cpuTxt} · RAM ${ramTxt}`;

    if (vramRow && vramEl) {
      if (m.vram_used_gb !== null && m.vram_total_gb !== null) {
        vramRow.classList.remove('hidden');
        vramRow.classList.add('flex');
        vramEl.textContent = `VRAM ${m.vram_used_gb}/${m.vram_total_gb}G`;
        vramEl.title = m.gpu_name || '';
      } else {
        vramRow.classList.add('hidden');
        vramRow.classList.remove('flex');
      }
    }
  }

  box.classList.toggle('text-warning', Boolean(warn));
  box.classList.toggle('bg-warning/10', Boolean(warn));
  box.classList.toggle('text-base-content/85', !warn);
  box.title = warn ? t('sys.hw_warn_tip') : '';
}

async function refreshSysInfo() {
  if (busy) return;
  try {
    const m = await (await fetch('/api/sysinfo')).json();
    renderSysMetrics(m, document.getElementById('sys_metrics_box')?.classList.contains('text-warning'));
  } catch (e) {}
}

function getMainSliders() {
  return (SCHEMA.main_sliders && SCHEMA.main_sliders.length) ? SCHEMA.main_sliders : [];
}

function getSliderDisplayTitle(s) {
  if (getLang() === 'en') {
    return s.title_en || t('slider.' + s.id);
  }
  const tr = t('slider.' + s.id);
  return tr !== 'slider.' + s.id ? tr : (s.title_ru || s.title_en || s.id);
}

function isMainSliderModified(s) {
  const raw = BASE[s.id];
  const val = (raw === '' || raw === null || raw === undefined || !Number.isFinite(Number(raw))) ? s.default : Number(raw);
  return Math.abs(val - s.default) > 1e-6;
}

function getField(key) {
  return SCHEMA.fields.find(f => f.key === key);
}

function getSchemaCategories() {
  let pool = SCHEMA.fields || [];
  if (stageFilter !== 'all') {
    pool = pool.filter(f => f.target === stageFilter);
  }
  const seen = new Map();
  for (const f of pool) {
    const cat = f.category || 'General';
    if (!seen.has(cat)) {
      seen.set(cat, { name: cat, total: 0, modCount: 0 });
    }
    const entry = seen.get(cat);
    entry.total += 1;
    if (f.key in VALUES) entry.modCount += 1;
  }
  return Array.from(seen.values());
}

function updateModCount() {
  if (typeof renderNavRail === 'function') renderNavRail();
}

function toggleFavorite(key) {
  const idx = FAVORITES.indexOf(key);
  if (idx >= 0) FAVORITES.splice(idx, 1);
  else FAVORITES.push(key);
  saveState();
  updateModCount();
  if (typeof renderMainCanvas === 'function') renderMainCanvas();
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

  const row = document.querySelector(`.ctrl-row[data-key="${key}"]`);
  if (row) {
    row.classList.toggle('is-modified', key in VALUES);
    const rng = row.querySelector('input[type=range]');
    const num = row.querySelector('input[type=number]');
    if (rng && document.activeElement !== rng) rng.value = val;
    if (num && document.activeElement !== num) num.value = val;
  }
  if (SWEEP.key === key && typeof renderSweepPanel === 'function') renderSweepPanel();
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
  const row = document.getElementById('ctrl_main_' + id);
  if (row) {
    row.classList.toggle('is-modified', isMainSliderModified(s));
    const rng = row.querySelector('input[type=range]');
    const box = row.querySelector('input[type=number]');
    if (rng && document.activeElement !== rng) rng.value = num;
    if (box && document.activeElement !== box) box.value = num;
  }
  if (SWEEP.key === id && typeof renderSweepPanel === 'function') renderSweepPanel();
  if (commitRender && typeof renderMainCanvas === 'function') renderMainCanvas();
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
  if (typeof renderMainCanvas === 'function') renderMainCanvas();
  if (SWEEP.key === key && typeof renderSweepPanel === 'function') renderSweepPanel();
}

function resetAllTunables() {
  VALUES = {};
  for (const s of getMainSliders()) {
    BASE[s.id] = s.default;
  }
  BASE.cfa = '';
  BASE.rotation = '';
  BASE.fixed_noise = false;
  BASE.noise_s = '';
  BASE.noise_o = '';
  BASE.noise_profile_occurrence = '';
  saveState();
  syncAllStaticInputs();
  updateModCount();
  if (typeof renderMainCanvas === 'function') renderMainCanvas();
  if (typeof renderSweepPanel === 'function') renderSweepPanel();
  showToast(t('toast.reset_done'), 'info');
}

function onSearchInput() {
  const q = document.getElementById('search')?.value || '';
  const clr = document.getElementById('search_clear');
  if (clr) clr.classList.toggle('hidden', !q);
  if (typeof renderMainCanvas === 'function') renderMainCanvas();
}

function clearSearch() {
  const inp = document.getElementById('search');
  if (inp) inp.value = '';
  onSearchInput();
}

function setStageFilter(stage) {
  stageFilter = stage;
  for (const s of ['all', 'esd4d', 'post']) {
    const btn = document.getElementById('st_' + s);
    if (btn) {
      btn.className = 'btn btn-sm join-item ' + (s === stage ? 'btn-primary' : 'btn-ghost border border-base-content/20');
    }
  }
  updateModCount();
  if (typeof renderMainCanvas === 'function') renderMainCanvas();
}

function updateSchemaBadgeText() {
  const badge = document.getElementById('schema_badge');
  const dot = document.getElementById('schema_dot');
  if (!badge) return;

  if (schemaLoading) {
    badge.textContent = t('top.schema_updating');
    if (dot) dot.className = 'w-2 h-2 rounded-full bg-info animate-pulse shrink-0';
    return;
  }

  if (SCHEMA.fields && SCHEMA.fields.length) {
    const shaLabel = SCHEMA.sha ? SCHEMA.sha.slice(0, 7) : 'cache';
    badge.textContent = `Photon ${shaLabel} · ${SCHEMA.fields.length}`;
    badge.title = `${getMainSliders().length} + ${SCHEMA.fields.length} (${SCHEMA.source})${SCHEMA.warning ? ' · ' + SCHEMA.warning : ''}`;
    if (dot) {
      dot.className = 'w-2 h-2 rounded-full shrink-0 ' + (SCHEMA.warning ? 'bg-warning' : 'bg-success');
    }
  } else {
    badge.textContent = SCHEMA.error ? t('top.schema_error') : t('top.schema_none');
    badge.title = SCHEMA.error || '';
    if (dot) dot.className = 'w-2 h-2 rounded-full bg-error shrink-0';
  }
}

function setSchemaBtnBusy(isBusy, flashCls = '') {
  schemaLoading = isBusy;
  const btn = document.getElementById('btn_refresh_schema');
  const ic = document.getElementById('schema_btn_icon');
  const lbl = document.getElementById('schema_btn_lbl');
  if (btn) {
    btn.disabled = isBusy;
    btn.className = 'btn btn-sm border gap-1.5 w-28 justify-center shrink-0 ' + (
      flashCls || 'btn-ghost border-base-content/20'
    );
  }
  if (ic) ic.classList.toggle('animate-spin', isBusy);
  if (lbl) lbl.textContent = t(isBusy ? 'top.schema_updating' : 'top.refresh_schema');
}

async function loadSchema(refresh = false) {
  setSchemaBtnBusy(true);
  updateSchemaBadgeText();
  let flashCls = '';
  try {
    const r = await fetch(refresh ? '/api/schema/refresh' : '/api/schema', { method: refresh ? 'POST' : 'GET' });
    SCHEMA = await r.json();

    for (const s of getMainSliders()) {
      if (BASE[s.id] === undefined || BASE[s.id] === '' || BASE[s.id] === null) {
        BASE[s.id] = s.default;
      }
    }

    const warns = (SCHEMA.warnings || []).concat(SCHEMA.warning ? [SCHEMA.warning] : []);
    const warnBtn = document.getElementById('btn_schema_warn');
    const warnCnt = document.getElementById('warn_count');
    const warnList = document.getElementById('schema_warnings_list');
    if (warnBtn && warnCnt && warnList) {
      warnBtn.classList.toggle('hidden', warns.length === 0);
      warnCnt.textContent = String(warns.length);
      warnList.innerHTML = warns.map(w => `<li>${esc(w)}</li>`).join('');
    }

    if (SCHEMA.fields && SCHEMA.fields.length) {
      if (refresh) {
        if (SCHEMA.warning) {
          showToast(t('top.schema_toast_err', { err: SCHEMA.warning }), 'warning');
          flashCls = 'btn-warning btn-soft';
        } else {
          const shaShort = SCHEMA.sha ? SCHEMA.sha.slice(0, 7) : 'local';
          showToast(t('top.schema_toast_ok', { sha: shaShort, n: SCHEMA.fields.length, src: SCHEMA.source }), 'success');
          flashCls = 'btn-success btn-soft';
        }
      }
    } else if (refresh) {
      showToast(t('top.schema_toast_err', { err: SCHEMA.error || t('top.schema_none') }), 'error');
      flashCls = 'btn-error btn-soft';
    }
  } catch (e) {
    SCHEMA = { sha: '', source: 'error', fields: [], main_sliders: getMainSliders(), warnings: [], error: String(e) };
    if (refresh) {
      showToast(t('top.schema_toast_err', { err: String(e) }), 'error');
      flashCls = 'btn-error btn-soft';
    }
  } finally {
    setSchemaBtnBusy(false, flashCls);
    updateSchemaBadgeText();
    if (flashCls) {
      setTimeout(() => {
        if (!schemaLoading) setSchemaBtnBusy(false, '');
      }, 2200);
    }
  }
  updateModCount();
  if (typeof renderMainCanvas === 'function') renderMainCanvas();
  if (typeof renderSweepPanel === 'function') renderSweepPanel();
}

function refreshSchema() {
  if (!schemaLoading) loadSchema(true);
}

function getActiveBurstPath() {
  return (BASE.burst || BASE.burst_pick || '').trim();
}

function getActivePairedJpgInfo() {
  if (BASE.burst && BASE.burst.trim()) {
    const found = BURSTS.find(b => b.path === BASE.burst.trim());
    if (found?.ref_jpg_name) return found.ref_jpg_name;
    if (LAST_RUN.burst_path === BASE.burst.trim() && LAST_RUN.ref_jpg_name) return LAST_RUN.ref_jpg_name;
    if (BASE._picked_ref_jpg_name && BASE._picked_path === BASE.burst.trim()) return BASE._picked_ref_jpg_name;
  }
  const picked = BURSTS.find(b => b.path === BASE.burst_pick);
  return picked?.ref_jpg_name || null;
}

function refreshPairedJpgBadge() {
  const pill = document.getElementById('paired_jpg_pill');
  const txt = document.getElementById('paired_jpg_text');
  if (!pill || !txt) return;
  const jpgName = getActivePairedJpgInfo() || (LAST_RUN.burst_path === getActiveBurstPath() ? LAST_RUN.ref_jpg_name : null);
  if (jpgName) {
    txt.textContent = t('top.paired_jpg_found', { name: jpgName });
    txt.className = 'text-sm text-success font-medium truncate max-w-[180px]';
    pill.title = t('top.paired_jpg_found_tip', { name: jpgName });
  } else {
    txt.textContent = t('top.paired_jpg_none');
    txt.className = 'text-sm text-base-content/70';
    pill.title = t('top.paired_jpg_none_tip');
  }
}

function renderBurstsDropdown() {
  const sel = document.getElementById('top_burst_pick');
  if (!sel) return;
  const active = getActiveBurstPath();
  const list = [...BURSTS];
  if (BASE.burst && !list.some(b => b.path === BASE.burst)) {
    const fileName = BASE.burst.split(/[/\\]/).pop() || BASE.burst;
    list.unshift({
      path: BASE.burst,
      name: fileName,
      kind: 'custom',
      frames: 0,
      mb: '',
      where: '',
      ref_jpg_name: BASE._picked_ref_jpg_name || null,
    });
  }
  if (!list.length) {
    sel.innerHTML = `<option value="">${esc(t('top.burst_pick_title'))}</option>`;
    refreshPairedJpgBadge();
    return;
  }
  sel.innerHTML = list.map(b => {
    const meta = b.kind === 'custom'
      ? b.path
      : (b.kind === 'craw' ? `CRAW, ${b.mb} MB` : `${b.frames} f, ${b.mb} MB`);
    const jpgTag = b.ref_jpg_name ? ' [+JPG]' : '';
    const isSel = active === b.path || BASE.burst_pick === b.path;
    return `<option value="${esc(b.path)}" ${isSel ? 'selected' : ''}>${esc(b.name)}${jpgTag} — ${esc(meta)}</option>`;
  }).join('');
  refreshPairedJpgBadge();
}

function onBurstPickChange(val) {
  BASE.burst_pick = val;
  BASE.burst = '';
  saveState();
  refreshPairedJpgBadge();
}

async function loadBursts() {
  try {
    BURSTS = await (await fetch('/api/bursts')).json();
    if (BURSTS.length && !BASE.burst && (!BASE.burst_pick || !BURSTS.some(b => b.path === BASE.burst_pick))) {
      BASE.burst_pick = BURSTS[0].path;
    }
  } catch (e) {}
  renderBurstsDropdown();
}

async function pickBurstNative() {
  try {
    const r = await fetch('/api/pick-path', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind: 'burst', initial: getActiveBurstPath() })
    });
    const j = await r.json();
    if (!j.ok) {
      showToast(j.error || 'Dialog error', 'error');
      return;
    }
    if (j.cancelled || !j.path) return;
    BASE.burst = j.path;
    BASE.burst_pick = j.path;
    BASE._picked_path = j.path;
    BASE._picked_ref_jpg_name = j.ref_jpg_name || null;
    saveState();
    renderBurstsDropdown();
  } catch (e) {
    showToast(String(e), 'error');
  }
}

async function pickDirNative(targetField) {
  const initial = targetField === 'build' ? (BASE.build || '') : (BASE.out || '');
  try {
    const r = await fetch('/api/pick-path', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind: 'dir', initial })
    });
    const j = await r.json();
    if (!j.ok) {
      showToast(j.error || 'Dialog error', 'error');
      return;
    }
    if (j.cancelled || !j.path) return;
    if (targetField === 'build') {
      BASE.build = j.path;
    } else {
      BASE.out = j.path;
    }
    saveState();
    if (typeof renderMainCanvas === 'function') renderMainCanvas();
  } catch (e) {
    showToast(String(e), 'error');
  }
}

document.addEventListener('keydown', (e) => {
  const tag = (e.target?.tagName || '').toLowerCase();
  const typing = tag === 'input' || tag === 'textarea' || tag === 'select';
  if (e.key === 'Escape') {
    if (document.body.classList.contains('viewer-expanded')) {
      toggleExpandedViewer(false);
    }
    return;
  }
  if (typing) return;
  if (e.key === '/' || (e.ctrlKey && e.key.toLowerCase() === 'k')) {
    e.preventDefault();
    if (document.body.classList.contains('viewer-expanded')) toggleExpandedViewer(false);
    const s = document.getElementById('search');
    if (s) { s.focus(); s.select(); }
  } else if (e.key.toLowerCase() === 'f' && !e.ctrlKey && !e.metaKey) {
    e.preventDefault();
    toggleExpandedViewer();
  } else if (e.key.toLowerCase() === 'h' && !e.ctrlKey && !e.metaKey) {
    e.preventDefault();
    if (typeof toggleHistogram === 'function') toggleHistogram();
  }
});