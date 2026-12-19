"""Offline wallpaper refraction for the study viewer's decorative surfaces."""

OPTICS_JS = r"""
/*
 * Adapted from gentpan/liquidglass (glass profile) and
 * dpawlikowski/liquid-glass (isolated background layer).
 *
 * MIT License
 *
 * Copyright (c) 2026 gentpan
 * Copyright (c) 2026 liquid-glass contributors
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */
function startOptics() {
  if (startOptics.refresh) return startOptics.refresh();
  const wall = document.getElementById('wall');
  if (!wall || !window.ResizeObserver || !window.matchMedia) return;
  const url = getComputedStyle(wall).backgroundImage.match(/^url\(["']?(data:image\/.+?)["']?\)$/);
  if (!url) return;

  // Tabulate Snell's law for a rounded lip. Incidence goes to zero at the flat centre.
  const bend = Float32Array.from({length: 257}, (_, i) => {
    const s = (i / 256) ** 2;
    return Math.tan(Math.asin(s) - Math.asin(s / 1.5));
  });
  const photo = new Image();
  const reduce = matchMedia('(prefers-reduced-transparency: reduce), (forced-colors: active)');
  const layers = new Map();
  let frame = 0;

  function paint(lens, canvas, bg, scale) {
    const box = canvas.getBoundingClientRect();
    if (!box.width || !box.height || box.bottom < 0 || box.top > innerHeight) return;
    const dpr = Math.min(devicePixelRatio, 2, Math.sqrt(1000000 / (box.width * box.height)));
    const w = Math.round(box.width * dpr), h = Math.round(box.height * dpr);
    const radius = parseFloat(getComputedStyle(lens).borderTopLeftRadius) - lens.clientLeft;
    const r = Math.min(w / 2, h / 2, radius * dpr);
    if (!(r > 0)) return;
    const rim = Math.min(r, 24 * dpr);
    const geometry = [box.left, box.top, w, h, r, dpr, bg.width, bg.height].join();
    if (canvas.dataset.geometry === geometry) return;
    const ctx = canvas.getContext('2d', {willReadFrequently: true});
    if (!ctx) return;
    canvas.width = w;
    canvas.height = h;

    // Match #wall's centre / cover crop. Only the embedded artwork is sampled.
    const pw = photo.naturalWidth * scale, ph = photo.naturalHeight * scale;
    ctx.drawImage(photo, (bg.left + (bg.width - pw) / 2 - box.left) * dpr,
                  (bg.top + (bg.height - ph) / 2 - box.top) * dpr, pw * dpr, ph * dpr);
    const source = ctx.getImageData(0, 0, w, h).data;
    const overlay = ctx.createImageData(w, h);
    const out = overlay.data;
    for (let y = 0; y < h; y++) {
      const dy = Math.max(r - y - .5, 0) - Math.max(y + .5 + r - h, 0);
      for (let x = 0; x < w; x++) {
        const dx = Math.max(r - x - .5, 0) - Math.max(x + .5 + r - w, 0);
        const distance = Math.sqrt(dx * dx + dy * dy);
        const inset = r - distance;
        if (inset < 0 || inset >= rim) continue;
        const t = 1 - inset / rim;
        const shift = rim * bend[Math.round(256 * t)] / distance;
        const sample = 4 * (Math.round(y + dy * shift) * w + Math.round(x + dx * shift));
        const index = 4 * (y * w + x);
        const light = (.6 * dx + .8 * dy) / distance;
        const glint = (16 + 64 * Math.max(light, -.45 * light)) * Math.exp(-inset / (1.5 * dpr));
        out[index] = source[sample] + glint;
        out[index + 1] = source[sample + 1] + glint;
        out[index + 2] = source[sample + 2] + glint;
        out[index + 3] = source[sample + 3] * t * (2 - t);
      }
    }
    ctx.putImageData(overlay, 0, 0);
    canvas.dataset.geometry = geometry;
  }

  function render() {
    const bg = wall.getBoundingClientRect();
    const scale = Math.max(bg.width / photo.naturalWidth, bg.height / photo.naturalHeight);
    for (const [lens, canvas] of layers) {
      canvas.style.display = reduce.matches ? 'none' : 'block';
      if (reduce.matches || !photo.naturalWidth) continue;
      try { paint(lens, canvas, bg, scale); }
      catch { canvas.style.display = 'none'; }  // Preserve the CSS frost if pixels are unavailable.
    }
  }
  function schedule() {
    if (!frame && photo.naturalWidth) frame = requestAnimationFrame(() => {
      frame = 0;
      render();
    });
  }
  const observer = new ResizeObserver(schedule);
  startOptics.refresh = () => {
    for (const [lens, canvas] of layers) {
      if (!lens.isConnected || !lens.contains(canvas)) {
        observer.unobserve(lens);
        layers.delete(lens);
      }
    }
    for (const lens of document.querySelectorAll('.lens')) {
      if (layers.has(lens)) continue;
      const canvas = document.createElement('canvas');
      canvas.className = 'lens-optics';
      canvas.setAttribute('aria-hidden', 'true');
      canvas.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:-1;opacity:var(--lens-opacity,.65)';
      lens.append(canvas);
      layers.set(lens, canvas);
      observer.observe(lens);
    }
    schedule();
  };
  observer.observe(wall);
  window.addEventListener('scroll', schedule, {capture: true, passive: true});
  reduce.addEventListener?.('change', schedule);
  // WebKit can suspend animation frames before a background tab first becomes visible.
  photo.onload = render;
  photo.src = url[1];
  startOptics.refresh();
}
"""
