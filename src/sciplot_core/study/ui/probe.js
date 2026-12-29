import { $ } from './common.js'
import { t } from './i18n.js'

// Index in page millimetres. Zoom changes the query radius, never the data.
function targets(width,height){
  const cells=new Map(), step=Math.max(width,height)/96
  const index=v=>Math.floor(v/step)
  function visit([l,t,r,b],use){
    for(let i=index(l);i<=index(r);i++)for(let j=index(t);j<=index(b);j++)use(i*512+j)
  }
  function add({points,...group}){
    for(const p of points){
      const {x_mm:x,y_mm:y,bounds=[x,y,x,y]}=p
      const hit={x,y,bounds,group,p}
      visit(bounds,k=>{
        if(!cells.has(k))cells.set(k,[])
        cells.get(k).push(hit)
      })
    }
  }
  function at(e,rect){
    const sx=rect.width/width,sy=rect.height/height
    const x=Math.min(width,Math.max(0,(e.clientX-rect.left)/sx))
    const y=Math.min(height,Math.max(0,(e.clientY-rect.top)/sy))
    let best, distance=100
    visit([x-10/sx,y-10/sy,x+10/sx,y+10/sy],k=>{
      for(const hit of cells.get(k)||[]){
        const [l,t,r,b]=hit.bounds
        const d=(Math.max(0,l-x,x-r)*sx)**2+(Math.max(0,t-y,y-b)*sy)**2
        if(d<=distance){best=hit;distance=d}
      }
    })
    return best||{x,y}
  }
  return {width,height,add,at}
}

function observation(panel,hit){
  const {view,layer,sample,axes}=hit.group
  const {row,specimen,bounds,x_mm,y_mm,...data}=hit.p
  const source=[panel,view,layer,sample,specimen,'#'+row].filter(Boolean).join(' · ')
  const values=Object.entries(data).filter(([k])=>
    !(data.category!==undefined&&k==='x'||(data.before!==undefined||data.value!==undefined)&&k==='y'||
      (k.endsWith('_low')||k.endsWith('_high'))&&data['d'+k[0]]!==undefined))
    .map(([k,v])=>k+' = '+v+(data['d'+k]!==undefined?' ± '+data['d'+k]:'')+(axes[k]?.[1]?' '+axes[k][1]:''))
  return [source,values.join('   ')]
}

function caliperReadout(a,b){
  const dx=b.x-a.x,dy=b.y-a.y
  const mm=n=>n.toFixed(3)
  const distances='Δmm '+mm(Math.hypot(dx,dy))+'   ↔ '+mm(dx)+'   ↕ '+mm(dy)
  const deltas=[]
  for(const k of ['x','y']){
    const left=a.group?.axes[k],right=b.group?.axes[k]
    if(!left||!right||left[0]!==right[0]||left[1]!==right[1])continue
    const d=b.p[k]-a.p[k]
    if(Number.isFinite(d))deltas.push('Δ'+k.toUpperCase()+' = '+Number(d.toPrecision(12))+' '+left[1])
  }
  return [distances,deltas.join('   ')]
}

export function dataProbe(points){
  const photo=$('#photo'),frame=$('#viewport'),switcher=$('#caliper')
  const overlay=$('#probe'),ring=$('#probe-ring'),line=$('#probe-line'),card=$('#probe-card')
  const title=$('#probe-source'),value=$('#probe-value'),copy=$('#copy-point')
  let map,ticket,panel,start,held,last,expiry,skip=false,active=false
  card.addEventListener('pointerenter',()=>clearTimeout(expiry))
  card.addEventListener('pointerleave',()=>{if(overlay.hidden)clear()})
  function clear(){
    clearTimeout(expiry)
    overlay.hidden=card.hidden=true
    last=null
  }
  function mode(on){
    active=on
    switcher.setAttribute('aria-pressed',String(on))
    frame.classList.toggle('measuring',on)
  }
  switcher.onclick=()=>mode(!active)
  function cancel(){
    const was=!!start||active
    start=held=null
    mode(false)
    clear()
    return was
  }
  function reset(){
    cancel()
    ticket=map=null
    delete photo.dataset.points
  }
  async function load(name,generation,proposal_id){
    reset()
    panel=name
    const current=ticket={}
    let offset=0
    try{
      do{
        const page=await points({panel:name,base_generation:generation,points_offset:offset,proposal_id})
        if(ticket!==current||page.generation!==generation)return
        if(!offset)map=targets(page.width_mm,page.height_mm)
        for(const layer of page.layers)map.add(layer)
        offset=page.next_offset
      }while(offset)
      photo.dataset.points='ready'
    }catch{
      // An obsolete revision must not leave targets on a newer vector.
      if(ticket===current)reset()
    }
  }
  function draw(e){
    if(!map||!photo.firstElementChild||!$('#pin-form').hidden)return clear()
    const r=photo.getBoundingClientRect()
    if(!r.width||!r.height)return clear()
    const hit=map.at(e,r)
    if(!hit.p&&!start){
      // The ring leaves at 10px. Allow travel to the copy button.
      if(!overlay.hidden){
        overlay.hidden=true
        expiry=setTimeout(clear,900)
      }
      return
    }
    clearTimeout(expiry)
    if(overlay.hidden)last=null
    if(!start&&last===hit)return
    last=hit
    const box=frame.getBoundingClientRect()
    const x=p=>r.left-box.left+p.x*r.width/map.width
    const y=p=>r.top-box.top+p.y*r.height/map.height
    const cx=x(hit),cy=y(hit)
    ring.setAttribute('cx',cx)
    ring.setAttribute('cy',cy)
    line.style.display=start?'':'none'
    if(start){
      for(const [k,v] of Object.entries({x1:x(start),y1:y(start),x2:cx,y2:cy}))line.setAttribute(k,v)
    }
    const [address,readout]=start?caliperReadout(start,hit):observation(panel,hit)
    title.textContent=address
    value.textContent=readout
    copy.hidden=!!start
    copy.textContent=t('复制')
    card.classList.toggle('opposite',cx>box.width/2)
    overlay.hidden=card.hidden=false
  }
  async function write(){
    if(!last?.p||start)return
    const hit=last
    const {group,p}=hit
    const text=JSON.stringify({panel,view:group.view,layer:group.layer,sample:group.sample,...p})
    try{
      await navigator.clipboard.writeText(text)
      if(hit===last)copy.textContent=t('已复制')
    }catch{
      const area=document.createElement('textarea')
      card.append(area)
      area.value=text
      area.select()
      const done=document.execCommand('copy')
      area.remove()
      if(done)copy.textContent=t('已复制')
      else value.textContent=text
    }
  }
  copy.onclick=write
  document.addEventListener('keydown',e=>{
    if(!card.hidden&&!start&&e.key.toLowerCase()==='c'&&!e.target.matches('input,textarea')){
      e.preventDefault()
      write()
    }
  })
  photo.addEventListener('pointerdown',e=>{
    skip=false
    clear()
    if(!map||!e.isPrimary||e.button||!$('#pin-form').hidden||!(active||e.shiftKey))return
    e.stopImmediatePropagation()
    e.preventDefault()
    skip=true
    start=map.at(e,photo.getBoundingClientRect())
    held=e.pointerId
    photo.setPointerCapture(held)
    draw(e)
  },true)
  photo.addEventListener('pointermove',e=>{
    if(held===e.pointerId)e.stopImmediatePropagation()
    else if(e.buttons||!e.isPrimary||e.pointerType==='touch')return
    draw(e)
  },true)
  for(const event of ['pointerup','pointercancel','lostpointercapture']){
    photo.addEventListener(event,e=>{
      if(held!==e.pointerId)return
      e.stopImmediatePropagation()
      start=held=null
      clear()
    },true)
  }
  photo.addEventListener('click',e=>{
    if(skip){skip=false;e.stopImmediatePropagation()}
  },true)
  frame.addEventListener('pointerleave',()=>{if(!start)clear()})
  window.addEventListener('blur',cancel)
  return {clear,cancel,reset,load}
}
