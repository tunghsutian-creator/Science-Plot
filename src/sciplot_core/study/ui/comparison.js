import { t, reviewTitle } from './i18n.js'
import {board,samePlateSize} from './composer.js'
import { html, icon, sizes, url, printAdvice } from './common.js'
const splits = new Map()
document.addEventListener('input',({target}) => {
  if (target.dataset.split) {
    splits.set(target.dataset.split,target.value)
    target.parentElement.style.setProperty('--split',target.value+'%')
  }
})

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
  const groups = new Map()
  for (const {field,before,after} of info.changes) {
    const part = field.match(/^s(\d+)\.(.+)$/)
    const property = part ? part[2] : field
    const key = JSON.stringify([property,before,after])
    if (!groups.has(key)) groups.set(key,{property,before,after,series:[]})
    if (part) groups.get(key).series.push(Number(part[1]))
  }
  const changes = [...groups.values()].map(({property,before,after,series}) => {
    const name = names[property] || names[property.split('.').at(-1)] || property
    series.sort((a,b)=>a-b)
    const ids = series.length>2 && series.at(-1)-series[0]===series.length-1 ?
      `S${series[0]}–S${series.at(-1)}` : series.map(i=>'S'+i).join(document.documentElement.lang==='en'?', ':'、')
    return `<li><span>${html(name)} ${ids?`<small>${ids}</small>`:''}</span>
      <div class="values"><del>${format(before)}</del>${icon('right')}<ins>${format(after)}</ins></div></li>`
  }).join('')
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
  for(const pair of root.querySelectorAll('.compare')){
    pair.classList.toggle('both',mode==='both')
    pair.classList.toggle('wipe',mode==='curtain')
  }
}
function pair(mode,key,name,views,geometry='') {
  const value=splits.get(key)??50
  return `<div class="compare ${mode==='both'?'both':'wipe'}" style="${geometry}--split:${value}%">
    ${views}<i><span class="wipe-handle">${icon('slide')}</span></i>
    <input type="range" min="0" max="100" step="0.1" value="${value}" data-split="${html(key)}" aria-label="${html(name)} ${t('卷帘分割位置')}">
  </div>`
}
function comparison(name, info, {key,title,mode,before,after,left=t('当前版'),right=t('新方案')}) {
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
    return `<figure${unit}><figcaption>${caption}${label}</figcaption>
      ${size?`<img draggable="false" alt="${html(name)} ${caption}" src="${html(src)}">`:`<div class="empty">${t('无此分图')}</div>`}</figure>`
  }
  const kind = info.change_kinds.includes('renamed') ? t('重命名分图') : !info.after_size ? t('将被移除') : !info.before_size ? t('新增分图') :
    info.change_kinds.includes('replaced') ? t('同名分图已替换') :
    info.change_kinds.includes('source') ? t('含数据更新') : ''
  const views=view('before',left,before)+view('after',right,after)
  const heading=title.includes(name)?'':`<h3>${html(name)}</h3>`
  const faults=info.layout_issues||[]
  const checks=[]
  if(faults.some(code=>/collision|overlap/.test(code)))checks.push(t('请核对图文间距'))
  if(faults.some(code=>/outside|partial_|clip/.test(code)))checks.push(t('请核对图形边界'))
  return `<section>${kind||heading?`<div class="row changes-label">${heading}${kind?`<small class="tag">${kind}</small>`:''}</div>`:''}
    ${checks.map(text=>`<span class="warning">${text}</span>`).join('')}
    ${printAdvice([[name,info.soft_warnings]])}
    <div class="proof">${pair(mode,key,name,views,geometry)}${differences(info)}</div></section>`
}

export { comparison, aligned }

export function reviewMessages(p){
  const status=p.stale?`<p class="danger">${t('工程已更新，请基于最新版本重新提交。')}</p>`:''
  const moves=Object.entries(p.renames||{})
  const renamed=moves.length?'<div class="card renames">'+moves.map(([a,b])=>'<p>'+html(a)+' → '+html(b)+'</p>').join('')+'</div>':''
  const messages=new Set(p.warnings.filter(w=>['prepared_changed','statistics_pending','returned_to_tray'].includes(w.code)).map(w=>w.code==='returned_to_tray'?w.panel+' '+t('尺寸已变，已移回待排托盘。'):w.message))
  return status+renamed+[...messages].map(text=>`<p class="warning">${html(text)}</p>`).join('')
}
export function baseLabel(p){return p.stale?t('提案原版'):t('当前版')}

export function groupChange(p){
  const groupList = grid => grid.map(g => `<p>${html(g.title)}${g.id===g.title?"":" ("+html(g.id)+")"} · ${html(g.panels.join(' / ') || t('空'))}</p>`).join('')
  if(!p.before_grid)return ''
  const before=groupList(p.before_grid), after=groupList(p.grid)
  return before===after?'':`<section class="columns"><div class="card"><h3>${p.stale?t('原图组'):t('当前图组')}</h3>${before}</div>
      <div class="card"><h3>${t('新图组')}</h3>${after}</div></section>`
}

export function review(p,reviews,mode,feedback,spec) {
  if (!p) return `<section class="empty">${t('暂无待审方案')}</section>`
  const showAgent=reviews.some(q=>q.agent!==p.agent)
  const items = Object.entries(p.panels)
  const plates=p.plates||[]
  const canSlide = items.every(([,item])=>aligned(item)) && plates.every(plate=>samePlateSize(plate,spec))
  if(!canSlide)mode='both'
  return `<section class="review">
    <div class="row between review-top">
      ${reviews.length>1 ? `<div class="select"><select id="choose" aria-label="${t('待审方案')}">${reviews.map(q =>
        `<option value="${q.proposal_id}" ${q===p ? 'selected' : ''}>${showAgent?html(q.agent)+' · ':''}${html(reviewTitle(q))}</option>`).join('')}</select>${icon('down')}</div>` : `<h2>${html(reviewTitle(p))}</h2>`}
      ${items.length || plates.length ? comparisonSwitch(mode,canSlide) : ''}</div>
    ${p.note ? `<p>${html(p.note)}</p>` : ''}
    ${reviewMessages(p)}
    ${groupChange(p)}
    ${plates.map(plate=>plateReview(plate,p,spec,mode)).join('')}
    ${items.map(([n,item]) => comparison(n,item,{
      mode, title:p.title, key:p.proposal_id+n, left:baseLabel(p),
      before:`/api/proposal/${p.proposal_id}/before/${url(n)}.png`,
      after:`/api/proposal/${p.proposal_id}/after/${url(n)}.png`
    })).join('')}
    <div class="footer"><input id="reason" aria-label="${t('驳回意见')}" placeholder="${t('驳回意见（可选）')}" value="${html(feedback.get(p.proposal_id))}">
      <div class="row controls"><button class="reject" data-action="reject">${icon('cross')}${t('驳回')}</button>
      <button class="primary" data-action="accept" ${p.stale?'disabled':''}>${icon('tick')}${t('采纳')}</button></div></div>
  </section>`
}

export function plateReview(plate,p,spec,mode) {
  const side=(key,title)=>`<figure data-side="${key}"><figcaption>${title}</figcaption>${board(plate[key],{...spec,...plate[key+'_tracks']})}</figure>`
  const views=side('before',baseLabel(p))+side('after',t('新方案'))
  return `<div class="plate-proof"><h3>${html(plate.title)}</h3>
    ${pair(mode,p.proposal_id+plate.group,plate.title,views)}</div>`
}
