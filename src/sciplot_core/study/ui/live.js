// Keep incoming saves, uncommitted edits and the independent preview distinct.
const liveLayout = value => ({
  aspect:value.aspect,reference:value.reference,
  tiles:value.tiles.map(({label,x,y,w,h,asset,crop})=>({label,x,y,w,h,asset,crop:[...crop]}))
});
const liveEqual = (a,b) => JSON.stringify(a)===JSON.stringify(b);
function combineLayouts(base,localEdit,remote) {
  const collisions=[], changed=[];
  function take(label,old,mine,theirs) {
    if (liveEqual(old,theirs)) return mine;
    changed.push(label);
    if (liveEqual(old,mine) || liveEqual(mine,theirs)) return theirs;
    collisions.push(label);
    return mine;
  }
  const keys = d => d.tiles.map(t=>t.label);
  // Z-order matters. Never apply positions to different labels by index.
  if (!liveEqual(keys(base),keys(remote))) return {reordered:true};
  const draft={
    aspect:take('宽高比',base.aspect,localEdit.aspect,remote.aspect),
    reference:take('参考图',base.reference,localEdit.reference,remote.reference),
    tiles:base.tiles.map((t,i)=>take(t.label||'整图',t,localEdit.tiles[i],remote.tiles[i]))
  };
  return {draft,collisions,changed};
}

// A capability URL belongs to a single local study. A random channel pairs just
// this editor and its projection, including edits that have not been saved.
function canvasStream(item,projection,receive,readLocal) {
  const badge=el('canvasLive'), twin=el('canvasTwin');
  let stream,channel,delay,frame,timer,ended=false,remoteReady=false,failures=0;
  const state=(mode,text)=>{
    if(ended)return;
    badge.dataset.state=mode;
    badge.textContent=text;
  };
  function send(){
    if(channel && !projection && remoteReady && !ended)
      channel.postMessage({type:'draw',...readLocal()});
  }
  function push(){
    if(!channel || projection || frame || !remoteReady)return;
    if(document.hidden){send();return}
    frame=requestAnimationFrame(()=>{frame=0;send()});
  }
  function connect(){
    if(ended)return;
    state('wait','连接中');
    stream=new EventSource('./live/'+encodeURIComponent(item.number));
    stream.onmessage=e=>{
      if(ended)return;
      const data=JSON.parse(e.data);
      if(data.number!==item.number)return;
      failures=0;
      state('ok','实时');
      receive(data);
    };
    stream.onerror=()=>{
      if(ended)return;
      state('wait',++failures>3?'连接中断':'正在重连');
      stream.close();
      clearTimeout(delay);
      delay=setTimeout(connect,Math.min(15000,2200*failures));
    };
  }
  function bye(){if(channel && !ended)channel.postMessage({type:projection?'idle':'end'})}
  function back(e){if(e.persisted && channel && projection)channel.postMessage({type:'ready'})}
  twin.hidden=!!projection || !local || !window.BroadcastChannel;
  if(!local){state('wait','离线快照');return {push,close(){}}}
  if(projection){
    channel=new BroadcastChannel('sciplot-'+projection);
    const disconnected=()=>state('wait','预览已暂停');
    const ping=()=>channel.postMessage({type:'ready'});
    channel.onmessage=e=>{
      if(ended)return;
      if(e.data.type==='end')disconnected();
      if(e.data.type!=='draw')return;
      clearTimeout(timer);
      timer=setTimeout(disconnected,16000);
      state('ok',e.data.preview?'AI 方案预览':e.data.dirty?'跟随编辑中':'实时预览');
      receive(e.data);
    };
    state('wait','等待编辑窗口');
    ping();
    delay=setInterval(ping,5000);
  }else{
    connect();
    twin.onclick=()=>{
      const id=crypto.randomUUID();
      if(channel){bye();channel.close()}
      channel=new BroadcastChannel('sciplot-'+id);
      remoteReady=false;
      channel.onmessage=e=>{
        if(e.data.type==='ready'){remoteReady=true;send()}
        if(e.data.type==='idle')remoteReady=false;
      };
      window.open('./#watch-'+item.number+'-'+id,'_blank','popup,noopener,noreferrer,width=1040,height=760');
    };
  }
  window.addEventListener('pagehide',bye);
  window.addEventListener('pageshow',back);
  return {
    push,
    close(){
      bye();
      ended=true;
      clearTimeout(delay);clearInterval(delay);clearTimeout(timer);
      cancelAnimationFrame(frame);
      stream?.close();channel?.close();twin.onclick=null;
      window.removeEventListener('pagehide',bye);
      window.removeEventListener('pageshow',back);
    }
  };
}
