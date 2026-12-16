function selectNav(navId) {
  activeNav = navId;
  saveState();
  renderNavRail();
  renderMainCanvas();
  const sc = document.getElementById('center_scroll');
  if (sc) sc.scrollTop = 0;
}

function renderNavRail() {
  const nav = document.getElementById('nav_list');
  if (!nav) return;

  const mainModCount = getMainSliders().filter(isMainSliderModified).length;
  const favCount = FAVORITES.length;
  const tunModCount = Object.keys(VALUES).length;
  const cats = getSchemaCategories();

  if (activeNav.startsWith('cat:')) {
    const catName = activeNav.slice(4);
    if (!cats.some(c => c.name === catName)) {
      activeNav = '__STAND__';
    }
  }

  const navBtn = (id, label, count, badgeCls = 'badge-ghost', highlight = false) => {
    const active = activeNav === id;
    const cls = active
      ? 'bg-primary/15 text-primary font-semibold border border-primary/35'
      : 'text-base-content/85 hover:bg-base-100 border border-transparent';
    const badge = count > 0
      ? `<span class="badge badge-sm ${active ? 'badge-primary' : badgeCls}">${count}</span>`
      : '';
    return `
      <button type="button"
              class="w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg text-sm text-left transition-colors ${cls} ${highlight ? 'font-medium' : ''}"
              onclick="selectNav('${esc(id)}')">
        <span class="truncate">${esc(label)}</span>
        ${badge}
      </button>`;
  };

  let html = '';
  html += navBtn('__STAND__', t('nav.stand'), mainModCount, 'badge-primary', true);
  html += navBtn('__FAV__', t('nav.favorites'), favCount, 'badge-warning');
  html += navBtn('__MOD__', t('nav.modified'), tunModCount, 'badge-primary');

  html += `<div class="pt-3 pb-1 px-3 text-sm font-semibold uppercase tracking-wide text-base-content/55">${esc(t('nav.categories_hdr'))}</div>`;

  for (const c of cats) {
    html += navBtn('cat:' + c.name, c.name, c.modCount, 'badge-primary');
  }
  nav.innerHTML = html;
}

function renderMainSliders() {
  if (activeNav === '__STAND__') renderMainCanvas();
  renderNavRail();
}

function renderActiveTab() {
  renderNavRail();
  renderMainCanvas();
}

function renderMainCanvas() {
  const body = document.getElementById('center_body');
  if (!body) return;

  const q = (document.getElementById('search')?.value || '').trim();
  if (q) {
    renderSearchResultsView(body, q);
    return;
  }

  if (activeNav === '__STAND__') {
    renderStandView(body);
    return;
  }

  if (activeNav === '__FAV__') {
    const items = getFilteredPool().filter(f => FAVORITES.includes(f.key));
    renderPropertyGroupsView(body, t('nav.favorites'), items, t('tun.empty_fav'), true);
    return;
  }

  if (activeNav === '__MOD__') {
    const items = getFilteredPool().filter(f => f.key in VALUES);
    renderPropertyGroupsView(body, t('nav.modified'), items, t('tun.empty_mod'), true);
    return;
  }

  if (activeNav.startsWith('cat:')) {
    const catName = activeNav.slice(4);
    const items = getFilteredPool().filter(f => (f.category || 'General') === catName);
    renderPropertyGroupsView(body, catName, items, t('tun.empty_filter'), false);
    return;
  }

  renderStandView(body);
}

function getFilteredPool() {
  let pool = SCHEMA.fields || [];
  if (stageFilter !== 'all') {
    pool = pool.filter(f => f.target === stageFilter);
  }
  return pool;
}

function renderSearchResultsView(body, q) {
  const ql = q.toLowerCase();
  const items = getFilteredPool().filter(f => {
    const hay = `${f.title} ${f.name} ${f.key} ${f.category} ${f.group} ${f.description}`.toLowerCase();
    return hay.includes(ql);
  });
  renderPropertyGroupsView(
    body,
    t('nav.search_results', { q }),
    items,
    t('tun.empty_filter'),
    true
  );
}

function renderStandView(body) {
  const sliders = getMainSliders();
  const sliderRows = sliders.length
    ? sliders.map(s => {
        const raw = BASE[s.id];
        const val = (raw === '' || raw === null || raw === undefined || !Number.isFinite(Number(raw))) ? s.default : Number(raw);
        const mod = Math.abs(val - s.default) > 1e-6;
        const isSweep = SWEEP.target === 'main' && SWEEP.key === s.id;
        const title = getSliderDisplayTitle(s);
        return `
          <div id="ctrl_main_${s.id}"
               class="ctrl-row px-4 py-3 flex flex-wrap sm:flex-nowrap items-center justify-between gap-4 ${mod ? 'is-modified' : ''} ${isSweep ? 'is-sweep' : ''}"
               title="${esc(s.title_en)} (${s.min}..${s.max})">
            <div class="min-w-0 flex-1">
              <div class="text-sm font-semibold text-base-content">${esc(title)}</div>
              <div class="text-sm text-base-content/65 studio-mono">${esc(s.flag)} · ${esc(s.target)} · ${esc(t('tun.default_short', { val: s.default }))}</div>
            </div>
            <div class="flex items-center gap-3 shrink-0">
              <div class="flex items-center gap-3 w-64">
                <input type="range" class="studio-range flex-1"
                       min="${s.min}" max="${s.max}" step="${s.step}" value="${val}"
                       oninput="setMainSliderVal('${s.id}', this.value, false)">
                <input type="number" class="input input-sm w-20 text-right studio-mono bg-base-200 border-base-content/20 text-sm"
                       min="${s.min}" max="${s.max}" step="${s.step}" value="${val}"
                       onchange="setMainSliderVal('${s.id}', this.value, true)">
              </div>
              <div class="flex items-center gap-0.5 w-16 justify-end">
                <button type="button"
                        class="btn btn-sm btn-ghost px-1.5 ${isSweep ? 'text-info bg-info/15' : 'text-base-content/60 hover:text-info'}"
                        title="${esc(t('tun.sweep_pick'))}" onclick="selectSweep('main', '${s.id}')">${icon('flask', 'w-4 h-4')}</button>
                <button type="button"
                        class="ctrl-reset-btn btn btn-sm btn-ghost px-1.5 text-primary"
                        title="${esc(t('tun.reset_to', { val: s.default }))}" onclick="setMainSliderVal('${s.id}', ${s.default}, true)">${icon('rotateCcw', 'w-4 h-4')}</button>
              </div>
            </div>
          </div>`;
      }).join('')
    : `<div class="p-4 text-sm text-base-content/75">${esc(t('stand.main_sliders_loading'))}</div>`;

  body.innerHTML = `
    <div class="flex items-center justify-between">
      <h1 class="text-lg font-semibold text-base-content">${esc(t('nav.stand'))}</h1>
    </div>

    <!-- Main Camera Sliders Panel -->
    <section class="bg-base-100 border border-base-content/15 rounded-xl overflow-hidden">
      <div class="px-4 py-2.5 bg-base-200/75 border-b border-base-content/15 flex items-center justify-between">
        <span class="text-sm font-semibold text-base-content/90">${esc(t('stand.main_sliders_title'))}</span>
        <span class="text-sm studio-mono text-base-content/60">preferences.xml</span>
      </div>
      <div class="divide-y divide-base-content/10">${sliderRows}</div>
    </section>

    <!-- Frame & Output Options (Photo Parameters) -->
    <section class="bg-base-100 border border-base-content/15 rounded-xl overflow-hidden">
      <div class="px-4 py-2.5 bg-base-200/75 border-b border-base-content/15">
        <span class="text-sm font-semibold text-base-content/90">${esc(t('stand.pipeline_frame_title'))}</span>
      </div>
      <div class="divide-y divide-base-content/10">
        <div class="px-4 py-3 flex items-center justify-between gap-4">
          <div class="min-w-0 flex-1">
            <div class="text-sm font-semibold">${esc(t('stand.cfa_label'))}</div>
            <div class="text-sm text-base-content/75">${esc(t('stand.cfa_desc'))}</div>
          </div>
          <select class="select select-sm w-64 bg-base-200 border-base-content/20 text-sm" onchange="BASE.cfa=this.value;saveState()">
            <option value="" ${BASE.cfa === '' ? 'selected' : ''}>${esc(t('stand.auto'))}</option>
            <option value="0" ${BASE.cfa === '0' ? 'selected' : ''}>0 · RGGB</option>
            <option value="1" ${BASE.cfa === '1' ? 'selected' : ''}>1 · GRBG</option>
            <option value="2" ${BASE.cfa === '2' ? 'selected' : ''}>2 · GBRG</option>
            <option value="3" ${BASE.cfa === '3' ? 'selected' : ''}>3 · BGGR</option>
          </select>
        </div>

        <div class="px-4 py-3 flex items-center justify-between gap-4">
          <div class="min-w-0 flex-1">
            <div class="text-sm font-semibold">${esc(t('stand.rotation_label'))}</div>
            <div class="text-sm text-base-content/75">${esc(t('stand.rotation_desc'))}</div>
          </div>
          <select class="select select-sm w-64 bg-base-200 border-base-content/20 text-sm" onchange="BASE.rotation=this.value;saveState()">
            <option value="" ${BASE.rotation === '' ? 'selected' : ''}>${esc(t('stand.auto'))}</option>
            <option value="0" ${BASE.rotation === '0' ? 'selected' : ''}>0°</option>
            <option value="90" ${BASE.rotation === '90' ? 'selected' : ''}>90°</option>
            <option value="180" ${BASE.rotation === '180' ? 'selected' : ''}>180°</option>
            <option value="270" ${BASE.rotation === '270' ? 'selected' : ''}>270°</option>
          </select>
        </div>

        <div class="px-4 py-3 flex items-center justify-between gap-4">
          <div class="min-w-0 flex-1">
            <div class="text-sm font-semibold">${esc(t('stand.noise_label'))}</div>
            <div class="text-sm text-base-content/75">${esc(t('stand.noise_desc'))}</div>
          </div>
          <div class="flex items-center gap-2 w-64">
            <input type="text" class="input input-sm flex-1 min-w-0 bg-base-200 border-base-content/20 studio-mono text-sm"
                   value="${esc(BASE.noise_s)}" placeholder="${esc(t('stand.noise_s'))}: ${esc(t('stand.exif_ph'))}"
                   oninput="BASE.noise_s=this.value;saveState()">
            <input type="text" class="input input-sm flex-1 min-w-0 bg-base-200 border-base-content/20 studio-mono text-sm"
                   value="${esc(BASE.noise_o)}" placeholder="${esc(t('stand.noise_o'))}: ${esc(t('stand.exif_ph'))}"
                   oninput="BASE.noise_o=this.value;saveState()">
            <input type="text" class="input input-sm w-16 bg-base-200 border-base-content/20 studio-mono text-sm"
                   value="${esc(BASE.noise_profile_occurrence)}" placeholder="${esc(t('stand.auto_ph'))}"
                   title="NoiseProfile index (0 / 1)"
                   oninput="BASE.noise_profile_occurrence=this.value;saveState()">
          </div>
        </div>

        <div class="px-4 py-3 flex items-center justify-between gap-4">
          <div class="min-w-0 flex-1">
            <div class="text-sm font-semibold">${esc(t('stand.fixed_noise'))}</div>
            <div class="text-sm text-base-content/75">${esc(t('stand.fixed_noise_desc'))}</div>
          </div>
          <input type="checkbox" class="toggle toggle-sm toggle-primary" ${BASE.fixed_noise ? 'checked' : ''}
                 onchange="BASE.fixed_noise=this.checked;saveState()">
        </div>

        <div class="px-4 py-3 flex items-center justify-between gap-4">
          <div class="min-w-0 flex-1">
            <div class="text-sm font-semibold">${esc(t('stand.gainmap'))}</div>
            <div class="text-sm text-base-content/75">${esc(t('stand.gainmap_desc'))}</div>
          </div>
          <input type="checkbox" class="toggle toggle-sm toggle-primary" ${BASE.gainmap ? 'checked' : ''}
                 onchange="BASE.gainmap=this.checked;saveState()">
        </div>
      </div>
    </section>

    <!-- Technical Workbench Settings (Paths, Step Timeout, Temporary files, Tunables text) -->
    <section class="bg-base-100 border border-base-content/15 rounded-xl overflow-hidden">
      <div class="px-4 py-2.5 bg-base-200/75 border-b border-base-content/15">
        <span class="text-sm font-semibold text-base-content/90">${esc(t('stand.tech_title'))}</span>
      </div>
      <div class="divide-y divide-base-content/10">
        <div class="px-4 py-3 flex items-center justify-between gap-4">
          <div class="text-sm font-semibold">${esc(t('stand.out_label'))}</div>
          <div class="join w-72">
            <input type="text" class="input input-sm join-item flex-1 bg-base-200 border-base-content/20 studio-mono text-sm"
                   value="${esc(BASE.out)}" placeholder="out" oninput="BASE.out=this.value;saveState()">
            <button type="button" class="btn btn-sm join-item bg-base-200 border-base-content/20"
                    onclick="pickDirNative('out')">${esc(t('stand.choose_btn'))}</button>
          </div>
        </div>

        <div class="px-4 py-3 flex items-center justify-between gap-4">
          <div class="text-sm font-semibold">${esc(t('stand.build_label'))}</div>
          <div class="join w-72">
            <input type="text" class="input input-sm join-item flex-1 bg-base-200 border-base-content/20 studio-mono text-sm"
                   value="${esc(BASE.build)}" placeholder="build/esd4d" oninput="BASE.build=this.value;saveState()">
            <button type="button" class="btn btn-sm join-item bg-base-200 border-base-content/20"
                    onclick="pickDirNative('build')">${esc(t('stand.choose_btn'))}</button>
          </div>
        </div>

        <div class="px-4 py-3 flex items-center justify-between gap-4">
          <div class="min-w-0 flex-1">
            <div class="text-sm font-semibold">${esc(t('stand.step_timeout_label'))}</div>
            <div class="text-sm text-base-content/75">${esc(t('stand.step_timeout_desc'))}</div>
          </div>
          <input type="number" class="input input-sm w-32 text-right studio-mono bg-base-200 border-base-content/20 text-sm"
                 min="0" max="600" step="5" value="${BASE.step_timeout ?? 90}"
                 oninput="BASE.step_timeout=Math.max(0, Number(this.value)||0);saveState()">
        </div>

        <div class="px-4 py-3 flex items-center justify-between gap-4">
          <div class="min-w-0 flex-1">
            <div class="text-sm font-semibold">${esc(t('stand.keep_work'))}</div>
            <div class="text-sm text-base-content/75">${esc(t('stand.keep_work_desc'))}</div>
          </div>
          <input type="checkbox" class="toggle toggle-sm toggle-primary" ${BASE.keep_intermediate ? 'checked' : ''}
                 onchange="BASE.keep_intermediate=this.checked;saveState()">
        </div>

        <div class="px-4 py-3 space-y-2">
          <div>
            <div class="text-sm font-semibold">${esc(t('stand.extra_tunables'))}</div>
            <div class="text-sm text-base-content/75">${esc(t('stand.extra_tunables_desc'))}</div>
          </div>
          <textarea rows="3" class="textarea textarea-sm w-full bg-base-200 border-base-content/20 studio-mono text-sm"
                    placeholder="key=value" oninput="BASE.tunables=this.value;saveState()">${esc(BASE.tunables)}</textarea>
        </div>
      </div>
    </section>
  `;
}

function renderPropertyGroupsView(body, pageTitle, items, emptyMessage, includeCategoryInGroup) {
  if (!items.length) {
    const isMissingSchema = !SCHEMA.fields || !SCHEMA.fields.length;
    if (isMissingSchema) {
      body.innerHTML = `
        <div class="max-w-xl mx-auto p-8 border border-dashed border-base-content/25 rounded-2xl bg-base-100/70 text-center space-y-3 mt-6">
          <div class="text-base font-semibold text-base-content">${esc(t('top.schema_missing_title'))}</div>
          <p class="text-sm text-base-content/75 leading-relaxed">${esc(t('top.schema_missing_desc'))}</p>
          <div class="pt-2">
            <button type="button" class="btn btn-sm btn-primary gap-1.5" onclick="refreshSchema()">
              ${icon('refresh', 'w-4 h-4')}
              <span>${esc(t('top.schema_load_now'))}</span>
            </button>
          </div>
        </div>`;
      return;
    }

    body.innerHTML = `
      <div class="flex items-center justify-between">
        <h1 class="text-lg font-semibold text-base-content">${esc(pageTitle)}</h1>
      </div>
      <div class="p-10 text-center text-sm text-base-content/75 border border-dashed border-base-content/20 rounded-xl bg-base-100/50">
        ${esc(emptyMessage)}
      </div>`;
    return;
  }

  const sections = {};
  for (const f of items) {
    const secKey = includeCategoryInGroup ? `${f.category} · ${f.group}` : f.group;
    if (!sections[secKey]) {
      sections[secKey] = { target: f.target, items: [] };
    }
    sections[secKey].items.push(f);
  }

  let html = `
    <div class="flex items-center justify-between">
      <h1 class="text-lg font-semibold text-base-content">${esc(pageTitle)}</h1>
      <span class="text-sm text-base-content/65">${esc(t('nav.found_count', { n: items.length }))}</span>
    </div>`;

  for (const [secTitle, secObj] of Object.entries(sections)) {
    const stagePill = secObj.target === 'esd4d' ? 'ESD4D' : 'POST';
    html += `
      <section class="bg-base-100 border border-base-content/15 rounded-xl overflow-hidden">
        <div class="px-4 py-2.5 bg-base-200/75 border-b border-base-content/15 flex items-center justify-between gap-2">
          <span class="text-sm font-semibold text-base-content/90">${esc(secTitle)}</span>
          <span class="badge badge-sm badge-ghost studio-mono">${stagePill}</span>
        </div>
        <div class="divide-y divide-base-content/10">`;

    for (const f of secObj.items) {
      const mod = f.key in VALUES;
      const val = mod ? VALUES[f.key] : f.default;
      const isSweep = SWEEP.target === f.target && SWEEP.key === f.key;
      const isFav = FAVORITES.includes(f.key);
      const canSweep = f.type !== 'FILE';

      const favBtn = `<button type="button"
        class="btn btn-sm btn-ghost px-1.5 ${isFav ? 'text-warning' : 'text-base-content/50 hover:text-warning'}"
        title="${esc(t(isFav ? 'tun.fav_remove' : 'tun.fav_add'))}"
        onclick="toggleFavorite('${esc(f.key)}')">${icon('star', 'w-4 h-4', isFav)}</button>`;

      const sweepBtn = canSweep
        ? `<button type="button"
            class="btn btn-sm btn-ghost px-1.5 ${isSweep ? 'text-info bg-info/15' : 'text-base-content/55 hover:text-info'}"
            title="${esc(t('tun.sweep_pick'))}"
            onclick="selectSweep('${f.target}', '${esc(f.key)}')">${icon('flask', 'w-4 h-4')}</button>`
        : `<span class="w-8"></span>`;

      const resetBtn = `<button type="button"
        class="ctrl-reset-btn btn btn-sm btn-ghost px-1.5 text-primary"
        title="${esc(t('tun.reset_to', { val: f.default }))}"
        onclick="resetField('${esc(f.key)}')">${icon('rotateCcw', 'w-4 h-4')}</button>`;

      let defHint = '';
      if (f.type === 'INTEGER' || f.type === 'DECIMAL') {
        defHint = `${f.min}..${f.max}, ${t('tun.default_short', { val: f.default })}`;
      }

      let controlHtml = '';
      if (f.type === 'BOOLEAN') {
        controlHtml = `<div class="w-72 flex justify-end"><input type="checkbox" class="toggle toggle-sm toggle-primary" ${val ? 'checked' : ''} onchange="onFieldChange('${esc(f.key)}', this.checked)"></div>`;
      } else if (f.type === 'CHOICE') {
        const opts = f.choices.map(c => `<option value="${esc(c.value)}" ${String(val) === String(c.value) ? 'selected' : ''}>${esc(c.label)} (${esc(c.value)})</option>`).join('');
        controlHtml = `<select class="select select-sm w-72 bg-base-200 border-base-content/20 text-sm" onchange="onFieldChange('${esc(f.key)}', this.value)">${opts}</select>`;
      } else if (f.type === 'INTEGER' || f.type === 'DECIMAL') {
        controlHtml = `
          <div class="flex items-center gap-3 w-72">
            <input type="range" class="studio-range flex-1"
                   min="${f.min}" max="${f.max}" step="${f.step}" value="${val}"
                   oninput="onSliderInput('${esc(f.key)}', this.value)">
            <input type="number" class="input input-sm w-24 text-right studio-mono bg-base-200 border-base-content/20 text-sm px-2"
                   min="${f.min}" max="${f.max}" step="${f.step}" value="${val}"
                   onchange="onFieldChange('${esc(f.key)}', this.value)">
          </div>`;
      } else {
        controlHtml = `<input type="text" class="input input-sm w-72 bg-base-200 border-base-content/20 studio-mono text-sm" value="${esc(val)}" placeholder="${esc(t('tun.file_ph'))}" onchange="onFieldChange('${esc(f.key)}', this.value)">`;
      }

      html += `
        <div class="ctrl-row px-4 py-3 flex flex-wrap lg:flex-nowrap items-center justify-between gap-4 ${mod ? 'is-modified' : ''} ${isSweep ? 'is-sweep' : ''}" data-key="${esc(f.key)}">
          <div class="min-w-0 flex-1">
            <div class="flex items-baseline gap-2 flex-wrap">
              <span class="text-sm font-semibold text-base-content">${esc(f.title)}</span>
              <span class="studio-mono text-sm text-base-content/50">${esc(f.name)}</span>
              ${defHint ? `<span class="text-sm text-base-content/55">(${esc(defHint)})</span>` : ''}
            </div>
            ${f.description ? `<p class="text-sm text-base-content/75 mt-1 leading-relaxed">${esc(f.description)}</p>` : ''}
          </div>
          <div class="flex items-center gap-2 shrink-0">
            ${controlHtml}
            <div class="flex items-center gap-0.5 w-24 justify-end shrink-0">
              ${favBtn}${sweepBtn}${resetBtn}
            </div>
          </div>
        </div>`;
    }

    html += `</div></section>`;
  }

  body.innerHTML = html;
}