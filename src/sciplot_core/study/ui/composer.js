import { html, icon, sizes } from './common.js'

export const plateHeight = cells => Math.max(...cells.map(c=>c.row+c.row_span))
const paperHeight=(rows,spec)=>55*rows+(rows-1)*spec.gap_mm
const measure=(c,spec)=>`${c.col_span*30} × ${c.kind==='panel'?55*c.row_span:paperHeight(c.row_span,spec)} mm`
function plateLetter(i) {
  return i>26 ? plateLetter(Math.floor((i-1)/26))+plateLetter((i-1)%26+1) : String.fromCharCode(96+i)
}
function plateTags(cells,spec,height) {
  const pt=72/25.4
  const active=Math.max(0,...cells.filter(c=>c.kind!=='empty').map(c=>c.row+c.row_span))
  const tags=cells.filter(c=>c.row<active).map((c,i)=>{
    const x=c.col*30*pt+spec.left
    const y=c.row*(55+spec.gap_mm)*pt+(c.row?spec.gutter_baseline:spec.baseline)
    return `<text x="${x}" y="${y}">${plateLetter(i+1)}</text>`
  })
  return `<svg class="plate-tags" viewBox="0 0 ${180*pt} ${height*pt}" font-family="${html(spec.family)}"
    font-size="${spec.size}" font-weight="bold">${tags.join('')}</svg>`
}
export function board(cells,spec,chosen,rows=plateHeight(cells)) {
  const edit=chosen!==undefined, tag=edit?'button':'div'
  const height=paperHeight(rows,spec)
  return `<div class="board ${edit?'editing':''}" style="--rows:${rows};--height:${height};--gutter:${spec.gap_mm/height*100}%">${cells.map(c=>{
    const title=html(c.panel || c.note || (c.kind==='placeholder'?'外部占位':'空白'))
    const attrs=edit?`data-slot="${c.id}" aria-pressed="${chosen===c.id}" title="${title} · ${measure(c,spec)}"`:''
    return `<${tag} class="slot ${c.kind==='empty'?'vacant':c.kind}" ${attrs} style="grid-column:${c.col+1}/span ${c.col_span};grid-row:${c.row+1}/span ${c.row_span}">
      ${c.kind==='panel'?`<img data-art="${html(c.panel)}" draggable="false" alt="${title}">`:
        c.kind==='placeholder'?`<span>${icon('external')}${title}</span>`:edit?`<span>${icon('add')}${c.col_span!==2||c.row_span!==1?measure(c,spec):''}</span>`:''}
    </${tag}>`
  }).join('')}${plateTags(cells,spec,height)}</div>`
}

export async function paintBoard(root,source) {
  const images=new Map()
  for(const img of root.querySelectorAll('img[data-art]')) {
    const name=img.dataset.art
    if(!images.has(name))images.set(name,[])
    images.get(name).push(img)
  }
  for(const [name,els] of images) {
    if(!root.isConnected)return
    const src=await source(name)
    for(const el of els)el.src=src
  }
}

function joins(cells,c,spec) {
  const result=[]
  for(const [axis,span,cross,depth,max] of [['col','col_span','row','row_span',3],['row','row_span','col','col_span',2]]){
    const line=cells.filter(t=>t[cross]===c[cross]&&t[depth]===c[depth])
    const index=line.indexOf(c)
    for(let count=2;count<=max;count++)for(let i=Math.max(0,index-count+1);i<=index;i++){
      const group=line.slice(i,i+count)
      if(group.length!==count||group.some(t=>t.kind!=='empty'))continue
      if(group.some((t,j)=>j && group[j-1][axis]+group[j-1][span]!==t[axis]))continue
      const next={...c,[span]:group.reduce((n,t)=>n+t[span],0)}
      const way=axis==='row'?(i===index?'向下':'向上'):count===3&&i===index-1?'左右':i===index?'向右':'向左'
      result.push(`<option value="${group.map(t=>t.id)}">${way} · ${measure(next,spec)}</option>`)
    }
  }
  return result.join('')
}

const plateKey=cells=>JSON.stringify(cells,['row','col','row_span','col_span','kind','panel','note'])

export function composer() {
  let groupID,revision,selected,busy=false
  const drafts=new Map(), images=new Map(), undo=new Map()
  let observer
  return function mount(root,state,{request,image,refresh,report}) {
    const spec=state.plate_label
    const key=state.project_file+':'+state.generation
    if(revision!==key){drafts.clear();images.clear();undo.clear();revision=key;selected=null}
    for(const [id,draft] of drafts) {
      const saved=state.grid.find(g=>g.id===id)
      if(!saved||draft.base!==plateKey(saved.plate))drafts.delete(id)
    }
    const group=state.grid.find(g=>g.id===groupID)||state.grid[0]
    groupID=group.id
    const cells=drafts.get(groupID)?.cells||group.plate||state.initial_plate
    const c=cells.find(t=>t.id===selected)||cells[0]
    const panels=state.grid.flatMap(g=>g.panels)
    const placed=new Set(state.grid.flatMap(g=>(drafts.get(g.id)?.cells||g.plate||[]).map(t=>t.panel)))
    const available=panels.filter(p=>!placed.has(p.name))
    const merge=joins(cells,c,spec)
    const dropdown=(id,label,options)=>`<div class="select"><select id="${id}" aria-label="${label}">${options}</select>${icon('down')}</div>`
    const action=(id,title,glyph)=>`<button data-op="${id}">${glyph?icon(glyph):''}${title}</button>`
    const dirty=drafts.has(groupID)
    const prior=undo.get(groupID)
    if(prior && prior.after!==plateKey(group.plate))undo.delete(groupID)
    const tray=root.querySelector('.tray')
    const scroll=tray&&tray.dataset.id===groupID?[tray.scrollLeft,tray.scrollTop]:[0,0]
    const edit=c.kind==='panel'?action('clear','移出分图','cross'):`
      ${c.kind==='empty'?`<div class="row geometry">
        ${c.col_span%2===0?action('split','对半分割','split'):''}${c.row_span%2===0?action('unstack','上下拆分'):''}
        ${merge?dropdown('join','合并相邻',`<option value="">合并相邻</option>${merge}`):''}
        ${c.col_span>2||c.row_span>1?action('reset','还原小格'):''}
      </div>`:''}
      <div class="row external"><input aria-label="外部素材名" id="asset" placeholder="外部素材名（可选）" maxlength="180" value="${html(c.note)}">
      ${action('placeholder',c.kind==='empty'?'外部占位':'更新名称')}
      ${c.kind==='placeholder'?`<button data-op="clear" title="清空占位" aria-label="清空占位">${icon('trash')}</button>`:''}</div>`
    root.innerHTML=`<section class="composer">
      <div class="desk">
        <div class="row between desk-top">
          ${dropdown('figure-group','拼版图组',state.grid.map(g=>`<option value="${html(g.id)}" ${g===group?'selected':''}>${html(g.title)}</option>`).join(''))}
          <small>180 × ${paperHeight(plateHeight(cells),spec)} mm</small>
          <div class="row">${plateHeight(cells)>3?action('trim','减行'):''}${action('append','加行','add')}</div>
        </div>
        ${board(cells,spec,c.id)}
      </div>
      <div class="studio card">
        <div class="row between"><h3>${c.kind==='empty'?'空白格':c.kind==='panel'?html(c.panel):'外部占位'}</h3><small>${measure(c,spec)}</small></div>
        ${edit}
        <div class="row between tray-title"><h3>放入分图</h3><small>${available.length} 张可用</small></div>
        <div class="tray" data-id="${html(group.id)}">${available.map(p=>`<button draggable="true" data-artwork="${html(p.name)}" title="${html(p.name)} · ${sizes(p.panel_size)} mm">
          <img draggable="false" data-art="${html(p.name)}" alt=""><span>${html(p.name)}${p.panel_size==='60x55'?'':`<small>${html(sizes(p.panel_size))}</small>`}</span></button>`).join('')}</div>
        <div class="row save-plate">${dirty?action('discard','撤销修改'):undo.has(groupID)?action('undo','撤销保存'):''}
          <button class="save" data-op="save" ${dirty?'':'disabled'}>保存拼版</button></div>
      </div>
    </section>`
    const section=root.querySelector('.composer')
    const redraw=()=>mount(root,state,{request,image,refresh,report})
    const field=id=>section.querySelector(id)
    field('.tray').scrollTo(...scroll)
    async function run(action,extra={}) {
      if(busy)return
      busy=true
      try{
        if(action==='save'||action==='undo'){
          await request('plate',{group:group.id,cells:action==='save'?cells:prior.cells,
            base_generation:state.generation,base_grid_hash:state.grid_hash})
          if(action==='save')undo.set(group.id,{cells:group.plate||[],after:plateKey(cells)})
          else undo.delete(group.id)
          drafts.delete(group.id)
          await refresh()
          return
        }
        if(action==='discard')drafts.delete(group.id)
        else{
          const edit={action,ids:[c.id],...extra}
          if(action==='placeholder')edit.note=field('#asset').value
          const result=await request('plate_edit',{cells,edit})
          if(plateKey(result.cells)===plateKey(group.plate||state.initial_plate))drafts.delete(group.id)
          else drafts.set(group.id,{cells:result.cells,base:plateKey(group.plate)})
          selected=edit.ids[0]
        }
        redraw()
      }catch(err){report(err.message)}
      finally{busy=false}
    }
    section.onchange=e=>{
      if(e.target.id==='figure-group'){groupID=e.target.value;selected=null;redraw()}
      if(e.target.id==='join'&&e.target.value)run('merge',{ids:e.target.value.split(',')})
    }
    section.onkeydown=e=>{if(e.target.id==='asset'&&e.key==='Enter'){e.preventDefault();run('placeholder')}}
    section.onclick=e=>{
      const b=e.target.closest('button')
      if(!b||busy)return
      const {slot,op,artwork}=b.dataset
      if(slot){selected=slot;redraw()}
      if(op)run(op)
      if(artwork)run('place',{panel:artwork})
    }
    section.ondragstart=e=>{
      const b=e.target.closest('[data-artwork]')
      if(b)e.dataTransfer.setData('application/x-sciplot',b.dataset.artwork)
    }
    section.ondragover=e=>{if(e.target.closest('[data-slot]'))e.preventDefault()}
    section.ondrop=e=>{
      e.preventDefault()
      const slot=e.target.closest('[data-slot]'),panel=e.dataTransfer.getData('application/x-sciplot')
      if(slot&&panel)run('place',{panel,ids:[slot.dataset.slot]})
    }
    const thumbnail=name=>{
      if(!images.has(name))images.set(name,Promise.resolve(image(name)).catch(err=>{images.delete(name);throw err}))
      return images.get(name)
    }
    paintBoard(field('.board'),thumbnail).catch(err=>report(err.message))
    observer?.disconnect()
    // In the App each image crosses the host bridge. Stop fetching a tray once replaced.
    observer=new IntersectionObserver((entries,watch)=>{
      for(const {target:img,isIntersecting} of entries){
        if(!section.isConnected)return
        if(!isIntersecting)continue
        watch.unobserve(img)
        thumbnail(img.dataset.art).then(src=>{img.src=src}).catch(err=>report(err.message))
      }
    },{root:field('.tray')})
    section.querySelectorAll('.tray img').forEach(img=>observer.observe(img))
  }
}
