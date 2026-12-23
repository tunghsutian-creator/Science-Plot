import { t, bindLabels, failure, withRestore } from './i18n.js'
import { menu, historyList, historyView } from './menu.js'
import { composer, paintBoard } from './composer.js'
import { connectPapers } from './switcher.js'
import { review, setComparison } from './comparison.js'
import { lightbox } from './viewer.js'
import { $, html, url, icon } from './common.js'
import { panelsView, navigate } from './gallery.js'
bindLabels($('header'))
bindLabels($('#recent'))
const mountComposer=composer()
const main = $('main')
const viewer = $('#viewer')
const systemTheme = matchMedia('(prefers-color-scheme: dark)')
let historical, state, timer, busy = false, refreshing = false, pending = false, composing = false, sequence = 0
const operations = new Set()
let navigation=0
let redrawGallery=false, settling=0
let tab = 'figures', mode = 'curtain', reviewId, current, opener
let expanded = false, scope = 'all', query = '', collapsed = false, visible = [], slides = []
const flags = new Set()
const feedback = new Map()
const locked = name => state.locked_panels.includes(name)
const note = name => state.context.panel_notes[name]?.trim() || ''
const pins = name => state.context.panel_pins[name] ?? []
const annotated = name => !!(note(name) || pins(name).length)
const selected = () => state.context.selected_panel
const group = name => state.grid.find(g => g.panels.some(p => p.name === name))
const active = () => state.reviews.find(p => p.proposal_id === (reviewId ?? state.context.selected_proposal)) ?? state.reviews[0]
const isSI = g => /^(si($|[\s_.\d-])|s\d|fig(?:ure)?\s*s\d|supplement|supporting|补充|附图)/i.test(g.id) ||
  /^(si\b|supplement|supporting|补充|附图)/i.test(g.title)
const label = g => g.id.replace(/^fig(?:ure)?\s*(\d+)$/i,'Fig $1')
const preview = (name, kind = 'preview') => `/api/${kind}/${url(name)}.png?v=${state.generation}&epoch=${state.study_epoch}`

for (const b of document.querySelectorAll('[data-icon]')) b.insertAdjacentHTML('afterbegin', icon(b.dataset.icon))
function theme(value) {
  const dark = (value || (systemTheme.matches ? 'dark' : 'light')) === 'dark'
  document.documentElement.dataset.theme = dark ? 'dark' : 'light'
  $('#theme').innerHTML = icon(dark ? 'sun' : 'moon')
  $('#theme').title = dark ? t('切换为浅色') : t('切换为暗色')
}
theme(localStorage.getItem('sciplot-theme'))
systemTheme.onchange = () => theme(localStorage.getItem('sciplot-theme'))
$('#theme').onclick = () => {
  const value = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'
  localStorage.setItem('sciplot-theme',value)
  theme(value)
}
document.addEventListener('localechange',()=>{
  const formats=Array.from(document.querySelectorAll('#options input'),el=>el.checked)
  $('#options').hidePopover()
  theme(document.documentElement.dataset.theme)
  render()
  document.querySelectorAll('#options input').forEach((el,i)=>el.checked=formats[i])
  $('#more').focus({preventScroll:true})
})
$('#tools').onclick = () => {
  expanded = !expanded
  render()
  if (expanded) {
    window.scrollTo(0,0)
    $('#search').focus({preventScroll:true})
  }
}
new ResizeObserver(([entry]) => {
  document.documentElement.style.setProperty('--header', entry.target.offsetHeight + 'px')
}).observe($('header'))
function notify(message,target,figure) {
  const box = $('#toast'), host = viewer.open ? viewer : document.body
  host.append(box)
  box.textContent = message
  box.hidden = false
  if(target){
    const button=document.createElement('button')
    button.textContent=t('在访达中显示')
    button.onclick=async()=>{
      button.disabled=true
      try {
        await api('reveal',{target,figure})
        if(button.isConnected)box.hidden=true
      } catch(err){notify(err.message)}
    }
    box.append(button)
  }
  function schedule() {
    clearTimeout(timer)
    if(!box.matches(':hover,:focus-within'))timer=setTimeout(()=>box.hidden=true,target?15000:4200)
  }
  box.onpointerenter=box.onpointerleave=box.onfocusin=box.onfocusout=schedule
  schedule()
}
async function api(path, data) {
  const res = await fetch('/api/' + path, data === undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...data,study_epoch:state.study_epoch})
  })
  const body = await res.json()
  if (!res.ok) throw failure(body)
  return body
}
async function refresh() {
  const ticket = ++sequence
  const next = await api('state')
  if (ticket !== sequence || JSON.stringify(state) === JSON.stringify(next)) return
  if (composing && !busy) {
    pending = true
    return
  }
  if(state && state.study_epoch!==next.study_epoch){
    // Retain drafts only in this tab, keyed by paper, panel and generation.
    present.detach()
    for(const el of document.querySelectorAll(':popover-open'))el.hidePopover()
    $('#toast').hidden=true
    $('#folder').value=''
    tab='figures'
    mode='curtain'
    historical=reviewId=current=opener=rebuildIssue=null
    expanded=collapsed=redrawGallery=false
    scope='all'
    query=''
    flags.clear()
    feedback.clear()
    navigation++
    window.scrollTo(0,0)
  }
  if (historical && (next.generation!==historical.info.generation ||
      !next.history.some(i=>i.id===historical.id))) historical = null
  if(tab==='reviews' && reviewId && !next.reviews.some(r=>r.proposal_id===reviewId)){
    feedback.delete(reviewId)
    reviewId=null
    tab='figures'
    navigation++
  }
  state = next
  render()
}
function selectTab(next) {
  navigation++
  historical = null
  expanded = false
  $('#options').hidePopover()
  tab = next
  render()
  window.scrollTo(0,0)
}
let rebuildIssue
function showUpstream(){
  const bar=$('#upstream'), key=state.rebuild_key
  const changes=state.drift.filter(d=>['prepared_changed','statistics_pending'].includes(d.code))
  const review=key&&state.reviews.find(r=>r.rebuild===key&&!r.stale)
  if(rebuildIssue?.key!==key)rebuildIssue=null
  bar.hidden=!changes.length || !!(review&&tab==='reviews')
  if(bar.hidden)return
  const stats=changes.find(d=>d.code==='statistics_pending')
  const blocked=state.drift.find(d=>d.code!=='prepared_changed'||d.actual===null)
  if(stats)bar.textContent=`${stats.name} ${t('的统计结果待复核')}`
  else if(blocked)bar.textContent=`${t('请先核对上游文件')} · ${blocked.path}`
  else if(review)bar.innerHTML=`${t('数据更新待审')}<button data-rebuild="${review.proposal_id}">${t('查看对比')}</button>`
  else if(rebuildIssue)bar.textContent=rebuildIssue.message
  else bar.innerHTML=`${t('上游数据已更新')}<button data-rebuild="">${t('一键增量重建')}</button>`
}
$('#upstream').onclick=e=>{
  const b=e.target.closest('button')
  if(!b)return
  if(b.dataset.rebuild)return choose(b.dataset.rebuild)
  const key=state.rebuild_key
  perform(b,async()=>{
    const result=await api('rebuild',{})
    return ()=>{
      if(result.status==='pending'){
        const row=state.reviews.find(r=>r.proposal_id===result.proposal_id)
        if(row&&!row.stale)choose(row.proposal_id)
        return
      }
      if(key!==state.rebuild_key||result.status==='current')return
      const message=result.status==='locked_conflict'?
        `${result.locked_panels.join(document.documentElement.lang==='en'?', ':'、')} ${t('已锁定，无法同步更新')}`:
        result.status==='statistics_pending'?
          `${[...new Set(result.issues.map(i=>i.name))].join(document.documentElement.lang==='en'?', ':'、')} ${t('的统计结果待复核')}`:
          t('请先核对上游文件')
      rebuildIssue={key,message}
      showUpstream()
    }
  })
}
function render(focus = document.activeElement.dataset) {
  const field = document.activeElement
  const previous = visible
  const editing = field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement
  const {title,reviews} = state
  document.title = title + ' · SciPlot'
  $('#title').textContent = $('#title').title = title
  if(tab==='reviews'&&!reviews.length || tab==='history'&&!state.history.length)tab='figures'
  $('[data-tab=reviews]').hidden = !reviews.length
  if(!$('#options').matches(':popover-open'))$('#options').innerHTML=menu(state)
  $('#count').hidden = !reviews.length
  $('#count').textContent = reviews.length
  showUpstream()
  const groups=state.grid.filter(g=>g.panels.length)
  const scopes=groups.some(isSI)&&groups.some(g=>!isSI(g))
  if(!scopes)scope='all'
  const tools=$('#tools')
  tools.hidden = tab !== 'figures' || !groups.length
  tools.innerHTML=icon('search')
  tools.title=t('搜索分图（/）')
  tools.setAttribute('aria-label',tools.title)
  tools.setAttribute('aria-expanded',expanded)
  tools.classList.toggle('filtered',!!(query || flags.size || scope !== 'all'))
  document.querySelectorAll('[data-tab]').forEach(el => el.setAttribute('aria-pressed', el.dataset.tab === tab))
  const offset = $('.jumps')?.scrollLeft || 0
  redrawGallery=tab==='figures'&&viewer.open
  if (tab==='figures'&&!redrawGallery) main.innerHTML = figures(scopes)
  if(tab==='compose'&&!viewer.open) mountComposer(main,state,{
    image:preview,save:savePlate,report:err=>notify(err.message),inspect:openPanel,exportPage
  })
  if (tab==='reviews') {
    main.innerHTML = review(active(),reviews,mode,feedback,state.plate_label)
    paintBoard(main,(name,id,side)=>id ?
      `/api/proposal/${id}/${side}/${url(name)}.png` : preview(name),active()).catch(err=>notify(err.message))
  }
  if (tab==='history') main.innerHTML=historical?historyView(preview,historical):historyList(state)
  if (offset && $('.jumps')) $('.jumps').scrollLeft = offset
  if (viewer.open) {
    slides = slides.filter(group)
    inspect()
  }
  if (tab==='figures' && !viewer.open) restoreFocus(focus,previous)
  const next = editing && !viewer.open && document.getElementById(field.id)
  if (next && next.selectionStart !== null) {
    next.focus({preventScroll:true})
    next.setSelectionRange(field.selectionStart,field.selectionEnd)
  }
}
function restoreFocus(focus,previous) {
  const key = focus.action==='reset' ? 'action' : ['scope','flag','panel'].find(k=>focus[k])
  if (!key) return
  let target = main.querySelector(`[data-${key}="${CSS.escape(focus[key])}"]`)
  if (!target && key==='panel') {
    const index = Math.min(previous.indexOf(focus.panel),visible.length-1)
    target = main.querySelectorAll('[data-panel]')[index]
  }
  const next = target || main.querySelector('[data-action=reset]') || $('#tools')
  next.focus({preventScroll:true})
}
const normalize = s => s.toLowerCase().replace(/\s+/g,'')
function matches(g, p, text) {
  if (flags.has('lock') && !locked(p.name)) return false
  return !text || normalize([g.title,g.id,p.name,p.rule_id,note(p.name),...pins(p.name).map(pin=>pin.text),...p.samples,
    ...p.samples.map(id => state.samples[id]?.label)].join(' ')).includes(text)
}
function gallery() {
  visible = []
  const text = normalize(query)
  let todos = 0
  const jumps = []
  const items = [false,true].map(si => {
    if (scope !== 'all' && si !== (scope === 'si')) return ''
    const canFold = si && !query && !flags.size
    const fold = canFold && collapsed
    const groups = state.grid.flatMap((g,index) => {
      if (isSI(g)!==si) return []
      const matching = g.panels.filter(p=>matches(g,p,text))
      const noted = matching.filter(p=>annotated(p.name))
      todos += noted.length
      const panels = flags.has('note') ? noted : matching
      return panels.length ? [{...g,index,panels}] : []
    })
    if (!groups.length) return ''
    if (!fold) for (const g of groups) {
      visible.push(...g.panels.map(p=>p.name))
      jumps.push(`<button data-jump="${g.index}" title="${html(g.title)}">${html(label(g))}</button>`)
    }
    const toggle = canFold ? `<button data-action="fold" aria-expanded="${!fold}">
      ${t('补充材料')} ${icon(fold ? 'down' : 'up')}</button>` : ''
    return `<section class="group">${toggle}${fold ? '' : panelsView(groups,state)}</section>`
  }).join('')
  return {
    galleryContent:items || `<section class="empty"><button data-action="reset">${t('清除筛选')}</button></section>`,
    jumps:jumps.length>1 ? `<div class="jumps">${jumps.join('')}</div>` : '',
    buttons:['note','lock'].filter(k=>flags.has(k)||(k==='note'?todos:state.locked_panels.length))
      .map(k => `<button data-flag="${k}" aria-pressed="${flags.has(k)}">${icon(k)}${k==='note' ? t('待 AI 修改')+' '+todos : t('已锁定')}</button>`).join('')
  }
}
function figures(scopes) {
  if (!state.figure_count) {
    visible = []
    return `<section class="empty">${state.reviews.length?t('请在待审中核对建图方案'):t('等待提交建图方案')}</section>`
  }
  const {galleryContent,jumps,buttons} = gallery()
  const filtered = query || flags.size || scope!=='all'
  const toolbar = expanded || scopes || jumps || buttons || filtered
  if(!toolbar)return `<div id="groups">${galleryContent}</div>`
  return `<div class="toolbar row ${expanded ? 'expanded' : ''}">
    ${scopes?`<div class="scope">${Object.entries({all:t('全部'),body:t('正文'),si:'SI'}).map(([id,text]) =>
      `<button data-scope="${id}" aria-pressed="${scope===id}">${text}</button>`).join('')}</div>`:''}
    ${jumps}
    <div class="filters">
      ${expanded?`<label class="search">${icon('search')}<input id="search" type="search" aria-label="${t('搜索分图')}" placeholder="${t('搜索分图')}" title="${t('搜索分图（/）')}" value="${html(query)}"></label>`:''}
      ${buttons}
    </div>
    ${!expanded && filtered && visible.length?`<button class="clear" data-action="reset">${t('清除筛选')}</button>`:''}</div><div id="groups">${galleryContent}</div>`
}

const present=lightbox({
  files:true, write:context, report:notify,
  image:async name=>{
    const res=await fetch('/api/svg/'+url(name)+'.svg?epoch='+state.study_epoch+'&v='+state.generation)
    if(!res.ok)throw Error((await res.json()).message)
    return res.text()
  },
  step:delta=>openPanel(slides[slides.indexOf(current)+delta])
})
function inspect() {
  if(!group(current))return viewer.close()
  present.show(state,current,slides)
}
function openPanel(name,order=visible) {
  if(!name||!group(name))return
  if(!viewer.open){
    slides=order.slice()
    opener=name
  }
  current=name
  inspect()
  if(selected()!==name||currentWrite)context({selected_panel:name,selected_group:group(name).id})
}
viewer.onclose=()=>{
  if(viewer.open)return
  if(redrawGallery)render({panel:opener})
  else if(tab==='figures')restoreFocus({panel:opener},visible)
  if(tab==='compose'){
    if(main.dataset.grid!==state.grid_hash||main.dataset.generation!==String(state.generation))render()
    main.querySelector('.slot[aria-pressed=true]')?.focus({preventScroll:true})
  }
  current=opener=null
}
document.addEventListener('keydown', e => {
  if (!state || document.querySelector(':popover-open') || e.isComposing || e.keyCode===229 || e.altKey || e.ctrlKey || e.metaKey) return
  const key = e.key.toLowerCase()
  if(viewer.open)return
  if(key==='escape'&&expanded) {
    e.preventDefault()
    $('#tools').click()
    $('#tools').focus({preventScroll:true})
    return
  }
  if(tab!=='figures'||e.target.matches('textarea,input,select'))return
  if (key==='/' && state.figure_count) {
    e.preventDefault()
    if (!expanded && $('#tools').offsetWidth) $('#tools').click()
    $('#search').focus()
    return
  }
  const tile = e.target.closest('.tile')
  if (key.startsWith('arrow')) {
    e.preventDefault()
    navigate(tile,key)
    return
  }
  if (!tile && e.target.closest('button,a')) return
  const name = tile?.dataset.panel || (visible.includes(selected()) ? selected() : visible[0])
  if (!name || e.repeat) return
  if (key==='l') context({[locked(name) ? 'unlock' : 'lock']:name})
  if (['n',' ','enter'].includes(key)) {
    e.preventDefault()
    openPanel(name)
    if (key==='n') $('#note').focus()
  }
})

// Preserve the order of selections and writes during rapid keyboard navigation.
let writes = Promise.resolve(), currentWrite = 0
function context(data, done) {
  const epoch=state.study_epoch
  data.base_generation??=state.generation
  currentWrite++
  writes = writes.then(async () => {
    if(epoch!==state.study_epoch)return
    const result = await api('context', data)
    if(epoch!==state.study_epoch)return
    // An older, slower paper preflight must not undo a freshly saved edit.
    if (refreshing && !busy) {
      sequence++
      pending = true
    }
    done?.()
    if(state.generation!==data.base_generation)return
    state.context = result.context
    state.locked_panels = result.locked_panels
    if (done || 'lock' in data || 'unlock' in data) render()
  }).catch(err => {
    if(epoch!==state.study_epoch)return
    notify(err.message)
    if(err.cause?.reason_code==='project_conflict')sync()
    else render()
  }).finally(() => currentWrite--)
  return writes
}
function choose(key) {
  reviewId = key
  mode = 'curtain'
  if (viewer.open) viewer.close()
  selectTab('reviews')
  if (key && state.context.selected_proposal !== key) context({selected_proposal:key})
}
async function publishing(control,message,path,data) {
  const timer=setTimeout(()=>{
    control.classList.add('working')
    notify(message)
  },250)
  try { return await api(path,data) }
  finally {
    clearTimeout(timer)
    control.classList.remove('working')
  }
}
function exportPage(button,group){
  return perform(button,async()=>{
    const {figure,target}=await publishing(button,t('正在导出本页…'),'plate/export',{group,base_generation:state.generation,base_grid_hash:state.grid_hash})
    return ()=>notify(`${figure}.pdf · ${figure}.svg`,target,figure)
  })
}
async function savePlate(data) {
  if(busy)throw Error(t('请等待当前操作完成'))
  busy=true
  $('#more').disabled=$('#papers').disabled=true
  sequence++
  try {
    return await api('plate',data)
  } finally {
    busy=false
    $('#more').disabled=$('#papers').disabled=false
    if(pending)sync()
  }
}
async function perform(button, run, proposal) {
  const key=proposal||button.id||button.dataset.output||button.dataset.action||Object.keys(button.dataset).join()
  if (operations.has(key)) return
  operations.add(key)
  sequence++
  settling++
  button.disabled = true
  try {
    await writes
    const epoch=state.study_epoch
    const after = await run()
    // Review artifacts disappear on commit. Read the new list once all decisions settle.
    if(proposal)pending=true
    else{
      pending=false
      await refresh()
      if(state.study_epoch===epoch)after?.()
    }
    return true
  } catch (err) {
    notify(err.message)
    if(proposal)pending=true
    else render()
  } finally {
    settling--
    operations.delete(key)
    button.disabled = false
    if (pending) sync()
  }
}
function filter() {
  render()
  window.scrollTo(0,0)
}
function search(field) {
  if (query===field.value) return
  query = field.value
  $('#tools').classList.toggle('filtered',!!(query || flags.size || scope !== 'all'))
  // Keep the native search editor and its undo history intact.
  const {galleryContent,jumps,buttons} = gallery()
  const filters = $('.filters')
  $('.jumps')?.remove()
  filters.insertAdjacentHTML('beforebegin',jumps)
  filters.querySelectorAll('[data-flag]').forEach(button=>button.remove())
  filters.insertAdjacentHTML('beforeend',buttons)
  $('#groups').innerHTML = galleryContent
  window.scrollTo(0,0)
}
document.addEventListener('input',e => {
  const input = e.target
  if (input.id === 'search' && !e.isComposing) search(input)
  if (input.id === 'reason') feedback.set(active().proposal_id,input.value)
})
// A proposal arriving over SSE must not replace the active IME editor.
document.addEventListener('compositionstart',() => { composing = true })
document.addEventListener('compositionend',e => {
  composing = false
  if (e.target.id === 'search') search(e.target)
  if (pending) sync()
})
document.addEventListener('change',e => {
  const input = e.target
  if(input.closest('.formats'))$('#options [role=alert]').textContent=''
  if (input.id==='style-preset') perform(input,async()=>{
    $('#options').hidePopover()
    const p=await api('theme',{theme:input.value,base_generation:state.generation})
    return ()=>choose(p.proposal_id)
  })
  if (input.id==='choose') choose(input.value)
})
document.addEventListener('click',e => {
  const button = e.target.closest('button')
  if (!button || !state || button.disabled || viewer.contains(button)) return
  const {action,tab:target,mode:next,panel:name,flag,scope:area,jump,undo} = button.dataset
  if(button.dataset.output){
    const archive=button.dataset.output==='archive'
    const formats=Array.from(document.querySelectorAll('#options input:checked'),el=>el.value)
    if(!archive&&!formats.some(f=>f!=='tiff')){
      $('#options [role=alert]').textContent=t('请至少选择一种矢量格式')
      return
    }
    const base_generation=state.generation, base_grid_hash=state.grid_hash
    return perform(button,async()=>{
      $('#options').hidePopover()
      const control=$('#more')
      control.disabled=true
      const message=archive?t('正在打包工程…'):t('正在导出投稿文件…')
      try {
        await withRestore(restore_missing=>publishing(control,message,'export',{formats,archive,restore_missing,base_generation,base_grid_hash}))
        return ()=>notify(archive?t('已导出完整工程包'):t('投稿文件已导出'),
          archive?'archive':'submission')
      } finally {
        control.disabled=false
      }
    })
  }
  if (name) return openPanel(name)
  if (target==='reviews' || action==='review')return choose(active()?.proposal_id)
  if (target) return selectTab(target)
  if (next) {
    mode = next
    return setComparison(main,mode)
  }
  if (area) {
    scope = area
    if (area === 'si') collapsed = false
    return filter()
  }
  if (flag) {
    if (flags.has(flag)) flags.delete(flag)
    else flags.add(flag)
    return filter()
  }
  if (jump) {
    const tile = $('#g'+jump)
    tile.scrollIntoView()
    tile.focus({preventScroll:true})
    if (!matchMedia('(prefers-reduced-motion: reduce)').matches)
      tile.animate([{opacity:.5},{opacity:1}],{duration:320})
    return
  }
  if (action==='reset') {
    scope = 'all'
    query = ''
    flags.clear()
    return filter()
  }
  if (action==='fold') {
    collapsed = !collapsed
    return render()
  }
  if (button.dataset.version) {
    const {version:id,diff:name} = button.dataset
    return perform(button,async () => {
      const info = await api(`history/${id}/diff/${url(name)}`)
      return () => {
        if (state.generation!==info.generation) return notify(t('工程已更新，请重新选择版本'))
        historical = {id,name,info}
        render()
        window.scrollTo(0,0)
      }
    })
  }
  if (action==='back') {
    historical = null
    render()
    return $('#history').scrollIntoView()
  }
  if (button.form || !action && !undo) return
  if (undo) {
    return perform(button,async () => {
      const p=await api('history/'+undo+'/rollback',{base_generation:state.generation,base_grid_hash:state.grid_hash})
      return () => choose(p.proposal_id)
    })
  }
  if (action==='accept' || action==='reject') {
    const composed=active().plates?.length
    const key = active().proposal_id, reason = $('#reason').value, page=navigation
    return perform(button,async () => {
      const result=await withRestore(restore_missing=>api('proposal/'+key+'/'+action,{reason,restore_missing}))
      if(result.renewal_error||result.renewal_conflicts?.length)notify(t('已采纳，其他提案未能更新'))
      feedback.delete(key)
      if(page===navigation){
        tab=composed&&action==='accept'?'compose':'figures'
        window.scrollTo(0,0)
      }
    },key)
  }
})
// Do not let a redundant SSE read race the state read following a decision.
async function sync() {
  pending = true
  if (busy || refreshing || settling) return
  refreshing = true
  try {
    while (pending && !busy && !composing && !settling) {
      pending = false
      await refresh()
    }
  } catch (err) {
    notify(err.message)
  } finally {
    refreshing = false
  }
}
const events = new EventSource('/api/events')
connectPapers(api,()=>state.project_file,async()=>{
  await writes
  const unsaved=present.pending(state)
  if(unsaved.length)throw Error(t('请先重试保存批注')+' · '+unsaved.join(', '))
})
history.scrollRestoration = 'manual'
events.onmessage = sync
events.onerror = () => notify(t('连接中断，正在重连…'))
