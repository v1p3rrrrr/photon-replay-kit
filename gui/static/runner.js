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
    showCameraInfo(s.camera);
    if (s.sweep) showSweepResults(s.sweep);
    else showResults(s.files, s.exif);
  } else {
    st.className = 'err';
    st.textContent = `Ошибка (код ${s.code})`;
  }
  setButtonsBusy(false);
}

function showCameraInfo(cam) {
  const el = document.getElementById('camera_info');
  if (!el) return;
  if (!cam) {
    el.style.display = 'none';
    return;
  }
  const model = [cam.make, cam.model].filter(Boolean).join(' ') || 'Камера';
  const parts = [
    `📷 <b>${esc(model)}</b>`,
    cam.camera_id != null ? `ID ${esc(cam.camera_id)}` : null,
    `${cam.width}×${cam.height} (${esc(cam.cfa || '?')})`,
    cam.frames ? `${cam.frames} к.` : null,
    cam.iso ? `ISO ${cam.iso}` : null,
    cam.focal_mm ? `${cam.focal_mm} мм` : null,
    cam.source ? esc(cam.source) : null,
    cam.has_gainmap ? 'GainMap ✔' : null,
  ].filter(Boolean);

  let noiseBadge = '';
  if (cam.noise_prior) {
    noiseBadge = `<span class="cam-pill ok">NoiseStore ID=${esc(cam.noise_prior.physical_id)} (${cam.noise_prior.bin_samples} семпл.)</span>`;
  } else if (cam.noise_source) {
    noiseBadge = `<span class="cam-pill">Шум: ${esc(cam.noise_source)}</span>`;
  }
  el.innerHTML = `<div class="cam-line">${parts.join(' · ')} ${noiseBadge}</div>`;
  el.style.display = 'block';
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