// Run with Node and an existing Playwright installation. Uses an isolated HOME and loopback only.
const {chromium}=require('playwright')
const {spawn,execFileSync}=require('node:child_process')
const fs=require('node:fs')
const path=require('node:path')
const {once}=require('node:events')
const assert=require('node:assert/strict')
const {setTimeout:delay}=require('node:timers/promises')
const cli=process.env.SCIPLOT_TEST_COMMAND||path.resolve('skill/scripts/sciplot')
fs.mkdirSync('.tmp_verify',{recursive:true})
const tmp=fs.mkdtempSync(path.resolve('.tmp_verify/browser-'))
const env={...process.env,HOME:tmp,TMPDIR:tmp,SCIPLOT_NO_DAEMON:'1',SCIPLOT_NO_BROWSER:'1'}
const A=path.join(tmp,'A'), B=path.join(tmp,'B')
const errors=[]
const sample='X,Y,Z\n1,1,3\n2,2,9\n3,3,5\n'
let server,url,browser,serial=0
function study(root,op,args={}){
  return JSON.parse(execFileSync(cli,['study',root,'--request',JSON.stringify({op,...args}),'--json'],{env,stdio:['ignore','pipe','pipe']}))
}
function setup(root,title,y,csv=sample){
  study(root,'init',{title})
  fs.writeFileSync(root+'/prepared/in.csv',csv)
  const f={name:'Fig1a',panel_size:'60x55',rule_id:'composite_plot',source:'prepared/in.csv',x:'X',y,layers:[{type:'line'}]}
  const p=study(root,'propose',{kind:'create',figures:[f]})
  study(root,'accept',{proposal_id:p.proposal_id})
}
async function start(root,port='0'){
  server=spawn(cli,['serve',root,'--port',port,'--no-open'],{env,stdio:['ignore','pipe','inherit']})
  url=(await once(server.stdout,'data'))[0].toString().trim()
  assert.match(url,/^http:\/\/127\.0\.0\.1:\d+$/)
  if(port!=='0')assert.equal(new URL(url).port,port)
}
async function stop(){
  if(server?.exitCode===null&&server.signalCode===null){
    const end=once(server,'exit')
    server.kill('SIGINT')
    await end
  }
}
async function rpc(method,params,relay=false){
  const res=await fetch(url+'/mcp',{method:'POST',headers:{'Content-Type':'application/json',Accept:'application/json, text/event-stream'},
    body:JSON.stringify({jsonrpc:'2.0',id:++serial,method,params})})
  const {result,error}=await res.json()
  assert(!error,JSON.stringify(error))
  // A host forwards structured tool errors to the iframe. Only the initiating view owns them.
  if(!relay)assert(!result.isError,JSON.stringify(result?.structuredContent?.message))
  return result
}
const call=(name,args)=>rpc('tools/call',{name:'sciplot_'+name,arguments:args})
async function page(){
  const p=await browser.newPage({viewport:{width:1280,height:860},locale:'zh-CN'})
  p.setDefaultTimeout(12000)
  p.on('pageerror',e=>errors.push(e.message))
  p.on('console',m=>{if(['warning','error'].includes(m.type()))errors.push(m.text())})
  return p
}
async function reconnect(){
  const p=await page()
  await p.goto(url)
  await p.click('.tile')
  await p.fill('#note','draft A')
  await p.waitForSelector('#photo svg')
  assert.match(await p.title(),/Alpha/)
  const port=new URL(url).port
  await stop()
  await start(B,port)
  await p.waitForFunction(()=>document.title.includes('Beta'))
  await p.locator('.tile').click()
  assert.equal(await p.inputValue('#note'),'original B')
  await p.close()
}
function reviewedChange(root){
  const accept=p=>study(root,'accept',{proposal_id:p.proposal_id})
  const place=row=>accept(study(root,'propose',{kind:'compose',group:'Fig1',
    cells:[{row,col:0,kind:'panel',panel:'Fig1a'}]}))
  place(0)
  fs.writeFileSync(root+'/prepared/in.csv',sample.replace('2,2,9','2,8,9'))
  accept(study(root,'rebuild'))
  place(1)
  const history_id=study(root,'history').history[1].id
  return study(root,'rollback',{history_id})
}
async function checkSides(root){
  const images=root.locator('[data-side] img')
  await images.nth(1).waitFor()
  const src=await images.evaluateAll(async els=>{
    await Promise.all(els.map(el=>el.decode()))
    return els.map(el=>el.src)
  })
  assert.equal(src.length,2)
  assert.notEqual(src[0],src[1])
  await root.locator('.warning').first().waitFor()
  assert.equal(await root.locator('.proof .compare img').count(),2)
}
const filteredPaper=path.join(tmp,'Filtered')
async function checkGlass(p){
  await p.locator('header[data-lens]').waitFor()
  await p.evaluate(()=>{
    const holder=document.createElement('div')
    holder.id='dynamic'
    const menu=document.createElement('div')
    menu.className='glass'
    menu.popover='auto'
    menu.style.width='146px'
    menu.textContent='SciPlot'
    holder.append(menu)
    document.body.append(holder)
    menu.showPopover()
  })
  const menu=p.locator('#dynamic [data-lens]')
  await menu.waitFor()
  const lens=await menu.evaluate(el=>el.style.getPropertyValue('--lens').match(/#([\w-]+)/)[1])
  assert.equal(await p.locator('#'+lens).count(),1)
  const size=await menu.getAttribute('data-lens')
  await menu.evaluate(el=>el.style.width='196px')
  await p.waitForFunction(size=>{
    const layer=document.querySelector('#dynamic [data-lens]')
    return layer&&layer.dataset.lens!==size
  },size)
  await menu.evaluate(el=>el.classList.remove('glass'))
  await p.locator('#'+lens).waitFor({state:'detached'})
  await p.locator('#dynamic [popover]').evaluate(el=>el.classList.add('glass'))
  await menu.waitFor()
  const next=await menu.evaluate(el=>el.style.getPropertyValue('--lens').match(/#([\w-]+)/)[1])
  await p.locator('#dynamic').evaluate(el=>el.remove())
  await p.locator('#'+next).waitFor({state:'detached'})
  assert(await p.locator('header[data-lens]').isVisible())
}

async function checkPinLink(host,edit){
  const current=edit?'检查横轴单位':'复核横轴单位'
  const more=host.locator('[data-more=S1a]')
  assert.match(await more.innerText(),/另 1 条/)
  assert.equal(await host.locator('.pin-entry:visible').count(),1)
  assert.match(await host.locator('.pin-label').first().innerText(),/signal/)
  await more.press('Enter')
  const pin=host.locator('details .pin-entry')
  await pin.waitFor()
  assert.match(await pin.innerText(),/坐标轴/)
  await pin.click()
  await host.locator('#photo svg').waitFor()
  await host.locator('.marker.active:focus').waitFor()
  assert.equal(await host.locator('.marker.active').textContent(),'2')
  assert.equal(await host.locator('#pin-text').inputValue(),current)
  assert.equal(await host.locator('#pin-target').textContent(),'坐标轴 · main · x')
  const card=await host.locator('#pin-form').boundingBox(), plot=await host.locator('#photo').boundingBox()
  assert(card.y>=plot.y+plot.height||card.x>=plot.x+plot.width||
    card.y+card.height<=plot.y||card.x+card.width<=plot.x)
  if(edit){
    await host.locator('#pin-text').fill('复核横轴单位')
    await host.locator('#pin-text').press('Enter')
    await host.locator('#pin-form').waitFor({state:'hidden'})
  }else{
    assert.equal(await host.locator('#position').textContent(),'1/1')
    await host.locator('.marker.active').press('Escape')
    const editor=host.locator('#pin-form')
    assert(await editor.evaluate(el=>el.hidden&&el.inert))
    await editor.waitFor({state:'hidden'})
  }
  await host.locator('#exit-view').click()
  // Native dialog focus can return to the old row before the close event redraws it.
  await host.locator('details .pin-entry:focus').filter({hasText:'复核横轴单位'}).waitFor()
  await more.click()
  assert.equal(await host.locator('.pin-entry:visible').count(),1)
}

function expectPills(p){
  return p.waitForFunction(()=>['nav.segment','.scope'].every(selector=>{
    const group=document.querySelector(selector)
    const selected=group.querySelector('[aria-pressed=true]')
    if(!group.offsetWidth||!selected)return true
    const box=group.querySelector('.selection-pill').getBoundingClientRect()
    const button=selected.getBoundingClientRect()
    return Math.abs(box.left-button.left)<.1&&Math.abs(box.right-button.right)<.1
  }))
}

async function checkMotion(p){
  const tile='[data-panel=Fig2a]', image=tile+' img'
  const settled=()=>p.waitForFunction(()=>!document.documentElement.dataset.flight&&
    !document.querySelector('[style*="view-transition-name"],#viewer.capturing,#viewer.leaving'))
  // A narrow screen can have wider buttons than a desktop track.
  await p.evaluate(()=>{
    window.escaped=false
    window.addEventListener('resize',()=>{
      for(const pill of document.querySelectorAll('.selection-pill')){
        if(!pill.offsetWidth)continue
        const box=pill.getBoundingClientRect(), track=pill.parentElement.getBoundingClientRect()
        if(box.left<track.left-.1||box.right>track.right+.1)window.escaped=true
      }
    })
  })
  for(const width of [1280,760,420,1280,420]){
    await p.setViewportSize({width,height:564})
    await expectPills(p)
  }
  assert(!await p.evaluate(()=>window.escaped))
  await p.evaluate(()=>{
    const scope=document.querySelector('.scope')
    for(const key of ['si','body','all'])scope.querySelector('[data-scope='+key+']').click()
    window.flights=[]
    const start=document.startViewTransition.bind(document)
    document.startViewTransition=update=>{
      const state={direction:document.documentElement.dataset.flight}
      flights.push(state)
      const transition=start(update)
      transition.ready.then(()=>{
        const names=direction=>getComputedStyle(document.documentElement,
          '::view-transition-'+direction+'(sciplot-figure)').display
        state.layers=[names('old'),names('new')].filter(display=>display!=='none').length
        state.targets=document.querySelectorAll('[style*="view-transition-name"]').length
      },()=>{state.skipped=true})
      return transition
    }
  })
  await expectPills(p)
  await p.locator(image).evaluate(im=>{im.scrollIntoView({block:'center'});return im.decode()})
  const y=await p.evaluate(()=>scrollY)
  assert(y>0)
  await p.locator(image).click()
  await p.waitForSelector('#photo svg')
  await settled()
  await p.click('#exit-view')
  await settled()
  assert.deepEqual(await p.evaluate(()=>flights),['in','out'].map(direction=>({direction,layers:1,targets:1})))
  for(let i=0;i<8;i++){
    await p.locator(image).evaluate(im=>im.click())
    if(i%2)await delay(43)
    await p.locator('#exit-view').evaluate(button=>button.click())
    await p.waitForFunction(()=>!document.querySelector('#viewer').open)
  }
  await settled()
  assert(await p.evaluate(()=>flights.every(f=>f.skipped||f.layers===1&&f.targets===1)))
  await p.locator(image).click()
  await p.waitForSelector('#photo svg')
  await settled()
  const entries=await p.evaluate(()=>flights.length)
  await p.locator('#photo svg').hover()
  await p.waitForFunction(()=>getComputedStyle(document.querySelector('#dock')).opacity==='0.55')
  await p.locator('#note').focus()
  assert.equal(await p.locator('.viewer-bar').evaluate(el=>getComputedStyle(el).opacity),'1')
  await p.click('#following')
  await p.click('#previous')
  await p.waitForSelector('#photo svg')
  await p.click('#exit-view')
  await settled()
  await p.locator(tile+':focus').waitFor()
  assert.equal(await p.evaluate(()=>scrollY),y)
  assert.equal(await p.evaluate(()=>flights.length),entries)
  await p.emulateMedia({reducedMotion:'reduce'})
  await p.locator(image).click()
  await p.waitForSelector('#photo svg')
  await p.click('#exit-view')
  assert.equal(await p.evaluate(()=>flights.length),entries)
  assert(!await p.locator('#viewer').isVisible())
  await p.emulateMedia({reducedMotion:'no-preference'})
}

// Compare pixels as well as transition metadata. A valid named layer can be
// entirely white when the page is scrolled beyond the first viewport.
async function drawingAxes(p,clip){
  const png=await p.screenshot({clip})
  return p.evaluate(async data=>{
    const im=new Image()
    im.src='data:image/png;base64,'+data
    await im.decode()
    const canvas=document.createElement('canvas')
    const w=canvas.width=im.width,h=canvas.height=im.height
    const ctx=canvas.getContext('2d')
    ctx.drawImage(im,0,0)
    const pixels=ctx.getImageData(0,0,w,h).data
    const rows=Array(h).fill(0),cols=Array(w).fill(0)
    for(let y=3;y<h-3;y++)for(let x=3;x<w-3;x++){
      const ink=1-pixels[4*(y*w+x)]/255
      if(ink>.15){rows[y]+=ink;cols[x]+=ink}
    }
    const col=Math.max(...cols),row=Math.max(...rows)
    return {x:cols.indexOf(col),y:rows.indexOf(row),col,row}
  },png.toString('base64'))
}

async function transitionEdges(){
  const root=path.join(tmp,'Motion')
  setup(root,'Motion','Y','X,Y,Z\n1,13,3\n2,25,9\n3,40,5\n')
  const names=Array.from('abcdefghijklmno',suffix=>'Fig1'+suffix)
  const accept=args=>study(root,'accept',{proposal_id:study(root,'propose',args).proposal_id})
  accept({kind:'create',figures:names.slice(1).map((name,i)=>({
    name,panel_size:['120x55','180x55','60x55'][i%3],
    ...(name==='Fig1d'?{
      bindings:{signal:{source:'prepared/in.csv',x:'X',y:'Y',sample_id:'Trace'}},
      views:[{id:'main',rule_id:'ordinary_xy',marks:'line',bindings:['signal'],limits:{x:[0,4],y:[0,100]}},
        {id:'detail',zoom:{view:'main',x:[1,2],y:[10,30]},ticks:{x:[1,2],y:[10,30]},
        placement:{parent_view:'main',anchor:'top-right',padding_mm:2,size_mm:[22,16],margins_mm:[6,2,2,5]}}]
    }:{rule_id:'composite_plot',source:'prepared/in.csv',x:'X',y:'Y',layers:[{type:'line'}]})
  }))})
  accept({kind:'grid',grid:[{id:'Fig1',title:'Body',panels:names}]})
  accept({kind:'compose',group:'Fig1',cells:[
    {row:0,col:0,kind:'panel',panel:'Fig1a'},{row:0,col:2,kind:'panel',panel:'Fig1d'}
  ]})
  await start(root)
  const p=await page()
  await p.setViewportSize({width:760,height:560})
  await p.goto(url)
  await p.locator('.tile img').first().waitFor()
  await p.evaluate(()=>{
    const start=document.startViewTransition.bind(document)
    window.started=0
    document.startViewTransition=callback=>{
      const vt=start(callback)
      const number=++window.started
      vt.ready.then(()=>{
        const a=document.getAnimations().find(a=>a.effect?.pseudoElement==='::view-transition-group(sciplot-figure)')
        if(a&&window.at!=null){a.pause();a.currentTime=window.at}
        window.group=a
        window.ready=number
      },()=>{})
      return vt
    }
  })
  const to=async(name,y)=>{
    // On reload the gallery inserts the tile before attaching its preview.
    const el=p.locator('[data-panel='+name+'] img[src]')
    await p.mouse.move(3,5)
    await el.scrollIntoViewIfNeeded()
    await p.waitForFunction(name=>{
      const im=document.querySelector('[data-panel='+name+'] img[src]')
      return im?.complete&&im.naturalWidth>0
    },name)
    await el.evaluate(async (im,y)=>{await im.decode();scrollBy(0,im.getBoundingClientRect().top-y)},y)
    await delay(205)
    const b=await el.boundingBox()
    const x=b.x+b.width/2
    return {x,y:Math.max(79,b.y+b.height/2),clip:{x:Math.round(b.x),y:Math.round(b.y),width:Math.round(b.width),height:Math.round(b.height)}}
  }
  const arm=ms=>p.evaluate(ms=>{window.at=ms;window.ready=0},ms)
  const pose=async()=>{
    await p.waitForFunction(()=>window.ready===window.started&&window.group)
    return p.evaluate(()=>{
      const css=getComputedStyle(document.documentElement,'::view-transition-group(sciplot-figure)')
      const m=new DOMMatrix(css.transform)
      const radius=getComputedStyle(document.querySelector('.travelling')).borderRadius
      if(!(parseFloat(radius)>0)||css.borderRadius!==radius||css.overflow!=='hidden')
        throw Error('Unclipped figure during transition')
      return [m.e,m.f,parseFloat(css.width)*m.a,parseFloat(css.height)*m.d]
    })
  }
  const clean=()=>p.waitForFunction(()=>!document.documentElement.dataset.flight&&
    !document.querySelector('.travelling,.returning,[style*="view-transition-name"],#viewer.capturing,#viewer.leaving'))
  const end=async()=>{await p.evaluate(()=>window.group.finish());await clean()}
  const exit=async()=>{const b=await p.locator('#exit-view').boundingBox();await p.mouse.click(b.x+b.width/2,b.y+b.height/2)}
  const click=({x,y})=>p.mouse.click(x,y)
  const same=(a,b)=>assert(a.every((v,i)=>Math.abs(v-b[i])<1.2),JSON.stringify({a,b}))

  const origin=await to('Fig1j',140)
  const scroll=await p.evaluate(()=>scrollY)
  assert(scroll>560)
  const before=await drawingAxes(p,origin.clip)
  await arm(52)
  await click(origin)
  const [x,y,w,h]=await pose()
  const box=await p.locator('.travelling').evaluate(el=>[parseFloat(el.style.width),parseFloat(el.style.height)])
  const moving=await drawingAxes(p,{x:Math.round(x+(box[0]-w)/2),y:Math.round(y+(box[1]-h)/2),width:Math.round(w),height:Math.round(h)})
  assert(moving.col>35&&moving.row>35,JSON.stringify(moving))
  await end()
  await p.waitForSelector('#photo svg')
  await arm(259.8)
  await exit()
  await pose()
  const last=await drawingAxes(p,origin.clip)
  await end()
  const after=await drawingAxes(p,origin.clip)
  for(const a of [before,last,after])assert(a.col>15&&a.row>15,JSON.stringify(a))
  for(const a of [before,last])same([a.x,a.y],[after.x,after.y])
  assert.equal(await p.evaluate(()=>scrollY),scroll)

  // Real down/up and Escape hit capture listeners which .click() skips.
  for(const [i,ms] of [50,100,200].entries()){
    const target=await to(['Fig1d','Fig1e','Fig1f'][i],160)
    await arm(ms)
    await click(target)
    const from=await pose()
    await arm(0)
    if(i===1)await p.keyboard.press('Escape')
    else await exit()
    same(from,await pose())
    if(i===0){
      await p.evaluate(()=>{window.group.currentTime=60})
      const back=await pose()
      await arm(0)
      await click(target)
      same(back,await pose())
      await end()
      await arm(240)
      await exit()
      await pose()
    }
    await end()
  }
  const covered=await to('Fig1d',12)
  const count=await p.evaluate(()=>window.started)
  await arm(null)
  await click(covered)
  await p.waitForSelector('#viewer[open]')
  await p.keyboard.press('Escape')
  await p.waitForFunction(()=>!document.querySelector('#viewer').open)
  assert.equal(await p.evaluate(()=>window.started),count)
  await clean()

  await click(await to('Fig1d',155))
  await p.waitForSelector('#photo svg')
  let release
  const hold=new Promise(resolve=>release=resolve)
  await p.route('**/api/svg/**',async r=>{await hold;await r.continue()})
  try{
    await p.mouse.move(320,270)
    await p.mouse.wheel(120,0)
    await p.waitForFunction(()=>document.querySelector('#panel-title').textContent==='Fig1e')
    assert(await p.locator('#photo canvas').isVisible())
    await p.keyboard.press('ArrowLeft')
    assert(await p.locator('#photo canvas').isVisible())
  }finally{release()}
  await p.waitForSelector('#photo svg[aria-label=Fig1d]')
  assert(!await p.locator('#viewport').evaluate(el=>el.getAnimations().some(a=>a.effect.getKeyframes()[0].translate==='52px')))
  const writes=[]
  p.on('request',r=>{if(r.url().endsWith('/context'))writes.push(r.postDataJSON())})
  await exit()
  assert(await p.locator('#viewer.leaving').count())
  await p.evaluate(()=>{
    document.querySelector('#following').click()
    document.querySelector('#finalize').click()
  })
  await p.keyboard.press('ArrowRight')
  await p.keyboard.press('l')
  await p.waitForFunction(()=>!document.querySelector('#viewer').open)
  await clean()
  assert.equal(await p.locator('#panel-title').textContent(),'Fig1d')
  assert(!writes.some(data=>data.selected_panel==='Fig1e'||data.lock||data.unlock))

  // Hold *both* transports. Only a preview from this generation may
  // render, and a late response must not replace a later keyboard selection.
  const pause=async pattern=>{
    let resume
    const gate=new Promise(resolve=>{resume=resolve})
    await p.route(pattern,async r=>{await gate;await r.continue()})
    return resume
  }
  const png=await pause('**/api/preview/Fig1e.png*')
  const svg=await pause('**/api/svg/Fig1e.svg*')
  try{
    await p.reload({waitUntil:'domcontentloaded'})
    await click(await to('Fig1d',155))
    await p.waitForSelector('#photo svg[aria-label=Fig1d]')
    await p.keyboard.press('ArrowRight')
    await p.waitForSelector('#image-loading')
    assert.equal(await p.locator('#photo>*').count(),0)
    png()
    await p.waitForSelector('#photo canvas')
    assert(!await p.locator('#image-loading').isVisible())
    await p.keyboard.press('ArrowLeft')
    const late=p.waitForResponse(r=>r.url().includes('/api/svg/Fig1e.svg'))
    svg()
    await late
    await p.waitForSelector('#photo svg[aria-label=Fig1d]')
    await exit()
    await p.waitForFunction(()=>!document.querySelector('#viewer').open)
  }finally{png();svg()}
  await p.click('[data-tab=compose]')
  await p.locator('.board img[data-art=Fig1d][src]').evaluate(im=>im.decode())
  await p.click('.board img[data-art=Fig1a]')
  const pendingImage=await pause('**/api/preview/Fig1d.png*')
  const pendingVector=await pause('**/api/svg/Fig1d.svg*')
  try{
    await p.click('[data-op=inspect]')
    await p.waitForSelector('#photo svg[aria-label=Fig1a]')
    await p.keyboard.press('ArrowRight')
    await p.waitForSelector('#photo canvas')
    assert(!await p.locator('#image-loading').isVisible())
  }finally{pendingImage();pendingVector()}
  await p.waitForSelector('#photo svg[aria-label=Fig1d]')
  await p.click('#point')
  const series=p.locator('#photo svg g[data-target="layer:detail:signal"] polyline').first()
  await series.waitFor()
  const pt=await series.boundingBox()
  await series.dispatchEvent('click',{clientX:pt.x+pt.width/2,clientY:pt.y+pt.height/2})
  await p.fill('#pin-text','核验放大窗')
  await p.press('#pin-text','Enter')
  await p.locator('#pin-form').waitFor({state:'hidden'})
  const pin=study(root,'brief').context.panel_pins.Fig1d.at(-1)
  assert.equal(pin.target,'layer:detail:signal')
  assert.equal(pin.data_at.view_id,'detail')
  assert(pin.at_mm.length===2 && Math.abs(pin.data_at.x-1.5)<.1 && Math.abs(pin.data_at.y-19)<1)
  await p.close()
  await stop()
}

async function printAdvice(){
  const root=path.join(tmp,'Advice'), p=await page()
  study(root,'init',{title:'Print advice'})
  fs.writeFileSync(root+'/prepared/in.csv',sample)
  await start(root)
  try{
    const f={name:'Fig1a',panel_size:'195x145',rule_id:'composite_plot',
      source:'prepared/in.csv',x:'X',y:'Y',layers:[{type:'line'}]}
    const q=(await call('study_propose',{paper:root,kind:'create',figures:[f]})).structuredContent
    assert(q.layout_ok)
    assert(!q.soft_warnings?.Fig1a)
    await p.goto(url)
    await p.click('[data-tab=reviews]')
    const advice=p.locator('.print-advice:visible')
    await advice.locator('summary').click()
    assert.match(await advice.innerText(),/195 × 145 mm/)
    assert.equal(await advice.locator('li').count(),2)
    assert(await p.isEnabled('[data-action=accept]'))
    await p.click('[data-action=accept]')
    await p.locator('.tile').first().waitFor()
    await p.setViewportSize({width:420,height:800})
    await advice.locator('summary').click()
    assert.match(await advice.innerText(),/7 pt/)
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth))
    assert.deepEqual((await call('study_brief',{paper:root})).structuredContent.soft_warnings,q.soft_warnings)
    const full=(await call('study_brief',{paper:root,scope:'full'})).structuredContent
    assert.deepEqual(full.soft_warnings.Fig1a.map(w=>w.code),['nonstandard_canvas','small_type_ratio'])

    const source='prepared/traces.csv'
    fs.writeFileSync(root+'/'+source,'Strain (%),Tensile stress (MPa),Tensile stress (MPa)\n0,1,4\n1,3,3\n2,4,1\n')
    const traces={name:'Traces',rule_id:'tensile_curve',legend:false,
      series:['A','B'].map((sample_id,i)=>({source,x:0,y:i+1,sample_id,label:sample_id})),
      samples:{A:{color:'#ff0000'},B:{color:'#00a000'}}}
    const request={paper:root,kind:'create',figures:[traces]}
    const ready=(await call('study_preflight',{...request,measure:true})).structuredContent
    assert.equal(ready.status,'ready')
    const pending=(await call('study_propose',request)).structuredContent
    assert(pending.layout_ok)
    const hints=pending.soft_warnings.Traces.filter(w=>w.vision_modes)
    assert.deepEqual(hints,ready.soft_warnings.Traces)
    assert.deepEqual(hints.map(w=>w.code),['cvd_indistinguishable_series','grayscale_indistinguishable_series'])
    assert.match(hints[0].suggestion,/CVD-safe palette/)
    assert.match(hints[1].suggestion,/lightness contrast in grayscale/)
    assert(hints.every(w=>w.suggestion.includes('Preserve line styles for data and fits')))
    await p.reload()
    await p.click('[data-tab=reviews]')
    const review=p.locator('[data-review-panel=Traces] .print-advice')
    for(const lang of ['zh','en']){
      if(lang==='en')await p.evaluate(()=>{
        const el=document.querySelector('#language')
        el.value='en'
        el.dispatchEvent(new Event('change',{bubbles:true}))
      })
      const summary=review.locator('summary')
      await summary.filter({hasText:lang==='zh'?'仅供参考':'Advisory only'}).waitFor()
      if(!await review.evaluate(el=>el.open))await summary.click()
      const text=await review.innerText()
      assert(text.includes('ΔE₀₀ '+hints[0].min_delta_e00))
      assert(text.includes('ΔL* '+hints[1].delta_l_star))
      assert.match(text,lang==='zh'?/灰度印刷/:/grayscale print/)
      assert.match(text,lang==='zh'?/保留实测与拟合线型/:/line styles/i)
      assert(await p.isEnabled('[data-action=accept]'))
    }
  }finally{
    await p.close()
    await stop()
  }
}
async function managedMedia(){
  const root=path.join(tmp,'Media'), p=await page()
  study(root,'init',{title:'Embedded raster'})
  fs.writeFileSync(root+'/prepared/series.csv',sample)
  await p.setContent('<svg width="640" height="480"><rect width="640" height="480" fill="#2e4059"/><circle cx="320" cy="240" r="112" fill="#91c1e1"/></svg>')
  const file=root+'/prepared/field.png'
  await p.locator('svg').screenshot({path:file})
  const f={
    name:'Fig1a',panel_size:'150x77',
    bindings:{scan:{source:'prepared/series.csv',x:'X',y:'Y'}},
    assets:{field:{source:'prepared/field.png',provenance:'Synthetic viewport',
      calibration:{units_per_pixel:0.1,unit:'µm',evidence:'Test scale'}}},
    views:[{id:'image',kind:'media_view',asset_id:'field',width_mm:48,
      scale_bar:{length:10,unit:'µm',at:[435,425],color:'#ffffff'}},
      {id:'curve',rule_id:'ordinary_xy',marks:'line',bindings:['scan'],placement:{row:0,column:1}}]
  }
  const proposal=study(root,'propose',{kind:'create',figures:[f]})
  study(root,'accept',{proposal_id:proposal.proposal_id})
  fs.renameSync(file,root+'/field.offline')
  await start(root)
  try{
    await p.goto(url)
    await p.locator('.tile img').first().click()
    const image=p.locator('#photo svg g[data-target="layer:image:field"] image')
    await image.waitFor()
    assert.match(await image.evaluate(el=>el.href.baseVal),/^data:image\/png;base64,/)
    assert.match(await p.locator('#photo svg').textContent(),/10\s*µm/)
    await p.click('#point')
    const pt=await image.boundingBox()
    await image.dispatchEvent('click',{clientX:pt.x+pt.width/2,clientY:pt.y+pt.height/2})
    await p.fill('#pin-text','检查标尺')
    await p.press('#pin-text','Enter')
    await p.locator('#pin-form').waitFor({state:'hidden'})
    assert.equal(study(root,'brief').context.panel_pins.Fig1a.at(-1).target,'layer:image:field')
    console.log('PASS: managed raster after source removal, scale and semantic pin')
  }finally{await p.close();await stop()}
}

async function filteredGallery(){
  const root=filteredPaper,home=env.HOME
  env.HOME=fs.mkdtempSync(path.join(tmp,'Gallery-'))
  setup(root,'Filtered','Y')
  const accept=args=>study(root,'accept',{proposal_id:study(root,'propose',args).proposal_id})
  accept({kind:'create',figures:['Fig1b','Fig2a','S1a'].map(name=>({
    name,panel_size:({Fig1b:'120x55',Fig2a:'180x55'})[name]||'60x55',
    rule_id:'composite_plot',source:'prepared/in.csv',x:'X',y:'Z',layers:[{type:'line'}]
  }))})
  accept({kind:'grid',grid:[
    {id:'Fig1',title:'First',panels:['Fig1a','Fig1b']},
    {id:'Fig2',title:'Second',panels:['Fig2a']},
    {id:'SI',title:'Extra',panels:['S1a']}
  ]})
  const whole='second <b> & '+('long note '.repeat(24))+'end'
  study(root,'context',{selected_panel:'Fig2a',note:whole})
  study(root,'context',{selected_panel:'S1a',add_pin:{x:.55,y:.31,target:'layer:main:signal',text:'extra'}})
  study(root,'context',{selected_panel:'S1a',add_pin:{x:.26,y:.85,target:'axis:main:x',text:'检查横轴单位'}})
  study(root,'context',{selected_panel:'Fig1b',note:'first',lock:'Fig1a'})
  await start(root)
  const p=await page()
  await p.goto(url)
  await p.click('#tools')
  assert(!await p.isVisible('#quick-guide'))
  await p.click('#style-intro [data-recommended]')
  await p.locator('#style-intro').waitFor({state:'hidden'})
  const notes=p.locator('[data-flag=note]')
  for(const width of [420,699,700,760,1099,1100,1280]){
    await p.setViewportSize({width,height:860})
    const columns=await p.locator('.grid').first().evaluate(el=>getComputedStyle(el).gridTemplateColumns.split(' ').length)
    assert.equal(columns,width<700?2:width<1100?3:4)
    assert(await p.locator('.tile img').evaluateAll(images=>images.every(im=>
      Math.abs(im.offsetHeight-images[0].offsetHeight)<=1 && Math.abs(im.offsetWidth-images[0].offsetWidth)<=1 &&
      getComputedStyle(im).objectFit==='contain')))
  }
  assert.equal(await p.locator('.panel-card>.annotation-link').count(),3)
  assert.equal(await p.locator('.tile button').count(),0)
  await p.locator('[data-panel=Fig1b]').focus()
  await p.keyboard.press('Tab')
  await p.locator('.annotation-link[data-comment=Fig1b]:focus').waitFor()
  await p.keyboard.press('Enter')
  await p.locator('#note:focus').waitFor()
  assert.equal(await p.inputValue('#note'),'first')
  await p.keyboard.press('Escape')
  await p.locator('.annotation-link[data-comment=Fig1b]:focus').waitFor()
  await notes.click()
  assert.equal(await p.locator('.note-row').count(),3)
  const body=p.locator('.note-body[data-comment=Fig2a]')
  assert.equal(await body.textContent(),whole)
  assert.equal(await body.locator('b').count(),0)
  await body.click()
  await p.locator('#note:focus').waitFor()
  await p.click('#exit-view')
  await p.locator('.note-body[data-comment=Fig2a]:focus').waitFor()
  await checkPinLink(p,true)
  await p.evaluate(()=>window.scrollTo(0,0))
  for(const width of [420,760,1280]){
    await p.setViewportSize({width,height:860})
    assert(await p.locator('#gallery-tools').evaluate(row=>row.scrollWidth<=row.clientWidth&&row.offsetHeight<=54))
    assert((await p.locator('.tile').first().boundingBox()).y<220)
    assert((await p.locator('.note-list').boundingBox()).width<=820)
    assert(await body.evaluate(b=>b.scrollHeight<=b.clientHeight&&b.scrollWidth<=b.clientWidth))
  }
  for(const [scope,n] of [['all',3],['body',2],['si',1],['all',3]]){
    await p.locator('[data-scope='+scope+']').press('Enter')
    assert.equal(await p.evaluate(()=>document.activeElement.dataset.scope),scope)
    assert.equal(await notes.locator('span').textContent(),'给 AI 的批注 '+n)
    assert.equal(await p.isVisible('#group-picker'),n>1)
    assert.equal(await p.locator('.tile').count(),n)
  }
  await p.click('#group-picker')
  await p.keyboard.press('Enter')
  assert.equal(await p.evaluate(()=>document.activeElement.dataset.panel),'Fig1b')
  assert.equal(await p.locator('.tile').count(),3)
  await p.keyboard.press('Enter')
  await p.click('#following')
  await p.keyboard.press('Escape')
  await p.locator('[data-panel="Fig1b"]:focus').waitFor()
  await p.fill('#search','extra')
  assert.equal(await notes.locator('span').textContent(),'给 AI 的批注 1')
  assert(await p.isHidden('#group-picker'))
  await p.fill('#search','')
  await p.click('[data-flag=lock]')
  assert.equal(await notes.locator('span').textContent(),'给 AI 的批注 0')
  assert(await p.isVisible('[data-action=reset]'))
  await notes.press('Enter')
  assert.equal(await p.evaluate(()=>document.activeElement.dataset.flag),'lock')
  await p.fill('#search','no such panel')
  await p.click('[data-action=reset]')
  assert.equal(await p.locator('.tile').count(),4)
  await checkMotion(p)
  await checkGlass(p)
  const cdp=await p.context().newCDPSession(p)
  await cdp.send('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-transparency',value:'reduce'}]})
  await p.waitForFunction(()=>getComputedStyle(document.querySelector('header')).backdropFilter==='none')
  await p.click('#group-picker')
  assert.equal(await p.locator('#group-menu').evaluate(el=>getComputedStyle(el).backdropFilter),'none')
  await p.close()
  await stop()
  env.HOME=home
}
const palettePaper=path.join(tmp,'Palette')
async function palettePreview(host,id){
  const preview=host.locator('#change-preview')
  const apply=preview.locator('[value=apply]')
  await host.locator('#palette-toggle').click()
  const drawer=host.locator('#palette-drawer')
  await drawer.waitFor()
  assert.equal(await drawer.locator('section').count(),2)
  assert.equal(await drawer.locator('[data-palette]').count(),15)
  for(const count of await drawer.locator('[data-palette]').evaluateAll(rows=>rows.map(r=>r.querySelectorAll('i').length)))
    assert(count>=6&&count<=8)
  assert.equal(await drawer.locator('[data-palette=control_plus_cobalt] i').nth(1).evaluate(i=>i.style.backgroundColor),'rgb(66, 47, 144)')
  assert(await drawer.evaluate(d=>d.scrollWidth<=d.clientWidth&&d.getBoundingClientRect().right<=innerWidth))
  if(process.env.ART)await drawer.screenshot({path:path.join(process.env.ART,'palette-'+id+'.png'),animations:'disabled'})
  await drawer.locator('[data-palette='+id+']').click()
  await preview.waitFor()
  assert.match(await preview.locator('#change-scope').innerText(),/Fig1a/)
  assert(await preview.evaluate(d=>d.scrollWidth<=d.clientWidth+1))
  await preview.locator('[data-mode=both]').click()
  await preview.locator('.compare.both').first().waitFor()
  await preview.locator('[data-mode=curtain]').click()
  await preview.locator('.compare.wipe').first().waitFor()
  await apply.click()
  await preview.waitFor({state:'hidden'})
  await host.locator('#palette-toggle').click()
  await drawer.locator('[data-palette='+id+'][aria-pressed=true]').waitFor()
  await drawer.locator('[data-palette-undo]').click()
  await preview.getByText(/批注|annotations/i).first().waitFor()
  await apply.click()
  await preview.waitFor({state:'hidden'})
}
async function localPalette(){
  setup(palettePaper,'Palette','Y')
  const p=await page(),pdf=path.join(palettePaper,'figures/Fig1a.pdf')
  const original=fs.readFileSync(pdf)
  await start(palettePaper)
  await p.goto(url)
  await p.click('#guide-done')
  await p.click('#more')
  assert.equal(await p.locator('[popovertarget=palette-drawer]:not([popovertargetaction=hide])').count(),1)
  assert.equal(await p.locator('#options > section').count(),2)
  await p.keyboard.press('Escape')
  await palettePreview(p,'control_plus_crimson')
  assert(original.equals(fs.readFileSync(pdf)))
  await p.close()
  await stop()
  console.log('PASS: paper palette preview, both comparisons and exact PDF undo')
}
async function humanPreview(){
  const root=path.join(tmp,'Human'), p=await page()
  setup(root,'Human','Y')
  const original=fs.readFileSync(root+'/Paper.sciplot')
  const pending=()=>study(root,'brief').pending_proposals.map(r=>r.proposal_id)
  const ai=()=>study(root,'propose',{agent:'SciPlot',kind:'revise',theme:'minimal',title:'全稿风格 · minimal'}).proposal_id
  const first=ai(),dialog=p.locator('#change-preview')
  const theme=async()=>{
    await p.click('#more')
    await p.selectOption('#style-preset','minimal')
    await dialog.waitFor()
    assert(await p.locator('[data-tab=figures][aria-pressed=true]').isVisible())
    assert.match(await dialog.innerText(),/Fig1a/)
    assert.deepEqual(fs.readFileSync(root+'/Paper.sciplot'),original)
  }
  await start(root)
  try{
    await p.goto(url)
    await p.click('#guide-done')
    await theme()
    study(root,'context',{lock:'Fig1a'})
    await dialog.locator('#change-scope').filter({hasText:'已锁定 (1) · Fig1a'}).waitFor()
    assert(await dialog.locator('[value=apply]').isDisabled())
    await dialog.locator('[value=cancel]').click()
    await dialog.waitFor({state:'hidden'})
    assert.deepEqual(pending(),[first])
    study(root,'context',{unlock:'Fig1a'})
    await p.locator('.tile[aria-label="Fig1a"]').waitFor()
    await theme()
    const id=await dialog.getAttribute('data-proposal')
    const second=ai()
    await p.locator('#count').filter({hasText:'3'}).waitFor()
    assert.deepEqual(new Set(pending()),new Set([first,second,id]))
    const decision=p.waitForRequest(r=>r.url().endsWith('/accept'))
    await dialog.locator('[value=apply]').click()
    assert.equal((await decision).url(),url+'/api/proposal/'+id+'/accept')
    await dialog.waitFor({state:'hidden'})
    assert.deepEqual(new Set(pending()),new Set([first,second]))
    assert(!original.equals(fs.readFileSync(root+'/Paper.sciplot')))
    await p.click('#more')
    await p.click('[data-tab=history]')
    await p.click('[data-undo]')
    await dialog.getByText(/批注/).first().waitFor()
    await p.keyboard.press('Escape')
    await dialog.waitFor({state:'hidden'})
    assert.deepEqual(new Set(pending()),new Set([first,second]))
    await p.reload()
    await p.click('[data-tab=reviews]')
    assert.equal(await dialog.count(),0)
    assert(await p.locator('[data-action=accept]').isVisible())
    console.log('PASS: in-place cancel, exact theme ID despite two identical AI proposals, manual history rollback')
  }finally{await p.close();await stop()}
}

async function embeddedSelection(app,open){
  const root=path.join(tmp,'EmbeddedSelection')
  study(root,'init',{title:'Embedded selection'})
  fs.writeFileSync(root+'/prepared/in.csv',sample)
  const figures=['One','Two'].map((name,i)=>({
    name,source:'prepared/in.csv',rule_id:'ordinary_xy',x:0,y:i+1,panel_size:'90x55'
  }))
  const key=study(root,'propose',{kind:'create',figures}).proposal_id
  await open(root,'Embedded selection')
  await app.locator('#review').click()
  const button=app.locator('.footer [value=accept]')
  await app.locator('.footer[data-id="'+key+'"]').waitFor()
  assert(await button.isDisabled())
  assert.equal(await app.locator('[data-accept-panel]:checked').count(),0)
  await app.locator('[data-accept-panel=Two]').check()
  assert.match(await button.innerText(),/1\/2/)
  await button.click()
  await app.locator('.footer:not([data-id="'+key+'"])').waitFor()
  const brief=study(root,'brief')
  assert.equal(brief.figure_count,1)
  assert.deepEqual(brief.pending_proposals.map(p=>p.panels),[['One']])
  assert.equal(await app.locator('.footer').getAttribute('data-id'),brief.pending_proposals[0].proposal_id)
  console.log('PASS: embedded workbench accepts one exact version and opens its remainder')
}

async function embedded(){
  const p=await page()
  let hold
  function pause(action){
    const gate={action}
    gate.arrival=new Promise(done=>gate.arrived=done)
    gate.wait=new Promise(done=>gate.release=done)
    return gate
  }
  const writes=[]
  await p.exposeFunction('relay',async({method,params})=>{
    if(method==='ui/initialize')return {hostContext:{locale:'zh-CN'}}
    const r=await rpc(method,params,true)
    const a=params.arguments
    if(a.action==='context')writes.push(a)
    if(a.action===hold?.action){hold.arrived();await hold.wait}
    return r
  })
  const {contents}=await rpc('resources/read',{uri:'ui://sciplot/workbench.html'})
  await p.setContent('<iframe style="border:0;position:fixed;inset:0;width:100%;height:100%"></iframe>')
  await p.evaluate(html=>{
    const frame=document.querySelector('iframe')
    window.onmessage=async({data:m,source})=>{
      if(m.id)source.postMessage({jsonrpc:'2.0',id:m.id,result:await window.relay(m)},'*')
    }
    frame.srcdoc=html
  },contents[0].text)
  const app=p.frameLocator('iframe')
  const open=async(root,title)=>{
    const params=await call('open_workbench',{paper:root})
    await p.evaluate(params=>document.querySelector('iframe').contentWindow.postMessage({
      jsonrpc:'2.0',method:'ui/notifications/tool-result',params},'*'),params)
    await app.locator('h1').filter({hasText:title}).waitFor()
  }
  await p.setViewportSize({width:420,height:860})
  await open(filteredPaper,'Filtered')
  const guide=app.locator('#quick-guide')
  await guide.waitFor()
  assert.equal(await guide.locator('li').count(),4)
  await app.locator('#guide-done').click()
  await app.locator('#guide-toggle').click()
  await guide.waitFor()
  await p.evaluate(()=>document.querySelector('iframe').contentWindow.postMessage({
    jsonrpc:'2.0',method:'ui/notifications/host-context-changed',params:{locale:'en',theme:'dark'}
  },'*'))
  await guide.getByText('Accept the proposal').waitFor()
  await p.evaluate(()=>document.querySelector('iframe').contentWindow.postMessage({
    jsonrpc:'2.0',method:'ui/notifications/host-context-changed',params:{locale:'zh-CN',theme:'light'}
  },'*'))
  await app.locator('#guide-done').click()
  await embeddedSelection(app,open)
  await open(palettePaper,'Palette')
  await p.evaluate(()=>document.querySelector('iframe').contentWindow.postMessage({
    jsonrpc:'2.0',method:'ui/notifications/host-context-changed',params:{locale:'en',theme:'dark'}
  },'*'))
  await app.locator('#palette-toggle[aria-label="Paper palette"]').waitFor()
  await palettePreview(app,'control_plus_cobalt')
  await p.evaluate(()=>document.querySelector('iframe').contentWindow.postMessage({
    jsonrpc:'2.0',method:'ui/notifications/host-context-changed',params:{locale:'zh-CN',theme:'light'}
  },'*'))
  await open(filteredPaper,'Filtered')
  await app.locator('[data-flag=note]').click()
  await app.locator('#group-picker').click()
  await app.locator('[data-jump="0"]').click()
  await app.locator('[data-panel=Fig1b]').click()
  assert.equal(await app.locator('#position').textContent(),'1/1')
  assert(await app.locator('#following').isDisabled())
  await app.locator('#exit-view').click()
  await app.locator('[data-scope=si]').click()
  assert(await app.locator('#group-picker').isHidden())
  assert.equal(await app.locator('.tile').getAttribute('data-panel'),'S1a')
  await checkPinLink(app,false)
  await p.setViewportSize({width:1280,height:860})
  const draftRoot=path.join(tmp,'Embedded draft')
  study(draftRoot,'init',{title:'Embedded draft'})
  fs.writeFileSync(draftRoot+'/prepared/in.csv',sample)
  const candidate=study(draftRoot,'propose',{kind:'create',figures:[{name:'Fig1a',panel_size:'60x55',rule_id:'composite_plot',source:'prepared/in.csv',x:'X',y:'Y',layers:[{type:'line'}]}]})
  await open(draftRoot,'Embedded draft')
  await app.locator('[data-review-panel=Fig1a] img').click()
  assert.equal(await app.locator('[data-mode],.proof .empty').count(),0)
  await probeAndMeasure(p,app)
  const viewer=app.locator('#viewer')
  assert.equal(await app.locator('#open-pdf,#get-svg,#options,#style-preset,.link-menu,[data-palette-default]').count(),0)
  await viewer.evaluate(()=>{
    window.attempts=[]
    Object.defineProperty(navigator,'clipboard',{value:{async writeText(text){
      window.attempts.push(text)
      throw new Error('Host disabled clipboard')
    }}})
  })
  await drawRegion(p,app,true)
  const fallback=app.locator('#revision-result textarea')
  await fallback.waitFor()
  const prompt=await fallback.inputValue()
  for(const word of ['revision_queue','proposal_id','data_box',draftRoot])assert(prompt.includes(word))
  assert.doesNotMatch(await app.locator('#revision-result').innerText(),/已复制/)
  const [pending]=study(draftRoot,'brief',{scope:'revision_queue'}).revision_queue
  assert.equal(pending.proposal_id,candidate.proposal_id)
  assert.equal(pending.pins[0].kind,'box')
  assert(!fs.existsSync(draftRoot+'/Paper.sciplot'))
  await app.locator('#exit-view').click()
  await open(A,'Alpha')
  await app.locator('.tile').click()
  await probeAndMeasure(p,app)
  const box=await drawRegion(p,app)
  assert.equal(study(A,'brief').context.panel_pins.Fig1a[0].kind,'box')
  await box.click()
  await app.locator('#remove-pin').click()
  await box.waitFor({state:'detached'})
  await app.locator('#note').fill('private A')
  await open(B,'Beta')
  await app.locator('.tile').click()
  assert.equal(await app.locator('#note').inputValue(),'original B')
  await app.locator('#exit-view').click()
  assert(writes.some(w=>w.paper===A&&w.note==='private A'&&w.base_generation))
  assert.equal(study(A,'brief').context.panel_notes.Fig1a,'private A')
  assert.equal(study(B,'brief').context.panel_notes.Fig1a,'original B')
  await call('app',{paper:A,action:'context',selected_panel:'Fig1a',note:'new from other viewer'})
  await call('app',{paper:A,action:'context',selected_panel:'Fig1a',add_pin:{x:0.5,y:0.5,text:'original pin'}})
  await open(A,'Alpha')
  await app.locator('.tile').click()
  assert.equal(await app.locator('#note').inputValue(),'new from other viewer')
  hold=pause('context')
  for(const value of ['first edit','second edit']){
    await app.locator('#note').fill(value)
    await app.locator('#note').press('Enter')
    if(value==='first edit')await hold.arrival
  }
  hold.release()
  const until=Date.now()+6000
  while(!writes.some(w=>w.note==='second edit')&&Date.now()<until)await delay(30)
  assert.equal(study(A,'brief').context.panel_notes.Fig1a,'second edit')
  await app.locator('.marker').click()
  await app.locator('#pin-text').fill('my correction')
  const pin=study(A,'brief').context.panel_pins.Fig1a[0]
  await call('app',{paper:A,action:'context',selected_panel:'Fig1a',update_pin:{id:pin.id,text:'remote edit'}})
  const attempts=()=>viewer.evaluate(()=>window.attempts.length)
  const before=await attempts()
  await app.locator('#save-revisions').click()
  await app.locator('#notice').filter({hasText:'更新'}).waitFor()
  assert.equal(await attempts(),before)
  assert(await fallback.isHidden())
  assert.equal(await app.locator('#pin-text').inputValue(),'my correction')
  const confirm=p.waitForEvent('dialog')
  const retry=app.locator('#save-revisions').click()
  const dialog=await confirm
  assert.match(dialog.message(),/remote edit/)
  await dialog.accept()
  await retry
  await fallback.waitFor()
  assert.equal(await attempts(),before+1)
  await app.locator('#pin-form').waitFor({state:'hidden'})
  assert.equal(study(A,'brief').context.panel_pins.Fig1a[0].text,'my correction')
  await app.locator('#exit-view').click()
  await open(B,'Beta')
  assert.equal(writes.filter(w=>w.note==='private A').length,1)
  for(const [root,note] of [[A,'private asset'],[B,'shared']]){
    const data=(await call('open_workbench',{paper:root})).structuredContent
    await call('app',{paper:root,action:'plate',group:'Fig1',base_generation:data.generation,
      base_grid_hash:data.grid_hash,cells:[{kind:'placeholder',row:0,col:0,note}]})
  }
  await open(A,'Alpha')
  await app.locator('#compose').click()
  await app.locator('[data-artwork]').first().click()
  await app.locator('#notice').filter({hasText:'清空'}).waitFor()
  await app.locator('#asset').fill('shared')
  hold=pause('plate')
  await app.locator('[data-op=placeholder]').click()
  await Promise.race([hold.arrival,delay(5000,null,{ref:false}).then(()=>{throw Error('No plate save')})])
  await open(B,'Beta')
  await app.locator('#compose').click()
  await app.locator('#asset').waitFor()
  hold.release()
  await app.locator('#sheets').click()
  await app.locator('#compose').click()
  assert.equal(await app.locator('[data-op=undo]').count(),0)
  assert.equal(await app.locator('#asset').inputValue(),'shared')
  const old=(await call('open_workbench',{paper:B})).structuredContent
  await call('app',{paper:B,action:'plate',group:'Fig1',base_generation:old.generation,
    base_grid_hash:old.grid_hash,cells:[{kind:'placeholder',row:0,col:0,note:'remote title'}]})
  await app.locator('#asset').fill('my draft')
  await app.locator('[data-op=placeholder]').click()
  await app.locator('#notice').filter({hasText:'更新'}).waitFor()
  await app.locator('.slot').filter({hasText:'remote title'}).waitFor()
  assert.equal(await app.locator('#asset').inputValue(),'my draft')
  await app.locator('[data-op=placeholder]').click()
  await app.locator('.slot').filter({hasText:'my draft'}).waitFor()
  await app.locator('#asset').fill('still editing')
  await app.locator('[data-op=append]').click()
  await app.locator('[data-op=trim]').waitFor()
  assert.equal(await app.locator('#asset').inputValue(),'still editing')
  reviewedChange(A)
  await open(A,'Alpha')
  await app.locator('#review').click()
  await app.locator('.footer').waitFor()
  await checkSides(app)
  const stale=await call('open_workbench',{paper:A})
  stale.structuredContent.app.proposal_id='f'.repeat(32)
  await p.evaluate(params=>document.querySelector('iframe').contentWindow.postMessage({
    jsonrpc:'2.0',method:'ui/notifications/tool-result',params},'*'),stale)
  await app.locator('#content .empty').filter({hasText:'重新选择'}).waitFor()
  assert.equal(await app.locator('.footer').count(),0)
  await app.locator('#review').click()
  await app.locator('.footer').waitFor()
  const moved=path.join(tmp,'Grouped')
  setup(moved,'Grouped','Y')
  const groups=[{id:'Fig1',title:'Body',panels:[]},{id:'SI',title:'Extra',panels:['Fig1a']}]
  const change=study(moved,'propose',{kind:'grid',grid:groups})
  study(moved,'accept',{proposal_id:change.proposal_id})
  const history_id=study(moved,'history').history[0].id
  const resize=study(moved,'propose',{kind:'adjust',edits:{Fig1a:{'panel.size':'120x55'}}})
  study(moved,'accept',{proposal_id:resize.proposal_id})
  study(moved,'rollback',{history_id})
  await open(moved,'Grouped')
  await app.locator('#review').click()
  await app.locator('.footer').waitFor()
  const diff=await app.locator('#content .columns').first().innerText()
  assert(diff.includes('Extra')&&diff.includes('Figure 1')&&diff.includes('Fig1a'))
  const notes=path.join(tmp,'Notes')
  setup(notes,'Notes','Y')
  const f={name:'Fig1b',panel_size:'60x55',rule_id:'composite_plot',source:'prepared/in.csv',x:'X',y:'Z',layers:[{type:'line'}]}
  const create=study(notes,'propose',{kind:'create',figures:[f]})
  study(notes,'accept',{proposal_id:create.proposal_id})
  const large='n'.repeat(530000)
  for(const name of ['Fig1a','Fig1b'])await call('app',{action:'context',paper:notes,selected_panel:name,note:name+large})
  const edit=study(notes,'propose',{kind:'adjust',edits:{Fig1a:{'panel.size':'120x55'}}})
  await open(notes,'Notes')
  await app.locator('.tile').first().click()
  assert.equal(await app.locator('#note').inputValue(),'Fig1a'+large)
  await app.locator('#exit-view').click()
  await p.waitForFunction(()=>document.querySelector('iframe').contentDocument.querySelector('#viewer').open===false)
  await app.locator('#review').click()
  hold=pause('accept')
  await app.locator('button[value=accept]').click()
  await Promise.race([hold.arrival,delay(8000,null,{ref:false}).then(()=>{throw Error('No decision')})])
  assert(writes.some(w=>w.paper===notes&&w.selected_panel==='Fig1a'))
  await app.locator('#sheets').click()
  hold.release()
  await app.locator('#review').waitFor({state:'hidden'})
  assert.equal(await app.locator('#sheets').getAttribute('aria-pressed'),'true')
  assert(!fs.existsSync(notes+'/.sciplot/proposals/'+edit.proposal_id))
  const dense=path.join(tmp,'dense')
  const csv='X,Y\n'+Array.from({length:100000},(_,i)=>i+','+(Math.sin(i/3200)*Math.exp(-i/68000)+0.15*Math.sin(i/480))).join('\n')+'\n'
  setup(dense,'Dense','Y',csv)
  await open(dense,'Dense')
  await app.locator('.tile').click()
  const svg=app.locator('#photo svg')
  await svg.waitFor({timeout:30000})
  const length=await svg.evaluate(el=>el.outerHTML.length)
  console.log('MCP App SVG length',length)
  assert(length>2**20)
  assert.equal(await app.locator('#notice').textContent(),'')
  if(process.env.ART)await p.screenshot({path:path.join(process.env.ART,'dense-app.png'),animations:'disabled'})
  await p.close()
}
async function rebuttalKit(){
  const root=path.join(tmp,'Response'),p=await page()
  setup(root,'Reviewer response','Y')
  const accept=args=>study(root,'accept',{proposal_id:study(root,'propose',args).proposal_id})
  const seal=path.join(root,'.sciplot/milestones/R0')
  study(root,'milestone',{action:'create',milestone_id:'R0'})
  const formal=study(root,'export').path
  const before=fs.readFileSync(formal+'/Source Data.xlsx')
  accept({kind:'grid',grid:[{id:'Fig1',title:'Main',panels:['Fig1a']},
    {id:'Control',title:'Controls',section:'rebuttal',panels:[]}]})
  accept({kind:'create',grid_target:'Control',figures:[{name:'Extra',panel_size:'60x55',
    rule_id:'composite_plot',source:'prepared/in.csv',x:'X',y:'Z',layers:[{type:'line'}]}]})
  await start(root)
  try{
    await p.goto(url)
    await p.click('[data-scope=rebuttal]')
    assert.equal(await p.locator('.tile').count(),1)
    assert.match(await p.innerText('.tile'),/Fig\. R1 · Extra/)
    await p.click('[data-scope=body]')
    assert.equal(await p.locator('.tile').count(),1)
    assert.equal(await p.getAttribute('.tile','data-panel'),'Fig1a')
    await p.click('[data-tab=compose]')
    assert.equal(await p.locator('[data-artwork=Extra]').count(),0)
    await p.selectOption('#figure-group','Control')
    await p.waitForSelector('[data-artwork=Extra]')
    assert.equal(await p.locator('[data-artwork=Fig1a]').count(),0)
    await p.click('[data-artwork=Extra]')
    await p.waitForSelector('.slot.panel')
    assert.equal(await p.locator('[data-op=export]').count(),0)
    await p.click('[data-tab=figures]')
    await p.click('[data-scope=rebuttal]')
    await p.waitForSelector('.tile[data-panel=Extra]')
    assert.match(await p.innerText('.tile'),/Fig\. R1a/)
    await p.setViewportSize({width:420,height:850})
    const kit=root+'/exports/rebuttal'
    const send=async()=>{
      const result=p.waitForResponse(r=>r.url().endsWith('/api/export_rebuttal'))
      await p.click('#export-rebuttal')
      const response=await result
      assert.equal(response.status(),200,await response.text())
      await p.waitForFunction(()=>document.querySelector('#toast')?.innerText.includes('exports/rebuttal'))
      return await response.json()
    }
    await p.click('#more')
    assert.equal((await send()).comparisons,0)
    for(const stem of ['figures/FigR1a','plates/FigureR1']){
      for(const ext of ['pdf','svg','png'])assert(fs.statSync(kit+'/'+stem+'.'+ext).size>500)
    }
    assert(fs.existsSync(kit+'/Rebuttal Source Data.xlsx'))
    await p.click('#more')
    await p.click('#rebuttal-kit summary')
    await p.selectOption('#compare-round','R0')
    await p.click('#export-rebuttal')
    await p.waitForSelector('#kit-error')
    await p.check('#compare-list [value=Fig1a]')
    assert(await p.evaluate(()=>document.querySelector('#options').scrollWidth<=document.querySelector('#options').clientWidth+1))
    assert.equal((await send()).comparisons,1)
    assert(fs.existsSync(kit+'/comparisons/Fig1a.pdf'))
    assert(fs.existsSync(kit+'/comparisons/Fig1a.png'))
    const {structuredContent:report}=await call('manuscript_ledger',{paper:root,since_milestone:'R0'})
    assert.deepEqual(report.rebuttal_figures.map(r=>r.figure),['Fig. R1a'])
    await p.click('#more')
    const downloaded=p.waitForEvent('download')
    await p.click('#statistical-summary')
    const file=await downloaded
    assert.equal(file.suggestedFilename(),'Statistical_Reporting_Summary.md')
    const summary=fs.readFileSync(await file.path())
    assert.match(summary.toString(),/Pending Author Confirmation/)
    await p.click('#more')
    const submitted=p.waitForResponse(r=>r.url().endsWith('/api/export'))
    await p.click('#publish')
    assert.equal((await (await submitted).json()).panels,1)
    assert(before.equals(fs.readFileSync(formal+'/Source Data.xlsx')))
    assert(summary.equals(fs.readFileSync(formal+'/Statistical_Reporting_Summary.md')))
    assert.deepEqual(fs.readdirSync(formal+'/figures').sort(),['Fig1a.pdf','Fig1a.svg'])
    assert(!fs.existsSync(formal+'/plates/FigureR1.pdf'))
    console.log('PASS: reviewer scope, disjoint trays, one-click kit, sealed comparison and unchanged manuscript')
  }finally{
    await p.close();await stop()
    if(fs.existsSync(seal))fs.chmodSync(seal,0o700)
  }
}
async function milestoneReview(){
  const root=path.join(tmp,'Milestones'),p=await page()
  setup(root,'Milestones','Y')
  const dir=path.join(root,'.sciplot/milestones/R0')
  await start(root)
  try{
    await p.setViewportSize({width:420,height:850})
    await p.goto(url)
    await p.click('#more')
    await p.click('#open-milestones')
    await p.fill('#milestones [name=milestone_id]','R0')
    await p.fill('#milestones [name=title]','First edition')
    await p.fill('#milestones [name=note]','<revision> & manuscript')
    await p.click('#milestones button[type=submit]')
    await p.click('#seals summary')
    await p.waitForSelector('#seals code')
    assert.match(await p.innerText('#seals'),/Fig\. 1a · Fig1a/)
    assert.match(await p.innerText('#seals'),/<revision> & manuscript/)
    const snapshot=fs.readFileSync(dir+'/Paper.sciplot')
    assert(snapshot.equals(fs.readFileSync(root+'/Paper.sciplot')))
    const info=(await call('study_milestone',{paper:root,action:'inspect',milestone_id:'R0'})).structuredContent
    assert.equal(info.title,'First edition')
    await p.click('#milestones [data-close]')
    const update=study(root,'propose',{kind:'rename',renames:{Fig1a:'Fig3b'}})
    study(root,'accept',{proposal_id:update.proposal_id})
    const {milestone_diff:diff}=(await call('manuscript_ledger',{paper:root,since_milestone:'R0'})).structuredContent
    assert.equal(diff.figure_renumbering[0].after,'Fig. 3b')
    assert.equal(diff.numeric_shifts.length,0)
    await p.reload()
    await p.click('#more')
    await p.click('#open-milestones')
    await p.click('#seals summary')
    await p.waitForSelector('#seals code')
    assert.match(await p.innerText('#seals'),/Fig\. 1a · Fig1a/)
    assert(snapshot.equals(fs.readFileSync(dir+'/Paper.sciplot')))
    console.log('PASS: immutable milestone panel, persisted notes, original numbering and MCP diff')
  }finally{
    await p.close();await stop()
    if(fs.existsSync(dir))fs.chmodSync(dir,0o700)
  }
}
async function liveLinks(){
  const root=path.join(tmp,'Live Links'),p=await page()
  study(root,'init',{title:'Illustrator'})
  fs.writeFileSync(root+'/prepared/in.csv',sample)
  const created=study(root,'propose',{kind:'create',journal:'nature',figures:[{
    name:'Fig1a',panel_size:'88x55',rule_id:'composite_plot',source:'prepared/in.csv',x:'X',y:'Y',layers:[{type:'line'}]
  }]})
  study(root,'accept',{proposal_id:created.proposal_id})
  const svg=path.join(root,'figures/Fig1a.svg'), original=fs.readFileSync(svg)
  study(root,'propose',{kind:'adjust',edits:{Fig1a:{'panel.size':'120x55'}}})
  await start(root)
  try{
    await p.context().grantPermissions(['clipboard-read','clipboard-write'],{origin:url})
    await p.goto(url)
    await p.click('.panel-card .link-menu summary')
    await p.click('.panel-card [data-link=svg]')
    await p.waitForFunction(async path=>(await navigator.clipboard.readText())===path,svg)
    await p.click('#more')
    await p.click('#calibrate')
    await p.locator('.calibration input').evaluate(el=>{el.value='1.25';el.dispatchEvent(new Event('input'))})
    const mm=96/25.4*1.25
    const close=(value,expected)=>assert(Math.abs(value-expected)<.12,[value,expected])
    close((await p.locator('.reference>div').boundingBox()).width,50*mm)
    await p.click('.calibration [value=save]')
    await p.reload()
    assert.equal(await p.evaluate(()=>localStorage.getItem('sciplot-ppi-scale')),'1.25')
    await p.click('.tile')
    await p.waitForSelector('#photo svg')
    await p.click('.viewer-bar .link-menu summary')
    await p.click('.viewer-bar [data-link=pdf]')
    await p.waitForFunction(async path=>(await navigator.clipboard.readText())===path,svg.replace('.svg','.pdf'))
    await p.click('#print-size')
    const box=await p.locator('#photo').boundingBox()
    close(box.width,88*mm)
    close(box.height,55*mm)
    close((await p.locator('#mm-guides .column-guide').boundingBox()).x-box.x,88*mm)
    assert.equal(await p.innerText('#mm-guides .column-guide'),'Nature · 88 mm')
    assert.equal(await p.locator('#mm-guides .across span').count(),9)
    assert.equal(await p.locator('#mm-guides .downward span').count(),6)
    await p.click('#exit-view')
    await p.click('[data-tab=reviews]')
    await p.click('[data-print-pair]')
    const images=p.locator('.print-pair .proof-image img')
    close((await images.nth(0).boundingBox()).width,88*mm)
    close((await images.nth(1).boundingBox()).width,120*mm)
    fs.writeFileSync(svg,'external')
    await p.click('#more')
    p.once('dialog',d=>d.accept())
    await p.click('#restore-links')
    await p.locator('#toast').filter({hasText:'已恢复标准输出'}).waitFor()
    assert(fs.readFileSync(svg).equals(original))
    await p.click('[data-action=accept]')
    await p.waitForFunction(()=>document.querySelector('[data-tab=reviews]').hidden)
    assert(!fs.readFileSync(svg).equals(original))
    console.log('PASS: Illustrator SVG/PDF clipboard, 50 mm calibration, Nature 88 mm guides, physical review, restore and accept')
  }finally{await p.close();await stop()}
}
async function linkedScaleReview(){
  const root=path.join(tmp,'LinkedScale')
  study(root,'init',{title:'Shared scales'})
  const names=['Fig1a','Fig1b']
  const figures=names.map((name,i)=>{
    const source='prepared/'+name+'.csv'
    fs.writeFileSync(path.join(root,source),'Time (s),Signal (V)\n1,2\n2,3\n3,'+(5+i)+'\n')
    return {name,source,x:0,y:1,rule_id:'ordinary_xy',panel_size:'90x55'}
  })
  const targets=names.map(panel=>({panel,view:'main',axis:'y'}))
  const created=study(root,'propose',{kind:'create',figures,paper_config:{scale_groups:{signals:{targets,limits:'auto'}}}})
  study(root,'accept',{proposal_id:created.proposal_id})
  const before=names.map(n=>fs.readFileSync(path.join(root,'figures',n+'.pdf')))
  const entry=study(root,'propose',{kind:'adjust',panel:'Fig1b',patch:{'axis:main:y.limits':[0,20]}})
  assert.deepEqual(entry.panels.Fig1a.change_kinds,['linked_scale_sync'])
  await start(root)
  const p=await page()
  try{
    await p.goto(url)
    await p.click('[data-tab=reviews]')
    await p.locator('.changes-label').filter({hasText:'标度或色阶同步'}).waitFor()
    const images=p.locator('.proof .compare img')
    await images.nth(3).waitFor()
    await images.evaluateAll(imgs=>Promise.all(imgs.map(image=>image.decode())))
    assert.equal(await images.count(),4)
    await p.click('[data-action=accept]')
    await p.waitForFunction(()=>document.querySelector('[data-tab=reviews]').hidden)
    names.forEach((name,i)=>assert(!before[i].equals(fs.readFileSync(path.join(root,'figures',name+'.pdf')))))
    console.log('PASS: synchronized scales, both comparison pairs and atomic Workbench acceptance')
  }finally{await p.close();await stop()}
}
async function physicalScale(){
  const root=path.join(tmp,'Scale')
  setup(root,'Scale','Y')
  const base_generation=study(root,'brief').generation
  const changes=['60x110','120x55'].map(size=>[size,
    study(root,'propose',{kind:'adjust',base_generation,title:'调整图幅 · '+size.replace('x',' × ')+' mm',edits:{Fig1a:{'panel.size':size}}}).proposal_id])
  await start(root)
  const p=await page()
  await p.goto(url)
  await p.click('[data-tab=reviews]')
  const plate=await p.evaluate(async()=>{
    const {board,samePlateSize}=await import('/composer.js')
    const spec={family:'Arial',size:8,left:3.2,baseline:8,gap_mm:2.5}
    const cells=[{id:'r0c1',kind:'panel',panel:'Test',row:0,col:1,row_span:1,col_span:1}]
    const tracks={columns_mm:[33.125,89.375,48.75],rows_mm:[54.75]}
    const equal=after_tracks=>samePlateSize({before:cells,after:cells,before_tracks:tracks,after_tracks},spec)
    const holder=document.createElement('div')
    holder.style.cssText='position:fixed;width:685px;visibility:hidden'
    holder.innerHTML=board(cells,{...spec,...tracks},'r0c1')
    document.body.append(holder)
    const panel=holder.querySelector('.slot').getBoundingClientRect()
    const x=panel.x-holder.getBoundingClientRect().x
    holder.remove()
    return [x,panel.width,panel.height,equal(tracks),equal({...tracks,rows_mm:[55]}),
      equal({...tracks,columns_mm:[33.125,90,48.75]})]
  })
  assert.deepEqual(plate,[132.5,357.5,219,true,false,false])
  for(const [size,id] of changes){
    await p.selectOption('#choose',id)
    const pair=p.locator('.proof .both img')
    await pair.nth(1).waitFor()
    const toggle=p.locator('.highlight-toggle').first()
    assert(await p.locator('.verification .confirmed').count()>=2)
    await toggle.check()
    assert(await p.locator('.highlights rect').first().isVisible())
    await toggle.uncheck()
    assert(!await p.locator('.highlights rect').first().isVisible())
    for(const width of [1280,420]){
      await p.setViewportSize({width,height:860})
      const ratios=await pair.evaluateAll(async images=>{
        await Promise.all(images.map(el=>el.decode()))
        return images.map(el=>{
          const b=el.getBoundingClientRect()
          return 10*Math.min(b.width/el.naturalWidth,b.height/el.naturalHeight)
        })
      })
      console.log(width,size,ratios)
      assert.equal(ratios.length,2)
      assert(ratios[0]>0&&Math.abs(ratios[0]-ratios[1])<.005)
      assert(await p.evaluate(()=>document.body.scrollWidth<=innerWidth))
      if(process.env.ART)for(const theme of ['light','dark']){
        await p.emulateMedia({colorScheme:theme})
        await p.waitForFunction(value=>document.documentElement.dataset.theme===value,theme)
        await p.evaluate(()=>Promise.all(document.getAnimations().map(a=>a.finished)))
        await p.screenshot({path:path.join(process.env.ART,`compare-${size}-${width}-${theme}.png`),animations:'disabled'})
      }
    }
  }
  let release, arrived
  const held=new Promise(done=>release=done)
  const first=new Promise(done=>arrived=done)
  const ids=[]
  await p.route('**/api/proposal/*/reject',async route=>{
    ids.push(route.request().url().split('/').at(-2))
    if(ids.length===1){arrived();await held}
    await route.continue()
  })
  await p.click('[data-action=reject]')
  await Promise.race([first,delay(5000,null,{ref:false}).then(()=>{throw Error('No rejection')})])
  await p.selectOption('#choose',changes[0][1])
  const next=p.waitForResponse(r=>r.url().endsWith('/reject')&&r.ok())
  await p.click('[data-action=reject]')
  try{await next}finally{release()}
  assert.deepEqual(ids,changes.map(item=>item[1]).reverse())
  await p.waitForFunction(()=>document.querySelector('[data-tab=reviews]').hidden)
  await expectPills(p)
  await p.close()
  await stop()
}
async function restoreSubmission(){
  study(B,'export',{formats:['pdf','svg']})
  const file=B+'/exports/submission/Source Data.xlsx'
  fs.renameSync(file,B+'/old.xlsx')
  const p=await page()
  await p.goto(url)
  for(const approve of [false,true]){
    await p.click('#more')
    const dialog=p.waitForEvent('dialog')
    const click=p.click('#publish')
    const d=await dialog
    assert.match(d.message(),/Source Data.xlsx/)
    const restored=approve&&p.waitForResponse(r=>r.url().endsWith('/api/export')&&r.ok())
    await (approve?d.accept():d.dismiss())
    await click
    if(restored)await restored
    assert.equal(fs.existsSync(file),approve)
    const expected=errors.findIndex(msg=>msg.includes('409 (Conflict)'))
    if(expected>=0)errors.splice(expected,1)
  }
  let switchAttempted=false
  await p.route('**/api/switch',route=>{
    switchAttempted=true
    return route.fulfill({json:{ok:true}})
  })
  await p.route('**/api/context',route=>route.request().postDataJSON().note?
    route.fulfill({status:409,json:{message:'Retry this note',reason_code:'project_conflict'}}):route.continue())
  await p.click('.tile')
  await p.fill('#note','remember draft')
  await p.click('#exit-view')
  await p.click('#papers')
  await p.fill('#folder',A)
  await p.press('#folder','Enter')
  await p.locator('#recent [role=alert]').filter({hasText:'Fig1a'}).waitFor()
  assert(!switchAttempted)
  await p.keyboard.press('Escape')
  await p.click('.tile')
  assert.equal(await p.inputValue('#note'),'remember draft')
  const conflict=errors.findIndex(msg=>msg.includes('409 (Conflict)'))
  if(conflict>=0)errors.splice(conflict,1)
  await p.close()
}
async function originalPdfZoom(){
  const root=path.join(tmp,'Zoom')
  setup(root,'Zoom','Y')
  const cache=path.join(root,'.sciplot','cache')
  const vectors=fs.readdirSync(cache).filter(f=>f.endsWith('.svg'))
  assert.equal(vectors.length,1)
  // Only disturb the synthetic fixture. A viewer must never regenerate this file.
  const file=path.join(cache,vectors[0])
  fs.unlinkSync(file)
  await start(root)
  const p=await page()
  await p.goto(url)
  await p.click('.tile')
  const image=p.locator('#photo > img[alt=Fig1a]')
  await image.waitFor()
  assert(await p.isHidden('#get-svg'))
  const full=await image.evaluate(el=>el.naturalWidth)
  await p.fill('#zoom','400')
  await p.waitForFunction(w=>{
    const img=document.querySelector('#photo > img')
    const [page,,,y,width]=new URL(img.src).searchParams.get('viewport').split(',').map(Number)
    return page>=4*w-4&&y>0&&img.naturalWidth===width&&width<page
  },full)
  const src=await image.getAttribute('src')
  await p.dispatchEvent('#viewport','wheel',{deltaX:98,deltaY:30})
  await p.waitForFunction(s=>document.querySelector('#photo > img').src!==s,src)
  await p.click('#percent')
  await p.waitForFunction(w=>document.querySelector('#photo > img').naturalWidth===w,full)
  assert(!fs.existsSync(file))
  await p.close()
  await stop()
}
async function concurrentEditors(){
  const root=path.join(tmp,'Editors')
  setup(root,'Editors','Y')
  await start(root)
  const p=await page()
  await p.goto(url)
  await p.click('.tile')
  await p.waitForSelector('#photo svg')
  const pinch=deltaY=>p.dispatchEvent('#viewport','wheel',{ctrlKey:true,deltaY,clientX:230,clientY:265})
  await pinch(-162)
  assert.equal(await p.textContent('#percent'),'400%')
  await p.dispatchEvent('#viewport','wheel',{deltaX:40,deltaY:-25})
  assert.equal(await p.textContent('#percent'),'400%')
  await pinch(137)
  await p.waitForFunction(()=>document.querySelector('#percent').textContent==='100%')
  const pins=[]
  await p.route('**/api/context',async route=>{
    const data=route.request().postDataJSON()
    if(data.add_pin){pins.push(data);await delay(500)}
    await route.continue()
  })
  await p.click('#point')
  await p.click('#photo svg')
  await p.fill('#pin-text','输入中')
  await p.dispatchEvent('#pin-text','keydown',{key:'Enter',isComposing:true})
  assert(await p.isEditable('#pin-text'))
  await p.fill('#pin-text','exactly once')
  await p.press('#pin-text','Enter')
  assert(!await p.isEditable('#pin-text'))
  await p.press('#pin-text','Enter')
  await p.locator('#pin-form').waitFor({state:'hidden'})
  // The events stream stays open. Wait for the saved pin to replace its draft.
  await p.locator('#markers .marker:not(.pending)').waitFor()
  assert.equal(pins.length,1)
  assert(pins[0].base_generation)
  await p.click('.marker')
  await p.fill('#pin-text','revised')
  await p.press('#pin-text','Enter')
  await p.locator('#pin-form').waitFor({state:'hidden'})
  assert.deepEqual(study(root,'brief').context.panel_pins.Fig1a.map(n=>n.text),['revised'])
  await p.click('#exit-view')
  await p.click('[data-tab=compose]')
  await p.fill('#asset','pending diagram')
  const base_generation=study(root,'brief').generation
  const propose=size=>study(root,'propose',{kind:'adjust',base_generation,edits:{Fig1a:{'panel.size':size}}})
  const a=propose('120x55'),b=propose('180x55')
  await p.waitForFunction(()=>document.querySelector('#count').textContent==='2')
  await expectPills(p)
  assert.equal(await p.inputValue('#asset'),'pending diagram')
  await p.click('[data-tab=reviews]')
  await p.fill('#reason','for this proposal only')
  const id=await p.inputValue('#choose')
  assert([a,b].some(item=>item.proposal_id===id))
  study(root,'reject',{proposal_id:id,reason:'other client'})
  await p.waitForSelector('#reason',{state:'detached'})
  assert.equal(await p.locator('[data-tab=figures]').getAttribute('aria-pressed'),'true')
  await p.click('[data-tab=reviews]')
  assert.equal(await p.inputValue('#reason'),'')
  await p.close()
  await stop()
}
async function operationOrder(){
  const root=path.join(tmp,'Order')
  setup(root,'Order','Y')
  await start(root)
  const p=await page()
  const snapshot=async()=> (await fetch(url+'/api/state')).json()
  const open=async path=>{
    const {study_epoch}=await snapshot()
    const res=await fetch(url+'/api/switch',{method:'POST',headers:{Origin:url,'Content-Type':'application/json'},body:JSON.stringify({path,study_epoch})})
    assert(res.ok)
  }
  await p.goto(url)
  await p.click('.tile')
  let resume
  const holdNote=new Promise(done=>resume=done)
  await p.route('**/api/context',async r=>{
    if(r.request().postDataJSON().note==='earlier')await holdNote
    await r.continue()
  })
  const written=p.waitForResponse(r=>r.url().endsWith('/api/context')&&r.request().postDataJSON().note==='final')
  for(const value of ['earlier','final']){
    await p.fill('#note',value)
    await p.press('#note','Enter')
  }
  resume()
  assert((await written).ok())
  assert.equal((await snapshot()).context.panel_notes.Fig1a,'final')
  await p.fill('#note','in progress')
  await p.dispatchEvent('#note','keydown',{key:'Enter',isComposing:true})
  assert(await p.locator('#note').evaluate(el=>el===document.activeElement))
  await open(B)
  await p.waitForFunction(()=>document.title.includes('Beta'))
  await p.click('.tile')
  assert.equal(await p.inputValue('#note'),'original B')
  await open(root)
  await p.waitForFunction(()=>document.title.includes('Order'))
  await p.click('.tile')
  assert.equal(await p.inputValue('#note'),'in progress')
  study(root,'context',{selected_panel:'Fig1a',note:'changed elsewhere'})
  await p.waitForSelector('#note-conflict')
  assert(await p.evaluate(()=>document.querySelector('#viewport').getBoundingClientRect().bottom<=
    document.querySelector('#note-conflict').getBoundingClientRect().top))
  assert.equal(await p.inputValue('#note'),'in progress')
  await p.click('#keep-note')
  assert.equal(await p.inputValue('#note'),'changed elsewhere')
  await p.fill('#note','user revision')
  study(root,'context',{selected_panel:'Fig1a',note:'concurrent edit'})
  const saved=p.waitForResponse(r=>r.url().endsWith('/context')&&r.ok())
  await p.click('#replace-note')
  await saved
  assert.equal((await snapshot()).context.panel_notes.Fig1a,'user revision')
  await p.click('#exit-view')
  await p.click('[data-tab=compose]')
  let release
  const hold=new Promise(done=>release=done)
  const initial=(await snapshot()).grid_hash
  await p.route('**/api/plate', async r=>{await hold;await r.continue()})
  await p.fill('#asset','External image')
  await p.click('[data-op=placeholder]')
  try {assert(await p.isDisabled('#more'))} finally {release()}
  await p.click('#more')
  const exported=p.waitForResponse(r=>r.url().endsWith('/api/export'))
  await p.click('#publish')
  assert((await exported).ok())
  const state=JSON.parse(fs.readFileSync(root+'/.sciplot/study.json'))
  assert.equal(state.submission_grid,(await snapshot()).grid_hash)
  assert.notEqual(state.submission_grid,initial)
  if(await p.isVisible('#asset')){
    await p.focus('#asset')
    await p.keyboard.press('Meta+z')
    assert.equal((await snapshot()).grid_hash,state.submission_grid)
  }
  await p.focus('[data-op=undo]')
  const undo=p.waitForResponse(r=>r.url().endsWith('/api/plate')&&r.ok())
  await p.keyboard.press('Meta+z')
  await undo
  assert.equal((await snapshot()).grid_hash,initial)
  const base_generation=study(root,'brief').generation
  const propose=size=>study(root,'propose',{kind:'adjust',base_generation,edits:{Fig1a:{'panel.size':size}}})
  const a=propose('120x55'),b=propose('180x55')
  await p.waitForFunction(()=>document.querySelector('#count').textContent==='2')
  await p.click('[data-tab=reviews]')
  const chosen=p.waitForResponse(r=>r.url().endsWith('/context')&&r.ok()&&r.request().postDataJSON().selected_proposal===a.proposal_id)
  await p.selectOption('#choose',a.proposal_id)
  await chosen
  await p.reload()
  await p.click('[data-tab=reviews]')
  assert.equal(await p.inputValue('#choose'),a.proposal_id)
  assert.equal((await snapshot()).context.selected_proposal,a.proposal_id)
  study(root,'accept',{proposal_id:b.proposal_id})
  await p.waitForSelector('.danger')
  assert.doesNotMatch(await p.locator('.review').innerText(),/"code":/)
  assert.match(await p.locator('.proof figcaption').first().textContent(),/提案原版/)
  assert(await p.isDisabled('[data-action=accept]'))
  assert(await p.isEnabled('[data-action=reject]'))
  await p.close()
  await stop()
}
async function panelLifecycle(){
  const root=path.join(tmp,'Lifecycle'),p=await page()
  setup(root,'Lifecycle','Y')
  await start(root)
  try{
    async function accept(q,kind){
      await p.goto(url)
      await p.click('[data-tab=reviews]')
      const review=p.locator('.review')
      await review.locator('.proof img').first().waitFor()
      const pics=review.locator('.proof img')
      assert(await pics.evaluateAll(async imgs=>{
        await Promise.all(imgs.map(img=>img.decode()))
        return imgs.every(img=>img.naturalWidth>0)
      }))
      if(kind==='remove'){
        assert.equal(await pics.count(),1)
        assert.match(await review.innerText(),/将被移除|Will be removed/)
      }
      if(kind==='replace')assert.equal(await pics.count(),2)
      if(kind==='rename')assert.match(await review.locator('.renames').innerText(),/Fig1a.*→.*Fig2b/)
      if(kind==='replace')for(const lang of ['zh','en'])for(const width of [1280,420])for(const theme of ['light','dark']){
        await p.evaluate(lang=>{const el=document.querySelector('#language');el.value=lang;el.dispatchEvent(new Event('change',{bubbles:true}))},lang)
        await p.setViewportSize({width,height:860})
        await p.emulateMedia({colorScheme:theme})
        await p.waitForFunction(([lang,theme])=>document.documentElement.lang.startsWith(lang)&&document.documentElement.dataset.theme===theme,[lang,theme])
        await p.locator('[data-action=accept]').waitFor()
        assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
      }
      const accepted=p.waitForResponse(r=>r.url().endsWith('/'+q.proposal_id+'/accept'))
      await p.click('[data-action=accept]')
      assert.equal((await accepted).status(),200)
      await p.locator('[data-tab=reviews]').waitFor({state:'hidden'})
    }
    for(const request of [
      {kind:'replace',figures:[{name:'Fig1a',rule_id:'ordinary_xy',panel_size:'90x55',source:'prepared/in.csv',x:0,y:2}]},
      {kind:'rename',renames:{Fig1a:'Fig2b'}},
      {kind:'remove',panels:['Fig1a']}
    ]){
      const q=(await call('study_propose',{paper:root,...request})).structuredContent
      assert(q.layout_ok)
      await accept(q,request.kind)
      const stem=request.kind==='rename'?'Fig2b':'Fig1a'
      const published=request.kind==='remove'?[]:['pdf','png','svg'].map(ext=>stem+'.'+ext)
      assert.deepEqual(fs.readdirSync(root+'/figures').sort(),published)
      if(published.length){
        const png=fs.readFileSync(path.join(root,'figures',stem+'.png'))
        const density=png.indexOf('pHYs')
        assert(density>0)
        assert.equal(png.readUInt32BE(density+4),11811)
        assert.equal(png.readUInt32BE(density+8),11811)
        assert.equal(png[density+12],1)
      }
      const history_id=study(root,'history').history[0].id
      await accept(study(root,'rollback',{history_id}),'rollback')
      assert.deepEqual(fs.readdirSync(root+'/figures').sort(),['Fig1a.pdf','Fig1a.png','Fig1a.svg'])
    }
    const submit=args=>study(root,'accept',{proposal_id:study(root,'propose',args).proposal_id})
    submit({kind:'create',figures:['60x55','120x112.5'].map((panel_size,i)=>({
      name:i?'Tall':'Bottom',rule_id:'ordinary_xy',panel_size,source:'prepared/in.csv',x:0,y:1
    }))})
    submit({kind:'compose',group:'Fig1',cells:[
      {kind:'panel',panel:'Fig1a',row:0,col:0},{kind:'panel',panel:'Bottom',row:1,col:0},
      {kind:'panel',panel:'Tall',row:0,col:2}
    ]})
    await p.goto(url)
    await p.locator('.tile[data-panel=Tall]').waitFor()
    await p.click('[data-tab=compose]')
    await p.locator('.board [data-art=Tall][src]').waitFor()
    const edges=await p.evaluate(async()=>{
      const imgs=['Fig1a','Bottom','Tall'].map(n=>document.querySelector('.board img[data-art="'+n+'"]'))
      await Promise.all(imgs.map(im=>im.decode()))
      const [a,b,t]=imgs.map(im=>im.getBoundingClientRect())
      return [t.top-a.top,t.bottom-b.bottom,t.width/t.height]
    })
    assert(Math.abs(edges[0])<.1&&Math.abs(edges[1])<.1&&Math.abs(edges[2]-120/112.5)<.001,JSON.stringify(edges))
    console.log('PASS: 120x112.5 flush, 1280/420 zh/en light/dark panel replace, rename, remove and rollback')
  }finally{
    await p.close()
    await stop()
  }
}

async function probeAndMeasure(page,host){
  const photo=host.locator('#photo[data-points=ready] svg')
  await photo.waitFor()
  const data=await photo.locator('g[data-view-id]').first().evaluate(el=>({...el.dataset}))
  const [l,t,w,h]=data.plotMm.split(',').map(Number)
  const fraction=(k,v)=>{
    const [lo,hi]=data[k+'Domain'].split(',').map(Number)
    return (v-lo)/(hi-lo)
  }
  const xy=v=>[l+w*fraction('x',v),t+h*(1-fraction('y',v))]
  const r=await photo.boundingBox(),mouse=page.mouse
  const move=([x,y],extra=0)=>mouse.move(r.x+x*r.width/60+extra,r.y+y*r.height/55)
  const card=host.locator('#probe-card')
  await move(xy(1),11)
  assert(await card.isHidden())
  await move(xy(1),7)
  assert.match(await card.textContent(),/Fig1a.*layer:main:.*#1.*x = 1.*y = 1/)
  if(host===page){
    await page.keyboard.press('c')
    const copied=JSON.parse(await page.evaluate(()=>navigator.clipboard.readText()))
    assert.deepEqual([copied.row,copied.x,copied.y,copied.panel],[1,1,1,'Fig1a'])
  }
  await page.keyboard.down('Shift')
  await mouse.down()
  await move(xy(3))
  const mm=Math.hypot(...xy(3).map((v,i)=>v-xy(1)[i]))
  assert.match(await card.textContent(),/ΔX = 2.*ΔY = 2/)
  assert((await card.textContent()).includes(mm.toFixed(3)))
  assert(await host.locator('#probe-line').isVisible())
  await mouse.up()
  await page.keyboard.up('Shift')
  assert(await card.isHidden())
  await host.locator('#caliper').click()
  await move([2,2])
  await mouse.down()
  await move([5,6])
  assert.match(await card.textContent(),/Δmm 5.00/)
  assert.doesNotMatch(await card.textContent(),/ΔX/)
  await page.keyboard.press('Escape')
  await mouse.up()
  assert(await card.isHidden()&&await photo.isVisible())
  assert.equal(await host.locator('#caliper').getAttribute('aria-pressed'),'false')
  await host.locator('#caliper').click()
  await host.locator('#point').click()
  assert.equal(await host.locator('#caliper').getAttribute('aria-pressed'),'false')
  await move(xy(2))
  assert.match(await card.textContent(),/#2.*x = 2.*y = 2/)
  await page.keyboard.down('Shift')
  await mouse.down()
  await move(xy(3))
  assert.match(await card.textContent(),/ΔX = 1.*ΔY = 1/)
  await mouse.up()
  await page.keyboard.up('Shift')
  assert(await host.locator('#pin-form').isHidden())
  assert.equal(await host.locator('#point').getAttribute('aria-pressed'),'true')
  await host.locator('#caliper').click()
  assert.equal(await host.locator('#point').getAttribute('aria-pressed'),'false')
  await host.locator('#view-mode').click()
  assert.equal(await host.locator('.viewer-bar [aria-pressed=true]').count(),1)
  console.log('PASS: frozen probe and caliper',host===page?'local':'embedded',mm)
}

async function drawRegion(page,host,copy=false){
  const photo=host.locator('#photo svg')
  await photo.waitFor()
  await host.locator('#point').click()
  const r=await photo.boundingBox()
  const [l,t,w,h]=await photo.locator('g[data-view-id]').first().evaluate(el=>el.dataset.plotMm.split(',').map(Number))
  const mouse=page.mouse
  const move=(x,y)=>mouse.move(r.x+(l+x*w)*r.width/60,r.y+(t+y*h)*r.height/55,{steps:5})
  await move(.76,.63)
  await mouse.down()
  await move(.24,.22)
  const draft=host.locator('.marker.box-pin.pending')
  assert.match(await draft.getAttribute('data-measure'),/ × .* mm$/)
  assert.equal(await draft.innerText(),'1')
  await mouse.up()
  await host.locator('#pin-text').fill('Inspect range')
  if(copy)await host.locator('#save-revisions').click()
  else await host.locator('#pin-text').press('Enter')
  await host.locator('#pin-form').waitFor({state:'hidden'})
  const marker=host.locator('.marker.box-pin:not(.pending)')
  await marker.waitFor()
  return marker
}

async function segmentReview(){
  const root=path.join(tmp,'Split axes'),p=await page()
  study(root,'init')
  fs.writeFileSync(root+'/prepared/steps.csv','Time (s),Power (W)\n1,1\n6,7\n45,39\n50,41\n90,85\n98,98\n')
  const figures=[{name:'Fig1a',panel_size:'150x112.5',rule_id:'ordinary_xy',source:'prepared/steps.csv',x:0,y:1,
    limits:{x:[0,100],y:[0,100]},axis_breaks:[{axis:'x',range:[20,73]},{axis:'y',ranges:[[10,35],[50,80]],weights:[1,1.5,1]}]}]
  const proposal=study(root,'propose',{kind:'create',figures})
  study(root,'accept',{proposal_id:proposal.proposal_id})
  await start(root)
  try{
    await p.goto(url)
    await p.click('.tile')
    await p.locator('#photo g[data-segment]').first().waitFor()
    const parts=await p.locator('#photo g[data-segment]').evaluateAll(nodes=>Object.fromEntries(nodes.map(n=>[n.dataset.segment,{...n.dataset}])))
    assert.equal(Object.keys(parts).length,6)
    const drafts=async(part,box,cross=false)=>{
      await p.click('#point')
      const r=await p.locator('#photo').boundingBox()
      const [a,b,w,h]=part.plotMm.split(',').map(Number)
      const xy=(u,v)=>[r.x+r.width*(a+w*u)/150,r.y+r.height*(b+h*v)/112.5]
      const start=xy(.25,.3)
      await p.mouse.move(...start)
      await p.mouse.down()
      if(box)await p.mouse.move(...xy(cross?1.25:.75,.7),{steps:4})
      await p.mouse.up()
      await p.locator('#pin-form').waitFor()
      const pin=await p.locator('.marker.pending').evaluate(el=>el.pin)
      if(cross)assert(!pin.data_box)
      else{
        const data=box?pin.data_box:pin.data_at
        assert.equal(data.view_id,'main')
        for(const [i,k] of ['x','y'].entries()){
          const [lo,hi]=part[k+'Domain'].split(',').map(Number)
          const expected=i?[.3,.7]:[.25,.75]
          const values=box?data[k]:[data[k]]
          values.forEach((v,j)=>assert(Math.abs((v-lo)/(hi-lo)-(box?expected[j]:i?.7:.25))<.025))
        }
      }
      await p.click('#cancel-pin')
    }
    for(const part of Object.values(parts)){
      await drafts(part,false)
      await drafts(part,true)
    }
    await drafts(parts[0],true,true)
    console.log('PASS: point and box inversion in all six segments, no cross-gap interval')
  }finally{await p.close();await stop()}
}

async function boxReview(){
  const root=path.join(tmp,'Region review'),p=await page()
  setup(root,'Region review','Y')
  await start(root)
  try{
    await p.context().grantPermissions(['clipboard-read','clipboard-write'],{origin:url})
    await p.goto(url)
    await p.click('.tile')
    await probeAndMeasure(p,p)
    const marker=await drawRegion(p,p)
    const read=async()=> (await call('study_brief',{scope:'revision_queue'})).structuredContent.revision_queue[0].pins[0]
    const pin=await read()
    assert.equal(pin.kind,'box')
    assert.equal(pin.target,'view:main')
    assert(pin.targets_in_box.some(t=>t.startsWith('layer:main:')))
    assert.deepEqual(Object.keys(pin.targets_config).sort(),[...pin.targets_in_box].sort())
    const near=(a,b,epsilon=.005)=>assert(Math.abs(a-b)<epsilon,a+' vs '+b)
    const [x,y,right,bottom]=pin.box
    near(pin.x,(x+right)/2)
    near(pin.y,(y+bottom)/2)
    pin.box_mm.forEach((v,i)=>near(v,[x*60,y*55,(right-x)*60,(bottom-y)*55][i],.006))
    pin.view_relative_box.box.forEach((v,i)=>near(v,[.24,.22,.52,.41][i],.012))
    const chart=p.locator('#photo g[data-view-id]').first()
    const attributes=await chart.evaluate(el=>({...el.dataset}))
    for(const [key,limits] of [['x',[.24,.76]],['y',[.37,.78]]]){
      const [a,b]=attributes[key+'Domain'].split(',').map(Number)
      pin.data_box[key].forEach((n,i)=>near(n,a+limits[i]*(b-a),.012*(b-a)))
    }
    await p.fill('#zoom','160')
    await p.dispatchEvent('#viewport','wheel',{deltaX:23,deltaY:-40})
    const img=await p.locator('#photo').boundingBox(), rect=await marker.boundingBox()
    near((rect.x-img.x)/img.width,x)
    near(rect.width/img.width,right-x)
    await p.click('#percent')
    await marker.hover()
    await p.locator('#pin-form').waitFor()
    await marker.click()
    await p.fill('#pin-text','Magnify this range')
    await p.press('#pin-text','Enter')
    await p.locator('#pin-form').waitFor({state:'hidden'})
    assert.deepEqual(await read(),{...pin,text:'Magnify this range'})
    await p.reload()
    await p.click('#revision-queue')
    await p.click('#copy-revisions')
    await p.locator('#toast').waitFor()
    const prompt=await p.evaluate(()=>navigator.clipboard.readText())
    for(const field of ['revision_queue','resolve_pins','data_box','view_relative_box.box','box_mm','targets_in_box'])assert(prompt.includes(field))
    assert(!prompt.includes('Magnify this range'))
    await p.click('#revision-queue')
    await p.locator('#queue-drawer .pin-entry').click()
    await p.locator('.box-pin.active:focus').waitFor()
    assert.equal(await p.inputValue('#pin-text'),'Magnify this range')
    await p.click('#remove-pin')
    await marker.waitFor({state:'detached'})
    // Exercise the five-pixel boundary and inverse mapping in the live SVG.
    const stroke=async(dx,dy)=>{
      await p.click('#point')
      const r=await p.locator('#photo').boundingBox()
      const cx=Math.floor(r.x+r.width*.5),cy=Math.floor(r.y+r.height*.5)
      await p.mouse.move(cx,cy)
      await p.mouse.down()
      await p.mouse.move(cx+dx,cy+dy)
      await p.mouse.up()
      await p.locator('#pin-form').waitFor()
      const draft=await p.locator('.marker.pending').evaluate(el=>el.pin)
      await p.click('#cancel-pin')
      return draft
    }
    assert.equal((await stroke(2,4)).kind,'point')
    assert.equal((await stroke(3,4)).kind,'box')
    await chart.evaluate(el=>Object.assign(el.dataset,{orientation:'vertical',xDomain:'1,100,log',xDirection:'descending',yDomain:'-4,6,linear',yDirection:'descending'}))
    const region=await stroke(60,80)
    const [a,b,w,h]=region.view_relative_box.box
    near(region.data_box.x[0],100**(1-a-w))
    near(region.data_box.x[1],100**(1-a))
    near(region.data_box.y[0],-4+10*b)
    near(region.data_box.y[1],-4+10*(b+h))
    for(const type of ['waterfall','axis_break']){
      await chart.evaluate((el,t)=>el.dataset.viewType=t,type)
      assert(!(await stroke(60,80)).data_box)
    }
    console.log('PASS: region gesture, domain inversion, zoom, edit, reopen, clipboard and removal')
  }finally{await p.close();await stop()}
}

async function revisionQueue(){
  const root=path.join(tmp,'Review & feedback'),p=await page()
  setup(root,'Feedback','Y')
  const create=study(root,'propose',{kind:'create',figures:[
    {name:'Fig2a',panel_size:'60x55',rule_id:'ordinary_xy',source:'prepared/in.csv',x:'X',y:'Z'}
  ]})
  study(root,'accept',{proposal_id:create.proposal_id})
  const grid=study(root,'propose',{kind:'grid',grid:[
    {id:'Fig1',title:'First',panels:['Fig1a']},{id:'Fig2',title:'Second',panels:['Fig2a']}
  ]})
  study(root,'accept',{proposal_id:grid.proposal_id})
  study(root,'context',{selected_panel:'Fig1a',note:'Check <b> scale',lock:'Fig1a'})
  for(const [x,text] of [[.34,'Keep'],[.77,'Extend axis']])
    study(root,'context',{selected_panel:'Fig2a',add_pin:{x,y:.45,text,target:'axis:main:x'}})
  await start(root)
  try{
    await p.context().grantPermissions(['clipboard-read','clipboard-write'],{origin:url})
    await p.goto(url)
    const trigger=p.locator('#revision-queue'), drawer=p.locator('#queue-drawer')
    await trigger.waitFor()
    for(const [width,language,theme] of [[420,'en','dark'],[1280,'zh','light']]){
      await p.setViewportSize({width,height:860})
      await p.emulateMedia({colorScheme:theme})
      await p.evaluate(lang=>{
        const select=document.querySelector('#language')
        select.value=lang
        select.dispatchEvent(new Event('change',{bubbles:true}))
      },language)
      await p.waitForFunction(([lang,theme])=>document.documentElement.lang.startsWith(lang)&&document.documentElement.dataset.theme===theme,[language,theme])
      assert.equal(await trigger.getAttribute('aria-label'),(language==='en'?'Revision Queue':'待改意见')+' (3)')
      await trigger.click()
      await drawer.waitFor()
      assert.equal(await drawer.locator('section').count(),2)
      assert.equal(await drawer.locator('section b').count(),0)
      assert.match(await drawer.locator('section h3').first().textContent(),/Fig1a\s+(Locked|已锁定)/)
      assert.match(await drawer.innerText(),/Fig2a/)
      assert(await drawer.evaluate(el=>el.scrollWidth<=el.clientWidth&&document.body.scrollWidth<=innerWidth))
      if(process.env.ART)await p.screenshot({path:path.join(process.env.ART,'queue-'+width+'.png')})
      await p.click('#copy-revisions')
      await p.locator('#toast').waitFor()
      const prompt=await p.evaluate(()=>navigator.clipboard.readText())
      assert(prompt.includes('sciplot_study_brief(scope="revision_queue"') && prompt.includes(root))
      assert(!prompt.includes('Check <b>')&&!prompt.includes('Extend axis'))
    }
    await p.click('#tools')
    await p.fill('#search','Fig1a')
    await trigger.click()
    await p.evaluate(()=>document.addEventListener('animationstart',e=>{
      if(e.animationName==='pin-pulse'&&e.target.matches('.marker.active'))window.pulsed=e.target.textContent
    }))
    await drawer.locator('.pin-entry').filter({hasText:'Extend axis'}).click()
    await p.waitForFunction(()=>window.pulsed==='2')
    assert.equal(await p.inputValue('#pin-text'),'Extend axis')
    assert.equal(await p.locator('#pin-target').textContent(),'坐标轴 · main · x')
    await p.click('#exit-view')
    await p.locator('#revision-queue:focus').waitFor()
    const {revision_queue:rows}= (await call('study_brief',{scope:'revision_queue'})).structuredContent
    const pin=rows[1].pins[1]
    await call('study_propose',{kind:'adjust',panel:'Fig2a',patch:{'axis:main:x.limits':[0,5]},resolve_pins:[pin.id]})
    await p.click('[data-tab=reviews]')
    await p.click('[data-action=accept]')
    await p.locator('#revision-queue[aria-label="待改意见 (2)"]').waitFor()
    await trigger.click()
    assert.doesNotMatch(await drawer.innerText(),/Extend axis/)
    assert.match(await drawer.innerText(),/Keep/)
    await p.keyboard.press('Escape')
    const history_id=study(root,'history').history[0].id
    study(root,'rollback',{history_id})
    await p.click('[data-tab=reviews]')
    await p.click('[data-action=accept]')
    await p.locator('#revision-queue[aria-label="待改意见 (3)"]').waitFor()
    await trigger.click()
    assert.match(await drawer.innerText(),/Extend axis/)
    console.log('PASS: revision queue, clipboard, filtered cross-panel pulse, selective acceptance and rollback')
  }finally{await p.close();await stop()}
}

async function preferenceReview(){
  const root=path.join(tmp,'Preferences'), p=await page()
  setup(root,'Preferences','Y')
  await start(root)
  try {
    const saved=fs.readFileSync(root+'/Paper.sciplot')
    const file=path.join(tmp,'.sciplot','preferences.json')
    const setting={level:'personal',set:{line_width_pt:1.25,'line.opacity':.8,'inset.background':'transparent','marker.thin_factor':'auto'}}
    const entry=await call('study_propose',{kind:'preference',preference:setting})
    assert.equal(entry.structuredContent.preference.level,'personal')
    assert(!fs.existsSync(file))
    await p.goto(url)
    await p.click('[data-tab=reviews]')
    for(const key of Object.keys(setting.set))assert((await p.locator('.preference-review').innerText()).includes(key))
    assert.match(await p.locator('.preference-review').innerText(),/line_width_pt.*1\.25/)
    await p.click('[data-action=accept]')
    await p.waitForFunction(()=>document.querySelector('[data-tab=reviews]').hidden)
    assert.equal(JSON.parse(fs.readFileSync(file)).defaults.line_width_pt,1.25)
    for(const action of ['reset','undo']){
      await p.click('#more')
      await p.click('[data-level=personal][data-preference='+action+']')
      await p.waitForSelector('#change-preview .preference-review')
      await p.click('#change-preview [value=apply]')
      await p.waitForFunction(()=>document.querySelector('[data-tab=reviews]').hidden)
      assert.deepEqual(JSON.parse(fs.readFileSync(file)).defaults,action==='undo'?setting.set:{})
    }
    await p.click('#palette-toggle')
    await p.click('[data-palette-default]')
    await p.waitForSelector('#change-preview .preference-review')
    assert.deepEqual(JSON.parse(fs.readFileSync(file)).defaults,setting.set)
    await p.click('#change-preview [value=apply]')
    await p.waitForFunction(()=>document.querySelector('[data-tab=reviews]').hidden)
    assert.deepEqual(JSON.parse(fs.readFileSync(file)).defaults,{...setting.set,palette:'refined_bright_8'})
    assert.deepEqual(fs.readFileSync(root+'/Paper.sciplot'),saved)
    const recipe=await call('panel_recipe',{panel:'Fig1a'})
    assert.equal(recipe.structuredContent.views.length,1)
    assert(!JSON.stringify(recipe.structuredContent).includes('in.csv'))
  }finally{
    await p.close()
    await stop()
  }
}

async function derivationReview(){
  const root=path.join(tmp,'Evidence'), p=await page()
  setup(root,'Evidence','Y')
  const write=(file,body)=>{
    fs.writeFileSync(path.join(root,file),body)
    return require('node:crypto').createHash('sha256').update(body).digest('hex')
  }
  const script_sha256=write('scripts/verify.py','raise RuntimeError()\n')
  const sha256=write('raw/test.csv','raw\n')
  write('prepared/summary.csv','Sample,Mean (MPa),SD (MPa),n\nA,4,1,3\nB,7,2,3\n')
  write('prepared/values.csv','Sample,ID,Value (MPa)\nA,A1,3\nA,A2,4\nA,A3,5\nB,B1,5\nB,B2,7\nB,B3,9\n')
  write('prepared/summary.derivation.json',JSON.stringify({
    schema_version:1,quantity:'Strength',unit:'MPa',script_id:'external',script_sha256,
    raw_inputs:[{raw_id:'batch',sha256,path:'raw/test.csv'}],
    method:{title:'External method',formula:'f(x)',parameters:{k:3}},
    specimens:['A','B'].flatMap((sample_id,j)=>(j?[5,7,9]:[3,4,5]).map((value,i)=>({
      sample_id,specimen_id:sample_id+(i+1),value,included:true,
      window:{x_min:1,x_max:3,x_unit:'s'},trace_ref:{panel:'Fig1a',source:'prepared/in.csv'}}))),
    excluded:[{sample_id:'A',specimen_id:'A0',reason:'slip <test>'}],
    summaries:[{sample_id:'A',mean:4,sd:1,n:3,sem:1/Math.sqrt(3)},
      {sample_id:'B',mean:7,sd:2,n:3,sem:2/Math.sqrt(3)}]
  }))
  study(root,'register',{raw:[{id:'batch',path:'raw/test.csv'}],
    scripts:[{id:'external',path:'scripts/verify.py',inputs:['batch'],outputs:['prepared/summary.csv']}]})
  const stats={quantity:'Strength',unit:'MPa',summary:{source:'prepared/summary.csv',sample_id:0,mean:1,sd:2,n:3},
    replicates:{source:'prepared/values.csv',sample_id:0,specimen_id:1,value:2}}
  const proposal=study(root,'propose',{kind:'create',figures:[{name:'Bars',panel_size:'90x55',
    bindings:{stats},views:[{id:'main',rule_id:'categorical',bindings:['stats'],decorations:[
      {type:'bracket',id:'pair',x1:1,x2:2,y:10,text:'*',tip_mm:1.1,
        derived:{inputs:['stats'],method:'External comparison',params:{}}}
    ]}]}]})
  await start(root)
  try{
    await p.goto(url+'/?proposal='+proposal.proposal_id)
    await p.click('[data-review-panel=Bars] img')
    await p.locator('#photo [data-target="layer:main:bars-A"]').first().click()
    await p.waitForSelector('#evidence:visible')
    assert.match(await p.innerText('#evidence'),/A3[\s\S]*哈希已核验/)
    await p.click('#evidence section button')
    await p.waitForFunction(()=>document.querySelector('#panel-title').textContent==='Fig1a')
    await p.click('#exit-view')
    await p.click('[data-action=accept]')
    await p.click('[data-panel=Bars]')
    await p.locator('#photo [data-target="decoration:main:pair"] text').first().click()
    await p.waitForSelector('#evidence:visible')
    assert.equal(await p.locator('#evidence section').count(),2)
    const pair=await p.innerText('#evidence')
    assert(pair.includes('A1')&&pair.includes('B3'),pair)
    await p.click('#evidence .row button')
    await p.locator('#photo [data-target="layer:main:bars-A"]').first().click()
    await p.waitForSelector('#evidence:visible')
    const body=await p.innerText('#evidence')
    for(const value of ['Mean ± SD, n = 3','A1','A3','1 – 3 s','slip <test>','f(x)','k = 3','哈希已核验'])
      assert(body.includes(value),body)
    assert(!body.includes('B1'))
    await p.click('#evidence summary')
    assert((await p.innerText('#evidence')).includes(sha256))
    await p.click('#evidence section button')
    await p.waitForFunction(()=>document.querySelector('#panel-title').textContent==='Fig1a')
    assert(await p.locator('#evidence').isHidden())
    const card=(await call('app',{paper:root,action:'derivation',panel:'Bars',target:'layer:main:bars-B'})).structuredContent
    assert.equal(card.cards[0].summary.mean,7)
    console.log('PASS: verified bracket endpoints, per-bar specimen card, method, exclusions, raw hash, source trace jump and MCP App')
  }finally{await p.close();await stop()}
}

async function legendReview(){
  const root=path.join(tmp,'Legend')
  study(root,'init',{title:'Legend visibility'})
  fs.writeFileSync(root+'/prepared/in.csv','Time (s),Signal (V),Signal (V)\n0,1,2\n1,2,3\n2,3,4\n')
  const fig={name:'Fig1a',panel_size:'90x55',rule_id:'ordinary_xy',source:'prepared/in.csv',
    x:0,series:[{y:1,label:'Upper'},{y:2,label:'Lower'}],legend:false}
  const first=study(root,'propose',{kind:'create',figures:[fig]})
  study(root,'accept',{proposal_id:first.proposal_id})
  const p=await page()
  await start(root)
  try{
    for(const visible of [true,false]){
      const patch=visible?{'view:main.legend':true}:{'guide:legend.visible':false}
      const proposal=(await call('study_propose',{paper:root,kind:'adjust',panel:'Fig1a',patch})).structuredContent
      assert(proposal.layout_ok)
      const proof=proposal.invariance_report.Fig1a
      assert(proof.preserved.data_unchanged)
      assert.deepEqual(proof.unexpected_drift||[],[])
      await p.goto(url)
      await p.click('[data-tab=reviews]')
      await p.locator('.proof .compare img').first().waitFor()
      assert.equal(await p.locator('.proof .compare img').count(),2)
      await p.click('[data-action=accept]')
      await p.locator('.tile').first().click()
      await p.waitForSelector('#photo svg')
      const key=p.locator('#photo [data-target="guide:legend"]')
      assert.equal((await key.count())>0,visible)
      if(visible){
        const body=(await key.allTextContents()).join(' ')
        assert(body.includes('Upper')&&body.includes('Lower'))
      }
      await p.keyboard.press('Escape')
    }
    console.log('PASS: add and hide a missing legend through adjust and inspect both SVG states')
  }finally{await p.close();await stop()}
}

async function quickGuide(){
  await start(A)
  const p=await page()
  try{
    await p.goto(url)
    const guide=p.locator('#quick-guide')
    await guide.waitFor()
    assert.equal(await guide.locator('li').count(),4)
    assert.equal(await guide.evaluate(g=>g.getBoundingClientRect().bottom<=document.querySelector('main').getBoundingClientRect().top),true)
    await p.click('#guide-done')
    await p.reload()
    await p.waitForSelector('.tile')
    assert(!await guide.isVisible())
    for(const lang of ['zh','en'])for(const width of [1280,420])for(const theme of ['light','dark']){
      await p.setViewportSize({width,height:860})
      await p.emulateMedia({colorScheme:theme})
      await p.evaluate(lang=>{
        const el=document.querySelector('#language')
        el.value=lang
        el.dispatchEvent(new Event('change',{bubbles:true}))
      },lang)
      await p.waitForFunction(theme=>document.documentElement.dataset.theme===theme,theme)
      const label=lang==='zh'?'快速上手':'Quick Guide'
      await p.getByRole('button',{name:label,exact:true}).click()
      await guide.waitFor()
      assert.match(await guide.textContent(),lang==='zh'?/采纳/:/Accept/)
      for(const word of ['Box-Pin','Shift','1:1','300 dpi','Source Data.xlsx','Statistical_Reporting_Summary.md'])assert((await guide.textContent()).includes(word))
      assert(await guide.evaluate(g=>{
        const r=g.getBoundingClientRect()
        return r.right<=innerWidth && r.left>=0 && r.bottom<=innerHeight && g.scrollHeight<=g.clientHeight+1 && g.scrollWidth<=g.clientWidth+1
      }))
      if(process.env.GUIDE_ART)await p.screenshot({path:path.join(process.env.GUIDE_ART,`guide-${lang}-${width}-${theme}.png`),animations:'disabled'})
      await p.keyboard.press('Escape')
      await guide.waitFor({state:'hidden'})
    }
    console.log('PASS: first-use dismissal, manual quick guide and keyboard in both languages, themes and widths')
  }finally{await p.close();await stop()}
}

async function daemonFocus(){
  const home=fs.mkdtempSync(path.join(tmp,'daemon-'))
  const cfg=path.join(home,'.sciplot')
  const control=(...args)=>JSON.parse(execFileSync(cli,['serve',...args,'--json'],{
    env:{...env,HOME:home,TMPDIR:home,SCIPLOT_NO_DAEMON:'0',SCIPLOT_NO_RECENT:'0'},timeout:20000
  }))
  const create=(paper,size)=>study(paper,'propose',{kind:'adjust',base_generation:study(paper,'brief').generation,panel:'Fig1a',patch:{'panel.size':size}})
  const a=create(A,'90x55'), b=create(B,'90x55'), another=create(B,'120x55')
  fs.mkdirSync(cfg,{mode:0o700})
  fs.writeFileSync(path.join(cfg,'recent.json'),JSON.stringify([A,B].map(path=>({path,title:path}))))
  const p=await page()
  try{
    const {url}=control(A,'--daemon','--port','0','--no-open')
    const {token}=JSON.parse(fs.readFileSync(path.join(cfg,'workbench.json')))
    async function focus(paper,{proposal_id}){
      const reply=await fetch(url+'/api/focus',{method:'POST',
        headers:{'Content-Type':'application/json',Authorization:'Bearer '+token},
        body:JSON.stringify({paper,proposal_id,panel:'Fig1a'})})
      assert.equal(reply.status,200)
      await p.waitForFunction(key=>new URL(location.href).searchParams.get('proposal')===key,proposal_id)
      assert.equal(new URL(p.url()).searchParams.get('paper'),paper)
      assert.equal(new URL(p.url()).searchParams.get('panel'),'Fig1a')
      assert.equal(await p.getAttribute('[data-tab=reviews]','aria-pressed'),'true')
      assert(await p.locator('[data-review-panel=Fig1a]').isVisible())
      assert(!p.url().includes(token))
    }
    await p.goto(url)
    await p.waitForSelector('.tile')
    await p.goto(url+'/?'+new URLSearchParams({paper:B,proposal:b.proposal_id,panel:'Fig1a'}))
    await p.waitForSelector('#choose')
    assert.equal(await p.inputValue('#choose'),b.proposal_id)
    await focus(A,a)
    await focus(B,b)
    assert.equal(await p.inputValue('#choose'),b.proposal_id)
    await focus(B,another)
    assert.equal(await p.inputValue('#choose'),another.proposal_id)
    await p.reload()
    await p.waitForSelector('#choose')
    assert.equal(await p.inputValue('#choose'),another.proposal_id)
    console.log('PASS: authenticated daemon switches studies and reviews in the same Chromium tab')
  }finally{
    await p.close()
    assert.equal(control('--stop').running,false)
    for(const [root,q] of [[A,a],[B,b],[B,another]])study(root,'reject',{proposal_id:q.proposal_id})
  }
}

async function panelNavigation(){
  const root=path.join(tmp,'Panel navigation')
  study(root,'init')
  fs.writeFileSync(root+'/prepared/in.csv',sample)
  const names=['Fig1a','Fig1b',...Array.from({length:9},(_,i)=>'Fig'+(i+2)+'a')]
  const figures=names.slice().reverse().map(name=>({name,rule_id:'ordinary_xy',source:'prepared/in.csv',x:0,y:1}))
  const {proposal_id}=study(root,'propose',{kind:'create',figures})
  const file=path.join(root,'.sciplot','proposals',proposal_id,'proposal.json')
  const before=fs.readFileSync(file)
  await start(root)
  try{
    for(const width of [420,1280]){
      const p=await page()
      await p.setViewportSize({width,height:840})
      await p.goto(url)
      const input=p.locator('#review-search')
      await input.waitFor()
      assert.deepEqual(await p.locator('[data-review-panel]').evaluateAll(rows=>rows.map(r=>r.dataset.reviewPanel)),names)
      await input.fill('fig 10')
      await input.press('Enter')
      await p.waitForSelector('[data-review-panel=Fig10a][data-located] [data-candidate]:focus')
      assert.equal(new URL(p.url()).searchParams.get('panel'),'Fig10a')
      await input.fill('Fig1')
      await p.click('[data-jump=Fig1a]')
      await p.waitForSelector('[data-review-panel=Fig1a] [data-candidate]:focus')
      await p.keyboard.press('Enter')
      await p.waitForSelector('#viewer[open]')
      for(const name of names.slice(1)){
        await p.click('#following')
        await p.waitForFunction(n=>document.querySelector('#panel-title').textContent.includes(n),name)
      }
      await p.click('#previous')
      await p.click('#exit-view')
      await p.waitForSelector('[data-review-panel=Fig9a] [data-candidate]:focus')
      assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
      await p.close()
    }
    assert.deepEqual(fs.readFileSync(file),before)
    study(root,'accept',{proposal_id})
    const p=await page()
    await p.goto(url)
    await p.waitForSelector('.tile')
    assert.deepEqual(await p.locator('.tile').evaluateAll(rows=>rows.map(r=>r.dataset.panel)),names)
    const grid=[{id:'Custom',title:'Chosen sequence',panels:names.slice().reverse()}]
    const arranged=study(root,'propose',{kind:'grid',grid})
    study(root,'accept',{proposal_id:arranged.proposal_id})
    await p.reload()
    await p.waitForSelector('.tile')
    assert.deepEqual(await p.locator('.tile').evaluateAll(rows=>rows.map(r=>r.dataset.panel)),grid[0].panels)
    await p.close()
    console.log('PASS: natural panel numbers, review search, keyboard and click focus, paging, immutable proposal, gallery and custom order')
  }finally{await stop()}
}

async function saveRevisions(){
  const root=path.join(tmp,'Save and copy'),p=await page()
  setup(root,'Save and copy','Y')
  study(root,'context',{selected_panel:'Fig1a',lock:'Fig1a',note:'Leave alone'})
  const fig={name:'Fig1b',panel_size:'60x55',rule_id:'ordinary_xy',source:'prepared/in.csv',x:0,y:1}
  const {proposal_id}=study(root,'propose',{kind:'create',figures:[fig],title:'New B'})
  await start(root)
  try{
    await p.context().grantPermissions(['clipboard-read','clipboard-write'],{origin:url})
    await p.goto(url+'/?proposal='+proposal_id)
    await p.click('#guide-done')
    const queue=async()=> (await call('study_brief',{scope:'revision_queue'})).structuredContent.revision_queue
    const copied=()=>p.evaluate(()=>navigator.clipboard.readText())
    const reset=()=>p.evaluate(()=>navigator.clipboard.writeText('unchanged'))
    const fail=()=>p.route('**/api/context',r=>r.fulfill({status:409,json:{message:'Save failed',reason_code:'project_conflict'}}),{times:1})
    const failed=async()=>{
      await p.locator('#toast').filter({hasText:'Save failed'}).waitFor()
      await p.waitForSelector('#save-revisions:enabled')
      assert.equal(await copied(),'unchanged')
      const i=errors.findIndex(msg=>msg.includes('409 (Conflict)'))
      if(i>=0)errors.splice(i,1)
    }
    await reset()
    await p.click('[data-candidate]')
    await p.waitForSelector('#photo svg')
    await p.click('#save-revisions')
    await p.locator('#revision-result').filter({hasText:'跳过锁定分图 (1) · Fig1a'}).waitFor()
    assert.equal(await copied(),'unchanged')
    const rect=await p.locator('#photo svg').boundingBox()
    const x=Math.round(rect.x+rect.width/2),y=Math.round(rect.y+rect.height/2)
    for(const distance of [4,5]){
      await p.click('#point')
      await p.mouse.move(x,y)
      await p.mouse.down()
      await p.mouse.move(x+distance,y)
      await p.mouse.up()
      await p.waitForSelector('#pin-form')
      assert.equal(await p.locator('.marker.pending.box-pin').count(),Number(distance>=5))
      await p.click('#cancel-pin')
    }
    await p.click('#exit-view')
    for(const [opened,retry] of [[false,false],[true,false],[false,true],[true,true]]){
      const actions=[]
      const click=async selector=>{actions.push(selector);await p.click(selector)}
      await reset()
      if(opened)await p.click('[data-candidate]')
      else await click('[data-candidate]')
      await p.waitForSelector('#photo svg')
      await click('#point')
      const r=await p.locator('#photo svg').boundingBox()
      actions.push('mark')
      await p.mouse.click(r.x+r.width*.45,r.y+r.height*.47)
      const text='change '+opened+' '+retry
      await p.keyboard.type(text)
      if(retry){
        const before=await queue()
        await fail()
        await click('#save-revisions')
        await failed()
        assert.equal(await p.inputValue('#pin-text'),text)
        assert.deepEqual(await queue(),before)
      }
      await click('#save-revisions')
      const result=p.locator('#revision-result').filter({hasText:'已复制'})
      await result.waitFor()
      assert((await copied()).includes('proposal_id'))
      const [locked,row]=await queue()
      assert(locked.locked&&row.proposal_id===proposal_id)
      assert.equal(row.pins.at(-1).text,text)
      assert.equal(row.pins.filter(pin=>pin.text===text).length,1)
      const summary=await result.innerText()
      for(const word of ['涉及分图 (1)','Fig1b','待审','New B',proposal_id.slice(0,8),'跳过锁定分图 (1)','Fig1a','待改意见 ('+row.pins.length+')'])assert(summary.includes(word),summary)
      assert.equal(actions.length,4-Number(opened)+Number(retry))
      console.log('Pin save + copy',opened?'viewer':'card',retry?'retry':'first',actions.length,'controls + 1 text entry',actions)
      await p.click('#exit-view')
    }
    await p.setViewportSize({width:420,height:840})
    await p.click('[data-candidate]')
    await p.fill('#note','Whole panel')
    await reset()
    await fail()
    await p.click('#save-revisions')
    await failed()
    assert(!(await queue())[1].panel_notes)
    assert.equal(await p.inputValue('#note'),'Whole panel')
    // A transport success carrying the old context is not a saved edit.
    const old=study(root,'brief').context
    await p.route('**/api/context',r=>r.fulfill({json:{ok:true,context:old}}),{times:1})
    await p.click('#save-revisions')
    await p.locator('#toast').filter({hasText:'请先重试保存批注'}).waitFor()
    assert.equal(await copied(),'unchanged')
    assert.equal(await p.inputValue('#note'),'Whole panel')
    await p.click('#save-revisions')
    await p.locator('#revision-result').filter({hasText:'已复制'}).waitFor()
    assert.equal((await queue())[1].panel_notes,'Whole panel')
    assert(await p.locator('#dock').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    assert.deepEqual(study(root,'brief').pending_proposals.map(p=>p.proposal_id),[proposal_id])
    console.log('PASS: save before copy, failed note and pin recovery, locked panel skipped, pending candidate retained')
  }finally{await p.close();await stop()}
}

async function candidateReview(){
  const root=path.join(tmp,'First study & β'),p=await page()
  study(root,'init',{title:'Pending'})
  fs.writeFileSync(root+'/prepared/in.csv',sample)
  const fig=name=>({name,panel_size:'60x55',rule_id:'composite_plot',source:'prepared/in.csv',x:'X',y:'Y',layers:[{type:'line'}]})
  fs.writeFileSync(root+'/prepared/means.csv','Sample,Mean (MPa),SD (MPa),n\nA,4,1,3\nB,7,2,3\n')
  fs.writeFileSync(root+'/prepared/raw.csv','Sample,ID,Value (MPa)\nA,A1,3\nA,A2,4\nA,A3,5\nB,B1,5\nB,B2,7\nB,B3,9\n')
  const stats={name:'A',panel_size:'60x55',bindings:{s:{quantity:'Strength',unit:'MPa',order:['A','B'],
    summary:{source:'prepared/means.csv',sample_id:0,mean:1,sd:2,n:3},
    replicates:{source:'prepared/raw.csv',sample_id:0,specimen_id:1,value:2}}},
    views:[{id:'main',rule_id:'categorical',bindings:['s']}]}
  const curve={name:'B',panel_size:'60x55',rule_id:'ordinary_xy',source:'prepared/in.csv',x:0,y:1,label:'A',sample_id:'A'}
  const draft=study(root,'propose',{kind:'create',title:'First',figures:[stats,curve,fig('C'),fig('Fig1a')]})
  const id=draft.proposal_id
  const other=study(root,'propose',{kind:'create',title:'Other',figures:[fig('Other')]})
  await start(root)
  try{
    await p.context().grantPermissions(['clipboard-read','clipboard-write'],{origin:url})
    const target=p.locator('[data-review-panel=Fig1a]')
    const link=new URLSearchParams({paper:root,proposal:id,panel:'Fig1a'})
    await p.goto(url+'/?'+link)
    await p.waitForSelector('main > *')
    assert.equal(await p.getAttribute('[data-tab=reviews]','aria-pressed'),'true')
    await target.waitFor()
    assert.equal(await p.inputValue('#choose'),id)
    assert.deepEqual([...new URL(p.url()).searchParams],[...link])
    assert.equal(await p.locator('[data-mode],[data-split],.proof .empty').count(),0)
    assert.equal(await target.locator('figure').count(),1)
    assert.doesNotMatch(await target.innerText(),/当前版|无此分图/)
    await p.waitForFunction(()=>scrollY>0&&document.querySelector('[data-review-panel=Fig1a] img').getBoundingClientRect().bottom<=innerHeight)
    assert(await target.evaluate(el=>el.contains(document.activeElement)))
    for(const query of ['','?proposal='+id,'?panel=Fig1a','?'+link]){
      await p.goto(url+'/'+query)
      await p.waitForSelector('#choose')
      assert.equal(await p.inputValue('#choose'),query?id:other.proposal_id)
    }
    await p.setViewportSize({width:420,height:840})
    await p.goto(url+'/?'+link)
    await p.waitForSelector('[data-review-panel=Fig1a] [data-candidate]:focus')
    assert(await target.locator('img').evaluate(img=>{
      const r=img.getBoundingClientRect()
      return r.left>=0&&r.right<=innerWidth&&r.top>=document.querySelector('header').getBoundingClientRect().bottom&&r.bottom<=innerHeight
    }))
    await p.setViewportSize({width:1280,height:860})
    await p.goto(url+'/?proposal='+other.proposal_id)
    await p.waitForSelector('[data-review-panel=Other]')
    await p.click('[data-action=reject]')
    await target.waitFor()
    assert.equal(new URL(p.url()).searchParams.get('proposal'),id)
    await p.goto(url+'/?'+link)
    await target.waitFor()
    study(root,'context',{proposal_id:id,selected_panel:'Fig1a',note:'Check the first panel'})
    await p.waitForSelector('#revision-queue:visible')
    assert(await target.evaluate(el=>el.hasAttribute('data-located')))
    await target.locator('img').click()
    await p.waitForSelector('#photo svg g[data-view-id]')
    assert(await p.isHidden('#finalize')&&await p.isHidden('#open-pdf')&&await p.isHidden('#get-svg'))
    await probeAndMeasure(p,p)
    const width=async()=>(await p.locator('#photo svg').boundingBox()).width
    const w=await width()
    await p.fill('#zoom','240')
    assert(Math.abs((await width())/w-2.4)<.01)
    await p.click('#print-size')
    assert(Math.abs((await width())-60*96/25.4)<1)
    await p.click('#print-size')
    await drawRegion(p,p)
    await p.click('#point')
    const r=await p.locator('#photo svg').boundingBox()
    await p.mouse.click(r.x+r.width*.75,r.y+r.height*.65)
    await p.fill('#pin-text','Widen candidate')
    await p.press('#pin-text','Enter')
    await p.waitForSelector('#markers .marker:nth-child(2):not(.pending)')
    await p.click('#exit-view')
    await p.click('#revision-queue')
    await p.click('#copy-revisions')
    await p.waitForFunction(async()=> (await navigator.clipboard.readText()).includes('proposal_id'))
    const text=await p.evaluate(()=>navigator.clipboard.readText())
    for(const word of ['revision_queue','resolve_pins','data_box','adjust',root])assert(text.includes(word),text)
    await p.click('#revision-queue')
    await p.click('#queue-list [data-pin]')
    await p.waitForSelector('#markers .marker.box-pin.active')
    await p.click('#exit-view')
    const queue=async()=> (await call('study_brief',{scope:'revision_queue'})).structuredContent.revision_queue
    const [row]=await queue()
    assert.equal(row.proposal_id,id)
    assert.equal(row.panel,'Fig1a')
    const [box,point]=row.pins
    assert(box.kind==='box'&&box.target==='view:main'&&box.data_box.x[0]<box.data_box.x[1])
    assert(box.view_relative_box.box.length===4&&box.box_mm.length===4&&box.targets_in_box.length)
    assert(point.target&&point.data_at.view_id==='main'&&point.at_mm.length===2)
    const change={kind:'adjust',proposal_id:id,panel:'Fig1a',patch:{'panel.size':'90x55'},resolve_pins:[box.id,point.id]}
    const plan=await call('study_preflight',{...change,measure:true})
    assert.equal(plan.structuredContent.status,'ready')
    const revision=(await call('study_propose',change)).structuredContent
    assert.equal(revision.supersedes,id)
    assert.equal(revision.status,'pending')
    assert.deepEqual(await queue(),[])
    assert(!fs.existsSync(root+'/Paper.sciplot'))
    assert.equal(fs.readdirSync(root+'/figures').length,0)
    await p.waitForFunction(id=>new URL(location.href).searchParams.get('proposal')===id,revision.proposal_id)
    assert.equal(new URL(p.url()).searchParams.get('panel'),'Fig1a')
    await target.locator('img').click()
    await p.waitForSelector('#photo svg')
    assert(Math.abs((await width())/(await p.locator('#photo svg').boundingBox()).height-90/55)<.01)
    await p.click('#exit-view')
    let key=revision.proposal_id
    const revise=async req=>{
      const edit={...req,proposal_id:key}
      const pre=(await call('study_preflight',{...edit,measure:true})).structuredContent
      assert.equal(pre.status,'ready',JSON.stringify(pre.issues))
      const updated=(await call('study_propose',edit)).structuredContent
      assert.equal(updated.supersedes,key)
      assert.equal(updated.status,'pending')
      key=updated.proposal_id
      await p.waitForFunction(id=>new URL(location.href).searchParams.get('proposal')===id,key)
      assert(!fs.existsSync(root+'/Paper.sciplot'))
      assert.deepEqual(fs.readdirSync(root+'/figures'),[])
      assert(study(root,'brief').grid.every(g=>!g.plate?.length))
    }
    const openPanel=async name=>{
      await p.locator('[data-review-panel="'+name+'"] img').click()
      await p.waitForSelector('#photo svg g[data-view-id]')
    }
    for(const name of ['B','C']){
      await openPanel(name)
      await p.click('#point')
      const rect=await p.locator('#photo svg').boundingBox()
      await p.mouse.click(rect.x+rect.width*.65,rect.y+rect.height*.55)
      await p.fill('#pin-text','Keep track of '+name)
      await p.press('#pin-text','Enter')
      await p.waitForSelector('#markers .marker:not(.pending)')
      await p.click('#exit-view')
    }
    const keep=(await queue()).find(r=>r.panel==='B').pins[0].id
    stats.bindings.s.quantity='Tensile strength'
    stats.bindings.s.boxes={
      A:{mean:4,whisker_low:3,q1:3.5,median:4,q3:4.5,whisker_high:5},
      B:{mean:7,whisker_low:5,q1:6,median:7,q3:8,whisker_high:9}}
    stats.views[0].projection={bar:false,errorbar:false,box:true}
    await revise({kind:'replace',figures:[stats]})
    await openPanel('A')
    assert((await p.locator('#photo svg').textContent()).includes('Tensile strength'))
    await p.click('#exit-view')
    fs.writeFileSync(root+'/prepared/updated.csv','X,Y,Z\n1,1,3\n2,12,9\n3,15,5\n')
    await revise({kind:'revise',panel:'B',prepared:{source:'prepared/updated.csv',x:0,y:1,sample_id:'A',label:'A'},resolve_pins:[]})
    await openPanel('B')
    assert(Number((await p.locator('#photo svg g[data-view-id]').first().getAttribute('data-y-domain')).split(',')[1])>=15)
    await p.click('#exit-view')
    await revise({kind:'rename',renames:{B:'Renamed'}})
    assert.equal(new URL(p.url()).searchParams.get('panel'),'Renamed')
    await revise({kind:'remove',panels:['C']})
    assert.equal(await p.locator('[data-review-panel=C]').count(),0)
    await revise({kind:'batch',steps:[{kind:'rename',renames:{Renamed:'Curve'}},{kind:'adjust',panel:'Curve',patch:{'panel.size':'90x55'}}],resolve_pins:[]})
    const pending=await queue()
    assert.deepEqual(pending.map(r=>[r.proposal_id,r.panel,r.pins[0].id]),[[key,'Curve',keep]])
    await p.click('#revision-queue')
    await p.click('#queue-list [data-pin]')
    await p.waitForSelector('#markers .marker.active')
    await p.click('#exit-view')
    console.log('PASS: pending bar to box, corrected quantity, new table, rename, removal, batch and surviving Pin via MCP')
    assert(await p.isDisabled('[data-action=accept]'))
    for(const name of ['A','Curve','Fig1a'])await p.locator('[data-accept-panel='+name+']').check()
    await p.click('[data-action=accept]')
    await p.waitForSelector('[data-panel=Fig1a]')
    assert(study(root,'brief').grid.every(g=>!g.plate?.length))
    await p.goto(url+'/?panel=Fig1a')
    await p.waitForSelector('[data-panel=Fig1a]:focus')
    const equal=study(root,'propose',{kind:'adjust',panel:'Fig1a',patch:{'axis:main:y.limits':[0,6]}})
    await p.goto(url+'/?proposal='+equal.proposal_id+'&panel=Fig1a')
    const wipe=target.locator('.wipe')
    await wipe.waitFor()
    const split=wipe.locator('input')
    const area=await wipe.boundingBox()
    const x=f=>area.x+area.width*f,y=area.y+area.height*.55
    await p.mouse.move(x(.5),y)
    await p.mouse.down()
    await p.mouse.move(x(.32),y,{steps:8})
    await p.mouse.up()
    const value=await split.inputValue()
    assert(Number(value)<40&&await p.isHidden('#viewer'))
    await p.mouse.click(x(.65),y)
    const svg=p.locator('#photo svg g[data-view-id]').first()
    await svg.waitFor()
    assert.deepEqual(await svg.evaluate(g=>g.dataset.yDomain.split(',').slice(0,2).map(Number)),[0,6])
    await p.click('#exit-view')
    assert.equal(await split.inputValue(),value)
    await p.click('[data-mode=both]')
    await target.locator('[data-candidate]').press('Enter')
    await svg.waitFor()
    await p.click('#exit-view')
    console.log('PASS: cold manual deep links, one candidate, probe and scale, Pin and Box-Pin, MCP revision, explicit acceptance')
  }finally{await p.close();await stop()}
}

async function firstStyle(){
  const root=path.join(tmp,'New paper'),home=env.HOME
  env.HOME=path.join(tmp,'First style')
  fs.mkdirSync(env.HOME)
  const file=path.join(env.HOME,'.sciplot/preferences.json')
  const defaults=()=>JSON.parse(fs.readFileSync(file)).defaults
  const p=await page()
  await p.setViewportSize({width:1480,height:1000})
  study(root,'init')
  await start(root)
  try{
    await p.goto(url)
    await p.click('#guide-done')
    await p.waitForSelector('#style-intro')
    await p.click('#style-intro [data-style-setup]')
    const picker=p.locator('#style-picker')
    const images=await picker.locator('img').evaluateAll(async list=>{
      await Promise.all(list.map(el=>el.decode()))
      return list.map(img=>[img.naturalWidth,img.naturalHeight,img.src])
    })
    assert.equal(images.length,9)
    assert.deepEqual(await picker.locator('[name=palette]').evaluateAll(nodes=>nodes.map(n=>n.value).sort()),
      ['acs_vivid','lancet_clinical','nature_npg','paired_10','refined_bright_8','science_aaas'])
    assert.equal(new Set(images.map(row=>row[2])).size,8)
    assert(images.every(([w,h])=>w===600&&h===550))
    const scale=picker.locator('[data-print-pair]')
    await scale.click()
    const box=await picker.locator('img').first().boundingBox()
    assert(Math.abs(box.width-60*96/25.4)<1&&Math.abs(box.height-55*96/25.4)<1)
    await scale.click()
    await picker.locator('[value=nature_npg]').check()
    await picker.locator('[value=enclosed]').check()
    assert(!fs.existsSync(file))
    await picker.locator('[data-save]').click()
    await picker.waitFor({state:'hidden'})
    assert.deepEqual(defaults(),{palette:'nature_npg',theme:'enclosed'})
    assert(!fs.existsSync(root+'/Paper.sciplot'))
    await p.reload()
    await p.waitForSelector('main .empty')
    assert(await p.isHidden('#style-intro'))
    await p.click('#more')
    assert.equal(await p.locator('#style-preset').count(),0)
    await p.click('#options [data-style-setup]')
    assert(await picker.locator('[value=nature_npg]').isChecked())
    await picker.locator('[value=minimal]').check()
    await picker.locator('[data-save]').click()
    await picker.waitFor({state:'hidden'})
    assert.deepEqual(defaults(),{palette:'nature_npg',theme:'minimal'})
    await p.click('#more')
    await p.click('[data-level=personal][data-preference=reset]')
    await p.click('#change-preview [value=apply]')
    await p.click('#style-intro [data-recommended]')
    await p.waitForSelector('#style-intro',{state:'hidden'})
    assert.deepEqual(defaults(),{palette:'refined_bright_8',theme:'default'})
    fs.writeFileSync(root+'/prepared/in.csv',sample)
    const fig={name:'Fig1a',rule_id:'ordinary_xy',source:'prepared/in.csv',x:0,y:1,sample_id:'A'}
    const pending=()=>study(root,'propose',{kind:'create',title:'Trial',figures:[fig]})
    const first=pending(),old=pending()
    await p.selectOption('#choose',first.proposal_id)
    const response=p.waitForResponse(r=>r.url().endsWith('/context')&&r.ok()&&r.request().postDataJSON().selected_panel==='Fig1a')
    await p.click('[data-candidate]')
    await response
    const focus=study(root,'brief').context
    assert.equal(focus.selected_proposal,first.proposal_id)
    assert.equal(focus.selected_panel,'Fig1a')
    await p.keyboard.press('Escape')
    await p.click('[data-action=accept]')
    await p.waitForSelector('.tile')
    study(root,'context',{selected_panel:'Fig1a',note:'Check units'})
    const current=study(root,'propose',{kind:'adjust',base_generation:study(root,'brief').generation,panel:'Fig1a',patch:{'panel.size':'90x55'}})
    await p.waitForSelector('#revision-queue')
    await p.waitForFunction(()=>document.querySelector('#count').textContent==='1')
    for(const lang of ['en','zh']){
      await p.click('#more')
      await p.selectOption('#language',lang)
      const review=p.locator('header [data-tab=reviews]'), palette=p.locator('#palette-toggle')
      const a=await review.boundingBox(), b=await palette.boundingBox()
      assert(a.x+a.width<=b.x)
      await palette.click({timeout:3000})
      await p.waitForSelector('#palette-drawer:popover-open')
      await p.keyboard.press('Escape')
      await review.click({timeout:3000})
      assert.equal(await p.inputValue('#choose'),current.proposal_id)
      assert.match(await p.locator('#choose option[value="'+old.proposal_id+'"]').textContent(),/Outdated|已过期/)
      await p.click('[data-tab=figures]')
    }
    await p.click('[data-tab=reviews]')
    await p.selectOption('#choose',old.proposal_id)
    assert(await p.locator('[data-action=accept]').isDisabled())
    console.log('PASS: first style, native samples, empty paper, saved settings, recommendations, pending focus, outdated reviews and English/Chinese toolbar')
  }finally{
    env.HOME=home
    await p.close()
    await stop()
  }
}

async function panelAcceptance(){
  const root=path.join(tmp,'Selection'), p=await page()
  study(root,'init',{title:'Review selected versions'})
  const make=name=>{
    const source='prepared/'+name+'.csv'
    fs.writeFileSync(path.join(root,source),sample)
    return {name,source,x:0,y:1,rule_id:'ordinary_xy',panel_size:'90x55'}
  }
  const group=study(root,'propose',{kind:'create',figures:['A','B','C'].map(make)})
  const other=study(root,'propose',{kind:'create',figures:[make('D')]})
  await start(root)
  try {
    const route='/api/proposal/'+group.proposal_id+'/accept'
    await p.goto(url+'/?proposal='+group.proposal_id)
    const boxes=p.locator('[data-accept-panel]'), submit=p.locator('[data-action=accept]')
    const state=()=>p.evaluate(async()=>await (await fetch('/api/state')).json())
    await boxes.nth(2).waitFor()
    assert.equal(await boxes.count(),3)
    assert(await submit.isDisabled())
    assert.equal(await p.locator('[data-accept-panel]:checked').count(),0)
    const first=await state()
    const token=first.reviews.find(r=>r.proposal_id===group.proposal_id).review_token
    const post=async data=>(await p.request.post(url+route,{
      headers:{Origin:url},data:{study_epoch:first.study_epoch,review_token:token,...data}
    })).status()
    for(const panels of [null,'A',[],['unknown'],['A','A']]){
      assert.equal(await post({panels}),400)
    }
    assert.equal(await post({selection:['A']}),400)
    assert.equal(study(root,'brief').figure_count,0)
    study(root,'accept',{proposal_id:other.proposal_id})
    assert.equal(await post({panels:['A']}),409)
    assert.equal(study(root,'brief').figure_count,1)
    // A changed sidecar blocks only C. The replacement page must select explicitly.
    fs.writeFileSync(root+'/prepared/C.derivation.json','{}')
    await p.reload()
    await p.locator('[data-accept-panel=C]:disabled').waitFor()
    assert(await submit.isDisabled())
    await p.locator('[data-accept-panel=A]').check()
    assert.match(await submit.innerText(),/1\/3/)
    const receipt=p.waitForResponse(r=>r.url().endsWith(route))
    await submit.click()
    const response=await receipt
    assert.deepEqual(response.request().postDataJSON().panels,['A'])
    assert.notEqual(response.request().postDataJSON().review_token,token)
    const accepted=await response.json()
    assert.deepEqual(accepted.accepted_panels,['A'])
    assert.deepEqual(accepted.remaining_panels,['B','C'])
    await p.locator('[data-action=accept][data-proposal="'+accepted.remaining_proposal_id+'"]').waitFor()
    assert(await submit.isDisabled())
    assert.equal(await boxes.count(),2)
    assert.equal(study(root,'brief').figure_count,2)
    fs.unlinkSync(root+'/prepared/C.derivation.json')
    await p.reload()
    await p.locator('[data-accept-panel=C]:enabled').waitFor()
    for(const b of await boxes.all())await b.check()
    const done=p.waitForResponse(r=>r.url().endsWith('/'+accepted.remaining_proposal_id+'/accept'))
    await submit.click()
    const result=await done
    assert.deepEqual(result.request().postDataJSON().panels,['B','C'])
    assert.equal(result.status(),200)
    assert.equal(study(root,'brief').figure_count,4)
    const shared=study(root,'propose',{kind:'create',figures:['E','F','G'].map(make),
      paper:{scale_groups:{axis:{targets:['E','F'].map(panel=>({panel,view:'main',axis:'y'})),limits:'auto'}}}})
    await p.goto(url+'/?proposal='+shared.proposal_id)
    await p.locator('[data-accept-panel=E]').check()
    assert(await submit.isDisabled())
    await p.locator('[data-accept-panel=F]').check()
    assert(await submit.isEnabled())
    assert.equal(await p.locator('[data-accept-panel=G]').isChecked(),false)
    console.log('PASS: explicit panel versions, malformed choices, stale tab, sidecar, remainder and full selection')
  }finally{await p.close();await stop()}
}

async function check(){
  setup(A,'Alpha','Y')
  setup(B,'Beta','Z')
  study(B,'context',{selected_panel:'Fig1a',note:'original B'})
  browser=await chromium.launch({headless:true,env,executablePath:process.env.CHROMIUM_PATH})
  await panelNavigation()
  await candidateReview()
  await saveRevisions()
  await quickGuide()
  await legendReview()
  await localPalette()
  await humanPreview()
  await daemonFocus()
  await boxReview()
  await segmentReview()
  await rebuttalKit()
  await milestoneReview()
  await liveLinks()
  await panelAcceptance()
  await linkedScaleReview()
  await revisionQueue()
  await derivationReview()
  await panelLifecycle()
  await printAdvice()
  await managedMedia()
  await filteredGallery()
  await transitionEdges()
  await operationOrder()
  await originalPdfZoom()
  await concurrentEditors()
  await physicalScale()
  await start(A)
  await reconnect()
  await embedded()
  await restoreSubmission()
  await stop()
  await start(A)
  const wb=await page()
  await wb.goto(url)
  await wb.click('[data-tab=reviews]')
  await checkSides(wb)
  await wb.close()
  await stop()
  await preferenceReview()
  await firstStyle()
  assert.deepEqual(errors,[])
  console.log('PASS: preference review, reset, undo, recipe discovery, read-only PDF zoom and pan, sliding choices, single-image transitions, deep scroll and pixel handoff, real reversals, interrupted and reduced motion, responsive gallery, notes, pin links, filters, focus, embedded paging, dynamic lenses, reduced transparency, restart, note ownership, delayed plate undo, mixed rollback, vector paging, proportional comparisons, export recovery')
}
check().catch(e=>{console.error(e,errors);process.exitCode=1}).finally(async()=>{
  await browser?.close()
  await stop()
  fs.rmSync(tmp,{recursive:true})
})
