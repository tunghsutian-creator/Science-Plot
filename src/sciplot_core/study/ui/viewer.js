// The fit size is 100%. Keep the point beneath the cursor fixed while zooming.
const viewport = document.querySelector('#viewport')
const photo = document.querySelector('#photo')
let scale = 1, x = 0, y = 0, drag, source
const clamp = (value, limit) => Math.min(limit, Math.max(-limit, value))

function paint() {
  const w = viewport.clientWidth, h = viewport.clientHeight
  const ratio = Math.min(w / photo.naturalWidth, h / photo.naturalHeight)
  if (!Number.isFinite(ratio)) return
  photo.style.width = photo.naturalWidth * ratio + 'px'
  x = clamp(x, Math.max(0, (photo.naturalWidth * ratio * scale - w) / 2))
  y = clamp(y, Math.max(0, (photo.naturalHeight * ratio * scale - h) / 2))
  photo.style.transform = `translate(${x}px, ${y}px) scale(${scale})`
  const box = photo.getBoundingClientRect(), frame = viewport.getBoundingClientRect()
  Object.assign(document.querySelector('#markers').style, {
    left:(box.left-frame.left)+'px', top:(box.top-frame.top)+'px',
    width:box.width+'px', height:box.height+'px'
  })
}

export function zoom(next, cx = 0, cy = 0) {
  const factor = next / scale
  x = cx + (x - cx) * factor
  y = cy + (y - cy) * factor
  scale = next
  viewport.classList.toggle('magnified', scale > 1)
  for (const b of document.querySelectorAll('[data-scale]'))
    b.setAttribute('aria-pressed', Number(b.dataset.scale) === scale)
  paint()
}

export function showPhoto(name, url, fallback, notify) {
  if (url === source) return
  source = url
  drag = null
  zoom(1)
  photo.alt = name
  photo.src = fallback
  const full = new Image()
  full.fetchPriority = 'high'
  full.onload = () => { if (source === url) photo.src = url }
  full.onerror = () => {
    if (source === url) {
      source = null
      notify('高清预览暂不可用，可打开矢量 PDF')
    }
  }
  full.src = url
}

photo.onload = paint
new ResizeObserver(paint).observe(viewport)
viewport.addEventListener('wheel', e => {
  if (e.ctrlKey || !e.deltaY) return
  e.preventDefault()
  const rect = viewport.getBoundingClientRect()
  zoom(Math.max(1, Math.min(2, scale - Math.sign(e.deltaY) * .5)),
    e.clientX - rect.left - rect.width / 2, e.clientY - rect.top - rect.height / 2)
}, {passive:false})
viewport.onpointerdown = e => {
  if (e.altKey || viewport.classList.contains("pointing") || e.target.closest("button")) return
  if (scale === 1 || !e.isPrimary || e.button !== 0) return
  viewport.setPointerCapture(e.pointerId)
  drag = {x:e.clientX - x, y:e.clientY - y}
}
viewport.onpointermove = e => {
  if (!drag || !viewport.hasPointerCapture(e.pointerId)) return
  x = e.clientX - drag.x
  y = e.clientY - drag.y
  paint()
}
viewport.onlostpointercapture = () => { drag = null }
