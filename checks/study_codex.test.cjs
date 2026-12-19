// node --test checks/study_codex.test.cjs [or set SCIPLOT_CODEX_JS to the packaged JS]
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const vm=require('node:vm');
const script=readFileSync(process.env.SCIPLOT_CODEX_JS || __dirname+'/../src/sciplot_core/study/ui/codex.js','utf8');

async function load(flags={}){
  const calls=[],offers=[],images=[],tools=new Map();
  const tiles=[
    {label:'a',x:0,y:0,w:.5,h:1,asset:'private.pdf',crop:[0,0,1,1]},
    {label:'b',x:.5,y:0,w:.5,h:1,asset:'other.pdf',crop:[0,0,1,1]}
  ];
  const item={kind:'figure',number:'5',title:'Demo',panels:[{label:'a',text:'Pressure'},{label:'b',text:'Velocity'}]};
  const state={open:true,generation:'r1',item,active:true,labels:['a'],current:{tiles,aspect:1.4},saved:{tiles},...flags};
  const deps={
    read:()=>state,authorize:ticket=>state.ticket=ticket,enable:()=>state.enabled=true,
    working:x=>state.previewing=x,
    redraw:async result=>{
      if(state.decode)await state.decode;
      if(!state.ticket || !state.previewing || state.badImage)return false;
      images.push(result);
      state.temporary=state.redrawing=state.shown=true;
      state.ticket=null;
      return true;
    },
    offer:(labels,moves,generation)=>{offers.push({labels,moves,generation});state.ticket=null}
  };
  const window={isSecureContext:true};window.top=window;
  const mock={
    deps,window,crypto:require('node:crypto').webcrypto,busy:false,local:flags.local??true,
    liveEqual:(a,b)=>JSON.stringify(a)===JSON.stringify(b),
    el:id=>({dataset:{state:state.offline?'wait':'ok'}}),location:{hash:flags.hash||''},
    D:{paper:[item]},
    document:{modelContext:flags.noSupport?null:{registerTool:d=>{
      if(d.name===flags.failTool)throw Error('no host');
      tools.set(d.name,d);
    }},
      querySelector:()=>({textContent:'Test'})},
    post:async(route,opts)=>{
      const req=JSON.parse(opts.body);calls.push({route,...req});
      assert.equal(req.action,'preview');
      if(state.slow)await state.slow;
      if(route==='redraw'){
        if(state.error)throw state.error;
        const digest='1'.repeat(64);
        return {number:req.number,label:req.label,generation:req.generation,style:req.style,
          digest,asset:'@redraw/'+digest+'.png',heading:'Pressure (MPa)',source:'ExamplePlots表',
          groups:[{name:'private E4',n:5},{name:'private E2',n:4}],canAccept:true,warning:'',
          ...state.response};
      }
      assert.equal(route,'selection');
      return {number:'5',generation:req.generation,moves:req.moves};
    }
  };
  await vm.runInNewContext('const canvasSite=codexSelection(deps);\n'+script,mock);
  const use=(name,payload={})=>tools.get('sciplot_'+name).execute(payload);
  return {state,tools,offers,calls,images,redraw:data=>use('propose_redraw',data),
    query:()=>use('context'),layout:data=>use('propose_layout',data),
    propose:(scope,moves,extra={})=>use('propose_layout',{scope,moves,...extra})};
}

test('only four tools on supported editor pages, no controls on offline pages or projection',async()=>{
  for(const flags of [{local:false},{hash:'#watch-5-test'},{noSupport:true}]){
    const {tools,state}=await load(flags);
    assert.equal(tools.size,0);assert.ok(!state.enabled);
  }
  const {tools,state,query}=await load();
  assert.ok(state.enabled);
  assert.deepEqual([...tools.keys()],['sciplot_context','sciplot_open_figure','sciplot_propose_layout','sciplot_propose_redraw']);
  const schema=tools.get('sciplot_propose_redraw').inputSchema;
  assert.equal(schema.additionalProperties,false);
  assert.deepEqual(Object.keys(schema.properties),['style']);
  assert.deepEqual([...schema.properties.style.enum],['auto','mean-sd','points','curve','curve-points','scatter']);
  const result=await query();
  assert.equal(result.scope,(await query()).scope);
  assert.deepEqual(Object.keys(result.selected),['a']);
  assert.doesNotMatch(JSON.stringify(result),/Velocity|asset|crop|\.pdf/);
});

test('read is bounded and the agent cannot accept, inject data, or move other panels',async()=>{
  const {query,propose,calls,state}=await load();
  const {scope}=await query();
  const move={label:'a',w:.47};
  for(const invalid of [[],[move,move],[{label:'a',x:Infinity}],[{label:'b',w:.4}],[{...move,asset:'new'}],[{label:'a',w:.5}]]){
    assert.equal((await propose(scope,invalid)).ok,false);
  }
  assert.equal((await propose(scope,[move],{action:'accept'})).ok,false);
  for(const key of ['conflict','dirty','reviewing','saving','selecting','drag']){
    state[key]=true;
    assert.equal((await query()).scope,undefined);
    assert.equal((await propose(scope,[move])).ok,false);
    state[key]=false;
  }
  state.labels=['b'];
  assert.equal((await propose(scope,[move])).ok,false);
  assert.equal(calls.length,0);
});

test('only changes since the saved layout are sent, including earlier visible refinements',async()=>{
  const {state,query,propose,calls,offers}=await load();
  state.current={...state.current,tiles:[{...state.current.tiles[0],w:.42},state.current.tiles[1]]};
  state.shown=true;
  const {scope}=await query();
  const result=await propose(scope,[{label:'a',h:.8}]);
  assert.equal(result.saved,false);
  assert.equal(offers.length,1);
  assert.deepEqual(calls[0].moves,[{label:'a',w:.42,h:.8}]);
  assert.equal((await propose(scope,[{label:'a',h:.7}])).ok,false);
});

test('late response cannot attach to a changed selection or replace a later revision',async()=>{
  for(const delta of [{labels:['b']},{generation:'r2'},{open:false},{ticket:null},{active:false}]){
    const {state,query,propose,offers}=await load();
    let done;
    state.slow=new Promise(r=>done=r);
    const {scope}=await query();
    const promise=propose(scope,[{label:'a',w:.46}]);
    Object.assign(state,delta);done();
    assert.equal((await promise).ok,false);
    assert.equal(offers.length,0);
  }
});

test('one call spaces a whole row, keeping outer edges, order and visible proportions',async()=>{
  const {state,layout,calls,offers}=await load({labels:['b','a']});
  const result=await layout({gapPercent:4});
  assert.equal(result.ok,true);
  assert.equal(result.saved,false);
  assert.equal(calls.length,1);
  assert.deepEqual(calls[0].labels,['b','a']);
  assert.deepEqual(calls[0].moves,[{label:'b',x:.52,w:.48},{label:'a',w:.48}]);
  assert.deepEqual(offers[0].moves,calls[0].moves);
  assert.equal(state.ticket,null);
  state.shown=true;
  state.current={aspect:1.4,tiles:[
    {label:'b',x:.34,y:.03,w:.6,h:.95},{label:'a',x:.1,y:0,w:.2,h:1}
  ]};
  assert.equal((await layout({gapPercent:8})).ok,true);
  assert.deepEqual(calls[1].moves,[{label:'b',x:.37,y:.03,w:.57,h:.95},{label:'a',x:.1,w:.19}]);
  assert.equal(state.saved.tiles[0].w,.5);
});

test('column spacing uses canvas height, preserves a neighbouring column and rounds shared edges',async()=>{
  const tiles=['a','b','c'].map((label,i)=>({label,x:0,y:i/3,w:.5,h:1/3}));
  tiles.push({label:'d',x:.5,y:0,w:.5,h:1});
  const {layout,calls}=await load({labels:['a','b','c'],current:{tiles},saved:{tiles}});
  assert.equal((await layout({gapPercent:2.5})).ok,true);
  const adjusted=tiles.slice(0,3).map((t,i)=>({...t,...calls[0].moves[i]}));
  for(const [i,t] of adjusted.entries()){
    assert.equal(t.x,0);assert.equal(t.w,.5);
    if(i)assert.ok(Math.abs(t.y-adjusted[i-1].y-adjusted[i-1].h-.025)<1e-9);
  }
  assert.equal(adjusted[2].y+adjusted[2].h,1);
  assert.deepEqual(calls[0].labels,['a','b','c']);
});

test('shortcut never supplies a selection, guesses a mixed band or accepts mixed arguments',async()=>{
  const {state,query,layout,calls}=await load();
  const request={gapPercent:4};
  assert.equal((await layout(request)).ok,false);
  state.labels=['a','b'];
  const {scope}=await query();
  for(const bad of [null,NaN,Infinity,-1,100,99.999,'4',true])
    assert.equal((await layout({gapPercent:bad})).ok,false);
  for(const extra of [{scope},{moves:[{label:'a',w:.3}]},{labels:['a','b']},{action:'accept'},{number:'5'}])
    assert.equal((await layout({...request,...extra})).ok,false);
  for(const key of ['projection','dirty','saving','conflict','reviewing','selecting','previewing','drag']){
    state[key]=true;assert.equal((await layout(request)).ok,false);state[key]=false;
  }
  const tiles=['a','b','c','d','e','f'].map((label,i)=>({label,x:(i%3)/3,y:Math.floor(i/3)*.5,w:1/3,h:.5}));
  state.current={tiles};state.saved={tiles};
  for(const labels of [[],['a'],['a','a'],['a','z'],['a','b'],['a','c'],['a','e'],['a','b','d'],tiles.map(t=>t.label)]){
    state.labels=labels;
    assert.equal((await layout(request)).ok,false,JSON.stringify(labels));
  }
  assert.equal(calls.length,0);
});

test('a pending gap preview cannot follow a changed selection, drawing, or visible preview',async()=>{
  for(const change of [s=>s.labels.pop(),s=>s.ticket=null,s=>s.item.number='6',s=>s.generation='r2',
    s=>s.current.tiles[0].w=.46,s=>s.shown=true,s=>s.active=false]){
    const {state,layout,offers,calls}=await load({labels:['a','b']});
    let done;
    state.slow=new Promise(resolve=>done=resolve);
    const pending=layout({gapPercent:4});
    assert.equal((await layout({gapPercent:6})).ok,false);
    assert.equal(calls.length,1);
    change(state);done();
    assert.equal((await pending).ok,false);
    assert.equal(offers.length,0);
    assert.equal(state.previewing,false);
  }
});

test('one call scales selected tiles about their centres, including visible refinements',async()=>{
  const {state,layout,offers,calls}=await load({labels:['a','b']});
  const result=await layout({scalePercent:90});
  assert.equal(result.saved,false);
  assert.equal(result.scalePercent,90);
  assert.equal(calls.length,1);
  assert.deepEqual(calls[0].moves,[
    {label:'a',x:.025,y:.05,w:.45,h:.9},{label:'b',x:.525,y:.05,w:.45,h:.9}
  ]);
  state.current={tiles:offers[0].moves};state.shown=true;
  assert.ok((await layout({scalePercent:110})).ok);
  assert.deepEqual(calls[1].moves[1],{label:'b',x:.5025,y:.005,w:.495,h:.99});
  assert.equal(state.saved.tiles[1].w,.5);
});

test('one-call scale denies invalid or stale requests, never posts unselected panels',async()=>{
  const {state,layout,offers,calls}=await load();
  for(const scalePercent of [0,100,101,-1,.001,true,null,'90',Infinity,NaN])
    assert.equal((await layout({scalePercent})).ok,false);
  for(const extra of [{gapPercent:2},{scope:'ticket'},{action:'accept'},{moves:[]}])
    assert.equal((await layout({scalePercent:80,...extra})).ok,false);
  state.dirty=true;
  assert.equal((await layout({scalePercent:90})).ok,false);
  state.dirty=false;
  assert.equal(calls.length,0);
  let finish;
  state.slow=new Promise(resolve=>finish=resolve);
  const proposal=layout({scalePercent:80});
  state.labels=['b'];finish();
  assert.equal((await proposal).ok,false);
  assert.equal(offers.length,0);
  assert.deepEqual(calls[0].moves,[{label:'a',x:.05,y:.1,w:.4,h:.8}]);
});

test('one POST redraws a single selected panel and returns counts without values, paths or approval',async()=>{
  const {calls,state,redraw,images}=await load({labels:['b']});
  const result=await redraw({style:'mean-sd'});
  assert.deepEqual(calls,[{route:'redraw',action:'preview',number:'5',generation:'r1',label:'b',style:'mean-sd'}]);
  assert.deepEqual({...result},{ok:true,number:'5',label:'b',groups:2,n:9,canAccept:true,saved:false});
  assert.equal(images.length,1);
  assert.equal(state.previewing,false);
  assert.equal(state.saved.tiles[1].asset,'other.pdf');
  assert.equal(state.ticket,null);
  state.response={canAccept:false,warning:'尚未核实完整分组，仅供预览。'};
  const update=await redraw({style:'points'});
  assert.equal(update.canAccept,false);
  assert.equal(update.warning,state.response.warning);
  assert.equal(update.saved,false);
  assert.equal(images[1].style,'points');
  assert.equal(calls.length,2);
});

const xy={kind:'curve',xheading:'Strain (%)',heading:'Stress (MPa)',xlog:false,ylog:false,
  source:'分图绘图表',groups:[{name:'private curve',n:200000,locator:'private.xlsx!A3:B4'}]};

test('XY previews accept full coordinate counts and return neither axis nor file details',async()=>{
  for(const style of ['curve','curve-points','scatter']){
    const scatter=style==='scatter';
    const response=scatter?{...xy,kind:'scatter',groups:Array.from({length:16},(_,i)=>({name:'S'+i,n:1}))}:xy;
    const {calls,images,redraw}=await load({response});
    const result=await redraw({style});
    assert.deepEqual(calls,[{route:'redraw',action:'preview',number:'5',generation:'r1',label:'a',style}]);
    assert.deepEqual({...result},{ok:true,number:'5',label:'a',groups:scatter?16:1,n:scatter?16:200000,
      canAccept:true,saved:false});
    assert.equal(images[0].style,style);
  }
});

test('XY errors give actionable guidance without disclosing data or filenames',async()=>{
  for(const [reason,pattern] of [['坐标类型与样式不符',/scatter/],['未找到可核验的成对坐标',/横纵轴/],
    ['曲线来源未覆盖当前分图的全部绘图表',/覆盖范围/]]){
    const {redraw,images}=await load({error:new Error(reason+' /private/file.csv')});
    const result=await redraw({style:'curve'});
    assert.equal(result.ok,false);
    assert.match(result.reason,pattern);
    assert.doesNotMatch(result.reason,/private|\.csv/);
    assert.equal(images.length,0);
  }
});

test('a mismatched kind, missing axes or invalid XY point counts cannot open a preview',async()=>{
  for(const change of [{xheading:''},{heading:' '},{xlog:'yes'},{ylog:0},{kind:'scatter'},{kind:undefined},
      {source:'private.csv'},{groups:Array(17).fill(xy.groups[0])},{groups:[null]},
      ...[0,2.5,200001].map(n=>({groups:[{name:'invalid',n}]}))]){
    const {images,redraw}=await load({response:{...xy,...change}});
    assert.equal((await redraw({style:'curve'})).ok,false);
    assert.equal(images.length,0);
  }
  for(const style of ['points','mean-sd','scatter']){
    const {redraw}=await load({response:{...xy,source:'ExamplePlots表',groups:[{name:'A',n:3}]}});
    assert.equal((await redraw({style})).ok,false);
  }
});

test('redraw refuses arbitrary inputs, invalid selections, busy, stale or hidden layout states',async()=>{
  const {state,calls,redraw}=await load();
  const valid={style:'points'};
  for(const style of [undefined,null,0,'preview','Mean-SD','line',['points'],{}])
    assert.equal((await redraw({style})).ok,false);
  for(const key of ['action','accept','digest','asset','source','label','number','values','scope','generation','moves'])
    assert.equal((await redraw({...valid,[key]:'accept'})).ok,false);
  for(const labels of [[],['a','b'],['a','a'],['c']]){
    state.labels=labels;
    assert.equal((await redraw(valid)).ok,false);
  }
  state.labels=['a'];
  for(const key of ['projection','dirty','saving','conflict','reviewing','selecting','previewing','drag','temporary','shown','offline']){
    state[key]=true;
    assert.equal((await redraw(valid)).ok,false,key);
    state[key]=false;
  }
  for(const key of ['item','saved']){
    state[key].outdated=true;
    assert.equal((await redraw(valid)).ok,false);
    state[key].outdated=false;
  }
  assert.equal(calls.length,0);
});

test('geometry proposals never displace a visible or hidden redraw',async()=>{
  const {calls,query,layout,propose,state}=await load({temporary:true,redrawing:true});
  for(const shown of [true,false]){
    state.shown=shown;
    const {scope}=await query();
    assert.equal((await propose(scope,[{label:'a',w:.48}])).ok,false);
    assert.equal((await layout({scalePercent:90})).ok,false);
    state.labels=['a','b'];
    assert.equal((await layout({gapPercent:4})).ok,false);
    state.labels=['a'];
  }
  assert.equal(calls.length,0);
});

test('a late redraw cannot follow a changed selection, sheet generation, or canvas',async()=>{
  for(const change of [s=>s.labels[0]='b',s=>s.ticket=null,s=>s.item.number='6',s=>s.generation='r2',
    s=>s.current.tiles[0].w=.46,s=>s.shown=true,s=>s.temporary=true,s=>s.active=false,
    s=>s.reviewing=true,s=>s.open=false,s=>s.conflict=true,s=>s.offline=true]){
    const {state,redraw,images,calls}=await load();
    let finish;
    state.slow=new Promise(resolve=>finish=resolve);
    const pending=redraw({style:'points'});
    assert.equal((await redraw({style:'mean-sd'})).ok,false);
    change(state);finish();
    assert.equal((await pending).ok,false);
    assert.equal(images.length,0);
    assert.equal(calls.length,1);
    assert.equal(state.previewing,false);
  }
});

test('redraw waits for image decode and treats a cancelled ticket as a failed preview',async()=>{
  let finish;
  const decode=new Promise(resolve=>finish=resolve);
  const {state,images,redraw,calls,layout}=await load({decode});
  const pending=redraw({style:'points'});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(state.previewing,true);
  assert.equal((await layout({scalePercent:85})).ok,false);
  assert.equal(calls.length,1);
  state.ticket=null;finish();
  assert.equal((await pending).ok,false);
  assert.equal(images.length,0);
  assert.equal(state.previewing,false);
});

test('server errors, wrong metadata or unreadable redraw are not successes or exposed tool output',async()=>{
  const badResponses=[{number:'6'},{label:'b'},{style:'mean-sd'},{generation:'r2'},
    {asset:'private.pdf'},{digest:'abcd'},{canAccept:1},{groups:[]},{groups:[{name:'a',n:0}]},
    {warning:'private.xlsx'},{heading:null},{source:'private.xlsx'},{canAccept:false}];
  for(const flags of [{error:new TypeError('private.pdf')},{error:Error('private.xlsx')},
      {badImage:true},...badResponses.map(response=>({response}))]){
    const {state,images,redraw}=await load(flags);
    const result=await redraw({style:'points'});
    assert.equal(result.ok,false);
    assert.doesNotMatch(JSON.stringify(result),/private|\.png|\.xlsx|digest/);
    assert.equal(images.length,0);
    assert.equal(state.previewing,false);
  }
});

test('missing, conflicting and outdated data map to fixed instructions with no raw error details',async()=>{
  const missing='缺少对应绘图表，请先核对分组数据。';
  const mismatch='请先核对绘图表的组别、数值和单位。';
  const stale='资料或画布需要复核，请刷新课题后再试。';
  for(const [message,reason] of [
    ['图 5a 缺少可核验的分组绘图表',missing],['分图尚未填写绘图数据',missing],
    ['登记表和ExamplePlots表的组别或点值不一致',mismatch],['单位需要先核对',mismatch],
    ['分组或样本数与提纲不符',mismatch],['绘图表待核对',stale],['数据已变化',stale],
    ['图表来源发生变化',stale],['预览已失效',stale]
  ]){
    const {redraw,images}=await load({error:Error(message+' /private.xlsx 9.87')});
    assert.deepEqual({...await redraw({style:'points'})},{ok:false,reason});
    assert.equal(images.length,0);
  }
});

test('partial registration can never enable the host tools',async()=>{
  const {query,state,calls}=await load({failTool:'sciplot_propose_redraw'});
  assert.equal((await query()).ok,false);
  assert.ok(!state.ticket && !state.enabled);
  assert.equal(calls.length,0);
});

test('one automatic request returns the resolved style and only a count summary',async()=>{
  for(const style of ['curve','scatter','mean-sd']){
    const response=style==='mean-sd'?{style}:{...xy,kind:style,style};
    const {calls,redraw,images}=await load({response});
    const result=await redraw({style:'auto'});
    assert.deepEqual(calls,[{route:'redraw',action:'preview',number:'5',generation:'r1',label:'a',style:'auto'}]);
    assert.deepEqual({...result},{ok:true,number:'5',label:'a',groups:style==='mean-sd'?2:1,
      n:style==='mean-sd'?9:200000,style,canAccept:true,saved:false});
    assert.equal(images[0].style,style);
  }
});

test('automatic previews reject partial or inconsistent results and never guess another mode',async()=>{
  for(const response of [{style:'auto'},{style:'points'},{...xy,style:'scatter'},
      {style:'mean-sd',canAccept:false,warning:'尚未核实完整分组，仅供预览。'}]){
    const {redraw,images,calls}=await load({response});
    assert.equal((await redraw({style:'auto'})).ok,false);
    assert.equal(calls.length,1);
    assert.equal(images.length,0);
  }
  for(const text of ['同名曲线','覆盖','版本待核','分图宽高比','已变化','其他统计类型']){
    const {redraw,calls}=await load({error:Error(text+' /secret/book.xlsx 私有')});
    const r=await redraw({style:'auto'});
    assert.equal(r.ok,false);
    assert.doesNotMatch(r.reason,/secret|私有/);
    assert.equal(calls.length,1);
  }
  const {redraw,calls}=await load({labels:['a','b']});
  assert.equal((await redraw({style:'auto'})).ok,false);
  assert.equal(calls.length,0);
});
