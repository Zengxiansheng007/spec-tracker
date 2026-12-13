'use strict';
(() => {
  const $ = byId, reader = $('reader'), paper = $('prdPaper');
  let listing = {items: [], paths: []};
  const request = (action, data={}) => api('prd', {action, ...data});
  function button(label, onClick, css='') {
    const el = node('button', css, label);
    el.type = 'button';
    el.onclick = onClick;
    return el;
  }
  function markup(text) {
    const doc = node('div','prd-body');
    for(const line of text.split(/\r?\n/)) {
      const heading = /^(#{1,5})\s+(.+)/.exec(line);
      if(heading) doc.append(node(heading[1].length<3?'h2':'h3','',heading[2]));
      else if(line.trim()) doc.append(node('p','',line));
    }
    return doc;
  }
  async function read(item) {
    try {
      const result = await request('read',{id:item.id});
      paper.replaceChildren(node('p','muted',item.version+' · '+item.review+' · '+item.date+
        (item.review==='已确认'?' 确认':' 送审')), markup(result.body));
      reader.showModal();
      reader.scrollTop = 0;
    } catch(err) { notify(err.message); }
  }
  $('readerClose').onclick=()=>reader.close();

  function line(item) {
    const row=button('',()=>read(item),'prd-row');
    const info=node('span','prd-info');
    info.append(node('strong','',item.title),node('small','',item.summary));
    row.append(info,node('code','',item.version),node('span','flag '+(item.review==='已确认'?'':'cancelled'),item.review),
      node('time','',item.date),node('span','arrow','›'));
    return row;
  }
  function renderList() {
    const target=$('prdGroups'), groups=new Map();
    target.replaceChildren();
    $('prdCount').textContent=listing.items.length+' 份';
    for(const item of listing.items) {
      const name=item.project || '待归类';
      if(!groups.has(name)) groups.set(name,[]);
      groups.get(name).push(item);
    }
    for(const [name,items] of groups) {
      const group=node('details','repo');
      group.open=true;
      const header=node('summary','repohead');
      const mark=node('i');
      mark.append(icon('repo'));
      header.append(mark,node('h2','',name),node('small','muted',items.length+' 份'),icon('down'));
      group.append(header,...items.map(line));
      target.append(group);
    }
    if(!groups.size) target.append(node('p','none','暂无 PRD，点击「查找范围」选择人工稿。'));
  }
  function show(result) {
    listing=result;
    renderList();
  }
  function scope() {
    const extra=node('textarea');
    extra.setAttribute('aria-label','补充目录或文件');
    extra.placeholder='每行一个本机路径';
    showDialog('查找范围','保存并查找',[node('p','muted','补充目录或文件'),extra],async()=>{
      show(await request('scope',{paths:extra.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)}));
      modal.close();
    });
  }
  async function reload(scan) {
    const syncButton=$('prdSync');
    if(scan) syncButton.disabled=true;
    try { show(await request(scan?'sync':'list')); }
    catch(err) { $('prdMessage').textContent=err.message; }
    finally { if(scan) syncButton.disabled=false; }
  }
  function switchTab(prd) {
    for(const name of ['sync','add','specPanel']) $(name).hidden=prd;
    $('prdPanel').hidden=!prd;
    $('prdTab').setAttribute('aria-pressed',String(prd));
    $('specTab').setAttribute('aria-pressed',String(!prd));
    if(prd) reload(false);
  }
  $('prdTab').onclick=()=>switchTab(true);
  $('specTab').onclick=()=>switchTab(false);
  $('scope').onclick=scope;
  $('prdSync').onclick=()=>reload(true);
})();
