const HIST_CACHE = new Map();

function computeImageRgbHistogram(img) {
  if (!img || !img.naturalWidth || !img.naturalHeight) return null;
  const key = `${img.src}_${img.naturalWidth}x${img.naturalHeight}`;
  if (HIST_CACHE.has(key)) return HIST_CACHE.get(key);

  const maxDim = 384;
  const scale = Math.min(1, maxDim / Math.max(img.naturalWidth, img.naturalHeight));
  const sw = Math.max(16, Math.round(img.naturalWidth * scale));
  const sh = Math.max(16, Math.round(img.naturalHeight * scale));

  const off = document.createElement('canvas');
  off.width = sw;
  off.height = sh;
  const ctx = off.getContext('2d', { willReadFrequently: true });
  ctx.drawImage(img, 0, 0, sw, sh);

  const imgData = ctx.getImageData(0, 0, sw, sh);
  const data = imgData.data;
  const r = new Uint32Array(256);
  const g = new Uint32Array(256);
  const b = new Uint32Array(256);

  for (let i = 0; i < data.length; i += 4) {
    r[data[i]]++;
    g[data[i + 1]]++;
    b[data[i + 2]]++;
  }

  let peak = 1;
  // Ignore clipped edges 0 and 255 when scaling vertical peak
  for (let i = 1; i < 255; i++) {
    if (r[i] > peak) peak = r[i];
    if (g[i] > peak) peak = g[i];
    if (b[i] > peak) peak = b[i];
  }

  const result = { r, g, b, peak, total: sw * sh };
  if (HIST_CACHE.size > 40) HIST_CACHE.clear();
  HIST_CACHE.set(key, result);
  return result;
}

function renderRgbHistogramOnCanvas(canvasEl, histData) {
  if (!canvasEl || !histData) return;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const w = canvasEl.clientWidth || 160;
  const h = canvasEl.clientHeight || 56;
  if (!w || !h) return;

  canvasEl.width = Math.round(w * dpr);
  canvasEl.height = Math.round(h * dpr);
  const ctx = canvasEl.getContext('2d');
  ctx.scale(dpr, dpr);

  // Background box
  ctx.fillStyle = 'rgba(14, 16, 20, 0.85)';
  ctx.fillRect(0, 0, w, h);

  // Vertical tone markers (Shadows 64, Midtones 128, Highlights 192)
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.08)';
  ctx.lineWidth = 1;
  for (const bin of [64, 128, 192]) {
    const x = Math.round((bin / 255) * w);
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, h);
    ctx.stroke();
  }

  // Draw additive R, G, B channels
  ctx.save();
  ctx.globalCompositeOperation = 'screen';

  const channels = [
    { data: histData.r, stroke: 'rgba(239, 68, 68, 0.95)', fill: 'rgba(239, 68, 68, 0.28)' },
    { data: histData.g, stroke: 'rgba(34, 197, 94, 0.95)', fill: 'rgba(34, 197, 94, 0.28)' },
    { data: histData.b, stroke: 'rgba(59, 130, 246, 0.95)', fill: 'rgba(59, 130, 246, 0.28)' },
  ];

  for (const ch of channels) {
    ctx.strokeStyle = ch.stroke;
    ctx.fillStyle = ch.fill;
    ctx.lineWidth = 1.25;
    ctx.beginPath();
    ctx.moveTo(0, h);

    for (let bin = 0; bin < 256; bin++) {
      const x = (bin / 255) * w;
      const count = histData.data ? histData.data[bin] : ch.data[bin];
      const norm = Math.min(1.0, count / histData.peak);
      const y = h - (norm * (h - 4));
      ctx.lineTo(x, y);
    }
    ctx.lineTo(w, h);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
  }
  ctx.restore();

  // Subtle border
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.16)';
  ctx.lineWidth = 1;
  ctx.strokeRect(0, 0, w, h);
}

function updateHistogramVisibility() {
  const show = Boolean(UI.showHistogram);
  document.querySelectorAll('.hist-hud').forEach(el => {
    el.classList.toggle('hidden', !show);
  });
  document.querySelectorAll('.btn-hist-toggle').forEach(btn => {
    btn.classList.toggle('btn-primary', show);
    btn.classList.toggle('btn-ghost', !show);
  });
}

function toggleHistogram() {
  UI.showHistogram = !UI.showHistogram;
  saveState();
  updateHistogramVisibility();
}