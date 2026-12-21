import { $ } from './common.js'

// Admit only the semantic writer's drawing vocabulary into the live document.
function drawing(raw) {
  const root=new DOMParser().parseFromString(raw,'image/svg+xml').documentElement
  const tags=new Set(['svg','defs','clipPath','g','path','rect','polyline','polygon','ellipse','circle','line','image','text','tspan'])
  if(root.localName!=='svg'||!root.viewBox?.baseVal.width)throw Error('无效矢量图')
  for(const el of [root,...root.querySelectorAll('*')]){
    if(el.namespaceURI!=='http://www.w3.org/2000/svg'||!tags.has(el.localName))throw Error('非绘图元素')
    for(const {localName,value} of el.attributes){
      if(/^on|^style$/i.test(localName) ||
         localName==='href'&&!value.startsWith('data:image/png;base64,') ||
         /url\s*\(/i.test(value)&&!/^url\(#[\w.-]+\)$/.test(value))throw Error('不允许的图形属性')
    }
  }
  return document.importNode(root,true)
}

export function canvasView(step,pins) {
  const frame=$('#viewport'), photo=$('#photo'), markers=$('#markers')
  const slider=$('#zoom'), percent=$('#percent')
  let scale=1,x=0,y=0,drag,gesture,swipe=0,switched=false,last=0
  const clamp=(n,b)=>Math.max(-b,Math.min(n,b))
  function paint() {
    const box=photo.firstElementChild?.viewBox.baseVal
    if(!box)return
    const {width,height}=frame.getBoundingClientRect()
    if(!width||!height)return
    const fit=Math.min(width/box.width,height/box.height)
    const w=box.width*fit, h=box.height*fit
    x=clamp(x,w*(scale-1)/2)
    y=clamp(y,h*(scale-1)/2)
    const bounds={width:w*scale+'px',height:h*scale+'px',
      left:(width-w*scale)/2+x+'px',top:(height-h*scale)/2+y+'px'}
    Object.assign(photo.style,bounds)
    Object.assign(markers.style,bounds)
    pins.place()
  }
  function zoom(value,event) {
    const next=Math.max(1,Math.min(4,value))
    const box=frame.getBoundingClientRect()
    const cx=event?event.clientX-box.left-box.width/2:0
    const cy=event?event.clientY-box.top-box.height/2:0
    x=cx+(x-cx)*next/scale
    y=cy+(y-cy)*next/scale
    scale=next
    slider.value=100*scale
    slider.style.setProperty('--fill',(scale-1)*100/3+'%')
    percent.textContent=Math.round(100*scale)+'%'
    frame.classList.toggle('magnified',scale>1)
    paint()
  }
  slider.oninput=()=>zoom(Number(slider.value)/100)
  percent.onclick=()=>zoom(1)
  frame.addEventListener('wheel',e=>{
    if(!e.ctrlKey&&e.target.closest('textarea'))return
    e.preventDefault()
    if(gesture)return
    const unit=[1,16,frame.clientHeight][e.deltaMode]
    const dx=e.deltaX*unit, dy=e.deltaY*unit
    if(e.ctrlKey)return zoom(scale*Math.exp(-dy*.01),e)
    if(scale>1){
      x-=dx
      y-=dy
      return paint()
    }
    // One turn per swipe, including its inertial tail.
    if(e.timeStamp-last>220){swipe=0;switched=false}
    last=e.timeStamp
    if(switched||Math.abs(dx)<=Math.abs(dy))return
    swipe+=dx
    if(Math.abs(swipe)>=58){
      switched=true
      step(Math.sign(swipe))
    }
  },{passive:false})
  frame.addEventListener('gesturestart',e=>{e.preventDefault();gesture=scale})
  frame.addEventListener('gesturechange',e=>{e.preventDefault();zoom(gesture*e.scale,e)})
  frame.addEventListener('gestureend',e=>{e.preventDefault();gesture=null})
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
  photo.onclick=pins.anchor
  frame.onclick=e=>{if(e.target===frame)pins.dismiss()}
  new ResizeObserver(paint).observe(frame)
  return {
    clear(){
      drag=gesture=null
      photo.replaceChildren()
      pins.dismiss()
      zoom(1)
    },
    show(raw,label){
      const svg=drawing(raw)
      svg.setAttribute('aria-label',label)
      svg.setAttribute('role','img')
      photo.replaceChildren(svg)
      paint()
    }
  }
}
