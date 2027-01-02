import { t, reviewTitle, withRestore } from './i18n.js'
import { rulers } from './print.js'
import {board,samePlateSize,paintBoard} from './composer.js'
import { html, icon, sizes, url, printAdvice, reviewNames } from './common.js'
const splits = new Map()
document.addEventListener('input',({target}) => {
  if (target.dataset.split) {
    splits.set(target.dataset.split,target.value)
    target.parentElement.style.setProperty('--fraction',target.value/100)
    target.parentElement.style.setProperty('--split',target.value+'%')
  }
})

// A click on the exposed candidate should inspect it. Keep dragging and keyboard
// nudges on the existing wipe slider, including over the candidate.
export function inspectCandidates(root,open){
  let start
  root.addEventListener('pointerdown',e=>{
    const slider=e.target.closest('.wipe input[data-split]')
    if(!slider)return
    const rect=slider.parentElement.getBoundingClientRect()
    start={slider,x:e.clientX,y:e.clientY,value:slider.value,
      after:e.clientX>rect.left+rect.width*slider.value/100+4}
  })
  root.addEventListener('click',e=>{
    const from=start
    start=null
    let image=e.target.closest('[data-candidate]')
    if(from?.slider===e.target&&from.after&&Math.hypot(e.clientX-from.x,e.clientY-from.y)<5){
      image=e.target.parentElement.querySelector('[data-candidate]')
      if(image){
        e.target.value=from.value
        e.target.dispatchEvent(new Event('input',{bubbles:true}))
      }
    }
    if(image)open(image.dataset.candidate)
  })
  root.addEventListener('keydown',e=>{
    if(e.target.matches('[data-candidate]')&&['Enter',' '].includes(e.key)){
      e.preventDefault()
      if(!e.repeat)e.target.click()
    }
  })
}

const aligned = info => info.before_size && info.before_size === info.after_size
function differences(info) {
  const names = {'panel.theme':t('出版风格'),'panel.size':t('物理尺寸'), 'panel.reference_lines':t('参考线'), 'legend.visible':t('图例可见'),
    'legend.location':t('图例位置'),'legend.columns':t('图例列数'),'x.range':t('X 轴范围'),'y.range':t('Y 轴范围'),
    'x.ticks':t('X 轴刻度'),'y.ticks':t('Y 轴刻度'),'x.padding':t('X 轴留白'),'y.padding':t('Y 轴留白'),
    'legend.order':t('图例顺序'),'legend.labels':t('图例名称'),marker:t('标记'),marker_color:t('标记颜色'),fill_color:t('填充颜色'),
    line_width_pt:t('线宽 (pt)'),line_color:t('线条颜色'),marker_size_pt:t('标记半径 (pt)'),label:t('标签'),n:t('数据点数')}
  const format = v => {
    if (Array.isArray(v)) return v.map(format).join(' · ') || t('无')
    if (v && typeof v==='object') {
      const keys = {axis:t('方向'),value:t('位置'),line_style:t('线型'),line_color:t('颜色'),line_width_pt:t('线宽 (pt)')}
      const styles = {dashed:t('虚线'),solid:t('实线'),dotted:t('点线')}
      return Object.entries(v).map(([k,x]) =>
        `<span>${html(keys[k] ?? k)} ${format(k==='line_style' ? styles[x] ?? x : x)}</span>`).join(' ')
    }
    if (/^#[0-9a-f]{6}$/i.test(v)) return `<i class="color" style="background:${html(v)}"></i>${v}`
    if (v==='default')return t('默认')
    if (v==='enclosed')return t('经典全框')
    if (v==='minimal')return t('极简高对比')
    return html(v ?? t('默认'))
  }
  const report=info.invariance_report
  const changes=(report?.modified??info.changes).map(({field,target,property,before,after,delta_mm})=>{
    const key=property||field
    const source=key.startsWith('preference_origin.')
    const label=key.replace(/^preference_origin\./,'')
    const name=(names[label]||names[label.split('.').at(-1)]||label)+(source?' · '+t('来源'):'')
    if(source){
      const levels={paper:t('课题偏好'),personal:t('个人偏好'),panel:t('图层指定')}
      before=levels[before]??before
      after=levels[after]??after
    }
    const displacement=delta_mm?`<small>Δx ${delta_mm[0]} mm · Δy ${delta_mm[1]} mm</small>`:''
    return `<li><span>${html(name)} <small>${html(target||field)}</small></span>
      <div class="values"><del>${format(before)}</del>${icon('right')}<ins>${format(after)}</ins></div>${displacement}</li>`
  }).join('')
  if(report){
    const labels={main_view_data:t('主图数据一致'),untouched_axes_domains:t('其他坐标范围与刻度一致'),untouched_layers:t('其他图层一致'),untouched_views:t('其他视图位置一致'),plate_position:t('拼版位置一致')}
    const checks=Object.entries(report.preserved).map(([k,ok])=>
      `<li class="${ok?'confirmed':'warning'}">${ok?'✓':'△'} ${html(ok?labels[k]:t('需复核')+' · '+k)}</li>`).join('')
    const warnings=report.unexpected_drift.map(x=>`<li class="warning">${t('联动变化')} · ${html(x.target)}</li>`).join('')
    return `<div class="verification">
      <section class="card"><strong>${t('本次修改明细')}</strong><ul class="change">${changes}</ul></section>
      <section class="card"><strong>${t('未变项自动核验结果')}</strong><ul>${checks}${warnings}</ul>
        <label class="row"><input type="checkbox" class="highlight-toggle">${t('高亮改动区域')}</label>
      </section></div>`
  }
  return changes ? `<details class="card parameters" ${info.before_size ? 'open' : ''}>
    <summary>${t('参数变化')}</summary><ul class="change">${changes}</ul></details>` : ''
}
export function comparisonSwitch(mode,enabled) {
  return `<div class="segment row" role="group" aria-label="${t('对比方式')}">
    <button data-mode="both" aria-pressed="${mode==='both'}">${t('并排')}</button>
    <button data-mode="curtain" aria-pressed="${mode==='curtain'}" ${enabled?'':`disabled title="${t('仅适用于等尺寸对比')}"`}>${t('卷帘')}</button></div>`
}

// Keep the same two images, the split position and any review text when switching.
export function setComparison(root,mode) {
  for(const button of root.querySelectorAll('[data-mode]'))button.setAttribute('aria-pressed',button.dataset.mode===mode)
  for(const pair of root.querySelectorAll('.compare:not(:has(.empty))')){
    pair.classList.toggle('both',mode==='both')
    pair.classList.toggle('wipe',mode==='curtain')
  }
}
function pair(mode,key,name,views,geometry='') {
  const value=splits.get(key)??50
  return `<div class="compare ${mode==='both'?'both':'wipe'}" style="${geometry}--fraction:${value/100};--split:${value}%">
    ${views}<i><span class="wipe-handle">${icon('slide')}</span></i>
    <input type="range" min="0" max="100" step="0.1" value="${value}" data-split="${html(key)}" aria-label="${html(name)} ${t('卷帘分割位置')}">
  </div>`
}
function comparison(name, info, {key,title,mode,before,after,paper,left=t('当前版'),right=t('新方案'),selectable=false,blocked}) {
  const dimensions=side=>info[side+'_size']?.split('x').map(Number)
  const beforeMM=dimensions('before'), afterMM=dimensions('after')
  let geometry=''
  if(beforeMM&&afterMM){
    const [w1,h1]=beforeMM, [w2,h2]=afterMM
    geometry=`--pair:${w1}fr ${w2}fr;--sum-w:${w1+w2};--max-w:${Math.max(w1,w2)};--max-h:${Math.max(h1,h2)};`
  }
  const view=(side,caption,src)=>{
    const size=info[side+'_size']
    const label=size&&!aligned(info)?' · '+sizes(size)+' mm':''
    const unit=geometry?` style="--mm-width:${(side==='before'?beforeMM:afterMM)[0]}"`:''
    const [w,h]=dimensions(side)||[]
    const guides=size&&paper?rulers(w,h,paper.single_mm,paper.journal):''
    const report=info.invariance_report
    const overlay=report&&side==='after'?`<svg aria-hidden="true" class="highlights" viewBox="0 0 ${report.panel_mm.join(' ')}">${report.highlight_boxes_mm.map(([x,y,w,h])=>
      `<rect x="${x}" y="${y}" width="${w}" height="${h}" vector-effect="non-scaling-stroke"/>`).join('')}</svg>`:''
    const image=src?`src="${html(src)}"`:`data-art="${html(name)}" data-side="${side}"`
    const inspect=side==='after'&&paper&&src?` data-candidate="${html(name)}" role="button" tabindex="0"`:''
    return `<figure${unit}><figcaption>${caption}${label}</figcaption>
      ${size?`<div class="proof-image" style="--pw:${w};--ph:${h}"><img${inspect} draggable="false" alt="${html(name)} ${caption}" ${image}>${overlay}${guides}</div>`:`<div class="empty">${t('无此分图')}</div>`}</figure>`
  }
  const kind = info.change_kinds.includes('renamed') ? t('重命名分图') : !info.after_size ? t('将被移除') : !info.before_size ? t('新增分图') :
    info.change_kinds.includes('replaced') ? t('同名分图已替换') :
    info.change_kinds.includes('linked_scale_sync') ? t('标度或色阶同步') :
    info.change_kinds.includes('source') ? t('含数据更新') : ''
  const single=paper&&!beforeMM&&afterMM
  const views=single?`<div class="single-proof" style="--ratio:${afterMM[0]/afterMM[1]}">${view('after',right,after)}</div>`:
    pair(aligned(info)?mode:'both',key,name,view('before',left,before)+view('after',right,after),geometry)
  const heading=title.includes(name)?'':`<h3>${html(name)}</h3>`
  const faults=info.layout_issues||[]
  const checks=[]
  if(faults.some(code=>/collision|overlap/.test(code)))checks.push(t('请核对图文间距'))
  if(faults.some(code=>/outside|partial_|clip/.test(code)))checks.push(t('请核对图形边界'))
  const select=selectable?`<label class="panel-select"><input type="checkbox" data-accept-panel="${html(name)}" ${blocked?'disabled':''}>${t('本次采纳')}</label>`:''
  return `<section data-review-panel="${html(name)}">${kind||heading||select?`<div class="row changes-label">${heading}${kind?`<small class="tag">${kind}</small>`:''}${select}</div>`:''}
    ${checks.map(text=>`<span class="warning">${text}</span>`).join('')}
    ${paper?`<button class="print-switch" data-print-pair aria-pressed="false">${t('1:1 印刷')}</button>`:''}
    ${printAdvice([[name,info.soft_warnings,info.quality_notes]])}
    <div class="proof">${views}${differences(info)}</div></section>`
}

export { comparison, aligned }

function preferenceChange(pref) {
  if (!pref) return ''
  const flatten=store=>{
    const rows={...store.defaults}
    for(const group of ['domains','rules'])for(const [id,fields] of Object.entries(store[group])){
      for(const [key,value] of Object.entries(fields))rows[id+' · '+key]=value
    }
    return rows
  }
  const from=flatten(pref.before), to=flatten(pref.after)
  const rows=Array.from(new Set([...Object.keys(from),...Object.keys(to)]))
    .filter(k=>JSON.stringify(from[k])!==JSON.stringify(to[k])).map(k=>'<p><b>'+html(k)+'</b> · '+html(String(from[k]??t('默认')))+' → '+html(String(to[k]??t('默认')))+'</p>')
  const scope=pref.level==='personal'?t('个人偏好'):t('课题偏好')
  const apply=pref.apply_to.length?t('同时更新分图')+' · '+pref.apply_to.join(', '):t('已保存的分图保持不变')
  return '<section class="card preference-review"><h3>'+scope+'</h3>'+rows.join('')+'<p>'+html(apply)+'</p></section>'
}

export function reviewMessages(p){
  const status=p.stale?`<p class="danger">${t('工程已更新，请基于最新版本重新提交。')}</p>`:''
  const moves=Object.entries(p.renames||{})
  const renamed=moves.length?'<div class="card renames">'+moves.map(([a,b])=>'<p>'+html(a)+' → '+html(b)+'</p>').join('')+'</div>':''
  const messages=new Set(p.warnings.filter(w=>['prepared_changed','statistics_pending','returned_to_tray'].includes(w.code)).map(w=>w.code==='returned_to_tray'?w.panel+' '+t('尺寸已变，已移回待排托盘。'):w.message))
  const omitted=p.warnings.filter(w=>w.code==='recipe_annotations').map(w=>
    '<p class="warning">'+html(w.panel+' · '+w.views.join(', ')+' · '+t('请核对新数据并重新提供标注'))+'</p>').join('')
  const steps=p.steps?'<ol class="card">'+p.steps.map(s=>'<li>'+html(s.kind)+' · '+html(s.panels.join(', ') || s.group || '')+'</li>').join('')+'</ol>':''
  const proof=p.retarget?'<div class="card">'+html(p.retarget.target_journal)+' · '+p.retarget.verified_panels+' ✓ '+t('测量数据未变')+'</div>':''
  const rollback=p.kind==='rollback'?'<p>'+t('回退将恢复历史图件、图组和拼版，合并可恢复的批注。移除分图时一并归档其意见。标准表保持不变。')+'</p>':''
  const blocked=Object.entries(p.blocked_panels||{}).map(([n,message])=>
    `<p class="danger">${html(n)} · ${t('需复核')} · ${html(message)}</p>`).join('')
  const coupled=(p.coupled||[]).map(group=>
    `<p class="warning">${t('需一并选择')} · ${html(group.join(' / '))}</p>`).join('')
  return status+blocked+coupled+rollback+steps+proof+omitted+preferenceChange(p.preference)+renamed+[...messages].map(text=>`<p class="warning">${html(text)}</p>`).join('')
}
export function baseLabel(p){return p.stale?t('提案原版'):t('当前版')}

export function selectionReady(p,names) {
  if(p.stale||!names.length)return false
  const chosen=new Set(names)
  return !(p.coupled||[]).some(group=>group.some(n=>chosen.has(n))&&!group.every(n=>chosen.has(n)))
}

export function acceptLabel(p,count,total) {
  if(p.selectable)return t('采纳已选 ({selected}/{total})').replace('{selected}',count).replace('{total}',total)
  return total>1?t('采纳整组'):t('采纳')
}

export function groupChange(p){
  const groupList = grid => grid.map(g => `<p>${html(g.title)}${g.section?' · '+html(g.section):''}${g.id===g.title?"":" ("+html(g.id)+")"} · ${html(g.panels.join(' / ') || t('空'))}</p>`).join('')
  if(!p.before_grid)return ''
  const before=groupList(p.before_grid), after=groupList(p.grid)
  const numbers=Object.entries(p.group_review||{}).map(([name,title])=>html(name)+' → '+html(title)).join(' · ')
  const note=numbers?`<p class="warning">${t('请确认图组和工作表编号')} · ${numbers}</p>`:''
  return note+(before===after?'':`<section class="columns"><div class="card"><h3>${p.stale?t('原图组'):t('当前图组')}</h3>${before}</div>
      <div class="card"><h3>${t('新图组')}</h3>${after}</div></section>`)
}

// Filter jump targets only; panel checkboxes govern selective acceptance.
export function reviewSearch(root,jump,query){
  const input=root.querySelector('#review-search')
  if(!input)return
  const output=root.querySelector('#review-hits')
  const cards=[...root.querySelectorAll('[data-review-panel]')].map(c=>c.dataset.reviewPanel)
  const fold=s=>s.toLowerCase().replace(/\s+/g,'')
  function matches(){
    const key=fold(input.value)
    if(!key){output.replaceChildren();return}
    const hits=cards.filter(n=>fold(n).includes(key))
    const exact=hits.findIndex(n=>fold(n)===key)
    if(exact>0)hits.unshift(...hits.splice(exact,1))
    output.innerHTML=hits.length?hits.slice(0,6).map(n=>
      `<button type="button" data-jump="${html(n)}">${html(n)}</button>`).join('')+
      (hits.length>6?`<small>+${hits.length-6}</small>`:''):`<small>${t('未找到分图')}</small>`
  }
  output.onclick=e=>{if(e.target.dataset.jump)jump(e.target.dataset.jump)}
  input.oninput=matches
  input.onkeydown=e=>{
    if(e.key==='Enter'&&!e.isComposing){e.preventDefault();output.querySelector('button')?.click()}
  }
  input.value=query||''
  matches()
}

export function review(p,paper,mode,{reviews=[p],feedback,preview=false}) {
  if (!p) return `<section class="empty">${t('暂无待审方案')}</section>`
  const spec=paper.plate_label
  const showAgent=reviews.some(q=>q.agent!==p.agent)
  const items = reviewNames(p,paper).map(name=>[name,p.panels[name]])
  const plates=p.plates||[]
  const pairs=items.filter(([,item])=>item.before_size&&item.after_size)
  const canSlide = pairs.every(([,item])=>aligned(item)) && plates.every(plate=>samePlateSize(plate,spec))
  if(!canSlide)mode='both'
  const selectable=!preview&&!p.stale&&p.selectable
  return `<section class="review">
    <div class="row between review-top">
      ${reviews.length>1 ? `<div class="select"><select id="choose" aria-label="${t('待审方案')}">${reviews.map(q =>
        `<option value="${q.proposal_id}" ${q===p ? 'selected' : ''}>${showAgent?html(q.agent)+' · ':''}${html(reviewTitle(q))}</option>`).join('')}</select>${icon('down')}</div>` : `<h2>${html(reviewTitle(p))}</h2>`}
      ${pairs.length || plates.length ? comparisonSwitch(mode,canSlide) : ''}</div>
    ${!preview&&items.length>1?`<div class="review-find">
      <label class="row">${icon('search')}<input id="review-search" type="search" autocomplete="off"
        aria-label="${t('查找待审分图')}" placeholder="${t('输入图号跳转')}"></label>
      <div class="row" id="review-hits" aria-live="polite"></div></div>`:''}
    ${p.note ? `<p>${html(p.note)}</p>` : ''}
    ${preview&&p.kind!=='rollback'?`<p>${t('保留现有批注和驳回意见。')}</p>`:''}
    ${reviewMessages(p)}
    ${groupChange(p)}
    ${plates.map(plate=>plateReview(plate,p,spec,mode)).join('')}
    ${items.map(([n,item]) => comparison(n,item,{
      mode, paper, title:p.title, key:p.proposal_id+n, left:baseLabel(p), selectable, blocked:p.blocked_panels?.[n],
      before:!preview&&`/api/proposal/${p.proposal_id}/before/${url(n)}.png`,
      after:!preview&&`/api/proposal/${p.proposal_id}/after/${url(n)}.png`
    })).join('')}
    ${!preview?`<div class="footer"><input id="reason" aria-label="${t('驳回意见')}" placeholder="${t('驳回意见（可选）')}" value="${html(feedback.get(p.proposal_id))}">
      <div class="row controls"><button class="reject" data-action="reject">${icon('cross')}${t('驳回')}</button>
      <button class="primary" data-action="accept" data-review-token="${html(p.review_token)}" data-proposal="${p.proposal_id}" ${p.stale||selectable?'disabled':''}>${icon('tick')}${acceptLabel(p,0,items.length)}</button></div></div>`:''}
  </section>`
}

// Only a successful response to this view's own command can open this dialog.
// A refresh may invalidate the proposal, never substitute another one.
export function changePreview(paper,id,source,decide,refresh){
  const p=paper.reviews.find(item=>item.proposal_id===id)
  if(!p||!id)throw Error(t('工程已更新，请重新选择版本'))
  const dialog=document.createElement('dialog')
  dialog.id='change-preview'
  dialog.dataset.proposal=id
  dialog.setAttribute('aria-label',t('本次变更'))
  dialog.innerHTML=review(p,paper,'curtain',{preview:true})+
    `<div class="row decisions"><p role="alert"></p>
      <button value="cancel">${t('取消')}</button><button class="primary" value="apply" disabled>${t('应用')}</button></div>`
  const error=dialog.querySelector('[role=alert]'), apply=dialog.querySelector('[value=apply]')
  const scope=document.createElement('p'), names=reviewNames(p,paper)
  scope.id='change-scope'
  dialog.querySelector('.review-top').after(scope)
  let busy=false, ready=false, latest=paper
  dialog.sync=state=>{
    latest=state
    const current=state.reviews.find(r=>r.proposal_id===id)
    if(state.project_file!==paper.project_file||!current)return dialog.close()
    const locked=state.locked_panels
    scope.textContent=t('涉及分图')+' ('+names.length+') · '+(names.join(', ')||t('无'))+
      '　'+t('已锁定')+' ('+locked.length+') · '+(locked.join(', ')||t('无'))
    if(current.stale)error.textContent=t('工程已更新，请重新选择版本')
    apply.disabled=!ready||current.stale||names.some(n=>locked.includes(n))
  }
  async function finish(accept){
    if(busy||accept&&apply.disabled)return
    busy=true
    dialog.querySelector('.decisions').inert=true
    try{
      const result=await withRestore(restore_missing=>decide(accept?'accept':'reject',id,restore_missing))
      dialog.close()
      refresh(result)
    }catch(err){
      error.textContent=err.message
      busy=false
      dialog.querySelector('.decisions').inert=false
    }
  }
  dialog.onclick=e=>{
    const b=e.target.closest('button')
    if(b?.dataset.mode){
      e.stopPropagation()
      setComparison(dialog,b.dataset.mode)
    }
  }
  apply.onclick=()=>finish(true)
  dialog.querySelector('[value=cancel]').onclick=()=>finish(false)
  dialog.oncancel=e=>{e.preventDefault();finish(false)}
  dialog.onclose=()=>dialog.remove()
  document.body.append(dialog)
  dialog.showModal()
  dialog.sync(paper)
  paintBoard(dialog,source,p).then(()=>Promise.all([...dialog.querySelectorAll('img')].map(img=>img.decode())))
    .then(()=>{ready=true;dialog.sync(latest)}).catch(err=>{error.textContent=err.message})
}

export function plateReview(plate,p,spec,mode) {
  const side=(key,title)=>`<figure data-side="${key}"><figcaption>${title}</figcaption>${board(plate[key],{...spec,...plate[key+'_tracks']})}</figure>`
  const views=side('before',baseLabel(p))+side('after',t('新方案'))
  return `<div class="plate-proof"><h3>${html(plate.title)}</h3>
    ${pair(mode,p.proposal_id+plate.group,plate.title,views)}</div>`
}
