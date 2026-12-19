for (const f of files) {
  f.tags.category ||= '未分类';
  f.tags.sample ||= '无配方标签';
  f.search = [f.key,f.note,f.related,...Object.values(f.tags)].join(' ').toLowerCase();
}
function selector(id,label,values) {
  const select = node(node(el('filters'),'label',label),'select','');
  select.id = id;
  select.add(new Option('全部',''));
  for (const value of [...values].sort(sort)) select.add(new Option(value,value));
  select.onchange = filter;
  return select;
}
const filters = new Map();
for (const [id,label] of Object.entries(fields)) {
  const values = new Set(files.map(f => f.tags[id]).filter(Boolean));
  if (values.size) filters.set(id,selector(id,label,values));
}
const task = selector('topic','任务来源',Object.keys(topics));
task.parentNode.hidden = !Object.keys(topics).length;

function result(f) {
  const box = node(el('results'),'article','');
  const line = node(box,'div','','row');
  const name = node(line,'h3','');
  node(name,'span',f.tags.category,'tag');
  link(name,f.key.split('/').pop(),f.location);
  if (stale.has(f.key)) node(name,'span','待核','tag warn');
  locate(line,f.location);
  const tags = Object.entries(f.tags).filter(([k,v]) => k !== 'category' && !(k==='sample' && v==='无配方标签'));
  if (tags.length) node(box,'p',tags.map(([k,v]) => fields[k]+' '+v).join('　·　'));
  if (f.note) node(box,'p',f.note,'desc');
  node(box,'small',f.key);
  if (f.related) {
    const rel = node(box,'small','关联　');
    const loc = byKey.get(f.related)?.location;
    link(rel,f.related,loc);
    if (loc?.path && !loc.url) locate(rel,loc);
  }
}
let matches,shown;
function more() {
  for (const f of matches.slice(shown,shown+40)) {result(f); shown++;}
  el('total').textContent = matches.length ? '共 '+matches.length+' 份　·　已显示 '+shown : '没有匹配的文件';
  el('more').hidden = shown >= matches.length;
}
function figureName(target) {
  return target.startsWith('表') ? '表 '+target.slice(1) : '图 '+target;
}
function figureTerm(term) {
  return /^[图表]s?\d+[a-z]?$/.test(term) ? term.replace(/^图/,'') : '';
}
function matchesTerm(f,term) {
  if (/^[0-9]+号$/.test(term)) return f.tags.specimen === term.slice(0,-1);
  if (figureTerm(term)) return f.tags.figure?.toLowerCase() === figureTerm(term);
  return f.search.includes(term);
}
function filter() {
  const terms = el('query').value.trim().toLowerCase().replace(/([图表])\s+(?=s?\d)/g,'$1').split(/\s+/);
  const active = [...filters].filter(([,s]) => s.value);
  const sources = task.value ? new Set(topics[task.value].sources) : null;
  matches = files.filter(f => (!sources || sources.has(f.key))
    && active.every(([id,s]) => f.tags[id] === s.value)
    && terms.every(term => matchesTerm(f,term)));
  shown = 0;
  el('results').replaceChildren();
  more();
}
function reset(topic='') {
  el('query').value = '';
  for (const s of filters.values()) s.value = '';
  task.value = topic;
  filter();
}
el('query').oninput = filter;
el('more').onclick = more;
el('clear').onclick = () => reset();
filter();

// A revision replaces one series only. A figure can span several topics and tables.
const plotGroups = new Map();
for (const item of plotData) {
  const key = JSON.stringify([item.figure.toLowerCase(), item.topic, item.series || '']);
  if (!plotGroups.has(key)) plotGroups.set(key, []);
  plotGroups.get(key).push(item);
}
const tables = [...plotGroups.values()].map(rows => {
  rows.sort((a,b) => Number(b.current) - Number(a.current) || Date.parse(b.at) - Date.parse(a.at));
  const {figure,topic,series} = rows[0];
  const search = [figure,topic,series,...rows.map(r => r.title)].join(' ').toLowerCase();
  return {figure,topic,series,rows,search};
}).sort((a,b) => sort(a.figure,b.figure) || sort(a.topic,b.topic) || sort(a.series,b.series));

function tablePrompt(item) {
  const {figure,topic,series,sha256} = item;
  const request = JSON.stringify({op:'plot_data',figure,topic,series:series || ""});
  return '先读「'+el('agents').textContent+'」，用 '+request+' 查询'+figureName(figure)+' 的绘图表。'+(series?'':'只用系列名为空的一组。')+'\n'+
    '核对当前版本（SHA-256 '+sha256+'）、单位、本组纳入试件和排除记录。若表已过期、版本不符或来源待核，先停下向我确认。\n'+
    '按该表及本组排除记录作图，不直接用仪器原始曲线，不自行增删试件。原件只读，完成后归档。';
}
function tableVersion(host,item) {
  const line = node(host,'div','','tableLine');
  const name = node(line,'div','','tableName');
  const title = node(name,'h3','');
  node(title,'span',figureName(item.figure),'figureNumber');
  node(title,'span',item.title);
  if (item.outdated) node(title,'span','已过期','tag warn');
  const date = new Date(item.at).toLocaleString('zh-CN',{hour12:false});
  node(name,'div',[item.topic,item.series,date].filter(Boolean).join('　·　'),'sub');
  const actions = node(line,'div','','tableActions');
  if (url(item.location)) {
    const open = link(actions,local?'下载绘图表':'打开绘图表',item.location,'link');
    icon(open,'open');
  }
  locate(actions,item.location);
  if (item.current && !item.outdated && item.location?.path) {
    const send = node(actions,'button','复制给 AI','primary');
    send.onclick = () => copy(send,tablePrompt(item));
  }
  if (item.included?.length || item.excluded?.length) {
    const selection = node(host,'div','','selection');
    if (item.included?.length) {
      node(selection,'span','纳入试件','sub');
      node(selection,'div',item.included.join('、'));
    }
    if (item.excluded?.length) {
      node(selection,'span','排除记录','sub');
      const list = node(selection,'div','');
      for (const {specimen,reason} of item.excluded) node(list,'div',[specimen,reason].filter(Boolean).join('　'));
    }
  }
}
function listTables() {
  const host = el('plotList');
  host.replaceChildren();
  const query = el('plotQuery').value.trim().toLowerCase().replace(/([图表])\s+(?=s?\d)/g,'$1');
  const terms = query.split(/\s+/);
  const matches = tables.filter(t => terms.every(term => figureTerm(term)
    ? t.figure.toLowerCase() === figureTerm(term) : t.search.includes(term)));
  const count = new Set(matches.map(t => t.figure.toLowerCase())).size;
  el('plotCount').textContent = count ? count+' 个图号' : '';
  if (!tables.length) {
    el('plotQuery').parentElement.hidden = true;
    node(host,'p','还没有绘图表。请让 AI 按图号和系列单独保存整理好的数据，仪器原件仍在资料库。','sub');
  } else if (!count) node(host,'p','没有匹配的绘图数据。','sub');
  for (const {rows} of matches) {
    const card = node(host,'article','');
    const latest = rows[0];
    const past = rows.filter(r => !r.current);
    if (latest.current) tableVersion(card,latest);
    else node(card,'h3',[figureName(latest.figure),latest.title,latest.topic,latest.series].filter(Boolean).join(' · '));
    if (past.length) {
      const history = node(card,'details','');
      node(history,'summary','历史版本 · '+past.length);
      for (const item of past) tableVersion(node(history,'div','','pastTable'),item);
    }
  }
}
el('plotQuery').oninput = listTables;
listTables();

function paperPrompt(item) {
  const query = item ? {op:'paper',kind:item.kind,number:item.number} : {op:'paper'};
  return '先读「'+el('agents').textContent+'」，用 '+JSON.stringify(query)+' 核对论文图表提纲。\n'+
    (item ? '只讨论这一项。核对各分图的内容、排布、关联原件和绘图表。' : '请与我梳理这篇论文需要哪些图表、各自说明什么、分图放什么和怎么排。')+
    '依据有变化时先复核。按我们的对话更新提纲草稿，未定项留空。原件只读，不自行取舍试件。';
}
function paperCell(row,panel) {
  const {label,text,target,tables,sources,review} = panel;
  const cell = node(row,'div','','paperCell');
  cell.dataset.target = target;
  if (label) node(cell,'span',label,'panelLetter');
  node(cell,'h3',label ? text || '内容待定' : '关联数据');
  const actions = node(cell,'div','','panelLinks');
  if (tables || review) {
    const b = node(actions,'button',tables?'绘图表 '+tables:'','panelTables');
    if (review) node(b,'span',review+' 份待核','panelReview');
    b.setAttribute('aria-label',figureName(target)+' 绘图表 '+tables+' 份，待核 '+review+' 份');
    b.onclick = () => {el('plotQuery').value=figureName(target); listTables(); show('plot-data')};
  }
  if (sources) {
    const b = node(actions,'button','原件 '+sources,'panelSources');
    b.setAttribute('aria-label',figureName(target)+' 原件 '+sources+' 份');
    b.onclick = () => {reset(); el('query').value=figureName(target); filter(); show('files')};
  }
  if (!tables && !review && !sources) actions.remove();
}
function paperDetail(item) {
  const host = el('paperDetail');
  host.replaceChildren();
  const line = node(host,'div','','paperHeading');
  const title = node(line,'h2','');
  node(title,'span',paperNumber(item),'figureNumber');
  node(title,'span',item.title || '标题待定');
  if(item.outdated) node(title,'span','提纲依据待核','tag warn');
  if(item.kind==='figure' && item.canvas?.tiles?.length) {
    const canvas=node(line,'button','拼图画布','link');
    canvas.id='openCanvas';
    icon(canvas,'grid');
    canvas.onclick=()=>openCanvas(item);
  }
  const send = node(line,'button','复制给 AI','primary');
  send.id='paperCopy';
  send.onclick=()=>copy(send,paperPrompt(item));
  if (item.note) {
    const note=node(host,'details','','paperNote');
    node(note,'summary','提纲备注');
    node(note,'p',item.note,'sub');
  }
  const layout = node(host,'div','');
  layout.id='paperLayout';
  const byLabel = new Map(item.panels.map(p=>[p.label,p]));
  if (item.layout.length) {
    for (const labels of item.layout) {
      const row = node(layout,'div','','paperRow');
      for (const label of labels) paperCell(row,byLabel.get(label));
    }
  } else {
    if (item.panels.length>1) node(layout,'p','分图排布待定','sub');
    for (const panel of item.panels) paperCell(layout,panel);
  }
}
function paperNumber(item) {
  return (item.kind==='table'?'表 ':'图 ')+item.number;
}
function paperIndex(items) {
  const list = el('paperList');
  if (!items.length) {
    list.closest('.paperShell').hidden=true;
    el('paperEmpty').hidden=false;
    el('paperStart').onclick=e=>copy(e.currentTarget,paperPrompt());
    return;
  }
  const figures=items.filter(i=>i.kind==='figure').length;
  el('paperCount').textContent=[figures && figures+' 图',items.length-figures && (items.length-figures)+' 表'].filter(Boolean).join(' · ');
  const picker = node(list.parentElement,'select','');
  picker.id='paperPicker';
  picker.setAttribute('aria-label','选择论文图表');
  const buttons = [];
  let group;
  for (const [i,item] of items.entries()) {
    const label = item.number.startsWith('S') ? (item.kind==='figure'?'补充图':'补充表') : '正文';
    if (group?.label!==label) {
      node(list,'div',label,'paperGroup');
      group=node(picker,'optgroup','');
      group.label=label;
    }
    const b = node(list,'button','');
    buttons.push(b);
    node(b,'span',paperNumber(item),'figureNumber');
    node(b,'span',item.title || '标题待定');
    b.title=paperNumber(item)+' '+item.title;
    node(group,'option',b.title).value=String(i);
    b.onclick=()=>{
      picker.value=String(i);
      for (const entry of buttons) entry.setAttribute('aria-pressed',String(b===entry));
      paperDetail(item);
    };
  }
  picker.onchange=()=>buttons[picker.selectedIndex].click();
  buttons[0].click();
}
paperIndex(D.paper || []);

if (pending.length) {
  const box = node(el('summaries'),'details','');
  node(box,'summary','试样或关联文件有变化，'+pending.length+' 项标注待核');
  for (const key of pending) link(node(box,'small',''),key,byKey.get(key)?.location);
}
for (const [id,t] of Object.entries(topics)) {
  const card = node(el('summaries'),'article','');
  const line = node(card,'div','','row');
  const title = node(line,'h3',id+'　');
  if (t.stale.length) node(title,'span',t.stale.length+' 项待核','tag warn');
  if (t.sources.length) {
    const b = node(line,'button','查看来源 · '+t.sources.length);
    b.onclick = () => {reset(id); show('files'); el('query').focus();};
  }
  if (t.stale.length) {
    const past = node(card,'details','');
    node(past,'summary','历史摘要（来源待核）');
    node(past,'p',t.summary,'desc');
  } else node(card,'p',t.summary || '暂无摘要','desc');
  for (const key of t.stale) link(node(card,'small','待核　'),key,byKey.get(key)?.location);
}
if (!Object.keys(topics).length) node(el('summaries'),'p','暂无任务摘要。','sub');
const labels={open:'待确认',working:'暂用',confirmed:'已确认',review:'来源待核',retired:'已撤回',done:'已完成',paused:'已暂停',abandoned:'已放弃'};
for(const [topic,records] of Object.entries(decisions)){
  for(const r of records){
    const a=node(el('notes'),'article','');
    const heading=node(a,'h3','');
    node(heading,'span',labels[r.state]||r.state,'tag '+(['open','review'].includes(r.state)?'warn':r.state==='confirmed'?'good':''));
    heading.append(topic+' · '+(r.text||r.key));
    if(r.reason)node(a,'p',r.reason,'sub');
    if(r.basis)node(a,'small','依据　'+r.basis);
  }
}
if(!el('notes').children.length)node(el('notes'),'p','当前没有已登记的取舍或待确认问题。','minor');
for(const h of archive){
  const card=node(el('history'),'article','');
  const line=node(card,'div','','row');
  const heading=node(line,'h3',h.topic);
  if(h.relay)node(heading,'span',h.outdated?'来源待核':labels[h.relay.status],'tag '+(h.outdated?'warn':''));
  node(line,'small',new Date(h.at).toLocaleString('zh-CN',{hour12:false}));
  const target=h.outdated?node(card,'details',''):card;
  if(h.outdated)node(target,'summary','来源有变化，展开历史记录');
  node(target,'p',h.summary);
  if(h.next)node(target,'p','下一步　'+h.next,'desc');
  const info=node(target,'div','','row');
  link(info,'查看归档回执 ↗',h.location,'link');locate(info,h.location);
  if(h.files.length){
    const box=node(target,'details','');
    node(box,'summary','归档附件 · '+h.files.length);
    for(const f of h.files)rowFile(box,f,f.path.split('/').at(-2));
  }
}
if(!archive.length)node(el('history'),'p','暂无归档记录。','minor');
home();show(location.hash.slice(1),false);

if(local){
  const watch=/^#watch-([Ss]?[1-9][0-9]{0,3})-([a-f0-9-]{36})$/.exec(location.hash);
  if(watch){
    const entry=D.paper.find(e=>e.kind==="figure" && e.number===watch[1]);
    if(entry)openCanvas(entry,watch[2]);
  }
}
