import { html, sizes, icon, url } from './common.js'

export function panelsView(groups,layout,state) {
  const sheet = layout==='sheet'
  function tile(p,anchor) {
    const name = p.name
    const [w,h] = p.panel_size.split('x')
    const note = state.context.panel_notes[name] || state.context.panel_pins[name]?.length
    const locked = state.locked_panels.includes(name)
    const status = {stale:'待刷新',statistics_pending:'待复核'}[p.status]
    const highlight = p.samples.includes(state.context.selected_sample)
    const size = p.panel_size==='60x55' ? '' : sizes(p.panel_size)+' mm'
    return `<button class="tile ${highlight ? 'highlight' : ''}" data-panel="${html(name)}" ${anchor}
      title="${html(name)}" aria-label="${html(name)}${locked?' 已锁定':''}${note?' 有批注':''}" style="--span:${p.span}">
      <img loading="lazy" width="${w*10}" height="${h*10}" alt="" draggable="false"
        src="/api/preview/${url(name)}.png?v=${state.generation}">
      ${sheet ? '' : `<span class="caption row"><b>${html(name)}</b>
        ${size ? `<small>${size}</small>` : ''}
        <span class="badges row">${note ? icon('note') : ''}${locked ? icon('lock') : ''}
        ${status ? `<span class="danger">${status}</span>` : ''}</span></span>`}</button>`
  }
  const rows = groups.map(g => {
    const cells = g.panels.map((p,j) => tile(p, !sheet && !j ? `id="g${g.index}"` : '')).join('')
    return sheet ? `<article id="g${g.index}"><h2>${html(g.title)}</h2><div class="sheet">${cells}</div></article>` : cells
  }).join('')
  return sheet ? rows : `<div class="grid">${rows}</div>`
}

export function navigate(tile,key) {
  const cells = Array.from(document.querySelectorAll('.tile'))
  let next = cells[0]
  if (tile) {
    if (key==='arrowleft' || key==='arrowright') {
      next = cells[cells.indexOf(tile)+(key==='arrowleft' ? -1 : 1)]
    } else {
      const r = tile.getBoundingClientRect(), down = key==='arrowdown'
      let best = Infinity
      next = null
      for (const cell of cells) {
        const b = cell.getBoundingClientRect()
        const distance = down ? b.top-r.bottom : r.top-b.bottom
        if (distance < -0.5) continue
        const score = distance+Math.abs((r.left+r.right-b.left-b.right)/2)*.3
        if (score<best) { next=cell; best=score }
      }
    }
  }
  next?.focus({preventScroll:true})
  next?.scrollIntoView({block:'nearest'})
}
