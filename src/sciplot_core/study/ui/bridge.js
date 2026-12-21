// Embedded workbench. The parent is the only transport, including for images.
const mountAppComposer=composer()
let seq=0, epoch=0, study, paper, selected, reviewID, groupIndex=0, mode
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
const alertError=e=>{$('#notice').textContent=e.message}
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
  paper=data.app.paper
  reviewID=data.app.proposal_id
  const state=data.reviews?data:await tool('view')
  if(ticket!==epoch)return
  study=state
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
  $('#back-panel').hidden=mode!=='detail'
  $('#back-panel').onclick=()=>show('sheets')
  for(const b of document.querySelectorAll('nav button'))b.setAttribute('aria-pressed',b.id===(mode==='detail'?'sheets':mode))
  $('#inspect').hidden=mode!=='detail'
  $('#content').className=''
  $('#content').replaceChildren()
  $('#point').hidden=mode!=='detail'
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
    mountAppComposer(content,{...study,project_file:paper},{request:tool,image:async panel=>(await tool('image',{panel})).src,
      report:message=>$('#notice').textContent=message,submit:async data=>{
        const result=await tool('compose',data)
        study=await tool('view')
        reviewID=result.proposal_id
        show('review')
        return true
      }})
    return
  }
  if(mode==='review') {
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
    let body=''
    if(r.plates.length){
      body=r.plates.map(plate=>plateReview(plate,proposal_id)).join('')
    }else if(names.length){
      const name=names.includes(selected)?selected:names[0]
      if(names.length>1)select(names,names.indexOf(name),i=>{selected=names[i];show(mode)},'切换分图')
      const info={...r.panels[name],changes:[]}
      const image=async side=>info[side+'_size']?(await tool('image',{panel:name,proposal_id,side})).src:''
      const [before,after]=await Promise.all([image('before'),image('after')])
      if(ticket!==epoch)return
      body=comparison(name,info,{title:r.title,key:proposal_id+name,mode:aligned(info)?'curtain':'both',before,after})
    }else{
      content.insertAdjacentHTML('beforeend','<div class="empty">请在工作台核对图组顺序</div>')
      return
    }
    content.insertAdjacentHTML('beforeend',body)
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
  if(mode==='sheets'){
    content.className='sheet'
    for(const p of group.panels){
      const b=document.createElement('button')
      b.className='tile'
      b.title=p.name
      b.style.setProperty('--span',p.span)
      b.style.setProperty('--ratio',p.panel_size.replace('x','/'))
      b.onclick=()=>{selected=p.name;show('detail')}
      content.append(b)
    }
    for(const b of content.children){
      const {src}=await tool('image',{panel:b.title})
      if(ticket!==epoch)return
      b.innerHTML=`<img alt="${html(b.title)}" src="${html(src)}">`
    }
    return
  }
  const name=selected=selected||group.panels[0].name
  if(group.panels.length>1)select(group.panels.map(p=>p.name),group.panels.findIndex(p=>p.name===name),i=>{selected=group.panels[i].name;show(mode)},'切换分图')
  $('#photo').hidden=true
  $('#markers').replaceChildren()
  $('#points').replaceChildren()
  $('#photo').alt=name
  $('#note').value=study.context.panel_notes[name]||''
  const {src}=await tool('image',{panel:name,hd:true})
  if(ticket!==epoch)return
  $('#photo').src=src
  $('#photo').hidden=false
  await $('#photo').decode()
  if(ticket!==epoch)return
  const save=async(data,done)=>{
    try{
      const result=await tool('context',data)
      study.context=result.context
      if(ticket===epoch){done?.();drawPins()}
    }catch(err){alertError(err)}
  }
  const drawPins=()=>showPins(name,study.context.panel_pins[name]||[],save)
  drawPins()
  $('#comment button').onclick=()=>{save({selected_panel:name,note:$('#note').value})}
}
function positionPins(){
  const box=$('#photo').getBoundingClientRect(),frame=viewport.getBoundingClientRect()
  Object.assign(markers.style,{left:box.left-frame.left+'px',top:box.top-frame.top+'px',width:box.width+'px',height:box.height+'px'})
}
new ResizeObserver(positionPins).observe($('#photo'))
for(const b of document.querySelectorAll('nav button')) b.onclick=()=>show(b.id)
rpc('ui/initialize',{appInfo:{name:'SciPlot',version:'5.1.0'},appCapabilities:{},protocolVersion:'2026-01-26'}).then(result=>{
  theme(result.hostContext||{})
  send({method:'ui/notifications/initialized',params:{}})
}).catch(alertError)
