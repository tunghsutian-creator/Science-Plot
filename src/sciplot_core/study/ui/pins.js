import { t } from './i18n.js'
import { $ } from './common.js'

export function pinLabel(target) {
  if(!target)return ''
  const [kind,...segments]=target.split(':')
  const label={axis:t('坐标轴'),decoration:t('辅助线'),guide:t('图例'),view:t('视图'),layer:t('数据图层'),panel:t('整张分图')}[kind]
  return [label||kind,...segments].join(' · ')
}

export function locatePin(svg,element,x,y,width,height){
  const at_mm=[x*width,y*height]
  const target=element.closest('[data-target]')?.dataset.target||'panel'
  const result={x,y,at_mm,target,text:''}
  const row=element.closest('[data-kind][data-row]')?.dataset.row
  if(row!==undefined)result.label_row=Number(row)
  if(!svg)return result
  const groups=[...svg.querySelectorAll('g[data-view-id]')]
  const owner=element.closest('g[data-view-id]')
  // The innermost plot wins over its parent when the click hits empty paper.
  const hits=groups.map(g=>({g,rect:g.dataset.plotMm.split(',').map(Number)})).filter(({rect:[l,t,w,h]})=>at_mm[0]>=l&&at_mm[0]<=l+w&&at_mm[1]>=t&&at_mm[1]<=t+h)
  const hit=hits.find(({g})=>g===owner)||hits.sort((a,b)=>a.rect[2]*a.rect[3]-b.rect[2]*b.rect[3])[0]
  if(!hit)return result
  const {g,rect:[l,t,w,h]}=hit
  const d=g.dataset
  if(target==='panel')result.target=d.target
  // Display domains on offset or broken axes are not original measurements.
  if(!d.xDomain||!d.yDomain||['waterfall','axis_break'].includes(d.viewType))return result
  function inverse(axis,f){
    const [a,b,scale]=d[axis+'Domain'].split(',')
    if(d[axis+'Direction']==='descending')f=1-f
    if(scale==='log')return Math.exp(Math.log(+a)*(1-f)+Math.log(+b)*f)
    return (+a)*(1-f)+(+b)*f
  }
  const point={view_id:d.viewId,x:inverse('x',(at_mm[0]-l)/w),y:inverse('y',1-(at_mm[1]-t)/h)}
  if(Number.isFinite(point.x)&&Number.isFinite(point.y))result.data_at=point
  return result
}

// Markers move with the artwork. The editor stays at screen size, inside the viewport.
export function annotations(write) {
  const frame=$('#viewport'), photo=$('#photo'), layer=$('#markers'), point=$('#point')
  const card=$('#pin-form'), text=$('#pin-text'), remove=$('#remove-pin')
  const badge=$('#pin-target')
  let size, panel, pins=[], active, focused, hide, located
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
    const {id,x,y,target,at_mm,data_at,label_row}=active
    save(id?{update_pin:{id,text:value}}:{add_pin:{x,y,target,at_mm,data_at,label_row,text:value}})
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
  function sync(name,rows,dimensions) {
    size=dimensions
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
    open(locatePin(photo.querySelector('svg'),e.target,(e.clientX-r.left)/r.width,(e.clientY-r.top)/r.height,...size),true)
  }
  function dismiss() {
    if(!active&&!frame.classList.contains('pointing'))return false
    close()
    mode(false)
    return true
  }
  return {sync,anchor,dismiss,place,reveal,area}
}
