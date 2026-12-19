// The source inspector has its own selection. It never mutates the canvas or the Codex scope.
function canvasTrace(read){
  const button=el('canvasTrace'),dialog=el('traceDialog'),live=el('canvasLive');
  const tabs=el('traceTabs'),body=el('traceBody'),title=el('traceTitle');
  let owner=null,request=null;
  const decimal=new Intl.NumberFormat('zh-CN',{maximumSignificantDigits:6,useGrouping:false});
  const fileName=key=>key.split('/').pop();
  const unique=items=>[...new Set(items.filter(Boolean))].join(' · ');
  const note=(host,text,warning=false)=>node(host,'div',text,warning?'traceWarn':'traceSub');
  function reset(){
    request?.abort();request=null;owner=null;
    tabs.replaceChildren();body.replaceChildren();
  }
  function close(){
    reset();
    if(dialog.open)dialog.close();
  }
  function valid(s){
    return s.open && !s.blocked && local && s.labels.length===1 && live.dataset.state==='ok';
  }
  function sync(){
    if(!el('canvasDialog').open)return;
    const s=read();
    button.disabled=!valid(s);
    button.title=!local?'请从本机工作台打开':s.labels.length!==1?'请先选中一张分图':
      '查看图 '+s.item.number+s.labels[0]+' 的绘图数据与来源';
    if(!owner || !dialog.open)return;
    if(button.disabled || s.generation!==owner.generation || s.item.number!==owner.number ||
        s.labels[0]!==owner.label){
      reset();
      title.textContent='分图数据';
      note(body,'课题、连接或选区已变化。请关闭后重新查看。',true);
    }
  }
  function current(req){
    if(req!==request || !dialog.open || req.signal.aborted)return false;
    sync();
    return req===request;
  }
  async function query(req,op,fields){
    const generation=owner.generation;
    const result=await post(op,{
      signal:req.signal,headers:{'Content-Type':'application/json'},
      body:JSON.stringify({generation,...fields})
    });
    if(result.generation!==generation)throw Error('资料已更新，请重新查看。');
    return result;
  }
  function errorMessage(error){
    return error instanceof TypeError || error instanceof SyntaxError?'读取失败，请确认工作台连接。':error.message;
  }
  function describeImpact(host,result){
    host.replaceChildren();
    const {direct=[],review=[],warnings=[],more={}}=result;
    for(const [name,label,rows] of [['direct','直接关联',direct],['review','需核对',review]]){
      if(!rows.length && !more[name])continue;
      const grouped=new Map();
      for(const r of rows){
        if(!grouped.has(r.reason))grouped.set(r.reason,new Set());
        grouped.get(r.reason).add(r.target);
      }
      for(const [reason,targets] of grouped){
        const line=node(host,'div','','traceEffect');
        node(line,'strong',label+'　'+[...targets].join('、'));
        if(reason)note(line,reason);
      }
      if(more[name])note(host,'还有 '+more[name]+' 项'+label+'。');
    }
    if(!direct.length && !review.length)note(host,'暂无明确关联，仍需核对其他用途。');
    for(const warning of warnings)note(host,warning,true);
    if(more.sources)note(host,'还有 '+more.sources+' 份来源未列出。');
  }
  function attachImpact(row,key,req){
    const check=node(row,'button','查影响','traceCheck');
    check.title='查看更换 '+fileName(key)+' 的影响';
    check.setAttribute('aria-expanded','false');
    const box=node(row,'div','','traceImpact');
    box.setAttribute('role','status');box.hidden=true;
    let ready=false;
    check.onclick=async()=>{
      if(check.disabled || !current(req))return;
      box.hidden=!box.hidden;
      check.textContent=box.hidden?'查影响':'收起';
      check.setAttribute('aria-expanded',String(!box.hidden));
      if(box.hidden || ready)return;
      check.disabled=true;
      box.textContent='正在核对…';
      try{
        const res=await query(req,'impact',{key});
        if(!current(req))return;
        describeImpact(box,res);ready=true;
      }catch(error){
        if(current(req))box.textContent=errorMessage(error);
      }finally{check.disabled=false}
    };
  }
  function openValueRow(cell,g,source){
    const list=node(cell,'div','','traceExact');
    g.values.forEach((value,i)=>{
      const address=g.specimens?.[i];
      const label=address==null?'第 '+(i+1)+' 点':source==='登记绘图表'?'试样 '+address:address;
      const line=node(list,'div','');
      node(line,'span',label);
      node(line,'strong',String(value));
    });
  }
  function numericTable(data){
    const section=node(body,'section','','traceValues');
    node(section,'h3',data.heading);
    const caption=unique([data.source,data.groups.length+' 组',data.groups.reduce((n,g)=>n+g.n,0)+' 点']);
    note(section,caption);
    const table=node(section,'div','','traceGroups');
    const header=node(table,'div','','traceGroupHead');
    node(header,'span','组别');
    node(header,'span','n');
    node(header,'span','实测值 · 6 位有效数字');
    for(const g of data.groups){
      const row=node(table,'details','','traceGroup');
      const summary=node(row,'summary','');
      node(summary,'strong',g.name);
      node(summary,'span',String(g.n));
      const samples=node(summary,'span','','traceNumbers');
      for(const v of g.values)node(samples,'span',decimal.format(v)).title=String(v);
      summary.title='查看原值与来源';
      row.ontoggle=()=>{
        if(row.open && row.children.length===1)openValueRow(row,g,data.source);
      };
    }
  }
  function seriesTable(data){
    const section=node(body,'section','','traceValues');
    const total=data.groups.reduce((n,g)=>n+g.n,0);
    const kind=data.kind==='scatter'?' 组散点':' 条曲线';
    node(section,'h3',unique([data.source,data.groups.length+kind,total.toLocaleString('zh-CN')+' 点']));
    for(const [axis,measure,log] of [['X',data.xheading,data.xlog],['Y',data.heading,data.ylog]]){
      const line=node(section,'div','','panelAxis');
      node(line,'span',axis);
      node(line,'span',measure);
      node(line,'span',log?'对数':'线性');
    }
    const table=node(section,'div','','traceGroups');
    for(const g of data.groups){
      const row=node(table,'details','','traceGroup traceSeries');
      const summary=node(row,'summary','');
      node(summary,'strong',g.name);
      node(summary,'span',g.n.toLocaleString('zh-CN')+' 点');
      // Only the bounded head of each series is supplied by the inspector.
      const rows=g.preview?.slice(0,4);
      const info=node(row,'div','','traceSample');
      const subset=rows?.length && rows.length<g.n?'前 '+rows.length+' 点':'';
      if(g.locator || subset)note(info,unique([g.locator,subset]));
      if(rows?.length){
        const columns=rows.some(r=>r.length>2)?['X','Y','标签']:['X','Y'];
        excerpt(info,rows,columns);
      }
    }
  }
  function excerpt(host,rows,columns){
    const frame=node(host,'div','','traceExcerpt');
    frame.tabIndex=0;
    const table=node(frame,'table','');
    table.setAttribute('aria-label','表格节选');
    if(columns){
      const tr=node(table,'tr','');
      for(const column of columns)node(tr,'th',column).scope='col';
    }
    for(const cells of rows){
      const tr=node(table,'tr','');
      for(const v of columns?columns.map((_,i)=>cells[i]):cells)node(tr,'td',v==null?'':String(v));
    }
  }
  function render(data,req){
    body.replaceChildren();
    const heading=node(body,'div','','traceInfo');
    node(heading,'h3',data.title);
    node(heading,'span',data.status,'tag '+(data.status==='待复核'?'warn':'good'));
    if(data.warning)note(body,data.warning,true);
    if(read().dirty)note(body,'当前画布有未保存的修改。以下按已保存的来源显示。');
    const {sheet,tables,groups,asset}=data;
    const xy=data.kind==='curve' || data.kind==='scatter';
    if(groups.length){
      if(xy)seriesTable(data);
      else numericTable(data);
    }
    const seen=new Set();
    let previewed=!!groups.length;
    function add(host,key,description='',stale=false,preview=null,info=''){
      if(!key || seen.has(key))return;
      seen.add(key);
      const row=node(host,'div','','traceFile');
      const text=node(row,'div','','traceFileName');
      const loc=byKey.get(key)?.location || plotData.find(t=>t.path===key)?.location ||
        artifacts.find(a=>a.path===key)?.location;
      const label=fileName(key);
      const a=link(text,label,stale?null:loc,'tracePath');
      a.title=key;
      if(a.href)icon(a,'open');
      if(stale)node(text,'span','待复核','tag warn');
      if(description)note(text,description);
      if(!a.href)note(text,key);
      attachImpact(row,key,req);
      if(info || preview?.length){
        const box=node(row,'details','','traceMore');
        node(box,'summary',preview?.length?'表格节选':'备注');
        if(info)note(box,info);
        if(preview?.length){
          excerpt(box,preview);
          if(!previewed){box.open=true;previewed=true}
        }
      }
    }
    if(sheet || tables.length){
      const sources=node(body,'section','','traceSources');
      node(sources,'h3','绘图来源');
      if(sheet)add(sources,sheet.key,unique(['ExamplePlots表',sheet.sheet,sheet.range]),false,
        groups.length && !xy?null:sheet.preview);
      for(const t of tables){
        const included=t.included?.length?'纳入试样 '+t.included.join('、'):'';
        const excluded=t.excluded?.map(e=>'排除试样 '+e.specimen+'（'+e.reason+'）').join('、');
        add(sources,t.path,unique(['登记组',t.series,included,excluded]),t.outdated);
      }
    }
    const related=new Set();
    function filesBlock(name,rows,fold){
      const filtered=rows.filter(f=>!seen.has(f.key));
      if(!filtered.length)return;
      const section=node(body,fold?'details':'section','','traceSources');
      node(section,fold?'summary':'h3',name+' · '+filtered.length);
      for(const f of filtered){
        if(f.related)related.add(f.related);
        const specimen=f.specimen?'试样 '+f.specimen:'';
        const processor=f.related?'关联 '+fileName(f.related):'';
        const desc=unique([f.key===asset?'画布素材':'',f.category,f.experiment,f.sample,f.condition,specimen,processor]);
        add(section,f.key,desc,f.stale,f.preview,f.note);
      }
    }
    filesBlock('分图资料',data.files,false);
    filesBlock('关联处理表',[...related].map(key=>({key})),false);
    if(data.moreTables)note(body,'另有 '+data.moreTables+' 份绘图表，请按图号查阅。');
    if(data.more)note(body,'另有 '+data.more+' 份资料，可到资料库检索。');
    filesBlock('整图共用',data.shared,true);
    if(data.moreShared)note(body,'另有 '+data.moreShared+' 份共用资料。');
    if(asset && !seen.has(asset)){
      const section=node(body,'section','','traceSources');
      node(section,'h3','画布素材');
      add(section,asset);
    }
    if(!seen.size && !groups.length && !data.warning)note(body,'此分图尚未关联绘图数据。');
  }
  async function inspect(panel){
    if(!owner || !dialog.open)return;
    request?.abort();
    const req=request=new AbortController();
    const number=owner.number;
    title.textContent='图 '+number+panel+'　数据';
    for(const b of tabs.children){
      const match=b.dataset.panel===panel;
      b.setAttribute('aria-pressed',String(match));
      if(match)b.scrollIntoView({block:'nearest',inline:'nearest'});
    }
    body.replaceChildren();body.scrollTop=0;
    node(body,'div','正在读取绘图数据…','traceSub').setAttribute('role','status');
    try{
      const data=await query(req,'trace',{number,panel});
      if(!current(req))return;
      if(data.number!==number || data.panel!==panel)throw Error('分图已变化，请重新查看。');
      render(data,req);
    }catch(error){
      if(!current(req))return;
      body.replaceChildren();
      note(body,errorMessage(error),true);
      node(body,'button','重新读取','link').onclick=()=>inspect(panel);
    }
  }
  button.hidden=!local;
  button.onclick=()=>{
    const s=read();
    if(dialog.open || !valid(s))return;
    reset();
    owner={number:s.item.number,label:s.labels[0],generation:s.generation};
    const panels=s.item.panels;
    tabs.hidden=panels.length<=1;
    if(!tabs.hidden)for(const p of panels){
      const b=node(tabs,'button',p.label);
      b.dataset.panel=p.label;b.title=p.text;
      b.setAttribute('aria-label','查看分图 '+p.label);
      b.onclick=()=>{if(b.getAttribute('aria-pressed')!=='true')inspect(p.label)};
    }
    dialog.showModal();
    inspect(owner.label);
  };
  el('traceClose').onclick=close;
  dialog.onclose=()=>{if(!dialog.open)reset()};
  new MutationObserver(sync).observe(live,{attributes:true,attributeFilter:['data-state']});
  return {sync,close};
}
