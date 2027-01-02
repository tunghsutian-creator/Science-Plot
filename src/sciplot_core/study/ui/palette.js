import { $,html,icon } from './common.js'
import { t } from './i18n.js'

// The same frozen colors and IDs drive the local and host-bound pickers.
function strip(colors,max=8) {
  return '<span class="swatches" aria-hidden="true">'+colors.slice(0,max)
    .filter(c=>/^#[a-f0-9]{6}$/i.test(c)).map(c=>'<i style="background-color:'+c+'"></i>').join('')+'</span>'
}

export function paletteDrawer(state,submit) {
  const toggle=$('#palette-toggle'), drawer=$('#palette-drawer')
  const {palette, palettes=[], palette_undo:undo}=state
  const active=palettes.find(p=>p.id===palette)
  const custom=Array.isArray(palette)
  const preferences=state.preferences?.personal
  const canSave=(active||custom)&&preferences&&JSON.stringify(preferences.defaults.palette)!==JSON.stringify(palette)
  const label=p=>document.documentElement.lang==='en'?p.en:p.zh
  const colors=active?.colors??(custom?palette:[])
  toggle.disabled=!colors.length
  toggle.querySelector('b').innerHTML=strip(colors,3)
  if(drawer.dataset.paper!==state.project_file)drawer.hidePopover()
  drawer.dataset.paper=state.project_file
  const available=state.grid.some(g=>g.panels.some(p=>!state.locked_panels.includes(p.name)))
  const row=p=>`<button data-palette="${html(p.id)}" aria-pressed="${p.id===palette}"
    ${!available||p.id===palette?'disabled':''} title="${html(p.colors.join(' '))}">
    <span>${html(label(p))}</span>${strip(p.colors)}</button>`
  const group=(kind,title)=>`<section><h3>${title}</h3>${palettes.filter(p=>p.kind===kind).map(row).join('')}</section>`
  drawer.innerHTML=`<div class="row between"><h2 id="palette-title">${t('论文色卡')}</h2>
    <button aria-label="${t('关闭色卡')}" popovertarget="palette-drawer" popovertargetaction="hide">${icon('cross')}</button></div>
    <p>${available?t('点选后预览全稿，锁定分图和单独指定的高亮色保持不变。'):t('请先选择有未锁定分图的课题。')}</p>
    ${custom?`<div class="row custom-strip"><b>${t('自定义色卡')}</b>${strip(colors,16)}</div>`:''}
    ${canSave?`<button data-palette-default>${t('将当前色卡设为个人默认')}</button>`:''}
    ${undo?`<button data-palette-undo="${html(undo)}">${icon('undo')}${t('预览撤销上次换色')}</button>`:''}
    ${group('categorical',t('多组分类对比'))}
    ${group('ordered_series',t('对照组 + 梯度序列'))}`
  drawer.onclick=e=>{
    const button=e.target.closest('button[data-palette],button[data-palette-undo],button[data-palette-default]')
    if(!button||button.disabled)return
    drawer.hidePopover()
    if(button.hasAttribute('data-palette-default'))return submit(button,{level:'personal',action:'set',palette})
    submit(button,button.dataset.palette?{palette:button.dataset.palette}:{history_id:button.dataset.paletteUndo})
  }
}
