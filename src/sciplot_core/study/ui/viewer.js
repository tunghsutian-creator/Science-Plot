import { t, bindLabels } from './i18n.js'
import { canvasView } from './vector.js'
import { $, icon, url } from './common.js'
import { annotations } from './pins.js'

function controls(files) {
  const button=(id,key,label)=>`<button type="button" id="${id}" title="${label}" aria-label="${label}">${icon(key)}</button>`
  return `<div class="viewer-bar glass row">
    ${button('exit-view','cross','关闭')}<h2 id="panel-title"></h2>
    ${button('point','pin','定点批注 (P)')}
    <button id="finalize" role="switch" aria-label="锁定定稿"></button>
    ${files?`<i class="divider"></i><a id="open-pdf" title="打开 PDF" aria-label="打开 PDF" target="_blank" rel="noopener">PDF</a>
    <a id="get-svg" title="下载 SVG" aria-label="下载 SVG">SVG</a>`:''}
  </div>
  <div id="viewport">
    <div id="photo"></div><div id="markers"></div>
    <div id="pin-form" class="glass" hidden>
      <span id="pin-target" hidden></span>
      <textarea id="pin-text" rows="1" placeholder="给 AI 留批注…" aria-label="定点批注内容"></textarea>
      <div class="row">${button('remove-pin','trash','删除批注')}${button('cancel-pin','cross','取消')}
        <button class="save" aria-label="保存批注" title="保存批注">${icon('send')}</button></div>
    </div>
  </div>
  <div id="note-conflict" role="alert" hidden>
    <span></span><div class="row"><button id="keep-note">${t('采用对方批注')}</button><button id="replace-note">${t('保存我的修改')}</button></div>
  </div>
  <div id="dock" class="glass row">
    <div class="row pager">${button('previous','prev','上一张')}<span id="position"></span>${button('following','next','下一张')}</div>
    <i class="divider"></i>
    <div class="row magnification">
      <input id="zoom" type="range" min="100" max="400" step="any" value="100" aria-label="缩放">
      <button id="percent" aria-label="恢复 100%" title="恢复 100%">100%</button>
    </div>
    <div id="annotation" class="row">${icon('note')}<input id="note" aria-label="整图批注" placeholder="给 AI 留批注…" autocomplete="off" enterkeyhint="done">${button('clear-note','cross','清除整图批注')}</div>
  </div>`
}

export function lightbox({write,step,image,report,files=false}) {
  const dialog=$('#viewer')
  dialog.innerHTML=controls(files)
  bindLabels(dialog)
  const lock=$('#finalize'), note=$('#note'), clear=$('#clear-note')
  let generation
  const save=(data,done)=>write({...data,base_generation:generation},done)
  const pins=annotations(save), canvas=canvasView(step,pins), drafts=new Map()
  let name, revision, feedback, draftKey, savedNote
  $('#exit-view').onclick=()=>dialog.close()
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
    const draft=drafts.get(draftKey)??{base:savedNote}
    draft.text=note.value
    drafts.set(draftKey,draft)
    clear.hidden=!note.value
    compareNote()
  }
  function saveNote() {
    if(!drafts.has(draftKey)||!conflict.hidden)return
    const key=draftKey, draft=drafts.get(key), text=draft.text
    // Freeze the edit now, but read its acknowledged predecessor when the queue sends it.
    write({selected_panel:name,base_generation:generation,note:text.trim(),get base_note(){return draft.base}},()=>{
      draft.base=text.trim()
      if(drafts.get(key)!==draft||draft.text!==text)return
      drafts.delete(key)
      if(key!==draftKey)return
      savedNote=draft.base
      compareNote()
      $('#annotation > svg').outerHTML=icon('tick')
      clearTimeout(feedback)
      feedback=setTimeout(()=>{$('#annotation > svg').outerHTML=icon('note')},1100)
    })
  }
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
  dialog.oncancel=e=>{if(pins.dismiss())e.preventDefault()}
  dialog.addEventListener('close',()=>{
    if(dialog.open)return
    canvas.clear(true)
    revision=null
  })
  document.addEventListener('keydown',e=>{
    if(!dialog.open||e.isComposing||e.keyCode===229||e.metaKey||e.ctrlKey||e.altKey)return
    if(e.key==='Escape'&&pins.dismiss()){e.preventDefault();return}
    if(e.target.matches('textarea,#note'))return
    const key=e.key.toLowerCase()
    if(key==='p'&&!e.repeat){
      $('#point').focus({preventScroll:true})
      $('#point').click()
    }
    if(key==='l'&&!e.repeat)lock.click()
    if(e.target.id==='zoom')return
    if(key==='n'){e.preventDefault();note.focus()}
    if(key==='arrowleft'||key==='arrowright'){
      e.preventDefault()
      step(key==='arrowright'?1:-1)
    }
  })
  async function load(id) {
    try{
      const raw=await image(name)
      if(id===revision&&dialog.open)canvas.show(raw,name,id.pin)
    }catch(err){if(id===revision)report(t('无法加载矢量图')+' · '+err.message)}
  }
  function show(state,panel,slides,destination) {
    const key=JSON.stringify([state.project_file,panel,state.generation])
    if(key!==draftKey){note.blur();pins.dismiss()}
    name=panel
    generation=state.generation
    draftKey=key
    const index=slides.indexOf(name), locked=state.locked_panels.includes(name)
    if(!dialog.open){
      revision=null
      dialog.showModal()
    }
    $('#position').textContent=`${index+1}/${slides.length}`
    $('#previous').disabled=index===0
    $('#following').disabled=index===slides.length-1
    $('#panel-title').textContent=name
    lock.setAttribute('aria-checked',locked)
    lock.title=locked?t('解除定稿'):t('锁定定稿')
    lock.innerHTML=icon(locked?'lock':'unlock')
    if(files){
      const query='?epoch='+state.study_epoch+'&v='+state.generation
      $('#open-pdf').href='/api/pdf/'+url(name)+'.pdf'+query
      $('#get-svg').href='/api/svg/'+url(name)+'.svg'+query
      $('#get-svg').download=name+'.svg'
    }
    if(key!==revision?.key) {
      // A second visit to the same panel must not reuse an earlier request.
      revision={key,pin:destination?.pin}
      canvas.clear()
      clearTimeout(feedback)
      $('#annotation > svg').outerHTML=icon('note')
      load(revision)
    }
    savedNote=state.context.panel_notes[name]??''
    const value=drafts.get(draftKey)?.text??savedNote
    if(note.value!==value)note.value=value
    clear.hidden=!value
    compareNote()
    pins.sync(name,state.context.panel_pins[name]??[])
    if(destination?.comment&&!destination.pin)note.focus({preventScroll:true})
  }
  return {show,
    pending(state){
      return state.grid.flatMap(g=>g.panels).filter(p=>drafts.has(JSON.stringify([state.project_file,p.name,state.generation]))).map(p=>p.name)
    },
    detach(){
      draftKey=null
      if(dialog.open)dialog.close()
      pins.dismiss()
      canvas.clear(true)
      revision=null
    }
  }
}
