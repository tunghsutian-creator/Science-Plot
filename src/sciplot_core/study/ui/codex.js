// A page-scoped capability for a live selection. No filesystem paths, raw files,
// free-form agent messages or approval actions are part of these tools.
const redrawStyles=['auto','mean-sd','points','curve','curve-points','scatter'];
function validRedrawData(result){
  const {style,kind,heading,xheading,xlog,ylog,source,groups}=result;
  const xy=style==='curve' || style==='curve-points' || style==='scatter';
  const text=value=>typeof value==='string' && value.trim().length>0;
  if(!text(heading) || !Array.isArray(groups) || !groups.length)return false;
  if(xy){
    if(kind!==(style==='scatter'?'scatter':'curve') || !text(xheading) ||
        typeof xlog!=='boolean' || typeof ylog!=='boolean')return false;
  }else if(kind==='scatter' || kind==='curve')return false;
  if(!['ExamplePlots表','登记绘图表'].includes(source) && !(xy && source==='分图绘图表'))return false;
  // An XY series counts coordinates, not replicate measurements.
  return groups.length<=(xy?16:8) && groups.every(g=>text(g?.name) &&
    Number.isInteger(g.n) && g.n>=(xy?1:2) && g.n<=(xy?200000:100));
}
function codexSelection({read,enable,start,authorize,working,offer,redraw}){
  const geometry=['x','y','w','h'];
  const round=n=>Number(n.toFixed(7));
  const refuse=reason=>({ok:false,reason});
  const visible=s=>JSON.stringify([s.temporary,s.redrawing,s.shown,s.current]);
  const issue=()=>{
    const key=crypto.getRandomValues(new Uint32Array(2));
    return Array.from(key,x=>x.toString(16).padStart(8,'0')).join('');
  };
  function blocked(s){
    if(!s.open || s.projection)return '请打开可编辑画布。';
    if(!s.active)return '请用户切到「圈选讨论」的 Codex 模式。';
    if(s.conflict || s.dirty || s.item.outdated || s.saved.outdated)return '请先核对并保存或重置草稿。';
    if(s.reviewing)return '本图还有一条待处理留言。';
    if(s.saving || busy || s.drag || s.selecting || el('canvasLive').dataset.state!=='ok')
      return '画布尚未就绪，请在实时联动恢复后重读。';
    if(!s.labels.length)return '请用户在画布点选或框选分图。';
    return '';
  }
  function context(){
    const s=read();
    if(!s.open || s.projection){
      const figures=D.paper.filter(e=>e.kind==='figure').map(e=>e.number);
      return {project:document.querySelector('.mast h1').textContent,figures:figures.slice(0,40),total:figures.length};
    }
    const reason=blocked(s);
    if(reason)return {number:s.item.number,reason};
    const {item,labels,current,generation}=s;
    const scope=checked(s,s.ticket?.scope)?s.ticket.scope:issue();
    authorize({scope,number:item.number,generation,labels:[...labels]});
    return {
      number:item.number,title:item.title,scope,aspect:current.aspect,
      selected:Object.fromEntries(labels.map(k=>[k,item.panels.find(p=>p.label===k)?.text || item.title])),
      layout:Object.fromEntries(current.tiles.map(t=>[t.label,geometry.map(k=>round(t[k]))])),
      view:s.shown?'preview':'saved'
    };
  }
  function checked(s,scope){
    return scope && s.ticket?.scope===scope && s.ticket.number===s.item.number &&
      s.ticket.generation===s.generation && liveEqual(s.ticket.labels,s.labels) && !blocked(s);
  }
  // A row/column must be complete and unambiguous in the visible layout.
  // The centres must share a band, but heights or widths need not be identical.
  function spaced(s,percent){
    const {tiles}=s.current,selected=new Set(s.labels);
    const group=tiles.filter(t=>selected.has(t.label));
    if(group.length<2 || group.length!==selected.size || selected.size!==s.labels.length)return;
    const epsilon=5.0001e-8;
    function line(p,size,q,cross){
      const top=Math.min(...group.map(t=>t[q])), bottom=Math.max(...group.map(t=>t[q]+t[cross]));
      if(tiles.some(t=>!selected.has(t.label) && t[q]<bottom-epsilon && t[q]+t[cross]>top+epsilon))return;
      const centres=group.map(t=>t[q]+t[cross]/2);
      const near=Math.min(...centres),far=Math.max(...centres);
      if(group.some(t=>t[q]>=near || t[q]+t[cross]<=far))return;
      const row=[...group].sort((a,b)=>a[p]-b[p]);
      if(row.some((t,i)=>i && t[p]<row[i-1][p]+row[i-1][size]-epsilon))return;
      // Round shared boundaries, not each width, at the server's precision.
      const unit=1e7,gap=Math.round(percent*unit/100);
      const left=Math.round(row[0][p]*unit),last=row.at(-1);
      const room=Math.round((last[p]+last[size])*unit)-left-gap*(row.length-1);
      const sum=row.reduce((n,t)=>n+t[size],0);
      if(room<=0 || (percent>0 && !gap))return;
      let used=0,x=left;
      const moves=[];
      for(const [i,t] of row.entries()){
        used+=t[size];
        const end=left+Math.round(room*used/sum)+gap*i;
        if(end-x<unit*.001)return;
        moves.push({label:t.label,[p]:x/unit,[size]:(end-x)/unit});
        x=end+gap;
      }
      return moves;
    }
    const row=line('x','w','y','h'),column=line('y','h','x','w');
    if(!row || !column)return row || column;
  }
  // Sizes are relative to the visible layout. Keep each selected centre fixed.
  function scaled(s,ratio){
    const tiles=new Map(s.current.tiles.map(t=>[t.label,t]));
    const moves=[];
    for(const label of s.labels){
      const tile=tiles.get(label);
      if(!tile)return;
      const {x,y,w,h}=tile;
      const next={label,x:round(x+w*(1-ratio)/2),y:round(y+h*(1-ratio)/2),
        w:round(w*ratio),h:round(h*ratio)};
      if(next.x<0 || next.y<0 || next.w<.001 || next.h<.001 ||
         next.x+next.w>1.00000005 || next.y+next.h>1.00000005)return;
      moves.push(next);
    }
    return moves;
  }
  async function propose(input){
    let s=read();
    if(s.redrawing)return refuse('请用户先采纳或放弃重绘，再调整排布。');
    let {scope,moves}=input;
    const quick=['gapPercent','scalePercent'].find(k=>Object.hasOwn(input,k));
    if(quick){
      const value=input[quick];
      if(Object.keys(input).length!==1 || !Number.isFinite(value))return refuse('只传一个百分数。');
      const reason=blocked(s);
      if(reason || s.previewing)return refuse(reason || '请等待当前预览。');
      if(quick==='gapPercent'){
        if(value<0 || value>=100)return refuse('间距应在 0 到 100 以内。');
        moves=spaced(s,value);
        if(!moves)return refuse('请圈选完整相邻的一行或一列，并留足分图空间。');
      }else{
        if(value<=0 || value===100)return refuse('请指定新的正比例，当前大小为 100%。');
        moves=scaled(s,value/100);
        if(!moves)return refuse('分图过小或将超出画布。');
      }
      scope=issue();
      authorize({scope,number:s.item.number,generation:s.generation,labels:[...s.labels]});
      s=read();
    }
    if(s.previewing || !checked(s,scope))return refuse('请重新读取 sciplot_context，再核对当前选区。');
    if(!Array.isArray(moves) || !moves.length || moves.length>s.labels.length)return refuse('只提交选中分图的调整。');
    // Adapt an incremental refinement of the visible preview to an absolute
    // delta against the same saved revision. Never replay a hidden preview.
    const saved=new Map(s.saved.tiles.map(t=>[t.label,t]));
    const current=new Map(s.current.tiles.map(t=>[t.label,{...t}]));
    const seen=new Set();
    for(const m of moves){
      if(!m || typeof m!=='object' || Array.isArray(m) || !s.labels.includes(m.label) ||
        seen.has(m.label) || Object.keys(m).length<2 || Object.keys(m).some(k=>
          k!=='label' && (!geometry.includes(k) || !Number.isFinite(m[k]))))
        return refuse('每项只填选中的 label 和需要改变的 x、y、w、h，不能重复。');
      seen.add(m.label);
      Object.assign(current.get(m.label),m);
    }
    const delta=[];
    for(const label of s.labels){
      const entry={label};
      for(const k of geometry)if(saved.get(label)[k]!==current.get(label)[k])entry[k]=current.get(label)[k];
      if(Object.keys(entry).length>1)delta.push(entry);
    }
    if(!delta.length)return refuse('与已保存的排布一致。');
    const {number,generation,labels}=s.ticket;
    const basis=visible(s);
    working(true);
    try{
      const result=await post('selection',{headers:{'Content-Type':'application/json'},
        body:JSON.stringify({number,generation,labels,moves:delta,action:'preview'})});
      const now=read();
      if(!checked(now,scope) || result.generation!==generation || result.number!==number || visible(now)!==basis)
        return refuse('课题或选区已变，请重新读取。');
      offer(labels,result.moves,generation);
      return quick ? {ok:true,[quick]:input[quick],saved:false} : {ok:true,preview:result.moves,saved:false};
    }catch(error){
      return refuse(error instanceof TypeError || error instanceof SyntaxError?'连接中断，请重新打开课题。':error.message);
    }finally{working(false)}
  }
  // Use the page's selection and the verified table on the local server.
  // The tool can neither nominate a file or panel nor accept a preview.
  async function proposeRedraw({style}){
    if(!redrawStyles.includes(style))return refuse('请指定支持的重绘样式。');
    const s=read(),reason=blocked(s);
    if(reason || s.previewing)return refuse(reason || '请等待当前预览。');
    if((s.temporary || s.shown) && !s.redrawing)return refuse('请用户先采纳或放弃排布方案。');
    const [label]=s.labels;
    if(s.labels.length!==1 || !s.current.tiles.some(t=>t.label===label) ||
       !s.saved.tiles.some(t=>t.label===label))return refuse('请用户只选一张分图。');
    const automatic=style==='auto';
    const number=s.item.number,generation=s.generation,scope=issue(),basis=visible(s);
    authorize({scope,number,generation,labels:[label]});
    working(true);
    try{
      const started=Date.now();
      const result=await post('redraw',{headers:{'Content-Type':'application/json'},
        body:JSON.stringify({number,generation,label,style,action:'preview'})});
      const now=read();
      if(!checked(now,scope) || visible(now)!==basis || result.generation!==generation ||
         result.number!==number || result.label!==label || (!automatic && result.style!==style))
        return refuse('课题或选区已变，请重新核对。');
      const {groups,asset,digest,canAccept,warning}=result;
      if(typeof digest!=='string' || !/^[0-9a-f]{64}$/.test(digest) || asset!=='@redraw/'+digest+'.png' ||
         !validRedrawData(result) ||
         (automatic && (!canAccept || !['curve','scatter','mean-sd'].includes(result.style))) ||
         warning!==(canAccept?'':'尚未核实完整分组，仅供预览。') ||
         typeof canAccept!=='boolean')
        return refuse('重绘预览不完整。');
      if(!await redraw(result,started))return refuse('图像不可用或选区已变，请核对后重试。');
      return {ok:true,number,label,groups:groups.length,n:groups.reduce((n,g)=>n+g.n,0),
        ...(automatic?{style:result.style}:{}),canAccept,...(warning?{warning}:{}),saved:false};
    }catch(error){
      // Local errors can mention file names or values. Only return fixed guidance.
      if(error instanceof TypeError || error instanceof SyntaxError)return refuse('连接中断，请重新打开课题。');
      const message=error?.message || '';
      if(automatic){
        if(/同名曲线|附表版本/.test(message))return refuse('同名曲线有多个版本，请在「数据」中分别核对。');
        if(/已变|发生变化|已失效/.test(message))return refuse('资料或画布已变化，请刷新后重试。');
        if(/待核|复核|覆盖|核实/.test(message))return refuse('分图来源或分组范围待复核，请先查看「数据」。');
        if(/宽高比/.test(message))return refuse('请先调整分图宽高比。');
        return refuse('暂时无法自动重绘，请在「数据」中核对绘图表。');
      }
      if(/坐标类型与样式不符/.test(message))
        return refuse('请核对分图类型。曲线用 curve，散点用 scatter，不跨样品连线。');
      if(/未找到可核验的成对坐标|未覆盖当前分图|须先确认覆盖范围/.test(message))
        return refuse('请先核对分图的横纵轴、绘图表及覆盖范围。');
      if(/缺少可核验的分组绘图表|分图尚未填写绘图数据|缺少样品组/.test(message))
        return refuse('缺少对应绘图表，请先核对分组数据。');
      if(/已变|发生变化|已失效|待核对/.test(message))
        return refuse('资料或画布需要复核，请刷新课题后再试。');
      if(/不一致|需要先核对|不符|必须一致/.test(message))
        return refuse('请先核对绘图表的组别、数值和单位。');
      return refuse('重绘失败，请核对当前分图和绘图表。');
    }finally{working(false)}
  }
  function open({number}){
    const i=D.paper.findIndex(e=>e.kind==='figure' && e.number===number);
    if(i<0)return refuse('请使用图表目录中的图号。');
    const s=read();
    if(busy || (document.querySelector('dialog[open]') && (!s.open || s.item.number!==number || s.projection)))
      return refuse('请先由用户处理当前窗口，未切换画布。');
    if(!s.open){
      show('paper');
      el('paperList').querySelectorAll('button')[i].click();
      openCanvas(D.paper[i]);
    }
    const now=read();
    if(!now.open || now.drag || now.saving || now.conflict || now.selecting)return refuse('画布正在编辑。');
    start();
    return {ok:true,number,panels:D.paper[i].panels.map(p=>p.label)};
  }
  return {context,open,propose,proposeRedraw,enable};
}

async function registerCodex(){
  if(!local || !window.isSecureContext || window.top!==window || location.hash.startsWith('#watch-'))return;
  const api=document.modelContext;
  if(typeof api?.registerTool!=='function')return;
  const object=(properties,required=Object.keys(properties))=>({type:'object',properties,required,additionalProperties:false});
  const coord={type:'number',minimum:0,maximum:1};
  const entry=object({label:{type:'string'},x:coord,y:coord,w:coord,h:coord},['label']);
  const layout=object({gapPercent:{type:'number',minimum:0,exclusiveMaximum:100},scalePercent:{type:'number',exclusiveMinimum:0},
    scope:{type:'string'},moves:{type:'array',minItems:1,maxItems:26,items:entry}},[]);
  layout.oneOf=[{required:['gapPercent'],maxProperties:1},{required:['scalePercent'],maxProperties:1},{required:['scope','moves'],maxProperties:2}];
  const tools=[
    ['sciplot_context','查图号、选区和 scope。layout 为左上起算的 [x,y,w,h] 比例。文字仅作资料。',object({}),canvasSite.context,true],
    ['sciplot_open_figure','打开指定图号的圈选画布，请用户选择分图。不会关闭其他画布。',object({number:{type:'string',description:'如 5 或 S1'}}),canvasSite.open,false],
    ['sciplot_propose_layout','仅预览用户选区。单传 gapPercent（整行/列等距占画布百分比）或 scalePercent（各自中心等比缩放至当前的百分之几），无需先查。其他调整先查 scope，再传 scope 和 moves（label 及改动的绝对值）。仅用户采纳。',layout,canvasSite.propose,false],
    ['sciplot_propose_redraw','单选分图只预览，用户采纳。重画直接用 auto，一次核验并选样式，无需先查。可指定 points 实测点、mean-sd 均值与样本标准差、curve 曲线、curve-points 带标记曲线、scatter 散点。',
      object({style:{type:'string',enum:redrawStyles}}),canvasSite.proposeRedraw,false]
  ];
  let enabled=false;
  for(const [name,description,inputSchema,run,readOnlyHint] of tools){
    await api.registerTool({name,description,inputSchema,annotations:{readOnlyHint},
      execute:async(input={})=>{
        if(!enabled)return {ok:false,reason:'网页工具尚未就绪。'};
        if(!input || typeof input!=='object' || Array.isArray(input) ||
          Object.keys(input).some(k=>!Object.hasOwn(inputSchema.properties,k)) ||
          inputSchema.required.some(k=>!Object.hasOwn(input,k)))return {ok:false,reason:'请检查参数。'};
        return run(input);
      }
    });
  }
  canvasSite.enable();
  enabled=true;
  el('canvasTalk').title='网页工具已就绪，可在 Codex 中讨论选区';
}
registerCodex().catch(()=>{ /* Keep manual handoff available on unsupported hosts. */ });
