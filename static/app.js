'use strict';
const byId = id => document.getElementById(id);
const paths = {
  exit:'M10 4H4v16h6M9 12h12m-5-5 5 5-5 5', check:'M4 12l5 5 11-11',
  refresh: 'M20 10a8 8 0 0 0-14-4L3 9m0-6v6h6M4 14a8 8 0 0 0 14 4l3-3m0 6v-6h-6',
  plus:'M12 5v14M5 12h14', close:'M6 6l12 12m0-12L6 18', down:'M6 9l6 6 6-6',
  repo:'M5 18V5a2 2 0 0 1 2-2h12v18H7a2 2 0 0 1 0-4h12M9 7h6M9 11h3',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l3 2',
  external:'M14 4h6v6M20 4l-9 9M10 5H5a1 1 0 0 0-1 1v13a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1v-5',
  edit:'M15 5l4 4M4 16 17 3a1.5 1.5 0 0 1 2 0l2 2a1.5 1.5 0 0 1 0 2L8 20l-5 1z',
  history:'M3 4v6h6M3 10a9 9 0 1 1 2 8M12 7v5l3 2'
};

function node(tag, css='', text='') {
  const el = document.createElement(tag);
  el.className = css;
  el.textContent = text;
  return el;
}
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns,'svg');
  svg.setAttribute('class','ico');
  svg.setAttribute('viewBox','0 0 24 24');
  svg.setAttribute('aria-hidden','true');
  const path = document.createElementNS(ns,'path');
  path.setAttribute('d',paths[name]);
  svg.append(path);
  return svg;
}
document.querySelectorAll('[data-icon]').forEach(el=>el.prepend(icon(el.dataset.icon)));
function action(label, pic, onClick, css='') {
  const button = node('button',css,label);
  button.prepend(icon(pic));
  button.onclick = onClick;
  return button;
}
function link(item) {
  const a = node('a','',item.title);
  a.href = item.url;
  a.target = '_blank';
  a.rel = 'noopener noreferrer';
  a.append(icon('external'));
  return a;
}
function badge(item, ticket=false) {
  if (item.state==='open') return node('span','flag','未关闭');
  const reason = {not_planned:'已取消', duplicate:'重复'}[item.reason];
  return node('span',reason?'flag cancelled':'flag closed',reason || (ticket && item.reason==='completed'?'已完成':'已关闭'));
}
function date(s) {
  return s ? new Date(s).toLocaleString('sv-SE',{hour12:false}).slice(0,16) : '尚未取得';
}
async function api(endpoint,data) {
  const init = data===undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)
  };
  const res = await fetch('/api/'+endpoint,init);
  const json = await res.json();
  if(!res.ok) throw Error(json.error || '操作暂未完成。');
  return json;
}
const modal = byId('modal'), input = byId('input'), submit = byId('submit');
const sync = byId('sync'), selector = byId('repo'), warning = byId('warning');
let records=[], reviews=[], editing=null, leaving=false, presence, state='open', toastTimer, editAction=null;
const expanded = new Set();

function notify(message) {
  const el = byId('toast');
  el.textContent=message;
  el.hidden=false;
  clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>{el.hidden=true;},3000);
}
function showDialog(title,label,content,callback) {
  byId('dialogTitle').textContent=title;
  input.replaceChildren(...content);
  byId('invalid').hidden=true;
  submit.hidden=!label;
  submit.textContent=label;
  submit.disabled=false;
  byId('cancel').textContent=label?'取消':'关闭';
  editAction=callback;
  if(!modal.open) modal.showModal();
}
function readList(result) {
  records=result.items;
  reviews=result.reviews;
}
function blockEditor(busy) {
  for(const id of ['close','cancel','submit','exitEdit']) byId(id).disabled=busy;
  if(editing) editing.area.readOnly=busy;
}
function dialogError(err) {
  byId('invalid').hidden=false;
  byId('invalid').textContent=err.message;
}
async function dismiss() {
  if(submit.disabled) return;
  if(editing) {
    blockEditor(true);
    try {
      const edit=editing;
      clearTimeout(edit.timer);
      await edit.write;
      await api('draft',edit.data(null));
      const item=records.find(r=>r.id===edit.id);
      if(item) item.draft=null;
      clearEdit();
      render();
    } catch(err) { dialogError(err); return; }
    finally {blockEditor(false);}
  }
  modal.close();
}
function clearEdit() {
  if(editing) clearTimeout(editing.timer);
  editing=null;
  byId('exitEdit').hidden=true;
}
modal.oncancel=e=>{e.preventDefault();dismiss();};
byId('close').onclick=byId('cancel').onclick=dismiss;
byId('edit').onsubmit=async e=>{
  e.preventDefault();
  if (!editAction || submit.disabled) return;
  const current=editAction;
  blockEditor(true);
  byId('invalid').hidden=true;
  try { await current(); }
  catch(err) {
    byId('invalid').hidden=false;
    byId('invalid').textContent=err.message;
  } finally { blockEditor(false); }
};
function noteDialog(item) {
  const area=node('textarea'), hint=node('p','muted');
  area.setAttribute('aria-label','备注内容');
  area.placeholder='记下需要跟进的事…';
  area.value=item.draft ?? item.note;
  hint.id='draftStatus';
  hint.textContent=item.draft!=null?'已恢复本机草稿。':'仅保存在此电脑上。';
  const editor=crypto.randomUUID();
  const edit=editing={id:item.id,area,seq:0,write:Promise.resolve(),timer:null,
    data(value=area.value) {
      return {id:item.id,base:item.note,note:value,editor,seq:++this.seq};
    }};
  showDialog(item.note?'编辑备注':'添加备注','保存备注',[
    node('p','','#'+item.number+'  '+item.title),area,hint
  ],async ()=>{
    clearTimeout(edit.timer);
    await edit.write;
    const result=await api('note',edit.data());
    readList(result);
    clearEdit();
    modal.close(); render(); notify('备注已保存');
  });
  byId('exitEdit').hidden=false;
  byId('cancel').textContent='放弃草稿';
  area.oninput=()=>{
    edit.dirty=true;
    hint.textContent='正在暂存…';
    hint.classList.remove('failed');
    clearTimeout(edit.timer);
    edit.timer=setTimeout(()=>{
      const data=edit.data();
      edit.write=edit.write.then(()=>api('draft',data)).then(()=>{
        if(area.value===data.note) {
          edit.dirty=false;
          hint.textContent='草稿已暂存在本机。';
        }
      }).catch(err=>{
        hint.classList.add('failed');
        hint.textContent='暂存失败，请保留本页。'+err.message;
      });
    },180);
  };
  area.focus();
}
function importDialog() {
  const field=node('input');
  field.type='url'; field.required=true;
  field.placeholder='https://github.com/owner/repo/issues/123';
  field.setAttribute('aria-label','GitHub Issue 链接');
  showDialog('补录 Spec','预览',[node('p','','GitHub Issue 链接'),field,
    node('p','muted','请填写承载规格的主 Issue，确认后再加入清单。')], async ()=>{
    const preview=await api('preview',{url:field.value.trim()});
    if(!modal.open) return;
    const h=node('p');
    h.append(link(preview));
    const exists=records.some(r=>r.id===preview.id);
    showDialog(exists?'这份 Spec 已在清单中':'核对原规格',exists?'':'确认补录',[
      node('p','muted',preview.repo+'  #'+preview.number),h,badge(preview),node('p','muted',preview.summary)
    ],async ()=>{
      const data=await api('confirm',{key:preview.key});
      readList(data);
      selector.value=''; state=preview.state;
      modal.close(); render(); notify('已补录至 '+preview.repo);
    });
  });
  field.focus();
}
byId('add').onclick=byId('emptyAdd').onclick=importDialog;

function ticketList(item) {
  const panel=node('div','tickets');
  const rows=item.tickets;
  if(!rows || !rows.length) {
    panel.append(node('p','muted',rows?'暂无已关联工单':'工单待核对，请点击「手动同步」。'));
    return panel;
  }
  const done=rows.filter(r=>r.state==='closed').length;
  const summary=node('div','progress');
  const progress=node('progress');
  progress.max=rows.length; progress.value=done;
  progress.setAttribute('aria-label','直属工单关闭进度');
  summary.append(node('strong','','Tickets'),progress,node('span','','已关闭 '+done+'/'+rows.length),
    node('small','muted',Math.round(100*done/rows.length)+'%'));
  panel.append(summary);
  for (const ticket of rows) {
    const row=node('div','ticket');
    const ref=(ticket.repo===item.repo?'':ticket.repo+' ')+'#'+ticket.number;
    row.append(node('span','num',ref),link(ticket),badge(ticket,true));
    panel.append(row);
  }
  return panel;
}
function spec(item) {
  const article=node('article'), head=node('div','specTitle'), detail=node('div','details');
  article.dataset.id=item.id;
  const toggle=action('','down',()=>{
    if(expanded.has(item.id)) expanded.delete(item.id); else expanded.add(item.id);
    update();
  },'fold');
  function update() {
    const visible=expanded.has(item.id);
    toggle.setAttribute('aria-expanded',String(visible));
    toggle.setAttribute('aria-label',(visible?'收起工单':'展开工单')+' #'+item.number);
    detail.querySelector('.tickets')?.remove();
    if(visible) detail.append(ticketList(item));
  }
  const heading=node('h3');
  heading.append(link(item));
  head.append(toggle,node('span','num','#'+item.number),heading,badge(item));
  const meta=node('div','meta');
  const time=node('span','',(item.history.length?'发布于 ':'创建于 ')+date(item.history.at(-1)||item.created));
  time.prepend(icon('clock'));
  meta.append(time);
  if(item.history.length>1) meta.append(action(item.history.length+' 次发布','history',()=>{
    showDialog('发布时间','',[node('p','muted',item.title),
      ...item.history.slice().reverse().map(s=>node('p','',date(s)))]);
  }));
  meta.append(action(item.note?'编辑备注':'添加备注','edit',()=>noteDialog(item),'editnote'));
  if(item.draft!=null) meta.append(node('span','draft','有未保存草稿'));
  detail.append(node('p','summary',item.summary),meta);
  if(item.note) detail.append(node('p','note',item.note));
  if(item.error) {
    let last=' · 规格 '+date(item.seen)+' · 工单 '+date(item.tickets_at);
    detail.append(node('p','warning',item.error+last));
  }
  article.append(head,detail);
  update();
  return article;
}
function count(rows,kind) {
  return kind==='all'?rows.length:rows.filter(x=>x.state===kind).length;
}
function reviewCard(item) {
  const article=node('article'), head=node('div','specTitle'), buttons=node('div','reviewActions');
  const title=node('h3');
  title.append(link(item));
  head.append(node('span','num','#'+item.number),title);
  async function decide(action) {
    buttons.querySelectorAll('button').forEach(b=>b.disabled=true);
    try {
      readList(await api('review',{id:item.id,action}));
      render();
      notify(action==='ignore'?'已忽略，后续可用链接补录':'已收录，下次同步更新直属工单');
    } catch(err) {
      buttons.querySelectorAll('button').forEach(b=>b.disabled=false);
      notify(err.message);
    }
  }
  const original=link({...item,title:'查看原文'});
  buttons.append(original,action('忽略','close',()=>decide('ignore')),
    action('确认收录','check',()=>decide('include'),'primary'));
  article.append(head,node('p','summary',item.summary),buttons);
  return article;
}
function group(repo, all, visible) {
  const section=node('section','repo'), head=node('div','repohead');
  const logo=node('i');logo.append(icon('repo'));
  const counts=node('div','counts');
  if(state==='review') counts.textContent='待确认 '+visible.length;
  else for(const [key,label] of [['all','全部'],['open','未关闭'],['closed','已关闭']]) {
    if(counts.childNodes.length) counts.append(node('em','','/'));
    counts.append(label,node('b','',String(count(all,key))));
  }
  head.append(logo,node('h2','',repo),counts);
  section.append(head,...visible.map(state==='review'?reviewCard:spec));
  return section;
}
function render() {
  const previous=selector.value;
  const repos=Array.from(new Set([...records,...reviews].map(x=>x.repo))).sort();
  selector.replaceChildren(new Option('全部仓库',''),...repos.map(r=>new Option(r,r)));
  if(repos.includes(previous)) selector.value=previous;
  const matches=r=>!selector.value||selector.value===r.repo;
  const selected=records.filter(matches), pending=reviews.filter(matches);
  document.querySelectorAll('[data-state]').forEach(b=>{
    b.setAttribute('aria-pressed',String(state===b.dataset.state));
    b.querySelector('span').textContent=b.dataset.state==='review'?pending.length:count(selected,b.dataset.state);
  });
  const empty=byId('empty');
  empty.hidden=records.length+reviews.length>0 || state!=='open';
  const list=byId('list'); list.replaceChildren();
  for(const repo of repos) {
    const all=(state==='review'?pending:selected).filter(x=>x.repo===repo);
    const visible=all.filter(x=>state==='review'||state==='all'||x.state===state);
    if(visible.length) list.append(group(repo,all,visible));
  }
  if(!list.children.length && empty.hidden) {
    const msg={review:'暂无待确认的 Spec',closed:'暂无已关闭的 Spec',open:'暂无未关闭的 Spec',all:'暂无已收录的 Spec'};
    list.append(node('div','none',msg[state]));
  }
}
selector.onchange=render;
document.querySelectorAll('[data-state]').forEach(b=>b.onclick=()=>{state=b.dataset.state;render();});
const report=byId('report'), last=byId('last');
function showReport(result) {
  last.replaceChildren(icon('clock'),(result.errors?'上次尝试 ':'上次同步 ')+date(result.at));
  report.hidden=!result.total;
  report.replaceChildren(node('b','', '已扫描 '+result.done+'/'+result.total+' 个仓库'));
  for(const [key,label] of [['added','新增'],['updated','更新'],['closed','关闭'],['reopened','重开'],['pending','待确认']]) {
    report.append(node('span','',label+' '+result[key]));
  }
  report.append(node('span','','失败 '+Object.keys(result.failed).length));
  warning.hidden=!result.errors;
  warning.replaceChildren();
  if(result.errors) {
    warning.append((result.message || '部分记录未更新。')+' 当前保留本机数据。');
    for(const [repo,reason] of Object.entries(result.failed)) {
      const row=node('div','retry');
      row.append(node('span','',repo+' · '+reason),action('重试','refresh',()=>synchronize(false,repo)));
      warning.append(row);
    }
  }
}
async function synchronize(first=false,retry=null) {
  if(leaving||sync.disabled) return;
  sync.disabled=true;
  last.textContent='正在同步…';
  warning.hidden=report.hidden=true;
  let poll;
  try {
    if(first) {readList(await api('items'));render();}
    poll=setInterval(async ()=>{
      try {
        const p=await api('progress');
        if(!p.running||!sync.disabled||leaving) return;
        last.textContent='已扫描 '+p.done+'/'+p.total+' · 新增 '+p.added+' · '+(p.current||'正在读取仓库');
      } catch { /* The main request reports any failure. */ }
    },700);
    const result=await api('sync',{retry});
    if(leaving) return;
    readList(result);
    showReport(result);
    render();
  } catch(err) {
    if(leaving) return;
    warning.textContent='未能同步，请检查本机服务。'+err.message;
    warning.hidden=false;
    last.textContent='同步未完成';
  } finally {clearInterval(poll);sync.disabled=false;}
}
sync.onclick=()=>synchronize();

function goodbye(own) {
  presence?.close();
  if(!own && editing) {
    dialogError(Error('服务已由其他页面退出。请复制当前内容，重新打开管理台后核对草稿。'));
    return;
  }
  leaving=true;
  const end=node('section','goodbye');
  end.append(icon('check'),node('h1','',own?'已保存并退出':'本机服务已退出'),
    node('p','muted','可以关闭此页。再次使用时，请双击桌面的「Spec 管理台」。'));
  document.body.replaceChildren(end);
  if(own) window.close();
}
async function saveExit() {
  if(leaving) return;
  leaving=true;
  byId('exit').disabled=true;
  blockEditor(true);
  try {
    if(editing) {
      clearTimeout(editing.timer);
      await editing.write;
    }
    const result=await api('exit',{edit:editing?.data() ?? null});
    if(!result.saved) throw Error('请再次保存。');
    clearEdit();
    goodbye(true);
  } catch(err) {
    leaving=false;
    byId('exit').disabled=false;
    blockEditor(false);
    if(modal.open) dialogError(err);
    else {
      warning.textContent='退出未完成，请保留本页。'+err.message;
      warning.hidden=false;
    }
  }
}
byId('exit').onclick=byId('exitEdit').onclick=saveExit;
function connect() {
  presence=new EventSource('/api/presence');
  presence.onmessage=event=>{ if(event.data==='exit' && !leaving) goodbye(false); };
}
window.addEventListener('pagehide',()=>{
  presence?.close();
  if(editing?.dirty&&!leaving) {
    const data=new Blob([JSON.stringify(editing.data())],{type:'application/json'});
    navigator.sendBeacon('/api/draft',data);
  }
});
window.addEventListener('pageshow',e=>{ if(e.persisted&&!leaving) connect(); });
connect();
synchronize(true);
