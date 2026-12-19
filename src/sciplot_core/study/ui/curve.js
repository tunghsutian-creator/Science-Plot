function linePlot(host,data){
 const points=data.points,xs=points.map(p=>p[0]),ys=points.map(p=>p[1]);
 const fmt=new Intl.NumberFormat('zh-CN',{maximumSignificantDigits:7,useGrouping:false});
 function ticks(values,goal){
   const low=Math.min(...values),high=Math.max(...values);
   let a=low,b=high;
   if(a===b){a-=Math.abs(a)*.08||1;b+=Math.abs(b)*.08||1}
   const d=(b-a)/goal,k=10**Math.floor(Math.log10(d));
   const step=k*([1,2,2.5,5,10].find(n=>n>=d/k)||10);
   if(!Number.isFinite(step)||step<=0)return null;
   const first=Math.floor(a/step+.025),last=Math.ceil(b/step-.025);
   const ticks=Array.from({length:Math.min(18,last-first+1)},(_,i)=>(i+first)*step);
   return {ticks,min:Math.min(first*step,a),max:Math.max(last*step,b)};
 }
 const pad=4;
 function render(){
   const w=host.clientWidth,h=host.clientHeight;
   if(w<60||h<70)return;
   host.replaceChildren();
   const narrow=w<445,fs=narrow?11:w<630?13:15;
   const x=ticks(xs,narrow?5:8), y=ticks(ys,narrow?4:6);
   if(!x||!y){node(host,'p','请在工程中查看完整数值。','minor');return}
   const margin=Math.max(narrow?43:60,Math.max(...y.ticks.map(v=>fmt.format(v).length))*(fs*.58)+fs*2.7);
   const left=Math.min(w*.34,margin),right=w-fs*1.6,top=fs*.75,bottom=h-fs*3.4;
   const mapX=v=>left+pad+(v-x.min)/(x.max-x.min)*(right-left-pad*2);
   const mapY=v=>bottom-pad-(v-y.min)/(y.max-y.min)*(bottom-top-2*pad);
   const chart=svg(host,'svg',{viewBox:[0,0,w,h].join(' '),role:'img','aria-label':data.x+' · '+data.y+'，'+points.length+' 个采样点'});
   const line=(x1,y1,x2,y2,stroke,width=1)=>svg(chart,'line',{x1,y1,x2,y2,stroke,'stroke-width':width});
   const ink='#25322e',grid='rgba(49,65,58,.15)';
   function label(tx,ty,value,align='middle',rot=false){
     const n=svg(chart,'text',{x:tx,y:ty,fill:ink,'text-anchor':align,'font-size':fs,'dominant-baseline':'central'});
     if(rot)n.setAttribute('transform','rotate(-90 '+tx+' '+ty+')');
     n.textContent=value;
     return n
   }
   for(const v of x.ticks){
     const px=mapX(v);
     line(px,top+pad,px,bottom-pad,grid);line(px,bottom-pad,px,bottom-pad+5,ink);
     label(px,bottom+fs*.88,fmt.format(v))
   }
   for(const v of y.ticks){
     const py=mapY(v);
     line(left+pad,py,right-pad,py,grid);line(left+pad-5,py,left+pad,py,ink);
     label(left-6,py,fmt.format(v),'end')
   }
   line(left+pad,top+pad,left+pad,bottom-pad,ink,1.2);
   line(left+pad,bottom-pad,right-pad,bottom-pad,ink,1.2);
   const shorten=(s)=>s.replace(/^Tensile strain \(displacement\) \(%\)$/i,'位移应变 (%)').replace(/^Tensile stress \(MPa\)$/i,'拉伸应力 (MPa)').replace(/^Tensile strain \(%\)$/i,'拉伸应变 (%)');
   const yt=label(fs*.8,(top+bottom)/2,shorten(data.y),'middle',true);
   const xt=label((left+right)/2,h-fs*.78,shorten(data.x));
   for(const [txt,len] of [[yt,bottom-top+fs],[xt,right-left]])if(txt.getComputedTextLength()>len)txt.setAttribute('font-size',Math.max(8,fs*len/txt.getComputedTextLength()));
   const path=points.map(([a,b],i)=>(i?'L':'M')+mapX(a).toFixed(3)+' '+mapY(b).toFixed(3)).join(' ');
   svg(chart,'path',{d:path,fill:'none',stroke:'#11694f','stroke-width':narrow?2:2.7,'stroke-linecap':'round','stroke-linejoin':'round'});
   const dot=svg(chart,'circle',{visibility:'hidden',cx:0,cy:0,r:4.7,fill:'#095138',stroke:'white','stroke-width':2});
   const hint=node(host,'div','','chartTip');hint.hidden=true;
   chart.onpointermove=e=>{
     const box=chart.getBoundingClientRect(),cx=e.clientX-box.left,cy=e.clientY-box.top;
     let distance=Infinity,index=0;
     for(let i=0;i<points.length;i++){
       const d=(mapX(xs[i])-cx)**2+(mapY(ys[i])-cy)**2;
       if(d<distance){index=i;distance=d}
     }
     const px=mapX(xs[index]),py=mapY(ys[index]);
     dot.setAttribute('visibility','visible');dot.setAttribute('cx',px);dot.setAttribute('cy',py);
     hint.textContent='第 '+(index+1)+' 点\n'+shorten(data.x)+'  '+fmt.format(xs[index])+'\n'+shorten(data.y)+'  '+fmt.format(ys[index]);
     hint.hidden=false;
     hint.style.left=Math.max(0,px+hint.offsetWidth+14<w?px+12:px-hint.offsetWidth-12)+'px';
     hint.style.top=Math.max(0,Math.min(py-hint.offsetHeight/2,h-hint.offsetHeight))+'px';
   };
   chart.onpointerleave=()=>{hint.hidden=true;dot.setAttribute('cx',-30)};
 }
 new ResizeObserver(render).observe(host);render();
}
function go(host,tab,title,cls='link'){
 const b=node(host,'button',title,cls);b.onclick=()=>show(tab);return b;
}
function home(){
 const box=el('focus'),record=plot?memo.get(plot.receipt):null;
 const latest=archive.find(h=>h.relay?.workdir&&h.relay.status!=='abandoned');
 const state=record?.relay?.status;
 const outdated=record?.outdated;
 const work=D.active;
 const header=node(box,'div','','row');
 const title=node(header,'h2','');
 if(queue.length&&local){
    const cue=node(el('target').querySelector('.callout'),'button',queue.length+' 份待整理','inboxCue');
    cue.onclick=e=>{e.stopPropagation();show('incoming')};
 }
 const pdf=plot&&artifacts.find(f=>f.path===plot.pdf);
 const question=el('question');
 const warning=Object.values(topics).some(t=>t.stale.length);
 if(work||warning){
   const alert=el('alert');alert.hidden=false;
   const draft=work?'正在处理「'+work.topic+'」　'+work.goal:'';
   alert.textContent=[draft,warning?'部分来源有变化，请先复核。':'',queue.length?queue.length+' 份新资料待整理':''].filter(Boolean).join('　·　');
   go(alert,queue.length?'incoming':'tasks',queue.length?'打开收件箱':'查看研究记录');
 }
 if(plot&&record){
   const pretty=record.caption;
   const identifier=plot.label||plot.name;
   title.textContent=plot.topic+' · '+(pretty?.title||identifier.replaceAll('_',' '));
   if(outdated)node(title,'span','历史图 · 待核','tag warn');
   else if(state==='paused')node(title,'span','已暂停','tag');
   const button=go(header,'archive','');icon(button,'open');button.setAttribute('aria-label','查看成果归档');
   const info=pretty?.description||record.relay?.goal?.split(/[。，]/)[0]||plot.x+' × '+plot.y;
   node(box,'p',info,'sub');
   linePlot(node(box,'div','','chart'),plot);
   const foot=node(box,'div','','figFoot');
   node(foot,'span',plot.points.length.toLocaleString('en-US')+' 个数据点');
   const figures=new Set(plotData.filter(r=>r.receipt===plot.receipt).map(r=>r.figure));
   if(figures.size){
     const b=node(foot,'button','绘图数据','link');
     b.onclick=()=>{
       el('plotQuery').value=figures.size===1?'图 '+[...figures][0]:'';
       listTables();show('plot-data');
     };
   }
   if(url(pdf?.location)){
     const a=link(foot,local?'下载复核图':'查看复核图',pdf.location,'link');
     icon(a,'open')
   }else go(foot,'archive','查看归档 →');
 }else{
   title.textContent=latest?latest.topic+' · 近期进展':queue.length?'新资料已就绪':'开始你的课题';
   box.classList.add('welcome');
   if(latest)node(box,'p',latest.outdated?'来源发生变化，查看历史回执前请先复核。':latest.summary,'intro');
   else if(queue.length){
     const first=queue[0], hint=first.hint;
     node(box,'h3',first.key.split('/').pop(),'intro');
     if(hint?.experiment)node(box,'p','可能是'+hint.experiment+'数据','sub');
     if(hint?.columns?.length)node(box,'p',hint.columns.join('　/　'),'sub');
   }else{
     box.hidden=true;
     box.closest('.dashboard').classList.add('emptyProject');
   }
   if(latest?.next&&!latest.outdated)node(box,'p','下一步　'+latest.next,'sub');
   if(latest||queue.length)go(box,latest?'archive':'incoming',latest?'查看归档 →':'打开收件箱 →');
 }
 const items=Object.values(decisions).flat();
 const issue=items.find(i=>i.state==='open');
 const paused=latest?.relay.status==='paused'&&!latest.outdated;
 question.hidden=!issue&&!warning&&!paused;
 if(paused&&!issue)question.onclick=()=>show('archive');
 node(question,'span',issue?'待确认':warning?'来源待核':paused?'下一步':'研究记录','tag '+(issue||warning?'warn':''));
 node(question,'p',issue?.text?.replace(/^待核\s*/, '').replace(/上述(\d+件)/g,'$1')||(warning?'请先核对有变化的来源':paused?latest.next:'查看主题摘要与研究决策'));
 icon(question,'next');
 const recent=el('recent');
 const unique=new Set();
 const sorted=artifacts.filter(f=>{
   if(f.source.relay?.status==='abandoned'||(f.sha256&&unique.has(f.sha256)))return false;
   if(f.sha256)unique.add(f.sha256);
   return true;
 });
 const groups=[/\.pdf$/i,/\.sciplot$/i,/\.(csv|xlsx?|tsv)$/i];
 const selected=[...new Set([...groups.map(g=>sorted.find(f=>g.test(f.path))),...sorted].filter(Boolean))].slice(0,3);
 for(const r of selected){
   const name=r.path.split('/').pop();
   const caption=r.source.caption;
   const display=caption&&r.path===plot?.pdf?caption.title+'.pdf':
      caption&&r.path===plot?.project?caption.title+' · 工程.sciplot':name;
   rowFile(recent,r,'',display);
 }
 if(!selected.length)recent.parentElement.hidden=true;
}
