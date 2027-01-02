import { t } from './i18n.js'
const $ = selector => document.querySelector(selector)
const html = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]))
const url = encodeURIComponent
const naturalPanel = new Intl.Collator('en',{numeric:true,sensitivity:'base'}).compare
const panelName = panel => typeof panel==='string' ? panel : panel.name

// Keep authored groups and plate slots in order. The two initial bins only
// collect incoming panels, so their display order need not be the write order.
export function displayGrid(grid){
  const initial=grid.length===2 && grid[0].id==='Fig1' && grid[0].title==='Figure 1' &&
    grid[1].id==='SI' && grid[1].title==='Supporting Information'
  return grid.map(g=>initial&&!g.plate&&!g.section ?
    {...g,panels:[...g.panels].sort((a,b)=>naturalPanel(panelName(a),panelName(b)))} : g)
}
export function renewalMessage(result){
  const detail=result.renewal_details?.find(r=>r.differences)?.differences[0]
  const summary=t('已采纳，其他提案未能更新')
  if(!detail)return summary
  const values=Object.entries(detail.fields).map(([field,v])=>
    field+' '+JSON.stringify(v.existing)+' / '+JSON.stringify(v.candidate))
  return [summary,detail.sample_id,detail.existing_panels.join(', ')+' / '+detail.candidate_panels.join(', '),
    values.join(', '),t('请核对样品身份和条件，同一样品请复用全稿档案。')].join(' · ')
}

export function reviewNames(review,state){
  const remaining=new Set(Object.keys(review.panels))
  const groups=displayGrid(review.grid??state.grid)
  const names=groups.flatMap(g=>g.panels.map(panelName)).filter(n=>remaining.delete(n))
  return names.concat([...remaining].sort(naturalPanel))
}
const sizes = s => s?.replace('x','×') ?? ''
const paths = {
  more:'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M8 12h.2m3.8 0h.2m3.8 0h.2',
  undo:'M9 5 3 11l6 6M3 11h11a6 6 0 0 1 6 6v2',
  add:'M12 5v14M5 12h14',
  split:'M3 4h18v16H3zM12 4v3m0 4v2m0 4v3',
  external:'M3 4h18v16H3zM3 16l6-6 5 5 3-3 4 4M16 8h.1',
  trash:'M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7',
  send:'M12 20V4m-6 6 6-6 6 6',
  view:'M2 12Q12 -3 22 12Q12 27 2 12ZM16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
  pin:'M12 22v-6m-6-1 2-5V5L6 3h12l-2 2v5l2 5z',
  sheet:'M4 3h16v18H4zM4 12h16M12 3v9M10 12v9M16 12v9',
  gallery:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  filter:'M3 7h11m5 0h2M3 17h3m5 0h10M19 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M11 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0',
  compare:'M12 2v20M8 5H3v14h5m8-14h5v14h-5',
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
  next:'M9 5l7 7-7 7', right:'M5 12h14m-6-6 6 6-6 6',
  tick:'M4 12l5 5L20 6',
  cross:'M6 6l12 12M18 6 6 18'
}
function icon(key) {
  return `<svg aria-hidden="true" viewBox="0 0 24 24" stroke-linecap="round" stroke-linejoin="round"
    stroke="currentColor" stroke-width="1.9" fill="none">
    <path d="${paths[key]}"/></svg>`
}
export { $, html, url, sizes, icon }

// The introduction occupies its own row. Later visits use a non-modal popover.
export function quickGuide(){
  const toggle=$('#guide-toggle'), guide=$('#quick-guide')
  const key='sciplot-quick-guide-v1'
  let intro=true
  try {
    intro=localStorage.getItem(key)!=='seen'
    if(intro)localStorage.setItem(key,'seen')
  } catch { /* Some embedded hosts disable storage. Keep the guide usable. */ }
  function renderGuide(){
    const items=[
      ['compare',t('审定提案'),t('点击候选图放大核查。确认后点「采纳」，将 PDF、分层 SVG 和 300 dpi PNG 写入 figures/。')],
      ['pin',t('圈出修改处'),t('点击添加 Pin，拖动至少 5 像素画 Box-Pin。选「保存并复制返修指令」，粘回对话。')],
      ['search',t('直接核数'),t('灯箱悬停读冻结值和试样卡，按住 Shift 拖尺量间距与差值。无需 AI Token。')],
      ['sheet',t('拼版与投稿'),t('按 1:1 印刷尺寸检查色卡与拼版，在工作台导出 Source Data.xlsx 和 Statistical_Reporting_Summary.md。')]
    ]
    guide.innerHTML='<div class="row between"><h2 id="guide-title">'+t('30 秒上手')+'</h2>'+
      '<button id="guide-done">'+(intro?t('知道了，不再自动弹出'):t('收起导览'))+'</button></div>'+
      '<ol>'+items.map(([image,title,body])=>'<li><h3>'+icon(image)+title+'</h3><p>'+body+'</p></li>').join('')+'</ol>'
    $('#guide-done').onclick=close
  }
  // Reclaim the workspace as soon as the reviewer starts navigating or filtering.
  function navigateAway(event){
    if(event.target.closest('header nav button,#tools,#gallery-tools button,#more,#papers'))manual()
  }
  function manual(){
    document.removeEventListener('click',navigateAway,true)
    intro=false
    guide.popover='auto'
    toggle.onclick=null
    toggle.popoverTargetElement=guide
    toggle.removeAttribute('aria-expanded')
    renderGuide()
  }
  function close(event){
    event.preventDefault()
    if(intro)manual()
    else guide.hidePopover()
    toggle.focus({preventScroll:true})
  }
  document.addEventListener('localechange',renderGuide)
  if(intro){
    renderGuide()
    toggle.setAttribute('aria-expanded','true')
    toggle.onclick=close
    document.addEventListener('click',navigateAway,true)
  } else manual()
  guide.hidden=false
}

// Informational only. Advice never changes approval or export controls.
function printMessage(w) {
  const sizes=w.suggested_sizes_mm?.map(pair=>pair.join('×')).join(' / ')
  switch(w.code) {
    case 'nonstandard_canvas':
      return `${w.width_mm} × ${w.height_mm} mm · ${t('超出常用论文画幅，建议优先考虑')} ${sizes} mm`
    case 'small_type_ratio':
      return `${w.font_size_pt} pt · ${t('字号占画布高度')} ${(100*w.type_height_ratio).toFixed(2)}% · ${t('请核对印刷比例')}`
    case 'clamped_constant_tail':
      return `${w.sample_id || w.layer_id} · x=${w.x_start} · ${w.count} ${t('个连续读数相同，数值为')} ${w.value} · ${w.value===0 ? t('请核对原始记录，确认是真实平台还是过零后批量置零') : t('请核对真实平台、仪器分辨率或处理限值')}`
    case 'compressed_dynamic_range':
      return `${w.axis_id} · ${t('主体信号受挤压，建议放大纵轴区间或使用断轴')} [${w.focus_y.map(n=>Number(n.toPrecision(6))).join(', ')}]`
    case 'verbose_tick_precision':
      return `${w.axis_id} · ${w.unit} → ${w.suggested_unit} · ${t('建议在外部脚本中同步换算数值和区间')}`
    case 'cvd_indistinguishable_series':
      return `${w.layers.join(' / ')} · ${w.vision_modes.join(', ')} · ΔE₀₀ ${w.min_delta_e00} · ${t('可考虑色觉友好配色，保留实测与拟合线型')}`
    case 'grayscale_indistinguishable_series':
      return `${w.layers.join(' / ')} · ΔL* ${w.delta_l_star} · ${t('灰度印刷时核对明度差，保留实测与拟合线型')}`
    case 'off_palette_color':
      return `${w.sample_id || w.layer_id} · ${w.color} ${t('不在当前色卡中')} (${w.palette_id}) · ${t('来源')} ${w.source}`
    case 'polygon_fill_opacity':
      return `${w.sample_id || w.layer_id} · ${t('多边形填充不透明度')} ${w.fill_opacity} · ${t('主题默认值')} ${w.default_opacity}`
    case 'low_print_dpi':
      return `${w.asset_id} · ${Number(w.effective_dpi.toFixed(2))} dpi · ${t('建议提高原图分辨率或减小印刷尺寸')} (≥ ${w.minimum_dpi} dpi)`
    default:
      return w.message
  }
}

export function printAdvice(panels) {
  const checkData=panels.some(([,warnings,note])=>note || warnings?.some(w=>w.code==='clamped_constant_tail'))
  const lines=new Set()
  for(const [name,warnings,note] of panels){
    if(note)lines.add(`<li><b>${html(name)}</b> · ${html(note.message)}</li>`)
    for(const w of warnings || [])
      lines.add(`<li><b>${html(name)}</b> · ${html(printMessage(w))}</li>`)
  }
  if(!lines.size)return ''
  return `<details class="print-advice" ${checkData?'open':''}><summary>${checkData?t('数据与排版提示'):t('排版提示')} · ${lines.size} <small>${t('仅供参考')}</small></summary>
    <ul>${[...lines].join('')}</ul></details>`
}

// A neutral centre and a rounded, inward-sampling rim. Only the control's
// geometry enters this map. The browser samples the live backdrop itself.
function rimMap(width,height,radius) {
  const canvas=document.createElement('canvas')
  canvas.width=width
  canvas.height=height
  const ctx=canvas.getContext('2d')
  const pixels=ctx.createImageData(width,height)
  const r=Math.min(radius,width/2,height/2), rim=Math.min(11,r)
  for(let y=0;y<height;y++){
    const dy=Math.max(r-y-.5,0)+Math.min(height-r-y-.5,0)
    for(let x=0;x<width;x++){
      const dx=Math.max(r-x-.5,0)+Math.min(width-r-x-.5,0)
      const d=Math.sqrt(dx*dx+dy*dy)
      const slope=Math.max(0,1-(r-d)/rim)
      const bend=d ? 122*Math.min(1,slope*slope)/d : 0
      const i=(y*width+x)*4
      pixels.data[i]=128+dx*bend
      pixels.data[i+1]=128+dy*bend
      pixels.data[i+3]=255
    }
  }
  ctx.putImageData(pixels,0,0)
  return canvas.toDataURL()
}

export const blink=navigator.userAgentData?.brands.some(b=>b.brand==='Chromium') ||
  /(?:Chrome|Chromium)\//.test(navigator.userAgent)

// WebKit accepts the syntax without painting the SVG backdrop. Keep the
// ordinary CSS material until a Chromium lens has actually loaded.
export function installGlass() {
  if(!blink || !window.SVGFEDisplacementMapElement ||
     !CSS.supports('backdrop-filter','url(#lens) blur(4px)'))return
  const reduced=matchMedia('(prefers-reduced-transparency: reduce), (forced-colors: active), (prefers-contrast: more)')
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg')
  svg.setAttribute('aria-hidden','true')
  svg.style.cssText='position:absolute;top:0;left:0;width:0;height:0;pointer-events:none'
  document.body.append(svg)
  const layers=new Map()
  let serial=0
  function clear(el){
    svg.querySelector('#'+layers.get(el))?.remove()
    el.style.removeProperty('--lens')
    delete el.dataset.lens
  }
  const observer=new ResizeObserver(entries=>{
    for(const {target:el} of entries){
      const w=el.offsetWidth,h=el.offsetHeight
      const id=layers.get(el)
      if(!id || !w || !h || reduced.matches)continue
      const radius=parseFloat(getComputedStyle(el).borderTopLeftRadius)
      const size=[w,h,radius].join('-')
      if(el.dataset.lens===size)continue
      clear(el)
      // Cap allocations even for an exceptionally long menu or notification.
      if(!radius || w*h>500000)continue
      const filter=document.createElementNS(svg.namespaceURI,'filter')
      filter.id=id
      filter.setAttribute('color-interpolation-filters','sRGB')
      filter.setAttribute('filterUnits','userSpaceOnUse')
      filter.setAttribute('x',0)
      filter.setAttribute('y',0)
      filter.setAttribute('width',w)
      filter.setAttribute('height',h)
      // Percent dimensions inherit the zero-sized SVG viewport in Chromium.
      filter.innerHTML='<feImage preserveAspectRatio="none" result="rim"/>'+
        '<feDisplacementMap in="SourceGraphic" in2="rim" scale="28" xChannelSelector="R" yChannelSelector="G"/>'
      const image=filter.firstElementChild
      image.setAttribute('width',w)
      image.setAttribute('height',h)
      const map=new Image()
      try { map.src=rimMap(w,h,radius) }
      catch { continue }
      map.decode().then(()=>{
        if(reduced.matches||!filter.isConnected||!el.isConnected)return
        image.setAttribute('href',map.src)
        el.dataset.lens=size
        el.style.setProperty('--lens','url(#'+id+') blur(4px) saturate(180%)')
      }).catch(()=>filter.remove())
      svg.append(filter)
    }
  })
  function register(el){
    if(layers.has(el) || !el.isConnected)return
    layers.set(el,'sciplot-lens-'+serial++)
    if(el.hasAttribute('data-lens'))clear(el)
    if(!reduced.matches)observer.observe(el)
  }
  document.querySelectorAll('.glass').forEach(register)
  // Only inspect newly mounted HTML subtrees. The figure SVG and the lens
  // filters themselves can contain thousands of nodes.
  new MutationObserver(records=>{
    for(const el of layers.keys()){
      if(el.isConnected && el.matches('.glass'))continue
      observer.unobserve(el)
      clear(el)
      layers.delete(el)
    }
    for(const record of records){
      if(record.type==='attributes' && record.target.matches('.glass'))register(record.target)
      for(const node of record.addedNodes){
        if(!(node instanceof HTMLElement))continue
        if(node.matches('.glass'))register(node)
        node.querySelectorAll('.glass').forEach(register)
      }
    }
  }).observe(document.body,{childList:true,subtree:true,attributeFilter:['class']})
  reduced.onchange=()=>{
    for(const el of layers.keys()){
      if(reduced.matches){
        observer.unobserve(el)
        clear(el)
      }else observer.observe(el)
    }
  }
}
