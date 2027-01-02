import { t, languagePicker } from './i18n.js'
import { html, icon, url } from './common.js'
import { comparison, aligned } from './comparison.js'

export function historyList(state) {
  const time = new Intl.DateTimeFormat(document.documentElement.lang,{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
  const rows = state.history.map(item => `<li>
    <time title="${html(item.created_at)}">${time.format(new Date(item.created_at))}</time>
    <div><b>${html(item.title)}</b><div class="versions row">
      ${item.panels.map(n=>`<button data-version="${item.id}" data-diff="${html(n)}" title="${t('对比历史版本')}">${html(n)} ${icon('compare')}</button>`).join('')}</div></div>
    <button data-undo="${item.id}">${icon('history')}${t('预览回退')}</button></li>`).join('')
  return `<section class="card history" id="history"><div class="row between"><h2>${t('历史回退')}</h2><button data-tab="figures">${t('返回分图')}</button></div>
    <ul>${rows}</ul></section>`
}
export function historyView(preview,{name,id,info}) {
  return `<section class="history-view"><div class="row between">
    <button data-action="back">${icon('prev')}${t('历史记录')}</button>
    <h2>${html(name)}</h2>
    <button data-undo="${id}">${icon('history')}${t('预览回退')}</button></div>
    ${comparison(name,info,{
      key:id+name, title:name, mode:aligned(info)?'curtain':'both',
      left:t('历史快照'),right:t('当前版'),before:`/api/history/${id}/preview/${url(name)}.png`,after:preview(name)
    })}</section>`
}

function preferenceMenu(state){
  const {preferences}=state
  if(!preferences)return ''
  if(preferences.error)return '<p role="status">'+t('无法读取绘图偏好')+'</p>'
  const actions=['personal','paper'].map(level=>{
    const settings=preferences[level]
    const active=['defaults','domains','rules'].some(group=>Object.keys(settings[group]).length)
    if(!active&&!settings.can_undo)return ''
    const label=level==='personal'?t('个人偏好'):t('课题偏好')
    const button=(key,text)=>'<button data-preference="'+key+'" data-level="'+level+'">'+text+'</button>'
    return '<div class="row between preset"><span>'+label+'</span><div class="row">'+
      (settings.can_undo?button('undo',t('撤销')):'')+(active?button('reset',t('重置')):'')+'</div></div>'
  }).join('')
  const fields=Object.entries(preferences.origins).map(([panel,views])=>
    '<p><b>'+html(panel)+'</b></p>'+Object.entries(views).map(([name,settings])=>
      Object.entries(settings).map(([key,source])=>'<p>'+html(name+' · '+key+' ← '+source)+'</p>').join('')).join('')).join('')
  return actions+(fields?'<details><summary>'+t('查看分图偏好来源')+'</summary>'+fields+'</details>':'')
}

function responseMenu(state){
  if(!state.grid.some(g=>g.section==='rebuttal'&&g.panels.length))return ''
  const rounds=state.milestone_ids
  return `<div class="menu-section" id="rebuttal-kit">
    <b>${t('审稿回复信')}</b><p>PDF · SVG · PNG 300 dpi<br>Rebuttal Source Data.xlsx</p>
    ${rounds.length?`<details><summary>${t('附加原稿与修订稿对比图')}</summary>
      <select id="compare-round" aria-label="${t('轮次编号')}">
        <option value="">${t('不附对比图')}</option>
        ${rounds.map(id=>`<option>${html(id)}</option>`).join('')}
      </select>
      <div id="compare-list">${state.grid.flatMap(g=>g.panels).map(p=>
        `<label><input type="checkbox" value="${html(p.name)}">${html(p.name)}</label>`).join('')}</div>
    </details>`:''}
    <p id="kit-error" role="alert"></p>
    <button class="save" id="export-rebuttal">${t('导出回复信图件')}</button></div>`
}

export function menu(state) {
  return `<section aria-labelledby="export-title"><h3 id="export-title">${t('导出')}</h3>
    ${exportMenu(state)}</section>
    <section aria-labelledby="settings-title"><h3 id="settings-title">${t('设置与历史')}</h3>
    ${settingsMenu(state)}</section>`
}

function exportMenu(state) {
  return `<div class="menu-section">
    <b>${t('投稿格式')}</b>
    <div class="row formats">${['SVG','PDF','TIFF'].map(k=>`<label><input type="checkbox" value="${k.toLowerCase()}" ${k==='TIFF'?'':'checked'}>${k==='TIFF'?'TIFF 300 dpi':k}</label>`).join('')}</div>
    <p role="alert"></p>
    <button id="publish" class="save" title="${t('包含 Source Data.xlsx')}" data-output="submission">${t('导出投稿文件')}</button>
  </div>
  ${responseMenu(state)}
  <button id="source-data">${icon('sheet')}${t('单独导出 Source Data.xlsx')}</button>
  <button id="statistical-summary">${icon('note')}${t('下载统计与复现声明（Markdown）')}</button>
  <button data-output="archive" title="${t('含关联原件和脚本，仅供内部交接')}">${icon('layers')}${t('导出完整工程包')}</button>
  <button id="open-milestones">${icon('lock')}${t('投稿里程碑封存')}</button>`
}

function settingsMenu(state) {
  return `${state.preferences?.personal?`<button data-style-setup>${icon('layers')}${t('新课题默认样式')}</button>`:''}
    ${state.figure_count?`<div class="row between preset"><span>${t('出版风格')}</span>
    <div class="select"><select id="style-preset" aria-label="${t('切换出版风格')}" title="${t('预览全稿风格')}">
    ${state.styles.map(style=>`<option value="${html(style)}" ${style===state.theme?'selected':''}>${html(({default:t('默认'),enclosed:t('经典全框'),minimal:t('极简高对比'),composition:t('紧凑拼版')})[style]??style)}</option>`).join('')}
    </select>${icon('down')}</div></div>`:`<p>${t('采纳分图后可预览全稿风格。')}</p>`}
  <button id="calibrate">${icon('slide')}${t('屏幕物理比例校准')}</button>
  <button id="restore-links">${icon('undo')}${t('恢复标准输出')}</button>
  ${preferenceMenu(state)}
  <div class="row between preset"><span>${t('语言')}</span>
    <div class="select">${languagePicker()}${icon('down')}</div></div>
  ${state.history.length ? `<button data-tab="history">${icon('history')}${t('历史回退')}</button>`:''}`
}

export function milestonePanel(state,api){
  const dialog=document.createElement('dialog')
  dialog.className='publication-dialog'
  dialog.id='milestones'
  dialog.innerHTML=`<div class="row between"><h2>${t('投稿里程碑封存')}</h2>
      <button data-close aria-label="${t('关闭')}">${icon('cross')}</button></div>
    <p>${html(state.title)} · ${t('封存当前审定稿及图号。封存后只读，无法覆盖或撤销。')}</p>
    <form>
      <div class="row"><label>${t('轮次编号')}<input name="milestone_id" required placeholder="R0" maxlength="48" pattern="[A-Za-z0-9][A-Za-z0-9_\\-]{0,47}"></label>
      <label>${t('封存标题')}<input name="title" maxlength="200"></label></div>
      <label>${t('封存说明')}<textarea name="note" maxlength="4000" rows="2"></textarea></label>
      <button type="submit" class="primary" ${!state.figure_count||state.drift.length?'disabled':''}>${t('封存当前定稿')}</button>
    </form>
    <p role="alert"></p><h3>${t('已封存轮次')}</h3><div id="seals"></div>`
  const form=dialog.querySelector('form'),error=dialog.querySelector('[role=alert]')
  const list=dialog.querySelector('#seals'),submit=form.querySelector('button')
  const message=e=>{error.textContent=e.message}
  if(submit.disabled)message(Error(t('请先采纳分图并处理上游变化。')))
  async function refresh(){
    const {milestones}=await api('milestone',{action:'list'})
    if(!dialog.open)return
    list.innerHTML=milestones.map(row=>`<details><summary>
      <b>${html(row.milestone_id)}</b> · ${html(row.title)}
      <small>${new Date(row.created_at).toLocaleString(document.documentElement.lang)}</small></summary>
      <p>${html(row.note)}</p><div></div></details>`).join('')||t('无')
    list.querySelectorAll('details').forEach((box,i)=>{
      box.ontoggle=async()=>{
        if(!box.open)return
        try{
          const info=await api('milestone',{action:'inspect',milestone_id:milestones[i].milestone_id})
          const entries=Object.values(info.panels)
          box.querySelector('div').innerHTML=`<code>Paper.sciplot · SHA-256 ${html(info.paper_sha256)}</code>`+
            entries.map(panel=>`<p>${html(panel.figure_number)} · ${html(panel.name)}</p>`).join('')+
            (info.submission_hash?`<code>${t('投稿文件')} · SHA-256 ${html(info.submission_hash)}</code>`:'')
        }catch(e){message(e)}
      }
    })
  }
  form.onsubmit=async e=>{
    e.preventDefault()
    if(submit.disabled)return
    error.textContent=''
    submit.disabled=true
    try{
      await api('milestone',{action:'create',base_generation:state.generation,base_grid_hash:state.grid_hash,
        ...Object.fromEntries(new FormData(form))})
      form.reset()
      await refresh()
    }catch(e){message(e)}
    finally{submit.disabled=false}
  }
  dialog.querySelector('[data-close]').onclick=()=>dialog.close()
  dialog.onclose=()=>dialog.remove()
  document.body.append(dialog)
  dialog.showModal()
  refresh().catch(message)
}

// Native samples are fixed at build time. Opening the chooser never touches a paper.
export function styleIntro(bar,state){
  const defaults=state.preferences?.personal?.defaults
  bar.hidden=!defaults||!!(defaults.palette&&defaults.theme)
  if(bar.hidden)return
  const partial=defaults.palette||defaults.theme
  const name=state.palettes.find(p=>p.id==='refined_bright_8')
  const recommended=[!defaults.palette&&(document.documentElement.lang==='en'?name.en:name.zh),!defaults.theme&&t('默认')]
  const label=recommended.filter(Boolean).join(' + ')+' · '+
    (partial?t('只补齐未设置的偏好，已有选择保留。'):t('可直接绘图。设置只影响新课题，不改本稿。'))
  const markup=`<img src="/sample-refined_bright_8.png" width="60" height="55" alt="">
    <div><h3>${t('新课题默认样式')}</h3><small>${html(label)}</small></div>
    <button data-recommended>${t('先用推荐')}</button>
    <button class="primary" data-style-setup>${t('看样图并选择')}</button>`
  if(bar.dataset.label!==label){
    bar.innerHTML=markup
    bar.dataset.label=label
  }
}

export function stylePicker(state,save){
  const defaults=state.preferences.personal.defaults
  const dialog=document.createElement('dialog')
  dialog.id='style-picker'
  dialog.setAttribute('aria-labelledby','style-title')
  const choices=state.palettes.filter(p=>p.kind==='categorical'&&p.colors.length>=8&&p.colors.length<=10)
  const themes={default:t('默认'),enclosed:t('经典全框'),minimal:t('极简高对比')}
  const field=(key,title,items)=>{
    const current=defaults[key]??items[0][0]
    // An empty selection keeps the stored array when only the theme changes.
    const picked=Array.isArray(current)?'':current
    if(Array.isArray(current))items.push([picked,t('自定义色卡'),null,current])
    else if(!items.some(([id])=>id===picked))items.push([picked,picked])
    return `<fieldset><legend>${title}</legend><div class="examples">${items.map(([id,name,src,colors],i)=>
      `<label><input type="radio" name="${key}" value="${html(id)}" ${id===picked?'checked':''}>
        ${src?`<img src="/sample-${html(src)}.png" width="600" height="550" alt="">`:''}
        <span>${html(name)}${i===0?`<small>${t('推荐')}</small>`:''}
          ${colors?`<span class="swatches" aria-hidden="true">${colors.map(c=>`<i style="background:${html(c)}"></i>`).join('')}</span>`:''}
        </span></label>`).join('')}</div></fieldset>`
  }
  dialog.innerHTML=`<div class="row between"><h2 id="style-title">${t('选择配色和风格')}</h2>
      <button data-close aria-label="${t('关闭')}">${icon('cross')}</button></div>
    <form><section><div class="row between">
      <p class="muted">60 × 55 mm · ${t('相同的八组示例数据。色卡用默认风格，风格用高辨识八色。')}</p>
      <button type="button" class="print-switch" data-print-pair aria-pressed="false">${t('1:1 印刷')}</button></div>
      ${field('palette',t('分类色卡'),choices.map(p=>[p.id,document.documentElement.lang==='en'?p.en:p.zh,p.id,p.colors]))}
      ${field('theme',t('图形风格'),Object.entries(themes).map(([id,name])=>[id,name,id==='default'?choices[0].id:id]))}
    </section></form>
    <div class="row between"><small role="status">${t('仅用于新课题，已有图稿不变。')}</small>
      <button class="primary" data-save>${t('设为我的默认')}</button></div>`
  dialog.querySelector('[data-close]').onclick=()=>dialog.close()
  dialog.querySelector('[data-save]').onclick=e=>save(e.currentTarget,Object.fromEntries(new FormData(dialog.querySelector('form'))))
  dialog.onclose=()=>dialog.remove()
  document.body.append(dialog)
  dialog.showModal()
}
