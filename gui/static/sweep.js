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