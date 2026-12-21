import {showPhoto, zoom} from './viewer.js'
const $ = selector => document.querySelector(selector)
const main = $('main')
const html = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]))
const url = encodeURIComponent
const sizes = s => s?.replace('x','×') ?? ''
const paths = {
  gallery:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  filter:'M3 7h11m5 0h2M3 17h3m5 0h10M19 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M11 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0',
  compare:'M12 2v20M8 5H3v14h5m8-14h5v14h-5', flow:'M8 16l3-3m2-2 3-3M8 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0M22 6a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
  moon:'M21 14A9 9 0 0 1 10 3a9 9 0 1 0 11 11Z',
  sun:'M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1',
  layers:'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  note:'M21 11.5a9 8.5 0 0 1-12 8L4 21l1.4-4A9 8.5 0 1 1 21 11.5Z',
  search:'M17.5 10.5a7 7 0 1 1-14 0 7 7 0 1 1 14 0M16 16l5 5',
  history:'M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v6l3 2',
  prev:'M15 5l-7 7 7 7', down:'M5 9l7 7 7-7', up:'M5 15l7-7 7 7',
  slide:'M10 8l-4 4 4 4m4-8 4 4-4 4',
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
const viewer = $('#viewer')
const systemTheme = matchMedia('(prefers-color-scheme: dark)')
const narrow = matchMedia('(max-width: 649px)')
const sampleIds = reference => Object.keys(state.samples).filter(id => (state.samples[id].role==='reference')===reference)
let state, timer, busy = false, refreshing = false, pending = false, composing = false, sequence = 0
let tab = 'figures', mode = 'both', reviewId, current
let expanded = false, scope = 'all', query = '', collapsed = false, visible = [], slides = []
const flags = new Set()
const drafts = new Map(), feedback = new Map(), splits = new Map()
const disabled = flag => flag ? 'disabled' : ''
const locked = name => state.locked_panels.includes(name)
const note = name => state.context.panel_notes[name]?.trim() || ''
const selected = () => state.context.selected_panel
const group = name => state.grid.find(g => g.panels.some(p => p.name === name))
const active = () => state.reviews.find(p => p.proposal_id === reviewId) ?? state.reviews[0]
const isSI = g => /^(si($|[\s_.\d-])|s\d|fig(?:ure)?\s*s\d|supplement|supporting|补充|附图)/i.test(g.id) ||
  /^(si\b|supplement|supporting|补充|附图)/i.test(g.title)
const label = g => g.id.replace(/^fig(?:ure)?\s*(\d+)$/i,'Fig $1')
const preview = (name, kind = 'preview') => `/api/${kind}/${url(name)}.png?v=${state.generation}`

for (const b of document.querySelectorAll('[data-icon]')) b.insertAdjacentHTML('afterbegin', icon(b.dataset.icon))
function theme(value) {
  const dark = (value || (systemTheme.matches ? 'dark' : 'light')) === 'dark'
  document.documentElement.dataset.theme = dark ? 'dark' : 'light'
  $('#theme').innerHTML = icon(dark ? 'sun' : 'moon')
  $('#theme').title = dark ? '切换为浅色' : '切换为暗色'
}
theme(localStorage.getItem('sciplot-theme'))
systemTheme.onchange = () => theme(localStorage.getItem('sciplot-theme'))
$('#theme').onclick = () => {
  const value = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'
  localStorage.setItem('sciplot-theme',value)
  theme(value)
}
$('#tools').onclick = () => {
  expanded = !expanded
  render()
  if (expanded) {
    window.scrollTo(0,0)
    $('#search').focus({preventScroll:true})
  }
}
narrow.onchange = () => { if (tab === 'reviews') render() }
new ResizeObserver(([entry]) => {
  document.documentElement.style.setProperty('--header', entry.target.offsetHeight + 'px')
}).observe($('header'))
function notify(message) {
  const box = $('#toast'), host = viewer.open ? viewer : document.body
  host.append(box)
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
  if (ticket !== sequence || JSON.stringify(state) === JSON.stringify(next)) return
  if (composing && !busy) {
    pending = true
    return
  }
  state = next
  render()
}
function selectTab(next) {
  expanded = false
  tab = next
  render()
  window.scrollTo(0,0)
}
function render() {
  const field = document.activeElement
  const editing = field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement
  const {title,figure_count,drift,reviews,preflight_errors,delivery} = state
  const problems = drift.length + preflight_errors.length
  const verified = delivery.verified && !problems
  document.title = title + ' · SciPlot'
  $('#title').textContent = $('#title').title = title
  $('#summary').innerHTML = `<span>${figure_count} 张分图</span><span>${sampleIds(false).length} 个配方</span>
    <span class="${problems ? 'danger' : figure_count ? 'good' : ''}">
      ${problems ? problems + ' 项待复核' : !figure_count ? '待建图' : icon('tick') + (verified ? '已核验' : '预检通过')}</span>`
  $('#count').hidden = !reviews.length
  $('#count').textContent = reviews.length
  $('#tools').hidden = tab !== 'figures'
  $('#tools').setAttribute('aria-expanded',expanded)
  $('#tools').classList.toggle('filtered',!!(query || flags.size || scope !== 'all'))
  document.querySelectorAll('[data-tab]').forEach(el => el.setAttribute('aria-pressed', el.dataset.tab === tab))
  const offset = $('.jumps')?.scrollLeft || 0
  main.innerHTML = ({figures, reviews:review, lineage})[tab]()
  if (offset && $('.jumps')) $('.jumps').scrollLeft = offset
  if (viewer.open) {
    slides = slides.filter(group)
    inspect()
  }
  const next = editing && document.getElementById(field.id)
  if (next && next.selectionStart !== null) {
    next.focus({preventScroll:true})
    next.setSelectionRange(field.selectionStart,field.selectionEnd)
  }
}
function swatches(ids, counts = false) {
  return `<div class="row samples">${ids.map(id => {
    const s = state.samples[id] || {}
    const palette = counts ? s.used_colors : state.lineage.panels[current].colors[id]
    const entries = Object.entries(palette || {})
    if (!entries.length) entries.push(['',s.color])
    const colors = entries.map(([label,value]) => {
      const color = /^#[0-9a-f]{6}$/i.test(value) ? value : 'currentColor'
      return icon(s.marker === 'cross' ? 'times' : Object.hasOwn(paths,s.marker) ? s.marker : 'line',color) + html(label)
    }).join(' ')
    return `<button data-sample="${html(id)}" aria-pressed="${id === state.context.selected_sample}">
      ${colors} ${html(s.label || id)}
      ${counts ? `<small>${s.count} 张</small>` : ''}</button>`
  }).join('')}</div>`
}
function tile(p,g,anchor) {
  const name = p.name
  const highlight = p.samples.includes(state.context.selected_sample)
  const status = locked(name) ? '定稿' : {stale:'待刷新',statistics_pending:'待复核'}[p.status] || '正常'
  const [w,h] = p.panel_size.split('x')
  const message = note(name)
  const badge = locked(name) ? icon('lock') : `<i class="dot ${status === '正常' ? 'good' : 'danger'}"></i>`
  return `<button class="tile ${highlight ? 'highlight' : ''}" data-panel="${html(name)}" ${anchor}
      aria-label="${html(name)} · ${status}${message ? ' · 有批注' : ''}" style="--span:${p.span}">
    <img loading="lazy" width="${w*10}" height="${h*10}" alt="" draggable="false" src="${preview(name)}">
    <span class="caption row"><b>${html(name)}</b>
      <small class="group-name">${html(g.title)}</small>
      <span class="badges row">${message ? `<span title="${html(message)}">${icon('note')}</span>` : ''}
        <span title="${status}">${badge}</span></span>
      <small>${sizes(p.panel_size)} mm</small></span></button>`
}
function matches(g, p) {
  if (flags.has('note') && !note(p.name) || flags.has('lock') && !locked(p.name)) return false
  const normalize = s => s.toLowerCase().replace(/\s+/g,'')
  return !query || normalize([g.title,g.id,p.name,p.rule_id,note(p.name),...p.samples,
    ...p.samples.map(id => state.samples[id]?.label)].join(' ')).includes(normalize(query))
}
function gallery() {
  visible = []
  let first = true
  const items = [false,true].map(si => {
    if (scope !== 'all' && si !== (scope === 'si')) return ''
    const fold = si && collapsed && !query && !flags.size
    let count = 0
    const cells = state.grid.map((g,i) => {
      if (isSI(g) !== si) return ''
      const panels = g.panels.filter(p => matches(g,p))
      count += panels.length
      if (!fold) visible.push(...panels.map(p => p.name))
      return panels.map((p,j) => tile(p,g,j ? '' : `id="g${i}"`)).join('')
    }).join('')
    if (!count) return ''
    const summary = first ? `<span class="compact-meta row">${$('#summary').innerHTML}</span>` : ''
    first = false
    return `<section class="group">
      <div class="row heading"><h2>${si ? '补充材料 · SI' : '正文'}</h2><small>${count} 张</small>${summary}
        ${si && !query && !flags.size ? `<button data-action="fold" aria-expanded="${!fold}">
          ${fold ? '展开 SI' : '折叠 SI'} ${icon(fold ? 'down' : 'up')}</button>` : ''}
      </div>${fold ? '' : `<div class="grid">${cells}</div>`}</section>`
  }).join('')
  if (!state.figure_count) return '<section class="empty">等待提交建图方案</section>'
  return items || '<section class="empty">没有匹配的分图 <button data-action="reset">清除筛选</button></section>'
}
function figures() {
  const sample = state.context.selected_sample
  const filter = sample ? `<div class="row highlight-bar"><strong>关联样品 · ${html(state.samples[sample]?.label || sample)}</strong>
    <button data-sample="${html(sample)}">清除高亮 ${icon('cross')}</button></div>` : ''
  return `<div class="toolbar row ${expanded ? 'expanded glass' : ''}">
    <div class="scope">${Object.entries({all:'全部',body:'正文',si:'SI'}).map(([id,text]) =>
      `<button data-scope="${id}" aria-pressed="${scope===id}">${text}</button>`).join('')}</div>
    <div class="jumps">${state.grid.map((g,i) => !g.panels.length || isSI(g) && scope!=='si' || !isSI(g) && scope==='si' ? '' :
      `<button data-jump="${i}" title="${html(g.title)}">${html(label(g))}</button>`).join('')}</div>
    <div class="filters">
      <label class="search">${icon('search')}<input id="search" type="search" aria-label="搜索分图" placeholder="搜索分图" value="${html(query)}"></label>
      ${['note','lock'].map(k => `<button data-flag="${k}" aria-pressed="${flags.has(k)}">${icon(k)}${k==='note' ? '有批注' : '已锁定'}</button>`).join('')}
    </div></div>${filter}<div id="groups">${gallery()}</div>`
}

function inspect() {
  const name = current, g = group(name)
  if (!g) return viewer.close()
  const lock = locked(name), i = g.panels.findIndex(p => p.name===name), p = g.panels[i]
  const blocked = j => lock || !g.panels[j] || locked(g.panels[j].name)
  const index = slides.indexOf(name)
  $('#position').textContent = `${index + 1}/${slides.length}`
  $('[data-action="previous"]').disabled = index <= 0
  $('[data-action="following"]').disabled = index === slides.length-1
  $('#panel-title').textContent = name
  showPhoto(name, preview(name,'detail'), preview(name), notify)
  $('aside').innerHTML = `<div class="row between"><h3>分图信息</h3>
    <a target="_blank" rel="noopener" href="/api/pdf/${url(name)}.pdf">矢量 PDF ${icon('open')}</a></div>
    <dl><dt>绘图规则</dt><dd>${html(p.rule_id)}</dd><dt>物理尺寸</dt><dd>${sizes(p.panel_size)} mm</dd></dl>
    ${p.samples.length ? `<h3>样品色板</h3>${swatches(p.samples)}` : ''}
    <hr><button class="switch" data-action="lock" role="switch" aria-checked="${lock}">
      ${icon(lock ? 'lock' : 'unlock')}锁定定稿<i></i></button>
    <h3 class="order">顺序</h3><div class="row controls" role="group" aria-label="顺序">
      <button data-action="prev" ${disabled(blocked(i-1))}>${icon('left')}前移</button>
      <button data-action="next" ${disabled(blocked(i+1))}>后移${icon('right')}</button>
      <div class="select"><select id="transfer" aria-label="换图组" ${disabled(lock || state.grid.length<2)}>
        <option value="">换图组</option>${state.grid.filter(t => t !== g).map(t =>
          `<option value="${html(t.id)}">${html(label(t))} · ${html(t.title)}</option>`).join('')}</select>${icon('down')}</div>
    </div><hr>
    <form id="annotation"><div class="row between"><label for="note">批注</label>
      ${note(name) ? '<button type="button" data-action="clear">清除批注</button>' : ''}</div>
      <textarea id="note" rows="2" placeholder="写下希望 AI 调整的细节…">${html(drafts.get(name) ?? note(name))}</textarea>
      <div class="row between"><small>回车保存，Shift + 回车换行</small><button class="save">保存</button></div>
    </form>`
}
function openPanel(name) {
  if (!name || !group(name)) return
  if (!viewer.open) {
    slides = visible.slice()
    viewer.showModal()
    zoom(1)
  }
  current = name
  inspect()
  $('aside').scrollTop = 0
  $('.workspace').scrollTop = 0
  if (selected() !== name || currentWrite) context({selected_panel:name,selected_group:group(name).id})
}
viewer.onclose = () => {
  if (!viewer.open) {
    document.querySelector(`[data-panel="${CSS.escape(current)}"]`)?.focus({preventScroll:true})
    current = null
  }
}
viewer.onclick = e => { if (e.target === viewer) viewer.close() }
document.addEventListener('keydown', e => {
  if (!viewer.open && expanded && e.key === 'Escape' && !e.isComposing) $('#tools').click()
  if (!viewer.open || e.isComposing || e.keyCode === 229 || e.altKey || e.ctrlKey || e.metaKey) return
  if (e.target.id === 'note' && e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    $('#annotation').requestSubmit()
  }
  if (e.target.matches('textarea, input, select')) return
  if (['ArrowLeft','ArrowRight'].includes(e.key)) {
    e.preventDefault()
    openPanel(slides[slides.indexOf(current) + (e.key === 'ArrowRight' ? 1 : -1)])
  }
})

const aligned = info => info.before_size && info.before_size === info.after_size
function differences(info) {
  const names = {'panel.size':'物理尺寸', 'panel.reference_lines':'参考线', 'legend.visible':'图例可见',
    'legend.location':'图例位置','legend.columns':'图例列数','x.range':'X 轴范围','y.range':'Y 轴范围',
    line_width_pt:'线宽 (pt)',line_color:'线条颜色',marker_size_pt:'标记半径 (pt)',label:'标签',n:'数据点数'}
  const format = v => {
    if (Array.isArray(v)) return v.map(format).join(' · ') || '无'
    if (v && typeof v==='object') {
      const keys = {axis:'方向',value:'位置',line_style:'线型',line_color:'颜色',line_width_pt:'线宽 (pt)'}
      const styles = {dashed:'虚线',solid:'实线',dotted:'点线'}
      return Object.entries(v).map(([k,x]) =>
        `<span>${html(keys[k] ?? k)} ${format(k==='line_style' ? styles[x] ?? x : x)}</span>`).join(' ')
    }
    if (/^#[0-9a-f]{6}$/i.test(v)) return `<i class="color" style="background:${html(v)}"></i>${v}`
    return html(v ?? '默认')
  }
  const changes = info.changes.map(({field,before,after}) => {
    const parts = field.split('.')
    const name = names[field] || (names[parts.at(-1)] ? parts[0].toUpperCase()+' · '+names[parts.at(-1)] : field)
    return `<li><div title="${html(field)}">${html(name)}</div>
      <div class="values"><del>${format(before)}</del>${icon('right')}<ins>${format(after)}</ins></div></li>`
  }).join('')
  return changes ? `<details class="card parameters" ${info.before_size ? 'open' : ''}>
    <summary>参数变化 · ${info.changes.length} 项</summary><ul class="change">${changes}</ul></details>` : ''
}
function comparison(p, name, info) {
  const width = side => parseInt(info[side + '_size']) || 60
  const largest = Math.max(width('before'),width('after'))
  const image = (side,caption) => `<img draggable="false" alt="${html(name)} ${caption}"
    src="/api/proposal/${p.proposal_id}/${side}/${url(name)}.png">`
  const view = side => {
    const size = info[side + '_size']
    const caption = side === 'before' ? '当前版' : '新方案'
    return `<figure style="--ratio:${width(side)/largest}"><figcaption>${caption} · ${size ? sizes(size) + ' mm' :
      side === 'before' ? '新增分图' : '移除分图'}</figcaption>${size ? image(side,caption) : ''}</figure>`
  }
  const kind = !info.after_size ? '移除分图' : !info.before_size ? '新增分图' :
    info.change_kinds.includes('source') ? '含数据更新' : '仅样式'
  const layout = mode === 'curtain' && !aligned(info) ? 'both' : mode
  const key = p.proposal_id + name, value = splits.get(key) ?? 50
  const curtain = () => `<figure><figcaption class="row between">当前版<small>${sizes(info.before_size)} mm</small>新方案</figcaption>
    <div class="wipe" style="--split:${value}%">
      ${image('after','新方案')}${image('before','当前版')}
      <i><span class="glass">${icon('slide')}</span></i>
      <input type="range" min="0" max="100" step="0.1" value="${value}" data-split="${html(key)}"
        aria-label="${html(name)} 卷帘分割位置">
    </div></figure>`
  return `<section><div class="row"><h3>${html(name)}</h3>
    <small class="tag ${!info.after_size ? 'danger' : ''}">${kind}</small>
    ${layout !== mode ? '<small>尺寸不同，已切换双图</small>' : ''}</div>
    <div class="proof ${layout}"><div class="compare ${layout}" style="--pair:${width('before')}fr ${width('after')}fr">
      ${layout==='curtain' ? curtain() : (layout==='both' ? ['before','after'] : [layout]).map(view).join('')}
    </div>${differences(info)}</div></section>`
}
function review() {
  const p = active()
  if (!p) return '<section class="empty">暂无待审方案</section>'
  const groupList = grid => grid.map(g => `<p>${html(g.title)} · ${html(g.panels.join(' / ') || '空')}</p>`).join('')
  const items = Object.entries(p.panels)
  const canSlide = items.some(([,item]) => aligned(item))
  const modes = {before:'当前版',after:'新方案',both:narrow.matches?'上下对比':'并排对比',curtain:'卷帘对比'}
  if (!canSlide && mode==='curtain') mode = 'both'
  const toggle = `<div class="segment glass row">${Object.entries(modes).map(([k,v]) =>
    `<button data-mode="${k}" aria-pressed="${mode===k}" ${k==='curtain' && !canSlide ?
      'disabled title="仅适用于新旧尺寸相同的分图"' : ''}>${v}</button>`).join('')}</div>`
  return `<section class="review">
    ${state.reviews.length>1 ? `<div class="select"><select id="choose" aria-label="待审方案">${state.reviews.map(q =>
      `<option value="${q.proposal_id}" ${q===p ? 'selected' : ''}>${html(q.agent)} · ${html(q.title)}</option>`).join('')}</select>${icon('down')}</div>` : ''}
    <div class="row between review-top"><div><h2>${html(p.title)}</h2>
      <p class="muted">${html(p.agent)} · ${items.length ? items.length+' 张分图' : '图组排布'}</p></div>
      ${items.length ? toggle : ''}</div>
    ${p.note ? `<p>${html(p.note)}</p>` : ''}
    ${p.warnings.map(w => `<p class="warning">${html(w.message ?? JSON.stringify(w))}</p>`).join('')}
    ${p.stale ? '<p class="danger">工程已更新，请基于最新版本重新提交。</p>' : ''}
    ${p.before_grid ? `<section class="columns"><div class="card"><h3>当前图组</h3>${groupList(p.before_grid)}</div>
      <div class="card"><h3>新图组</h3>${groupList(p.grid)}</div></section>` : ''}
    ${items.map(([n,item]) => comparison(p,n,item)).join('')}
    <div class="footer glass"><input id="reason" aria-label="驳回意见" placeholder="驳回意见（可选）" value="${html(feedback.get(p.proposal_id))}">
      <div class="row controls"><button class="reject" data-action="reject">${icon('cross')}驳回</button>
      <button class="primary" data-action="accept" ${disabled(p.stale)}>${icon('tick')}采纳</button></div></div>
  </section>`
}
function historyList() {
  const time = new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
  const rows = state.history.map(item => `<li>
    <time title="${html(item.created_at)}">${time.format(new Date(item.created_at))}</time>
    <div><b>${html(item.title)}</b><small>${html(item.panels.join('、') || '图组排布')}</small></div>
    <button data-undo="${item.id}">${icon('history')}生成回退提案</button></li>`).join('')
  return `<section class="card history" id="history"><h2>历史回退</h2>
    <p class="muted">回退会撤销这次及之后的工程修改，采纳后生效。保留最近 15 条。</p>
    ${rows ? `<ul>${rows}</ul>` : '<p class="muted">首次采纳对现有工程的修改后，这里会显示回退入口。</p>'}</section>`
}
function lineage() {
  const links = state.lineage, drift = state.drift
  const focus = links.panels[selected()]
  const names = focus ? [selected()] : Object.keys(links.panels)
  const steps = ['原始文件','处理脚本','标准表','受管分图','投稿源数据']
  function step(i,rows) {
    const many = rows.length > 2
    return `<div class="track"><b>${i+1}</b><details ${rows.length && !many ? 'open' : ''}>
      <summary>${steps[i]}${many ? ' · '+rows.length+' 项' : ''}</summary>
      ${rows.join('') || '<small>尚未登记</small>'}</details></div>`
  }
  function files(type,i) {
    const keys = focus ? focus[type] : Object.keys(links[type])
    return step(i,keys.map(k => {
      const f = links[type][k]
      const changed = drift.find(d => d.path === f.path)
      return `<p>${html(k)} · ${html(f.path)}
        ${f.inputs ? `<small>${html(f.inputs.join(' + '))} ${icon('right')} ${html(f.outputs.join(', '))}</small>` : ''}
        <code class="${changed ? 'warning' : 'good'}" title="${f.sha256}">SHA-256 ${f.sha256.slice(0,12)} · ${changed ? '已变更' : '一致'}</code></p>`
    }))
  }
  const stats = drift.some(d => d.code==='statistics_pending')
  const data = drift.some(d => d.code!=='statistics_pending')
  const ready = state.figure_count && !stats && !state.preflight_errors.length
  const check = (text,ok) => `<li class="row between">${text} ${ok ? `<span class="good">${icon('tick')} 通过</span>` :
    '<span class="warning">待核验</span>'}</li>`
  const delivered = state.delivery.verified
  const palette = (reference,title) => {
    const ids = sampleIds(reference)
    return ids.length ? `<h3>${title}</h3>${swatches(ids,true)}` : ''
  }
  return `<div class="row between page-title"><h2>血缘与交付</h2>
    <a href="#history">${icon('history')}历史回退</a></div>
    <section class="card palette"><details ${Object.keys(state.samples).length <= 8 ? 'open' : ''}>
    <summary>样品色板 · ${sampleIds(false).length} 个配方 · ${sampleIds(true).length} 个对照</summary>
    ${palette(false,'实验配方')}${palette(true,'文献对照')}</details></section>
    <div class="columns"><section class="card">
      <div class="row between"><h2>数据血缘 · ${html(focus ? selected() : '全稿')}</h2>
        ${focus ? '<button data-action="all">查看全稿</button>' : ''}</div>
      ${files('raw',0)}${files('scripts',1)}${files('tables',2)}
      ${step(3,names.map(n => `<p>${html(n)} · ${html(links.panels[n].tables.join(', '))}
        ${links.panels[n].reviews.length ? ' · 复核 ' + html(links.panels[n].reviews.join(', ')) : ''}</p>`))}
      ${step(4,[delivered ? `<p>${html(state.delivery.delivery)}/source-data.xlsx</p>` : '<small>尚未交付当前版本</small>'])}
      ${state.untracked_files.length ? `<details><summary>未登记文件 · ${state.untracked_files.length}</summary>
        <p>${html(state.untracked_files.join('、'))}</p></details>` : ''}
    </section><section class="card"><h2>整稿交付</h2>
      <ul>${check('样品一致性',ready)}${check('单位一致性',ready)}
        ${check('统计复核清空',!stats)}${check('无上游漂移',!data)}</ul>
      ${state.preflight_errors.map(e => `<p class="warning">${html(e)}</p>`).join('')}
      ${drift.map(d => `<p class="warning">${html(d.path ?? d.name)} · ${html(d.status)}</p>`).join('')}
      <button class="wide save" data-action="deliver" ${disabled(!ready || data)}>生成并核验交付文件</button>
      <p class="muted">${delivered ? '已核验 ' + delivered + ' 张分图 · ' : ''}PDF · source-data.xlsx · trace.xlsx</p>
      <button class="wide" data-action="copy">${icon('copy')}复制 Illustrator 分图目录</button>
    </section></div>${historyList()}`
}

// Preserve the order of selections and writes during rapid keyboard navigation.
let writes = Promise.resolve(), currentWrite = 0
function context(data, done) {
  currentWrite++
  writes = writes.then(async () => {
    const result = await api('context', data)
    // An older, slower paper preflight must not undo a freshly saved edit.
    if (refreshing && !busy) {
      sequence++
      pending = true
    }
    done?.()
    state.context = result.context
    state.locked_panels = result.locked_panels
    if (done || tab === 'lineage' || 'selected_sample' in data) render()
  }).catch(err => {
    notify(err.message)
    render()
  }).finally(() => currentWrite--)
}
function saveNote(text) {
  const name = current, draft = drafts.get(name)
  context({selected_panel:name,note:text}, () => {
    if (drafts.get(name) === draft) drafts.delete(name)
    notify(text ? '批注已保存' : '批注已清除')
  })
}
async function move(name,offset,target) {
  const grid = state.grid.map(g => ({...g,panels:g.panels.map(p => p.name)}))
  const from = grid.find(g => g.panels.includes(name)).panels
  const i = from.indexOf(name)
  from.splice(i,1)
  if (target) grid.find(g => g.id===target).panels.push(name)
  else from.splice(i+offset,0,name)
  return api('grid',{grid,base_generation:state.generation,base_grid_hash:state.grid_hash})
}
function choose(key) {
  reviewId = key
  mode = 'both'
  if (viewer.open) viewer.close()
  selectTab('reviews')
  if (key && state.context.selected_proposal !== key) context({selected_proposal:key})
}
async function perform(button, run) {
  if (busy) return
  busy = true
  sequence++
  button.disabled = true
  try {
    await writes
    const after = await run()
    pending = false
    await refresh()
    after?.()
  } catch (err) {
    notify(err.message)
    render()
  } finally {
    busy = false
    button.disabled = false
    if (pending) sync()
  }
}
function filter() {
  render()
  window.scrollTo(0,0)
}
function search(field) {
  query = field.value
  $('#tools').classList.toggle('filtered',!!(query || flags.size || scope !== 'all'))
  $('#groups').innerHTML = gallery()
  window.scrollTo(0,0)
}
document.addEventListener('input',e => {
  const input = e.target
  if (input.id === 'search' && !e.isComposing) search(input)
  if (input.id === 'note') drafts.set(current,input.value)
  if (input.id === 'reason') feedback.set(active().proposal_id,input.value)
  if (input.dataset.split) {
    splits.set(input.dataset.split,input.value)
    input.parentElement.style.setProperty('--split',input.value+'%')
  }
})
// A proposal arriving over SSE must not replace the active IME editor.
document.addEventListener('compositionstart',() => { composing = true })
document.addEventListener('compositionend',e => {
  composing = false
  if (e.target.id === 'search') search(e.target)
  if (pending) sync()
})
document.addEventListener('submit',e => {
  e.preventDefault()
  if (e.target.id === 'annotation') saveNote($('#note').value.trim())
})
document.addEventListener('change',e => {
  const input = e.target, panel = current
  if (input.id==='transfer' && input.value) perform(input,async () => {
    const p = await move(panel,0,input.value)
    return () => choose(p.proposal_id)
  })
  if (input.id==='choose') choose(input.value)
})
document.addEventListener('click',e => {
  const button = e.target.closest('button')
  if (!button || !state || button.disabled) return
  const {action,tab:target,mode:next,panel:name,sample,flag,scope:area,jump,scale,undo} = button.dataset
  if (name) return openPanel(name)
  if (scale) return zoom(Number(scale))
  if (action==='close') return viewer.close()
  if (action==='previous' || action==='following')
    return openPanel(slides[slides.indexOf(current) + (action==='previous' ? -1 : 1)])
  if (action==='clear') return saveNote('')
  if (action==='lock') {
    const panel = current, unlock = button.getAttribute('aria-checked')==='true'
    button.disabled = true
    return context({[unlock ? 'unlock' : 'lock']:panel}, () => notify(unlock ? '已解除定稿' : '已锁定定稿'))
  }
  if (target==='reviews') {
    reviewId = active()?.proposal_id
    return selectTab('reviews')
  }
  if (target) return selectTab(target)
  if (next) {
    mode = next
    return render()
  }
  if (area) {
    scope = area
    if (area === 'si') collapsed = false
    return filter()
  }
  if (flag) {
    if (flags.has(flag)) flags.delete(flag)
    else flags.add(flag)
    return filter()
  }
  if (action==='reset' || jump || sample) {
    scope = 'all'
    query = ''
    flags.clear()
    if (sample) {
      if (viewer.open) viewer.close()
      collapsed = false
      tab = 'figures'
      context({selected_sample:state.context.selected_sample===sample ? null : sample})
    }
    if (jump) {
      if (isSI(state.grid[jump])) collapsed = false
      expanded = false
      render()
      const tile = $('#g'+jump)
      tile?.scrollIntoView()
      tile?.focus({preventScroll:true})
      if (tile && !matchMedia('(prefers-reduced-motion: reduce)').matches)
        tile.animate([{opacity:.5},{opacity:1}],{duration:320})
    } else filter()
    return
  }
  if (action==='fold') {
    collapsed = !collapsed
    $('#groups').innerHTML = gallery()
    return
  }
  if (action==='all') return context({selected_panel:null})
  if (action==='copy') {
    const path = state.delivery.verified ? state.delivery.delivery+'/figures' : state.figures_path
    return navigator.clipboard.writeText(path).then(() => notify('已复制分图目录')).catch(() => notify(path))
  }
  if (button.form || !action && !undo) return
  if (undo || action==='prev' || action==='next') {
    const panel = current
    if (busy) return
    button.textContent = '生成中…'
    return perform(button,async () => {
      const p = undo ? await api('history/'+undo+'/rollback',{base_generation:state.generation,base_grid_hash:state.grid_hash})
        : await move(panel,action==='prev' ? -1 : 1)
      return () => choose(p.proposal_id)
    })
  }
  if (action==='accept' || action==='reject') {
    const key = active().proposal_id, reason = $('#reason').value
    return perform(button,async () => {
      await api('proposal/'+key+'/'+action,{reason})
      feedback.delete(key)
      return () => {
        selectTab('figures')
        notify(action==='accept' ? '已采纳，工程已更新' : '已驳回方案')
      }
    })
  }
  if (action==='deliver') perform(button,async () => {
    button.textContent = '正在核验…'
    const result = await api('deliver',{})
    return () => notify('已核验 ' + result.verified + ' 张分图')
  })
})
// Do not let a redundant SSE read race the state read following a decision.
async function sync() {
  pending = true
  if (busy || refreshing) return
  refreshing = true
  try {
    while (pending && !busy && !composing) {
      pending = false
      await refresh()
    }
  } catch (err) {
    notify(err.message)
  } finally {
    refreshing = false
  }
}
const events = new EventSource('/api/events')
events.onmessage = sync
events.onerror = () => notify('连接中断，正在重连…')
