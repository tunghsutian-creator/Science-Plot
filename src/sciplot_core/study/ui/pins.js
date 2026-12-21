import { $ } from './common.js'

// Markers move with the artwork. The editor stays at screen size, inside the viewport.
export function annotations(write) {
  const frame=$('#viewport'), photo=$('#photo'), layer=$('#markers'), point=$('#point')
  const card=$('#pin-form'), text=$('#pin-text'), remove=$('#remove-pin')
  let panel, pins=[], active, focused, hide
  function mode(on) {
    point.setAttribute('aria-pressed',on)
    frame.classList.toggle('pointing',on)
  }
  function close() {
    clearTimeout(hide)
    active=null
    focused=false
    card.hidden=true
    layer.querySelector('.pending')?.remove()
    layer.querySelector('.active')?.classList.remove('active')
  }
  function place() {
    if(!layer.childElementCount)return
    const w=frame.clientWidth, h=frame.clientHeight
    const left=layer.offsetLeft, top=layer.offsetTop, width=layer.offsetWidth, height=layer.offsetHeight
    const bw=card.offsetWidth, bh=card.offsetHeight
    for(const b of layer.children){
      const x=left+b.pin.x*width, y=top+b.pin.y*height
      b.classList.toggle('below',y<32)
      b.classList.toggle('flip',x>w-30)
      if(!b.classList.contains('active'))continue
      const clamp=(n,max)=>Math.max(8,Math.min(n,max-8))
      const right=x+bw+44<=w, beside=right||x>=bw+44
      const dx=right?x+36:beside?x-bw-36:x-bw/2
      const dy=beside?y-34:y+bh+44<=h?y+36:y-bh-36
      card.style.left=clamp(dx,w-bw)+'px'
      card.style.top=clamp(dy,h-bh)+'px'
    }
  }
  function leave() {
    clearTimeout(hide)
    if(!focused)hide=setTimeout(close,220)
  }
  function dot(pin,i) {
    const b=document.createElement('button')
    b.type='button'
    b.pin=pin
    b.className='marker'+(pin.id?'':' pending')
    b.setAttribute('aria-label','定点批注 '+(i+1))
    b.style.left=pin.x*100+'%'
    b.style.top=pin.y*100+'%'
    b.innerHTML=`<span>${i+1}</span>`
    if(pin.id) {
      b.onpointermove=e=>{
        clearTimeout(hide)
        if(e.pointerType==='mouse'&&!focused&&active!==pin&&!frame.classList.contains('pointing'))open(pin,false)
      }
      b.onpointerleave=leave
      b.onclick=()=>open(pin,true)
    }
    layer.append(b)
    return b
  }
  function open(pin,focus) {
    close()
    mode(false)
    active=pin
    focused=focus
    const i=pin.id?pins.findIndex(p=>p.id===pin.id):pins.length
    const b=pin.id?layer.children[i]:dot(pin,i)
    b.classList.add('active')
    remove.hidden=!pin.id
    text.value=pin.text
    card.hidden=false
    place()
    if(focus)text.focus({preventScroll:true})
  }
  function save(data) {
    const target=active
    write({selected_panel:panel,...data},()=>{if(active===target)close()})
  }
  card.onpointerenter=()=>clearTimeout(hide)
  card.onpointerleave=leave
  card.onfocusin=()=>{focused=true;clearTimeout(hide)}
  function submit() {
    const value=text.value.trim()
    if(!value)return text.focus()
    const {id,x,y,target}=active
    save(id?{update_pin:{id,text:value}}:{add_pin:{x,y,target,text:value}})
  }
  text.onkeydown=e=>{
    if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){
      e.preventDefault()
      submit()
    }
  }
  card.querySelector('.save').onclick=submit
  remove.onclick=()=>save({remove_pin:active.id})
  $('#cancel-pin').onclick=close
  point.onclick=()=>{close();mode(!frame.classList.contains('pointing'))}
  new ResizeObserver(place).observe(card)
  function sync(name,rows) {
    if(panel!==name){close();mode(false)}
    if(name===panel&&JSON.stringify(rows)===JSON.stringify(pins))return
    panel=name
    pins=rows
    layer.replaceChildren()
    pins.forEach(dot)
    if(active&&!active.id)dot(active,pins.length).classList.add('active')
    if(active?.id){
      const i=pins.findIndex(p=>p.id===active.id)
      if(i<0)close()
      else layer.children[i].classList.add('active')
    }
    place()
  }
  function anchor(e) {
    if(!frame.classList.contains('pointing'))return close()
    const r=photo.getBoundingClientRect()
    const target=e.target.closest('g:is([id^="series-"],#axes,#legend,#inset)')?.id
    open({x:(e.clientX-r.left)/r.width,y:(e.clientY-r.top)/r.height,target,text:''},true)
  }
  function dismiss() {
    if(!active&&!frame.classList.contains('pointing'))return false
    close()
    mode(false)
    return true
  }
  return {sync,anchor,dismiss,place}
}
