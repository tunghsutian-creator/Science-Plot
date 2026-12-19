// Run with node --test checks/study_switch.test.cjs. No browser or live project needed.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const {readFileSync}=require('node:fs');
const {setImmediate:tick}=require('node:timers/promises');
const source=readFileSync(process.env.SCIPLOT_DISCUSSION_JS ||
  __dirname+'/../src/sciplot_core/study/ui/discussion.js','utf8');

function ticket(style,hex){
  const digest=hex.repeat(64);
  return {style,digest,asset:'@redraw/'+digest+'.png'};
}
const points=ticket('points','a'),sd=ticket('mean-sd','b');
function element(id){
  return {
    id,children:[],dataset:{},attributes:{},value:'',hidden:false,disabled:false,
    classList:{toggle(){}},focus(){},
    replaceChildren(...nodes){this.children=nodes},
    querySelector(){return this.children[0]},
    setAttribute(key,value){this.attributes[key]=String(value)},
    getAttribute(key){return this.attributes[key]??null},
    click(){if(!this.disabled && !this.hidden)return this.onclick({currentTarget:this})}
  };
}

function fixture(connected=true){
  let liveChange;
  const elements=new Map(),images=[],writes=[];
  function el(id){
    if(!elements.has(id))elements.set(id,element(id));
    return elements.get(id);
  }
  function node(parent,tag,textContent,className){
    const child=Object.assign(element(),{tag,textContent,className});
    parent.children.push(child);
    return child;
  }
  node(el('talkHistory'),'div');
  el('canvasLive').dataset.state='ok';
  const panels=['b','c'].map(label=>({label,text:label}));
  const draft={tiles:panels.map(({label},i)=>({label,asset:'paper.pdf',crop:[i/2,0,.5,1]}))};
  const state={open:true,generation:'g',item:{number:'5',canvas:draft,panels},draft,saved:draft};
  let selected=[],revision=0;
  const ui=vm.runInNewContext(source+'\ncanvasDiscussion',{
    el,node,local:true,busy:false,codexSelection:deps=>deps,
    liveEqual:(a,b)=>JSON.stringify(a)===JSON.stringify(b),
    canvasMarquee:()=>({active(){},dragging:()=>false,get:()=>selected,
      set:labels=>{selected=labels},clear:()=>{selected=[]}}),
    MutationObserver:class{constructor(fn){liveChange=fn}observe(){}}
  });
  // Control primary and alternate decodes independently, including late replies.
  function readImage(asset){
    const bitmap={asset,closes:0,close(){this.closes++}};
    const {promise,resolve,reject}=Promise.withResolvers();
    images.push({asset,bitmap,done:()=>resolve(bitmap),fail:()=>reject(Error('decode'))});
    return promise;
  }
  const chat=ui(el('board'),[],()=>state,
    async (change,route)=>writes.push({route,...change}),()=>{},()=>{},readImage);
  const {site}=chat;
  chat.open();if(connected)site.enable();site.start();
  el('talkChoices').children[1].click();
  function propose(first=sd,alternate=points,extra={}){
    site.authorize({scope:'request-'+(++revision),generation:'g',number:'5',labels:['c']});
    site.working(true);
    const pending=site.redraw({number:'5',label:'c',generation:'g',...first,alternate,
      source:'登记绘图表',heading:'Strength (MPa)',groups:[{name:'E4',n:5}],
      canAccept:true,warning:'',...extra});
    return pending.finally(()=>site.working(false));
  }
  async function open(first=sd,alternate=points,extra){
    const pending=propose(first,alternate,extra);
    const image=images.at(-1);
    assert.equal(image.asset,first.asset);
    image.done();
    assert.equal(await pending,true);
    await tick();
  }
  const layout=()=>chat.display(draft);
  function paint(){
    const view=layout();
    assert.equal(view.tiles[0],draft.tiles[0]);
    const asset=view.tiles[1].asset;
    const bitmap=chat.picture(asset);
    if(asset!=='paper.pdf'){
      assert.equal(bitmap.asset,asset);
      assert.equal(bitmap.closes,0);
      assert.deepEqual([...view.tiles[1].crop],[0,0,1,1]);
    }
    chat.painted(view);
    return asset;
  }
  return {el,state,chat,images,writes,open,paint,layout,propose,liveChange,accept:el('talkAccept')};
}

for(const [first,other,key] of [[sd,points,'talkPoints'],[points,sd,'talkAfter']]){
  test('only the painted '+other.style+' ticket may be accepted after switching',async()=>{
    const {open,el,images,paint,layout,chat,accept,writes}=fixture();
    await open(first,other);
    assert.ok(accept.disabled);
    const previous=layout();
    assert.equal(paint(),first.asset);
    assert.ok(!accept.disabled);
    assert.deepEqual(images.map(i=>i.asset),[first.asset,other.asset]);
    images[1].done();await tick();
    assert.equal(paint(),first.asset);
    el(key).click();
    assert.equal(layout().tiles[1].asset,other.asset);
    assert.ok(accept.disabled);
    chat.painted(previous);
    await accept.click();
    assert.deepEqual(writes,[]);
    assert.equal(paint(),other.asset);
    assert.equal(el(key).getAttribute('aria-pressed'),'true');
    await accept.click();
    assert.deepEqual(writes,[{route:'redraw',action:'accept',label:'c',style:other.style,digest:other.digest}]);
    chat.close();
    assert.deepEqual(images.map(i=>i.bitmap.closes),[1,1]);
  });
}

const curve=ticket('curve','d'),marked=ticket('curve-points','e'),scatter=ticket('scatter','f');
const xy={kind:'curve',xheading:'Frequency (rad/s)',heading:'Modulus (Pa)',xlog:true,ylog:false,
  source:'分图绘图表',groups:[{name:'A',n:12001},{name:'B',n:20}]};
const strings=element=>[element.textContent,...element.children.flatMap(strings)].join(' ');

test('curve previews keep both axes and the number of coordinates across immediate switches',async()=>{
  for(const [a,b,to] of [[curve,marked,'talkAfter'],[marked,curve,'talkPoints']]){
    const {open,el,images,paint,accept,writes,chat}=fixture();
    await open(a,b,xy);
    assert.equal(el('talkPoints').textContent,'曲线');
    assert.equal(el('talkAfter').textContent,'曲线＋标记');
    assert.match(strings(el('talkThread')),/Frequency \(rad\/s\) 对数/);
    assert.match(strings(el('talkThread')),/Modulus \(Pa\) 线性/);
    assert.match(strings(el('talkThread')),/2 条曲线 · 12,021 点/);
    assert.doesNotMatch(strings(el('talkThread')),/n = |SD|实测点/);
    assert.equal(paint(),a.asset);
    el(to).click();
    assert.equal(el(to).getAttribute('aria-busy'),'true');
    assert.ok(accept.disabled);
    images[1].done();await tick();
    assert.equal(paint(),b.asset);
    assert.equal(el(to).getAttribute('aria-busy'),'false');
    assert.equal(el(to).getAttribute('aria-pressed'),'true');
    if(b===marked)assert.match(el('talkHint').textContent,/仅标部分点/);
    el('talkBefore').click();
    assert.equal(paint(),'paper.pdf');
    assert.ok(accept.disabled);
    el(to).click();assert.equal(paint(),b.asset);
    await accept.click();
    assert.equal(images.length,2);
    assert.deepEqual(writes,[{route:'redraw',action:'accept',label:'c',style:b.style,digest:b.digest}]);
    chat.close();
  }
});

test('scatter never offers connecting lines, and other families cannot share preview tickets',async()=>{
  for(const [first,bad,kind] of [[scatter,curve,'scatter'],[curve,sd,'curve'],[marked,scatter,'curve']]){
    const {open,el,images,paint,writes,accept}=fixture();
    await open(first,bad,{...xy,kind});
    assert.equal(images.length,1);
    assert.ok(el('talkPoints').hidden);
    if(first===scatter){
      assert.equal(el('talkAfter').textContent,'散点');
      assert.match(strings(el('talkThread')),/2 组散点/);
    }
    el('talkBefore').click();assert.equal(paint(),'paper.pdf');
    el('talkAfter').click();assert.equal(paint(),first.asset);
    await accept.click();
    assert.equal(writes[0].digest,first.digest);
  }
});

test('1,000 switches reuse both decoded images without changing the draft',async()=>{
  const {open,el,images,state,paint,writes,chat,accept}=fixture();
  const initial=JSON.stringify(state.draft);
  await open();
  images[1].done();await tick();
  for(let i=0;i<1000;i++){
    const [key,asset]=[['talkBefore','paper.pdf'],['talkPoints',points.asset],['talkAfter',sd.asset]][i%3];
    el(key).click();
    assert.equal(paint(),asset);
    assert.equal(el(key).getAttribute('aria-pressed'),'true');
    assert.equal(accept.disabled,key==='talkBefore');
  }
  await accept.click();
  assert.deepEqual(writes,[]);
  assert.equal(images.length,2);
  assert.equal(JSON.stringify(state.draft),initial);
  await el('talkDismiss').click();
  assert.equal(chat.temporary(),false);
  assert.deepEqual(images.map(i=>i.bitmap.closes),[1,1]);
});

test('return to the original while loading, late decode cannot change the view',async()=>{
  const {open,el,images,paint,accept,writes}=fixture();
  await open();
  paint();
  el('talkPoints').click();
  el('talkBefore').click();
  assert.equal(paint(),'paper.pdf');
  images[1].done();await tick();
  assert.equal(paint(),'paper.pdf');
  assert.ok(accept.disabled);
  await accept.click();
  assert.deepEqual(writes,[]);
});

test('a failed alternate decode preserves the visible draft and never silently saves',async()=>{
  const {open,el,images,paint,writes,accept}=fixture();
  await open();
  paint();
  el('talkPoints').click();
  assert.ok(accept.disabled);
  images[1].fail();await tick();
  assert.equal(paint(),sd.asset);
  assert.equal(images[0].bitmap.closes,0);
  assert.ok(accept.disabled);
  await accept.click();
  assert.deepEqual(writes,[]);
  el('talkAfter').click();
  paint();
  assert.ok(!accept.disabled);
});

test('a newer preview owns its pair even if the previous alternate arrives last',async()=>{
  const {open,el,images,paint,chat}=fixture();
  await open();
  const primary=ticket('points','c'),alternate=ticket('mean-sd','d');
  await open(primary,alternate);
  images[3].done();await tick();
  el('talkAfter').click();
  images[1].done();await tick();
  assert.equal(paint(),alternate.asset);
  assert.deepEqual(images.map(i=>i.bitmap.closes),[1,1,0,0]);
  chat.close();
  assert.deepEqual(images.map(i=>i.bitmap.closes),[1,1,1,1]);
});

for(const action of ['dismiss','close','generation','conflict']){
  test(action+' releases a late alternate exactly once',async()=>{
    const {open,state,el,images,chat,writes}=fixture();
    await open();
    if(action==='dismiss')await el('talkDismiss').click();
    if(action==='close')chat.close();
    if(action==='generation')state.generation='g2';
    if(action==='conflict')state.conflict=true;
    if(action==='generation'||action==='conflict')chat.receive(null);
    images[1].done();await tick();
    assert.equal(chat.temporary(),false);
    assert.equal(chat.panelAssets().length,0);
    assert.deepEqual(images.map(i=>i.bitmap.closes),[1,1]);
    assert.deepEqual(writes,[]);
  });
}

test('a changed selection invalidates a primary decode in flight',async()=>{
  const {el,propose,images,chat}=fixture();
  const pending=propose();
  el('talkChoices').children[0].click();
  images[0].done();
  assert.equal(await pending,false);
  assert.equal(images[0].bitmap.closes,1);
  assert.equal(chat.temporary(),false);
});

test('neither cached style permits acceptance offline or with incomplete groups',async()=>{
  for(const offline of [true,false]){
    const {open,el,images,paint,accept,chat,writes}=fixture();
    await open(sd,points,offline?{}:{canAccept:false,warning:'尚未核实完整分组，仅供预览。'});
    images[1].done();await tick();
    if(offline){el('canvasLive').dataset.state='wait';chat.sync()}
    for(const control of ['talkPoints','talkAfter']){
      el(control).click();paint();
      assert.ok(accept.disabled);
      await accept.click();
    }
    assert.deepEqual(writes,[]);
    chat.close();
  }
});

test('single-image responses retain the requested style, never fetch an invalid alternate',async()=>{
  for(const alternate of [null,sd,{...points,asset:'arbitrary.png'},{...sd,style:'points'}]){
    const {open,images,paint,accept,writes,chat}=fixture();
    await open(sd,alternate);
    assert.equal(images.length,1);
    assert.equal(paint(),sd.asset);
    await accept.click();
    assert.deepEqual(writes,[{route:'redraw',action:'accept',label:'c',style:sd.style,digest:sd.digest}]);
    chat.close();
  }
});

test('failed background preload leaves initial ticket available and a retry can switch',async()=>{
  const {open,el,images,paint,accept,chat}=fixture();
  await open();
  assert.deepEqual([...chat.panelAssets()],[sd.asset,points.asset,'paper.pdf']);
  paint();
  images[1].fail();await tick();
  assert.ok(!accept.disabled);
  el('talkPoints').click();
  el('talkPoints').click();
  assert.ok(accept.disabled);
  assert.equal(images.length,3);
  assert.equal(images[2].asset,points.asset);
  images[2].done();await tick();
  assert.ok(accept.disabled);
  assert.equal(paint(),points.asset);
  assert.ok(!accept.disabled);
});

test('a save locks the current selection, and loading cannot override a later click',async()=>{
  const {open,el,state,images,paint,chat,accept}=fixture();
  await open();
  paint();
  el('talkPoints').click();
  el('talkAfter').click();
  images[1].done();await tick();
  assert.equal(paint(),sd.asset);
  state.saving=true;chat.sync();
  assert.ok(accept.disabled);
  el('talkPoints').click();
  el('talkBefore').click();
  assert.equal(paint(),sd.asset);
});

test('layout proposals retain their two views and send only layout changes',async()=>{
  const {el,chat,layout,accept,writes,images}=fixture();
  const moves=[{label:'c',x:.52}];
  chat.site.offer(['c'],moves,'g');
  assert.ok(el('talkPoints').hidden);
  assert.equal(layout().tiles[1].x,.52);
  el('talkBefore').click();
  assert.equal(layout().tiles[1].x,undefined);
  el('talkAfter').click();
  await accept.click();
  assert.deepEqual(writes,[{route:'selection',action:'accept',labels:['c'],moves}]);
  assert.equal(images.length,0);
});


test('one-click local preview works with or without the tool host and never accepts',async()=>{
  for(const connected of [true,false]){
    const {chat,el,writes,open,paint}=fixture(connected);
    const button=el('talkRedraw'),calls=[];
    chat.site.proposeRedraw=async input=>{
      calls.push({...input});
      await open();return {ok:true};
    };
    assert.ok(!button.hidden && !button.disabled);
    const pending=button.click();
    assert.ok(button.disabled);
    await button.click();
    await pending;
    assert.deepEqual(calls,[{style:'auto'}]);
    assert.ok(button.hidden);
    assert.equal(paint(),sd.asset);
    assert.deepEqual(writes,[]);
    await el('talkDismiss').click();
    assert.ok(!button.hidden && !button.disabled);
    el('talkChoices').children[0].click();
    assert.ok(button.hidden);
    el('talkChoices').children[0].click();
    el('talkChoices').children[1].click();
    assert.ok(button.hidden);
    assert.deepEqual(writes,[]);
  }
});

test('automatic preview errors only appear for the original single selection',async()=>{
  const {chat,el,state}=fixture();
  const button=el('talkRedraw'),notice=el('talkFeedback');
  chat.site.proposeRedraw=async()=>({ok:false,reason:'核对来源'});
  await button.click();
  assert.equal(notice.textContent,'核对来源');
  el('talkChoices').children[1].click();
  assert.ok(notice.hidden);
  el('talkChoices').children[1].click();
  const {promise,resolve}=Promise.withResolvers();
  chat.site.proposeRedraw=()=>promise;
  const pending=button.click();
  el('talkChoices').children[1].click();
  el('talkChoices').children[1].click();
  resolve({ok:false,reason:'old'});
  await pending;
  assert.ok(notice.hidden);
  state.dirty=true;chat.sync();assert.ok(button.hidden);
  state.dirty=false;chat.sync();el('codexSwitch').click();assert.ok(button.hidden);
});

test('a reconnect during initial decode invalidates the request even if live is back',async()=>{
  const {el,liveChange,images,propose,paint,writes}=fixture();
  const pending=propose();
  liveChange([{oldValue:'ok'},{oldValue:'wait'}]);
  images[0].done();
  assert.equal(await pending,false);
  assert.equal(images[0].bitmap.closes,1);
  assert.equal(paint(),'paper.pdf');
  assert.deepEqual(writes,[]);
  el('canvasLive').dataset.state='wait';
  liveChange([{oldValue:'ok'}]);
  assert.equal(el('talkRedraw').disabled,true);
});
