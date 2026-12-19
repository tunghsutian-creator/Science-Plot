// Keep the artwork free of selection outlines. The same painter renders the PNG.
let canvasSite;
const openCanvas = (() => {
  const dialog = el('canvasDialog'), board = el('canvasBoard'), area = el('canvasArea');
  const image = el('canvasImage'), refImage = el('canvasRefImage'), refArea = el('canvasRefArea');
  const panel = el('canvasPanel'), asset = el('canvasAsset'), ref = el('canvasReference');
  const undo = el('canvasUndo'), reset = el('canvasReset'), save = el('canvasSave');
  const status = el('canvasStatus'), whole = el('canvasWhole');
  const pictures = new Map(), history = [], boxes = [];
  const full = [0,0,1,1];
  let item, draft, baseline, selected, drag, saving, frame;
  let link, projection, editGeneration, queued, conflict;
  const conflictBar=el('canvasConflict'), take=el('canvasTake'), keep=el('canvasKeep');
  const chat=canvasDiscussion(board,boxes,
    ()=>({item,draft,saved:item?.canvas,saving,dirty:dirty(),conflict,projection,
      generation:editGeneration,drag:!!drag,open:dialog.open}),discuss,
    ()=>{if(!chat.active())select(selected);repaint();link?.push()},drain,readImage,()=>trace.sync());
  const trace=canvasTrace(()=>({
    open:dialog.open && !projection, item, generation:editGeneration,
    blocked:saving || conflict || drag || chat.dragging(), dirty:dirty(),
    labels:chat.active()?chat.selection():[draft.tiles[selected].label]
  }));
  canvasSite=chat.site;
  const snapshot = () => JSON.stringify(draft);
  const dirty = () => !projection && snapshot() !== baseline;
  const clip = (v, low, high) => Math.min(high, Math.max(low, v));
  const description = t => item.panels.find(p=>p.label===t.label)?.text || item.title;
  function message(text, error=false) {
    status.textContent=text;
    status.classList.toggle('error',error);
  }
  function changed() {
    const modified=dirty();
    const locked=saving || !!conflict || !!projection;
    undo.disabled=locked || !history.length;
    reset.disabled=locked || !modified;
    save.disabled=locked || !local || (!modified && !item.canvas.outdated);
    panel.disabled=asset.disabled=ref.disabled=whole.disabled=locked;
    chat.sync();
    trace.sync();
    link?.push();
    message(saving?'正在保存…':modified?'尚未保存':'');
  }
  function remember(before) {
    if (before!==snapshot()) {
      history.push(before);
      if (history.length>60) history.shift();
    }
    changed();drain();
  }
  function select(index) {
    selected=index;
    panel.selectedIndex=index;
    const t=draft.tiles[index];
    asset.value=t.asset;
    asset.title=t.asset;
    whole.hidden=!t.asset || t.crop.every((v,i)=>v===full[i]);
    if(!chat.active())boxes.forEach((b,i)=>b.setAttribute('aria-pressed',String(i===index)));
    trace.sync();
  }
  function repaint() {
    if (!frame) frame=requestAnimationFrame(()=>{frame=0;if(dialog.open)paint()});
  }
  async function readImage(key) {
    const response=await fetch('./preview/'+encodeURIComponent(key),{mode:'same-origin',referrerPolicy:'no-referrer'});
    if(!response.ok)throw Error();
    return createImageBitmap(await response.blob());
  }
  function load(key) {
    if (!key || !local || pictures.has(key)) return;
    const record={};
    pictures.set(key,record);
    readImage(key).then(bitmap=>{
      if (pictures.get(key)!==record) {bitmap.close();return}
      record.bitmap=bitmap;
      repaint();
    }).catch(()=>{record.failed=true;repaint()});
  }
  function refresh(variants=[]) {
    const keys=new Set([draft.reference,...draft.tiles.map(t=>t.asset)]);
    // Also retain the original if no other tile uses that source.
    if(projection && Array.isArray(variants)){
      for(const key of variants.slice(0,3)){
        if(typeof key==='string' && (pictures.has(key) || /^@redraw\/[a-f0-9]{64}\.png$/.test(key)))keys.add(key);
      }
    }
    for (const [key,record] of pictures) {
      if (!keys.has(key)) {record.bitmap?.close();pictures.delete(key)}
    }
    keys.forEach(load);
    ref.value=draft.reference;
    ref.title=draft.reference;
    select(selected);
    repaint();
  }
  function fit(host,element,aspect) {
    const pad=chat.active() && host===area ? 8 : 28;
    const w=Math.max(1,Math.min(host.clientWidth-pad,(host.clientHeight-pad)*aspect));
    element.style.width=w+'px';
    element.style.height=w/aspect+'px';
    return w;
  }
  function surface(canvas,w,aspect) {
    const width=Math.max(1,Math.round(w)), height=Math.max(1,Math.round(w/aspect));
    if (canvas.width!==width) canvas.width=width;
    if (canvas.height!==height) canvas.height=height;
    const ctx=canvas.getContext('2d');
    ctx.imageSmoothingQuality='high';
    ctx.fillStyle='#fff';
    ctx.fillRect(0,0,width,height);
    return ctx;
  }
  function draw(canvas,w,layout=draft) {
    const ctx=surface(canvas,w,layout.aspect);
    for (const t of layout.tiles) {
      const x=t.x*canvas.width,y=t.y*canvas.height,bw=t.w*canvas.width,bh=t.h*canvas.height;
      const source=pictures.get(t.asset);
      const pic=(canvas===image && chat.picture(t.asset)) || source?.bitmap;
      if (pic) {
        const [u,v,a,b]=t.crop, sw=a*pic.width,sh=b*pic.height;
        const k=Math.min(bw/sw,bh/sh);
        ctx.drawImage(pic,u*pic.width,v*pic.height,sw,sh,x+(bw-sw*k)/2,y+(bh-sh*k)/2,sw*k,sh*k);
      } else {
        ctx.save();
        ctx.beginPath();ctx.rect(x,y,bw,bh);ctx.clip();
        ctx.fillStyle='#f6f8f6';ctx.fillRect(x,y,bw,bh);
        ctx.strokeStyle='#b8c7c0';ctx.lineWidth=w/650;ctx.setLineDash([w/120,w/140]);ctx.strokeRect(x,y,bw,bh);
        const fs=Math.max(1,Math.min(w/42,bh/6,bw/6));
        ctx.font='550 '+fs+'px -apple-system, sans-serif';ctx.fillStyle='#445650';
        ctx.textAlign='center';ctx.textBaseline='middle';
        const title=t.asset ? source?.failed||!local?'预览不可用':'载入中…' : description(t);
        const caption=[t.label,title].filter(Boolean).join('  ');
        const n=Math.max(3,Math.floor(bw*.85/fs));
        ctx.fillText(caption.length>n?caption.slice(0,n)+'…':caption,x+bw/2,y+bh/2);
        ctx.restore();
      }
    }
  }
  function paint() {
    const scale=Math.min(3,window.devicePixelRatio||1);
    const w=fit(area,board,draft.aspect);
    const layout=chat.display(draft);
    draw(image,w*scale,layout);
    chat.painted(layout);
    layout.tiles.forEach((t,i)=>{
      Object.assign(boxes[i].style,{left:t.x*100+'%',top:t.y*100+'%',width:t.w*100+'%',height:t.h*100+'%'});
    });
    const source=pictures.get(draft.reference),pic=source?.bitmap,hint=el('canvasRefHint');
    refImage.hidden=!pic;
    hint.hidden=!!pic;
    if (pic && !chat.active()) {
      const aspect=pic.width/pic.height;
      const width=fit(refArea,refImage,aspect);
      if (refImage.width!==Math.round(width*scale) || refImage.source!==pic) {
        surface(refImage,width*scale,aspect).drawImage(pic,0,0,refImage.width,refImage.height);
        refImage.source=pic;
      }
    } else hint.textContent=!draft.reference?'选择一张整图，边参考边排布':source?.failed||!local?'无法预览参考图':'正在载入参考图…';
    el('canvasExport').disabled=draft.tiles.some(t=>t.asset && !pictures.get(t.asset)?.bitmap);
  }
  const observer=new ResizeObserver(repaint);
  function restore(state) {
    draft=JSON.parse(state);
    refresh();
    changed();
  }
  undo.onclick=()=>{if(history.length && !saving && !drag)restore(history.pop())};
  reset.onclick=()=>{if(!saving && !drag){const before=snapshot();restore(baseline);remember(before)}};
  panel.onchange=()=>{select(panel.selectedIndex);boxes[selected].focus()};
  function replace(key) {
    const before=snapshot();
    Object.assign(draft.tiles[selected],{asset:key,crop:[...full]});
    refresh();remember(before);
  }
  asset.onchange=()=>replace(asset.value);
  whole.onclick=()=>replace(draft.tiles[selected].asset);
  ref.onchange=()=>{
    const before=snapshot();
    draft.reference=ref.value;
    refresh();remember(before);
  };
  function move(t,start,dx,dy,side) {
    for(const [p,size,d,a,b] of [['x','w',dx,'w','e'],['y','h',dy,'n','s']]) {
      const origin=start[p],end=origin+start[size];
      if (!side) t[p]=clip(origin+d,0,1-start[size]);
      else if (side.includes(a)) {
        t[p]=clip(origin+d,0,end-Math.min(.035,start[size]));
        t[size]=end-t[p];
      } else if (side.includes(b)) t[size]=clip(start[size]+d,Math.min(.035,start[size]),1-origin);
    }
    repaint();
  }
  board.onpointerdown=e=>{
    const b=e.target.closest('.canvasTile');
    if (chat.active() || saving || conflict || projection || drag || !b || e.button!==0) return;
    e.preventDefault();
    select(boxes.indexOf(b));
    b.focus({preventScroll:true});
    board.setPointerCapture(e.pointerId);
    drag={id:e.pointerId,x:e.clientX,y:e.clientY,bounds:board.getBoundingClientRect(),
      before:snapshot(),start:{...draft.tiles[selected]},side:e.target.dataset.side};
  };
  board.onpointermove=e=>{
    if (!drag || drag.id!==e.pointerId) return;
    move(draft.tiles[selected],drag.start,(e.clientX-drag.x)/drag.bounds.width,(e.clientY-drag.y)/drag.bounds.height,drag.side);
    canvasGuides.snap(board,draft.tiles,draft.tiles[selected],drag.side,e.altKey);
    link?.push();
  };
  board.onpointerup=board.onlostpointercapture=board.onpointercancel=e=>{
    if(!drag || drag.id!==e.pointerId)return;
    const before=drag.before;
    drag=null;
    canvasGuides.clear();
    if(e.type==='pointercancel'){restore(before);drain()}else remember(before);
  };
  dialog.onkeydown=e=>{
    if(chat.active() || saving || conflict || projection || drag || e.isComposing) return;
    if(e.metaKey||e.ctrlKey){
      if(e.key.toLowerCase()==='z'){e.preventDefault();undo.click()}
      if(e.key.toLowerCase()==='s'){e.preventDefault();save.click()}
      return;
    }
    const delta={ArrowUp:[0,-1],ArrowDown:[0,1],ArrowLeft:[-1,0],ArrowRight:[1,0]}[e.key];
    if (!delta || !board.contains(e.target)) return;
    e.preventDefault();
    const before=snapshot(),t=draft.tiles[selected],step=e.shiftKey?10:1;
    move(t,{...t},step*delta[0]/board.clientWidth,step*delta[1]/board.clientHeight,e.altKey?'se':'');
    remember(before);
  };
  function warning() {
    const notice=el('canvasNotice');
    const warnings=[];
    if(!local)warnings.push('离线快照。请从本机工作台打开以预览素材和保存布局。');
    if(item.canvas.outdated || item.outdated)warnings.push('提纲或素材有变化，请核对后再使用这份草稿。');
    if(item.canvas.reviewPanels?.length){
      const names=item.canvas.reviewPanels.map(l=>item.number+l).join('、');
      warnings.push('图 '+names+' 的重绘数据有变化，请复核或重新绘制。');
    }
    notice.textContent=warnings.join('　');
    notice.hidden=!warnings.length;
  }
  const clearMarkers=()=>board.querySelectorAll('.remoteBounds').forEach(n=>n.remove());
  function setConflict(frame,result) {
    clearMarkers();
    let marks=0;
    if(!result.reordered){
      for(const t of frame.canvas.tiles){
        if(!result.collisions.includes(t.label||'整图'))continue;
        const mine=draft.tiles.find(v=>v.label===t.label);
        if(!mine || ['x','y','w','h'].every(k=>mine[k]===t[k]))continue;
        const mark=node(board,'div','','remoteBounds');
        mark.setAttribute('aria-hidden','true');
        Object.assign(mark.style,{left:t.x*100+'%',top:t.y*100+'%',width:t.w*100+'%',height:t.h*100+'%'});
        marks++;
      }
    }
    conflict={frame,result};
    take.textContent=result.reordered?'重新载入':'采用新版';
    keep.hidden=!!result.reordered;
    el('canvasDiff').textContent=result.reordered?
      '分图组成或提纲已改变。请先复制需要保留的改动，再重新载入。':
      '两边都改了 '+result.collisions.join('、')+'。'+(marks?'橙色虚线是新版位置。':'')+'其他分图会合并。';
    conflictBar.hidden=false;
    changed();
  }
  function update(frame,layout,labels) {
    clearMarkers();
    if(frame.canvas.outdated!==item.canvas.outdated){
      for(const record of pictures.values())record.bitmap?.close();
      pictures.clear();refImage.source=null;
    }
    const newer=liveLayout(frame.canvas);
    editGeneration=frame.generation;
    item.canvas={...newer,outdated:frame.canvas.outdated,reviewPanels:frame.canvas.reviewPanels};
    baseline=JSON.stringify(newer);
    draft=liveLayout(layout);
    conflict=null;conflictBar.hidden=true;
    // Undo must never restore a snapshot of someone else's earlier placements.
    history.length=0;
    choices();refresh();warning();changed();
    if(labels.length){
      message(dirty()?'已合并 · 本页待保存':'已同步 '+labels.join('、'));
      draft.tiles.forEach((t,i)=>{
        if(!labels.includes(t.label||'整图'))return;
        const b=boxes[i];
        b.classList.remove('received');void b.offsetWidth;
        b.classList.add('received');
      });
    }
  }
  function receive(frame) {
    if(!dialog.open)return;
    if(projection){
      if(!frame.canvas || !Array.isArray(frame.canvas.tiles) || frame.canvas.tiles.length!==boxes.length)return;
      draft=liveLayout(frame.canvas);
      refresh(frame.variants);
      return;
    }
    if(saving || drag || chat.dragging()){queued=frame;return}
    const remote=liveLayout(frame.canvas);
    if(frame.title!==item.title || frame.panels.length!==item.panels.length ||
       frame.panels.some((p,i)=>p.label!==item.panels[i].label || p.text!==item.panels[i].text)){
      setConflict(frame,{reordered:true});
      if(chat.temporary())chat.receive(null);
      return;
    }
    item.discussion=frame.discussion||null;
    const base=JSON.parse(baseline);
    const result=combineLayouts(base,draft,remote);
    if(result.reordered || result.collisions.length) {
      setConflict(frame,result);chat.receive(item.discussion);return;
    }
    if(result.changed.length || conflict || frame.canvas.outdated!==item.canvas.outdated){
      update(frame,result.draft,result.changed);
    }else {
      editGeneration=frame.generation;
      item.canvas.reviewPanels=frame.canvas.reviewPanels;
      warning();
    }
    chat.receive(item.discussion);
    trace.sync();
  }
  function drain(){
    if(!queued || drag || chat.dragging() || saving)return;
    const frame=queued;queued=null;
    receive(frame);
  }
  take.onclick=()=>{
    if(!conflict)return;
    const {frame,result}=conflict;
    if(result.reordered){location.reload();return}
    const chosen=combineLayouts(JSON.parse(baseline),liveLayout(frame.canvas),draft);
    update(frame,chosen.draft,result.changed);
  };
  keep.onclick=()=>{
    if(conflict && !conflict.result.reordered)update(conflict.frame,conflict.result.draft,conflict.result.changed);
  };
  async function discuss(change,route='discussion') {
    if(saving || busy || drag || !local || conflict || (dirty() && change.action!=='dismiss'))
      throw Error('当前暂不能提交，请先核对画布。');
    const sent=editGeneration;
    saving=busy=true;
    changed();
    try{
      const r=await post(route,{headers:{'Content-Type':'application/json'},
        body:JSON.stringify({...change,number:item.number,generation:sent})});
      if(revision===sent)revision=D.generation=r.generation;
      if(queued && (queued.generation===sent || queued.generation===r.generation))queued=null;
      saving=busy=false;
      receive({...r,title:item.title,panels:item.panels});
    }finally{
      saving=busy=false;
      changed();drain();
    }
  }
  save.onclick=async()=>{
    if(saving || busy || drag || !local || save.disabled)return;
    if(item.canvas.outdated && !confirm('提纲或素材有变化。已核对当前分图和来源，保存这份草稿吗？'))return;
    const sent=editGeneration;
    saving=busy=true;
    changed();
    try {
      const r=await post('canvas',{headers:{'Content-Type':'application/json'},
        body:JSON.stringify({generation:sent,number:item.number,...draft})});
      if(revision===sent)revision=D.generation=r.generation;
      editGeneration=r.generation;
      if(queued && (queued.generation===sent || queued.generation===r.generation))queued=null;
      draft=liveLayout(r.canvas || draft);
      baseline=snapshot();
      item.canvas={...JSON.parse(baseline),reviewPanels:r.canvas?.reviewPanels,outdated:r.canvas?.outdated??!!item.outdated};
      if('discussion' in r){item.discussion=r.discussion;chat.receive(r.discussion)}
      warning();refresh();
      saving=busy=false;
      changed();message('草稿已保存');drain();
    }catch(err) {
      saving=busy=false;
      changed();
      message(err instanceof TypeError || err instanceof SyntaxError?'连接中断，草稿仍在本页':err.message,true);drain();
    }
  };
  el('canvasCopy').onclick=async()=>{
    const query=JSON.stringify({op:'canvas',number:item.number,compact:true});
    const base=JSON.parse(baseline), delta={};
    for(const k of ['aspect','reference'])if(base[k]!==draft[k])delta[k]=draft[k];
    const differences=draft.tiles.map((t,i)=>{
      const fields=Object.entries(t).filter(([key,v])=>!liveEqual(v,base.tiles[i][key]));
      if(fields.length)return {label:t.label,...Object.fromEntries(fields)};
    }).filter(Boolean);
    if(differences.length)delta.tiles=differences;
    const text='先读「'+el('agents').textContent+'」，用 '+query+' 读图 '+item.number+' 的位置。当前选中 '+(draft.tiles[selected].label||'整图')+'。要核对素材或裁剪时去掉 compact。'+
      (dirty()?'本页仍有未保存的调整，先按以下相对保存版的改动讨论，不要覆盖已保存版本。\n'+JSON.stringify(delta)+'\n':'')+
      '只按我们讨论的范围调整。移动用 canvas 加 number、最新 generation 和 moves，每项给 label 和需要改的 x、y、w、h 的相对画布绝对值，保存后自动同步。来源变化先复核，原件只读。';
    try {await navigator.clipboard.writeText(text);message('已复制给 AI')}
    catch {window.prompt('请手动复制',text)}
  };
  el('canvasExport').onclick=()=>{
    const result=document.createElement('canvas'),name='图 '+item.number+' · 拼图草稿.png';
    draw(result,Math.min(2800,2800*draft.aspect));
    result.toBlob(blob=>{
      if(!blob){message('暂时无法导出',true);return}
      const a=document.createElement('a');
      a.download=name;
      a.href=URL.createObjectURL(blob);
      a.click();
      setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    },'image/png');
  };
  function protect(e) {
    if(dialog.open && (dirty() || chat.unsent() || chat.temporary() || saving)){e.preventDefault();e.returnValue=''}
  }
  function close() {
    if(saving || drag || chat.dragging())return;
    if(chat.temporary() && !confirm('当前预览还没有保存。放弃方案并关闭吗？'))return;
    if(chat.unsent() && !confirm('有尚未提交的留言。放弃留言并关闭吗？'))return;
    if(dirty() && !confirm('这份拼图草稿尚未保存。放弃修改并关闭吗？'))return;
    dialog.close();
  }
  dialog.oncancel=e=>{e.preventDefault();close()};
  el('canvasClose').onclick=close;
  dialog.onclose=()=>{
    trace.close();
    link?.close();link=null;
    chat.close();
    canvasGuides.clear();clearMarkers();
    observer.disconnect();
    window.removeEventListener('beforeunload',protect);
    for (const record of pictures.values()) record.bitmap?.close();
    pictures.clear();
    refImage.source=null;
    for (const b of boxes)b.remove();
    boxes.length=history.length=0;
    image.width=refImage.width=1;
    if(projection){window.history.replaceState(null,"","#paper");show("paper",false);window.close()}
    projection=null;dialog.classList.remove('projection');
  };
  let lastOptions;
  function choices() {
    const keys=new Set([draft.reference,...draft.tiles.map(t=>t.asset),...files.map(f=>f.key),...artifacts.map(a=>a.path)]);
    const valid=[...keys].filter(key=>/\.(pdf|png|jpe?g|webp)$/i.test(key)).sort(sort);
    const signature=JSON.stringify(valid);
    if(lastOptions===signature)return;
    lastOptions=signature;
    for (const s of [ref,asset]) {
      const options=document.createDocumentFragment();
      options.append(new Option(s===ref?'选择参考图':'空白占位',''));
      for(const key of valid) {
        const name=key.split('/').pop();
        options.append(new Option(name+'　·　'+key.slice(0,-name.length-1),key));
      }
      s.replaceChildren(options);
    }
  }
  return (current,viewerId=null)=>{
    if(busy || dialog.open)return;
    item=current;
    projection=viewerId;
    dialog.classList.toggle('projection',!!projection);
    conflict=null;queued=null;editGeneration=revision;
    conflictBar.hidden=true;
    baseline=JSON.stringify(liveLayout(item.canvas));
    draft=JSON.parse(baseline);
    selected=0;
    drag=null;
    saving=false;
    el('canvasNumber').textContent='图 '+item.number;
    el('canvasTitle').textContent=el('canvasTitle').title=item.title||'拼图画布';
    choices();
    panel.replaceChildren();
    draft.tiles.forEach((t,i)=>{
      const name=[t.label,description(t)].filter(Boolean).join(' · ');
      panel.add(new Option(name,String(i)));
      const b=node(board,'button','','canvasTile');
      b.dataset.label=t.label;
      b.title=name;
      b.setAttribute('aria-label',name);
      b.onfocus=b.onclick=()=>select(i);
      node(b,'span',t.label||item.number,'tileBadge');
      for(const side of ['nw','ne','sw','se'])node(b,'span','','canvasHandle').dataset.side=side;
      boxes.push(b);
    });
    chat.open();
    warning();
    refresh();
    changed();
    dialog.showModal();
    trace.sync();
    link=canvasStream(item,projection,receive,()=>({canvas:chat.display(draft),dirty:dirty(),preview:chat.preview(),variants:chat.panelAssets()}));
    observer.observe(area);
    observer.observe(refArea);
    window.addEventListener('beforeunload',protect);
  };
})();
