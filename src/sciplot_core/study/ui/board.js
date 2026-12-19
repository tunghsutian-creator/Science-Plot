// The same board is used by the site and by the project CLI. Keep decisions separate.
let board=D.board, revision=D.generation, editing=null;
const editor=el('editor'), todoList=el('todoList');
const textField=el('editText'), topicPicker=el('editTopic');
for(const topic of Object.keys(topics))topicPicker.add(new Option(topic,topic));
for(const dlg of [editor,todoList])dlg.querySelector('.close').onclick=()=>dlg.close();
function saveError(message) {
  if(editor.open){el('boardError').hidden=false;el('boardError').textContent=message}
  else if(todoList.open){
    let warning=el('listError')||node(todoList,'p','','warning');
    warning.id='listError';warning.setAttribute('role','alert');warning.textContent=message;
  }else notify(message,7500);
}
async function saveBoard(change) {
  if(!local){showHelp();return false}
  if(busy){saveError('正在保存，请稍后再试');return false}
  busy=true;
  try{
    const r=await post('board',{headers:{'Content-Type':'application/json'},body:JSON.stringify({generation:revision,...change})});
    board={journal:r.journal,todos:r.todos};
    revision=r.generation;
    el('listError')?.remove();
    renderBoard();
    return true;
  } catch(err){
    saveError(err instanceof TypeError||err instanceof SyntaxError?lost:err.message);
    return false;
  } finally{busy=false}
}
function editTask(item=null,journal=false){
  if(!local){showHelp();return}
  if(busy)return;
  editing={item,journal};
  el('editTitle').textContent=journal?'目标期刊':item?'编辑待办':'添加待办';
  el('boardError').hidden=true;
  textField.maxLength=journal?160:240;
  textField.required=!journal;
  textField.value=journal?board.journal:(item?.text||'');
  textField.placeholder=journal?'输入期刊名称':'接下来要做什么？';
  el('topicLabel').hidden=journal;
  topicPicker.value=item?.topic||'';
  el('removeTodo').hidden=!item;
  el('removeTodo').textContent='删除';
  el('sendTodo').hidden=!item||item.done;
  editor.showModal();
  textField.focus();
}
el('journal').onclick=()=>editTask(null,true);
el('allTodos').onclick=()=>todoList.showModal();
el('addTask').onclick=()=>editTask();
el('editForm').onsubmit=async e=>{
  e.preventDefault();
  const {item,journal}=editing;
  const text=textField.value.trim();
  if(!journal&&!text){textField.focus();return}
  const update=journal?{action:'journal',text}:
       {action:item?'edit':'add',id:item?.id,text,topic:topicPicker.value};
  if(await saveBoard(update))editor.close();
};
el('removeTodo').onclick=async e=>{
  if(e.currentTarget.textContent==='删除'){e.currentTarget.textContent='确认删除';return}
  if(await saveBoard({action:'remove',id:editing.item.id}))editor.close();
};
el('sendTodo').onclick=async e=>{
  const item=editing.item;
  if(item.text!==textField.value.trim()||item.topic!==topicPicker.value){
    saveError('请先保存修改，再复制给 AI。');return;
  }
  const button=e.currentTarget;
  editor.close();
  if(todoList.open)todoList.close();
  await copy(button,prompt.textContent+'\n请接手课题待办「'+item.text+'」'+(item.topic?'，主题「'+item.topic+'」':'')+
     '。用 board 核对编号 '+item.id+'。实际完成并归档后再调用 board，以 action=complete、id 和最新 generation 标为完成。');
};
el('quick').onsubmit=async e=>{
  e.preventDefault();const entry=el('quickText'),text=entry.value.trim();
  if(!text){entry.focus();return}
  if(await saveBoard({action:'add',text})){
    if(entry.value.trim()===text)entry.value='';
    entry.focus();
  }
};
function todoLine(host,item){
  const row=node(host,'div','','todo'+(item.done?' checked':''));
  const toggle=node(row,'button','','toggle');
  toggle.setAttribute('role','checkbox');
  toggle.setAttribute('aria-label',item.text);
  toggle.setAttribute('aria-checked',String(item.done));
  if(item.done)icon(toggle,'check');
  toggle.onclick=()=>saveBoard({action:item.done?'reopen':'complete',id:item.id});
  const open=node(row,'button','','taskLabel');
  node(open,'span',item.text);
  if(item.topic)node(open,'span',item.topic,'topic');
  open.title=item.text;
  open.onclick=()=>editTask(item);
  if(!local){toggle.disabled=true;open.disabled=true}
}
function renderBoard(){
  const open=board.todos.filter(t=>!t.done),done=board.todos.filter(t=>t.done);
  const j=el('journal');
  j.querySelector('span').textContent=board.journal||'';
  j.title=board.journal||'设置目标期刊';
  j.hidden=!local&&!board.journal;
  el('quick').hidden=!local;
  el('addTask').hidden=!local;
  el('allTodos').hidden=!board.todos.length;
  el('allTodos').firstChild.nodeValue=open.length>3?'全部 '+open.length+' 项 ':done.length?'已完成 '+done.length+' 项 ':'全部待办 ';
  el('doneTasks').hidden=!done.length;
  el('doneTasks').querySelector('summary').textContent='已完成 · '+done.length;
  for(const id of ['today','openList','doneList'])el(id).replaceChildren();
  for(const item of open.slice(0,3))todoLine(el('today'),item);
  for(const item of open)todoLine(el('openList'),item);
  for(const item of done)todoLine(el('doneList'),item);
  if(!open.length){
    const message=done.length?'待办已全部完成':'还没有待办';
    node(el('openList'),'p',message,'sub');
    const empty=node(el('today'),'div','','clearDay');
    icon(empty,'check');node(empty,'span',message);
  }
}
renderBoard();
