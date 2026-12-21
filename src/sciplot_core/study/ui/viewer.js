import { $, icon, url } from './common.js'
import { annotations } from './pins.js'

function controls(files) {
  const button=(id,key,label)=>`<button type="button" id="${id}" title="${label}" aria-label="${label}">${icon(key)}</button>`
  const file=ext=>`<svg aria-hidden="true" viewBox="0 0 26 26">
    <path d="M5 10V4q0-2 2-2h8l6 6v2m-6-8v6h6M5 20v2q0 2 2 2h12q2 0 2-2v-2" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" fill="none"/>
    <text x="13" y="18" font-size="9.5" text-anchor="middle" fill="currentColor">${ext}</text></svg>`
  return `<div class="viewer-bar glass row">
    ${button('exit-view','cross','关闭')}<h2 id="panel-title"></h2>
    ${button('point','pin','定点批注')}
    <button id="finalize" role="switch" aria-label="锁定定稿"></button>
    ${files?`<i class="divider"></i><a id="open-pdf" title="打开 PDF" aria-label="打开 PDF" target="_blank" rel="noopener">${file('PDF')}</a>
    <a id="get-svg" title="下载 SVG" aria-label="下载 SVG">${file('SVG')}</a>`:''}
  </div>
  <div id="viewport">
    <img id="photo" alt="" draggable="false"><div id="markers"></div>
    <div id="pin-form" class="glass" hidden>
      <textarea id="pin-text" rows="1" placeholder="给 AI 留批注…" aria-label="定点批注内容"></textarea>
      <div class="row">${button('remove-pin','trash','删除批注')}${button('cancel-pin','cross','取消')}
        <button class="save" aria-label="保存批注" title="保存批注">${icon('send')}</button></div>
    </div>
  </div>
  <div id="dock" class="glass row">
    <div class="row pager">${button('previous','prev','上一张')}<span id="position"></span>${button('following','next','下一张')}</div>
    <i class="divider"></i>
    <div class="row magnification">
      <input id="zoom" type="range" min="100" max="400" step="any" value="100" aria-label="缩放">
      <button id="percent" aria-label="恢复 100%" title="恢复 100%">100%</button>
    </div>
    <div id="annotation" class="row">${icon('note')}<input id="note" aria-label="整图批注" placeholder="给 AI 留批注…" autocomplete="off" enterkeyhint="done"></div>
  </div>`
}

export function lightbox({write,step,image,report,files=false}) {
  const dialog=$('#viewer')
  dialog.innerHTML=controls(files)
  const frame=$('#viewport'), photo=$('#photo'), markers=$('#markers')
  const slider=$('#zoom'), percent=$('#percent'), lock=$('#finalize'), note=$('#note')
  const pins=annotations(write), drafts=new Map()
  let name, revision, scale=1, x=0, y=0, drag, moved, gesture
  const clamp=(n,b)=>Math.max(-b,Math.min(n,b))

  function paint() {
    if(!photo.naturalWidth||!frame.clientWidth)return
    const width=frame.clientWidth, height=frame.clientHeight
    const fit=Math.min(width/photo.naturalWidth,height/photo.naturalHeight)
    const w=photo.naturalWidth*fit, h=photo.naturalHeight*fit
    x=clamp(x,w*(scale-1)/2)
    y=clamp(y,h*(scale-1)/2)
    photo.style.width=w+'px'
    photo.style.transform=`translate(${x}px,${y}px) scale(${scale})`
    const box=photo.getBoundingClientRect(), view=frame.getBoundingClientRect()
    Object.assign(markers.style,{left:(box.left-view.left)+'px',top:(box.top-view.top)+'px',
      width:box.width+'px',height:box.height+'px'})
    pins.place()
  }
  function zoom(value,event) {
    const next=Math.max(1,Math.min(4,value))
    const box=frame.getBoundingClientRect()
    const cx=event?event.clientX-box.left-box.width/2:0
    const cy=event?event.clientY-box.top-box.height/2:0
    x=cx+(x-cx)*next/scale
    y=cy+(y-cy)*next/scale
    scale=next
    slider.value=100*scale
    slider.style.setProperty('--fill',(scale-1)*100/3+'%')
    percent.textContent=Math.round(100*scale)+'%'
    frame.classList.toggle('magnified',scale>1)
    paint()
  }
  slider.oninput=()=>zoom(Number(slider.value)/100)
  percent.onclick=()=>zoom(1)
  frame.addEventListener('wheel',e=>{
    if(!e.deltaY||(!e.ctrlKey&&e.target.closest('textarea')))return
    e.preventDefault()
    if(gesture)return
    const unit=[1,16,frame.clientHeight][e.deltaMode]
    zoom(scale*Math.exp(-e.deltaY*unit*(e.ctrlKey ? .01 : .0025)),e)
  },{passive:false})
  frame.addEventListener('gesturestart',e=>{e.preventDefault();gesture=scale})
  frame.addEventListener('gesturechange',e=>{e.preventDefault();zoom(gesture*e.scale,e)})
  frame.addEventListener('gestureend',e=>{e.preventDefault();gesture=null})
  photo.onpointerdown=e=>{
    moved=false
    if(e.button||!e.isPrimary||frame.classList.contains('pointing')||scale===1)return
    photo.setPointerCapture(e.pointerId)
    drag={x,y,left:e.clientX,top:e.clientY}
  }
  photo.onpointermove=e=>{
    if(!drag||!photo.hasPointerCapture(e.pointerId))return
    const dx=e.clientX-drag.left, dy=e.clientY-drag.top
    if(!moved&&Math.hypot(dx,dy)<3)return
    moved=true
    x=drag.x+dx
    y=drag.y+dy
    paint()
  }
  photo.onlostpointercapture=()=>{drag=null}
  photo.onclick=e=>{if(!moved)pins.anchor(e)}
  frame.onclick=e=>{if(e.target===frame)pins.dismiss()}
  photo.onload=paint
  photo.onerror=()=>report('无法加载分图')
  new ResizeObserver(paint).observe(frame)
  $('#exit-view').onclick=()=>dialog.close()
  $('#previous').onclick=()=>step(-1)
  $('#following').onclick=()=>step(1)
  lock.onclick=()=>write({[lock.getAttribute('aria-checked')==='true'?'unlock':'lock']:name})
  note.oninput=()=>drafts.set(name,note.value)
  note.onkeydown=e=>{
    if(e.key!=='Enter'||e.isComposing||e.keyCode===229)return
    e.preventDefault()
    const target=name, draft=note.value
    write({selected_panel:target,note:draft.trim()},()=>{
      if(drafts.get(target)===draft)drafts.delete(target)
      if(target===name&&note.value===draft)note.blur()
    })
  }
  dialog.oncancel=e=>{if(pins.dismiss())e.preventDefault()}
  dialog.addEventListener('close',()=>{
    if(dialog.open)return
    pins.dismiss()
    revision=null
    gesture=null
  })
  dialog.onkeydown=e=>{
    if(e.isComposing||e.keyCode===229||e.metaKey||e.ctrlKey||e.altKey)return
    if(e.key==='Escape'&&pins.dismiss()){e.preventDefault();return}
    if(e.target.matches('textarea,input'))return
    const key=e.key.toLowerCase()
    if(key==='l'&&!e.repeat)lock.click()
    if(key==='n'){e.preventDefault();note.focus()}
    if(key==='arrowleft'||key==='arrowright'){
      e.preventDefault()
      step(key==='arrowright'?1:-1)
    }
  }
  async function load(id) {
    try{
      const src=await image(name,false)
      if(id!==revision)return
      photo.src=src
      const full=new Image()
      full.src=await image(name,true)
      await full.decode()
      if(id===revision)photo.src=full.src
    }catch(err){if(id===revision)report('无法加载高清预览 · '+err.message)}
  }
  return function show(state,panel,slides) {
    name=panel
    const index=slides.indexOf(name), locked=state.locked_panels.includes(name)
    if(!dialog.open)dialog.showModal()
    $('#position').textContent=`${index+1}/${slides.length}`
    $('#previous').disabled=index===0
    $('#following').disabled=index===slides.length-1
    $('#panel-title').textContent=name
    lock.setAttribute('aria-checked',locked)
    lock.title=locked?'解除定稿':'锁定定稿'
    lock.innerHTML=icon(locked?'lock':'unlock')
    if(files){
      $('#open-pdf').href='/api/pdf/'+url(name)+'.pdf'
      $('#get-svg').href='/api/svg/'+url(name)+'.svg'
      $('#get-svg').download=name+'.svg'
    }
    const id=JSON.stringify([state.generation,name])
    if(id!==revision) {
      revision=id
      drag=null
      pins.dismiss()
      photo.removeAttribute('src')
      photo.alt=name
      zoom(1)
      load(id)
    }
    const value=drafts.get(name)??state.context.panel_notes[name]??''
    if(note.value!==value)note.value=value
    pins.sync(name,state.context.panel_pins[name]??[])
  }
}
