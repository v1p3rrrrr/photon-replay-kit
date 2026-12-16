const SINGLE_VIEW = {
  scale: 1,
  tx: 0,
  ty: 0,
  fitMode: true,
  natW: 0,
  natH: 0,
  src: '',
  title: '',
  exif: '',
};

let SWEEP_SELECTED = new Set();
let HISTORY_SELECTED = new Set();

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
    burst: getActiveBurstPath(),
    out: BASE.out,
    cfa: BASE.cfa, rotation: BASE.rotation,
    noise_s: BASE.noise_s, noise_o: BASE.noise_o,
    noise_profile_occurrence: BASE.noise_profile_occurrence,
    fixed_noise: BASE.fixed_noise, gainmap: BASE.gainmap,
    keep_intermediate: BASE.keep_intermediate,
    step_timeout: BASE.step_timeout,
    tunables: BASE.tunables, build: BASE.build,
    esd4d_tunables, post_prefs
  };
  for (const s of getMainSliders()) {
    payload[s.id] = BASE[s.id];
  }
  return payload;
}

function setRunButtonState(isRunning) {
  busy = isRunning;
  const btn = document.getElementById('run');
  const ic = document.getElementById('run_icon');
  const lbl = document.getElementById('run_lbl');
  if (btn) {
    btn.disabled = false;
    btn.className = 'btn btn-sm gap-1.5 font-semibold w-36 justify-center shrink-0 ' + (
      isRunning ? 'btn-error' : 'btn-primary'
    );
  }
  if (ic) ic.setAttribute('data-icon', isRunning ? 'square' : 'play');
  if (lbl) lbl.textContent = t(isRunning ? 'top.stop' : 'top.run');
  hydrateStaticIcons();

  const swBtn = document.getElementById('run_sweep');
  if (swBtn) swBtn.disabled = isRunning;
}

function setStatusBadge(text, kind = 'idle') {
  const st = document.getElementById('status');
  if (!st) return;
  const clsMap = {
    idle: 'badge badge-sm badge-ghost studio-mono min-w-[132px] justify-center truncate text-sm',
    running: 'badge badge-sm badge-info studio-mono min-w-[132px] justify-center truncate text-sm',
    ok: 'badge badge-sm badge-success studio-mono min-w-[132px] justify-center truncate text-sm',
    err: 'badge badge-sm badge-error studio-mono min-w-[132px] justify-center truncate text-sm',
  };
  st.className = clsMap[kind] || clsMap.idle;
  st.textContent = text;
}

async function startJob(payload) {
  if (busy) return;
  setRunButtonState(true);
  setStatusBadge(t('status.starting'), 'running');
  const logEl = document.getElementById('log');
  if (logEl) logEl.textContent = '';
  const cmdEl = document.getElementById('cmd');
  if (cmdEl) cmdEl.textContent = '…';

  let j;
  try {
    const r = await fetch('/api/run', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    j = await r.json();
  } catch (e) { j = { ok: false, error: String(e) }; }

  if (!j.ok) {
    setRunButtonState(false);
    setStatusBadge(t('status.start_err'), 'err');
    if (cmdEl) cmdEl.textContent = '—';
    showToast(j.error || t('status.start_err'), 'error');
    return;
  }
  if (cmdEl) cmdEl.textContent = j.cmd;
  poll();
}

function onRunStopClick() {
  if (busy) {
    stopCurrentRun();
  } else {
    runPipeline();
  }
}

async function stopCurrentRun() {
  const btn = document.getElementById('run');
  const lbl = document.getElementById('run_lbl');
  if (lbl) lbl.textContent = t('top.stopping');
  if (btn) btn.disabled = true;

  try {
    const r = await fetch('/api/stop', { method: 'POST', body: '{}' });
    const j = await r.json();
    if (j.ok) {
      showToast(t('toast.stopped'), 'info');
    } else {
      showToast(j.error || 'Stop failed', 'error');
    }
  } catch (e) {
    showToast(String(e), 'error');
  }
}

function runPipeline() {
  startJob(collectPayload());
}

function runSweep() {
  const desc = getSweepDescriptor();
  if (!desc) return;
  const values = parseSweepValuesText();
  if (!values.length) {
    showToast(t('toast.sweep_bad_vals'), 'warning');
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

  if (s.sys) {
    renderSysMetrics(s.sys, Boolean(s.hardware_warn));
  }

  const logEl = document.getElementById('log');
  if (logEl) {
    const inspBody = logEl.parentElement;
    const atBottom = inspBody ? (inspBody.scrollHeight - inspBody.scrollTop - inspBody.clientHeight) < 40 : true;
    logEl.textContent = s.log || '';
    if (inspBody && (atBottom || s.running)) {
      inspBody.scrollTop = inspBody.scrollHeight;
    }
  }

  if (s.running) {
    const statusTxt = s.progress
      ? t('status.running_step', { step: s.progress, sec: s.elapsed_s })
      : t('status.running', { sec: s.elapsed_s });
    setStatusBadge(statusTxt, 'running');
    setTimeout(poll, 650);
    return;
  }

  if (Array.isArray(s.history)) {
    HISTORY = s.history;
    renderHistoryList();
  }

  if (s.stopped) {
    setStatusBadge(t('status.stopped'), 'err');
    setInspectorTab('log');
  } else if (s.code === 0) {
    setStatusBadge(t('status.done', { sec: s.elapsed_s }), 'ok');
    LAST_RUN = {
      out_dir: s.out_dir || '',
      stem: s.stem || '',
      burst_path: s.burst_path || '',
      ref_jpg_name: s.ref_jpg_name || '',
      files: s.files || [],
      exif: s.exif || '',
      camera: s.camera || null,
      sweep: s.sweep || null,
    };
    refreshPairedJpgBadge();
    showCameraInfo(s.camera);

    if (s.sweep) {
      showSweepResults(s.sweep);
      setViewMode('sweep');
    } else {
      showResults(LAST_RUN);
      setViewMode('single');
    }
  } else {
    setStatusBadge(t('status.err_code', { code: s.code }), 'err');
    if (UI.dockCollapsed) toggleRightDock(false);
    setInspectorTab('log');
  }
  setRunButtonState(false);
}

/* ---------- Camera & EXIF & Files Inspector ---------- */

function showCameraInfo(cam) {
  const detail = document.getElementById('camera_info_detail');
  const fsSlots = document.querySelectorAll('.fs-cam-slot');

  if (!cam) {
    const emptyHtml = `<span class="text-base-content/75">${esc(t('dock.cam_idle'))}</span>`;
    if (detail) detail.innerHTML = emptyHtml;
    fsSlots.forEach(el => { el.innerHTML = ''; });
    return;
  }

  const model = [cam.make, cam.model].filter(Boolean).join(' ') || 'Camera';
  const specs = [
    cam.camera_id != null ? `ID ${cam.camera_id}` : null,
    `${cam.width}×${cam.height}`,
    cam.cfa || null,
    cam.frames ? `${cam.frames}f` : null,
    cam.iso ? `ISO ${cam.iso}` : null,
    cam.focal_mm ? `${cam.focal_mm}mm` : null,
  ].filter(Boolean);

  let noiseBadge = '';
  if (cam.noise_prior) {
    noiseBadge = `<span class="badge badge-sm badge-success badge-soft studio-mono">NoiseStore ID=${esc(cam.noise_prior.physical_id)} (${cam.noise_prior.bin_samples})</span>`;
  } else if (cam.noise_source) {
    noiseBadge = `<span class="badge badge-sm badge-ghost studio-mono">${esc(cam.noise_source)}</span>`;
  }
  const gmBadge = cam.has_gainmap ? '<span class="badge badge-sm badge-info badge-soft">GainMap</span>' : '';
  const srcBadge = cam.source ? `<span class="badge badge-sm badge-ghost">${esc(cam.source)}</span>` : '';

  const html = `
    <span class="font-semibold text-base-content shrink-0">${esc(model)}</span>
    <span class="text-base-content/85 truncate">${specs.map(esc).join(' · ')}</span>
    ${srcBadge} ${gmBadge} ${noiseBadge}`;

  if (detail) detail.innerHTML = html;
  fsSlots.forEach(el => { el.innerHTML = html; });
}

function showExif(exifText) {
  const exifBox = document.getElementById('exif_box');
  if (exifBox) {
    exifBox.textContent = exifText || t('insp.exif_empty');
  }
}

function shortFileBadgeLabel(filename) {
  if (filename.endsWith('_gain.png')) return '_gain.png';
  const dot = filename.lastIndexOf('.');
  return dot >= 0 ? filename.slice(dot) : filename;
}

function updateFilesInspector(runData) {
  const box = document.getElementById('files_links_box');
  if (!box) return;
  const files = runData.files || [];
  if (!files.length && !runData.out_dir) {
    box.innerHTML = '';
    return;
  }

  let html = '';
  for (const f of files) {
    const url = '/api/file?n=' + encodeURIComponent(f) + '&t=' + Date.now();
    const extLbl = shortFileBadgeLabel(f);
    html += `<a class="btn btn-sm btn-primary btn-soft gap-1 studio-mono" href="${url}" download="${esc(f)}" title="${esc(f)}">${icon('download', 'w-3.5 h-3.5')}<span>${esc(extLbl)}</span></a>`;
  }
  if (runData.out_dir) {
    const safePath = esc(runData.out_dir).replace(/\\/g, '\\\\');
    html += `
      <button type="button" class="btn btn-sm btn-ghost border border-base-content/20 gap-1.5"
              onclick="copyToClipboard('${safePath}', t('toast.copied_out'))"
              title="${esc(runData.out_dir)}">${icon('copy', 'w-4 h-4')}<span>${esc(t('dock.btn_path'))}</span></button>
      <button type="button" class="btn btn-sm btn-ghost border border-base-content/20 gap-1.5"
              onclick="openFolderPath('${safePath}')"
              title="${esc(runData.out_dir)}">${icon('folderOpen', 'w-4 h-4')}<span>${esc(t('dock.btn_folder'))}</span></button>`;
  }
  box.innerHTML = html;
}

/* ---------- Single Viewer Pan & Zoom ---------- */

function applySingleTransform() {
  const img = document.getElementById('single_img');
  if (!img) return;
  img.style.transform = `translate(${SINGLE_VIEW.tx}px, ${SINGLE_VIEW.ty}px) scale(${SINGLE_VIEW.scale})`;
  const lbl = document.getElementById('single_zoom_lbl');
  if (lbl) {
    const pct = Math.round(SINGLE_VIEW.scale * 100);
    lbl.textContent = SINGLE_VIEW.fitMode ? `Fit (${pct}%)` : `${pct}%`;
  }
}

function singleZoomFit(resetMode = true) {
  const canvas = document.getElementById('single_canvas');
  const img = document.getElementById('single_img');
  if (!canvas || !img || img.classList.contains('hidden')) return;
  const nw = img.naturalWidth || SINGLE_VIEW.natW;
  const nh = img.naturalHeight || SINGLE_VIEW.natH;
  if (!nw || !nh) return;
  SINGLE_VIEW.natW = nw;
  SINGLE_VIEW.natH = nh;
  const cw = canvas.clientWidth;
  const ch = canvas.clientHeight;
  if (!cw || !ch) return;

  const scale = Math.min((cw - 16) / nw, (ch - 16) / nh);
  SINGLE_VIEW.scale = Math.max(0.02, scale);
  SINGLE_VIEW.tx = (cw - nw * SINGLE_VIEW.scale) / 2;
  SINGLE_VIEW.ty = (ch - nh * SINGLE_VIEW.scale) / 2;
  if (resetMode) SINGLE_VIEW.fitMode = true;
  applySingleTransform();
}

function singleZoomActual(targetScale, pivotX = null, pivotY = null) {
  const canvas = document.getElementById('single_canvas');
  const img = document.getElementById('single_img');
  if (!canvas || !img || img.classList.contains('hidden')) return;
  const cw = canvas.clientWidth;
  const ch = canvas.clientHeight;
  const cx = pivotX !== null ? pivotX : cw / 2;
  const cy = pivotY !== null ? pivotY : ch / 2;

  const imgX = (cx - SINGLE_VIEW.tx) / SINGLE_VIEW.scale;
  const imgY = (cy - SINGLE_VIEW.ty) / SINGLE_VIEW.scale;
  SINGLE_VIEW.scale = Math.max(0.04, Math.min(16, targetScale));
  SINGLE_VIEW.tx = cx - imgX * SINGLE_VIEW.scale;
  SINGLE_VIEW.ty = cy - imgY * SINGLE_VIEW.scale;
  SINGLE_VIEW.fitMode = false;
  applySingleTransform();
}

function setSingleImage(url, title, exifText) {
  const img = document.getElementById('single_img');
  const empty = document.getElementById('single_empty');
  if (!img || !empty) return;

  SINGLE_VIEW.src = url;
  SINGLE_VIEW.title = title || '';
  SINGLE_VIEW.exif = exifText || '';
  showExif(exifText || '');

  img.style.position = 'absolute';
  img.style.top = '0';
  img.style.left = '0';
  img.onload = () => {
    empty.classList.add('hidden');
    img.classList.remove('hidden');
    singleZoomFit(true);
    const hData = computeImageRgbHistogram(img);
    const hCanv = document.getElementById('single_hist_canvas');
    if (hCanv && hData) renderRgbHistogramOnCanvas(hCanv, hData);
    updateHistogramVisibility();
  };
  img.src = url;
}

function initSinglePanZoom() {
  const canvas = document.getElementById('single_canvas');
  if (!canvas) return;

  canvas.addEventListener('wheel', (e) => {
    const img = document.getElementById('single_img');
    if (!img || img.classList.contains('hidden')) return;
    e.preventDefault();
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
    singleZoomActual(SINGLE_VIEW.scale * factor, mx, my);
  }, { passive: false });

  let dragging = false;
  let startX = 0, startY = 0, origTx = 0, origTy = 0;

  canvas.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return;
    const img = document.getElementById('single_img');
    if (!img || img.classList.contains('hidden')) return;
    dragging = true;
    startX = e.clientX;
    startY = e.clientY;
    origTx = SINGLE_VIEW.tx;
    origTy = SINGLE_VIEW.ty;
    canvas.classList.add('is-dragging');
  });

  window.addEventListener('mousemove', (e) => {
    if (!dragging) return;
    SINGLE_VIEW.tx = origTx + (e.clientX - startX);
    SINGLE_VIEW.ty = origTy + (e.clientY - startY);
    SINGLE_VIEW.fitMode = false;
    applySingleTransform();
  });

  window.addEventListener('mouseup', () => {
    if (!dragging) return;
    dragging = false;
    canvas.classList.remove('is-dragging');
  });

  canvas.addEventListener('dblclick', (e) => {
    const img = document.getElementById('single_img');
    if (!img || img.classList.contains('hidden')) return;
    const rect = canvas.getBoundingClientRect();
    if (SINGLE_VIEW.fitMode) {
      singleZoomActual(1, e.clientX - rect.left, e.clientY - rect.top);
    } else {
      singleZoomFit(true);
    }
  });
}

function onViewportResized() {
  if (UI.viewMode === 'single' && SINGLE_VIEW.fitMode) {
    singleZoomFit(true);
  }
  if (typeof resizeCompareView === 'function') {
    resizeCompareView();
  }
}

/* ---------- Normal Run Result Rendering ---------- */

function showResults(runData) {
  showExif(runData.exif);
  updateFilesInspector(runData);

  const jpgFile = (runData.files || []).find(f => /\.(jpe?g|png)$/i.test(f) && !f.endsWith('_gain.png'))
    || (runData.files || []).find(f => /\.(jpe?g|png)$/i.test(f));

  const hasJpg = Boolean(jpgFile);
  const hasRef = Boolean(runData.ref_jpg_name || getActivePairedJpgInfo());

  const bPhone = document.getElementById('btn_single_compare_phone');
  const bAdd = document.getElementById('btn_single_add_compare');
  if (bPhone) bPhone.classList.toggle('hidden', !(hasJpg && hasRef));
  if (bAdd) bAdd.classList.toggle('hidden', !hasJpg);

  if (jpgFile) {
    const url = '/api/file?n=' + encodeURIComponent(jpgFile) + '&t=' + Date.now();
    setSingleImage(url, jpgFile, runData.exif);
  }
}

function copyCurrentOutPath() {
  if (LAST_RUN.out_dir) copyToClipboard(LAST_RUN.out_dir, t('toast.copied_out'));
}

function openCurrentOutFolder() {
  if (LAST_RUN.out_dir) openFolderPath(LAST_RUN.out_dir);
}

function getLatestSingleSlot() {
  if (HISTORY.length && LAST_RUN.stem && HISTORY[0].stem === LAST_RUN.stem) {
    const h = HISTORY[0];
    return {
      id: 'hist_' + h.id,
      title: h.title,
      sub: h.changes.length ? h.changes.join(' · ') : t('hist.default'),
      url: '/api/history/file?id=' + encodeURIComponent(h.id),
      exif: h.exif || '',
      kind: 'replay',
    };
  }
  if (SINGLE_VIEW.src) {
    return {
      id: 'single_' + SINGLE_VIEW.src,
      title: SINGLE_VIEW.title || t('dock.tab_single'),
      sub: LAST_RUN.stem || 'Replay',
      url: SINGLE_VIEW.src,
      exif: SINGLE_VIEW.exif || '',
      kind: 'replay',
    };
  }
  return null;
}

function addCurrentToCompare() {
  const slot = getLatestSingleSlot();
  if (!slot) {
    showToast(t('toast.no_result'), 'warning');
    return;
  }
  if (typeof addSlotToCompare === 'function') {
    addSlotToCompare(slot);
  }
}

async function compareCurrentWithPhone() {
  if (UI.dockCollapsed) toggleRightDock(false);
  const burstPath = LAST_RUN.burst_path || getActiveBurstPath();
  const hasRef = Boolean(LAST_RUN.ref_jpg_name || getActivePairedJpgInfo());
  const replaySlot = getLatestSingleSlot();

  if (!hasRef) {
    setViewMode('compare');
    showToast(t('toast.drop_manual_hint'), 'info');
    return;
  }

  const slots = [];
  if (typeof fetchPairedJpgSlot === 'function') {
    const phoneSlot = await fetchPairedJpgSlot(burstPath);
    if (phoneSlot) slots.push(phoneSlot);
  }
  if (replaySlot) slots.push(replaySlot);

  if (typeof setCompareSlots === 'function' && slots.length) {
    setCompareSlots(slots);
    setViewMode('compare');
  }
}

function onPairedJpgPillClick() {
  const hasRef = Boolean(getActivePairedJpgInfo() || (LAST_RUN.burst_path === getActiveBurstPath() && LAST_RUN.ref_jpg_name));
  if (UI.dockCollapsed) toggleRightDock(false);
  if (hasRef) {
    compareCurrentWithPhone();
  } else {
    setViewMode('compare');
    showToast(t('toast.drop_manual_hint'), 'info');
  }
}

/* ---------- Sweep Gallery & Selection ---------- */

function showSweepResults(sweep) {
  const gallery = document.getElementById('sweep_gallery');
  const lbl = document.getElementById('sweep_summary_lbl');
  const badge = document.getElementById('sweep_count_badge');
  const bCopy = document.getElementById('btn_sweep_copy');
  const bOpen = document.getElementById('btn_sweep_open');
  const bCmp = document.getElementById('btn_sweep_compare');
  const lblPhone = document.getElementById('lbl_sweep_inc_phone');

  SWEEP_SELECTED.clear();
  const items = sweep?.items || [];
  const okItems = items.filter(it => it.status === 'ok' && it.file);
  if (badge) badge.textContent = String(okItems.length);

  const hasRef = Boolean(LAST_RUN.ref_jpg_name || getActivePairedJpgInfo());
  if (lbl) {
    if (items.length) {
      lbl.textContent = sweep.had_errors
        ? t('sweep_view.partial_ok', { name: sweep.name, ok: okItems.length, total: items.length })
        : t('sweep_view.summary', { name: sweep.name, n: items.length });
    } else {
      lbl.textContent = t('sweep_view.not_found');
    }
  }

  if (bCopy) {
    bCopy.classList.toggle('hidden', !sweep?.folder);
    bCopy.title = sweep?.folder || '';
  }
  if (bOpen) bOpen.classList.toggle('hidden', !sweep?.folder);
  if (bCmp) bCmp.classList.toggle('hidden', !okItems.length);
  if (lblPhone) {
    lblPhone.classList.toggle('hidden', !(okItems.length && hasRef));
    lblPhone.classList.toggle('flex', Boolean(okItems.length && hasRef));
  }

  if (!items.length) {
    showExif('');
    gallery.innerHTML = `<div class="h-full flex items-center justify-center text-sm text-base-content/75">${esc(t('sweep_view.not_found'))}</div>`;
    updateSweepCompareButton();
    return;
  }

  const firstOk = items.find(it => it.status === 'ok' && it.exif);
  showExif(firstOk ? firstOk.exif : '');

  const grid = document.createElement('div');
  grid.className = 'grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3';

  items.forEach((item, idx) => {
    const isError = item.status === 'error';
    const card = document.createElement('div');
    card.className = 'bg-base-100 border rounded-box overflow-hidden flex flex-col transition-colors ' + (
      isError ? 'border-error/40 bg-error/5' : 'border-base-content/20 hover:border-primary/60'
    );
    card.dataset.sweepIdx = String(idx);

    if (isError) {
      const errBox = document.createElement('div');
      errBox.className = 'h-44 p-3 flex flex-col justify-between text-xs bg-base-300/60 select-text';
      const badgeTxt = item.is_timeout ? t('sweep_view.timeout_badge') : t('sweep_view.err_badge');
      errBox.innerHTML = `
        <div class="flex items-center justify-between">
          <span class="badge badge-sm badge-error font-semibold">${esc(badgeTxt)}</span>
          <span class="studio-mono text-accent font-semibold">${esc(sweep.name)}=${esc(item.value)}</span>
        </div>
        <p class="text-error/90 leading-snug break-words my-1">${esc(item.error || 'Unknown error')}</p>
        <span class="text-base-content/50">${esc(t('sys.hw_warn_tip'))}</span>`;
      card.appendChild(errBox);
    } else {
      const url = '/api/file?n=' + encodeURIComponent(item.rel_path) + '&t=' + Date.now();
      item._url = url;

      const thumbWrap = document.createElement('div');
      thumbWrap.className = 'relative bg-base-300 h-44 overflow-hidden group';

      const img = document.createElement('img');
      img.src = url;
      img.loading = 'lazy';
      img.className = 'w-full h-full object-cover cursor-zoom-in transition-transform duration-200 group-hover:scale-[1.02]';
      img.title = `${sweep.name} = ${item.value} (${t('sweep_view.open_tip')})`;
      img.onclick = () => {
        setSingleImage(url, `${sweep.name} = ${item.value}`, item.exif || '');
        setViewMode('single');
      };
      thumbWrap.appendChild(img);

      const chkLabel = document.createElement('label');
      chkLabel.className = 'absolute top-2 left-2 flex items-center gap-1.5 bg-base-300/90 backdrop-blur px-2 py-1 rounded border border-base-content/20 cursor-pointer text-sm';
      const chk = document.createElement('input');
      chk.type = 'checkbox';
      chk.className = 'checkbox checkbox-sm checkbox-primary';
      chk.onchange = () => {
        if (chk.checked) {
          if (SWEEP_SELECTED.size >= 6) {
            chk.checked = false;
            showToast(t('toast.sweep_max6'), 'warning');
            return;
          }
          SWEEP_SELECTED.add(idx);
        } else {
          SWEEP_SELECTED.delete(idx);
        }
        card.classList.toggle('ring-2', chk.checked);
        card.classList.toggle('ring-primary', chk.checked);
        updateSweepCompareButton();
      };
      chkLabel.appendChild(chk);
      chkLabel.appendChild(document.createTextNode(t('sweep_view.select_chk')));
      thumbWrap.appendChild(chkLabel);

      const foot = document.createElement('div');
      foot.className = 'p-2.5 flex items-center justify-between gap-2 border-t border-base-content/15 text-sm';

      const valSpan = document.createElement('span');
      valSpan.className = 'studio-mono font-semibold text-accent truncate';
      valSpan.textContent = `${sweep.name}=${item.value}`;
      valSpan.title = `${sweep.name} = ${item.value}`;
      foot.appendChild(valSpan);

      const btns = document.createElement('div');
      btns.className = 'flex items-center gap-1 shrink-0';

      const exifBtn = document.createElement('button');
      exifBtn.type = 'button';
      exifBtn.className = 'btn btn-sm btn-ghost px-2 border border-base-content/15 text-sm';
      exifBtn.textContent = 'EXIF';
      exifBtn.title = t('sweep_view.exif_tip');
      exifBtn.onclick = () => {
        showExif(item.exif || '');
        setInspectorTab('exif');
      };
      btns.appendChild(exifBtn);

      const dl = document.createElement('a');
      dl.className = 'btn btn-sm btn-ghost px-2 border border-base-content/15';
      dl.href = url;
      dl.download = item.file;
      dl.innerHTML = icon('download', 'w-4 h-4');
      dl.title = item.file;
      btns.appendChild(dl);

      foot.appendChild(btns);
      card.appendChild(thumbWrap);
      card.appendChild(foot);
    }
    grid.appendChild(card);
  });

  gallery.innerHTML = '';
  gallery.appendChild(grid);
  updateSweepCompareButton();
}

function updateSweepCompareButton() {
  const lbl = document.getElementById('btn_sweep_compare_lbl');
  if (!lbl) return;
  const n = SWEEP_SELECTED.size;
  lbl.textContent = n > 0 ? t('sweep_view.compare_sel', { n }) : t('sweep_view.compare_auto');
}

function copySweepPath() {
  if (LAST_RUN.sweep?.folder) {
    copyToClipboard(LAST_RUN.sweep.folder, t('toast.copied_sweep'));
  }
}

function openSweepFolder() {
  if (LAST_RUN.sweep?.folder) {
    openFolderPath(LAST_RUN.sweep.folder);
  }
}

async function compareSelectedSweep() {
  const sweep = LAST_RUN.sweep;
  const items = sweep?.items || [];
  const okItems = items.map((it, idx) => ({ ...it, _idx: idx })).filter(it => it.status === 'ok' && it._url);
  if (!okItems.length) return;

  const incPhone = Boolean(document.getElementById('chk_sweep_inc_phone')?.checked);
  const hasRef = Boolean(LAST_RUN.ref_jpg_name || getActivePairedJpgInfo());
  const usePhone = incPhone && hasRef;

  let candidates = okItems.filter(it => SWEEP_SELECTED.has(it._idx));
  if (candidates.length === 0) {
    const maxSlots = usePhone ? 5 : 6;
    if (okItems.length <= maxSlots) {
      candidates = okItems;
    } else {
      const picked = new Set();
      for (let i = 0; i < maxSlots; i++) {
        picked.add(Math.round((i * (okItems.length - 1)) / (maxSlots - 1)));
      }
      candidates = Array.from(picked).sort((a, b) => a - b).map(i => okItems[i]);
    }
  } else {
    const minNeeded = usePhone ? 1 : 2;
    if (candidates.length < minNeeded) {
      showToast(t('toast.sweep_min2'), 'warning');
      return;
    }
  }

  const slots = [];
  if (usePhone && typeof fetchPairedJpgSlot === 'function') {
    const phoneSlot = await fetchPairedJpgSlot(LAST_RUN.burst_path || getActiveBurstPath());
    if (phoneSlot) slots.push(phoneSlot);
  }

  for (const it of candidates) {
    if (slots.length >= 6) break;
    slots.push({
      id: `sweep_${sweep.name}_${it.value}`,
      title: `${sweep.name} = ${it.value}`,
      sub: `${it.merge_ms}ms · ${it.post_ms}ms`,
      url: it._url,
      exif: it.exif || '',
      kind: 'sweep',
    });
  }

  if (typeof setCompareSlots === 'function') {
    setCompareSlots(slots);
    setViewMode('compare');
  }
}

/* ---------- Session Run History ---------- */

async function loadHistory() {
  try {
    HISTORY = await (await fetch('/api/history')).json();
  } catch (e) { HISTORY = []; }
  renderHistoryList();
}

async function clearSessionHistory() {
  try {
    await fetch('/api/history/clear', { method: 'POST', body: '{}' });
    HISTORY = [];
    HISTORY_SELECTED.clear();
    renderHistoryList();
    showToast(t('toast.hist_cleared'), 'info');
  } catch (e) {
    showToast(String(e), 'error');
  }
}

function renderHistoryList() {
  const box = document.getElementById('history_list');
  const badge = document.getElementById('history_count_badge');
  if (badge) badge.textContent = String(HISTORY.length);
  if (!box) return;

  const validIds = new Set(HISTORY.map(h => h.id));
  HISTORY_SELECTED = new Set(Array.from(HISTORY_SELECTED).filter(id => validIds.has(id)));

  if (!HISTORY.length) {
    box.innerHTML = `<div class="h-full flex items-center justify-center text-sm text-base-content/75 text-center px-4">${esc(t('hist.empty'))}</div>`;
    return;
  }

  const grid = document.createElement('div');
  grid.className = 'grid grid-cols-1 xl:grid-cols-2 gap-3';

  for (const h of HISTORY) {
    const url = '/api/history/file?id=' + encodeURIComponent(h.id);
    const checked = HISTORY_SELECTED.has(h.id);

    const card = document.createElement('div');
    card.className = 'bg-base-100 border border-base-content/20 rounded-box p-2.5 flex gap-3 items-stretch ' + (checked ? 'ring-2 ring-primary' : '');

    const img = document.createElement('img');
    img.src = url;
    img.loading = 'lazy';
    img.className = 'w-24 h-24 object-cover rounded bg-base-300 shrink-0 cursor-zoom-in';
    img.title = t('sweep_view.open_tip');
    img.onclick = () => {
      setSingleImage(url, h.title, h.exif || '');
      showCameraInfo(h.camera);
      setViewMode('single');
    };

    const info = document.createElement('div');
    info.className = 'flex-1 min-w-0 flex flex-col justify-between';

    const tagsHtml = (h.changes && h.changes.length)
      ? h.changes.slice(0, 6).map(c => `<span class="badge badge-sm badge-ghost studio-mono">${esc(c)}</span>`).join(' ')
      : `<span class="badge badge-sm badge-ghost">${esc(t('hist.default'))}</span>`;

    info.innerHTML = `
      <div>
        <div class="flex items-center justify-between gap-2">
          <label class="flex items-center gap-2 cursor-pointer min-w-0">
            <input type="checkbox" class="checkbox checkbox-sm checkbox-primary" ${checked ? 'checked' : ''}>
            <span class="text-sm font-semibold text-base-content truncate">${esc(h.title)}</span>
          </label>
          <span class="text-sm studio-mono text-base-content/70 shrink-0">${esc(h.timestamp)} · ${h.elapsed_s}s</span>
        </div>
        <div class="flex flex-wrap gap-1.5 mt-2">${tagsHtml}</div>
      </div>
      <div class="flex items-center justify-end gap-1.5 mt-2.5">
        <button type="button" class="btn btn-sm btn-ghost border border-base-content/20 hist-exif-btn">EXIF</button>
        <button type="button" class="btn btn-sm btn-ghost border border-base-content/20 hist-add-btn">${esc(t('hist.add_cmp'))}</button>
        <button type="button" class="btn btn-sm btn-primary btn-soft hist-open-btn">${esc(t('hist.open'))}</button>
      </div>`;

    const chk = info.querySelector('input[type=checkbox]');
    chk.onchange = () => {
      if (chk.checked) {
        if (HISTORY_SELECTED.size >= 6) {
          chk.checked = false;
          showToast(t('toast.sweep_max6'), 'warning');
          return;
        }
        HISTORY_SELECTED.add(h.id);
      } else {
        HISTORY_SELECTED.delete(h.id);
      }
      card.classList.toggle('ring-2', chk.checked);
      card.classList.toggle('ring-primary', chk.checked);
    };

    info.querySelector('.hist-exif-btn').onclick = () => {
      showExif(h.exif || '');
      setInspectorTab('exif');
    };
    info.querySelector('.hist-add-btn').onclick = () => {
      if (typeof addSlotToCompare === 'function') {
        addSlotToCompare({
          id: 'hist_' + h.id,
          title: h.title,
          sub: (h.changes && h.changes.length) ? h.changes.join(' · ') : t('hist.default'),
          url,
          exif: h.exif || '',
          kind: 'replay',
        });
      }
    };
    info.querySelector('.hist-open-btn').onclick = () => {
      setSingleImage(url, h.title, h.exif || '');
      showCameraInfo(h.camera);
      setViewMode('single');
    };

    card.appendChild(img);
    card.appendChild(info);
    grid.appendChild(card);
  }

  box.innerHTML = '';
  box.appendChild(grid);
}

function compareSelectedHistory() {
  if (!HISTORY.length) {
    showToast(t('toast.hist_empty'), 'warning');
    return;
  }
  let chosen = HISTORY.filter(h => HISTORY_SELECTED.has(h.id));
  if (!chosen.length) {
    chosen = HISTORY.slice(0, Math.min(2, HISTORY.length));
  }
  if (chosen.length < 2) {
    showToast(t('toast.hist_need2'), 'warning');
    return;
  }
  const slots = chosen.slice(0, 6).map(h => ({
    id: 'hist_' + h.id,
    title: h.title,
    sub: (h.changes && h.changes.length) ? h.changes.join(' · ') : t('hist.default'),
    url: '/api/history/file?id=' + encodeURIComponent(h.id),
    exif: h.exif || '',
    kind: 'replay',
  }));
  if (typeof setCompareSlots === 'function') {
    setCompareSlots(slots);
    setViewMode('compare');
  }
}

function takeSingleSnapshot() {
  const canvas = document.getElementById('single_canvas');
  const img = document.getElementById('single_img');
  if (!canvas || !img || img.classList.contains('hidden') || !img.naturalWidth) {
    showToast(t('toast.no_result'), 'warning');
    return;
  }

  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const cw = canvas.clientWidth;
  const ch = canvas.clientHeight;
  const outCanvas = document.createElement('canvas');
  outCanvas.width = Math.round(cw * dpr);
  outCanvas.height = Math.round(ch * dpr);

  const ctx = outCanvas.getContext('2d', { colorSpace: 'srgb' });
  ctx.fillStyle = '#0e1014';
  ctx.fillRect(0, 0, outCanvas.width, outCanvas.height);
  ctx.scale(dpr, dpr);

  ctx.drawImage(
    img,
    SINGLE_VIEW.tx, SINGLE_VIEW.ty,
    SINGLE_VIEW.natW * SINGLE_VIEW.scale, SINGLE_VIEW.natH * SINGLE_VIEW.scale
  );

  const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14);
  const baseName = (LAST_RUN.stem || 'single').replace(/[^\w.-]+/g, '_');
  const fileName = `photon_snap_${baseName}_${stamp}.png`;

  outCanvas.toBlob((blob) => {
    if (!blob) return;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = fileName;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    showToast(t('toast.snap_saved', { name: fileName }), 'success');
  }, 'image/png');
}

/* ---------- App Boot ---------- */

(async function init() {
  try {
    const rawSaved = localStorage.getItem(STORAGE_KEY);
    if (rawSaved) {
      const parsed = JSON.parse(rawSaved);
      if (parsed?.UI?.lang) UI.lang = parsed.UI.lang;
    }
  } catch (e) { }
  applyI18n();
  hydrateStaticIcons();
  initInspectorResizer();
  initSinglePanZoom();
  if (typeof initCompareModule === 'function') initCompareModule();
  await loadState();
  await refreshPresetsList();
  await loadBursts();
  await loadSchema(false);
  await loadHistory();
  refreshSysInfo();
  setInterval(refreshSysInfo, 3000);
  window.addEventListener('resize', () => {
    onViewportResized();
  });
})();