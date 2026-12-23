import { t } from './i18n.js'
import { $ } from './common.js'

export function pinLabel(target) {
  const view=target?.match(/^view-(.+)--(series-.+|legend|axes|guides)$/)
  if(view)return view[1]+' · '+pinLabel(view[2])
  if(target?.startsWith('series-'))return target.slice(7)
  return {legend:t('图例'),axes:t('坐标轴'),guides:t('辅助线'),inset:t('放大窗')}[target]||''
}

// Markers move with the artwork. The editor stays at screen size, inside the viewport.
export function annotations(write) {
  const frame=$('#viewport'), photo=$('#photo'), layer=$('#markers'), point=$('#point')
  const card=$('#pin-form'), text=$('#pin-text'), remove=$('#remove-pin')
  const badge=$('#pin-target')
  let panel, pins=[], active, focused, hide, located
  function mode(on) {
    point.setAttribute('aria-pressed',on)
    frame.classList.toggle('pointing',on)
  }
  function close() {
    clearTimeout(hide)
    active=null
    located=false
    focused=false
    card.inert=true
    card.hidden=true
    layer.querySelector('.pending')?.remove()
    const marker=layer.querySelector('.active')
    marker?.classList.remove('active','pulse')
    marker?.removeAttribute('aria-current')
  }
  // Only a deliberate jump from the list may change the fit. A hover must
  // never move the plot beneath the pointer. Use existing margins first.
  function area(width,height,ratio) {
    const full={left:0,top:0,width,height}
    if(!located)return full
    const dx=card.offsetWidth+42, dy=card.offsetHeight+42
    if(width-height*ratio>=2*dx || height-width/ratio>=2*dy)return full
    const side=Math.min(width-dx,height*ratio)
    const vertical=Math.min(width,(height-dy)*ratio)
    if(Math.max(side,vertical)<Math.min(width,height*ratio)*.5)return full
    if(side>vertical)return {...full,width:width-dx,left:active.x<.5?dx:0}
    return {...full,height:height-dy,top:active.y<.5?dy:0}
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
      // Use the nearest free margin first, especially on portrait screens.
      const above=top>=bh+20, below=h-top-height>=bh+20
      let dx=x-bw/2, dy=y-34
      if(above||below){
        dy=above&&(!below||y<h/2)?Math.min(top-12,y-34)-bh:Math.max(top+height+12,y+34)
      }else if(left>=bw+20||w-left-width>=bw+20){
        dx=left>=bw+20&&(x<w/2||w-left-width<bw+20)?Math.min(left-12,x-32)-bw:Math.max(left+width+12,x+32)
      }else if(x>=bw+44||w-x>=bw+44){
        dx=x>=bw+44&&(x<w/2||w-x<bw+44)?x-bw-36:x+36
      }else{
        dy=y+bh+44<=h?y+36:y-bh-36
      }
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
    b.setAttribute('aria-label',t('定点批注')+' '+(i+1))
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
  function open(pin,focus,locate=false) {
    if(active===pin&&focus){
      text.focus({preventScroll:true})
      return
    }
    close()
    mode(false)
    active=pin
    pending(saving===pin)
    located=locate
    focused=focus||locate
    const i=pin.id?pins.findIndex(p=>p.id===pin.id):pins.length
    const b=pin.id?layer.children[i]:dot(pin,i)
    b.classList.add('active')
    if(!matchMedia('(prefers-reduced-motion: reduce)').matches){
      b.classList.add('pulse')
      b.onanimationend=b.onanimationcancel=()=>b.classList.remove('pulse')
    }
    b.setAttribute('aria-current','true')
    remove.hidden=!pin.id
    const label=pinLabel(pin.target)
    badge.textContent=label||''
    badge.hidden=!label
    text.value=pin.text
    card.inert=false
    card.hidden=false
    place()
    if(focus)text.focus({preventScroll:true})
    if(locate)b.focus({preventScroll:true})
  }
  function reveal(id) {
    const pin=pins.find(p=>p.id===id)
    if(pin)open(pin,false,true)
  }
  let saving
  function pending(busy){
    text.readOnly=remove.disabled=card.querySelector('.save').disabled=busy
    card.setAttribute('aria-busy',busy)
  }
  async function save(data) {
    const target=active
    if(saving===target)return
    const latest=target.id&&pins.find(p=>p.id===target.id)
    if(latest&&latest.text!==target.text){
      const action=data.remove_pin?t('删除这条批注？'):t('保存我的修改？')
      if(!confirm(t('对方已修改批注')+' · '+latest.text+'\n'+action))return
    }
    saving=target
    pending(true)
    try{
      await write({selected_panel:panel,...data,...(latest?{base_pin_text:latest.text}:{})},()=>{if(active===target)close()})
    }finally{
      if(saving===target)saving=null
      if(active===target)pending(false)
    }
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
      if(!e.repeat)submit()
    }
  }
  card.querySelector('.save').onclick=submit
  remove.onclick=()=>save({remove_pin:active.id})
  $('#cancel-pin').onclick=close
  point.onclick=()=>{close();mode(!frame.classList.contains('pointing'))}
  function sync(name,rows) {
    if(panel!==name){
      close()
      mode(false)
      // An outgoing editor must never float over the next drawing.
      for(const motion of card.getAnimations())motion.cancel()
    }
    if(name===panel&&JSON.stringify(rows)===JSON.stringify(pins))return
    panel=name
    pins=rows
    layer.replaceChildren()
    pins.forEach(dot)
    if(active&&!active.id)dot(active,pins.length).classList.add('active')
    if(active?.id){
      const i=pins.findIndex(p=>p.id===active.id)
      if(i<0)close()
      else {
        layer.children[i].classList.add('active')
        layer.children[i].setAttribute('aria-current','true')
        if(saving!==active&&text.value===active.text){
          active=pins[i]
          text.value=active.text
        }
      }
    }
    place()
  }
  function anchor(e) {
    if(!frame.classList.contains('pointing'))return close()
    const r=photo.getBoundingClientRect()
    const group=e.target.closest('g:is([id^="view-"][id*="--series-"],[id^="view-"][id$="--axes"],[id^="view-"][id$="--guides"],[id^="view-"][id$="--legend"],[id^="series-"],#axes,#legend,#inset,[data-target])')
    const target=group?.dataset.target||group?.id
    open({x:(e.clientX-r.left)/r.width,y:(e.clientY-r.top)/r.height,target,text:''},true)
  }
  function dismiss() {
    if(!active&&!frame.classList.contains('pointing'))return false
    close()
    mode(false)
    return true
  }
  return {sync,anchor,dismiss,place,reveal,area}
}
