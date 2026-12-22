import { t } from './i18n.js'
import { html, icon, url } from './common.js'

function cardInfo(p,state) {
  const name=p.name
  const note=state.context.panel_notes[name] || state.context.panel_pins[name]?.length
  const locked=state.locked_panels.includes(name)
  const status={stale:t('待刷新'),statistics_pending:t('待复核')}[p.status]
  return {
    label:name+(locked?' ' + t('已锁定'):'')+(note?' ' + t('有批注'):'')+(status?' '+status:''),
    caption:`<b>${html(name)}</b><span class="badges row">${note?icon('note'):''}${locked?icon('lock'):''}
      ${status?`<span class="danger">${status}</span>`:''}</span>`
  }
}

export function panelCard(p,state,anchor='',src='') {
  const [w,h]=p.panel_size.split('x')
  const info=cardInfo(p,state)
  return `<button class="tile" data-panel="${html(p.name)}" ${anchor}
      title="${html(p.name)}" aria-label="${html(info.label)}" style="--span:${p.span}">
      <img loading="lazy" width="${w*10}" height="${h*10}" alt="" draggable="false" ${src?`src="${src}"`:''}>
      <span class="caption row">${info.caption}</span></button>`
}

export function panelsView(groups,state) {
  const rows=groups.map(g=>g.panels.map((p,j)=>panelCard(p,state,j?'':`id="g${g.index}"`,
    `/api/preview/${url(p.name)}.png?v=${state.generation}&epoch=${state.study_epoch}`)).join(''))
  return `<div class="grid">${rows.join('')}</div>`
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
