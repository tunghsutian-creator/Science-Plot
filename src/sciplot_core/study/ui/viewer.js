import { t, bindLabels } from './i18n.js'
import { linkMenu } from './print.js'
import { dataProbe } from './probe.js'
import { canvasView } from './vector.js'
import { $, icon, url, blink, reviewNames } from './common.js'
import { annotations, locatePin } from './pins.js'

function controls(files) {
  const button=(id,key,label)=>`<button type="button" id="${id}" title="${label}" aria-label="${label}">${icon(key)}</button>`
  return `<div class="viewer-bar glass row">
    ${button('exit-view','cross','关闭')}<h2 id="panel-title"></h2>
    <div class="row viewer-modes" role="group" aria-label="查看、量尺或批注">
    ${button('view-mode','view','查看')}
    <button id="caliper" aria-pressed="false" title="量尺 (Shift)" aria-label="量尺 (Shift)">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round"><path d="m2 16 14-14 6 6-14 14zM6 12l3 3m1-7 2 2m2-6 3 3"/></svg>
    </button>
    ${button('point','pin','批注 (P) · 点击 Pin，拖动 ≥5 px 框选，Shift 临时量距')}</div>
    <button id="finalize" role="switch" aria-label="锁定定稿"></button>
    ${files?`<i class="divider"></i><a id="open-pdf" title="打开 PDF" aria-label="打开 PDF" target="_blank" rel="noopener">PDF</a>
    <a id="get-svg" title="下载 SVG" aria-label="下载 SVG">SVG</a>${linkMenu("")}`:''}
  </div>
  <div id="viewport">
    <div id="photo"></div><div id="mm-guides" hidden></div><div id="markers"></div>
    <div id="probe" hidden><svg width="100%" height="100%"><line id="probe-line"/><circle id="probe-ring" r="7"/></svg></div>
    <div id="probe-card" hidden><div><span id="probe-source"></span><strong id="probe-value"></strong></div>
      <button id="copy-point" type="button" title="复制测点和地址 (C)"></button>
    </div>
    <span id="image-loading" role="status" hidden><span data-label>正在加载图像…</span></span>
    <div id="revision-result" class="glass" role="status" hidden><span></span><textarea readonly hidden rows="4"></textarea></div>
    <div id="pin-form" class="glass" hidden>
      <span id="pin-target" hidden></span>
      <textarea id="pin-text" rows="1" placeholder="给 AI 留批注…" aria-label="定点批注内容"></textarea>
      <div class="row">${button('remove-pin','trash','删除批注')}${button('cancel-pin','cross','取消')}
        <button class="save" aria-label="保存批注" title="保存批注">${icon('send')}</button></div>
    </div>
  </div>
  <aside id="evidence" class="glass" aria-live="polite" hidden></aside>
  <div id="note-conflict" role="alert" hidden>
    <span></span><div class="row"><button id="keep-note">${t('采用对方批注')}</button><button id="replace-note">${t('保存我的修改')}</button></div>
  </div>
  <div id="dock" class="glass row">
    <div class="row pager">${button('previous','prev','上一张')}<span id="position"></span>${button('following','next','下一张')}</div>
    <i class="divider"></i>
    <div class="row magnification">
      <input id="zoom" type="range" min="100" max="400" step="any" value="100" aria-label="缩放">
      <button id="percent" aria-label="恢复 100%" title="恢复 100%">100%</button>
      <button id="print-size" aria-pressed="false"><span data-label>1:1 印刷</span></button>
    </div>
    <div class="row note-actions"><div id="annotation" class="row">${icon('note')}<input id="note" aria-label="整图批注" placeholder="给 AI 留批注…" autocomplete="off" enterkeyhint="done">${button('clear-note','cross','清除整图批注')}</div>
      <button id="save-revisions" class="save"><span data-label>保存并复制返修指令</span></button></div>
  </div>`
}

// Only a resting pointer on the canvas can dim the controls. Never hide a
// keyboard editor, interrupt composition, or dim while a pointer is held.
function viewerIdle(dialog,reduced) {
  const held=new Set()
  let timer, canvas=false, composing=false, gesture=false
  function busy(){
    return !dialog.open||reduced.matches||!canvas||held.size||composing||gesture||
      document.activeElement?.matches('input,textarea,select,[contenteditable]')
  }
  function wake(){
    clearTimeout(timer)
    dialog.classList.remove('dimmed')
    if(!busy())timer=setTimeout(()=>{if(!busy())dialog.classList.add('dimmed')},2000)
  }
  function reset(){
    held.clear()
    canvas=composing=gesture=false
    wake()
  }
  function pointer(e){
    canvas=!!e.target.closest('#viewport')&&!e.target.closest('#pin-form,.marker')
    if(e.type==='pointerdown')held.add(e.pointerId)
    if(e.type==='pointerup'||e.type==='pointercancel')held.delete(e.pointerId)
    wake()
  }
  for(const type of ['pointermove','pointerover','pointerdown','pointerup','pointercancel','wheel'])
    dialog.addEventListener(type,pointer,{capture:true,passive:true})
  dialog.addEventListener('pointerleave',()=>{canvas=false;wake()})
  for(const type of ['focusin','focusout','input','keydown'])dialog.addEventListener(type,wake,true)
  dialog.addEventListener('compositionstart',()=>{composing=true;wake()})
  dialog.addEventListener('compositionend',()=>{composing=false;wake()})
  dialog.addEventListener('gesturestart',()=>{gesture=true;wake()},true)
  dialog.addEventListener('gestureend',()=>{gesture=false;wake()},true)
  window.addEventListener('blur',reset)
  reduced.addEventListener('change',wake)
  return reset
}

// Measure the ink's image rectangle inside the padded, letterboxed thumbnail.
// A covered or partially scrolled-out origin cannot travel above the sticky bar.
function thumbnailBox(img){
  if(!img?.isConnected||!img.complete||!img.naturalWidth)return
  const r=img.getBoundingClientRect(), bar=$('header')?.getBoundingClientRect()
  if(r.left<0||r.top<0||r.right>innerWidth||r.bottom>innerHeight||
     (bar&&r.top<bar.bottom&&r.bottom>bar.top&&r.right>bar.left&&r.left<bar.right))return
  const padding=parseFloat(getComputedStyle(img).paddingLeft)
  const scale=Math.min((r.width-2*padding)/img.naturalWidth,(r.height-2*padding)/img.naturalHeight)
  if(!(scale>0))return
  const width=img.naturalWidth*scale, height=img.naturalHeight*scale
  return {left:r.left+(r.width-width)/2,top:r.top+(r.height-height)/2,width,height}
}

// The only named node is the current drawing's decoded bitmap. Its size stays
// constant. Both directions animate a translation and a uniform scale.
function viewerMotion(dialog,closed,canReturn) {
  const reduced=matchMedia('(prefers-reduced-motion: reduce)')
  const resetIdle=viewerIdle(dialog,reduced)
  const root=document.documentElement, photo=$('#photo')
  let visit, flight, fade
  function finish(restore=true){
    if(!visit)return
    const before=visit
    visit=null
    fade?.cancel()
    fade=null
    dialog.classList.remove('leaving')
    if(dialog.open)dialog.close()
    resetIdle()
    closed(restore)
    if(restore){
      const target=document.activeElement
      let y=before.y
      if(before.anchor && target?.matches('[data-panel],[data-comment]')){
        const anchored=scrollY+target.getBoundingClientRect().top-before.top
        if(innerWidth!==before.width||Math.abs(anchored-before.y)>2.1)y=anchored
      }
      window.scrollTo({left:before.x,top:y,behavior:'instant'})
    }
  }
  function clear(task){
    if(flight!==task)return
    flight=null
    const {bitmap,exit,origin}=task
    bitmap.removeAttribute('style')
    bitmap.classList.remove('travelling')
    origin.classList.remove('returning')
    dialog.classList.remove('capturing')
    delete root.dataset.flight
    root.removeAttribute('data-live-figure')
    if(exit)bitmap.remove()
    else if(visit===task.owner)photo.replaceChildren(bitmap)
    task.resolve()
  }
  function interrupt(){
    const task=flight
    if(!task)return
    clear(task)
    task.animation?.skipTransition()
    if(task.exit&&!task.applied)finish()
  }
  function transfer(exit,box,from){
    const {source:origin,bitmap}=visit
    const full=photo.getBoundingClientRect()
    // Use the transition group's centre origin so its sampled matrix can
    // start a reversal without adding a second translation.
    const pose=r=>'translate('+(r.left+(r.width-full.width)/2)+'px,'+
      (r.top+(r.height-full.height)/2)+'px) scale('+r.width/full.width+')'
    const task=flight={owner:visit,bitmap,origin,exit,applied:false}
    const settled=new Promise(resolve=>{task.resolve=resolve})
    const live=!exit&&blink
    root.dataset.flight=exit?'out':'in'
    root.toggleAttribute('data-live-figure',live)
    if(!exit)dialog.classList.add('capturing')
    bitmap.classList.add('travelling')
    Object.assign(bitmap.style,{width:full.width+'px',height:full.height+'px',
      transform:from||pose(exit?full:box),viewTransitionName:'sciplot-figure'})
    dialog.append(bitmap)
    function update(){
      // skipTransition does not cancel the browser's queued update callback.
      if(flight!==task)return
      task.applied=true
      dialog.classList.remove('capturing')
      if(exit){
        finish()
        origin.classList.add('returning')
        box=thumbnailBox(origin)
        if(!box||document.activeElement!==origin.closest('.tile'))return interrupt()
        document.body.append(bitmap)
      }
      bitmap.style.transform=pose(exit?box:full)
      if(!live)bitmap.style.opacity='0'
    }
    function done(){
      if(flight!==task)return
      if(!task.applied&&exit)finish()
      clear(task)
    }
    try{
      const animation=task.animation=document.startViewTransition(update)
      animation.ready.catch(done)
      animation.updateCallbackDone.catch(done)
      animation.finished.then(done,done)
    }catch{done()}
    return settled
  }
  function currentPose(){
    if(!flight?.applied)return
    const transform=getComputedStyle(root,'::view-transition-group(sciplot-figure)').transform
    return transform&&transform!=='none'?transform:undefined
  }
  function open(source){
    const from=flight?.exit&&flight.origin===source?currentPose():undefined
    interrupt()
    const anchor=source?.closest('.tile')
    visit={source,anchor,from,x:scrollX,y:scrollY,width:innerWidth,top:anchor?.getBoundingClientRect().top}
    resetIdle()
    dialog.showModal()
  }
  function enter(bitmap){
    const box=thumbnailBox(visit.source)
    if(!visit.source||document.hidden||reduced.matches)return
    if(bitmap&&box&&document.startViewTransition&&photo.offsetWidth){
      visit.bitmap=bitmap
      return transfer(false,box,visit.from)
    }
    fade=dialog.animate([{opacity:0},{opacity:1}],{duration:180,easing:'ease-out'})
  }
  function changed(){
    if(!visit||visit.closing)return
    visit.changed=true
    visit.bitmap=null
    interrupt()
  }
  function leave(){
    if(!visit||visit.closing)return
    visit.closing=true
    const entering=flight
    const from=currentPose()
    const opacity=getComputedStyle(dialog).opacity
    interrupt()
    fade?.cancel()
    if(document.hidden||reduced.matches||entering&&!from)return finish()
    const {source,bitmap,changed}=visit
    const box=bitmap&&canReturn()&&thumbnailBox(source)
    if(box&&photo.offsetWidth&&document.startViewTransition)return transfer(true,box,from)
    if(!changed&&!source)return finish()
    dialog.classList.add('leaving')
    const out=fade=dialog.animate([{opacity},{opacity:0}],{duration:180,fill:'forwards',easing:'ease-out'})
    const end=()=>{if(fade===out)finish()}
    out.finished.then(end,end)
  }
  function cancel(){
    interrupt()
    if(visit?.closing)finish()
    else fade?.cancel()
  }
  function detach(){
    if(flight)flight.applied=true
    interrupt()
    finish(false)
  }
  // Assistive activation can dispatch click without any preceding key/pointer event.
  dialog.addEventListener('click',e=>{
    if(visit?.closing){e.preventDefault();e.stopImmediatePropagation()}
  },true)
  for(const type of ['pointerdown','keydown','wheel','gesturestart']){
    document.addEventListener(type,e=>{
      if(flight?.exit&&flight.applied&&!(type==='pointerdown'&&e.target===flight.origin))interrupt()
      if(visit?.closing){
        if(type!=='wheel')e.preventDefault()
        e.stopImmediatePropagation()
      }
    },{capture:true,passive:type==='wheel'})
  }
  window.addEventListener('resize',cancel)
  document.addEventListener('visibilitychange',cancel)
  reduced.addEventListener('change',cancel)
  dialog.addEventListener('close',()=>{
    if(!dialog.open&&visit){interrupt();finish()}
  })
  function beforeRedraw(){
    if(flight?.exit&&flight.applied)interrupt()
  }
  return {open,enter,changed,leave,detach,beforeRedraw,closing:()=>!!visit?.closing}
}

// Only evidence for the currently visible SVG may populate this card.
function evidencePanel(provenance,jump,report){
  const card=$('#evidence'), photo=$('#photo')
  let ticket=0, panel, start
  function close(){
    ticket++
    const visible=!card.hidden
    card.hidden=true
    card.replaceChildren()
    return visible
  }
  function add(parent,tag,value){
    const node=document.createElement(tag)
    node.textContent=value
    parent.append(node)
    return node
  }
  function display(item){
    const body=add(card,'section','')
    const s=item.summary, kind=item.error_definition
    const range=kind==='min_max', values=item.specimens.map(r=>r.value)
    const error=range?' (min – max)':kind?' ± '+kind:''
    const limits=range?' ('+Math.min(...values)+' – '+Math.max(...values)+')':kind?' ± '+s[kind.toLowerCase()]:''
    add(body,'strong',[s.sample_id,item.condition].filter(Boolean).join(' · ')+' · Mean'+error+', n = '+s.n)
    if(s.median!=null){
      add(body,'p','SD '+s.sd+' · SEM '+s.sem)
      add(body,'p',['Low','Q1','Median','Q3','High'].map((label,i)=>label+' '+[s.whisker_low,s.q1,s.median,s.q3,s.whisker_high][i]).join(' · '))
    }
    if(item.observation_ids)add(body,'p',t('组内观测序号'))
    add(body,'p',s.mean+limits+' '+item.unit)
    const table=add(body,'table','')
    for(const r of item.specimens){
      const row=add(table,'tr','')
      add(row,'th',r.specimen_id)
      add(row,'td',r.value)
      const w=r.window
      add(row,'td',w?w.x_min+' – '+w.x_max+' '+w.x_unit:'')
    }
    if(item.excluded.length){
      add(body,'b',t('剔除记录'))
      for(const r of item.excluded)add(body,'p',r.specimen_id+' · '+r.reason)
    }
    add(body,'b',item.method.title)
    if(item.method.formula)add(body,'p',item.method.formula)
    for(const [k,v] of Object.entries(item.method.parameters||{}))
      add(body,'p',k+' = '+JSON.stringify(v))
    const status=add(body,'p',item.verified?'✓ '+t('哈希已核验'):t('证据已过期')+' · '+item.stale.join(', '))
    status.className=item.verified?'verified':'stale'
    const details=add(body,'details','')
    add(details,'summary',t('核验详情')+' · SHA-256')
    for(const [key,value] of [[item.script_id,item.script_sha256],...item.raw_inputs.map(r=>[r.path,r.sha256]),
      ['derivation.json',item.manifest_sha256],['Output',item.output_sha256]]){
      if(!value)continue
      add(details,'b',key)
      add(details,'code',value)
    }
    for(const name of item.trace_panels){
      add(body,'button',t('查看原始曲线')+' · '+name).onclick=()=>{close();jump(name)}
    }
  }
  photo.addEventListener('pointerdown',e=>{start=[e.clientX,e.clientY,e.target]})
  photo.addEventListener('click',async e=>{
    close()
    if(!panel?.has_derivation||$('#viewport').dataset.tool!=='view')return
    if(start&&Math.hypot(e.clientX-start[0],e.clientY-start[1])>5)return
    const el=start?.[2]||e.target, r=photo.getBoundingClientRect()
    const hit=locatePin(photo.querySelector('svg'),el,(e.clientX-r.left)/r.width,
      (e.clientY-r.top)/r.height,panel.width_mm,panel.height_mm)
    const target=hit.target,id=ticket
    if(!/^(layer|decoration):/.test(target))return
    try{
      let {cards}=await provenance({panel:panel.name,target,base_generation:panel.generation,proposal_id:panel.proposal_id})
      if(id!==ticket||!cards.length)return
      if(hit.data_at&&target.startsWith('layer:')&&cards.length>1){
        const distance=c=>Math.abs(c.x-hit.data_at.x)
        cards=[cards.sort((a,b)=>distance(a)-distance(b))[0]]
      }
      const head=add(card,'div','')
      head.className='row'
      add(head,'h3',t('计算与试样溯源'))
      const exit=add(head,'button','×')
      exit.setAttribute('aria-label',t('关闭'))
      exit.onclick=close
      cards.forEach(display)
      card.hidden=false
      card.scrollTop=0
      exit.focus({preventScroll:true})
    }catch(err){if(id===ticket)report(err.message)}
  })
  return {close,sync(data,generation){
    if(data.name!==panel?.name||generation!==panel?.generation)close()
    panel={...data,generation}
  }}
}

// Project only reviewed candidate panels into the existing lightbox. Never expose
// an accepted file link, lock, marker or note for a different drawing of that name.
export function reviewView(state,id){
  if(!id)return state
  const review=state.reviews.find(r=>r.proposal_id===id)
  if(!review)return
  const panels=reviewNames(review,state).filter(name=>review.panels[name].after_size).map(name=>{
    const info=review.panels[name]
    const [width_mm,height_mm]=info.after_size.split('x').map(Number)
    return {name,width_mm,height_mm,has_derivation:info.has_derivation??true,proposal_id:id}
  })
  return {...state,proposal_id:id,generation:review.generation,grid:[{panels}],
    context:state.context.proposal_annotations?.[id]||{panel_notes:{},panel_pins:{}}}
}

// A successful context reply contains the committed edit for this exact drawing.
export function confirmAnnotation(data,result){
  const {proposal_id,selected_panel:name,add_pin,update_pin}=data
  const ctx=proposal_id?result.context?.proposal_annotations?.[proposal_id]:result.context
  const pins=ctx?.panel_pins?.[name]||[]
  if(result.ok===false || !result.context || 'note' in data&&(ctx?.panel_notes?.[name]??'')!==data.note ||
     add_pin&&!pins.some(p=>p.id&&p.text===add_pin.text&&p.x===add_pin.x&&p.y===add_pin.y) ||
     update_pin&&!pins.some(p=>p.id===update_pin.id&&p.text===update_pin.text)){
    throw Error(result.message||t('请先重试保存批注'))
  }
}

export function lightbox({points,provenance,jump,write,copyPrompt,step,image,report,closed,preview,canReturn=()=>true,files=false}) {
  const dialog=$('#viewer')
  dialog.innerHTML=controls(files)
  bindLabels(dialog)
  const lock=$('#finalize'), note=$('#note'), clear=$('#clear-note'), loading=$('#image-loading')
  let generation, proposal_id
  const save=(data,done)=>{
    motion.changed()
    return write({...data,base_generation:generation,proposal_id},done)
  }
  let name, revision, feedback, draftKey, savedNote
  const probe=dataProbe(points)
  const evidence=evidencePanel(provenance,jump,report)
  const motion=viewerMotion(dialog,restore=>{
    evidence.close()
    probe.reset()
    canvas.clear(true)
    revision=null
    if(restore)closed()
  },canReturn)
  const frame=$('#viewport'), tools={view:$('#view-mode'),measure:$('#caliper'),pin:$('#point')}
  const pins=annotations(save,()=>setTool('view')), canvas=canvasView(step,pins,motion.changed,probe), drafts=new Map()
  function setTool(tool){
    probe.cancel()
    evidence.close()
    pins.dismiss()
    frame.dataset.tool=tool
    for(const [key,button] of Object.entries(tools))button.setAttribute('aria-pressed',key===tool)
  }
  for(const [key,button] of Object.entries(tools)){
    button.onclick=()=>setTool(frame.dataset.tool===key?'view':key)
  }
  function escape(){
    if(probe.cancel()&&frame.dataset.tool!=='measure')return true
    if(evidence.close()||pins.dismiss())return true
    if(frame.dataset.tool==='view')return false
    setTool('view')
    return true
  }
  $('#exit-view').onclick=motion.leave
  $('#previous').onclick=()=>step(-1)
  $('#following').onclick=()=>step(1)
  lock.onclick=()=>save({[lock.getAttribute('aria-checked')==='true'?'unlock':'lock']:name})
  const conflict=$('#note-conflict')
  function compareNote(){
    const draft=drafts.get(draftKey)
    conflict.hidden=!draft || draft.base===savedNote || draft.text.trim()===savedNote
    if(!conflict.hidden)conflict.querySelector('span').textContent=savedNote?
      t('对方已修改批注')+' · '+savedNote:t('对方已清除批注')
  }
  $('#keep-note').onclick=()=>{
    drafts.delete(draftKey)
    note.value=savedNote
    clear.hidden=!savedNote
    compareNote()
    note.focus()
  }
  $('#replace-note').onclick=()=>{
    drafts.get(draftKey).base=savedNote
    compareNote()
    saveNote()
  }
  function changed() {
    motion.changed()
    const draft=drafts.get(draftKey)??{base:savedNote}
    draft.text=note.value
    drafts.set(draftKey,draft)
    clear.hidden=!note.value
    compareNote()
  }
  function saveNote() {
    if(!conflict.hidden)return false
    if(!drafts.has(draftKey))return true
    const key=draftKey, draft=drafts.get(key), text=draft.text
    if(draft.sending===text)return draft.pending
    draft.sending=text
    // Freeze the edit now, but read its acknowledged predecessor when the queue sends it.
    draft.pending=write({selected_panel:name,base_generation:generation,proposal_id,note:text.trim(),get base_note(){return draft.base}},()=>{
      draft.base=text.trim()
      if(drafts.get(key)!==draft||draft.text!==text)return
      drafts.delete(key)
      if(key!==draftKey)return
      savedNote=draft.base
      compareNote()
      $('#annotation > svg').outerHTML=icon('tick')
      clearTimeout(feedback)
      feedback=setTimeout(()=>{$('#annotation > svg').outerHTML=icon('note')},1100)
    }).finally(()=>{if(draft.sending===text)delete draft.sending})
    return draft.pending
  }
  const send=$('#save-revisions'), result=$('#revision-result')
  send.onpointerdown=e=>e.preventDefault() // Do not also submit the note via blur.
  send.onclick=async()=>{
    const owner=revision
    send.disabled=true
    result.hidden=true
    try{
      if(!await saveNote()||owner!==revision)return
      if(!await pins.flush()||owner!==revision||drafts.has(draftKey))return
      await copyPrompt(result.querySelector('textarea'),message=>{
        if(owner!==revision)return
        result.querySelector('span').textContent=message
        result.hidden=false
      })
    }finally{send.disabled=false}
  }
  dialog.addEventListener('pointerdown',e=>{if(!result.contains(e.target))result.hidden=true})
  dialog.addEventListener('input',()=>result.hidden=true)
  note.oninput=changed
  note.onblur=saveNote
  note.onkeydown=e=>{
    if(e.key!=='Enter'||e.isComposing||e.keyCode===229)return
    e.preventDefault()
    note.blur()
  }
  clear.onpointerdown=e=>e.preventDefault()
  clear.onclick=()=>{
    note.value=''
    changed()
    if(document.activeElement===note)note.blur()
    else saveNote()
  }
  dialog.oncancel=e=>{
    e.preventDefault()
    if(!escape())motion.leave()
  }
  document.addEventListener('keydown',e=>{
    if(!dialog.open||e.isComposing||e.keyCode===229||e.metaKey||e.ctrlKey||e.altKey)return
    if(e.key==='Escape'&&escape()){e.preventDefault();return}
    if(e.target.matches('textarea,#note'))return
    const key=e.key.toLowerCase()
    if(key==='p'&&!e.repeat){
      $('#point').focus({preventScroll:true})
      $('#point').click()
    }
    if(key==='l'&&!e.repeat&&!lock.hidden)lock.click()
    if(e.target.id==='zoom')return
    if(key==='n'){e.preventDefault();note.focus()}
    if(key==='arrowleft'||key==='arrowright'){
      e.preventDefault()
      step(key==='arrowright'?1:-1)
    }
  })
  async function fetchPreview(id,panel){
    try{
      const img=new Image()
      img.src=await preview(panel,proposal_id)
      await img.decode()
      if(id===revision&&dialog.open&&!motion.closing()&&!$('#photo').firstChild&&canvas.preview(img))
        loading.hidden=true
    }catch{} // The vector request owns error reporting.
  }
  async function load(id,settled,state) {
    const failed=err=>{if(id===revision)report(t('无法加载矢量图')+' · '+err.message)}
    try{
      const raw=await image(name,proposal_id,generation)
      await settled
      if(id!==revision||!dialog.open||motion.closing()||raw==null)return
      if(raw.pdf){
        const panel=state.grid.flatMap(g=>g.panels).find(p=>p.name===name)
        canvas.pdf(raw.pdf,panel,id.pin,failed)
      }else{
        canvas.show(raw,name,id.pin)
        if(files&&!state.proposal_id)$('#get-svg').hidden=false
      }
    }catch(err){failed(err)}
    finally{if(id===revision)loading.hidden=true}
  }
  function show(state,panel,slides,destination) {
    if(motion.closing())return
    const key=JSON.stringify([state.project_file,panel,state.generation,state.proposal_id])
    if(key!==draftKey){note.blur();pins.dismiss()}
    name=panel
    generation=state.generation
    proposal_id=state.proposal_id
    draftKey=key
    const index=slides.indexOf(name), locked=state.locked_panels.includes(name)
    const opening=!dialog.open
    if(opening){
      revision=null
      motion.open(destination?.thumbnail)
    }else if(key!==revision?.key)motion.changed()
    $('#position').textContent=`${index+1}/${slides.length}`
    $('#previous').disabled=index===0
    $('#following').disabled=index===slides.length-1
    $('#panel-title').textContent=name
    lock.hidden=!!proposal_id
    lock.setAttribute('aria-checked',locked)
    lock.title=locked?t('解除定稿'):t('锁定定稿')
    lock.innerHTML=icon(locked?'lock':'unlock')
    if(files){
      for(const el of dialog.querySelectorAll('.viewer-bar .divider,#open-pdf,.link-menu'))el.hidden=!!proposal_id
      if(proposal_id)$('#get-svg').hidden=true
    }
    if(files&&!proposal_id){
      const links=dialog.querySelector('.link-menu')
      if(links.dataset.linkPanel!==name)links.open=false
      links.dataset.linkPanel=name
      if(key!==revision?.key)$('#get-svg').hidden=true
      const query='?epoch='+state.study_epoch+'&v='+state.generation
      $('#open-pdf').href='/api/pdf/'+url(name)+'.pdf'+query
      $('#get-svg').href='/api/svg/'+url(name)+'.svg'+query+'&viewer=1'
      $('#get-svg').download=name+'.svg'
    }
    if(key!==revision?.key) {
      // A second visit to the same panel must not reuse an earlier request.
      result.hidden=true
      setTool('view')
      revision={key,pin:destination?.pin}
      canvas.clear()
      probe.load(name,generation,proposal_id)
      clearTimeout(feedback)
      $('#annotation > svg').outerHTML=icon('note')
      // The gallery can still represent the previous generation during a refresh.
      const panelKey=CSS.escape(name)
      const thumb=destination?.thumbnail||!proposal_id&&document.querySelector(
        '.tile[data-panel="'+panelKey+'"] img,.composer .board img[data-art="'+panelKey+'"]')
      const current=thumb&&thumb.closest('[data-generation]')?.dataset.generation===String(generation)
      const bitmap=current&&canvas.preview(thumb)
      loading.hidden=!!bitmap
      if(!bitmap)fetchPreview(revision,name)
      const settled=opening?motion.enter(bitmap):null
      load(revision,settled,state)
    }
    savedNote=state.context.panel_notes[name]??''
    const value=drafts.get(draftKey)?.text??savedNote
    if(note.value!==value)note.value=value
    clear.hidden=!value
    compareNote()
    const dimensions=state.grid.flatMap(g=>g.panels).find(p=>p.name===name)
    canvas.physical(dimensions,state.single_mm,state.journal)
    evidence.sync(dimensions,generation)
    pins.sync(name,state.context.panel_pins[name]??[],[dimensions.width_mm,dimensions.height_mm])
    if(destination?.comment&&!destination.pin)note.focus({preventScroll:true})
  }
  return {show,beforeRedraw:motion.beforeRedraw,
    pending(state){
      return state.grid.flatMap(g=>g.panels).filter(p=>drafts.has(JSON.stringify([state.project_file,p.name,state.generation,state.proposal_id]))).map(p=>p.name)
    },
    detach(){
      motion.detach()
      draftKey=null
    }
  }
}
