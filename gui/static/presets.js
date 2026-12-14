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

function onExportSectionChange() {
  for (const id of ['exp_sec_tunable', 'exp_sec_settings', 'exp_sec_per_lens', 'exp_sec_noise']) {
    const el = document.getElementById(id);
    if (el) BASE[id] = Boolean(el.checked);
  }
  saveState();
}

function getSelectedExportSections() {
  const sections = [];
  if (document.getElementById('exp_sec_tunable')?.checked) sections.push('tunable');
  if (document.getElementById('exp_sec_settings')?.checked) sections.push('settings');
  if (document.getElementById('exp_sec_per_lens')?.checked) sections.push('per_lens');
  if (document.getElementById('exp_sec_noise')?.checked) sections.push('noise_model');
  return sections;
}

async function exportPhoneBackup() {
  const sections = getSelectedExportSections();
  if (!sections.length) {
    alert('Отметьте хотя бы одну секцию для экспорта (Tunable, Settings, Per-lens или Noise)');
    return;
  }
  const name = document.getElementById('preset_name').value.trim() ||
               document.getElementById('preset_select').value || '';
  try {
    const r = await fetch('/api/phone/export', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, VALUES, BASE, sections })
    });
    const j = await r.json();
    if (!j.ok) { alert('Ошибка экспорта: ' + j.error); return; }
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
    // Only overwrite VALUES if tunable_settings was actually present in the file
    if (j.has_tunables && j.VALUES !== null) {
      VALUES = j.VALUES;
    }
    // Only update BASE keys that were present in the imported sections
    if (j.BASE && Object.keys(j.BASE).length) {
      BASE = { ...BASE, ...j.BASE };
    }
    saveState();
    updateModCount();
    renderActiveTab();
    renderSweepPanel();
    const st = document.getElementById('status');
    st.className = 'ok';
    const secs = (j.sections || []).join(', ');
    st.textContent = `Импортирован ${file.name} [${secs}]`;
  } catch (e) {
    alert('Ошибка чтения JSON бэкапа: ' + e);
  }
}