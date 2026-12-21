import { html, icon, url } from './common.js'
import { comparison, aligned } from './comparison.js'

export function historyList(state) {
  const time = new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
  const rows = state.history.map(item => `<li>
    <time title="${html(item.created_at)}">${time.format(new Date(item.created_at))}</time>
    <div><b>${html(item.title)}</b><div class="versions row">
      ${item.panels.map(n=>`<button data-version="${item.id}" data-diff="${html(n)}" title="对比历史版本">${html(n)} ${icon('compare')}</button>`).join('')}</div></div>
    <button data-undo="${item.id}">${icon('history')}生成回退提案</button></li>`).join('')
  return `<section class="card history" id="history"><div class="row between"><h2>历史回退</h2><button data-tab="figures">返回分图</button></div>
    <ul>${rows}</ul></section>`
}
export function historyView(preview,{name,id,info}) {
  return `<section class="history-view"><div class="row between">
    <button data-action="back">${icon('prev')}历史记录</button>
    <h2>${html(name)}</h2>
    <button data-undo="${id}">${icon('history')}生成回退提案</button></div>
    ${comparison(name,info,{
      key:id+name, title:name, mode:aligned(info)?'curtain':'both',
      left:'历史快照',right:'当前版',before:`/api/history/${id}/preview/${url(name)}.png`,after:preview(name)
    })}</section>`
}

export function menu(state) {
  return `<div class="menu-section">
    <div class="row between"><b>投稿格式</b>${icon('download')}</div>
    <div class="row formats">${['SVG','PDF','TIFF'].map(k=>`<label><input type="checkbox" value="${k.toLowerCase()}" ${k==='TIFF'?'':'checked'}>${k==='TIFF'?'TIFF 300 dpi':k}</label>`).join('')}</div>
    <small>分图${state.grid.some(g=>g.plate?.some(c=>c.kind!=='empty'))?'、整页拼版':''}和 Source Data.xlsx</small>
    <button id="publish" class="save" data-output="submission">导出投稿文件</button>
  </div>
  <button data-output="archive">${icon('layers')}导出完整工程包</button>
  <div class="row between preset"><span>出版风格</span>
    <div class="select"><select id="style-preset" aria-label="切换出版风格" title="预览全稿风格">
    ${state.styles.map(t=>`<option value="${html(t)}" ${t===state.theme?'selected':''}>${html(({default:'默认',enclosed:'经典全框',minimal:'极简高对比'})[t]??t)}</option>`).join('')}
    </select>${icon('down')}</div></div>
  ${state.history.length ? `<button data-tab="history">${icon('history')}历史回退</button>`:''}`
}
