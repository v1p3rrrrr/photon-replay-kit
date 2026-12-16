const COMPARE_CAM = {
  zoom: 1,
  cx: 0.5,
  cy: 0.5,
  fitMode: true,
};

function updateCompareBadge() {
  const b = document.getElementById('compare_count_badge');
  if (b) b.textContent = String(COMPARE.slots.length);

  const gBtn = document.getElementById('cmp_mode_grid');
  const wBtn = document.getElementById('cmp_mode_wipe');
  if (gBtn && wBtn) {
    const isWipe = COMPARE.mode === 'wipe';
    gBtn.className = 'btn btn-sm join-item ' + (!isWipe ? 'btn-primary' : 'btn-ghost border border-base-content/20');
    wBtn.className = 'btn btn-sm join-item ' + (isWipe ? 'btn-primary' : 'btn-ghost border border-base-content/20');
  }
}

function revokeSlotBlob(slot) {
  if (!slot || !slot._blobUrl) return;
  const stillUsed = COMPARE.slots.some(s => s !== slot && s._blobUrl === slot._blobUrl);
  if (!stillUsed) {
    try { URL.revokeObjectURL(slot._blobUrl); } catch (e) { }
  }
}

function resetCompareCamera() {
  COMPARE_CAM.zoom = 1;
  COMPARE_CAM.cx = 0.5;
  COMPARE_CAM.cy = 0.5;
  COMPARE_CAM.fitMode = true;
}

function setCompareSlots(slots) {
  const next = (slots || []).slice(0, 6);
  for (const old of COMPARE.slots) {
    if (!next.includes(old)) revokeSlotBlob(old);
  }
  COMPARE.slots = next;
  if (COMPARE.slots.length < 2 && COMPARE.mode === 'wipe') {
    COMPARE.mode = 'grid';
  }
  COMPARE.wipeA = 0;
  COMPARE.wipeB = Math.min(1, Math.max(0, COMPARE.slots.length - 1));
  resetCompareCamera();
  updateCompareBadge();
  renderCompareStage();
}

function addSlotToCompare(slot) {
  if (!slot) return;
  const existingIdx = COMPARE.slots.findIndex(s => s.id === slot.id);
  if (existingIdx >= 0) {
    COMPARE.slots[existingIdx] = slot;
    updateCompareBadge();
    renderCompareStage();
    showToast(t('toast.cmp_updated', { n: COMPARE.slots.length }), 'info');
    return;
  }
  if (COMPARE.slots.length >= 6) {
    showToast(t('toast.cmp_max6'), 'warning');
    return;
  }
  COMPARE.slots.push(slot);
  if (COMPARE.slots.length === 1) resetCompareCamera();
  updateCompareBadge();
  renderCompareStage();
  showToast(t('toast.cmp_added', { n: COMPARE.slots.length }), 'success');
}

function removeCompareSlot(idx) {
  if (idx < 0 || idx >= COMPARE.slots.length) return;
  const [removed] = COMPARE.slots.splice(idx, 1);
  revokeSlotBlob(removed);
  if (COMPARE.slots.length < 2 && COMPARE.mode === 'wipe') {
    COMPARE.mode = 'grid';
  }
  COMPARE.wipeA = Math.min(COMPARE.wipeA, Math.max(0, COMPARE.slots.length - 1));
  COMPARE.wipeB = Math.min(COMPARE.wipeB, Math.max(0, COMPARE.slots.length - 1));
  if (COMPARE.wipeA === COMPARE.wipeB && COMPARE.slots.length >= 2) {
    COMPARE.wipeA = 0;
    COMPARE.wipeB = 1;
  }
  updateCompareBadge();
  renderCompareStage();
}

function clearCompareSlots() {
  for (const s of COMPARE.slots) revokeSlotBlob(s);
  COMPARE.slots = [];
  COMPARE.mode = 'grid';
  resetCompareCamera();
  updateCompareBadge();
  renderCompareStage();
}

function setCompareMode(mode) {
  if (mode === 'wipe' && COMPARE.slots.length < 2) {
    showToast(t('toast.cmp_need2_wipe'), 'warning');
    return;
  }
  COMPARE.mode = mode === 'wipe' ? 'wipe' : 'grid';
  if (COMPARE.mode === 'wipe' && COMPARE.wipeA === COMPARE.wipeB) {
    COMPARE.wipeA = 0;
    COMPARE.wipeB = 1;
  }
  updateCompareBadge();
  renderCompareStage();
}

async function fetchPairedJpgSlot(burstPath) {
  try {
    const url = '/api/ref-jpg?burst=' + encodeURIComponent(burstPath || '') + '&t=' + Date.now();
    const resp = await fetch(url);
    if (!resp.ok) return null;
    const blob = await resp.blob();
    const objUrl = URL.createObjectURL(blob);
    const jpgName = getActivePairedJpgInfo() || LAST_RUN.ref_jpg_name || t('cmp.phone_title');
    return {
      id: 'phone_paired_' + (burstPath || 'default'),
      title: t('cmp.phone_title'),
      sub: jpgName,
      url: objUrl,
      exif: '',
      kind: 'phone',
      _blobUrl: objUrl,
    };
  } catch (e) {
    return null;
  }
}

async function addPairedJpgToCompare() {
  const burstPath = LAST_RUN.burst_path || getActiveBurstPath();
  const slot = await fetchPairedJpgSlot(burstPath);
  if (!slot) {
    showToast(t('toast.cmp_phone_missing'), 'warning');
    return;
  }
  const idx = COMPARE.slots.findIndex(s => s.kind === 'phone' && s.id.startsWith('phone_paired_'));
  if (idx >= 0) {
    revokeSlotBlob(COMPARE.slots[idx]);
    COMPARE.slots[idx] = slot;
    updateCompareBadge();
    renderCompareStage();
    showToast(t('toast.cmp_phone_updated', { n: idx + 1 }), 'info');
    return;
  }
  if (COMPARE.slots.length >= 6) {
    showToast(t('toast.cmp_max6'), 'warning');
    return;
  }
  COMPARE.slots.unshift(slot);
  COMPARE.wipeA = 0;
  COMPARE.wipeB = Math.min(1, COMPARE.slots.length - 1);
  updateCompareBadge();
  renderCompareStage();
  showToast(t('toast.cmp_phone_added'), 'success');
}

function onCompareManualFiles(fileList) {
  if (!fileList || !fileList.length) return;
  let added = 0;
  for (const file of fileList) {
    if (!file.type.startsWith('image/') && !/\.(jpe?g|png|webp|bmp)$/i.test(file.name)) continue;
    if (COMPARE.slots.length >= 6) {
      showToast(t('toast.cmp_max6'), 'warning');
      break;
    }
    const objUrl = URL.createObjectURL(file);
    COMPARE.slots.push({
      id: 'manual_' + Date.now() + '_' + Math.random().toString(36).slice(2, 7),
      title: file.name,
      sub: `${(file.size / 1e6).toFixed(2)} MB · ${t('cmp.local_file')}`,
      url: objUrl,
      exif: '',
      kind: 'phone',
      _blobUrl: objUrl,
    });
    added++;
  }
  if (added > 0) {
    if (COMPARE.slots.length >= 2 && COMPARE.wipeA === COMPARE.wipeB) {
      COMPARE.wipeA = 0;
      COMPARE.wipeB = 1;
    }
    updateCompareBadge();
    if (UI.viewMode !== 'compare') setViewMode('compare');
    else renderCompareStage();
    showToast(t('toast.cmp_files_added', { n: added }), 'success');
  }
}

/* ---------- Synchronized Coordinate & Transform Engine ---------- */

function getGridClassForCount(n) {
  if (n <= 1) return 'grid-cols-1 grid-rows-1';
  if (n === 2) return 'grid-cols-2 grid-rows-1';
  if (n === 3) return 'grid-cols-3 grid-rows-1';
  if (n === 4) return 'grid-cols-2 grid-rows-2';
  return 'grid-cols-3 grid-rows-2';
}

function getSlotFitScale(vpEl, slot) {
  if (!vpEl || !slot || !slot.natW || !slot.natH) return 1;
  const cw = vpEl.clientWidth;
  const ch = vpEl.clientHeight;
  if (!cw || !ch) return 1;
  return Math.max(0.01, Math.min((cw - 8) / slot.natW, (ch - 8) / slot.natH));
}

function clampCompareCenter() {
  if (COMPARE_CAM.zoom <= 1.001) {
    COMPARE_CAM.cx = 0.5;
    COMPARE_CAM.cy = 0.5;
  } else {
    COMPARE_CAM.cx = Math.max(0.0, Math.min(1.0, COMPARE_CAM.cx));
    COMPARE_CAM.cy = Math.max(0.0, Math.min(1.0, COMPARE_CAM.cy));
  }
}

function updateCompareZoomLabel(refFitScale) {
  const lbl = document.getElementById('compare_zoom_lbl');
  if (!lbl) return;
  const pct = Math.round((refFitScale || 1) * COMPARE_CAM.zoom * 100);
  lbl.textContent = COMPARE_CAM.fitMode ? `Fit (${pct}%)` : `${pct}%`;
}

function applyAllCompareTransforms() {
  if (!COMPARE.slots.length) {
    updateCompareZoomLabel(1);
    return;
  }

  let refFit = null;

  if (COMPARE.mode === 'wipe' && COMPARE.slots.length >= 2) {
    const vp = document.getElementById('cmp_wipe_vp');
    if (!vp) return;
    for (const key of ['A', 'B']) {
      const slotIdx = key === 'A' ? COMPARE.wipeA : COMPARE.wipeB;
      const slot = COMPARE.slots[slotIdx];
      const img = document.getElementById('cmp_wipe_img_' + key);
      if (!slot || !img || !slot.natW || !slot.natH) continue;
      const fit = getSlotFitScale(vp, slot);
      if (refFit === null) refFit = fit;
      const s = fit * COMPARE_CAM.zoom;
      const rw = slot.natW * s;
      const rh = slot.natH * s;
      const tx = vp.clientWidth / 2 - COMPARE_CAM.cx * rw;
      const ty = vp.clientHeight / 2 - COMPARE_CAM.cy * rh;
      img.style.transform = `translate(${tx}px, ${ty}px) scale(${s})`;
    }
  } else {
    COMPARE.slots.forEach((slot, idx) => {
      const vp = document.getElementById('cmp_vp_' + idx);
      const img = document.getElementById('cmp_img_' + idx);
      if (!vp || !img || !slot.natW || !slot.natH) return;
      const fit = getSlotFitScale(vp, slot);
      if (refFit === null) refFit = fit;
      const s = fit * COMPARE_CAM.zoom;
      const rw = slot.natW * s;
      const rh = slot.natH * s;
      const tx = vp.clientWidth / 2 - COMPARE_CAM.cx * rw;
      const ty = vp.clientHeight / 2 - COMPARE_CAM.cy * rh;
      img.style.transform = `translate(${tx}px, ${ty}px) scale(${s})`;
    });
  }

  updateCompareZoomLabel(refFit || 1);
}

function compareZoomFit() {
  resetCompareCamera();
  applyAllCompareTransforms();
}

function compareZoomActual(actualScale) {
  if (!COMPARE.slots.length) return;
  let refSlot = null;
  let refVp = null;
  if (COMPARE.mode === 'wipe' && COMPARE.slots.length >= 2) {
    refVp = document.getElementById('cmp_wipe_vp');
    refSlot = COMPARE.slots[COMPARE.wipeA] || COMPARE.slots[0];
  } else {
    for (let i = 0; i < COMPARE.slots.length; i++) {
      const s = COMPARE.slots[i];
      if (s.natW && s.natH) {
        refSlot = s;
        refVp = document.getElementById('cmp_vp_' + i);
        break;
      }
    }
  }
  if (!refSlot || !refVp || !refSlot.natW) return;
  const fit = getSlotFitScale(refVp, refSlot);
  COMPARE_CAM.zoom = Math.max(0.25, Math.min(32, actualScale / fit));
  COMPARE_CAM.fitMode = false;
  clampCompareCenter();
  applyAllCompareTransforms();
}

function attachSyncedPanZoom(vpEl, getSlotFn) {
  if (!vpEl) return;

  vpEl.addEventListener('wheel', (e) => {
    const slot = getSlotFn();
    if (!slot || !slot.natW || !slot.natH) return;
    e.preventDefault();

    const rect = vpEl.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const vw = vpEl.clientWidth;
    const vh = vpEl.clientHeight;
    const fit = getSlotFitScale(vpEl, slot);

    const oldS = fit * COMPARE_CAM.zoom;
    const oldRw = slot.natW * oldS;
    const oldRh = slot.natH * oldS;
    const u = COMPARE_CAM.cx + (mx - vw / 2) / oldRw;
    const v = COMPARE_CAM.cy + (my - vh / 2) / oldRh;

    const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
    const nextZoom = Math.max(0.5, Math.min(40, COMPARE_CAM.zoom * factor));
    const newS = fit * nextZoom;
    const newRw = slot.natW * newS;
    const newRh = slot.natH * newS;

    COMPARE_CAM.zoom = nextZoom;
    COMPARE_CAM.fitMode = Math.abs(nextZoom - 1) < 0.01;
    COMPARE_CAM.cx = u - (mx - vw / 2) / newRw;
    COMPARE_CAM.cy = v - (my - vh / 2) / newRh;
    clampCompareCenter();
    applyAllCompareTransforms();
  }, { passive: false });

  let dragging = false;
  let lastX = 0;
  let lastY = 0;

  vpEl.addEventListener('mousedown', (e) => {
    if (e.button !== 0 || e.target.closest('.wipe-handle')) return;
    const slot = getSlotFn();
    if (!slot || !slot.natW) return;
    dragging = true;
    lastX = e.clientX;
    lastY = e.clientY;
    vpEl.classList.add('is-dragging');
  });

  window.addEventListener('mousemove', (e) => {
    if (!dragging) return;
    const slot = getSlotFn();
    if (!slot || !slot.natW || !slot.natH) return;
    const dx = e.clientX - lastX;
    const dy = e.clientY - lastY;
    lastX = e.clientX;
    lastY = e.clientY;

    const fit = getSlotFitScale(vpEl, slot);
    const s = fit * COMPARE_CAM.zoom;
    const rw = slot.natW * s;
    const rh = slot.natH * s;

    COMPARE_CAM.cx -= dx / rw;
    COMPARE_CAM.cy -= dy / rh;
    COMPARE_CAM.fitMode = false;
    clampCompareCenter();
    applyAllCompareTransforms();
  });

  window.addEventListener('mouseup', () => {
    if (!dragging) return;
    dragging = false;
    vpEl.classList.remove('is-dragging');
  });

  vpEl.addEventListener('dblclick', (e) => {
    if (e.target.closest('.wipe-handle')) return;
    const slot = getSlotFn();
    if (!slot || !slot.natW || !slot.natH) return;

    if (!COMPARE_CAM.fitMode && COMPARE_CAM.zoom > 1.05) {
      compareZoomFit();
      return;
    }

    const rect = vpEl.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const vw = vpEl.clientWidth;
    const vh = vpEl.clientHeight;
    const fit = getSlotFitScale(vpEl, slot);
    const oldRw = slot.natW * fit * COMPARE_CAM.zoom;
    const oldRh = slot.natH * fit * COMPARE_CAM.zoom;
    const u = COMPARE_CAM.cx + (mx - vw / 2) / oldRw;
    const v = COMPARE_CAM.cy + (my - vh / 2) / oldRh;

    const targetZoom = Math.max(1.5, 1.0 / fit);
    const newRw = slot.natW * fit * targetZoom;
    const newRh = slot.natH * fit * targetZoom;
    COMPARE_CAM.zoom = targetZoom;
    COMPARE_CAM.fitMode = false;
    COMPARE_CAM.cx = u - (mx - vw / 2) / newRw;
    COMPARE_CAM.cy = v - (my - vh / 2) / newRh;
    clampCompareCenter();
    applyAllCompareTransforms();
  });
}

/* ---------- Stage Rendering ---------- */

function renderCompareStage() {
  const stage = document.getElementById('compare_stage');
  if (!stage) return;

  if (!COMPARE.slots.length) {
    stage.innerHTML = `
      <div class="h-full flex items-center justify-center p-4">
        <div class="max-w-lg w-full text-center border border-dashed border-base-content/25 rounded-box bg-base-100/75 p-8 space-y-3">
          <div class="text-base font-semibold text-base-content">${esc(t('cmp.empty_title'))}</div>
          <p class="text-sm text-base-content/80 leading-relaxed">${esc(t('cmp.empty_desc'))}</p>
          <div class="flex flex-wrap justify-center gap-2 pt-2">
            <button type="button" class="btn btn-sm btn-primary btn-soft" onclick="addPairedJpgToCompare()">${esc(t('cmp.load_phone_btn'))}</button>
            <button type="button" class="btn btn-sm btn-ghost border border-base-content/20" onclick="document.getElementById('compare_upload_input').click()">${esc(t('cmp.pick_disk_btn'))}</button>
          </div>
        </div>
      </div>`;
    updateCompareZoomLabel(1);
    return;
  }

  if (COMPARE.mode === 'wipe' && COMPARE.slots.length >= 2) {
    renderWipeStage(stage);
  } else {
    renderGridStage(stage);
  }
}

function renderGridStage(stage) {
  const n = COMPARE.slots.length;
  const grid = document.createElement('div');
  grid.className = `h-full w-full grid gap-2 min-h-0 ${getGridClassForCount(n)}`;

  COMPARE.slots.forEach((slot, idx) => {
    const cell = document.createElement('div');
    cell.className = 'flex flex-col min-w-0 min-h-0 bg-base-100 border border-base-content/20 rounded-box overflow-hidden';

    const hdr = document.createElement('div');
    hdr.className = 'h-9 shrink-0 px-2.5 bg-base-200 border-b border-base-content/15 flex items-center justify-between gap-2 text-sm';

    const pillCls = slot.kind === 'phone' ? 'badge-success' : (slot.kind === 'sweep' ? 'badge-info' : 'badge-primary');
    hdr.innerHTML = `
      <div class="flex items-center gap-2 min-w-0">
        <span class="badge badge-sm ${pillCls} shrink-0">${idx + 1}</span>
        <span class="font-semibold text-base-content truncate" title="${esc(slot.sub || slot.title)}">${esc(slot.title)}</span>
        <span class="text-sm text-base-content/75 truncate hidden xl:inline">${esc(slot.sub || '')}</span>
      </div>
      <div class="flex items-center gap-1.5 shrink-0">
        <span id="cmp_res_${idx}" class="studio-mono text-sm text-base-content/75"></span>
        ${slot.exif ? '<button type="button" class="btn btn-sm btn-ghost px-2 cmp-exif-btn">EXIF</button>' : ''}
        <button type="button" class="btn btn-sm btn-ghost px-1.5 text-base-content/75 hover:text-error cmp-del-btn" title="${esc(t('cmp.remove_slot'))}">${icon('x', 'w-4 h-4')}</button>
      </div>`;

    if (slot.exif) {
      hdr.querySelector('.cmp-exif-btn').onclick = () => {
        showExif(slot.exif);
        setInspectorTab('exif');
      };
    }
    hdr.querySelector('.cmp-del-btn').onclick = () => removeCompareSlot(idx);

    const vp = document.createElement('div');
    vp.id = 'cmp_vp_' + idx;
    vp.className = 'flex-1 min-h-0 relative overflow-hidden pan-surface studio-canvas-bg';

    const img = document.createElement('img');
    img.id = 'cmp_img_' + idx;
    img.src = slot.url;
    img.alt = slot.title;
    img.className = 'absolute top-0 left-0 max-w-none max-h-none pointer-events-none select-none origin-top-left will-change-transform';
    img.onload = () => {
      slot.natW = img.naturalWidth;
      slot.natH = img.naturalHeight;
      const resEl = document.getElementById('cmp_res_' + idx);
      if (resEl) resEl.textContent = `${slot.natW}×${slot.natH}`;
      const hData = computeImageRgbHistogram(img);
      renderRgbHistogramOnCanvas(hCanvas, hData);
      updateHistogramVisibility();
      applyAllCompareTransforms();
    };

    vp.appendChild(img);
    const hCanvas = document.createElement('canvas');
    hCanvas.id = 'cmp_hist_' + idx;
    hCanvas.className = 'hist-hud absolute bottom-2 left-2 w-36 h-12 rounded-lg pointer-events-none z-20 shadow-xl border border-white/10';
    vp.appendChild(hCanvas);
    attachSyncedPanZoom(vp, () => COMPARE.slots[idx]);
    cell.appendChild(hdr);
    cell.appendChild(vp);
    grid.appendChild(cell);
  });

  stage.innerHTML = '';
  stage.appendChild(grid);
  requestAnimationFrame(() => applyAllCompareTransforms());
}

function renderWipeStage(stage) {
  const slotA = COMPARE.slots[COMPARE.wipeA] || COMPARE.slots[0];
  const slotB = COMPARE.slots[COMPARE.wipeB] || COMPARE.slots[1];
  const posPct = Math.round(COMPARE.wipePos * 1000) / 10;

  const optsA = COMPARE.slots.map((s, i) => `<option value="${i}" ${i === COMPARE.wipeA ? 'selected' : ''}>${i + 1}. ${esc(s.title)}</option>`).join('');
  const optsB = COMPARE.slots.map((s, i) => `<option value="${i}" ${i === COMPARE.wipeB ? 'selected' : ''}>${i + 1}. ${esc(s.title)}</option>`).join('');

  stage.innerHTML = `
    <div class="h-full w-full flex flex-col min-h-0 bg-base-100 border border-base-content/20 rounded-box overflow-hidden">
      <div class="h-10 shrink-0 px-3 bg-base-200 border-b border-base-content/15 flex items-center justify-between gap-2 text-sm">
        <div class="flex items-center gap-2 min-w-0">
          <span class="badge badge-sm badge-success">${esc(t('cmp.wipe_left'))}</span>
          <select id="cmp_wipe_sel_a" class="select select-sm bg-base-300 border-base-content/20 max-w-[220px] text-sm">${optsA}</select>
        </div>
        <span class="text-sm text-base-content/75 hidden xl:inline">${esc(t('cmp.wipe_hint'))}</span>
        <div class="flex items-center gap-2 min-w-0">
          <select id="cmp_wipe_sel_b" class="select select-sm bg-base-300 border-base-content/20 max-w-[220px] text-sm">${optsB}</select>
          <span class="badge badge-sm badge-primary">${esc(t('cmp.wipe_right'))}</span>
        </div>
      </div>

      <div id="cmp_wipe_vp" class="flex-1 min-h-0 relative overflow-hidden pan-surface studio-canvas-bg">
        <img id="cmp_wipe_img_B" src="${esc(slotB.url)}" alt="${esc(slotB.title)}"
             class="absolute top-0 left-0 max-w-none max-h-none pointer-events-none select-none origin-top-left will-change-transform">
        <div id="cmp_wipe_clip_A" class="absolute inset-0 pointer-events-none" style="clip-path: inset(0 ${100 - posPct}% 0 0);">
          <img id="cmp_wipe_img_A" src="${esc(slotA.url)}" alt="${esc(slotA.title)}"
               class="absolute top-0 left-0 max-w-none max-h-none pointer-events-none select-none origin-top-left will-change-transform">
        </div>
        <canvas id="cmp_wipe_hist_A" class="hist-hud absolute bottom-3 left-3 w-36 h-12 rounded-lg pointer-events-none z-20 shadow-xl border border-white/10"></canvas>
<canvas id="cmp_wipe_hist_B" class="hist-hud absolute bottom-3 right-3 w-36 h-12 rounded-lg pointer-events-none z-20 shadow-xl border border-white/10"></canvas>
        <div id="cmp_wipe_bar" class="wipe-handle absolute top-0 bottom-0 w-0.5 bg-white/90 shadow-[0_0_8px_rgba(0,0,0,0.85)] cursor-ew-resize z-10"
             style="left: ${posPct}%;">
          <div class="wipe-handle absolute top-1/2 -translate-x-1/2 -translate-y-1/2 w-8 h-8 rounded-full bg-base-100/95 border-2 border-white text-white text-sm font-bold flex items-center justify-center shadow-lg">
            ↔
          </div>
        </div>
      </div>
    </div>`;

  const selA = document.getElementById('cmp_wipe_sel_a');
  const selB = document.getElementById('cmp_wipe_sel_b');
  if (selA) selA.onchange = () => { COMPARE.wipeA = Number(selA.value); renderCompareStage(); };
  if (selB) selB.onchange = () => { COMPARE.wipeB = Number(selB.value); renderCompareStage(); };

  const vp = document.getElementById('cmp_wipe_vp');
  const imgA = document.getElementById('cmp_wipe_img_A');
  const imgB = document.getElementById('cmp_wipe_img_B');
  const clipA = document.getElementById('cmp_wipe_clip_A');
  const bar = document.getElementById('cmp_wipe_bar');

  imgA.onload = () => {
    slotA.natW = imgA.naturalWidth;
    slotA.natH = imgA.naturalHeight;
    applyAllCompareTransforms();
    const hA = computeImageRgbHistogram(imgA);
    renderRgbHistogramOnCanvas(document.getElementById('cmp_wipe_hist_A'), hA);
    updateHistogramVisibility();
  };
  imgB.onload = () => {
    slotB.natW = imgB.naturalWidth;
    slotB.natH = imgB.naturalHeight;
    applyAllCompareTransforms();
    const hB = computeImageRgbHistogram(imgB);
    renderRgbHistogramOnCanvas(document.getElementById('cmp_wipe_hist_B'), hB);
    updateHistogramVisibility();
  };

  attachSyncedPanZoom(vp, () => slotA.natW ? slotA : slotB);

  let slidingWipe = false;
  bar.addEventListener('mousedown', (e) => {
    e.preventDefault();
    e.stopPropagation();
    slidingWipe = true;
  });
  window.addEventListener('mousemove', (e) => {
    if (!slidingWipe) return;
    const rect = vp.getBoundingClientRect();
    if (!rect.width) return;
    COMPARE.wipePos = Math.max(0.02, Math.min(0.98, (e.clientX - rect.left) / rect.width));
    const p = Math.round(COMPARE.wipePos * 1000) / 10;
    clipA.style.clipPath = `inset(0 ${100 - p}% 0 0)`;
    bar.style.left = `${p}%`;
  });
  window.addEventListener('mouseup', () => {
    slidingWipe = false;
  });

  requestAnimationFrame(() => applyAllCompareTransforms());
}

function onEnterCompareView() {
  updateCompareBadge();
  renderCompareStage();
}

function resizeCompareView() {
  if (UI.viewMode === 'compare') {
    applyAllCompareTransforms();
  }
}

function initCompareModule() {
  const stage = document.getElementById('compare_stage');
  if (stage) {
    stage.addEventListener('dragover', (e) => {
      e.preventDefault();
      stage.classList.add('ring-2', 'ring-primary', 'ring-inset');
    });
    stage.addEventListener('dragleave', () => {
      stage.classList.remove('ring-2', 'ring-primary', 'ring-inset');
    });
    stage.addEventListener('drop', (e) => {
      e.preventDefault();
      stage.classList.remove('ring-2', 'ring-primary', 'ring-inset');
      if (e.dataTransfer?.files?.length) {
        onCompareManualFiles(e.dataTransfer.files);
      }
    });
  }
  updateCompareBadge();
  renderCompareStage();
}

function takeCompareSnapshot() {
  if (!COMPARE.slots.length) {
    showToast(t('toast.no_result'), 'warning');
    return;
  }

  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14);
  const baseName = (LAST_RUN.stem || 'compare').replace(/[^\w.-]+/g, '_');

  if (COMPARE.mode === 'wipe' && COMPARE.slots.length >= 2) {
    const vp = document.getElementById('cmp_wipe_vp');
    const slotA = COMPARE.slots[COMPARE.wipeA];
    const slotB = COMPARE.slots[COMPARE.wipeB];
    const imgA = document.getElementById('cmp_wipe_img_A');
    const imgB = document.getElementById('cmp_wipe_img_B');
    if (!vp || !imgA || !imgB) return;

    const vw = vp.clientWidth;
    const vh = vp.clientHeight;
    const outCanvas = document.createElement('canvas');
    outCanvas.width = Math.round(vw * dpr);
    outCanvas.height = Math.round(vh * dpr);

    const ctx = outCanvas.getContext('2d', { colorSpace: 'srgb' });
    ctx.fillStyle = '#0e1014';
    ctx.fillRect(0, 0, outCanvas.width, outCanvas.height);
    ctx.scale(dpr, dpr);

    const fitB = getSlotFitScale(vp, slotB);
    const sB = fitB * COMPARE_CAM.zoom;
    const txB = vw / 2 - COMPARE_CAM.cx * (slotB.natW * sB);
    const tyB = vh / 2 - COMPARE_CAM.cy * (slotB.natH * sB);
    ctx.drawImage(imgB, txB, tyB, slotB.natW * sB, slotB.natH * sB);

    const wipeX = vw * COMPARE.wipePos;
    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 0, wipeX, vh);
    ctx.clip();

    const fitA = getSlotFitScale(vp, slotA);
    const sA = fitA * COMPARE_CAM.zoom;
    const txA = vw / 2 - COMPARE_CAM.cx * (slotA.natW * sA);
    const tyA = vh / 2 - COMPARE_CAM.cy * (slotA.natH * sA);
    ctx.drawImage(imgA, txA, tyA, slotA.natW * sA, slotA.natH * sA);
    ctx.restore();

    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(wipeX, 0);
    ctx.lineTo(wipeX, vh);
    ctx.stroke();

    const drawPill = (text, x, y, align) => {
      ctx.font = '12px system-ui, sans-serif';
      const tw = ctx.measureText(text).width;
      const padX = 8, padY = 4, h = 22, w = tw + padX * 2;
      const rx = align === 'right' ? x - w : x;
      ctx.fillStyle = 'rgba(18, 20, 25, 0.85)';
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.2)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.roundRect(rx, y, w, h, 4);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = '#f1f3f7';
      ctx.fillText(text, rx + padX, y + 15);
    };
    drawPill(`A: ${slotA.title}`, 12, 12, 'left');
    drawPill(`B: ${slotB.title}`, vw - 12, 12, 'right');

    const fileName = `photon_snap_wipe_${baseName}_${stamp}.png`;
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
    return;
  }

  const stage = document.getElementById('compare_stage');
  if (!stage) return;
  const sw = stage.clientWidth;
  const sh = stage.clientHeight;
  const outCanvas = document.createElement('canvas');
  outCanvas.width = Math.round(sw * dpr);
  outCanvas.height = Math.round(sh * dpr);

  const ctx = outCanvas.getContext('2d', { colorSpace: 'srgb' });
  ctx.fillStyle = '#0e1014';
  ctx.fillRect(0, 0, outCanvas.width, outCanvas.height);
  ctx.scale(dpr, dpr);

  const stageRect = stage.getBoundingClientRect();
  COMPARE.slots.forEach((slot, idx) => {
    const vp = document.getElementById('cmp_vp_' + idx);
    const img = document.getElementById('cmp_img_' + idx);
    if (!vp || !img || !slot.natW) return;

    const cell = vp.parentElement;
    const cellRect = cell.getBoundingClientRect();
    const ox = cellRect.left - stageRect.left;
    const oy = cellRect.top - stageRect.top;
    const cw = cell.clientWidth;
    const ch = cell.clientHeight;
    const vpw = vp.clientWidth;
    const vph = vp.clientHeight;
    const hdrH = ch - vph;

    ctx.fillStyle = '#181a20';
    ctx.fillRect(ox, oy, cw, hdrH);
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.15)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(ox, oy + hdrH);
    ctx.lineTo(ox + cw, oy + hdrH);
    ctx.stroke();

    ctx.font = 'bold 12px system-ui, sans-serif';
    ctx.fillStyle = slot.kind === 'phone' ? '#34d399' : '#60a5fa';
    ctx.fillText(`${idx + 1}.`, ox + 8, oy + 18);
    ctx.fillStyle = '#f1f3f7';
    ctx.fillText(slot.title, ox + 24, oy + 18);

    ctx.save();
    ctx.beginPath();
    ctx.rect(ox, oy + hdrH, vpw, vph);
    ctx.clip();

    const fit = getSlotFitScale(vp, slot);
    const s = fit * COMPARE_CAM.zoom;
    const rw = slot.natW * s;
    const rh = slot.natH * s;
    const tx = ox + vpw / 2 - COMPARE_CAM.cx * rw;
    const ty = (oy + hdrH) + vph / 2 - COMPARE_CAM.cy * rh;
    ctx.drawImage(img, tx, ty, rw, rh);
    ctx.restore();

    ctx.strokeStyle = 'rgba(255, 255, 255, 0.15)';
    ctx.strokeRect(ox, oy, cw, ch);
  });

  const fileName = `photon_snap_grid_${baseName}_${stamp}.png`;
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