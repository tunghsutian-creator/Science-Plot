import { t } from './i18n.js'
import { $ } from './common.js'

export function pinLabel(target) {
  if(!target)return ''
  const [kind,...segments]=target.split(':')
  const label={axis:t('坐标轴'),decoration:t('辅助线'),guide:t('图例'),view:t('视图'),layer:t('数据图层'),panel:t('整张分图')}[kind]
  return [label||kind,...segments].join(' · ')
}

function inverse(d,axis,f){
  const [a,b,scale]=d[axis+'Domain'].split(',')
  if(d[axis+'Direction']==='descending')f=1-f
  if(scale==='log')return Math.exp(Math.log(+a)*(1-f)+Math.log(+b)*f)
  return (+a)*(1-f)+(+b)*f
}

function inDomain(d){
  // Vertical curves already carry rotated, physical x/y domains in the SVG.
  return d.xDomain&&d.yDomain&&(!d.viewType||(d.viewType==='axis_break'&&d.segment!==undefined))
}

function region(start,end,width,height){
  const [x0,x1]=[Math.min(start[0],end[0]),Math.max(start[0],end[0])]
  const [y0,y1]=[Math.min(start[1],end[1]),Math.max(start[1],end[1])]
  const x=(x0+x1)/2,y=(y0+y1)/2
  const box_mm=[x0*width,y0*height,(x1-x0)*width,(y1-y0)*height].map(v=>+v.toFixed(2))
  return {kind:'box',x,y,box:[x0,y0,x1,y1],box_mm,at_mm:[x*width,y*height],target:'panel',targets_in_box:[],text:''}
}

export function locateBox(svg,pin,width,height){
  if(!svg)return pin
  const [x0,y0,x1,y1]=pin.box
  const frame=svg.getBoundingClientRect()
  const targets=new Set()
  for(const node of svg.querySelectorAll('[data-target]')){
    const rect=node.getBoundingClientRect()
    if((rect.width||rect.height)&&rect.right>=frame.left+x0*frame.width&&rect.left<=frame.left+x1*frame.width&&
       rect.bottom>=frame.top+y0*frame.height&&rect.top<=frame.top+y1*frame.height)targets.add(node.dataset.target)
    if(targets.size===16)break
  }
  pin.targets_in_box=[...targets]
  pin.target=pin.targets_in_box.find(id=>/^(decoration|layer|axis|guide):/.test(id))||pin.targets_in_box[0]||'panel'
  const hits=[]
  for(const {dataset:d} of svg.querySelectorAll('g[data-view-id]')){
    const [l,t,w,h]=d.plotMm.split(',').map(Number)
    const left=Math.max(l,x0*width),right=Math.min(l+w,x1*width)
    const top=Math.max(t,y0*height),bottom=Math.min(t+h,y1*height)
    if(right<=left||bottom<=top)continue
    const fraction=(right-left)*(bottom-top)/((x1-x0)*width*(y1-y0)*height)
    if(d.viewType==='axis_break'&&fraction<1-1e-10)continue
    if(fraction>=.5-1e-10)hits.push({d,fraction,area:w*h,a:(left-l)/w,b:(top-t)/h,c:(right-l)/w,e:(bottom-t)/h})
  }
  // Prefer a contained inset over the surrounding plot. Never infer a raw
  // interval through a foreground break, waterfall, or raster.
  hits.sort((a,b)=>a.area-b.area)
  const hit=hits.find(item=>item.fraction>=1-1e-10)||hits[0]
  if(!hit)return pin
  const {d,fraction,a,b,c,e}=hit,view_id=d.viewId
  pin.target=d.target
  if(fraction>=1-1e-10)pin.view_relative_box={view_id,box:[a,b,c-a,e-b].map(n=>+n.toFixed(10))}
  if(inDomain(d)){
    const range=(axis,u,v)=>[u,v].map(f=>+inverse(d,axis,f).toPrecision(12)).sort((a,b)=>a-b)
    const x=range('x',a,c),y=range('y',1-e,1-b)
    if([...x,...y].every(Number.isFinite)&&x[0]<x[1]&&y[0]<y[1])pin.data_box={view_id,x,y}
  }
  return pin
}

export function locatePin(svg,element,x,y,width,height){
  const at_mm=[x*width,y*height]
  const target=element.closest('[data-target]')?.dataset.target||'panel'
  const result={kind:'point',x,y,at_mm,target,text:''}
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
  if(!inDomain(d))return result
  const point={view_id:d.viewId,x:inverse(d,'x',(at_mm[0]-l)/w),y:inverse(d,'y',1-(at_mm[1]-t)/h)}
  if(Number.isFinite(point.x)&&Number.isFinite(point.y))result.data_at=point
  return result
}

// Markers move with the artwork. The editor stays at screen size, inside the viewport.
export function annotations(write) {
  const frame=$('#viewport'), photo=$('#photo'), layer=$('#markers'), point=$('#point')
  const card=$('#pin-form'), text=$('#pin-text'), remove=$('#remove-pin')
  const badge=$('#pin-target')
  let size, panel, pins=[], active, focused, hide, located
  let selection, consumeClick=false
  function cancelSelection(){
    if(!selection)return
    selection.marker?.remove()
    selection=null
  }
  function mode(on) {
    cancelSelection()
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
  function positionBox(b,pin){
    const [x,y,right,bottom]=pin.box
    b.pin=pin
    b.classList.add('box-pin')
    Object.assign(b.style,{left:x*100+'%',top:y*100+'%',width:(right-x)*100+'%',height:(bottom-y)*100+'%'})
    b.dataset.measure=pin.box_mm.slice(2).map(n=>n.toFixed(2)).join(' × ')+' mm'
  }
  function dot(pin,i) {
    const b=document.createElement('button')
    b.type='button'
    b.pin=pin
    b.className='marker'+(pin.id?'':' pending')
    b.setAttribute('aria-label',(pin.box?t('区域批注'):t('定点批注'))+' '+(i+1))
    b.style.left=pin.x*100+'%'
    b.style.top=pin.y*100+'%'
    b.innerHTML=`<span>${i+1}</span>`
    if(pin.box)positionBox(b,pin)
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
    const label=[pinLabel(pin.target),b.dataset.measure].filter(Boolean).join(' · ')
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
    const {id}=active
    save(id?{update_pin:{id,text:value}}:{add_pin:{...active,text:value}})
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
    cancelSelection()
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
  function coordinates(e){
    const r=photo.getBoundingClientRect()
    const clamp=v=>Math.max(0,Math.min(1,v))
    return [clamp((e.clientX-r.left)/r.width),clamp((e.clientY-r.top)/r.height)]
  }
  photo.addEventListener('pointerdown',e=>{
    consumeClick=false
    if(!frame.classList.contains('pointing')||e.button||!e.isPrimary||!photo.firstElementChild)return
    selection={id:e.pointerId,element:e.target,start:coordinates(e),x:e.clientX,y:e.clientY}
    photo.setPointerCapture(e.pointerId)
  })
  function dragPin(e){
    const s=selection
    if(!s||s.id!==e.pointerId)return
    const end=coordinates(e)
    if(Math.hypot(e.clientX-s.x,e.clientY-s.y)<5){
      s.marker?.remove()
      s.marker=null
      if(e.type==='pointerup')return locatePin(photo.querySelector('svg'),s.element,...end,...size)
      return
    }
    // A perfectly horizontal/vertical stroke still encloses one screen pixel.
    const r=photo.getBoundingClientRect()
    for(const [i,pixels] of [r.width,r.height].entries()){
      if(end[i]===s.start[i])end[i]+=(end[i]>.5?-1:1)/pixels
    }
    const pin=region(s.start,end,...size)
    if(e.type==='pointerup')return locateBox(photo.querySelector('svg'),pin,...size)
    if(!s.marker)s.marker=dot(pin,pins.length)
    else positionBox(s.marker,pin)
  }
  photo.addEventListener('pointermove',dragPin)
  photo.addEventListener('pointerup',e=>{
    const pin=dragPin(e)
    if(!pin)return
    consumeClick=true
    cancelSelection()
    open(pin,true)
  })
  for(const name of ['pointercancel','lostpointercapture']){
    photo.addEventListener(name,e=>{if(selection?.id===e.pointerId)cancelSelection()})
  }
  // Do not re-open the proof card or dismiss the editor with the compatibility click.
  photo.addEventListener('click',e=>{
    if(consumeClick){consumeClick=false;e.stopImmediatePropagation()}
  },true)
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
