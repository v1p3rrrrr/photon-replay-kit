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

function renderIOTab(box) {
  const burstOptions = BURSTS.length
    ? BURSTS.map(b => {
        const meta = b.kind === 'craw'
          ? `CRAW, ${b.mb} МБ`
          : `${b.frames} ${plural(b.frames,'кадр','кадра','кадров')}, ${b.mb} МБ`;
        return `<option value="${esc(b.path)}" ${BASE.burst_pick === b.path ? 'selected' : ''}>${esc(b.name)} — ${meta} (${esc(b.where)})</option>`;
      }).join('')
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
      <div style="margin-top:5px"><input type="text" id="base_burst" value="${esc(BASE.burst)}" placeholder="burst/ или путь к .craw / .zip" oninput="BASE.burst=this.value;saveState()"></div>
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