import { t, languagePicker, bindLabels, applyLanguage, failure, reviewTitle } from './i18n.js'
// Embedded workbench. The parent is the only transport, including for images.
bindLabels($('header'))
quickGuide()
const queue=revisionQueue(openDetail,message=>{
  const notice=$('#notice')
  $('#stage').before(notice)
  notice.textContent=message
  setTimeout(()=>{if(notice.textContent===message)notice.textContent=''},3800)
})
const mountAppComposer=composer()
const imagesApp=new Map(), reasons=new Map()
let compareMode='curtain'
function imageFor(panel,proposal_id,side) {
  const key=JSON.stringify([study.generation,proposal_id,panel,side])
  if(!imagesApp.has(key))imagesApp.set(key,tool('image',{panel,proposal_id,side,base_generation:study.generation}).then(r=>r.src).catch(error=>{
    imagesApp.delete(key)
    throw error
  }))
  return imagesApp.get(key)
}
function updateLanguage(){
  $('#app-language').innerHTML=languagePicker()+icon('down')
  if(!study)return
  show(mode)
  if($('#viewer').open)presentApp.show(reviewView(study,appProposal),selected,slides)
}
document.addEventListener('localechange',updateLanguage)
let seq=0, epoch=0, transition=0, refreshID=0, study, paper, selected, reviewID, reviewGrid, groupIndex=0, mode
const deciding=new Set()
updateLanguage()
const pending=new Map()
const send=msg=>parent.postMessage({jsonrpc:'2.0',...msg},'*')
function rpc(method,params) {
  const id=++seq
  return new Promise((resolve,reject)=>{
    pending.set(id,{resolve,reject})
    send({method,params,id})
  })
}
async function tool(action,args={},target=paper) {
  async function request(options){
    const result=await rpc('tools/call',{name:'sciplot_app',arguments:{paper:target,action,...options}})
    if(result.isError)throw failure(result.structuredContent)
    return result.structuredContent
  }
  let data=await request(args)
  if(action==='context'&&data.completed)return tool('view',{},target)
  if(!['view','pdf_view','derivation'].includes(action)||!data.next_cursor)return data
  const parts=[data.fragment]
  while(data.next_cursor){
    data=await request({...args,view_cursor:data.next_cursor})
    parts.push(data.fragment)
  }
  return JSON.parse(parts.join(''))
}
function alertError(e) {
  const dialog=$('#viewer'), notice=$('#notice')
  if(dialog.open)dialog.append(notice)
  else $('#stage').before(notice)
  notice.textContent=e.message
}
function theme(host) {
  if(applyLanguage(host.locale))document.dispatchEvent(new Event('localechange'))
  if(host.theme) document.documentElement.dataset.theme=host.theme
  for(const [key,value] of Object.entries(host.styles?.variables||{}))
    if(key.startsWith('--'))document.documentElement.style.setProperty(key,value)
}
window.addEventListener('message',e=>{
  if(e.source!==parent || e.data?.jsonrpc!=='2.0')return
  const {method,params,result,error,id}=e.data
  if(pending.has(id)){
    const promise=pending.get(id)
    pending.delete(id)
    if(error) promise.reject(Error(error.message))
    else promise.resolve(result)
  } else if(method==='ui/notifications/host-context-changed')theme(params)
  else if(method==='ui/notifications/tool-result' && params.structuredContent?.app)
    load(params.structuredContent).catch(alertError)
  else if(method==='ui/resource-teardown')send({id,result:{}})
})
async function load(data) {
  const ticket=++transition, target=data.app.paper
  $('#change-preview')?.close()
  presentApp.detach()
  const next=data.reviews?data:await tool('view',{},target)
  if(ticket!==transition)return
  presentApp.detach()
  appOpener=appProposal=null
  refreshCards=false
  if(paper!==target){imagesApp.clear();reasons.clear()}
  finder.reset()
  paper=target
  reviewID=data.proposal_id||data.app.proposal_id||(!next.grid.some(g=>g.panels.length)&&next.reviews.find(r=>!r.stale)?.proposal_id)||undefined
  study=next
  reviewGrid=study.grid_hash
  selected=data.focus_panel || data.app.panel || (data.proposal_id && data.panels?.[0]) || study.context.selected_panel
  groupIndex=Math.max(0,study.grid.findIndex(g=>g.panels.some(p=>p.name===selected)))
  show(reviewID?'review':'sheets')
}
async function choosePalette(button,choice){
  const target=paper, request=transition, generation=study.generation
  if(deciding.has(target))return
  deciding.add(target)
  button.disabled=true
  try {
    await writing
    if(request!==transition)return
    const draft=await tool(choice.history_id?'rollback':'palette',{...choice,base_generation:generation},target)
    if(request!==transition)return
    const next=await tool('view',{},target)
    if(request!==transition)return
    study=next
    reviewGrid=study.grid_hash
    show(mode)
    changePreview(study,draft.proposal_id,imageFor,
      (action,proposal_id,restore_missing)=>tool(action,{proposal_id,restore_missing},target),
      result=>{
        if(request!==transition)return
        imagesApp.clear()
        tool('view',{},target).then(next=>{
          if(request!==transition)return
          study=next
          reviewGrid=study.grid_hash
          show(mode==='review'&&!study.reviews.length?'sheets':mode)
          if(result.renewal_error||result.renewal_details?.length||result.renewal_conflicts?.length)alertError(Error(renewalMessage(result)))
        }).catch(alertError)
      })
  }catch(err){if(request===transition)alertError(err)}
  finally{deciding.delete(target);button.disabled=false}
}
function show(next) {
  if(!study)return
  mode=next
  if(mode!=='sheets')finder.hide()
  const ticket=++epoch
  presentApp.beforeRedraw()
  $('#notice').textContent=''
  $('h1').textContent=study.title
  paletteDrawer(study,choosePalette)
  queue.update(study)
  $('#review-count').textContent=study.reviews.filter(r=>!r.stale).length||''
  $('#review').hidden=!study.reviews.length
  for(const b of document.querySelectorAll('nav button'))b.setAttribute('aria-pressed',b.id===mode)
  $('#content').className=''
  $('#content').replaceChildren()
  $('#tools-app').replaceChildren()
  renderApp(ticket).catch(alertError)
}
function select(items,index,onchange,label=t('切换图组')) {
  const el=document.createElement('select')
  el.replaceChildren(...items.map((item,i)=>new Option(item,String(i))))
  el.selectedIndex=index
  el.onchange=()=>onchange(el.selectedIndex)
  const wrap=document.createElement('div')
  wrap.className='select'
  wrap.innerHTML=icon('down')
  wrap.prepend(el)
  el.setAttribute('aria-label',label)
  $('#tools-app').append(wrap)
}
async function renderApp(ticket) {
  const content=$('#content')
  if(mode==='compose'){
    const request=transition
    mountAppComposer(content,study,{inspect:openDetail,save:async data=>{
      const result=await tool('plate',data)
      if(request===transition)$('#notice').textContent=''
      return result
    },image:imageFor,
      report:err=>appError(err,request).catch(alertError)})
    return
  }
  if(mode==='review') {
    if(study.grid_hash!==reviewGrid){
      const next=await tool('view')
      if(ticket!==epoch)return
      study=next
      reviewGrid=study.grid_hash
    }
    const reviews=study.reviews
    if(!reviews.length){content.innerHTML=`<div class="empty">${t('暂无待审方案')}</div>`;return}
    const choice=reviewID??study.context.selected_proposal
    const r=reviews.find(r=>r.proposal_id===choice&&(reviewID||!r.stale))??(reviewID?null:reviews.find(r=>!r.stale)??reviews[0])
    if(!r){
      reviewID=null
      content.innerHTML=`<div class="empty">${t('工程已更新，请重新选择版本')}</div>`
      return
    }
    reviewID=r.proposal_id
    const names=reviewNames(r,study)
    if(reviews.length>1)select(reviews.map(r=>reviewTitle(r)),reviews.indexOf(r),i=>{
      reviewID=reviews[i].proposal_id
      if(study.context.selected_proposal!==reviewID)writeApp({selected_proposal:reviewID})
      selected=null
      show(mode)
    },t('待审方案'))
    else content.innerHTML=`<h2 id="task">${html(reviewTitle(r))}</h2>`
    const proposal_id=r.proposal_id
    const pairs=Object.values(r.panels).filter(item=>item.before_size&&item.after_size)
    const canSlide=pairs.every(aligned)&&
      r.plates.every(plate=>samePlateSize(plate,study.plate_label))
    const layout=canSlide?compareMode:'both'
    let body=reviewMessages(r)
    body+=groupChange(r)
    body+=r.plates.map(plate=>plateReview(plate,r,study.plate_label,layout)).join('')
    if(names.length){
      const name=names.includes(selected)?selected:names[0]
      if(names.length>1)select(names,names.indexOf(name),i=>{selected=names[i];show(mode)},t('切换分图'))
      const info=r.panels[name]
      const image=async side=>info[side+'_size']?await imageFor(name,proposal_id,side):''
      const [before,after]=await Promise.all([image('before'),image('after')])
      if(ticket!==epoch)return
      body+=comparison(name,info,{paper:study,title:r.title,key:proposal_id+name,mode:layout,left:baseLabel(r),before,after})
    }else if(!r.plates.length&&!r.before_grid&&!r.preference){
      content.insertAdjacentHTML('beforeend',`<div class="empty">${t('请在工作台核对图组顺序')}</div>`)
      return
    }
    const images=pairs.length||r.plates.length
    content.insertAdjacentHTML('beforeend',(images?comparisonSwitch(layout,canSlide):'')+body)
    if(images)content.querySelector('.segment').onclick=e=>{
      if(e.target.dataset.mode){compareMode=e.target.dataset.mode;setComparison(content,compareMode)}
    }
    if(r.plates.length)await paintBoard(content,imageFor,r)
    if(ticket!==epoch)return
    if(r.preference){
      content.insertAdjacentHTML('beforeend','<p>'+t('请在本机工作台核对并采纳偏好')+'</p>')
      return
    }
    const selectable=r.selectable&&!r.stale
    if(selectable)content.insertAdjacentHTML('beforeend',`<div class="row controls">${names.map(n=>
      `<label class="panel-select"><input type="checkbox" data-accept-panel="${html(n)}" ${r.blocked_panels[n]?'disabled':''}>${html(n)}</label>`).join('')}</div>`)
    content.insertAdjacentHTML('beforeend',`<div class="footer">
      <input aria-label="${t('驳回意见')}" placeholder="${t('驳回意见（可选）')}"><div class="row controls"><button value="reject">${t('驳回')}</button>
      <button value="accept" class="primary" ${r.stale||selectable?'disabled':''}>${acceptLabel(r,0,names.length)}</button></div></div>`)
    const boxes=[...content.querySelectorAll('[data-accept-panel]')]
    const selectedNames=()=>boxes.filter(b=>b.checked&&!b.disabled).map(b=>b.dataset.acceptPanel)
    for(const box of boxes)box.onchange=()=>{
      const button=$('.footer [value=accept]'), chosen=selectedNames()
      button.disabled=!selectionReady(r,chosen)
      button.textContent=acceptLabel(r,chosen.length,names.length)
    }
    $('.footer').dataset.id=proposal_id
    const reason=$('.footer input')
    reason.value=reasons.get(proposal_id)||''
    reason.oninput=()=>reasons.set(proposal_id,reason.value)
    const decision=JSON.stringify([paper,proposal_id])
    if(deciding.has(decision))$('.footer').inert=true
    $('.footer').onclick=async e=>{
      if(e.target.tagName!=='BUTTON'||deciding.has(decision))return
      const action=e.target.value
      const form=e.currentTarget
      const target=paper
      const scope=action==='accept'?{review_token:r.review_token,...(selectable?{panels:selectedNames()}:{})}:{}
      if(selectable&&action==='accept'&&!selectionReady(r,scope.panels))return
      deciding.add(decision)
      form.inert=true
      try {
        await writing
        const result=await withRestore(restore_missing=>tool(action,{proposal_id,...scope,reason:form.querySelector('input').value,restore_missing},target))
        if(target!==paper)return
        reasons.delete(proposal_id)
        if(reviewID===proposal_id)reviewID=result.remaining_proposal_id||null
        imagesApp.clear()
        const request=++refreshID
        const next=await tool('view',{},target)
        if(target!==paper||request!==refreshID)return
        study=next
        reviewGrid=study.grid_hash
        const leave=ticket===epoch||mode==='review'&&!study.reviews.length
        show(result.remaining_proposal_id?'review':leave?(r.plates.length?'compose':'sheets'):mode)
        if(result.renewal_error||result.renewal_details?.length||result.renewal_conflicts?.length)alertError(Error(renewalMessage(result)))
      }catch(err){
        if(target===paper)alertError(err)
      }finally{
        deciding.delete(decision)
        if(target===paper&&mode==='review'&&$('.footer')?.dataset.id===proposal_id)$('.footer').inert=false
      }
    }
    return
  }
  const groups=finder.results(study,false,groupIndex)
  const group=groups.find(g=>g.index===groupIndex)||groups[0]
  slides=group ? group.panels.map(p=>p.name) : []
  if(!group){
    if(study.grid.some(g=>g.panels.length)){
      content.innerHTML=`<div class="empty"><button data-action="reset">${t('清除筛选')}</button></div>`
      content.querySelector('button').onclick=()=>{finder.reset();filterApp();$('#tools').focus()}
    }else{
      content.innerHTML=`<div class="empty">${study.reviews.some(r=>!r.stale)?t('请在待审中核对建图方案'):t('等待建图')}</div>`
    }
    return
  }
  content.innerHTML=finder.view([group],study)
  for(const b of content.querySelectorAll('[data-panel],[data-comment]')){
    b.onclick=e=>openDetail(b.dataset.panel||b.dataset.comment,slides,{...b.dataset,thumbnail:e.target.closest('img')})
  }
  for(const b of content.querySelectorAll('.tile')){
    const src=await imageFor(b.dataset.panel)
    if(ticket!==epoch)return
    b.querySelector('img').src=src
  }
}
function filterApp(){
  selected=null
  show('sheets')
  window.scrollTo(0,0)
}
const finder=galleryControls(filterApp,index=>{
  groupIndex=index
  filterApp()
  $('#content .tile')?.focus({preventScroll:true})
})
let slides=[],writing=Promise.resolve(),writeCount=0, refreshCards=false
let appOpener,appProposal
inspectCandidates($('#content'),name=>openDetail(name,[],{proposal_id:reviewID}))
function openDetail(name,order=slides,destination) {
  if(!name)return
  if(!$('#viewer').open){
    appOpener=destination
    appProposal=destination?.proposal_id
  }
  const view=reviewView(study,appProposal)
  if(!view)return
  selected=name
  $('#notice').textContent=''
  slides=appProposal?view.grid[0].panels.map(p=>p.name):order
  presentApp.show(view,name,slides,destination)
  if(appProposal){
    if(writeCount||study.context.selected_panel!==name||study.context.selected_proposal!==appProposal)
      writeApp({selected_panel:name,selected_proposal:appProposal})
    return
  }
  if(writeCount||study.context.selected_proposal||study.context.selected_panel!==name){
    const group=study.grid.find(g=>g.panels.some(p=>p.name===name))
    writeApp({selected_panel:name,selected_group:group.id})
  }
}
const presentApp=lightbox({
  points:args=>tool('panel_points',args),
  provenance:args=>tool('derivation',args),
  jump:name=>{
    if(appProposal&&slides.includes(name))return openDetail(name)
    appProposal=null
    openDetail(name,displayGrid(study.grid).flatMap(g=>g.panels.map(p=>p.name)))
  },
  step:delta=>openDetail(slides[slides.indexOf(selected)+delta]),
  async image(panel,proposal_id,generation){
    const target=paper, request=transition, parts=[]
    let vector_cursor
    do{
      const chunk=await tool('vector',{panel,proposal_id,vector_cursor,base_generation:generation},target)
      if(request!==transition||generation!==reviewView(study,proposal_id)?.generation)return
      if(chunk.pdf)return {pdf:async viewport=>
        (await tool('pdf_view',{panel,viewport,base_generation:generation},target)).src}
      parts.push(chunk.svg)
      vector_cursor=chunk.next_cursor
    }while(vector_cursor)
    return parts.join('')
  },
  report:message=>alertError(Error(message)),
  write:writeApp, copyPrompt:queue.copyPrompt, closed:closeDetail, preview:(name,id)=>id?imageFor(name,id,'after'):imageFor(name), canReturn:()=>!refreshCards
})
installGlass()
function redrawCards(focus){
  show(mode)
  if(focus?.panel||focus?.comment||focus?.more)
    (galleryTarget($('#content'),focus)||$('#content button')||$('#tools')).focus({preventScroll:true})
}
function closeDetail(){
  if(mode==='sheets'){
    if(refreshCards)redrawCards(appOpener)
    else if(appOpener)galleryTarget($('#content'),appOpener)?.focus({preventScroll:true})
  }
  if(appOpener?.queue)$('#revision-queue').focus({preventScroll:true})
  refreshCards=false
  appOpener=appProposal=null
}
async function appError(err,request){
  if(request!==transition)return
  if(err.cause?.reason_code==='project_conflict'){
    const ticket=++refreshID
    const latest=await tool('view')
    if(request!==transition||ticket!==refreshID)return
    study=latest
    reviewGrid=study.grid_hash
    show(mode)
    if($('#viewer').open){
      if(mode==='compose'){
        const names=new Set(study.grid.flatMap(g=>g.panels.map(p=>p.name)))
        slides=slides.filter(n=>names.has(n))
      }
      if(slides.includes(selected)&&reviewView(study,appProposal))presentApp.show(reviewView(study,appProposal),selected,slides)
      else $('#viewer').close()
    }
  }
  alertError(err)
}
function writeApp(data,done){
  const target=paper, request=transition
  data.base_generation??=study.generation
  writeCount++
  writing=writing.then(async()=>{
    const result=await tool('context',data,target)
    confirmAnnotation(data,result)
    done?.()
    if(target!==paper||request!==transition||reviewView(study,data.proposal_id)?.generation!==data.base_generation)return
    $('#notice').textContent=''
    study.context=result.context
    study.locked_panels=result.locked_panels
    paletteDrawer(study,choosePalette)
    queue.update(study)
    if(mode==='sheets' && (done||data.lock||data.unlock)){
      refreshCards=$('#viewer').open
      if(!refreshCards)redrawCards(document.activeElement.dataset)
    }
    if($('#viewer').open)presentApp.show(reviewView(study,appProposal),selected,slides)
    return true
  }).catch(async err=>{
    await appError(err,request).catch(alertError)
    return false
  }).finally(()=>writeCount--)
  return writing
}
for(const b of document.querySelectorAll('nav button')) b.onclick=()=>show(b.id)
rpc('ui/initialize',{appInfo:{name:'SciPlot',version:'__SCIPLOT_VERSION__'},appCapabilities:{},protocolVersion:'2026-01-26'}).then(result=>{
  theme(result.hostContext||{})
  send({method:'ui/notifications/initialized',params:{}})
}).catch(alertError)
