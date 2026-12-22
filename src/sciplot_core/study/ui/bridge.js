// Embedded workbench. The parent is the only transport, including for images.
const mountAppComposer=composer()
let seq=0, epoch=0, study, paper, selected, reviewID, reviewGrid, groupIndex=0, mode
const pending=new Map()
const send=msg=>parent.postMessage({jsonrpc:'2.0',...msg},'*')
function rpc(method,params) {
  const id=++seq
  return new Promise((resolve,reject)=>{
    pending.set(id,{resolve,reject})
    send({method,params,id})
  })
}
async function tool(action,args={}) {
  const result=await rpc('tools/call',{name:'sciplot_app',arguments:{paper,action,...args}})
  if(result.isError) throw Error(result.content[0].text)
  return result.structuredContent
}
function alertError(e) {
  const dialog=$('#viewer'), notice=$('#notice')
  if(dialog.open)dialog.append(notice)
  else $('#stage').before(notice)
  notice.textContent=e.message
}
function theme(host) {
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
  const ticket=++epoch
  if($('#viewer').open)$('#viewer').close()
  paper=data.app.paper
  reviewID=data.app.proposal_id
  const state=data.reviews?data:await tool('view')
  if(ticket!==epoch)return
  study=state
  reviewGrid=study.grid_hash
  selected=data.app.panel || study.context.selected_panel
  groupIndex=Math.max(0,study.grid.findIndex(g=>g.panels.some(p=>p.name===selected)))
  show(reviewID?'review':'sheets')
}
function show(next) {
  if(!study)return
  mode=next
  const ticket=++epoch
  $('#notice').textContent=''
  $('h1').textContent=study.title
  $('#review-count').textContent=study.reviews.length||''
  $('#review').hidden=!study.reviews.length
  for(const b of document.querySelectorAll('nav button'))b.setAttribute('aria-pressed',b.id===mode)
  $('#content').className=''
  $('#content').replaceChildren()
  $('#tools-app').replaceChildren()
  renderApp(ticket).catch(alertError)
}
function select(items,index,onchange,label='切换图组') {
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
    study.project_file=paper
    mountAppComposer(content,study,{inspect:openDetail,save:data=>tool('plate',data),image:async panel=>(await tool('image',{panel})).src,
      report:message=>$('#notice').textContent=message})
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
    if(!reviews.length){content.innerHTML='<div class="empty">暂无待审方案</div>';return}
    const r=reviews.find(r=>r.proposal_id===reviewID)||reviews[0]
    const names=Object.keys(r.panels)
    if(reviews.length>1)select(reviews.map(r=>r.title),reviews.indexOf(r),i=>{
      reviewID=reviews[i].proposal_id
      selected=null
      show(mode)
    },'待审方案')
    else content.innerHTML=`<h2 id="task">${html(r.title)}</h2>`
    const proposal_id=r.proposal_id
    let body='',canSlide,layout
    if(r.plates.length){
      canSlide=r.plates.every(plate=>plateHeight(plate.before)===plateHeight(plate.after))
      layout=canSlide?'curtain':'both'
      body=r.plates.map(plate=>plateReview(plate,proposal_id,study.plate_label,layout)).join('')
    }else if(names.length){
      const name=names.includes(selected)?selected:names[0]
      if(names.length>1)select(names,names.indexOf(name),i=>{selected=names[i];show(mode)},'切换分图')
      const info={...r.panels[name],changes:[]}
      const image=async side=>info[side+'_size']?(await tool('image',{panel:name,proposal_id,side})).src:''
      const [before,after]=await Promise.all([image('before'),image('after')])
      if(ticket!==epoch)return
      canSlide=aligned(info)
      layout=canSlide?'curtain':'both'
      body=comparison(name,info,{title:r.title,key:proposal_id+name,mode:layout,before,after})
    }else{
      content.insertAdjacentHTML('beforeend','<div class="empty">请在工作台核对图组顺序</div>')
      return
    }
    content.insertAdjacentHTML('beforeend',comparisonSwitch(layout,canSlide)+body)
    content.querySelector('.segment').onclick=e=>{
      if(e.target.dataset.mode)setComparison(content,e.target.dataset.mode)
    }
    if(r.plates.length)await paintBoard(content,async panel=>(await tool('image',{panel})).src)
    if(ticket!==epoch)return
    content.insertAdjacentHTML('beforeend',`<div class="footer glass">
      <input placeholder="驳回意见（可选）"><button value="reject">驳回</button>
      <button value="accept" class="primary" ${r.stale?'disabled':''}>采纳${names.length>1?'整组':''}</button></div>`)
    $('.footer').onclick=async e=>{
      if(e.target.tagName!=='BUTTON')return
      const action=e.target.value
      const form=e.currentTarget
      for(const button of form.querySelectorAll('button'))button.disabled=true
      try {
        await tool(action,{proposal_id,reason:form.querySelector('input').value})
        study=await tool('view')
        reviewGrid=study.grid_hash
        show(r.plates.length?'compose':'sheets')
      }catch(err){show('review');alertError(err)}
    }
    return
  }
  const group=study.grid[groupIndex]
  if(!group || !study.grid.some(g=>g.panels.length)){
    content.innerHTML='<div class="empty">等待建图</div>';return
  }
  select(study.grid.map(g=>g.title),groupIndex,i=>{groupIndex=i;selected=null;show(mode)})
  if(!group.panels.length){content.textContent='暂无分图';return}
  content.className='grid'
  for(const p of group.panels){
    const b=document.createElement('button')
    b.className='tile'
    b.title=p.name
    b.style.setProperty('--span',p.span)
    b.style.setProperty('--ratio',p.panel_size.replace('x','/'))
    b.onclick=()=>openDetail(p.name)
    content.append(b)
  }
  for(const b of content.children){
    const {src}=await tool('image',{panel:b.title})
    if(ticket!==epoch)return
    b.innerHTML=`<img alt="${html(b.title)}" src="${html(src)}">`
  }
}
let slides=[],writing=Promise.resolve()
function openDetail(name,order) {
  if(!name)return
  selected=name
  $('#notice').textContent=''
  slides=order||study.grid.flatMap(g=>g.panels.map(p=>p.name))
  presentApp(study,name,slides)
}
const presentApp=lightbox({
  step:delta=>openDetail(slides[slides.indexOf(selected)+delta],slides),
  image:async panel=>(await tool('vector',{panel})).svg,
  report:message=>alertError(Error(message)),
  write(data,done){
    const ticket=epoch
    writing=writing.then(async()=>{
      const result=await tool('context',data)
      if(ticket!==epoch)return
      study.context=result.context
      study.locked_panels=result.locked_panels
      done?.()
      if($('#viewer').open)presentApp(study,selected,slides)
    }).catch(alertError)
  }
})
for(const b of document.querySelectorAll('nav button')) b.onclick=()=>show(b.id)
rpc('ui/initialize',{appInfo:{name:'SciPlot',version:'6.0.0'},appCapabilities:{},protocolVersion:'2026-01-26'}).then(result=>{
  theme(result.hostContext||{})
  send({method:'ui/notifications/initialized',params:{}})
}).catch(alertError)
