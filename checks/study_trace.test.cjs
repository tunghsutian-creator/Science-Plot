// node --test checks/study_trace.test.cjs [or set SCIPLOT_TRACE_JS to the packaged JS]
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const {readFileSync}=require('node:fs');
const {setImmediate:tick}=require('node:timers/promises');
const source=readFileSync(process.env.SCIPLOT_TRACE_JS ||
  __dirname+'/../src/sciplot_core/study/ui/trace.js','utf8');

const sheet={key:'paper/data.xlsx',sheet:'Sheet1',range:'A2:B5',preview:[['X','Y'],['<b>',1]]};
const tables=[{path:'tables/group.csv',series:'E4',included:['01','02'],excluded:[{specimen:'03',reason:'制样记录'}]}];
const groups=[{name:'E4',n:2,values:[3.1234567891123,5],specimens:['A53','A54']}];
const sample={number:'5',panel:'c',title:'Strength',source:'ExamplePlots表',heading:'Strength (MPa)',
  status:'可重绘',sheet,tables,groups,files:[],shared:[],asset:sheet.key,generation:'g',ok:true};

function element(){
  return {
    children:[],dataset:{},attributes:{},hidden:false,disabled:false,open:false,
    replaceChildren(...nodes){this.children=nodes;this.textContent=''},
    setAttribute(k,v){this.attributes[k]=String(v)},
    getAttribute(k){return this.attributes[k]??null},
    showModal(){this.open=true},close(){this.open=false;this.onclose?.()},
    scrollIntoView(){},click(){if(!this.disabled && !this.hidden)return this.onclick()}
  };
}

function fixture(local=true){
  const elements={},calls=[];
  const el=id=>elements[id]??=element();
  const live=el('canvasLive'),button=el('canvasTrace'),tabs=el('traceTabs'),body=el('traceBody');
  const panels=['a','c'].map(label=>({label,text:label}));
  const state={open:true,item:{number:'5',panels},generation:'g',labels:['c']};
  el('canvasDialog').open=true;
  live.dataset.state='ok';
  function node(parent,tag,textContent,className){
    const child=Object.assign(element(),{tag,textContent,className});
    parent.children.push(child);
    return child;
  }
  // Abort deliberately does not settle these promises. A late server reply must be harmless.
  function post(op,{signal,body}){
    return new Promise(resolve=>calls.push({op,body:JSON.parse(body),signal,resolve}));
  }
  const init=vm.runInNewContext(source+'\ncanvasTrace',{
    el,node,local,post,AbortController,MutationObserver:class{observe(){}},icon(){},
    byKey:new Map([sheet.key,'raw/x.dat','plot/x.csv'].map(k=>[k,{location:k}])),
    plotData:[{path:tables[0].path,location:'table'}],artifacts:[],stale:new Set(),
    link:(host,text,loc,cls)=>Object.assign(node(host,loc?'a':'span',text,cls),{href:loc})
  });
  const trace=init(()=>state);
  trace.sync();
  const walk=n=>[n,...n.children.flatMap(walk)];
  const find=cls=>walk(body).filter(n=>n.className===cls);
  const has=s=>walk(body).some(n=>String(n.textContent).includes(s));
  async function reply(index,result=sample){calls[index].resolve(result);await tick()}
  return {trace,state,live,button,tabs,calls,reply,find,has};
}

test('only one selected panel in a connected local canvas can query data',()=>{
  const {state,trace,live,button,calls}=fixture();
  assert.ok(fixture(false).button.hidden);
  for(const labels of [[],['a','c']]){
    state.labels=labels;trace.sync();button.click();assert.ok(button.disabled);
  }
  state.labels=['c'];state.blocked=true;trace.sync();assert.ok(button.disabled);
  state.blocked=false;live.dataset.state='off';trace.sync();assert.ok(button.disabled);
  assert.equal(calls.length,0);
});

test('one trace per open, rounded summary and original values with source cells',async()=>{
  const {button,tabs,calls,reply,has,find}=fixture();
  button.click();button.click();tabs.children[1].click();
  assert.equal(calls.length,1);
  assert.equal(calls[0].op,'trace');
  assert.deepEqual(calls[0].body,{number:'5',panel:'c',generation:'g'});
  await reply(0);
  assert.ok(has('3.12346') && !has('3.1234567891123'));
  assert.ok(has('ExamplePlots表') && has('登记组 · E4') && has('纳入试样 01、02') && has('排除试样 03（制样记录）'));
  assert.equal(find('traceExcerpt').length,0);
  const [row]=find('traceGroup');
  row.open=true;row.ontoggle();row.ontoggle();
  assert.ok(has('A53') && has('3.1234567891123'));
  assert.equal(find('traceExact').length,1);
});

test('curve details show axes, point counts and bounded coordinate data separately from replicates',async()=>{
  const {button,reply,has,find}=fixture();
  button.click();
  await reply(0,{...sample,kind:'curve',xheading:'Strain (%)',heading:'Stress (MPa)',xlog:false,ylog:true,
    groups:[{name:'A',n:50000,locator:'Figure 5!A8:B50007',
      preview:[[0,1.23456789123],[0,2],[1,3],[2,4],[3,55555]]},{name:'B',n:22}]});
  assert.ok(has('2 条曲线 · 50,022 点') && has('A8:B50007') && has('前 4 点'));
  assert.ok(has('Strain (%)') && has('Stress (MPa)') && has('线性') && has('对数'));
  assert.ok(!has('实测值') && has('1.23456789123') && !has('55555'));
  assert.equal(find('panelAxis').length,2);
  assert.equal(find('traceGroup traceSeries').length,2);
  assert.equal(find('traceExcerpt').length,2); // XY sample plus workbook header excerpt
});

test('scatter samples keep optional point labels, even if the first point has none',async()=>{
  const {button,reply,has,find}=fixture();
  button.click();
  await reply(0,{...sample,kind:'scatter',source:'分图绘图表',sheet:null,tables:[],
    xheading:'A (°C)',heading:'B (MPa)',xlog:false,ylog:false,
    groups:[{name:'S1',n:2,locator:'data.csv',preview:[[0,4],[3,-2,'<raw>']]}]});
  assert.ok(has('1 组散点 · 2 点') && has('标签') && has('<raw>') && !has('前 2 点'));
  const rows=find('traceExcerpt')[0].children[0].children;
  assert.deepEqual(rows.map(t=>t.children.length),[3,3,3]);
  assert.equal(rows[1].children[2].textContent,'');
});

test('shared files appear once, related files are reachable, unknown keys stay text',async()=>{
  const {button,reply,find,has}=fixture();
  const unknown='javascript:alert(1)';
  button.click();
  await reply(0,{...sample,files:[{key:'raw/x.dat',specimen:'01',related:'plot/x.csv'},
    {key:unknown,note:'<img onerror=alert(1)>'}],shared:[{key:sheet.key},{key:'extra/y.csv'}]});
  const paths=find('tracePath');
  assert.equal(paths.filter(a=>a.title===sheet.key).length,1);
  assert.ok(paths.find(a=>a.title==='plot/x.csv').href);
  assert.ok(!paths.find(a=>a.title===unknown).href);
  assert.ok(has('整图共用 · 1') && has('<img onerror=alert(1)>'));
});

test('impact checks are single-flight and reused when reopened for the same source',async()=>{
  const {button,calls,reply,find,has}=fixture();
  button.click();await reply(0);
  const [check]=find('traceCheck');
  check.click();check.click();
  assert.equal(calls[1].op,'impact');
  assert.deepEqual(calls[1].body,{generation:'g',key:sheet.key});
  await reply(1,{generation:'g',direct:[{target:'5c',reason:'表格'},{target:'5d',reason:'表格'}],
    review:[{target:'8',reason:'整图'}],warnings:['需要复核'],more:{direct:2}});
  assert.ok(has('5c、5d') && has('需核对') && has('需要复核') && has('还有 2 项'));
  check.click();check.click();
  assert.equal(calls.length,2);
});

test('switching panels leaves the canvas selection alone and ignores late replies',async()=>{
  const {button,state,calls,tabs,reply,has,find}=fixture();
  button.click();tabs.children[0].click();tabs.children[0].click();
  assert.equal(calls.length,2);
  assert.equal(calls[1].body.panel,'a');
  assert.deepEqual(state.labels,['c']);
  tabs.children[1].click();
  assert.ok(calls[0].signal.aborted && calls[1].signal.aborted);
  await reply(2,{...sample,groups:[],files:[{key:'raw/x.dat',preview:[['second file']]}]});
  await reply(1,{...sample,panel:'a',title:'STALE'});
  await reply(0,{...sample,title:'STALE'});
  assert.ok(!has('STALE') && has('<b>') && has('second file'));
  assert.equal(find('traceExcerpt').length,2);
  assert.equal(find('traceMore').filter(n=>n.open).length,1);
});

test('reject wrong figure, panel or generation and allow retry',async()=>{
  const {button,reply,has,find}=fixture();
  button.click();
  for(const [i,change] of [{number:'1'},{panel:'a'},{generation:'old'}].entries()){
    await reply(i,{...sample,...change});
    assert.ok(!has(sample.title));
    find('link')[0].click();
  }
  await reply(3);assert.ok(has(sample.title));
});

test('scope changes clear data and cancel in-flight impact requests',async()=>{
  for(const change of [{generation:'new'},{labels:['a']},{blocked:true}]){
    const {button,state,trace,calls,reply,find,has}=fixture();
    button.click();await reply(0);find('traceCheck')[0].click();
    Object.assign(state,change);trace.sync();
    assert.ok(calls[1].signal.aborted);
    await reply(1,{generation:'g',warnings:['STALE']});
    assert.ok(!has('STALE') && !has(sample.title) && !find('tracePath').length);
  }
});

test('whole-figure selection, disabled outdated link and cleanup on close',async()=>{
  const {button,tabs,state,calls,trace,reply,find,has}=fixture();
  state.item.panels=[];state.labels=[''];trace.sync();button.click();
  assert.ok(tabs.hidden);assert.equal(calls[0].body.panel,'');
  await reply(0,{...sample,panel:'',tables:[{...tables[0],outdated:true}]});
  assert.ok(has('待复核') && !find('tracePath').find(a=>a.title===tables[0].path).href);
  find('traceCheck')[0].click();trace.close();
  assert.ok(calls[1].signal.aborted && !find('tracePath').length);
});
