import {board,plateHeight} from './composer.js'
import { html, icon, sizes, url } from './common.js'
const splits = new Map()
document.addEventListener('input',({target}) => {
  if (target.dataset.split) {
    splits.set(target.dataset.split,target.value)
    target.parentElement.style.setProperty('--split',target.value+'%')
  }
})

const aligned = info => info.before_size && info.before_size === info.after_size
function differences(info) {
  const names = {'panel.theme':'出版风格','panel.size':'物理尺寸', 'panel.reference_lines':'参考线', 'legend.visible':'图例可见',
    'legend.location':'图例位置','legend.columns':'图例列数','x.range':'X 轴范围','y.range':'Y 轴范围',
    'x.ticks':'X 轴刻度','y.ticks':'Y 轴刻度','x.padding':'X 轴留白','y.padding':'Y 轴留白',
    'legend.order':'图例顺序','legend.labels':'图例名称',marker:'标记',marker_color:'标记颜色',fill_color:'填充颜色',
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
    if (v==='default')return '默认'
    if (v==='enclosed')return '经典全框'
    if (v==='minimal')return '极简高对比'
    return html(v ?? '默认')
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
      `S${series[0]}–S${series.at(-1)}` : series.map(i=>'S'+i).join('、')
    return `<li><span>${html(name)} ${ids?`<small>${ids}</small>`:''}</span>
      <div class="values"><del>${format(before)}</del>${icon('right')}<ins>${format(after)}</ins></div></li>`
  }).join('')
  return changes ? `<details class="card parameters" ${info.before_size ? 'open' : ''}>
    <summary>参数变化</summary><ul class="change">${changes}</ul></details>` : ''
}
export function comparisonSwitch(mode,enabled) {
  return `<div class="segment glass row" role="group" aria-label="对比方式">
    <button data-mode="both" aria-pressed="${mode==='both'}">并排</button>
    <button data-mode="curtain" aria-pressed="${mode==='curtain'}" ${enabled?'':'disabled title="仅适用于等尺寸对比"'}>卷帘</button></div>`
}

// Keep the same two images, the split position and any review text when switching.
export function setComparison(root,mode) {
  for(const button of root.querySelectorAll('[data-mode]'))button.setAttribute('aria-pressed',button.dataset.mode===mode)
  for(const pair of root.querySelectorAll('.compare')){
    pair.classList.toggle('both',mode==='both')
    pair.classList.toggle('wipe',mode==='curtain')
  }
}
function pair(mode,key,name,views,ratio='1fr 1fr') {
  const value=splits.get(key)??50
  return `<div class="compare ${mode==='both'?'both':'wipe'}" style="--pair:${ratio};--split:${value}%">
    ${views}<i><span class="glass">${icon('slide')}</span></i>
    <input type="range" min="0" max="100" step="0.1" value="${value}" data-split="${html(key)}" aria-label="${html(name)} 卷帘分割位置">
  </div>`
}
function comparison(name, info, {key,title,mode,before,after,left='当前版',right='新方案'}) {
  const width=side=>parseInt(info[side+'_size'])||60
  const view=(side,caption,src)=>{
    const size=info[side+'_size']
    const label=size&&!aligned(info)?' · '+sizes(size)+' mm':''
    return `<figure><figcaption>${caption}${label}</figcaption>
      ${size?`<img draggable="false" alt="${html(name)} ${caption}" src="${html(src)}">`:'<div class="empty">无此分图</div>'}</figure>`
  }
  const kind = !info.after_size ? '移除分图' : !info.before_size ? '新增分图' :
    info.change_kinds.includes('source') ? '含数据更新' : ''
  const views=view('before',left,before)+view('after',right,after)
  const ratio=`${width('before')}fr ${width('after')}fr`
  const heading=title.includes(name)?'':`<h3>${html(name)}</h3>`
  return `<section>${kind||heading?`<div class="row changes-label">${heading}${kind?`<small class="tag">${kind}</small>`:''}</div>`:''}
    <div class="proof">${pair(mode,key,name,views,ratio)}${differences(info)}</div></section>`
}

export { comparison, aligned }

export function review(p,reviews,mode,feedback,spec) {
  if (!p) return '<section class="empty">暂无待审方案</section>'
  const groupList = grid => grid.map(g => `<p>${html(g.title)} · ${html(g.panels.join(' / ') || '空')}</p>`).join('')
  const items = Object.entries(p.panels)
  const plates=p.plates||[]
  const canSlide = items.every(([,item])=>aligned(item)) && plates.every(plate=>plateHeight(plate.before)===plateHeight(plate.after))
  if(!canSlide)mode='both'
  return `<section class="review">
    ${reviews.length>1 ? `<div class="select"><select id="choose" aria-label="待审方案">${reviews.map(q =>
      `<option value="${q.proposal_id}" ${q===p ? 'selected' : ''}>${html(q.agent)} · ${html(q.title)}</option>`).join('')}</select>${icon('down')}</div>` : ''}
    <div class="row between review-top"><div><h2>${html(p.title)}</h2>
      </div>
      ${items.length || plates.length ? comparisonSwitch(mode,canSlide) : ''}</div>
    ${p.note ? `<p>${html(p.note)}</p>` : ''}
    ${p.warnings.map(w => `<p class="warning">${html(w.message ?? JSON.stringify(w))}</p>`).join('')}
    ${p.stale ? '<p class="danger">工程已更新，请基于最新版本重新提交。</p>' : ''}
    ${p.before_grid && !plates.length ? `<section class="columns"><div class="card"><h3>当前图组</h3>${groupList(p.before_grid)}</div>
      <div class="card"><h3>新图组</h3>${groupList(p.grid)}</div></section>` : ''}
    ${plates.map(plate=>plateReview(plate,p.proposal_id,spec,mode)).join('')}
    ${items.map(([n,item]) => comparison(n,item,{
      mode, title:p.title, key:p.proposal_id+n,
      before:`/api/proposal/${p.proposal_id}/before/${url(n)}.png`,
      after:`/api/proposal/${p.proposal_id}/after/${url(n)}.png`
    })).join('')}
    <div class="footer glass"><input id="reason" aria-label="驳回意见" placeholder="驳回意见（可选）" value="${html(feedback.get(p.proposal_id))}">
      <div class="row controls"><button class="reject" data-action="reject">${icon('cross')}驳回</button>
      <button class="primary" data-action="accept" ${p.stale?'disabled':''}>${icon('tick')}采纳</button></div></div>
  </section>`
}

export function plateReview(plate,key,spec,mode) {
  const side=(cells,title)=>`<figure><figcaption>${title}</figcaption>${board(cells,spec)}</figure>`
  const views=side(plate.before,'当前版')+side(plate.after,'新方案')
  return `<div class="plate-proof"><h3>${html(plate.title)}</h3>
    ${pair(mode,key+plate.group,plate.title,views)}</div>`
}
