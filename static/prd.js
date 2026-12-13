'use strict';
(() => {
  const $ = byId, reader = $('reader'), paper = $('prdPaper');
  let listing = {items: [], roots: {}, candidates: []};
  const request = (action, data={}) => api('prd', {action, ...data});
  function button(label, onClick, css='') {
    const el = node('button', css, label);
    el.type = 'button';
    el.onclick = onClick;
    return el;
  }
  function formatted(tag, value) {
    const el=node(tag);
    // Insert text nodes only. Links and embedded HTML in manuscripts never execute.
    for(const part of value.split(/(\*\*[^*\n]+\*\*|\x60[^\x60\n]+\x60|\[[^\]\n]+\]\([^)]+\))/g)) {
      if(part.startsWith('**') && part.endsWith('**')) el.append(node('strong','',part.slice(2,-2)));
      else if(part.startsWith('\x60') && part.endsWith('\x60')) el.append(node('code','',part.slice(1,-1)));
      else if(part.startsWith('[') && part.includes('](')) {
        const ref=node('span','ref-label',part.slice(1,part.indexOf('](')));
        ref.title=part.slice(part.indexOf('](')+2,-1);
        el.append(ref);
      } else el.append(part);
    }
    return el;
  }
  function markup(text) {
    const doc=node('div','prd-body');
    let table, block;
    for(const line of text.split(/\r?\n/)) {
      if(line.startsWith('\x60\x60\x60')) {
        block=block?null:node('pre');
        if(block) doc.append(block);
        continue;
      }
      if(block) { block.append(line+'\n'); continue; }
      if(/^\s*\|.+\|\s*$/.test(line)) {
        const cells=line.trim().slice(1,-1).split('|').map(v=>v.trim());
        if(cells.every(s=>/^:?-+:?$/.test(s))) continue;
        const tag=table?'td':'th';
        if(!table) { table=node('table'); doc.append(table); }
        const row=table.insertRow();
        for(const value of cells) row.append(formatted(tag,value));
        continue;
      }
      table=null;
      if(!line.trim() || /^<a (id|name)=.*><\/a>$/.test(line)) continue;
      const heading=/^(#{1,5})\s+(.+)/.exec(line);
      if(heading) doc.append(formatted(heading[1].length<3?'h2':'h3',heading[2]));
      else doc.append(formatted('p',line));
    }
    return doc;
  }
  function ownership(item) {
    const section=node('section','origins');
    const display=groups=>Object.entries(groups).map(([k,v])=>k+' · '+v).join('，')||'待归类';
    section.append(node('p','',display(item.groups)));
    for(const [group,source] of Object.entries(item.changes || {}))
      section.append(node('p','muted',group+' · '+source));
    async function assign(data) {
      show(await request('assign',{id:item.id,...data}));
      const current=listing.items.find(x=>x.id===item.id);
      section.replaceWith(ownership(current));
    }
    section.append(button('更正归属',()=>{
      const fields=['项目','Skill'].map((kind,i)=>{
        const field=node('input');
        field.setAttribute('aria-label',['普通项目','关联 Skill'][i]);
        field.placeholder='多个名称用顿号分隔';
        const prefix=kind+'/';
        field.value=Object.keys(item.groups).filter(k=>k.startsWith(prefix)).map(k=>k.slice(prefix.length)).join('、');
        return field;
      });
      showDialog('更正归属','保存归属',[node('p','','普通项目'),fields[0],node('p','','关联 Skill'),fields[1]],async()=>{
        await assign({project:fields[0].value,skills:fields[1].value});
        modal.close();
      });
    }));
    if(item.manual) {
      section.append(button('撤销更正',()=>assign({undo:true}).catch(e=>notify(e.message))));
      if(Object.keys(item.groups).sort().join()!==Object.keys(item.suggested).sort().join())
        section.append(node('p','warning','手动归属与自动建议不同，已保留你的选择。自动建议 · '+display(item.suggested)));
    }
    return section;
  }
  function visitSpec(spec) {
    modal.close();
    reader.close();
    switchTab(false);
    selector.value=spec.repo;
    state=spec.state;
    expanded.add(spec.id);
    render();
    const target=Array.from($('list').querySelectorAll('article')).find(n=>n.dataset.id===spec.id);
    target?.scrollIntoView({block:'center'});
    target?.querySelector('a')?.focus({preventScroll:true});
  }

  function resources(item, edition) {
    const bar=node('div','read-tools');
    const refs=edition.resources || {};
    for(const [label,targets] of Object.entries(refs)) {
      targets.forEach((path,index)=>{
        const btn=button(label+(targets.length>1?' '+(index+1):''), async()=>{
          const content=[];
          try {
            if(label==='关联 Spec') {
              const spec=records.find(r=>r.url.toLowerCase()===path.toLowerCase());
              if(spec) content.push(node('p','muted',spec.repo+' · #'+spec.number),node('h3','',spec.title),
                node('p','',spec.summary),button('前往规格清单',()=>visitSpec(spec),'primary'));
              else content.push(node('p','','本机尚未收录这份规格。'),node('p','muted',path));
            } else {
              const result=await request('read',{id:item.id,version:edition.version,resource:label,index});
              if(!result.body) {
                btn.disabled=true;
                btn.textContent=label+'暂不可用';
                return;
              }
              content.push(markup(result.body));
            }
            if(!reader.open) return;
            showDialog(label,'',content);
            $('cancel').textContent='关闭预览';
          } catch(err) {notify(err.message);}
        });
        bar.append(btn);
      });
    }
    if(!refs['关联 Spec']) bar.append(node('small','muted','暂无关联 Spec'));
    return bar;
  }

  async function read(item, edition=item) {
    try {
      const result = await request('read',{id:item.id,version:edition.version});
      if(!result.body) throw Error('原稿暂不可用，请同步 PRD。');
      reader.dataset.uid=item.id;
      reader.dataset.version=edition.version;
      const versions=[item,...item.history];
      const select=node('select','history');
      select.setAttribute('aria-label','历史版本');
      versions.forEach((v,i)=>select.add(new Option((i?'历史版本 · ':'最新送审 · ')+v.version+' '+v.review,i)));
      versions.forEach((v,i)=>{ if(v.access) {select.options[i].disabled=true;select.options[i].text+=' · '+v.access;} });
      select.value=String(versions.indexOf(edition));
      select.onchange=()=>read(item,versions[Number(select.value)]);
      paper.replaceChildren(resources(item,edition),select,node('p','muted',edition.version+' · '+edition.review+' · '+edition.date+
        (edition.review==='已确认'?' 确认':' 送审')), ownership(item),markup(result.body));
      if(!reader.open) reader.showModal();
      reader.scrollTop = 0;
    } catch(err) { notify(err.message); }
  }
  const rescan=button('同步 PRD',()=>reload(true));
  $('readerClose').before(rescan);
  reader.onclose=()=>{paper.replaceChildren();};
  $('readerClose').onclick=()=>reader.close();

  function line(item, reason) {
    const row=button('',()=>read(item),'prd-row');
    const info=node('span','prd-info');
    info.append(node('strong','',item.title),node('small','',item.summary));
    if(item.access) {
      row.disabled=true;
      info.append(node('small','',item.access+(item.problem?' · '+item.problem+' · 上次核实 '+date(item.checked):'')));
      if(!item.problem) {
        row.append(info,node('span','flag cancelled',item.access));
        return row;
      }
    }
    if(item.origin==='由访谈记录匹配') {
      const why=node('small','',item.origin+' · '+item.interview);
      why.title=item.interview;
      info.append(why);
    }
    row.append(info,node('small','prd-reason',reason),node('code','',item.version),node('span','flag '+(item.review==='已确认'?'':'cancelled'),item.review),
      node('time','',item.date),node('span','arrow','›'));
    return row;
  }
  const filters=node('div','prd-filters'), search=node('input'), folded=new Set();
  let filter='全部';
  search.type='search';
  search.placeholder='搜索名称、简介或分组';
  search.oninput=()=>renderList();
  const options=['全部','Skill','普通项目','待归类'];
  const tabs=options.map(label=>button(label,()=>{filter=label;renderList();}));
  filters.append(...tabs,search);
  $('prdGroups').before(filters);

  function renderList() {
    tabs.forEach((tab,i)=>tab.setAttribute('aria-pressed',String(filter===options[i])));
    const target=$('prdGroups'), groups=new Map();
    target.replaceChildren();
    $('prdCount').textContent=listing.items.length+' 份';
    for(const item of listing.items) {
      const entries=Object.entries(item.groups);
      if(!entries.length) entries.push(['待归类','待归类']);
      for(const [name,reason] of entries) {
        const category=name.startsWith('项目/')?'普通项目':name.split('/')[0];
        if(filter!=='全部' && filter!==category) continue;
        const fields=[name,reason,item.title,item.summary];
        if(!fields.join(' ').toLowerCase().includes(search.value.trim().toLowerCase())) continue;
        if(!groups.has(name)) groups.set(name,[]);
        groups.get(name).push({item,reason});
      }
    }
    for(const [name,items] of groups) {
      const group=node('details','repo');
      group.open=!folded.has(name);
      group.ontoggle=()=>{if(group.isConnected) group.open?folded.delete(name):folded.add(name);};
      const header=node('summary','repohead');
      const mark=node('i');
      mark.append(icon('repo'));
      header.append(mark,node('h2','',name.replace('项目/','普通项目 · ').replace('Skill/','Skill · ')),node('small','muted',items.length+' 份'),icon('down'));
      group.append(header,...items.map(({item,reason})=>line(item,reason)));
      target.append(group);
    }
    if(filter==='全部' && listing.candidates.length) {
      const box=node('details','repo');
      box.open=true;
      box.append(node('summary','repohead','来源待核对与本机决定'));
      for(const candidate of listing.candidates) {
        const row=node('div','decision');
        row.append(node('span','',candidate.title+' · '+candidate.path));
        function decide(choice) {
          request('decide',{id:candidate.id,choice}).then(show).catch(err=>notify(err.message));
        }
        if(candidate.choice) row.append(button(candidate.choice==='ignore'?'撤销忽略':'撤销收录',()=>decide('')));
        else row.append(button('收录',()=>decide('include')),button('忽略',()=>decide('ignore')));
        box.append(row);
      }
      target.append(box);
    }
    if(!groups.size) target.append(node('p','none',listing.items.length?'未找到匹配的 PRD。':'暂无 PRD，点击「查找范围」选择人工稿。'));
  }
  function show(result) {
    listing=result;
    const current=listing.items.find(x=>x.id===reader.dataset.uid);
    if(reader.open && (!current || current.access || ![current,...current.history].some(
        v=>v.version===reader.dataset.version&&!v.access))) {
      modal.close();
      input.replaceChildren();
      reader.close();
      paper.replaceChildren();
    }
    renderList();
  }
  function scope() {
    const extra=node('textarea');
    extra.setAttribute('aria-label','补充目录或文件');
    extra.placeholder='每行一个本机路径';
    const options=node('div','scope-options');
    for(const [path,active] of Object.entries(listing.roots)) {
      const label=node('label'), check=node('input');
      check.type='checkbox';
      check.checked=active;
      check.value=path;
      label.append(check,path);
      options.append(label);
    }
    showDialog('查找范围','保存并查找',[options,node('p','muted','补充目录或文件'),extra],async()=>{
      const selected=Array.from(options.querySelectorAll(':checked'),c=>c.value);
      show(await request('scope',{selected,paths:extra.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)}));
      modal.close();
    });
  }
  async function reload(scan) {
    const syncButton=$('prdSync');
    if(scan) syncButton.disabled=rescan.disabled=true;
    try {
      const result=scan?await request('sync'):await api('prd');
      $('prdMessage').textContent='';
      show(result);
    }
    catch(err) { $('prdMessage').textContent=err.message; }
    finally { if(scan) syncButton.disabled=rescan.disabled=false; }
  }
  function switchTab(prd) {
    for(const name of ['sync','add','specPanel']) $(name).hidden=prd;
    $('prdPanel').hidden=!prd;
    $('prdTab').setAttribute('aria-pressed',String(prd));
    $('specTab').setAttribute('aria-pressed',String(!prd));
    if(prd) startup.then(()=>reload(false));
  }
  $('prdTab').onclick=()=>switchTab(true);
  $('specTab').onclick=()=>switchTab(false);
  $('scope').onclick=async()=>{await startup; scope();};
  $('prdSync').onclick=()=>reload(true);
  const startup=reload(true);
})();
