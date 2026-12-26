import { t } from './i18n.js'
import { $, html, icon } from './common.js'

const scaleKey='sciplot-ppi-scale'
export function printScale(){
  try{
    const scale=Number(localStorage.getItem(scaleKey))
    if(scale>=.5&&scale<=3)return scale
  }catch{} // Embedded hosts can deny storage.
  return 1
}
document.documentElement.style.setProperty('--ppi-scale',printScale())

export function calibrate(){
  const dialog=document.createElement('dialog')
  dialog.className='calibration'
  dialog.innerHTML=`<h2>${t('屏幕物理比例校准')}</h2>
    <p>${t('调整至两端刻线相距 50 mm。换屏或更改浏览器缩放后请重新核对。')}</p>
    <div class="reference"><div>50 mm</div></div>
    <label class="row"><input type="range" min="0.5" max="3" step="0.005" value="${printScale()}" aria-label="${t('屏幕物理比例校准')}"><output></output></label>
    <div class="row"><button value="reset">100%</button><button value="cancel">${t('取消')}</button>
      <button value="save" class="primary">${t('保存校准')}</button></div>`
  const slider=dialog.querySelector('input')
  slider.oninput=()=>{
    dialog.style.setProperty('--ppi-scale',slider.value)
    dialog.querySelector('output').value=Number((slider.value*100).toFixed(1))+'%'
  }
  slider.oninput()
  dialog.onclick=e=>{
    const action=e.target.closest('button')?.value
    if(!action)return
    if(action==='reset'){slider.value=1;return slider.oninput()}
    if(action==='save'){
      localStorage.setItem(scaleKey,slider.value)
      document.documentElement.style.setProperty('--ppi-scale',slider.value)
    }
    dialog.close()
  }
  dialog.onclose=()=>dialog.remove()
  document.body.append(dialog)
  dialog.showModal()
}

export function rulers(w,h,column,journal){
  const marks=length=>Array.from({length:Math.floor(length/10)+1},(_,i)=>
    `<span style="--pos:${i*10}">${i*10}</span>`).join('')
  return `<div class="mm-frame" aria-hidden="true" style="--column:${Number(column)}">
    <div class="across">${marks(w)}</div><div class="downward">${marks(h)}</div>
    <div class="column-guide"><span>${html(({nature:"Nature",acs:"ACS",wiley:"Wiley",elsevier:"Elsevier",house:"SciPlot"})[journal]||journal)} · ${Number(column)} mm</span></div>
  </div>`
}

export function linkMenu(name){
  return `<details class="link-menu" data-link-panel="${html(name)}">
    <summary title="${t('复制 Illustrator 链接路径')}" aria-label="${t('复制 Illustrator 链接路径')}">${icon('more')}</summary>
    <div><b>${t('复制 Illustrator 链接路径')}</b>
      <button data-link="svg">SVG</button><button data-link="pdf">PDF</button>
      <button data-link="finder">${t('在访达中显示')}</button>
    </div></details>`
}
document.addEventListener('click',e=>{
  for(const menu of document.querySelectorAll('.link-menu[open]')){
    if(!menu.contains(e.target))menu.open=false
  }
})
document.addEventListener('click',e=>{
  const toggle=e.target.closest('[data-print-pair]')
  if(!toggle)return
  const active=toggle.closest('section').classList.toggle('print-pair')
  toggle.setAttribute('aria-pressed',active)
})
