// DOM only: the PNG painter never sees the guides or the size readout.
const canvasGuides = (() => {
  let layer, vertical, horizontal, size, position;

  function clear() {
    layer?.remove();
    layer=vertical=horizontal=size=position=null;
  }

  function mount(board) {
    if (layer?.parentNode===board) return;
    clear();
    function add(host,cls) {
      const element=document.createElement('div');
      element.className=cls;
      host.append(element);
      return element;
    }
    layer=add(board,'canvasGuides');
    layer.setAttribute('aria-hidden','true');
    vertical=add(layer,'canvasGuide guideX');
    horizontal=add(layer,'canvasGuide guideY');
    const hint=add(layer,'guideHint');
    size=add(hint,'guideSize');
    position=add(hint,'guidePosition');
  }

  // Compare displacements of the moving edge, not just distances to a guide.
  // During a resize, moving the centre by 1 px moves the active edge by 2 px.
  function align(tiles,t,side,alt,pixels,p,length,near,far) {
    const start=t[p], span=t[length], end=start+span;
    const fromStart=side?.includes(near);
    if (side && !fromStart && !side.includes(far)) return;
    const targets=[0,1,.5];
    for (const other of tiles) {
      if (other===t) continue;
      const a=other[p],b=other[length];
      targets.push(a,a+b,a+b/2);
    }
    let best=null;
    const threshold=Math.min((alt ? 0.45 : 5)/pixels,.025);
    const minSpan=Math.min(span,.035);
    function consider(point,rate) {
      for (const target of targets) {
        const shift=(target-point)*rate;
        const distance=Math.abs(shift);
        if (distance>threshold || (best && distance>=best.distance)) continue;
        const a=start+(!side || fromStart ? shift : 0);
        const b=end+(!side || !fromStart ? shift : 0);
        if (a < -1e-10 || b > 1+1e-10 || b-a < minSpan-1e-10) continue;
        best={target,a,b,distance};
      }
    }
    if (!side || fromStart) consider(start,1);
    if (!side || !fromStart) consider(end,1);
    consider(start+span/2,side?2:1);
    if (!best) return;
    if (!alt && best.distance>1e-12) {
      if (!side) t[p]=Math.max(0,Math.min(1-span,best.a));
      else if (fromStart) {
        t[p]=Math.max(0,best.a);
        t[length]=end-t[p];
      } else t[length]=Math.min(1,best.b)-start;
    }
    return best.target;
  }

  function snap(board,tiles,t,side,alt=false) {
    const {width,height}=board.getBoundingClientRect();
    if (!width || !height) return clear();
    mount(board);
    const x=align(tiles,t,side,alt,width,'x','w','w','e');
    const y=align(tiles,t,side,alt,height,'y','h','n','s');
    vertical.hidden=x===undefined;
    horizontal.hidden=y===undefined;
    if (!vertical.hidden) vertical.style.left=x*100+'%';
    if (!horizontal.hidden) horizontal.style.top=y*100+'%';
    const pct=v=>(v*100).toFixed(1)+'%';
    size.textContent=pct(t.w)+' × '+pct(t.h);
    position.textContent='X '+pct(t.x)+'　Y '+pct(t.y);
    const hint=size.parentNode;
    const above=t.y*height, below=(1-t.y-t.h)*height;
    // Prefer unobstructed space outside the tile. If it fills the board, use
    // the inside edge opposite the dragged corner and keep the handle clear.
    const top=below>=66 ? height-below+12 : above>=66 ? above-62 :
      side?.includes('n') ? height-below-60 : above+10;
    const left=(t.x+t.w/2)*width-70;
    hint.style.left=(width<148 ? (width-140)/2 : Math.max(4,Math.min(width-144,left)))+'px';
    hint.style.top=(height<58 ? (height-50)/2 : Math.max(4,Math.min(height-54,top)))+'px';
  }
  return {snap,clear};
})();
