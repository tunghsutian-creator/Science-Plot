// Discussion selections live entirely on the button layer, never in the artwork.
const canvasMarquee = (board,boxes,onChange) => {
  let enabled=false, drag=null, chosen=new Set();
  const previous=new Map();
  const label=b=>b.dataset.label;
  const get=()=>boxes.map(label).filter(id=>chosen.has(id));
  const boxFor=e=>boxes.find(b=>b===e.target || b.contains(e.target));
  function paint() {
    if (!enabled) return;
    for (const b of boxes) {
      if (!previous.has(b)) previous.set(b,b.getAttribute('aria-pressed'));
      const yes=chosen.has(label(b));
      b.classList.toggle('marqueeSelected',yes);
      b.setAttribute('aria-pressed',String(yes));
    }
  }
  function set(labels) {
    chosen=new Set(labels);
    paint();
  }
  function toggle(b,add) {
    if (!b) {if (!add) chosen.clear()}
    else if (!chosen.delete(label(b))) chosen.add(label(b));
    paint();
  }
  // A marquee may begin in a blank gutter while focus is on a toolbar button.
  function cancelDrag(e) {
    if (e.type==='keydown') {
      if (e.key!=='Escape') return;
      e.preventDefault();
      e.stopImmediatePropagation();
    }
    finish(true);
  }
  function finish(cancel=false,notify=true) {
    if (!drag) return;
    const d=drag;
    drag=null;
    document.removeEventListener('keydown',cancelDrag,true);
    window.removeEventListener('blur',cancelDrag,true);
    d.rect?.remove();
    if (board.hasPointerCapture(d.id)) board.releasePointerCapture(d.id);
    if (cancel) set(d.before);
    else if (!d.rect) toggle(d.tile,d.add);
    // Release first: pending remote changes can safely drain in the callback.
    if (notify) onChange(get());
  }
  function active(value) {
    if (!value) {
      finish(true,false);
      for (const [b,pressed] of previous) {
        b.classList.remove('marqueeSelected');
        if (pressed===null) b.removeAttribute('aria-pressed');
        else b.setAttribute('aria-pressed',pressed);
      }
      previous.clear();
    }
    enabled=!!value;
    board.classList.toggle('marqueeMode',enabled);
    paint();
  }
  function clear() {active(false);chosen.clear()}
  function capture(type,fn) {
    board.addEventListener(type,e=>{
      if (!enabled) return;
      e.stopImmediatePropagation();
      fn(e);
    },true);
  }
  capture('focus',()=>{}); // Suppress the layout editor's single-selection focus handler.
  capture('pointerdown',e=>{
    if (e.button!==0 || drag) return;
    e.preventDefault();
    const tile=boxFor(e);
    tile?.focus({preventScroll:true});
    board.setPointerCapture(e.pointerId);
    drag={id:e.pointerId,x:e.clientX,y:e.clientY,tile,add:e.shiftKey,before:new Set(chosen)};
    document.addEventListener('keydown',cancelDrag,true);
    window.addEventListener('blur',cancelDrag,true);
  });
  function preview(e) {
    const d=drag;
    if (!d || d.id!==e.pointerId) return;
    if (!d.rect && Math.hypot(e.clientX-d.x,e.clientY-d.y)<4) return;
    const r=board.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const x=Math.max(r.left,Math.min(d.x,e.clientX)),y=Math.max(r.top,Math.min(d.y,e.clientY));
    const right=Math.min(r.right,Math.max(d.x,e.clientX)),bottom=Math.min(r.bottom,Math.max(d.y,e.clientY));
    const labels=d.add || e.shiftKey ? new Set(d.before) : new Set();
    for (const b of boxes) {
      const q=b.getBoundingClientRect();
      if (q.left<right && q.right>x && q.top<bottom && q.bottom>y) labels.add(label(b));
    }
    if (!d.rect) {
      d.rect=document.createElement('div');
      d.rect.className='marqueeRect';
      d.rect.setAttribute('aria-hidden','true');
      board.append(d.rect);
    }
    Object.assign(d.rect.style,{left:(x-r.left)/r.width*100+'%',top:(y-r.top)/r.height*100+'%',
      width:(right-x)/r.width*100+'%',height:(bottom-y)/r.height*100+'%'});
    set(labels);
  }
  capture('pointermove',preview);
  capture('pointerup',e=>{
    if (drag?.id!==e.pointerId) return;
    preview(e);
    finish();
  });
  capture('pointercancel',e=>{if (drag?.id===e.pointerId) finish(true)});
  capture('lostpointercapture',e=>{if (e.target===board && drag?.id===e.pointerId) finish(true)});
  capture('click',e=>{
    e.preventDefault();
    // Pointer clicks are already handled on release. Also accept assistive clicks.
    if (!drag && e.detail===0 && boxFor(e)) {
      toggle(boxFor(e),e.shiftKey);
      onChange(get());
    }
  });
  capture('keydown',e=>{
    if (e.key==='Tab' || e.isComposing) return;
    if (e.key==='Escape') {
      if (drag || chosen.size) {
        e.preventDefault();
        if (drag) finish(true);
        else {set([]);onChange(get())}
      }
      return;
    }
    const b=boxFor(e);
    if (!b || drag) return;
    if (e.metaKey || e.ctrlKey) {
      if (e.key.toLowerCase()==='a') {
        e.preventDefault();set(boxes.map(label));onChange(get());
      } else if (['s','z'].includes(e.key.toLowerCase())) e.preventDefault();
      return;
    }
    if (e.key==='Enter' || e.key===' ') {
      e.preventDefault();
      if (!e.repeat) {toggle(b,e.shiftKey);onChange(get())}
      return;
    }
    const step={ArrowLeft:-1,ArrowUp:-1,ArrowRight:1,ArrowDown:1}[e.key];
    if (step || e.key==='Home' || e.key==='End') {
      e.preventDefault();
      const i=step ? (boxes.indexOf(b)+step+boxes.length)%boxes.length : e.key==='Home'?0:boxes.length-1;
      boxes[i].focus({preventScroll:true});
      if (e.shiftKey) {chosen.add(label(b));chosen.add(label(boxes[i]));paint();onChange(get())}
    }
  });
  return {set,get,active,dragging:()=>!!drag,clear};
};
