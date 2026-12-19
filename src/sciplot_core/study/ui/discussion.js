// A discussion references a saved layout. A proposed layout is only a view,
// never a mutable draft, and is never included in a normal save or export.
function canvasDiscussion(board,boxes,read,write,onView,drain,readImage,onScope=()=>{}) {
  const pane=el('talkPane'), edit=el('canvasEdit'), talk=el('canvasTalk');
  const input=el('talkInput'), choices=el('talkChoices'), scope=el('talkScope');
  const ask=el('talkAsk'), accept=el('talkAccept'), dismiss=el('talkDismiss'), bridge=el('talkBridge');
  const feedback=el('talkFeedback'), state=el('talkState'), hint=el('talkHint');
  const before=el('talkBefore'), after=el('talkAfter');
  const log=el('talkThread'), past=el('talkHistory');
  const names={pending:'等待回复',proposed:'方案待确认',answered:'已回复',accepted:'已采纳',dismissed:'已结束'};
  let active=false,shown=false,thread=null,choice=null,originalScope;
  let ready=false,manual=false,ticket=null,previewing=false;
  const switcher=el('codexSwitch'), card=el('codexTools');
  const temporary=()=>!!thread?.sitePreview;
  const live=el('canvasLive');
  // Both variants came from a single verified dataset. Keep their pictures
  // and save tickets together, scoped to this preview only.
  const points=el('talkPoints'),quick=el('talkRedraw');
  let localAttempt=null;
  let panel=null,styleCaption=null;
  const redrawing=()=>temporary() && !!thread.redraw;
  const validImage=p=>typeof p?.digest==='string' && /^[0-9a-f]{64}$/.test(p.digest) &&
    p.asset==='@redraw/'+p.digest+'.png';
  function releasePanel(){
    if(panel)for(const slot of panel.slots.values())slot.bitmap?.close();
    panel=styleCaption=null;
  }
  function panelCurrent(){
    const s=read();
    return panel && s.open && s.generation===thread.generation && !s.conflict && !s.dirty &&
      s.item.number===thread.redraw.number && liveEqual(marquee.get(),thread.labels);
  }
  function panelReady(){
    return shown && panelCurrent() && !panel.pending && !panel.failed &&
      panel.painted===thread.redraw.asset && thread.redraw.canAccept===true &&
      !thread.redraw.warning && live.dataset.state==='ok';
  }
  function painted(layout){
    if(!shown || !redrawing() || !panel || panel.painted===thread.redraw.asset)return;
    if(layout.tiles.some(t=>t.label===thread.redraw.label && t.asset===thread.redraw.asset)){
      panel.painted=thread.redraw.asset;
      if(panel.started && styleCaption){
        // Stop at the first actual canvas paint, not the JSON reply.
        styleCaption.title='本机首次绘制用时 '+Math.max(0,Date.now()-panel.started)+' 毫秒';
        panel.started=null;
      }
      sync();
    }
  }
  const styles={points:'实测点','mean-sd':'均值 ± SD',curve:'曲线','curve-points':'曲线＋标记',scatter:'散点'};
  const styleText=style=>style==='mean-sd'?'实测点与均值 ± 样本 SD':styles[style];
  function switchPanel(style){
    if(!active || !panelCurrent() || read().saving || live.dataset.state!=='ok')return;
    const slot=panel.slots.get(style);
    if(style!=='original' && !slot)return;
    invalidate();notice();
    panel.failed=false;
    panel.pending=null;
    if(slot && !slot.bitmap){
      panel.pending=style;
      sync();
      void warm(panel,slot);
      return;
    }
    choice=!!slot;
    if(slot)thread.redraw=slot.preview;
    panel.painted=null;
    sync();onView();
  }
  async function warm(owner,slot){
    if(slot.loading || slot.bitmap)return;
    slot.loading=true;
    let bitmap;
    try{bitmap=await readImage(slot.preview.asset)}
    catch{
      if(panel===owner && owner.pending===slot.preview.style){
        owner.pending=null;owner.failed=true;
        sync();notice('样式未载入，已保留当前图。请重新选择。',true);
      }
      return;
    }finally{slot.loading=false}
    if(panel!==owner || !panelCurrent()){bitmap.close();return}
    slot.bitmap=bitmap;
    // A late preload must never replace a user's newer choice.
    if(owner.pending===slot.preview.style){
      owner.pending=null;
      if(active && live.dataset.state==='ok')switchPanel(slot.preview.style);
      else sync();
    }
  }
  function panelAssets(){
    if(!panel)return [];
    const original=read().draft.tiles.find(t=>t.label===thread.redraw.label)?.asset;
    return [...Array.from(panel.slots.values(),s=>s.preview.asset),original].filter(Boolean);
  }
  const available=()=>!manual && !input.value.trim();
  const direct=()=>ready && available();
  const invalidate=()=>{ticket=null;localAttempt=null};
  new MutationObserver(changes=>{
    if(!read().open)return;
    // A disconnect followed by a reconnect in one turn still invalidates the old reply.
    if(live.dataset.state!=='ok' || changes.some(m=>m.oldValue==='wait')){
      invalidate();
      if(panel)panel.pending=null;
    }
    if(active)sync();
  }).observe(live,{attributes:true,attributeOldValue:true,attributeFilter:['data-state']});
  const marquee=canvasMarquee(board,boxes,()=>{invalidate();notice();sync();drain()});
  const pending=()=>thread?.status==='pending';
  const proposed=()=>thread?.status==='proposed';
  const reviewing=()=>pending() || proposed();
  const labelText=labels=>labels.map(v=>v||'整图').join('、');
  function notice(text='',error=false){
    feedback.hidden=!text;
    feedback.textContent=text;
    feedback.classList.toggle('error',error);
  }
  function turn(host,row,old=false){
    const block=node(host,'div','','talkTurn');
    if(row.sitePreview && row.redraw){
      const {number,label,heading,source,groups,style,kind,xheading,xlog,ylog}=row.redraw;
      const xy=kind==='curve' || kind==='scatter';
      const head=node(block,'strong','图 '+number+label,'sitePreview');
      styleCaption=node(head,'small',styleText(style));
      if(xy){
        for(const [axis,measure,log] of [['X',xheading,xlog],['Y',heading,ylog]]){
          const line=node(block,'div','','panelAxis');
          node(line,'span',axis);
          node(line,'span',measure);
          node(line,'span',log?'对数':'线性');
        }
      }else node(block,'div',heading,'panelMeasure');
      const total=groups.reduce((count,g)=>count+g.n,0);
      const details=node(block,'details','','panelSeries');
      if(xy){
        node(details,'summary',groups.length+(kind==='curve'?' 条曲线':' 组散点')+' · '+total.toLocaleString('zh-CN')+' 点');
        node(details,'div',source,'panelSource');
      }else node(details,'summary',source+' · '+groups.length+' 组 · '+total+' 点');
      for(const [index,group] of groups.entries()){
        const line=node(details,'div','','talkRow');
        node(line,'span',(index+1)+'　'+group.name);
        node(line,'span',xy?group.n.toLocaleString('zh-CN')+' 点':'n = '+group.n);
      }
      return;
    }
    if(row.sitePreview){
      const head=node(block,'strong','排布预览','sitePreview');
      node(head,'small',labelText(row.labels)+'　·　未保存');
    }else{
      node(block,'strong',labelText(row.labels)+'　·　'+(old?names[row.status]:'你'));
      node(block,'p',row.text,'talkQuestion');
    }
    if(row.reply){
      node(block,'strong','AI','talkAI');
      node(block,'p',row.reply);
    }
    if(!old && proposed() && !row.stale){
      const {saved}=read();
      const percent=n=>+(100*n).toFixed(2)+'%';
      const table=node(block,'div','','talkChanges');
      for(const change of row.moves){
        const tile=saved.tiles.find(t=>t.label===change.label);
        if(!tile)continue;
        const diff=[];
        for(const [k,name] of Object.entries({x:'左',y:'上',w:'宽',h:'高'})){
          if(k in change && change[k]!==tile[k])diff.push(name+' '+percent(tile[k])+' → '+percent(change[k]));
        }
        if(diff.length)node(table,'div',(change.label||'整图')+'　'+diff.join('　'));
      }
    }
  }
  function render(){
    log.replaceChildren();
    const history=past.querySelector('div');
    history.replaceChildren();
    past.hidden=!thread?.history?.length;
    past.open=false;
    for(const entry of thread?.history||[])turn(history,entry,true);
    if(thread && (!direct() || reviewing()))turn(log,thread);
    if(direct() && thread && !reviewing()){
      past.hidden=false;turn(history,thread,true);
    }
    el('talkHeading').textContent=thread && !direct()?'继续讨论':'分图';
    el('talkFlow').scrollTop=0;
  }
  function scopeChanged(){
    const labels=marquee.get();
    onScope();
    for(const b of choices.children)b.setAttribute('aria-pressed',String(labels.includes(b.dataset.label)));
    scope.textContent=labels.length?'已选 '+labelText(labels):'点选或框选';
    el('codexScope').textContent=scope.textContent;
    const {saving,dirty,conflict,item,projection}=read();
    quick.hidden=!active || !available() || !local || !!projection || reviewing() ||
      labels.length!==1 || dirty || !!conflict || !!item.canvas.outdated || !!item.outdated;
    quick.disabled=quick.hidden || saving || previewing || live.dataset.state!=='ok';
    quick.setAttribute('aria-busy',String(previewing));
    quick.textContent=previewing?'绘制中…':'预览重绘';
    ask.disabled=!local || saving || conflict || dirty || item.canvas.outdated || item.outdated ||
      !labels.length || !input.value.trim() || reviewing();
  }
  function sync(){
    const {saving,dirty,conflict,item,projection}=read();
    const locked=!!conflict || saving || !local;
    const outdated=item.canvas.outdated || item.outdated || (reviewing() && thread.stale);
    const blocked=locked || outdated || dirty;
    talk.disabled=edit.disabled=saving || !!projection || marquee.dragging();
    talk.dataset.note=thread?.status||'';
    talk.title=thread?names[thread.status]:'框选分图，和 AI 讨论';
    const canShow=active && proposed() && !dirty && !outdated && !conflict;
    const wasShown=shown;
    shown=!!canShow && choice!==false;
    if(wasShown!==shown)onView();
    el('talkCompare').hidden=!canShow;
    before.setAttribute('aria-pressed',String(!shown));
    const onMiddle=shown && redrawing() && thread.redraw.style===panel?.middle;
    points.hidden=!panel?.middle;
    points.textContent=styles[panel?.middle] || styles.points;
    points.setAttribute('aria-pressed',String(onMiddle));
    after.setAttribute('aria-pressed',String(shown && !onMiddle));
    if(panel && !shown)panel.painted=null;
    if(styleCaption && redrawing())styleCaption.textContent=shown?styleText(thread.redraw.style):'原图';
    before.disabled=points.disabled=after.disabled=saving || (redrawing() && live.dataset.state!=='ok');
    points.setAttribute('aria-busy',String(!!panel?.pending && panel.pending===panel.middle));
    after.setAttribute('aria-busy',String(!!panel?.pending && panel.pending===panel.last));
    board.inert=active && (reviewing() || !!conflict || saving);
    if(!active)return;
    marquee.active(true);
    state.textContent=reviewing() && !temporary()?names[thread.status]:'';
    el('talkCompose').hidden=reviewing();
    el('talkBox').hidden=reviewing() || direct();
    card.hidden=!direct() || reviewing() || blocked;
    switcher.hidden=!ready || reviewing() || !!input.value.trim() || saving;
    switcher.title=direct()?'改用留言':'回到 Codex 圈选';
    switcher.setAttribute('aria-label',switcher.title);
    switcher.textContent=direct()?'•••':switcher.title;
    before.textContent=redrawing()?'原图':'原排布';
    after.textContent=redrawing()?styles[panel.last]:temporary()?'新排布':'AI 方案';
    input.disabled=saving || !local;
    accept.hidden=!proposed();
    accept.disabled=!!blocked || previewing || (redrawing() && !panelReady());
    dismiss.hidden=!reviewing();
    dismiss.disabled=locked;
    dismiss.textContent=proposed()?'放弃方案':'撤回问题';
    bridge.hidden=proposed() || !local || !!outdated || (direct() && !pending());
    bridge.disabled=locked;
    bridge.textContent=pending()?'复制给 AI':'复制等待指令';
    el('talkActions').hidden=dismiss.hidden && accept.hidden && bridge.hidden;
    el('talkActions').classList.toggle('solo',!reviewing());
    const warning=redrawing() && thread.redraw.warning;
    hint.classList.toggle('panelWarning',!!warning);
    hint.hidden=direct() && !reviewing() && !blocked;
    hint.textContent=!local?'离线快照。请从本机工作台打开课题。':
      conflict?'请先处理画布冲突。':
      outdated?(reviewing()?'原排布或依据已变，请结束本轮并重新核对。':'请先核对提纲和素材，再保存草稿。'):
      dirty?'请切回参考图，保存或重置排布后再继续。':
      pending()?'已记录。可复制给 Codex 继续。':
      redrawing() && live.dataset.state!=='ok'?'等待重新连接…':
      warning?warning:
      panel?.pending?'正在载入样式…':
      redrawing() && !shown?'选择重绘样式后可采纳。':
      redrawing() && thread.redraw.style==='curve-points'?'曲线保留全部点，密集时仅标部分点。':
      temporary()?'关闭画布将放弃预览。':
      proposed()?'采纳后更新草稿。':
      '提交后可复制给 Codex。';
    scopeChanged();
  }
  function mode(value){
    invalidate();
    active=value;
    if(!active && panel)panel.pending=null;
    el('canvasDialog').classList.toggle('discussing',value);
    pane.hidden=state.hidden=!value;
    el('canvasRefArea').hidden=el('canvasReference').hidden=value;
    talk.setAttribute('aria-pressed',String(value));
    edit.setAttribute('aria-pressed',String(!value));
    marquee.active(value);
    sync();onView();
  }
  function receive(next){
    if(temporary()){
      if(thread.generation===read().generation && !read().conflict){sync();return}
      releasePanel();
      thread=null;choice=null;invalidate();
      render();sync();onView();
      notice('排布或课题版本已更新，旧预览已撤下。请在 Codex 中重新读取选区。',true);
    }
    if(liveEqual(thread,next||null)){sync();return}
    invalidate();
    const old=thread;
    thread=next||null;
    if(thread?.id!==old?.id || old?.status!==thread?.status)choice=null;
    if(reviewing()){
      if(!originalScope)originalScope=marquee.get();
      marquee.set(thread.labels);
    }else if(originalScope){
      marquee.set(originalScope);originalScope=null;
    }
    notice();render();sync();onView();
  }
  function open(){
    const {item,draft}=read();
    input.value='';manual=false;
    choices.replaceChildren();
    for(const tile of draft.tiles){
      const b=node(choices,'button','','talkChip');
      b.dataset.label=tile.label;
      const desc=item.panels.find(p=>p.label===tile.label)?.text||item.title;
      node(b,'span',tile.label||'整图');
      node(b,'span',desc);
      b.title=desc;
      b.onclick=()=>{
        invalidate();notice();
        const labels=marquee.get();
        marquee.set(labels.includes(tile.label)?labels.filter(v=>v!==tile.label):labels.concat(tile.label));
        scopeChanged();
      };
    }
    thread=item.discussion||null;
    // A previous conversation must never supply an implicit Codex selection.
    if(reviewing()){originalScope=[];marquee.set(thread.labels)}
    notice();render();mode(false);
  }
  function close(){
    releasePanel();
    invalidate();marquee.clear();
    board.inert=false;
    active=shown=false;
    thread=choice=originalScope=null;
    input.value='';
  }
  function display(draft){
    if(!shown)return draft;
    if(redrawing()){
      const {asset,label}=thread.redraw;
      return {...draft,tiles:draft.tiles.map(t=>t.label===label?{...t,asset,crop:[0,0,1,1]}:t)};
    }
    return {...draft,tiles:draft.tiles.map(t=>({...t,...thread.moves.find(m=>m.label===t.label)}))};
  }
  async function submit(action){
    if(marquee.dragging())return;
    notice();
    if(temporary()){
      if(action==='dismiss'){
        releasePanel();invalidate();thread=read().item.discussion||null;choice=null;
        render();sync();onView();notice('已放弃预览，草稿未变。');
      }else if(action==='accept' && !previewing && thread.generation===read().generation){
        try{
          if(redrawing()){
            if(accept.disabled || !panelReady())return;
            const {label,style,digest}=thread.redraw;
            await write({action,label,style,digest},'redraw');
            notice('重绘已保存。');
          }else{
            await write({action,labels:thread.labels,moves:thread.moves},'selection');
            notice('新排布已保存。');
          }
        }catch(error){notice(error.message,true)}
      }
      return;
    }
    const data=action==='ask'?{labels:marquee.get(),text:input.value.trim()}:{id:thread.id};
    try{
      await write({action,...data});
      if(action==='ask'){input.value='';originalScope=null}
      sync();
      if(action==='accept')notice('已保存新排布，可切回参考图继续编辑。');
    }catch(error){
      notice(error instanceof TypeError || error instanceof SyntaxError?
        '未收到确认。请等实时联动恢复后核对讨论记录。':error.message,true);
    }
  }
  ask.onclick=()=>submit('ask');
  accept.onclick=()=>submit('accept');
  dismiss.onclick=()=>submit('dismiss');
  bridge.onclick=async()=>{
    const query={op:'discuss',number:read().item.number,...(pending()?{id:thread.id}:{wait:120})};
    const text='本机 SciPlot 画布讨论。运行下列命令，标准输入传一条 JSON。\n'+
      el('command').textContent+' --request -\n'+JSON.stringify(query)+'\n'+
      '仅在 pending 且未过期时，用同一命令按 reply_format 回复。超时即停。只建议选中的分图，不要采纳或直接改图。原件只读。';
    const id=thread?.id;
    try{
      await navigator.clipboard.writeText(text);
      if(thread?.id===id)notice('已复制，请粘贴到可读取本机课题的 AI 窗口。');
    }catch{window.prompt('请手动复制',text)}
  };
  input.oninput=()=>{invalidate();notice();sync()};
  switcher.onclick=()=>{
    invalidate();manual=!manual;notice();render();sync();
    if(manual)input.focus();
  };
  input.onkeydown=e=>{
    if((e.metaKey||e.ctrlKey) && e.key==='Enter' && !e.isComposing){e.preventDefault();ask.click()}
  };
  talk.onclick=()=>mode(true);
  edit.onclick=()=>mode(false);
  before.onclick=points.onclick=after.onclick=e=>{
    if(read().saving)return;
    if(redrawing()){
      const button=e.currentTarget;
      switchPanel(button===before?'original':button===points?panel.middle:panel.last);
    }else{invalidate();choice=e.currentTarget===after;sync();onView()}
  };
  async function redraw(result,started){
    // Decode separately, retaining the last visible picture until the new one is ready.
    const currentScope=ticket?.scope;
    const {generation,number,label,asset,alternate,...rest}=result;
    function matches(){
      const s=read();
      return currentScope && ticket?.scope===currentScope && s.open && active && available() &&
        s.item.number===number && s.generation===generation && !s.projection && !s.conflict &&
        !s.dirty && !s.saving && !busy && !s.drag && !s.item.outdated && !s.saved.outdated &&
        (!reviewing() || redrawing()) && live.dataset.state==='ok' &&
        !marquee.dragging() && liveEqual(marquee.get(),[label]);
    }
    if(!matches() || !validImage(result))return false;
    let bitmap;
    try{bitmap=await readImage(asset)}
    catch{
      if(matches())notice('重绘图像载入失败，已保留当前版本。',true);
      return false;
    }
    if(!matches()){bitmap.close();return false}
    invalidate();releasePanel();
    const primary={generation,number,label,asset,...rest};
    const slots=new Map([[primary.style,{preview:primary,bitmap}]]);
    // Never pair a scatter plot with a line, or a series with replicate statistics.
    const pair=[['points','mean-sd'],['curve','curve-points']].find(p=>p.includes(primary.style));
    const other=pair?.find(s=>s!==primary.style);
    if(other && validImage(alternate) && alternate.style===other && alternate.digest!==primary.digest){
      slots.set(other,{preview:{...primary,style:other,asset:alternate.asset,digest:alternate.digest}});
    }
    const [middle,last]=slots.size===2?pair:[null,primary.style];
    panel={slots,middle,last,pending:null,failed:false,painted:null,started};
    thread={sitePreview:true,status:'proposed',generation,labels:[label],redraw:primary};
    choice=true;notice();render();sync();onView();
    if(slots.has(other))void warm(panel,slots.get(other));
    return true;
  }
  const site=codexSelection({
    redraw,
    read:()=>({...read(),active:active && available(),selecting:marquee.dragging(),
      ticket,labels:marquee.get(),current:display(read().draft),
      reviewing:reviewing() && !temporary(),previewing,temporary:temporary(),redrawing:redrawing(),shown}),
    enable(){
      ready=true;
      if(read().open){render();sync()}
    },
    start(){if(!active)mode(true)},
    authorize:value=>{ticket=value},
    working:value=>{previewing=value;if(read().open)sync()},
    offer(labels,moves,generation){
      invalidate();
      thread={sitePreview:true,status:'proposed',generation,labels,moves};
      choice=true;notice();render();sync();onView();
    }
  });
  // Use the same checked single selection, request and decoder as the Codex tool.
  // The standalone workbench also works when the browser has no tool host.
  quick.onclick=async()=>{
    if(quick.hidden || quick.disabled || !active || !read().open)return;
    notice();
    const attempt=localAttempt={},generation=read().generation;
    const result=await site.proposeRedraw({style:'auto'});
    if(localAttempt!==attempt)return;
    localAttempt=null;
    if(!result.ok && read().open && read().generation===generation && active && !reviewing())
      notice(result.reason,true);
  };
  return {open,close,sync,receive,display,temporary,site,dragging:marquee.dragging,
    painted,panelAssets,selection:marquee.get,
    picture:key=>shown && redrawing() && key===thread.redraw.asset ? panel?.slots.get(thread.redraw.style)?.bitmap : null,
    active:()=>active,preview:()=>shown,unsent:()=>!!input.value.trim()};
}
