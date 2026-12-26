import { t } from './i18n.js'
import { html, icon, sizes } from './common.js'

export const plateHeight = cells => Math.max(...cells.map(c=>c.row+c.row_span))
const sum=(xs,start=0,n=xs.length)=>xs.slice(start,start+n).reduce((a,b)=>a+b,0)
const columns=spec=>spec.columns_mm??Array(6).fill(30)
const heights=(spec,n)=>spec.rows_mm??Array(n).fill(55)
const paperHeight=(rows,spec)=>sum(heights(spec,rows),0,rows)+(rows-1)*spec.gap_mm
export function samePlateSize(plate,spec) {
  const size=key=>{
    const tracks={...spec,...plate[key+'_tracks']}
    return [sum(columns(tracks)),paperHeight(plateHeight(plate[key]),tracks)]
  }
  const after=size('after')
  return size('before').every((mm,i)=>Math.abs(mm-after[i])<=1e-8)
}
const measure=(c,spec)=>`${sum(columns(spec),c.col,c.col_span)} × ${c.height_mm??sum(heights(spec,c.row+c.row_span),c.row,c.row_span)+(c.kind==='panel'?0:(c.row_span-1)*spec.gap_mm)} mm`
function plateLetter(i) {
  return i>26 ? plateLetter(Math.floor((i-1)/26))+plateLetter((i-1)%26+1) : String.fromCharCode(96+i)
}
function plateTags(cells,spec,height) {
  const pt=72/25.4
  const active=Math.max(0,...cells.filter(c=>c.kind!=='empty').map(c=>c.row+c.row_span))
  const tags=cells.filter(c=>c.row<active).map((c,i)=>{
    const x=sum(columns(spec),0,c.col)*pt+spec.left
    const y=(sum(heights(spec,c.row),0,c.row)+c.row*spec.gap_mm)*pt+(c.row?spec.gutter_baseline:spec.baseline)
    return `<text x="${x}" y="${y}">${spec.letter==="A"?plateLetter(i+1).toUpperCase():(spec.letter??"a").replace("a",plateLetter(i+1))}</text>`
  })
  return `<svg class="plate-tags" viewBox="0 0 ${sum(columns(spec))*pt} ${height*pt}" font-family="${html(spec.family)}"
    font-size="${spec.size}" font-weight="bold">${tags.join('')}</svg>`
}
export function board(cells,spec,chosen,rows=plateHeight(cells)) {
  const edit=chosen!==undefined, tag=edit?'button':'div'
  const height=paperHeight(rows,spec)
  const tracks=xs=>xs.map(v=>'minmax(0,'+v+'fr)').join(' ')
  const grid='aspect-ratio:'+sum(columns(spec))+'/'+height+';grid-template-columns:'+tracks(columns(spec))+';grid-template-rows:'+tracks(heights(spec,rows))
  return `<div class="board ${edit?'editing':''}" style="${grid};--rows:${rows};--height:${height};--gutter:${spec.gap_mm/height*100}%">${cells.map(c=>{
    const title=html(c.panel || c.note || (c.kind==='placeholder'?t('外部占位'):t('空白')))
    const attrs=edit?`data-slot="${c.id}" aria-pressed="${chosen===c.id}" title="${title} · ${measure(c,spec)}"`:''
    return `<${tag} class="slot ${c.kind==='empty'?'vacant':c.kind}" ${attrs} style="grid-column:${c.col+1}/span ${c.col_span};grid-row:${c.row+1}/span ${c.row_span}">
      ${c.kind==='panel'?`<img data-art="${html(c.panel)}" draggable="false" alt="${title}">`:
        c.kind==='placeholder'?`<span>${icon('external')}${title}</span>`:edit?`<span>${icon('add')}${c.col_span!==2||c.row_span!==1?measure(c,spec):''}</span>`:''}
    </${tag}>`
  }).join('')}${plateTags(cells,spec,height)}</div>`
}

export async function paintBoard(root,source,proposal) {
  const images=new Map()
  for(const img of root.querySelectorAll('img[data-art]')) {
    const name=img.dataset.art
    const side=proposal?.panels[name] ? img.closest('[data-side]').dataset.side : ''
    const key=JSON.stringify([name,side])
    if(!images.has(key))images.set(key,{name,side,els:[]})
    images.get(key).els.push(img)
  }
  for(const {name,side,els} of images.values()) {
    if(!els[0].isConnected)return
    const src=side ? await source(name,proposal.proposal_id,side) : await source(name)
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
      const way=axis==='row'?(i===index?t('向下'):t('向上')):count===3&&i===index-1?t('左右'):i===index?t('向右'):t('向左')
      result.push(`<option value="${group.map(t=>t.id)}">${way} · ${measure(next,spec)}</option>`)
    }
  }
  return result.join('')
}

const plateKey=cells=>JSON.stringify(cells,['row','col','row_span','col_span','kind','panel','note','height_mm'])

export function composer() {
  let groupID,session,selected,active
  const images=new Map(), undo=new Map()
  let observer
  document.addEventListener('keydown',e=>{
    if(e.key.toLowerCase()!=='z'||!(e.ctrlKey||e.metaKey)||e.altKey||e.shiftKey||
      e.isComposing||e.repeat||e.defaultPrevented||e.target.isContentEditable||
      e.target.matches('input,textarea,select')||document.querySelector('dialog[open],:popover-open'))return
    const button=document.querySelector('.composer [data-op=undo]')
    if(button&&!session.busy){
      e.preventDefault()
      button.click()
    }
  })
  return function mount(root,state,actions) {
    const {save,image,report,inspect,exportPage}=actions
    root.dataset.grid=state.grid_hash
    root.dataset.generation=state.generation
    const key=state.project_file+':'+state.generation
    if(session?.key!==key){
      images.clear()
      undo.clear()
      session={key,busy:false,drafts:new Map()}
      selected=groupID=null
    }
    const owner=session
    const group=state.grid.find(g=>g.id===groupID)||state.grid[0]
    const spec={...state.plate_label,...group.tracks}
    const editableRows=!spec.rows_mm||spec.auto_rows
    groupID=group.id
    const cells=group.plate||state.initial_plate
    let c=cells.find(t=>t.id===selected)||cells[0]
    const reply=group.section==='rebuttal'
    const panels=state.grid.filter(g=>(g.section==='rebuttal')===reply).flatMap(g=>g.panels)
    const placed=new Set(state.grid.flatMap(g=>(g.plate||[]).map(t=>t.panel)))
    const available=panels.filter(p=>!placed.has(p.name))
    const dropdown=(id,label,options)=>`<div class="select"><select id="${id}" aria-label="${label}">${options}</select>${icon('down')}</div>`
    const action=(id,title,glyph)=>`<button data-op="${id}">${glyph?icon(glyph):''}${title}</button>`
    const history=undo.get(groupID) || []
    if(history.length&&history.at(-1).after!==plateKey(group.plate))history.length=0
    const prior=history.at(-1)
    const tray=root.querySelector('.tray')
    const scroll=tray&&tray.dataset.id===groupID?[tray.scrollLeft,tray.scrollTop]:[0,0]
    const draftKey=()=>JSON.stringify([group.id,c.id])
    function inspector(){
      const merge=joins(cells,c,spec)
      const edit=c.kind==='panel'?`<div class="row panel-actions">
          ${action('inspect',t('放大批注'),'search')}${action('clear',t('移出分图'),'cross')}</div>`:`
        ${c.kind==='empty'?`<div class="row geometry">
          ${c.col_span%2===0?action('split',t('对半分割'),'split'):''}${c.row_span%2===0?action('unstack',t('上下拆分')):''}
          ${merge?dropdown('join',t('合并相邻'),`<option value="">${t('合并相邻')}</option>${merge}`):''}
          ${c.col_span>2||c.row_span>1?action('reset',t('还原小格')):''}
        </div>`:''}
        <div class="row external"><input aria-label="${t('外部素材名')}" id="asset" placeholder="${t('外部素材名（可选）')}" maxlength="180" value="${html(owner.drafts.get(draftKey())??c.note)}">
        ${action('placeholder',c.kind==='empty'?t('外部占位'):t('更新名称'))}
        ${c.kind==='placeholder'?`<button data-op="clear" title="${t('清空占位')}" aria-label="${t('清空占位')}">${icon('trash')}</button>`:''}</div>`
      return `<div class="row between"><h3>${c.kind==='empty'?t('空白格'):c.kind==='panel'?html(c.panel):t('外部占位')}</h3><small>${measure(c,spec)}</small></div>
          ${edit}`
    }
    const pages=cells.filter(item=>item.kind==='panel').map(item=>item.panel)
    const canExport=!reply&&exportPage&&cells.some(item=>item.kind!=='empty')
    root.innerHTML=`<section class="composer">
      <div class="desk">
        <div class="row between desk-top">
          ${dropdown('figure-group',t('拼版图组'),state.grid.map(g=>`<option value="${html(g.id)}" ${g===group?'selected':''}>${html(g.figure?g.figure+' · '+g.title:g.title)}</option>`).join(''))}
          <small>${sum(columns(spec))} × ${paperHeight(plateHeight(cells),spec)} mm</small>
          <div class="row">${prior?action('undo',t('撤销'),'undo'):''}${editableRows&&plateHeight(cells)>3?action('trim',t('减行')):''}${editableRows?action('append',t('加行'),'add'):''}
            ${canExport?action('export',t('导出本页')):''}</div>
        </div>
        <div class="board-space">${board(cells,spec,c.id)}</div>
      </div>
      <div class="studio card">
        <div class="selection">${inspector()}</div>
        ${available.length ? `<div class="row between tray-title"><h3>${t('放入分图')}</h3><small>${available.length} ${t('张可用')}</small></div>
        <div class="tray" data-id="${html(group.id)}">${available.map(p=>`<button draggable="true" data-artwork="${html(p.name)}" title="${html(p.name)} · ${sizes(p.panel_size)} mm">
          <img draggable="false" data-art="${html(p.name)}" alt=""><span>${html(p.name)}${p.panel_size==='60x55'?'':`<small>${html(sizes(p.panel_size))}</small>`}</span></button>`).join('')}</div>` : ''}
      </div>
    </section>`
    const section=root.querySelector('.composer')
    const redraw=()=>mount(root,state,actions)
    active={state,section,redraw}
    const field=id=>section.querySelector(id)
    async function run(action,extra={}) {
      if(owner!==session||owner.busy)return
      owner.busy=true
      section.inert=true
      try{
        const edit={action,ids:[c.id],...extra}
        const key=draftKey()
        if(action==='placeholder')edit.note=field('#asset').value
        const change=action==='undo'?{cells:prior.cells}:{edit}
        const result=await save({group:group.id,...change,
          base_generation:state.generation,base_grid_hash:state.grid_hash})
        if(['placeholder','clear','place'].includes(action))owner.drafts.delete(key)
        if(owner!==session||result.grid_hash===state.grid_hash)return
        if(action==='undo')history.pop()
        else history.push({cells:group.plate||[],after:plateKey(result.cells)})
        undo.set(group.id,history)
        if(result.cells.length)group.plate=result.cells
        else delete group.plate
        state.grid_hash=result.grid_hash
        if(result.reply_numbers)for(const p of panels)p.figure=result.reply_numbers[p.name]
        if(groupID===group.id)selected=edit.ids[0]
        if(active.state===state&&active.section.isConnected)active.redraw()
      }catch(err){if(owner===session)report(err)}
      finally{owner.busy=false;section.inert=false}
    }
    section.oninput=e=>{
      if(e.target.id==='asset')owner.drafts.set(draftKey(),e.target.value)
    }
    section.onchange=e=>{
      if(e.target.id==='figure-group'){groupID=e.target.value;selected=null;redraw()}
      if(e.target.id==='join'&&e.target.value)run('merge',{ids:e.target.value.split(',')})
    }
    section.onkeydown=e=>{if(e.target.id==='asset'&&e.key==='Enter'&&!e.isComposing&&e.keyCode!==229){e.preventDefault();run('placeholder')}}
    section.onclick=e=>{
      const b=e.target.closest('button')
      if(!b||owner.busy)return
      const {slot,op,artwork}=b.dataset
      if(slot&&slot!==c.id){
        field('[aria-pressed=true]').setAttribute('aria-pressed',false)
        b.setAttribute('aria-pressed',true)
        selected=slot
        c=cells.find(item=>item.id===slot)
        field('.selection').innerHTML=inspector()
      }
      if(op==='inspect')return inspect(c.panel,pages)
      if(op==='export')return exportPage(b,group.id)
      if(op)run(op)
      if(artwork)run('place',{panel:artwork})
    }
    section.ondblclick=e=>{
      const slot=e.target.closest('[data-slot]')
      if(!owner.busy&&slot?.dataset.slot===c.id&&c.kind==='panel')inspect(c.panel,pages)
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
    paintBoard(field('.board'),thumbnail).catch(err=>report(err))
    observer?.disconnect()
    if(!available.length)return
    field('.tray').scrollTo(...scroll)
    // In the App each image crosses the host bridge. Stop fetching a tray once replaced.
    observer=new IntersectionObserver((entries,watch)=>{
      for(const {target:img,isIntersecting} of entries){
        if(!section.isConnected)return
        if(!isIntersecting)continue
        watch.unobserve(img)
        thumbnail(img.dataset.art).then(src=>{img.src=src}).catch(err=>report(err))
      }
    },{root:field('.tray')})
    section.querySelectorAll('.tray img').forEach(img=>observer.observe(img))
  }
}
