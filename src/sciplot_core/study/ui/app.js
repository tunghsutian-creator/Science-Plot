import { inspector, historyView } from './lineage.js'
import { connectPapers } from './switcher.js'
import { review } from './comparison.js'
import { showPins } from './pins.js'
import { showPhoto, zoom } from './viewer.js'
import { $, html, url, sizes, icon, paths } from './common.js'
import { panelsView, navigate } from './gallery.js'
const main = $('main')
const viewer = $('#viewer')
const systemTheme = matchMedia('(prefers-color-scheme: dark)')
const narrow = matchMedia('(max-width: 649px)')
let historical, state, timer, busy = false, refreshing = false, pending = false, composing = false, sequence = 0
let tab = 'figures', mode = 'both', reviewId, current
let layout = 'tiles', expanded = false, scope = 'all', query = '', collapsed = false, visible = [], slides = []
const flags = new Set()
const drafts = new Map(), feedback = new Map()
const disabled = flag => flag ? 'disabled' : ''
const locked = name => state.locked_panels.includes(name)
const note = name => state.context.panel_notes[name]?.trim() || ''
const pins = name => state.context.panel_pins[name] ?? []
const annotated = name => !!(note(name) || pins(name).length)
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
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...data,study_epoch:state.study_epoch})
  })
  const body = await res.json()
  if (!res.ok) throw new Error(body.message)
  return body
}
async function refresh() {
  const ticket = ++sequence
  const next = await api('state')
  if (state && state.study_epoch!==next.study_epoch) return location.reload()
  if (ticket !== sequence || JSON.stringify(state) === JSON.stringify(next)) return
  if (composing && !busy) {
    pending = true
    return
  }
  if (historical && (next.generation!==historical.info.generation ||
      !next.history.some(i=>i.id===historical.id))) historical = null
  state = next
  render()
}
function selectTab(next) {
  historical = null
  expanded = false
  tab = next
  render()
  window.scrollTo(0,0)
}
function render() {
  const field = document.activeElement
  const focus = field.dataset.panel
  const editing = field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement
  const {title,reviews} = state
  document.title = title + ' · SciPlot'
  $('#title').textContent = $('#title').title = title
  $('#count').hidden = !reviews.length
  $('#count').textContent = reviews.length
  $('#tools').hidden = tab !== 'figures'
  $('#tools').setAttribute('aria-expanded',expanded)
  $('#tools').classList.toggle('filtered',!!(query || flags.size || scope !== 'all'))
  document.querySelectorAll('[data-tab]').forEach(el => el.setAttribute('aria-pressed', el.dataset.tab === tab))
  const offset = $('.jumps')?.scrollLeft || 0
  if (tab==='figures') main.innerHTML = figures()
  if (tab==='reviews') main.innerHTML = review(active(),reviews,mode,narrow.matches,feedback)
  if (tab==='lineage') main.innerHTML = historical ? historyView(preview,historical) : inspector(state,swatches)
  if (offset && $('.jumps')) $('.jumps').scrollLeft = offset
  if (viewer.open) {
    slides = slides.filter(group)
    inspect()
  }
  if (focus) tileFor(focus)?.focus({preventScroll:true})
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
const tileFor = name => document.querySelector(`[data-panel="${CSS.escape(name)}"]`)
function matches(g, p) {
  if (flags.has('note') && !annotated(p.name) || flags.has('lock') && !locked(p.name)) return false
  const normalize = s => s.toLowerCase().replace(/\s+/g,'')
  return !query || normalize([g.title,g.id,p.name,p.rule_id,note(p.name),...pins(p.name).map(pin=>pin.text),...p.samples,
    ...p.samples.map(id => state.samples[id]?.label)].join(' ')).includes(normalize(query))
}
function gallery() {
  visible = []
  const items = [false,true].map(si => {
    if (scope !== 'all' && si !== (scope === 'si')) return ''
    const canFold = si && !query && !flags.size
    const fold = canFold && collapsed
    const groups = state.grid.map((g,i) => ({
      ...g, index:i, panels:isSI(g) === si ? g.panels.filter(p => matches(g,p)) : []
    })).filter(g => g.panels.length)
    if (!groups.length) return ''
    if (!fold) visible.push(...groups.flatMap(g => g.panels.map(p => p.name)))
    const toggle = canFold ? `<button data-action="fold" aria-expanded="${!fold}">
      补充材料 · SI ${icon(fold ? 'down' : 'up')}</button>` : ''
    return `<section class="group">${toggle}${fold ? '' : panelsView(groups,layout,state)}</section>`
  }).join('')
  if (!state.figure_count) return '<section class="empty">等待提交建图方案</section>'
  return items || '<section class="empty">没有匹配的分图 <button data-action="reset">清除筛选</button></section>'
}
function figures() {
  const todos = Object.keys(state.context.panel_notes).length + Object.values(state.context.panel_pins).flat().length
  const sample = state.context.selected_sample
  const filter = sample ? `<div class="row highlight-bar"><strong>关联样品 · ${html(state.samples[sample]?.label || sample)}</strong>
    <button data-sample="${html(sample)}">清除高亮 ${icon('cross')}</button></div>` : ''
  return `<div class="browse row">
    <div class="scope row layouts">
      ${[['tiles','gallery','平铺'],['sheet','sheet','整组校样']].map(([id,key,text]) =>
        `<button data-layout="${id}" aria-pressed="${id===layout}">${icon(key)}${text}</button>`).join('')}
    </div><div class="toolbar row ${expanded ? 'expanded glass' : ''}">
    <div class="scope">${Object.entries({all:'全部',body:'正文',si:'SI'}).map(([id,text]) =>
      `<button data-scope="${id}" aria-pressed="${scope===id}">${text}</button>`).join('')}</div>
    <div class="jumps">${state.grid.map((g,i) => !g.panels.length || isSI(g) && scope!=='si' || !isSI(g) && scope==='si' ? '' :
      `<button data-jump="${i}" title="${html(g.title)}">${html(label(g))}</button>`).join('')}</div>
    <div class="filters">
      <label class="search">${icon('search')}<input id="search" type="search" aria-label="搜索分图" placeholder="搜索分图" title="搜索分图（/）" value="${html(query)}"></label>
      ${['note','lock'].map(k => `<button data-flag="${k}" aria-pressed="${flags.has(k)}">${icon(k)}${k==='note' ? '待处理批注'+(todos?' '+todos:'') : '已锁定'}</button>`).join('')}
    </div></div></div>${filter}<div id="groups">${gallery()}</div>`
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
  $('aside').innerHTML = `<div class="row between">
    ${p.panel_size==='60x55'?'':`<span>${sizes(p.panel_size)} mm</span>`}
    <div class="row files"><a target="_blank" rel="noopener" href="/api/pdf/${url(name)}.pdf">PDF ${icon('open')}</a>
    <a href="/api/svg/${url(name)}.svg" download="${html(name)}.svg">SVG ${icon('download')}</a></div></div>
    ${swatches(p.samples)}
    <hr><button class="switch" data-action="lock" role="switch" aria-checked="${lock}">
      ${icon(lock ? 'lock' : 'unlock')}锁定定稿<i></i></button>
    <div class="row controls" role="group" aria-label="顺序">
      <button data-action="prev" ${disabled(blocked(i-1))}>${icon('left')}前移</button>
      <button data-action="next" ${disabled(blocked(i+1))}>后移${icon('right')}</button>
      <div class="select"><select id="transfer" aria-label="换图组" ${disabled(lock || state.grid.length<2)}>
        <option value="">换图组</option>${state.grid.filter(t => t !== g).map(t =>
          `<option value="${html(t.id)}">${html(t.title)}</option>`).join('')}</select>${icon('down')}</div>
    </div><hr>
    <div id="points"></div><form id="annotation">
      <textarea id="note" aria-label="分图批注" rows="2" placeholder="添加批注…" title="回车保存，Shift + 回车换行">${html(drafts.get(name) ?? note(name))}</textarea>
      <div class="row"><button type="button" data-action="clear" ${note(name) ? '' : 'hidden'}>清除</button>
      <button class="save">保存</button></div>
    </form>`
  showPins(name,pins(name),context)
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
  if (!state || $('#recent').matches(':popover-open') || e.isComposing || e.keyCode===229 || e.altKey || e.ctrlKey || e.metaKey) return
  const key = e.key.toLowerCase()
  if (key==='escape' && !viewer.open && expanded) $('#tools').click()
  if (e.target.id==='note' && key==='enter' && !e.shiftKey) {
    e.preventDefault()
    $('#annotation').requestSubmit()
  }
  if (tab!=='figures' || e.target.matches('textarea,input,select')) return
  if (viewer.open) {
    if (key==='l' && !e.repeat) $('[data-action=lock]').click()
    if (key==='n') { e.preventDefault(); $('#note').focus() }
    if (['arrowleft','arrowright'].includes(key)) {
      e.preventDefault()
      openPanel(slides[slides.indexOf(current) + (key==='arrowright' ? 1 : -1)])
    }
    return
  }
  if (key==='/') {
    e.preventDefault()
    if (!expanded && $('#tools').offsetWidth) $('#tools').click()
    $('#search').focus()
    return
  }
  const tile = e.target.closest('.tile')
  if (key.startsWith('arrow')) {
    e.preventDefault()
    navigate(tile,key)
    return
  }
  if (!tile && e.target.closest('button,a')) return
  const name = tile?.dataset.panel || (visible.includes(selected()) ? selected() : visible[0])
  if (!name || e.repeat) return
  if (key==='l') context({[locked(name) ? 'unlock' : 'lock']:name})
  if (['n',' ','enter'].includes(key)) {
    e.preventDefault()
    openPanel(name)
    if (key==='n') $('#note').focus()
  }
})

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
    if (done || 'lock' in data || 'unlock' in data || tab === 'lineage' || 'selected_sample' in data) render()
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
  if (input.id==='style-preset') perform(input,async()=>{
    const p=await api('theme',{theme:input.value,base_generation:state.generation})
    return ()=>choose(p.proposal_id)
  })
  if (input.id==='choose') choose(input.value)
})
document.addEventListener('click',e => {
  const button = e.target.closest('button')
  if (!button || !state || button.disabled) return
  const {action,tab:target,mode:next,panel:name,sample,flag,scope:area,jump,scale,undo} = button.dataset
  if (button.dataset.layout) {
    layout = button.dataset.layout
    return filter()
  }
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
  if (target==='reviews' || action==='review') {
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
  if (action==='reset' || jump || sample || action==='annotated') {
    scope = 'all'
    query = ''
    flags.clear()
    if (action==='annotated') {
      layout = 'tiles'
      flags.add('note')
      return selectTab('figures')
    }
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
  if (button.dataset.version) {
    const {version:id,diff:name} = button.dataset
    return perform(button,async () => {
      const info = await api(`history/${id}/diff/${url(name)}`)
      return () => {
        if (state.generation!==info.generation) return notify('工程已更新，请重新选择版本')
        historical = {id,name,info}
        render()
        window.scrollTo(0,0)
      }
    })
  }
  if (action==='back') {
    historical = null
    render()
    return $('#history').scrollIntoView()
  }
  if (action==='all') return context({selected_panel:null})
  if (button.dataset.reveal)
    return api('reveal',{target:button.dataset.reveal}).catch(err=>notify(err.message))
  if (action==='copy') {
    const path = state.delivery.verified ? state.delivery.delivery+'/figures' : state.figures_path
    return navigator.clipboard.writeText(path).then(() => notify('已复制分图目录')).catch(err => notify(err.message))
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
      const result = await api('proposal/'+key+'/'+action,{reason})
      feedback.delete(key)
      return () => {
        selectTab('figures')
        notify(action==='reject' ? '已驳回方案' : result.resolved_annotations ?
          `已采纳 · 已消解 ${result.resolved_annotations} 条批注` : '已采纳')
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
connectPapers(api,()=>state.project_file,()=>writes)
history.scrollRestoration = 'manual'
events.onmessage = e => {
  if (e.data==='switched') {
    events.close()
    location.reload()
  } else sync()
}
events.onerror = () => notify('连接中断，正在重连…')
