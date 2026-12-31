import { t, bindLabels } from './i18n.js'
import { $, html, icon, printAdvice, displayGrid, reviewNames } from './common.js'
import { linkMenu } from './print.js'
import { pinLabel } from './pins.js'

function pinEntry(name,pin,index) {
  const label=pinLabel(pin.target)
  return `<button class="pin-entry" data-comment="${html(name)}" data-pin="${html(pin.id)}">
    <span class="pin-label">${icon('pin')}${(pin.box?t('区域批注'):t('定点批注'))} ${index+1}${label?' · '+html(label):''}</span>
    <span class="pin-summary">${html(pin.text)}</span></button>`
}

function panelCard(p,state,anchor,src,list,expanded) {
  const name=p.name, caption=p.figure?p.figure+' · '+name:name, locked=state.locked_panels.includes(name)
  const note=state.context.panel_notes[name]||'', pins=state.context.panel_pins[name]||[]
  const hasNote=!!note.trim(), annotated=hasNote||pins.length>0
  const status={stale:t('待刷新'),statistics_pending:t('待复核')}[p.status]
  const label=[caption,locked&&t('已锁定'),annotated&&t('有批注'),status].filter(Boolean).join(' · ')
  const tile=`<button class="tile" data-panel="${html(name)}" ${anchor} title="${html(name)}" aria-label="${html(label)}">
    <img loading="lazy" data-generation="${html(state.generation)}" alt="" draggable="false" ${src?`src="${html(src)}"`:''}>
    <span class="caption row"><b>${html(caption)}</b>${locked?icon('lock'):''}
      ${status?`<span class="danger">${status}</span>`:''}</span></button>`
  if(!list){
    const shortcut=annotated?`<button class="annotation-link" data-comment="${html(name)}"
      ${hasNote?'':`data-pin="${html(pins[0].id)}"`} aria-label="${html(name)} · ${hasNote?t('整图批注'):t('定点批注')}">${icon('note')}</button>`:''
    return `<article class="panel-card">${tile}${shortcut}${state.study_epoch?linkMenu(name):""}</article>`
  }
  const whole=hasNote?`<button class="note-body" data-comment="${html(name)}">${html(note)}</button>`:''
  const extra=pins.length>1?`<details data-extra="${html(name)}" ${expanded?'open':''}>
    <summary data-more="${html(name)}"><span>${t('另 {n} 条').replace('{n}',pins.length-1)}</span><span>${t('收起')}</span>${icon('down')}</summary>
    ${pins.slice(1).map((pin,i)=>pinEntry(name,pin,i+1)).join('')}</details>`:''
  return `<article class="note-row">${tile}${whole}${pins.length?pinEntry(name,pins[0],0):''}${extra}</article>`
}

// The viewer may stay open across a refresh or the removal of a note.
// Return to the exact trigger when possible, then to the surviving figure.
export function galleryTarget(root,{panel,comment,pin,more}) {
  const name=panel||comment||more
  if(!name)return
  const key=CSS.escape(name)
  if(more){
    const summary=root.querySelector(`[data-more="${key}"]`)
    if(summary)return summary
  }
  if(comment){
    const match=pin?`[data-pin="${CSS.escape(pin)}"]`:':not([data-pin])'
    const entry=root.querySelector(`[data-comment="${key}"]${match}`)
    if(entry){
      const details=entry.closest('details')
      if(details)details.open=true
      return entry
    }
  }
  return root.querySelector(`[data-panel="${key}"]`)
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
const label = g => g.figure || g.id.replace(/^fig(?:ure)?\s*(s?\d+)$/i,'Fig $1')
const normalize = s => s.toLowerCase().replace(/\s+/g,'')

// Keep a single indicator across renders. Only a new selection slides;
// layout changes (including translations and the review count) snap to fit.
function slidingChoice(track) {
  const pill=document.createElement('span')
  pill.className='selection-pill'
  if(!CSS.registerProperty)pill.classList.add('untyped')
  pill.setAttribute('aria-hidden','true')
  track.append(pill)
  let selected, left, width
  function align(){
    const button=track.querySelector('button[aria-pressed=true]:not([hidden])')
    const box=button?.getBoundingClientRect()
    if(!box?.width){
      pill.hidden=true
      selected=null
      return
    }
    const x=box.left-track.getBoundingClientRect().left
    if(button===selected && left===x && width===box.width)return
    pill.classList.toggle('sliding',!!selected&&selected!==button)
    pill.style.setProperty('--pill-x',x+'px')
    pill.style.setProperty('--pill-width',box.width+'px')
    pill.hidden=false
    selected=button
    left=x
    width=box.width
  }
  // Resize events run before the next animation frame. ResizeObserver also
  // covers changes local to the track, such as translated text or badges.
  window.addEventListener('resize',align)
  const sizes=new ResizeObserver(align)
  sizes.observe(track)
  const choices=new MutationObserver(align)
  for(const button of track.querySelectorAll('button')){
    sizes.observe(button)
    choices.observe(button,{attributeFilter:['aria-pressed','hidden']})
  }
  align()
}

// Some engines remove a popover from the top layer before its exit can
// paint. Keep that same fixed element visible, but inert, for the exit.
function popoverExits() {
  if(CSS.supports('overlay','auto'))return
  const reduced=matchMedia('(prefers-reduced-motion: reduce)')
  for(const menu of document.querySelectorAll('#recent,#options,#group-menu')){
    let timer
    function clear(){
      clearTimeout(timer)
      menu.classList.remove('exiting')
      menu.inert=false
    }
    menu.addEventListener('beforetoggle',e=>{
      clear()
      if(e.newState!=='closed'||reduced.matches||document.hidden)return
      menu.classList.add('exiting')
      menu.inert=true
      timer=setTimeout(clear,210)
    })
    reduced.addEventListener('change',clear)
  }
}

// Both hosts share a persistent editor and controls. A workbench jump scrolls
// to the matching card, while the embedded host loads only the chosen group.
export function galleryControls(change,jump) {
  const tools=$('#tools'), search=$('#search'), row=$('#gallery-tools'), menu=$('#group-menu')
  const flags=new Set(), expanded=new Set()
  document.addEventListener('toggle',e=>{
    const name=e.target.dataset?.extra
    if(name)e.target.open?expanded.add(name):expanded.delete(name)
  },true)
  function view(groups,state,preview){
    const list=flags.has('note')
    const rows=groups.map(g=>g.panels.map((p,j)=>panelCard(p,state,j?'':`id="g${g.index}"`,
      preview?.(p.name),list,expanded.has(p.name))).join(''))
    const advice=printAdvice(groups.flatMap(g=>g.panels.map(p=>[p.name,state.soft_warnings?.[p.name],p.quality_notes])))
    return advice+`<div class="${list?'note-list':'grid'}">${rows.join('')}</div>`
  }
  let scope='all', query=''
  row.innerHTML='<div class="scope"><button data-scope="all"><span data-label>全部</span></button>'+
    '<button data-scope="body"><span data-label>正文</span></button><button data-scope="si">SI</button><button data-scope="rebuttal" hidden><span data-label>回复信</span></button></div>'+
    '<button id="group-picker" popovertarget="group-menu">'+icon('layers')+'<span></span>'+icon('down')+'</button>'+
    '<div class="filters"><button data-flag="note"></button><button data-flag="lock"></button></div>'
  bindLabels(row)
  popoverExits()
  slidingChoice($('nav.segment'))
  slidingChoice(row.querySelector('.scope'))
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
    expanded.clear()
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
    const groups=displayGrid(state.grid).map((g,index)=>({...g,index,area:g.section==='rebuttal'?'rebuttal':(g.section?g.section==='si':isSI(g))?'si':'body'})).filter(g=>g.panels.length)
    if(!groups.length){hide();return []}
    tools.hidden=false
    expand(!search.parentElement.hidden)
    const areas=new Set(groups.map(g=>g.area))
    const scopes=areas.size>1
    if(!scopes||!areas.has(scope))scope='all'
    for(const b of row.querySelectorAll('[data-scope]'))b.hidden=b.dataset.scope!=='all'&&!areas.has(b.dataset.scope)
    const text=normalize(query)
    const {panel_notes, panel_pins}=state.context
    let count=0
    const shown=[]
    for(const g of groups){
      if(scope!=='all' && g.area!==scope)continue
      const panels=g.panels.filter(p=>{
        if(flags.has('lock')&&!state.locked_panels.includes(p.name))return false
        const note=panel_notes[p.name]?.trim(), pins=panel_pins[p.name]||[]
        if(text && !normalize([g.title,g.id,p.figure,p.name,p.rule_id,note,...pins.flatMap(pin=>[pin.text,pinLabel(pin.target)]),...p.samples,
          ...p.samples.map(id=>state.samples?.[id]?.label)].join(' ')).includes(text))return false
        const annotated=!!(note||pins.length)
        if(annotated)count++
        return !flags.has('note')||annotated
      })
      if(panels.length)shown.push({...g,panels,folded:collapsed&&g.area==='si'&&!query&&!flags.size})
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
  return {results,view,reset,hide,notes:()=>flags.has('note'),canFold:()=>!query&&!flags.size}
}

// The same drawer runs in the sidecar and the embedded workbench, independent
// of search filters, collapsed sections and the currently visible group.
export function revisionQueue(open,notify) {
  const button=document.createElement('button'), drawer=document.createElement('aside')
  button.id='revision-queue'
  button.hidden=true
  drawer.id='queue-drawer'
  drawer.className='glass'
  drawer.popover='auto'
  drawer.setAttribute('aria-labelledby','queue-title')
  drawer.innerHTML='<div class="row between"><h3 id="queue-title"></h3><button id="copy-revisions" class="save"></button></div>'+
    '<textarea id="queue-prompt" readonly hidden rows="4"></textarea><div id="queue-list"></div>'
  document.body.append(drawer)
  button.popoverTargetElement=drawer
  $('#tools').before(button)
  const list=$('#queue-list'), copy=$('#copy-revisions'), fallback=$('#queue-prompt')
  let rows=[],order=[],paper
  function draw() {
    const markup=rows.map(({name,note,reason,pins,locked,proposal_id,title})=>{
      const entry=(label,value)=>value?`<button data-comment="${html(name)}">
        <span class="pin-label">${t(label)}</span><span class="pin-summary">${html(value)}</span></button>`:''
      return `<section data-proposal="${html(proposal_id||'')}"><h3 class="row">${html(name)} ${proposal_id?html(title)+' · '+t('待审'):''} ${locked?icon('lock')+t('已锁定'):''}</h3>
        ${entry('整图批注',note)}${entry('驳回意见',reason)}
        ${pins.map((pin,i)=>pinEntry(name,pin,i)).join('')}</section>`
    }).join('')
    if(markup!==list.innerHTML)list.innerHTML=markup
  }
  drawer.onbeforetoggle=e=>{
    if(e.newState==='open')draw()
    else {fallback.hidden=true;fallback.value='';list.replaceChildren()}
  }
  list.onclick=e=>{
    const entry=e.target.closest('[data-comment]')
    if(!entry)return
    e.stopPropagation()
    drawer.hidePopover()
    open(entry.dataset.comment,order,{...entry.dataset,queue:true,proposal_id:entry.closest('section').dataset.proposal||undefined})
  }
  function summary(){
    const label=row=>row.name+(row.proposal_id?' ('+t('待审')+' · '+row.title+' · '+row.proposal_id.slice(0,8)+')':'')
    const open=rows.filter(r=>!r.locked), skipped=rows.filter(r=>r.locked)
    const count=open.reduce((sum,r)=>sum+Number(!!r.note)+Number(!!r.reason)+r.pins.length,0)
    return [t('待改意见')+' ('+count+')',t('涉及分图')+' ('+open.length+')',open.map(label).join(', '),
      skipped.length?t('跳过锁定分图')+' ('+skipped.length+') · '+skipped.map(label).join(', '):''].filter(Boolean).join(' · ')
  }
  async function copyPrompt(area,show){
    area.hidden=true
    const scope=summary()
    if(!rows.some(r=>!r.locked))return show(scope)
    const path=JSON.stringify(paper)
    const command='sciplot_study_brief(scope="revision_queue", paper='+path+')'
    const boxes=rows.some(row=>!row.locked&&row.pins.some(pin=>pin.kind==='box'))
    const base=document.documentElement.lang==='en'?
      'Call '+command+'. Address open comments on unlocked panels only. Preserve other content. Submit grouped proposals with resolve_pins for the IDs handled and leave acceptance to me.':
      '调用 '+command+'。按待改意见返修，跳过锁定分图，保留其余内容。合并提交提案，resolve_pins 只列已处理的 ID，留给我采纳。'
    const target=paper
    const geometry=document.documentElement.lang==='en'?
        ' For box pins use data_box for zoom limits, view_relative_box.box for placement, and check box_mm and targets_in_box.':
        ' 框选批注请用 data_box 确定放大范围，用 view_relative_box.box 放置插图，核对 box_mm 和 targets_in_box。'
    const candidates=rows.some(row=>!row.locked&&row.proposal_id)
    const edit=document.documentElement.lang==='en'?
      ' Group pending edits by proposal_id. Use the same top-level ID for panel_inspect, preflight and propose. Choose adjust, replace, revise, rename, remove or a batch of these. Keep the revision pending.':
      ' 待审图按 proposal_id 分组，查图、预检和提交时均传同一顶层 ID。按需用 adjust、replace、revise、rename、remove 或组合 batch，返修后仍留待审。'
    const prompt=base+(candidates?edit:'')+(boxes?geometry:'')
    try {
      await navigator.clipboard.writeText(prompt)
    }catch{
      if(target!==paper)return
      show(t('请手动复制返修指令')+' · '+scope)
      area.hidden=false
      area.setAttribute('aria-label',t('请手动复制返修指令'))
      area.value=prompt
      area.select()
      return
    }
    if(target!==paper)return
    if(drawer.matches(':popover-open'))drawer.hidePopover()
    show(t('已复制 AI 返修指令')+' · '+scope)
  }
  copy.onclick=()=>copyPrompt(fallback,notify)
  function update(state){
    const next=state.project_file.replace(/\/Paper\.sciplot$/,'')
    if(paper!==next&&drawer.matches(':popover-open'))drawer.hidePopover()
    paper=next
    const ctx=state.context
    order=displayGrid(state.grid).flatMap(g=>g.panels.map(p=>p.name))
    rows=[]
    let count=0
    for(const name of order){
      const note=ctx.panel_notes[name], reason=ctx.panel_feedback?.[name], pins=ctx.panel_pins[name]||[]
      if(!note&&!reason&&!pins.length)continue
      count+=Number(!!note)+Number(!!reason)+pins.length
      rows.push({name,note,reason,pins,locked:state.locked_panels.includes(name)})
    }
    for(const review of state.reviews){
      const {proposal_id,title}=review, notes=ctx.proposal_annotations?.[proposal_id]
      if(!notes)continue
      for(const name of reviewNames(review,state)){
        const note=notes.panel_notes[name], pins=notes.panel_pins[name]||[]
        if(!note&&!pins.length)continue
        count+=Number(!!note)+pins.length
        rows.push({name,note,pins,proposal_id,title,locked:state.locked_panels.includes(name)})
      }
    }
    button.hidden=!count
    button.title=t('待改意见')+' ('+count+')'
    button.setAttribute('aria-label',button.title)
    button.innerHTML=icon('pin')+'<span>'+t('待改意见')+'</span> ('+count+')'
    $('#queue-title').textContent=t('待改意见')
    copy.textContent=t('复制 AI 返修指令')
    if(drawer.matches(':popover-open'))count?draw():drawer.hidePopover()
  }
  return {update,copyPrompt}
}
