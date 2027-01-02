import { t, bindLabels, failure, withRestore } from './i18n.js'
import { paletteDrawer } from './palette.js'
import { calibrate } from './print.js'
import { menu, styleIntro, stylePicker, milestonePanel, historyList, historyView } from './menu.js'
import { composer, paintBoard } from './composer.js'
import { connectPapers } from './switcher.js'
import { review, acceptLabel, selectionReady, setComparison, inspectCandidates, reviewSearch, changePreview } from './comparison.js'
import { lightbox, reviewView, confirmAnnotation } from './viewer.js'
import { $, url, icon, installGlass, quickGuide, displayGrid, renewalMessage } from './common.js'
import { galleryTarget, navigate, galleryControls, revisionQueue } from './gallery.js'
bindLabels($('header'))
quickGuide()
bindLabels($('#recent'))
const queue=revisionQueue(openPanel,notify)
const mountComposer=composer()
const main = $('main')
const viewer = $('#viewer')
const systemTheme = matchMedia('(prefers-color-scheme: dark)')
let historical, state, timer, busy = false, refreshing = false, pending = false, composing = false, sequence = 0
const operations = new Set()
let navigation=0
let redrawGallery=false, settling=0
let tab = 'figures', mode = 'curtain', reviewId, current, opener, viewingProposal, located
let collapsed = false, visible = [], slides = []
const feedback = new Map()
const locked = name => state.locked_panels.includes(name)
const selected = () => state.context.selected_panel
const group = name => state.grid.find(g => g.panels.some(p => p.name === name))
const active = () => state.reviews.find(p=>p.proposal_id===reviewId) ??
  state.reviews.find(p=>!p.stale&&p.proposal_id===state.context.selected_proposal) ??
  state.reviews.find(p=>!p.stale) ?? state.reviews[0]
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
const reducedMotion=matchMedia('(prefers-reduced-motion: reduce)')
let jumpMotion
reducedMotion.addEventListener('change',()=>jumpMotion?.cancel())
const finder=galleryControls(area=>{
  if(area==='si')collapsed=false
  filter()
},index=>{
  const tile=$('#g'+index)
  if(!tile)return
  tile.scrollIntoView()
  tile.focus({preventScroll:true})
  jumpMotion?.cancel()
  if(!reducedMotion.matches)jumpMotion=tile.animate([{opacity:.5},{opacity:1}],{duration:240})
})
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
async function api(path, data, epoch=state?.study_epoch) {
  const res = await fetch('/api/' + path, data === undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...data,study_epoch:epoch})
  })
  const body = await res.json()
  if (!res.ok) throw failure(body)
  return body
}
const paperPath=data=>data.project_file.slice(0,-'/Paper.sciplot'.length)
function address(){
  const params=new URLSearchParams(location.search)
  params.set('paper',paperPath(state))
  params.delete('proposal')
  params.delete('panel')
  if(tab==='reviews'&&reviewId)params.set('proposal',reviewId)
  if(located)params.set('panel',located)
  history.replaceState(null,'',location.pathname+'?'+params+location.hash)
}
function locate(focus){
  const name=focus?.panel
  const accepted=group(name)
  let review=state.reviews.find(p=>p.proposal_id===focus?.proposal_id)
  if(!review&&name&&!accepted&&!focus.proposal_id){
    const matches=state.reviews.filter(p=>!p.stale&&p.panels[name]?.after_size)
    if(matches.length===1)review=matches[0]
    else focus=null
  }
  if(!review&&focus?.proposal_id)focus=null
  if(!review&&!state.figure_count)review=state.reviews.find(p=>!p.stale)
  reviewId=review?.proposal_id
  tab=review?'reviews':'figures'
  located=focus&&(review?Object.hasOwn(review.panels,name):accepted)?name:undefined
  address()
}
function focusTarget(scroll=true){
  if(!located)return
  main.querySelector('[data-located]')?.removeAttribute('data-located')
  const attr=tab==='reviews'?'data-review-panel':'data-panel'
  const target=main.querySelector('['+attr+'="'+CSS.escape(located)+'"]')
  if(!target)return
  target.dataset.located=''
  if(!scroll)return
  const item=target.querySelector('[data-candidate]')||target
  if(item.tabIndex<0)item.tabIndex=-1
  item.focus({preventScroll:true})
  item.scrollIntoView({block:'center',behavior:'instant'})
}
async function refresh() {
  const ticket = ++sequence
  let next = await api('state')
  let requested
  if(!state){
    const params=new URLSearchParams(window.location.search)
    const path=params.get('paper')
    let matches=!path||path===paperPath(next)
    if(!matches){
      const {recent}=await api('recent')
      if(recent.some(r=>r.path===path)){
        await api('switch',{path,registered:true},next.study_epoch)
        next=await api('state')
        matches=paperPath(next)===path
      }
      if(!matches)notify(t('请先在本机打开该课题'))
    }
    if(matches&&(params.has('proposal')||params.has('panel'))){
      requested={proposal_id:params.get('proposal'),panel:params.get('panel')}
    }
  }
  if (ticket !== sequence || JSON.stringify(state) === JSON.stringify(next)) return
  if (composing && !busy) {
    pending = true
    return
  }
  if(state && state.study_epoch!==next.study_epoch){
    $('.publication-dialog')?.close()
    $('#style-picker')?.close()
    // Retain drafts only in this tab, keyed by paper, panel and generation.
    present.detach()
    for(const el of document.querySelectorAll(':popover-open'))el.hidePopover()
    $('#toast').hidden=true
    $('#folder').value=''
    tab='figures'
    mode='curtain'
    historical=reviewId=current=opener=rebuildIssue=viewingProposal=located=null
    collapsed=redrawGallery=false
    finder.reset()
    feedback.clear()
    navigation++
    window.scrollTo(0,0)
  }
  if (historical && (next.generation!==historical.info.generation ||
      !next.history.some(i=>i.id===historical.id))) historical = null
  const activated=state?.study_epoch!==next.study_epoch
  let focus=requested??(activated?next.focus:null)
  const waiting=tab==='figures'&&!next.figure_count&&next.reviews.length>0
  let relocate=activated||(waiting&&state?.reviews.length!==next.reviews.length)
  if(!activated&&tab==='reviews' && reviewId && !next.reviews.some(r=>r.proposal_id===reviewId)){
    const successor=next.reviews.find(r=>r.supersedes===reviewId)
    if(successor)focus={proposal_id:successor.proposal_id,panel:successor.focus_panel||located}
    relocate=true
    feedback.delete(reviewId)
    reviewId=null
    tab='figures'
    navigation++
  }
  if(!state)$('#more').disabled=false
  state = next
  if(relocate)locate(focus)
  render(undefined,relocate)
}
function selectTab(next) {
  navigation++
  located=null
  reviewId=next==='reviews'?active()?.proposal_id:null
  historical = null
  finder.hide()
  $('#options').hidePopover()
  tab = next
  address()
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
const reviewImage=(name,id,side)=>id?`/api/proposal/${id}/${side}/${url(name)}.png`:preview(name)
function previewChange(button,route,data={}){
  if(settling)return
  $('#options').hidePopover()
  const {generation,grid_hash,study_epoch}=state
  return perform(button,async()=>{
    if(study_epoch!==state.study_epoch)return
    const draft=await api(route,{...data,base_generation:generation,base_grid_hash:grid_hash})
    return ()=>changePreview(state,draft.proposal_id,reviewImage,
      (action,id,restore_missing)=>api('proposal/'+id+'/'+action,{restore_missing},study_epoch),
      result=>{
        if(result.renewal_error||result.renewal_details?.length||result.renewal_conflicts?.length)notify(renewalMessage(result))
        sync()
      })
  })
}
// Only an explicit confirmation creates and accepts this exact personal preference.
function saveStyle(button,selection){
  const {generation,study_epoch,preferences:{personal:{defaults}}}=state
  const choice={}
  for(const [key,value] of Object.entries({palette:'refined_bright_8',theme:'default'})){
    if(!defaults[key]||(selection[key]&&selection[key]!==defaults[key]))choice[key]=selection[key]||value
  }
  if(!Object.keys(choice).length)return $('#style-picker')?.close()
  return perform(button,async()=>{
    if(study_epoch!==state.study_epoch)return
    const draft=await api('preferences',{level:'personal',action:'set',base_generation:generation,...choice},study_epoch)
    await api('proposal/'+draft.proposal_id+'/accept',{},study_epoch)
    return ()=>{
      $('#style-picker')?.close()
      notify(t('已保存新课题默认样式'))
    }
  })
}
function render(focus = document.activeElement.dataset,relocate=false) {
  const field = document.activeElement
  const previous = visible
  const editing = field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement
  const {title,reviews} = state
  document.title = title + ' · SciPlot'
  $('#title').textContent = $('#title').title = title
  if(tab==='reviews'&&!reviews.length || tab==='history'&&!state.history.length)tab='figures'
  $('[data-tab=reviews]').hidden = !reviews.length
  if(!$('#options').matches(':popover-open'))$('#options').innerHTML=menu(state)
  paletteDrawer(state,(button,choice)=>{
    const route=choice.level?'preferences':choice.history_id?'history/'+choice.history_id+'/rollback':'palette'
    previewChange(button,route,choice)
  })
  $('#change-preview')?.sync(state)
  styleIntro($('#style-intro'),state)
  const count=reviews.filter(p=>!p.stale).length
  $('#count').hidden = !count
  $('#count').textContent = count
  queue.update(state)
  showUpstream()
  if(tab!=='figures')finder.hide()
  document.querySelectorAll('[data-tab]').forEach(el => el.setAttribute('aria-pressed', el.dataset.tab === tab))
  redrawGallery=tab==='figures'&&viewer.open
  if (tab==='figures'&&!redrawGallery){
    present.beforeRedraw()
    main.innerHTML = figures()
  }
  if(tab==='compose'&&!viewer.open) mountComposer(main,state,{
    image:preview,save:savePlate,report:err=>notify(err.message),inspect:openPanel,exportPage
  })
  if (tab==='reviews') {
    const query=field.id==='review-search'?field.value:''
    main.innerHTML = review(active(),state,mode,{reviews,feedback})
    reviewSearch(main,name=>{
      reviewId=active().proposal_id
      located=name
      address()
      focusTarget()
    },query)
    paintBoard(main,reviewImage,active()).catch(err=>notify(err.message))
  }
  if (tab==='history') main.innerHTML=historical?historyView(preview,historical):historyList(state)
  if (viewer.open) {
    if(!viewingProposal)slides = slides.filter(group)
    inspect()
  }
  if (tab==='figures' && !viewer.open) restoreFocus(focus,previous)
  if(!viewer.open)focusTarget(relocate||!!focus.candidate)
  const next = editing && !viewer.open && document.getElementById(field.id)
  if (next && next!==field && next.selectionStart !== null) {
    next.focus({preventScroll:true})
    next.setSelectionRange(field.selectionStart,field.selectionEnd)
  }
}
function restoreFocus(focus,previous) {
  const action=['reset','fold'].includes(focus.action)
  const name=focus.panel||focus.comment||focus.more
  if(!name&&!action)return
  let target=action?main.querySelector(`[data-action="${focus.action}"]`):galleryTarget(main,focus)
  if(!target&&name){
    const index=Math.min(previous.indexOf(name),visible.length-1)
    target=main.querySelectorAll('[data-panel]')[index]
  }
  const next = target || main.querySelector('[data-action=reset]') || $('#tools')
  next.focus({preventScroll:true})
}
function figures() {
  visible=[]
  const groups=finder.results(state,collapsed)
  if(!state.figure_count)return `<section class="empty">${state.reviews.some(p=>!p.stale)?t('请在待审中核对建图方案'):t('等待提交建图方案')}</section>`
  if(!groups.length)return `<section class="empty"><button data-action="reset">${t('清除筛选')}</button></section>`
  if(finder.notes()){
    visible=groups.flatMap(g=>g.panels.map(p=>p.name))
    return finder.view(groups,state,preview)
  }
  return ['body','si','rebuttal'].map(area=>{
    const rows=groups.filter(g=>g.area===area)
    if(!rows.length)return ''
    const fold=rows[0].folded
    if(!fold)visible.push(...rows.flatMap(g=>g.panels.map(p=>p.name)))
    const toggle=area==='rebuttal'?`<h2>${t('审稿回复信')}</h2>`:area==='si'&&finder.canFold() ? `<button data-action="fold" aria-expanded="${!fold}">
      ${t('补充材料')} ${icon(fold ? 'down' : 'up')}</button>` : ''
    return `<section class="group">${toggle}${fold?'':finder.view(rows,state,preview)}</section>`
  }).join('')
}

const present=lightbox({
  async points({panel,base_generation,points_offset,proposal_id}){
    const params=new URLSearchParams({panel,v:base_generation,epoch:state.study_epoch,offset:points_offset})
    if(proposal_id)params.set('proposal',proposal_id)
    const res=await fetch('/api/panel_points?'+params)
    if(!res.ok)throw Error((await res.json()).message)
    return res.json()
  },
  async provenance({panel,target,base_generation,proposal_id}){
    const params=new URLSearchParams({panel,target,v:base_generation,epoch:state.study_epoch})
    if(proposal_id)params.set('proposal',proposal_id)
    const res=await fetch('/api/derivation?'+params)
    const data=await res.json()
    if(!res.ok)throw Error(data.message)
    return data
  },
  jump:name=>{
    if(viewingProposal&&slides.includes(name))return openPanel(name)
    viewingProposal=null
    slides=displayGrid(state.grid).flatMap(g=>g.panels.map(p=>p.name))
    openPanel(name)
  },
  files:true, write:context, copyPrompt:queue.copyPrompt, report:notify, closed:closePanel,
  preview:(name,id)=>id?'/api/proposal/'+id+'/after/'+url(name)+'.png':preview(name),
  canReturn:()=>!redrawGallery,
  image:async (name,id,generation)=>{
    const query='?epoch='+state.study_epoch+'&v='+generation+(id?'&proposal='+id:'')
    const res=await fetch('/api/svg/'+url(name)+'.svg'+query+'&viewer=1')
    if(!res.ok)throw Error((await res.json()).message)
    if(res.status===204)return {pdf:region=>'/api/pdf/'+url(name)+'.pdf'+query+'&viewport='+region.join(',')}
    return res.text()
  },
  step:delta=>openPanel(slides[slides.indexOf(current)+delta])
})
installGlass()
inspectCandidates(main,name=>openPanel(name,[],{proposal_id:active().proposal_id}))
function inspect(destination) {
  const view=reviewView(state,viewingProposal)
  if(!view?.grid.some(g=>g.panels.some(p=>p.name===current)))return viewer.close()
  present.show(view,current,slides,destination)
}
function openPanel(name,order=visible,destination) {
  if(!name)return
  if(!viewer.open)viewingProposal=destination?.proposal_id
  if(viewingProposal){
    const view=reviewView(state,viewingProposal)
    if(!view)return
    slides=view.grid[0].panels.map(p=>p.name)
    if(!slides.includes(name))return
    if(!viewer.open)opener=destination
    if(tab==='reviews'&&reviewId===viewingProposal){
      located=name
      address()
    }
    current=name
    inspect(destination)
    if(currentWrite||selected()!==name||state.context.selected_proposal!==viewingProposal)
      context({selected_proposal:viewingProposal,selected_panel:name})
    return
  }
  if(!group(name))return
  if(!viewer.open){
    slides=order.slice()
    opener=destination||{panel:name}
  }
  current=name
  inspect(destination)
  if(selected()!==name||state.context.selected_proposal||currentWrite)context({selected_panel:name,selected_group:group(name).id})
}
function closePanel(){
  if(redrawGallery)render(opener?.queue?{}:opener||{})
  else if(tab==='figures'&&opener)restoreFocus(opener,visible)
  if(tab==='compose'){
    if(main.dataset.grid!==state.grid_hash||main.dataset.generation!==String(state.generation))render()
    main.querySelector('.slot[aria-pressed=true]')?.focus({preventScroll:true})
  }
  if(opener?.queue)$('#revision-queue').focus({preventScroll:true})
  else if(tab==='reviews'&&located)focusTarget()
  current=opener=viewingProposal=null
}
document.addEventListener('keydown', e => {
  if (!state || document.querySelector(':popover-open') || e.isComposing || e.keyCode===229 || e.altKey || e.ctrlKey || e.metaKey) return
  const key = e.key.toLowerCase()
  if(document.querySelector('dialog[open]'))return
  if(tab!=='figures'||e.target.matches('textarea,input,select'))return
  const tile = e.target.closest('.tile')
  if (key.startsWith('arrow')) {
    e.preventDefault()
    const origin=tile||e.target.closest('.note-row,.panel-card')?.querySelector('.tile')
    navigate(origin,key)
    return
  }
  if (!tile && e.target.closest('button,a,summary')) return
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
    if(reviewView(state,data.proposal_id)?.generation!==data.base_generation)return
    confirmAnnotation(data,result)
    done?.()
    state.context = result.context
    state.locked_panels = result.locked_panels
    if (done || 'lock' in data || 'unlock' in data) render()
    return true
  }).catch(err => {
    if(epoch!==state.study_epoch)return
    notify(err.message)
    if(err.cause?.reason_code==='project_conflict')sync()
    else render()
    return false
  }).finally(() => currentWrite--)
  return writes
}
function choose(key) {
  reviewId = key
  mode = 'curtain'
  if (viewer.open) viewer.close()
  selectTab('reviews')
  if (key && (currentWrite||state.context.selected_proposal !== key)) context({selected_proposal:key})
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
    const message=button.closest('#style-picker')?.querySelector('[role=status]')
    if(message)message.textContent=err.message
    else notify(err.message)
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
  const focus=document.activeElement.dataset, previous=visible
  main.innerHTML=figures()
  restoreFocus(focus,previous)
  window.scrollTo(0,0)
}
document.addEventListener('input',e => {
  const input = e.target
  if (input.id === 'reason') feedback.set(active().proposal_id,input.value)
})
// A proposal arriving over SSE must not replace the active IME editor.
document.addEventListener('compositionstart',() => { composing = true })
document.addEventListener('compositionend',() => {
  composing = false
  if (pending) sync()
})
function syncAcceptSelection() {
  const boxes = [...main.querySelectorAll('input[data-accept-panel]')]
  const acceptBtn = main.querySelector('.footer [data-action="accept"]')
  if (!boxes.length || !acceptBtn) return
  const names = boxes.filter(el => el.checked && !el.disabled).map(el=>el.dataset.acceptPanel)
  acceptBtn.disabled = !selectionReady(active(),names)
  acceptBtn.innerHTML = icon('tick') + acceptLabel(active(),names.length,boxes.length)
}
document.addEventListener('change',e => {
  const input = e.target
  if(input.closest('#rebuttal-kit'))$('#kit-error').textContent=''
  if(input.closest('.formats'))$('#options [role=alert]').textContent=''
  if (input.id==='style-preset')previewChange(input,'theme',{theme:input.value})
  if (input.id==='choose') choose(input.value)
  if (input.dataset.acceptPanel !== undefined) syncAcceptSelection()
})
document.addEventListener('click',e => {
  const button = e.target.closest('button')
  if (!button || !state || button.disabled) return
  if(button.dataset.link){
    const holder=button.closest('.link-menu')
    holder.open=false
    const panel=holder.dataset.linkPanel,format=button.dataset.link
    const base_generation=state.generation
    if(format==='finder'){
      api('reveal',{target:'link_svg',figure:panel,base_generation}).catch(err=>notify(err.message))
    }else{
      api('link',{panel,format,base_generation}).then(async ({path})=>{
        try{await navigator.clipboard.writeText(path);notify(t('已复制链接路径')+' · '+format.toUpperCase())}
        catch{prompt(t('复制 Illustrator 链接路径'),path)}
      }).catch(err=>notify(err.message))
    }
    return
  }
  if(viewer.contains(button))return
  if(button.hasAttribute('data-style-setup')){
    $('#options').hidePopover()
    return stylePicker(state,saveStyle)
  }
  if(button.hasAttribute('data-recommended'))return saveStyle(button,{})
  if(button.id==='open-milestones'){
    $('#options').hidePopover()
    return milestonePanel(state,api)
  }
  if(button.id==='calibrate'){
    $('#options').hidePopover()
    return calibrate()
  }
  if(button.id==='restore-links'){
    const base_generation=state.generation
    if(!confirm(t('将恢复全部审定的 PDF 和 SVG，覆盖手改文件。请先另存手改稿。继续吗？')))return
    return perform(button,async()=>{
      $('#options').hidePopover()
      await api('sync',{base_generation,restore_outputs:true})
      return ()=>notify(t('已恢复标准输出'))
    })
  }
  const {action,tab:target,mode:next,panel:name,undo} = button.dataset
  if(button.dataset.preference)return previewChange(button,'preferences',{level:button.dataset.level,action:button.dataset.preference})
  if(['source-data','statistical-summary'].includes(button.id))return perform(button,async()=>{
    const stats=button.id==='statistical-summary'
    const route=stats?'statistical-summary.md':'source-data.xlsx'
    const result=await fetch(`/api/${route}?epoch=${state.study_epoch}&v=${state.generation}&grid=${state.grid_hash}`)
    if(!result.ok)throw Error((await result.json()).message)
    const link=document.createElement('a')
    link.href=URL.createObjectURL(await result.blob())
    link.download=stats?'Statistical_Reporting_Summary.md':'Source Data.xlsx'
    link.click()
    setTimeout(()=>URL.revokeObjectURL(link.href),60000)
    $('#options').hidePopover()
  })
  if(button.id==='export-rebuttal'){
    const params={base_generation:state.generation,base_grid_hash:state.grid_hash}
    const milestone=$('#compare-round')?.value
    const panels=Array.from(document.querySelectorAll('#compare-list input:checked'),el=>el.value)
    if(milestone&&!panels.length || !milestone&&panels.length){
      $('#kit-error').textContent=t('请选择封存轮次和至少一张对比分图。')
      return
    }
    if(milestone)Object.assign(params,{compare_milestone:milestone,compare_panels:panels})
    return perform(button,async()=>{
      $('#options').hidePopover()
      await publishing($('#more'),t('正在导出回复信图件…'),'export_rebuttal',params)
      return ()=>notify(t('回复信图件已导出')+' · exports/rebuttal','rebuttal')
    })
  }
  if(button.dataset.output){
    const archive=button.dataset.output==='archive'
    const formats=Array.from(document.querySelectorAll('#options .formats input:checked'),el=>el.value)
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
  if (name) return openPanel(name,visible,{panel:name,thumbnail:e.target.closest('img')})
  if (button.dataset.comment) return openPanel(button.dataset.comment,visible,{...button.dataset})
  if (target==='reviews' || action==='review')return choose(active()?.proposal_id)
  if (target) return selectTab(target)
  if (next) {
    mode = next
    return setComparison(main,mode)
  }
  if (action==='reset') {
    finder.reset()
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
  if(undo)return previewChange(button,'history/'+undo+'/rollback')
  if (action==='accept' || action==='reject') {
    const composed=active().plates?.length
    const key = active().proposal_id, reason = $('#reason').value, page=navigation
    const boxes = action==='accept' ? [...main.querySelectorAll('input[data-accept-panel]')] : []
    const chosen = boxes.filter(el => el.checked && !el.disabled).map(el => el.dataset.acceptPanel)
    if (action==='accept' && boxes.length && !chosen.length) return
    const payload = {reason}
    if(action==='accept'){
      if(key!==button.dataset.proposal||active().review_token!==button.dataset.reviewToken)return
      payload.review_token=button.dataset.reviewToken
      if(active().selectable){
        if(!selectionReady(active(),chosen))return
        payload.panels=chosen
      }
    }
    return perform(button,async () => {
      const result=await withRestore(restore_missing=>api('proposal/'+key+'/'+action,{...payload,restore_missing}))
      if(result.renewal_error||result.renewal_details?.length||result.renewal_conflicts?.length)notify(renewalMessage(result))
      else if(result.remaining_proposal_id){
        const n=result.accepted_panels?.length||chosen.length
        const rem=result.remaining_panels?.length||(boxes.length-n)
        notify(t('已采纳 {accepted} 张，其余 {remaining} 张保留待审').replace('{accepted}',n).replace('{remaining}',rem))
      }
      feedback.delete(key)
      if(page===navigation){
        if(result.remaining_proposal_id){
          tab='reviews'
          reviewId=result.remaining_proposal_id
          located=null
        }else{
          tab=composed&&action==='accept'?'compose':'figures'
          reviewId=located=null
        }
        address()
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
