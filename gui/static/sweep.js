function getSweepDescriptor() {
  if (!SWEEP.target || !SWEEP.key) return null;
  if (SWEEP.target === 'main') {
    const s = getMainSliders().find(x => x.id === SWEEP.key);
    if (!s) return null;
    const raw = BASE[s.id];
    const current = (raw === '' || raw === null || raw === undefined || !Number.isFinite(Number(raw))) ? s.default : Number(raw);
    return {
      target: 'main', key: s.id, name: s.id, title: getSliderDisplayTitle(s), stage: s.target,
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

function calculateSweepValuesFromRange(desc, lowVal, highVal, countVal) {
  if (!desc) return [];
  if (desc.type === 'BOOLEAN') return ['false', 'true'];
  if (desc.type === 'CHOICE') return (desc.choices || []).map(c => String(c.value));

  const min = Math.min(Number(lowVal), Number(highVal));
  const max = Math.max(Number(lowVal), Number(highVal));
  const count = Math.max(2, Math.min(30, Math.round(Number(countVal) || 5)));
  if (!(max > min)) return [String(min)];

  const total = max - min;
  const step = desc.step > 0 ? Number(desc.step) : (desc.type === 'INTEGER' ? 1 : total / 100.0);
  const decimals = desc.type === 'INTEGER'
    ? 0
    : Math.max(stepDecimals(step), stepDecimals(desc.default), stepDecimals(desc.min), stepDecimals(desc.max));

  const out = [];
  const seen = new Set();
  for (let i = 0; i < count; i++) {
    const rawT = min + (i / (count - 1)) * (max - min);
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

function parseSweepValuesText() {
  const raw = SWEEP.valuesText || '';
  return raw.split(',').map(s => s.trim()).filter(Boolean);
}

function updateSweepValuesInput(vals) {
  SWEEP.valuesText = vals.join(', ');
  const inp = document.getElementById('sweep_values_input');
  if (inp) inp.value = SWEEP.valuesText;
  updateSweepActionLabel(vals.length);
}

function onSweepValuesManualInput(text) {
  SWEEP.valuesText = text;
  const vals = parseSweepValuesText();
  updateSweepActionLabel(vals.length);
}

function updateSweepActionLabel(count) {
  const lbl = document.getElementById('run_sweep_lbl');
  if (lbl) lbl.textContent = t('sweep.run_btn', { n: count });
  const runBtn = document.getElementById('run_sweep');
  if (runBtn) runBtn.disabled = busy || count < 1;
}

function setSweepPreset(mode) {
  const desc = getSweepDescriptor();
  if (!desc || (desc.type !== 'INTEGER' && desc.type !== 'DECIMAL')) return;

  let minVal = desc.min;
  let maxVal = desc.max;
  const cur = Math.max(desc.min, Math.min(desc.max, Number.isFinite(Number(desc.current)) ? Number(desc.current) : Number(desc.default)));

  if (mode === 'around') {
    const span = (desc.max - desc.min) * 0.25;
    minVal = Math.max(desc.min, cur - span);
    maxVal = Math.min(desc.max, cur + span);
    if (desc.type === 'INTEGER') {
      minVal = Math.round(minVal);
      maxVal = Math.round(maxVal);
    }
  }

  SWEEP.min = minVal;
  SWEEP.max = maxVal;
  const minInp = document.getElementById('sweep_from');
  const maxInp = document.getElementById('sweep_to');
  if (minInp) minInp.value = minVal;
  if (maxInp) maxInp.value = maxVal;

  const vals = calculateSweepValuesFromRange(desc, minVal, maxVal, SWEEP.count);
  updateSweepValuesInput(vals);
}

function onSweepRangeInputsChange() {
  const desc = getSweepDescriptor();
  if (!desc) return;
  const fromEl = document.getElementById('sweep_from');
  const toEl = document.getElementById('sweep_to');
  const cntEl = document.getElementById('sweep_count');

  if (fromEl) SWEEP.min = fromEl.value;
  if (toEl) SWEEP.max = toEl.value;
  if (cntEl) {
    SWEEP.count = Math.max(2, Math.min(30, Math.round(Number(cntEl.value) || 5)));
    saveState(); // Saves count to disk immediately!
  }

  const vals = calculateSweepValuesFromRange(desc, SWEEP.min, SWEEP.max, SWEEP.count);
  updateSweepValuesInput(vals);
}

function selectSweep(target, key) {
  if (SWEEP.target === target && SWEEP.key === key) {
    clearSweep();
    return;
  }
  SWEEP.target = target;
  SWEEP.key = key;

  // Preserve user's configured count!
  SWEEP.count = Math.max(2, Math.min(30, Math.round(Number(SWEEP.count) || 5)));

  const desc = getSweepDescriptor();
  if (desc && (desc.type === 'INTEGER' || desc.type === 'DECIMAL')) {
    SWEEP.min = desc.min;
    SWEEP.max = desc.max;
    const vals = calculateSweepValuesFromRange(desc, SWEEP.min, SWEEP.max, SWEEP.count);
    SWEEP.valuesText = vals.join(', ');
  } else if (desc) {
    const vals = calculateSweepValuesFromRange(desc, 0, 1, 2);
    SWEEP.valuesText = vals.join(', ');
  }

  renderMainCanvas();
  renderSweepPanel();
}

function clearSweep() {
  SWEEP.target = null;
  SWEEP.key = null;
  SWEEP.valuesText = '';
  renderMainCanvas();
  renderSweepPanel();
}

function renderSweepPanel() {
  const panel = document.getElementById('sweep_panel');
  if (!panel) return;
  const desc = getSweepDescriptor();
  if (!desc) {
    panel.classList.add('hidden');
    return;
  }
  panel.classList.remove('hidden');
  document.getElementById('sweep_title').textContent = t('sweep.title', { title: desc.title });

  const isNumeric = desc.type === 'INTEGER' || desc.type === 'DECIMAL';
  const note = desc.stage === 'ESD4D' ? t('sweep.note_esd4d') : t('sweep.note_post');
  document.getElementById('sweep_meta').innerHTML =
    `<span class="badge badge-sm badge-ghost studio-mono">${esc(desc.stage)}</span>` +
    `<span class="studio-mono truncate">${esc(desc.name)} · ${esc(note)}</span>`;

  const ctrlBox = document.getElementById('sweep_controls');
  if (isNumeric) {
    ctrlBox.classList.remove('hidden');
    ctrlBox.innerHTML = `
      <div class="flex items-center justify-between gap-2 flex-wrap pb-1">
        <span class="text-sm font-medium text-base-content/80">${esc(t('sweep.range_pct', { min: desc.min, max: desc.max }))}</span>
        <div class="join">
          <button type="button" class="btn btn-xs join-item btn-ghost border border-base-content/20"
                  onclick="setSweepPreset('full')">${esc(t('sweep.preset_full'))}</button>
          <button type="button" class="btn btn-xs join-item btn-ghost border border-base-content/20"
                  onclick="setSweepPreset('around')">${esc(t('sweep.preset_around'))}</button>
        </div>
      </div>
      <div class="grid grid-cols-3 gap-2.5">
        <div>
          <label class="text-sm text-base-content/80 block mb-1">${esc(t('sweep.from'))}</label>
          <input type="number" id="sweep_from" class="input input-sm w-full bg-base-200 border-base-content/20 studio-mono text-sm"
                 step="${desc.step}" value="${SWEEP.min !== '' ? SWEEP.min : desc.min}" oninput="onSweepRangeInputsChange()">
        </div>
        <div>
          <label class="text-sm text-base-content/80 block mb-1">${esc(t('sweep.to'))}</label>
          <input type="number" id="sweep_to" class="input input-sm w-full bg-base-200 border-base-content/20 studio-mono text-sm"
                 step="${desc.step}" value="${SWEEP.max !== '' ? SWEEP.max : desc.max}" oninput="onSweepRangeInputsChange()">
        </div>
        <div>
          <label class="text-sm text-base-content/80 block mb-1">${esc(t('sweep.count'))}</label>
          <input type="number" id="sweep_count" class="input input-sm w-full bg-base-200 border-base-content/20 studio-mono text-sm"
                 min="2" max="30" step="1" value="${SWEEP.count}" oninput="onSweepRangeInputsChange()">
        </div>
      </div>`;
  } else {
    ctrlBox.classList.add('hidden');
    ctrlBox.innerHTML = '';
  }

  const inp = document.getElementById('sweep_values_input');
  if (inp) inp.value = SWEEP.valuesText;
  const vals = parseSweepValuesText();
  updateSweepActionLabel(vals.length);
}