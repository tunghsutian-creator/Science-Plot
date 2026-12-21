import { html, icon, url } from './common.js'
import { comparison, aligned } from './comparison.js'

function historyList(state) {
  const time = new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
  const rows = state.history.map(item => `<li>
    <time title="${html(item.created_at)}">${time.format(new Date(item.created_at))}</time>
    <div><b>${html(item.title)}</b><div class="versions row">
      ${item.panels.map(n=>`<button data-version="${item.id}" data-diff="${html(n)}" title="对比历史版本">${html(n)} ${icon('compare')}</button>`).join('')}</div></div>
    <button data-undo="${item.id}">${icon('history')}生成回退提案</button></li>`).join('')
  return `<section class="card history" id="history"><h2>历史回退</h2>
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
function trace(state) {
  const links = state.lineage, panel = state.context.selected_panel
  const focus = links.panels[panel]
  const names = focus ? [panel] : Object.keys(links.panels)
  function step(i,title,rows) {
    const label = `<b>${i}</b>`
    if (rows.length<2) {
      const value = rows[0]
      return `<div class="track">${label}<div class="row between">
        <strong>${title}</strong><span title="${html(value)}">${html(value || '尚未登记')}</span></div></div>`
    }
    return `<div class="track">${label}<details><summary>${title} · ${rows.length}</summary>
      ${rows.map(text=>`<p>${html(text)}</p>`).join('')}</details></div>`
  }
  const files = type => (focus ? focus[type] : Object.keys(links[type]))
    .map(id=>links[type][id].path.split('/').pop())
  return `<section class="card trace">
    <div class="row between"><h2>${focus?'数据血缘':'全稿血缘'}</h2>
    ${focus?'<button data-action="all">查看全稿</button>':''}</div>
    ${step(1,'原始文件',files('raw'))}${step(2,'处理脚本',files('scripts'))}
    ${step(3,'标准表',files('tables'))}
    ${step(4,'受管分图',names.map(n=> {
      const related = links.panels[n].reviews
      return n + (related.length ? ' · 联动复核 '+related.join('、') : '')
    }))}
    ${step(5,'投稿源数据',[state.delivery.verified?'source-data.xlsx':'待交付'])}
  </section>`
}

function checks(state) {
  const {upstream,contract,styles,annotations,review} = state.preflight
  const issues = [
    ...state.drift.map(d=> d.code==='statistics_pending' ? d.name+' · 统计待复核' :
      d.path+' · '+(d.actual?'文件已变更':'文件缺失')),
    ...contract,...styles.map(s=>`${s.sample_id} ${s.condition||''} · ${s.field==='marker'?'标记':'配色'}不一致 · ${s.panels.join('、')}`)
  ]
  const count = annotations.notes + annotations.pins
  const ready = state.figure_count && !upstream.drift && !contract.length
  const folder = (target,label) => `<button data-reveal="${target}" title="在访达中打开">${icon('folder')}${label}</button>`
  const standard = state.delivery.delivery===state.project_file.slice(0,-'Paper.sciplot'.length)+'delivery'
  return `<section class="card submit"><div class="row between"><h2>投稿前体检</h2>
    <button data-action="copy" title="复制${review.current?'投稿':'工程'}分图路径">${icon('copy')}复制分图路径</button></div>
    ${issues.map(text=>`<p class="warning">${html(text)}</p>`).join('')}
    ${upstream.untracked?`<details><summary>未登记文件 · ${upstream.untracked}</summary>
      ${state.untracked_files.map(n=>`<p>${html(n)}</p>`).join('')}</details>`:''}
    ${count?`<button class="todo" data-action="annotated">${icon('note')}${count} 条待处理批注${icon('next')}</button>`:''}
    ${review.pending?`<button class="todo" data-action="review">${icon('compare')}方案待审${icon('next')}</button>`:''}
    ${!review.current?'<p class="muted">当前版本尚未交付</p>':''}
    <button class="wide save" data-action="deliver" ${ready?'':'disabled'}>生成并核验交付包</button>
    <div class="destinations">
      ${review.current?`<a href="/api/delivery/proof.pdf" target="_blank" rel="noopener">${icon('open')}整稿校样</a>`:''}
      ${standard?folder('delivery','交付包')+folder('delivery/figures','投稿分图'):''}
      ${folder('figures','工程分图')}
    </div></section>`
}

export function inspector(state,swatches) {
  const ids = Object.keys(state.samples)
  const palette = ids.length ? `<details class="card palette"><summary>样品色板</summary>
    ${[false,true].map(ref=>{
      const group = ids.filter(id=>(state.samples[id].role==='reference')===ref)
      return group.length ? `<h3>${ref?'文献对照':'实验配方'}</h3>${swatches(group,true)}` : ''
    }).join('')}</details>` : ''
  return `<div class="columns">${trace(state)}<div class="stack">${checks(state)}
    <div class="card row between"><h3>出版风格</h3>
      <div class="select"><select id="style-preset" aria-label="切换出版风格" title="选择后生成全稿提案">
      ${state.styles.map(t=>`<option value="${html(t)}" ${t===state.theme?'selected':''}>${html(({default:'默认',enclosed:'经典全框',minimal:'极简高对比'})[t]??t)}</option>`).join('')}
      </select>${icon('down')}</div></div>${palette}</div></div>
    ${state.history.length ? historyList(state) : ''}`
}
