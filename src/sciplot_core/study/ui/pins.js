import { $, html } from './common.js'

const viewport = $('#viewport'), markers = $('#markers')
let editor, panel, pins, commit
function pointing(on) {
  viewport.classList.toggle('pointing',on)
  $('#point').setAttribute('aria-pressed',on)
}
function edit(pin) {
  editor = pin && {...pin}
  pointing(false)
  draw()
  $('#pin-text')?.focus()
}
function draw() {
  const all = editor && !editor.id ? [...pins,editor] : pins
  markers.innerHTML = all.map(({x,y,text},i) =>
    `<button type="button" class="marker" data-point="${i}" title="${html(text)}"
      style="left:${x*100}%;top:${y*100}%;--dx:${x<.06?12:x>.94?-12:0}px;--dy:${y<.18?19:-19}px">
      <span class="glass">${i+1}</span></button>`).join('')
  $('#points').innerHTML = all.map((pin,i) => {
    const number = `<b>${i+1}</b>`
    if (editor && pin.id===editor.id) return `<div id="pin-form" data-point="${i}">
      <div class="row">${number}<textarea id="pin-text" rows="2" required aria-label="定点批注"
      placeholder="在这里修改…">${html(editor.text)}</textarea></div>
      <div class="row">${pin.id?'<button type="button" id="remove-pin">删除</button>':''}
      <button type="button" id="cancel-pin">取消</button><button class="save">保存</button></div></div>`
    return `<button class="pin-row" data-point="${i}">${number}<span>${html(pin.text)}</span></button>`
  }).join('')
  for (const item of document.querySelectorAll('[data-point]')) {
    const pair = [...document.querySelectorAll(`[data-point="${item.dataset.point}"]`)]
    item.onmouseenter = () => pair.forEach(el => el.classList.add('linked'))
    item.onmouseleave = () => pair.forEach(el => el.classList.remove('linked'))
    if (item.tagName==='BUTTON') item.onclick = () => {
      const pin = all[item.dataset.point]
      if (editor && pin.id===editor.id) $('#pin-text').focus()
      else edit(pin)
    }
  }
  if (!editor) return
  const input = $('#pin-text')
  input.oninput = () => { editor.text = input.value }
  input.onkeydown = e => {
    if (e.key==='Enter' && !e.shiftKey && !e.isComposing && e.keyCode!==229) {
      e.preventDefault()
      $('#pin-form .save').click()
    }
  }
  $('#cancel-pin').onclick = () => edit(null)
  if (editor.id) $('#remove-pin').onclick = () => save({remove_pin:editor.id})
  $('#pin-form .save').onclick = () => {
    if(!input.reportValidity())return
    const {x,y,id,text} = editor
    save(id ? {update_pin:{id,text}} : {add_pin:{x,y,text}})
  }
}
function save(data) {
  const draft = editor
  commit({selected_panel:panel,...data}, () => {
    if (editor===draft) editor = null
  })
}
export function showPins(name,rows,write) {
  if (name!==panel || editor?.id && !rows.some(pin => pin.id===editor.id)) {
    editor = null
    pointing(false)
  }
  panel = name
  pins = rows
  commit = write
  draw()
}
$('#point').onclick = () => pointing(!viewport.classList.contains('pointing'))
$('#photo').onclick = e => {
  if (!e.altKey && !viewport.classList.contains('pointing')) return
  const r = e.target.getBoundingClientRect()
  edit({x:(e.clientX-r.left)/r.width,y:(e.clientY-r.top)/r.height,text:''})
}
