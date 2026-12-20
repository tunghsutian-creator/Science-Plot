const $ = selector => document.querySelector(selector)
const main = $('main')
const html = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]))
const url = encodeURIComponent
const sizes = s => s?.replace('x','×') ?? ''
const paths = {
  lock:'M6 10h12v11H6z M8 10V7a4 4 0 0 1 8 0v3 M12 15v2',
  unlock:'M6 10h12v11H6z M8 10V7a4 4 0 0 1 8 0 M12 15v2',
  next:'M9 5l7 7-7 7', left:'M19 12H5m6-6-6 6 6 6', right:'M5 12h14m-6-6 6 6-6 6',
  open:'M13 4h7v7m0-7L9 15M9 5H4v15h15v-5', tick:'M4 12l5 5L20 6',
  cross:'M6 6l12 12M18 6 6 18', copy:'M9 9h11v12H9zM15 6V3H4v12h2',
  circle:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0', triangle:'M12 2 23 21H1Z',
  triangledown:'M12 22 23 3H1Z', diamond:'M12 1 23 12 12 23 1 12Z', square:'M3 3h18v18H3Z',
  plus:'M10 2h4v8h8v4h-8v8h-4v-8H2v-4h8Z', star:'M12 1l3 7 8 1-6 5 2 8-7-4-7 4 2-8-6-5 8-1Z',
  times:'M3 6l3-3 6 6 6-6 3 3-6 6 6 6-3 3-6-6-6 6-3-3 6-6Z', line:'M1 10h22v4H1Z'
}
function icon(key, color) {
  return `<svg aria-hidden="true" viewBox="0 0 24 24" stroke-linecap="round" stroke-linejoin="round"
    stroke="currentColor" stroke-width="${color ? 0 : 1.9}" fill="${color ? html(color) : 'none'}">
    <path d="${paths[key]}"/></svg>`
}
const narrow = matchMedia('(max-width: 649px)')
narrow.addEventListener('change', () => { if (state) render() })
const sampleIds = reference => Object.keys(state.samples).filter(id => (state.samples[id].role==='reference')===reference)
let state, timer, busy = false, sequence = 0
let tab = 'figures', mode = 'both', reviewId
const drafts = new Map()
const feedback = new Map()
const disabled = flag => flag ? 'disabled' : ''
const locked = name => state.locked_panels.includes(name)
const selected = () => state.context.selected_panel
const panel = name => state.grid.flatMap(g => g.panels).find(p => p.name === name)
const group = name => state.grid.find(g => g.panels.some(p => p.name === name))
const active = () => state.reviews.find(p => p.proposal_id === reviewId) ?? state.reviews[0]

function notify(message) {
  const box = $('#toast')
  box.textContent = message
  box.hidden = false
  clearTimeout(timer)
  timer = setTimeout(() => box.hidden = true, 4200)
}
async function api(path, data) {
  const res = await fetch('/api/' + path, data === undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)
  })
  const body = await res.json()
  if (!res.ok) throw new Error(body.message)
  return body
}
async function refresh() {
  const ticket = ++sequence
  const next = await api('state')
  if (ticket !== sequence) return
  const incoming = state && next.reviews.find(p => !state.reviews.some(q => q.proposal_id === p.proposal_id))
  if (state && !incoming && JSON.stringify(state) === JSON.stringify(next)) return
  state = next
  if (incoming) {
    reviewId = incoming.proposal_id
    tab = 'reviews'
    mode = 'both'
    api('context',{selected_proposal:reviewId}).catch(err => notify(err.message))
    window.scrollTo(0,0)
  }
  render()
}
function selectTab(next) {
  tab = next
  render()
  window.scrollTo(0,0)
}
function render() {
  const field = document.activeElement
  const cursor = field instanceof HTMLInputElement && [field.id,field.selectionStart,field.selectionEnd]
  const {title,figure_count,drift,reviews} = state
  document.title = title + ' · SciPlot'
  $('#title').textContent = title
  $('#summary').innerHTML = `<span>${figure_count} 张分图</span><span>${sampleIds(false).length} 个实验配方</span><span>${sampleIds(true).length} 个文献对照</span>
    ${drift.length ? `<strong class="warning">${drift.length} 项变更待复核</strong>` : ''}`
  $('#banner').hidden = !reviews.length || tab === 'reviews'
  if (reviews.length) $('#banner').innerHTML = `<span><b>${reviews.length} 个待审方案</b> · ${html(reviews[0].title)}</span>${icon('next')}`
  document.querySelectorAll('[data-tab]').forEach(el => el.setAttribute('aria-pressed', el.dataset.tab === tab))
  main.innerHTML = ({figures, reviews:review, lineage})[tab]()
  if (cursor && document.getElementById(cursor[0])) {
    const el = document.getElementById(cursor[0])
    el.focus({preventScroll:true})
    el.setSelectionRange(cursor[1],cursor[2])
  }
}
function swatches(ids, counts = false) {
  return `<div class="row samples">${ids.map(id => {
    const s = state.samples[id]
    const palette = counts ? s.used_colors : state.lineage.panels[selected()].colors[id]
    const entries = Object.entries(palette || {})
    if (!entries.length) entries.push(['',s.color])
    const colors = entries.map(([label,value]) => {
      const color = /^#[0-9a-f]{6}$/i.test(value) ? value : 'currentColor'
      return icon(s.marker === 'cross' ? 'times' : s.marker || 'line',color) + html(label)
    }).join(' ')
    return `<button data-sample="${html(id)}" aria-pressed="${id === state.context.selected_sample}">
      ${colors} ${html(s.label || id)}
      ${counts ? `<small>${s.count} 张</small>` : ''}</button>`
  }).join('')}</div>`
}
function tile(p) {
  const name = p.name
  const highlight = p.samples.includes(state.context.selected_sample)
  const status = {ok:'正常',locked:'定稿',stale:'待刷新',statistics_pending:'待复核'}[p.status]
  const marker = locked(name) ? icon('lock') : `<i class="dot ${p.status === 'ok' ? 'good' : 'warning'}"></i>`
  const [w,h] = p.panel_size.split('x')
  return `<button class="tile ${name === selected() ? 'active' : ''} ${highlight ? 'highlight' : ''}"
    data-panel="${html(name)}" title="${html(name)} · ${status}" style="grid-column:span ${p.span}">
    <img width="${w*10}" height="${h*10}" alt="${html(name)}" draggable="false"
      src="/api/preview/${url(name)}.png?v=${state.generation}">
    <span class="row between"><b>${marker} ${html(name)}</b><small>${sizes(p.panel_size)}</small></span></button>`
}
function figures() {
  const sample = state.context.selected_sample
  const filter = sample ? `<section class="row between"><strong>${state.samples[sample]?.role==='reference'?'文献对照':'实验配方'} · ${html(state.samples[sample]?.label || sample)}</strong>
    <button data-sample="${html(sample)}">清除高亮 ${icon('cross')}</button></section>` : ''
  return filter + state.grid.map(g => `<section>
    <div class="row between"><h2>${html(g.title)}</h2><small>${g.panels.length} 张 · 180 mm</small></div>
    <div class="grid">${g.panels.map(tile).join('') || `<p class="empty">${state.figure_count ? '暂无分图' : '等待 AI 提交建图方案'}</p>`}</div>
    ${group(selected()) === g ? detail(g,panel(selected())) : ''}
  </section>`).join('')
}
function detail(g,p) {
  const name = p.name, lock = locked(name), i = g.panels.indexOf(p)
  const blocked = j => lock || !g.panels[j] || locked(g.panels[j].name)
  return `<div id="details" class="card">
    <div class="row between"><h2>${html(name)}</h2>
      <button class="${lock ? 'on' : ''}" data-action="lock" aria-pressed="${lock}">
      ${icon(lock ? 'lock' : 'unlock')} ${lock ? '已锁定定稿' : '锁定定稿'}</button></div>
    <p class="muted">${html(p.rule_id)} · ${sizes(p.panel_size)} mm</p>
    ${swatches(p.samples)}
    <div class="row controls">
      <button data-action="prev" ${disabled(blocked(i-1))}>${icon('left')}前移</button>
      <button data-action="next" ${disabled(blocked(i+1))}>后移${icon('right')}</button>
      <select id="transfer" aria-label="换图组" ${disabled(lock || state.grid.length<2)}>
        <option value="">换图组</option>${state.grid.filter(t => t !== g).map(t =>
          `<option value="${html(t.id)}">${html(t.title)}</option>`).join('')}</select>
      <a target="_blank" rel="noopener" href="/api/pdf/${url(name)}.pdf">PDF ${icon('open')}</a>
    </div>
    <form id="annotation"><label for="note">留给 AI 的改图批注</label>
      <div class="row"><input class="grow" id="note" autocomplete="off" placeholder="输入批注，回车保存"
        value="${html(drafts.get(name) ?? state.context.panel_notes[name])}"><button>保存</button></div>
    </form></div>`
}

function comparison(p, name, info) {
  const width = side => parseInt(info[side + '_size']) || 60
  const largest = Math.max(width('before'),width('after'))
  const view = side => {
    const size = info[side + '_size']
    const caption = side === 'before' ? '当前版' : '新方案'
    return `<figure style="--ratio:${width(side)/largest}"><figcaption>${caption} · ${size ? sizes(size) + ' mm' : '新增分图'}</figcaption>
      ${size ? `<img draggable="false" alt="${html(name)} ${caption}"
        src="/api/proposal/${p.proposal_id}/${side}/${url(name)}.png">` : ''}</figure>`
  }
  const fmt = v => {
    if (Array.isArray(v)) return v.map(fmt).join(' · ') || '无'
    if (v && typeof v==='object') return Object.entries(v).map(([k,x]) => html(k)+'='+fmt(x)).join(' ')
    return html(v ?? '—')
  }
  const changes = info.changes.map(c => `<li><code>${html(c.field)}</code><span>
    ${c.before != null ? `<del>${fmt(c.before)}</del> ${icon('right')} ` : ''}${fmt(c.after)}</span></li>`).join('')
  return `<section><div class="row between"><h3>${html(name)}</h3>
    <small>${info.change_kinds.includes('presentation') && !info.change_kinds.includes('source') ? '仅样式' : '含数据更新'}</small></div>
    <div class="compare ${mode}" style="--pair:${width('before')}fr ${width('after')}fr">${(mode==='both' ? ['before','after'] : [mode]).map(view).join('')}</div>
    ${changes ? `<details ${info.before_size ? 'open' : ''}><summary>参数变化 · ${info.changes.length} 项</summary>
      <ul class="change">${changes}</ul></details>` : ''}</section>`
}
function review() {
  const p = active()
  if (!p) return '<section class="empty">暂无待审方案</section>'
  const groupList = grid => grid.map(g => `<p>${html(g.title)} · ${html(g.panels.join(' / ') || '空')}</p>`).join('')
  const grid = () => `<section class="card"><h3>当前图组</h3>${groupList(p.before_grid)}
    <hr><h3>新图组</h3>${groupList(p.grid)}</section>`
  const toggle = `<div class="segment">${Object.entries({before:'当前版',after:'新方案',both:narrow.matches?'上下对比':'并排对比'}).map(([k,v]) =>
    `<button data-mode="${k}" aria-pressed="${mode===k}">${v}</button>`).join('')}</div>`
  const stale = state.generation !== p.base_generation
  return `<section class="review">
    ${state.reviews.length>1 ? `<select id="choose" aria-label="待审方案">${state.reviews.map(q =>
      `<option value="${q.proposal_id}" ${q===p ? 'selected' : ''}>${html(q.agent)} · ${html(q.title)}</option>`).join('')}</select>` : ''}
    <h2>${html(p.title)}</h2><p class="muted">${html(p.agent)} · ${html(Object.keys(p.panels).join('、') || '图组排布')}</p>
    ${p.note ? `<p>${html(p.note)}</p>` : ''}
    ${p.warnings.map(w => `<p class="warning">${html(w.message ?? JSON.stringify(w))}</p>`).join('')}
    ${stale ? '<p class="warning">工程已更新，请 AI 基于最新版本重新提交。</p>' : ''}
    ${p.kind==='grid' ? grid() : toggle + Object.entries(p.panels).map(([n,item]) => comparison(p,n,item)).join('')}
    <div class="footer"><input id="reason" aria-label="驳回意见" placeholder="驳回意见（可选）" value="${html(feedback.get(p.proposal_id))}">
      <div class="row controls"><button class="reject" data-action="reject">${icon('cross')}驳回方案</button>
      <button class="primary" data-action="accept" ${disabled(stale)}>${icon('tick')}采纳并更新工程</button></div></div>
  </section>`
}
function lineage() {
  const links = state.lineage, drift = state.drift
  const focus = links.panels[selected()]
  const names = focus ? [selected()] : Object.keys(links.panels)
  const steps = ['原始文件','处理脚本','标准表','受管分图','投稿源数据']
  function step(i,rows) {
    return `<div class="track"><b>${i+1}</b><div><h3>${steps[i]}</h3>${rows || '<small>尚未登记</small>'}</div></div>`
  }
  function files(type,i) {
    const keys = focus ? focus[type] : Object.keys(links[type])
    return step(i,keys.map(k => {
      const f = links[type][k]
      const changed = drift.find(d => d.path === f.path)
      return `<p>${html(k)} · ${html(f.path)}
        ${f.inputs ? `<small>${html(f.inputs.join(' + '))} ${icon('right')} ${html(f.outputs.join(', '))}</small>` : ''}
        <code class="${changed ? 'warning' : 'good'}" title="${f.sha256}">SHA-256 ${f.sha256.slice(0,12)} · ${changed ? '已变更' : '一致'}</code></p>`
    }).join(''))
  }
  const stats = drift.some(d => d.code==='statistics_pending')
  const data = drift.some(d => d.code!=='statistics_pending')
  const ready = state.figure_count && !stats && !state.preflight_errors.length
  const check = (text,ok) => `<li class="row between">${text} ${ok ? `<span class="good">${icon('tick')} 通过</span>` :
    '<span class="warning">待核验</span>'}</li>`
  const delivered = state.delivery.verified
  return `<section class="card"><h2>样品色板</h2>
    <h3>实验配方</h3>${swatches(sampleIds(false),true)}
    <h3>文献对照</h3>${swatches(sampleIds(true),true)}${Object.keys(state.samples).length ? '' : '<small>暂无样品</small>'}</section>
    <div class="columns"><section class="card">
      <div class="row between"><h2>五层血缘 · ${html(focus ? selected() : '全稿')}</h2>
        ${focus ? '<button data-action="all">查看全稿</button>' : ''}</div>
      ${files('raw',0)}${files('scripts',1)}${files('tables',2)}
      ${step(3,names.map(n => `<p>${html(n)} · ${html(links.panels[n].tables.join(', '))}
        ${links.panels[n].reviews.length ? ' · 复核 ' + html(links.panels[n].reviews.join(', ')) : ''}</p>`).join(''))}
      ${step(4,delivered ? `<p>${html(state.delivery.delivery)}/source-data.xlsx</p>` : '<small>尚未交付当前版本</small>')}
      ${state.untracked_files.length ? `<details><summary>未登记文件 · ${state.untracked_files.length}</summary>
        <p>${html(state.untracked_files.join('、'))}</p></details>` : ''}
    </section><section class="card"><h2>整稿交付</h2>
      <ul>${check('样品一致性',ready)}${check('单位一致性',ready)}
        ${check('统计复核清空',!stats)}${check('无上游漂移',!data)}</ul>
      ${state.preflight_errors.map(e => `<p class="warning">${html(e)}</p>`).join('')}
      ${drift.map(d => `<p class="warning">${html(d.path ?? d.name)} · ${html(d.status)}</p>`).join('')}
      <button class="wide primary" data-action="deliver" ${disabled(!ready || data)}>生成并核验交付文件</button>
      <p class="muted">${delivered ? '已核验 ' + delivered + ' 张分图 · ' : ''}PDF · source-data.xlsx · trace.xlsx</p>
      <button class="wide" data-action="copy">${icon('copy')}复制 Illustrator 分图目录</button>
    </section></div>`
}

async function move(offset,target) {
  const name = selected()
  const grid = state.grid.map(g => ({...g,panels:g.panels.map(p => p.name)}))
  const from = grid.find(g => g.panels.includes(name)).panels
  const i = from.indexOf(name)
  from.splice(i,1)
  if (target) grid.find(g => g.id===target).panels.push(name)
  else from.splice(i+offset,0,name)
  const p = await api('grid',{grid})
  reviewId = p.proposal_id
  tab = 'reviews'
}
async function perform(action) {
  if (busy) return
  busy = true
  try {
    await action()
    await refresh()
  } catch (err) {
    notify(err.message)
    render()
  } finally {
    busy = false
  }
}
document.addEventListener('input',e => {
  if (e.target.id === 'note') drafts.set(selected(),e.target.value)
  if (e.target.id === 'reason') feedback.set(active().proposal_id,e.target.value)
})
document.addEventListener('submit',e => {
  e.preventDefault()
  const name = selected(), note = $('#note').value
  perform(async () => {
    await api('context',{selected_panel:name,note})
    drafts.delete(name)
    notify('批注已保存')
  })
})
document.addEventListener('change',e => {
  if (e.target.id==='transfer' && e.target.value) perform(() => move(0,e.target.value))
  if (e.target.id==='choose') {
    reviewId = e.target.value
    render()
    perform(() => api('context',{selected_proposal:reviewId}))
  }
})
document.addEventListener('click',e => {
  const button = e.target.closest('button')
  if (!button || !state || (busy && !button.dataset.mode)) return
  const {action,tab:target,mode:next,panel:name,sample} = button.dataset
  if (target || action==='review') {
    selectTab(target || 'reviews')
    if (tab==='reviews' && active()) perform(() => api('context',{selected_proposal:active().proposal_id}))
    return
  }
  if (next) {
    mode = next
    return render()
  }
  if (button.form) return
  perform(async () => {
    if (name) {
      await api('context',{selected_panel:name,selected_group:group(name).id,selected_sample:null})
      await refresh()
      $('#details')?.scrollIntoView({block:'nearest'})
    } else if (sample) {
      await api('context',{selected_sample:state.context.selected_sample===sample ? null : sample})
      tab = 'figures'
      window.scrollTo(0,0)
    } else if (action==='lock') {
      await api('lock',{panel:selected(),locked:!locked(selected())})
    } else if (action==='prev' || action==='next') {
      await move(action==='prev' ? -1 : 1)
    } else if (action==='all') {
      await api('context',{selected_panel:null})
    } else if (action==='accept' || action==='reject') {
      const key = active().proposal_id
      await api('proposal/'+key+'/'+action,{reason:$('#reason').value})
      feedback.delete(key)
      tab = 'figures'
      window.scrollTo(0,0)
      notify(action==='accept' ? '已采纳，工程已更新' : '已驳回方案')
    } else if (action==='deliver') {
      button.disabled = true
      button.textContent = '正在核验…'
      const result = await api('deliver',{})
      notify('已核验 ' + result.verified + ' 张分图')
      render()
    } else if (action==='copy') {
      await navigator.clipboard.writeText(state.delivery.verified ? state.delivery.delivery+'/figures' : state.figures_path)
      notify('已复制分图目录')
    }
  })
})
const events = new EventSource('/api/events')
events.onmessage = () => refresh().catch(err => notify(err.message))
events.onerror = () => notify('连接中断，正在重连…')
refresh().catch(err => notify(err.message))
