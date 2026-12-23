import { t } from './i18n.js'
import { $ } from './common.js'

// Admit only the semantic writer's drawing vocabulary into the live document.
function drawing(raw) {
  const root=new DOMParser().parseFromString(raw,'image/svg+xml').documentElement
  const tags=new Set(['svg','defs','clipPath','g','path','rect','polyline','polygon','ellipse','circle','line','image','text','tspan'])
  if(root.localName!=='svg'||!root.viewBox?.baseVal.width)throw Error(t('无效矢量图'))
  for(const el of [root,...root.querySelectorAll('*')]){
    if(el.namespaceURI!=='http://www.w3.org/2000/svg'||!tags.has(el.localName))throw Error(t('非绘图元素'))
    for(const {localName,value} of el.attributes){
      if(/^on|^style$/i.test(localName) ||
         localName==='href'&&!value.startsWith('data:image/png;base64,') ||
         /url\s*\(/i.test(value)&&!/^url\(#[\w.-]+\)$/.test(value))throw Error(t('不允许的图形属性'))
    }
  }
  return document.importNode(root,true)
}

// Wheel has no end event on macOS. Track the coast separately from the
// visible drag so loading the next SVG cannot re-arm a decaying swipe.
function paging(frame,step) {
  const reduced=matchMedia('(prefers-reduced-motion: reduce)')
  let travel=0, coast=0, last=0, magnitude=0, paused=false, release, motion
  function settle() {
    clearTimeout(release)
    motion?.cancel()
    travel=0
    frame.classList.remove('tracking')
    frame.style.translate=''
  }
  reduced.addEventListener('change',settle)
  function move(dx,time) {
    const gap=time-last, amount=Math.abs(dx), dir=Math.sign(dx)
    // A slow tail can include large gaps. Require a new burst after
    // a pause, a full stop or a real reversal (ignore one-pixel jitter).
    if(gap>160){paused=true;travel=0}
    const fresh=gap>800||paused&&amount>magnitude+1
    last=time
    magnitude=amount
    if(coast&&!fresh&&(dir===coast||amount<3))return
    coast=0
    paused=false
    motion?.cancel()
    travel+=dx
    const limit=Math.min(76,frame.clientWidth*.15)
    const distance=Math.abs(travel), sign=Math.sign(travel)
    const edge=$(sign>0?'#following':'#previous').disabled
    const shift=limit*distance/(limit+distance)*(edge ? .5 : 1)
    frame.classList.add('tracking')
    if(!reduced.matches)frame.style.translate=-sign*shift+'px'
    clearTimeout(release)
    const flick=gap>0&&gap<60&&amount/gap>1&&distance>=limit*.55&&dir===sign
    if(edge||distance<limit&&!flick){
      release=setTimeout(settle,110)
      return
    }
    coast=sign
    step(sign)
    // Animate this swipe's preview immediately. A later keyboard step cancels
    // it via settle(), even if the network responses arrive in reverse order.
    if(!reduced.matches){
      const offset=sign*Math.min(52,frame.clientWidth*.1)
      motion=frame.animate([{translate:offset+'px',opacity:.65},{translate:'0px',opacity:1}],
        {duration:280,easing:getComputedStyle(frame).getPropertyValue('--ease')})
    }
  }
  return {
    move,settle,
    reset(){
      settle()
      coast=magnitude=last=0
      paused=false
    }
  }
}

export function canvasView(step,pins,onZoom) {
  const frame=$('#viewport'), photo=$('#photo'), markers=$('#markers')
  const slider=$('#zoom'), percent=$('#percent')
  const swipe=paging(frame,step)
  let scale=1,x=0,y=0,drag,gesture,snap
  const clamp=(n,b)=>Math.max(-b,Math.min(n,b))
  function paint(rect) {
    const child=photo.firstElementChild
    const box=child?.viewBox?.baseVal || (child instanceof HTMLCanvasElement && child)
    if(!box?.width||!box.height)return
    const frameBox=rect||frame.getBoundingClientRect()
    const {width,height,left,top}=scale===1?pins.area(frameBox.width,frameBox.height,box.width/box.height):
      {width:frameBox.width,height:frameBox.height,left:0,top:0}
    if(!width||!height)return
    const fit=Math.min(width/box.width,height/box.height)
    const w=box.width*fit, h=box.height*fit
    x=clamp(x,w*(scale-1)/2)
    y=clamp(y,h*(scale-1)/2)
    const bounds={width:w*scale+'px',height:h*scale+'px',
      left:left+(width-w*scale)/2+x+'px',top:top+(height-h*scale)/2+y+'px'}
    Object.assign(photo.style,bounds)
    Object.assign(markers.style,bounds)
    pins.place()
  }
  function zoom(value,event) {
    clearTimeout(snap)
    const next=Math.max(1,Math.min(4,value))
    const box=frame.getBoundingClientRect()
    const cx=event?event.clientX-box.left-box.width/2:0
    const cy=event?event.clientY-box.top-box.height/2:0
    x=cx+(x-cx)*next/scale
    y=cy+(y-cy)*next/scale
    if(next>1)onZoom()
    scale=next
    slider.value=100*scale
    slider.style.setProperty('--fill',(scale-1)*100/3+'%')
    percent.textContent=Math.round(100*scale)+'%'
    frame.classList.toggle('magnified',scale>1)
    paint(box)
  }
  function pinch(value,e) {
    swipe.settle()
    const shrinking=value<scale
    zoom(value,e)
    if(shrinking&&scale>1&&scale<=1.05+Number.EPSILON){
      snap=setTimeout(()=>zoom(1),140)
    }
  }
  slider.oninput=()=>zoom(Number(slider.value)/100)
  percent.onclick=()=>zoom(1)
  frame.addEventListener('wheel',e=>{
    if(!e.ctrlKey&&e.target.closest('textarea'))return
    e.preventDefault()
    if(gesture)return
    const unit=[1,16,frame.clientHeight][e.deltaMode]
    const dx=e.deltaX*unit, dy=e.deltaY*unit
    if(e.ctrlKey){
      if(dy)pinch(scale*Math.exp(-dy*.01),e)
      return
    }
    if(scale>1){
      x-=dx
      y-=dy
      return paint()
    }
    if(Math.abs(dx)>Math.abs(dy))swipe.move(dx,e.timeStamp)
  },{passive:false})
  frame.addEventListener('gesturestart',e=>{e.preventDefault();clearTimeout(snap);gesture=scale})
  frame.addEventListener('gesturechange',e=>{e.preventDefault();pinch(gesture*e.scale,e)})
  frame.addEventListener('gestureend',e=>{
    e.preventDefault()
    gesture=null
    if(scale<=1.05+Number.EPSILON)zoom(1)
  })
  photo.onpointerdown=e=>{
    if(e.button||!e.isPrimary||frame.classList.contains('pointing')||scale===1)return
    photo.setPointerCapture(e.pointerId)
    drag={x,y,left:e.clientX,top:e.clientY}
  }
  photo.onpointermove=e=>{
    if(!drag||!photo.hasPointerCapture(e.pointerId))return
    x=drag.x+e.clientX-drag.left
    y=drag.y+e.clientY-drag.top
    paint()
  }
  photo.onlostpointercapture=()=>{drag=null}
  photo.onclick=e=>{if(photo.firstElementChild?.viewBox)pins.anchor(e)}
  frame.onclick=e=>{if(e.target===frame)pins.dismiss()}
  const observer=new ResizeObserver(()=>paint())
  observer.observe(frame)
  observer.observe($('#pin-form'))
  return {
    clear(closed=false){
      if(closed)swipe.reset()
      else swipe.settle()
      drag=gesture=null
      photo.replaceChildren()
      photo.removeAttribute('style')
      markers.removeAttribute('style')
      pins.dismiss()
      zoom(1)
    },
    // Copy the current decoded pixels once. A second Image with the same URL
    // can still be empty on the first frame (no-store / cold cache).
    preview(thumbnail){
      if(!thumbnail?.complete||!thumbnail.naturalWidth||!thumbnail.naturalHeight)return
      const bitmap=document.createElement('canvas')
      bitmap.width=thumbnail.naturalWidth
      bitmap.height=thumbnail.naturalHeight
      const context=bitmap.getContext('2d')
      if(!context)return
      context.drawImage(thumbnail,0,0)
      photo.replaceChildren(bitmap)
      paint()
      return bitmap
    },
    show(raw,label,pin){
      const svg=drawing(raw)
      svg.setAttribute('aria-label',label)
      svg.setAttribute('role','img')
      photo.replaceChildren(svg)
      if(pin)pins.reveal(pin)
      paint()
    }
  }
}
