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
const env={...process.env,HOME:tmp,TMPDIR:tmp}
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
async function rpc(method,params){
  const res=await fetch(url+'/mcp',{method:'POST',headers:{'Content-Type':'application/json',Accept:'application/json, text/event-stream'},
    body:JSON.stringify({jsonrpc:'2.0',id:++serial,method,params})})
  const {result,error}=await res.json()
  assert(!error&&!result.isError,JSON.stringify(error||result?.structuredContent?.message))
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
async function embedded(){
  const p=await page()
  let hold
  const writes=[]
  await p.exposeFunction('relay',async({method,params})=>{
    if(method==='ui/initialize')return {hostContext:{locale:'zh-CN'}}
    const r=await rpc(method,params)
    const a=params.arguments
    if(a.action==='context')writes.push(a)
    if(a.action==='plate'&&hold){hold.arrived();await hold.wait}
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
  await open(A,'Alpha')
  await app.locator('.tile').click()
  await app.locator('#note').fill('private A')
  await open(B,'Beta')
  await app.locator('.tile').click()
  assert.equal(await app.locator('#note').inputValue(),'original B')
  await app.locator('#exit-view').click()
  assert(writes.some(w=>w.paper===A&&w.note==='private A'))
  assert.equal(study(A,'brief').context.panel_notes.Fig1a,'private A')
  assert.equal(study(B,'brief').context.panel_notes.Fig1a,'original B')
  for(const [root,note] of [[A,'private asset'],[B,'shared']]){
    const data=(await call('open_workbench',{paper:root})).structuredContent
    await call('app',{paper:root,action:'plate',group:'Fig1',base_generation:data.generation,
      base_grid_hash:data.grid_hash,cells:[{kind:'placeholder',row:0,col:0,note}]})
  }
  await open(A,'Alpha')
  await app.locator('#compose').click()
  await app.locator('#asset').fill('shared')
  hold={}
  const arrived=new Promise(done=>hold.arrived=done)
  hold.wait=new Promise(done=>hold.release=done)
  await app.locator('[data-op=placeholder]').click()
  await Promise.race([arrived,delay(5000,null,{ref:false}).then(()=>{throw Error('No plate save')})])
  await open(B,'Beta')
  await app.locator('#compose').click()
  await app.locator('#asset').waitFor()
  hold.release()
  await app.locator('#sheets').click()
  await app.locator('#compose').click()
  assert.equal(await app.locator('[data-op=undo]').count(),0)
  assert.equal(await app.locator('#asset').inputValue(),'shared')
  reviewedChange(A)
  await open(A,'Alpha')
  await app.locator('#review').click()
  await app.locator('.footer').waitFor()
  await checkSides(app)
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
  if(process.env.ART)await p.screenshot({path:path.join(process.env.ART,'dense-app.png'),animations:'disabled'})
  await p.close()
}
async function physicalScale(){
  const root=path.join(tmp,'Scale')
  setup(root,'Scale','Y')
  const changes=['60x110','120x55'].map(size=>[size,
    study(root,'propose',{kind:'adjust',title:'调整图幅 · '+size.replace('x',' × ')+' mm',edits:{Fig1a:{'panel.size':size}}}).proposal_id])
  await start(root)
  const p=await page()
  await p.goto(url)
  await p.click('[data-tab=reviews]')
  for(const [size,id] of changes){
    await p.selectOption('#choose',id)
    const pair=p.locator('.proof .both img')
    await pair.nth(1).waitFor()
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
  await p.close()
}
async function check(){
  setup(A,'Alpha','Y')
  setup(B,'Beta','Z')
  study(B,'context',{selected_panel:'Fig1a',note:'original B'})
  browser=await chromium.launch({headless:true,env,executablePath:process.env.CHROMIUM_PATH})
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
  assert.deepEqual(errors,[])
  console.log('PASS: restart, note ownership, delayed plate undo, mixed rollback, vector paging, proportional comparisons, export recovery')
}
check().catch(e=>{console.error(e,errors);process.exitCode=1}).finally(async()=>{
  await browser?.close()
  await stop()
  fs.rmSync(tmp,{recursive:true})
})
