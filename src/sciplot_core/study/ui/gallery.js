import { t, bindLabels } from './i18n.js'
import { $, html, icon, url } from './common.js'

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

const isSI = g => /^(si($|[\s_.\d-])|s\d|fig(?:ure)?\s*s\d|supplement|supporting|补充|附图)/i.test(g.id) ||
  /^(si\b|supplement|supporting|补充|附图)/i.test(g.title)
const label = g => g.id.replace(/^fig(?:ure)?\s*(s?\d+)$/i,'Fig $1')
const normalize = s => s.toLowerCase().replace(/\s+/g,'')

// Both hosts share a persistent editor and controls. A workbench jump scrolls
// to the matching card, while the embedded host loads only the chosen group.
export function galleryControls(change,jump) {
  const tools=$('#tools'), search=$('#search'), row=$('#gallery-tools'), menu=$('#group-menu')
  const flags=new Set()
  let scope='all', query=''
  row.innerHTML='<div class="scope"><button data-scope="all"><span data-label>全部</span></button>'+
    '<button data-scope="body"><span data-label>正文</span></button><button data-scope="si">SI</button></div>'+
    '<button id="group-picker" popovertarget="group-menu">'+icon('layers')+'<span></span>'+icon('down')+'</button>'+
    '<div class="filters"><button data-flag="note"></button><button data-flag="lock"></button></div>'
  bindLabels(row)
  const picker=$('#group-picker')
  search.insertAdjacentHTML('beforebegin',icon('search'))
  function expand(open) {
    search.parentElement.hidden=!open
    if(tools.getAttribute('aria-expanded')!==String(open)||!tools.firstChild)
      tools.innerHTML=icon(open?'cross':'search')
    tools.setAttribute('aria-expanded',open)
    tools.title=open?t('关闭搜索'):t('搜索分图（/）')+(query?' · '+query:'')
    tools.setAttribute('aria-label',tools.title)
  }
  tools.onclick=()=>{
    expand(search.parentElement.hidden)
    if(!search.parentElement.hidden){
      window.scrollTo(0,0)
      search.focus({preventScroll:true})
    }
  }
  function input(){
    if(query===search.value)return
    query=search.value
    change()
  }
  search.oninput=e=>{if(!e.isComposing)input()}
  search.oncompositionend=input
  function reset(){
    scope='all'
    flags.clear()
    search.value=query=''
    expand(false)
  }
  row.onclick=e=>{
    const b=e.target.closest('button')
    if(!b || b===picker)return
    const {scope:area,flag}=b.dataset
    if(area)scope=area
    if(flag)flags.has(flag)?flags.delete(flag):flags.add(flag)
    change(area)
  }
  document.addEventListener('keydown',e=>{
    if(tools.hidden || $('#viewer').open || document.querySelector(':popover-open') ||
      e.isComposing || e.keyCode===229 || e.metaKey || e.altKey || e.ctrlKey)return
    if(e.key==='Escape' && !search.parentElement.hidden){
      e.preventDefault()
      expand(false)
      tools.focus({preventScroll:true})
    }else if(e.key==='/' && !e.target.matches('input,textarea,select')){
      e.preventDefault()
      if(search.parentElement.hidden)tools.click()
      else search.focus()
    }
  })
  picker.onkeydown=e=>{
    if(e.key!=='ArrowDown')return
    e.preventDefault()
    e.stopPropagation()
    picker.click()
  }
  menu.onbeforetoggle=e=>{
    if(e.newState!=='open')return
    const rect=picker.getBoundingClientRect()
    menu.style.setProperty('--left',rect.left+'px')
    menu.style.setProperty('--top',Math.min(rect.bottom+6,innerHeight/2)+'px')
    window.addEventListener('resize',closeMenu,{once:true})
  }
  function closeMenu(){
    if(menu.matches(':popover-open'))menu.hidePopover()
  }
  menu.ontoggle=()=>{if(!menu.matches(':popover-open'))window.removeEventListener('resize',closeMenu)}
  menu.onkeydown=e=>{
    const first=menu.firstElementChild,last=menu.lastElementChild
    const dest={ArrowDown:e.target.nextElementSibling||first,ArrowUp:e.target.previousElementSibling||last,
      Home:first,End:last}[e.key]
    if(dest){e.preventDefault();dest.focus()}
  }
  menu.onclick=e=>{
    const item=e.target.closest('[data-jump]')
    if(!item)return
    menu.hidePopover()
    jump(Number(item.dataset.jump))
  }
  function hide(){
    closeMenu()
    tools.hidden=row.hidden=true
    expand(false)
  }
  function results(state,collapsed=false,current){
    const focus=document.activeElement
    const groups=state.grid.map((g,index)=>({...g,index,si:isSI(g)})).filter(g=>g.panels.length)
    if(!groups.length){hide();return []}
    tools.hidden=false
    expand(!search.parentElement.hidden)
    const scopes=groups.some(g=>g.si)&&groups.some(g=>!g.si)
    if(!scopes)scope='all'
    const text=normalize(query)
    const {panel_notes, panel_pins}=state.context
    let count=0
    const shown=[]
    for(const g of groups){
      if(scope!=='all' && g.si!==(scope==='si'))continue
      const panels=g.panels.filter(p=>{
        if(flags.has('lock')&&!state.locked_panels.includes(p.name))return false
        const note=panel_notes[p.name]?.trim(), pins=panel_pins[p.name]||[]
        if(text && !normalize([g.title,g.id,p.name,p.rule_id,note,...pins.map(pin=>pin.text),...p.samples,
          ...p.samples.map(id=>state.samples?.[id]?.label)].join(' ')).includes(text))return false
        const annotated=!!(note||pins.length)
        if(annotated)count++
        return !flags.has('note')||annotated
      })
      if(panels.length)shown.push({...g,panels,folded:collapsed&&g.si&&!query&&!flags.size})
    }
    tools.classList.toggle('filtered',!!query)
    row.querySelector('.scope').hidden=!scopes
    for(const b of row.querySelectorAll('[data-scope]'))b.setAttribute('aria-pressed',b.dataset.scope===scope)
    for(const b of row.querySelectorAll('[data-flag]')){
      const key=b.dataset.flag, active=flags.has(key)
      const title=key==='note'?t('给 AI 的批注')+' '+count:t('已锁定')
      b.hidden=!active && !(key==='note'?count:state.locked_panels.length)
      b.setAttribute('aria-pressed',active)
      b.setAttribute('aria-label',title)
      b.innerHTML=icon(key)+'<span>'+title+'</span>'+icon('cross')
    }
    const targets=shown.filter(g=>!g.folded)
    const selected=current===undefined?null:targets.find(g=>g.index===current)||targets[0]
    picker.hidden=targets.length<2
    picker.querySelector('span').textContent=selected?label(selected):t('图组')
    picker.setAttribute('aria-label',selected?t('切换图组')+' · '+label(selected):t('图组'))
    picker.title=selected?.title||t('切换图组')
    menu.setAttribute('aria-label',t('切换图组'))
    closeMenu()
    menu.innerHTML=picker.hidden?'':targets.map(g=>
      '<button data-jump="'+g.index+'" title="'+html(g.title)+'"'+(g===selected?' aria-current="true"':'')+
      (g===(selected||targets[0])?' autofocus':'')+'><b>'+html(label(g))+'</b>'+
      '<span>'+g.panels.length+'</span></button>').join('')
    row.hidden=!scopes && picker.hidden && !row.querySelector('[data-flag]:not([hidden])')
    if(row.contains(focus) && focus.closest('[hidden]')){
      const fallback=row.querySelector('[data-flag][aria-pressed=true]')||tools
      fallback.focus({preventScroll:true})
    }
    return shown
  }
  return {results,reset,hide,canFold:()=>!query&&!flags.size}
}
