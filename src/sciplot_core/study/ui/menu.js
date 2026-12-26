import { t, languagePicker } from './i18n.js'
import { html, icon, url } from './common.js'
import { comparison, aligned } from './comparison.js'

export function historyList(state) {
  const time = new Intl.DateTimeFormat(document.documentElement.lang,{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
  const rows = state.history.map(item => `<li>
    <time title="${html(item.created_at)}">${time.format(new Date(item.created_at))}</time>
    <div><b>${html(item.title)}</b><div class="versions row">
      ${item.panels.map(n=>`<button data-version="${item.id}" data-diff="${html(n)}" title="${t('对比历史版本')}">${html(n)} ${icon('compare')}</button>`).join('')}</div></div>
    <button data-undo="${item.id}">${icon('history')}${t('生成回退提案')}</button></li>`).join('')
  return `<section class="card history" id="history"><div class="row between"><h2>${t('历史回退')}</h2><button data-tab="figures">${t('返回分图')}</button></div>
    <ul>${rows}</ul></section>`
}
export function historyView(preview,{name,id,info}) {
  return `<section class="history-view"><div class="row between">
    <button data-action="back">${icon('prev')}${t('历史记录')}</button>
    <h2>${html(name)}</h2>
    <button data-undo="${id}">${icon('history')}${t('生成回退提案')}</button></div>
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
  if(!actions)return ''
  const fields=Object.entries(preferences.origins).map(([panel,views])=>
    '<p><b>'+html(panel)+'</b></p>'+Object.entries(views).map(([name,settings])=>
      Object.entries(settings).map(([key,source])=>'<p>'+html(name+' · '+key+' ← '+source)+'</p>').join('')).join('')).join('')
  return actions+(fields?'<details><summary>'+t('查看分图偏好来源')+'</summary>'+fields+'</details>':'')
}

export function menu(state) {
  return `<div class="menu-section">
    <button id="source-data" class="save">${t('单独导出 Source Data.xlsx')}</button>
    <b>${t('投稿格式')}</b>
    <div class="row formats">${['SVG','PDF','TIFF'].map(k=>`<label><input type="checkbox" value="${k.toLowerCase()}" ${k==='TIFF'?'':'checked'}>${k==='TIFF'?'TIFF 300 dpi':k}</label>`).join('')}</div>
    <p role="alert"></p>
    <button id="publish" class="save" title="${t('包含 Source Data.xlsx')}" data-output="submission">${t('导出投稿文件')}</button>
  </div>
  <button data-output="archive">${icon('layers')}${t('导出完整工程包')}</button>
  <div class="row between preset"><span>${t('出版风格')}</span>
    <div class="select"><select id="style-preset" aria-label="${t('切换出版风格')}" title="${t('预览全稿风格')}">
    ${state.styles.map(style=>`<option value="${html(style)}" ${style===state.theme?'selected':''}>${html(({default:t('默认'),enclosed:t('经典全框'),minimal:t('极简高对比'),composition:t('紧凑拼版')})[style]??style)}</option>`).join('')}
    </select>${icon('down')}</div></div>
  <button id="calibrate">${icon('slide')}${t('屏幕物理比例校准')}</button>
  <button id="restore-links">${icon('undo')}${t('恢复标准输出')}</button>
  ${preferenceMenu(state)}
  <div class="row between preset"><span>${t('语言')}</span>
    <div class="select">${languagePicker()}${icon('down')}</div></div>
  ${state.history.length ? `<button data-tab="history">${icon('history')}${t('历史回退')}</button>`:''}`
}
