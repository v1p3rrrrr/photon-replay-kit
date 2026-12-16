async function refreshPresetsList(selectName = '') {
  try {
    PRESETS = await (await fetch('/api/presets')).json();
  } catch (e) { PRESETS = []; }
  const sel = document.getElementById('preset_select');
  if (!sel) return;
  sel.innerHTML = '';
  const def = document.createElement('option');
  def.value = '';
  def.textContent = PRESETS.length ? t('sub.preset_select_none') : t('sub.preset_empty');
  sel.appendChild(def);
  for (const p of PRESETS) {
    const o = document.createElement('option');
    o.value = p.name;
    o.textContent = `${p.name} (${p.changes})`;
    if (selectName && p.name === selectName) o.selected = true;
    sel.appendChild(o);
  }
}

function openPresetSaveModal() {
  const selVal = document.getElementById('preset_select')?.value || '';
  const inp = document.getElementById('preset_name');
  if (inp) {
    inp.value = selVal;
  }
  document.getElementById('modal_preset_save')?.showModal();
  setTimeout(() => inp?.focus(), 30);
}

async function saveCurrentAsPreset() {
  const name = (document.getElementById('preset_name')?.value || '').trim();
  if (!name) {
    showToast(t('toast.preset_need_name'), 'warning');
    return;
  }
  const presetBase = {};
  for (const k of BASE_PRESET_KEYS) presetBase[k] = BASE[k];
  try {
    const r = await fetch('/api/presets/save', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, sha: SCHEMA.sha, VALUES, BASE: presetBase })
    });
    const j = await r.json();
    if (!j.ok) {
      showToast(j.error || 'Error', 'error');
      return;
    }
    await refreshPresetsList(j.name);
    document.getElementById('modal_preset_save')?.close();
    flashSaved();
    showToast(t('toast.preset_saved', { name: j.name }), 'success');
  } catch (e) {
    showToast(String(e), 'error');
  }
}

async function applySelectedPreset() {
  const name = document.getElementById('preset_select')?.value;
  if (!name) {
    showToast(t('toast.preset_pick'), 'warning');
    return;
  }
  try {
    const r = await fetch('/api/presets/load', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name })
    });
    const j = await r.json();
    if (!j.ok) {
      showToast(j.error || 'Error', 'error');
      return;
    }
    const p = j.preset;
    VALUES = p.VALUES ? { ...p.VALUES } : {};
    if (p.BASE) {
      for (const k of BASE_PRESET_KEYS) {
        if (k in p.BASE) BASE[k] = p.BASE[k];
      }
    }
    saveState();
    syncAllStaticInputs();
    updateModCount();
    renderMainCanvas();
    renderSweepPanel();
    showToast(t('toast.preset_loaded', { name }), 'success');
  } catch (e) {
    showToast(String(e), 'error');
  }
}

async function deleteSelectedPreset() {
  const name = document.getElementById('preset_select')?.value;
  if (!name) return;
  if (!confirm(t('toast.preset_confirm_del', { name }))) return;
  try {
    await fetch('/api/presets/delete', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name })
    });
    await refreshPresetsList();
    showToast(t('toast.preset_deleted', { name }), 'info');
  } catch (e) {
    showToast(String(e), 'error');
  }
}

function openPhoneBackupModal() {
  document.getElementById('modal_phone_backup')?.showModal();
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
    showToast(t('toast.phone_need_sec'), 'warning');
    return;
  }
  const name = document.getElementById('preset_select')?.value || '';
  try {
    const r = await fetch('/api/phone/export', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, VALUES, BASE, sections })
    });
    const j = await r.json();
    if (!j.ok) {
      showToast(j.error || 'Error', 'error');
      return;
    }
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
    document.getElementById('modal_phone_backup')?.close();
    showToast(t('toast.phone_exported', { file: j.filename }), 'success');
  } catch (e) {
    showToast(String(e), 'error');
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
    if (!j.ok) {
      showToast(j.error || 'Error', 'error');
      return;
    }
    if (j.has_tunables && j.VALUES !== null) {
      VALUES = j.VALUES;
    }
    if (j.BASE && Object.keys(j.BASE).length) {
      BASE = { ...BASE, ...j.BASE };
    }
    saveState();
    syncAllStaticInputs();
    updateModCount();
    renderMainCanvas();
    renderSweepPanel();
    document.getElementById('modal_phone_backup')?.close();
    const secs = (j.sections || []).join(', ');
    showToast(t('toast.phone_imported', { file: file.name, secs }), 'success');
  } catch (e) {
    showToast(String(e), 'error');
  }
}