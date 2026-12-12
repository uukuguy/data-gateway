'use strict';
const $=id=>document.getElementById(id);
let ticket=null,preview=null,refreshTicket=null;
function message(text,error=false){$('message').className=error?'error':'ok';$('message').textContent=text;}
async function api(payload){
 const response=await fetch('/api/toolsets/manage',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
 const value=await response.json();if(!response.ok)throw Error(value.error||'操作失败');return value;
}
function download(value,name){
 const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)+'\n'],{type:'application/json'}));
 const link=document.createElement('a');link.href=url;link.download=name.replace(/[^\w.\-]/g,'_')+'.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function edit(value){
 $('contract-json').value=JSON.stringify(value,null,2);preview=null;refreshTicket=null;$('import-contract').disabled=true;
 $('removal-confirmation').hidden=true;$('allow-removals').checked=false;
}
function showPreview(result){
 edit(result.document);preview=result.preview;refreshTicket=result.ticket||null;
 const docs=result.document.registrations||[result.document];
 $('contract-preview').textContent=JSON.stringify({上游刷新:result.refresh,
  注册:docs.map(d=>({标识:d.registration_id,工具集:d.title,提供方:d.provider,版本:d.version,范围:d.scope,
   可接入工具:d.tools.map(t=>t.name),待处理:d.metadata?.mcp_refresh?.pending_tools||[]})),
  新增:preview.added,修改:preview.modified,移除:preview.removed,未变化:preview.unchanged,重命名:preview.renamed,修改字段:preview.tool_changes},null,2);
 $('removal-confirmation').hidden=preview.removed.length===0;$('import-contract').disabled=false;
}
async function validate(){
 const result=await api({action:'validate_contract',document:JSON.parse($('contract-json').value)});
 showPreview(result);message('契约有效。请核对差异；发布时继续检查实现、环境和上游契约。');
}
async function refreshProvider(connectionId,element){
 element.disabled=true;message('正在从上游读取完整工具目录和分类，生成变更预览…');
 try{
  const result=await api({action:'refresh_mcp',connection_id:connectionId});showPreview(result);
  const state=result.refresh;
  message(state.classification_message+' 发现 '+state.discovered+' 个工具，'+state.ready.length+' 个具备接入契约，'+state.pending.length+' 个待处理。请核对预览后点击“导入到运行管理”。');
  $('contract-preview').scrollIntoView({behavior:'smooth',block:'start'});
 }catch(error){message(error.message+'；未修改现有注册。',true);}finally{element.disabled=false;}
}
$('contract-file').onchange=async()=>{
 const file=$('contract-file').files[0];if(!file)return;
 $('contract-file').value='';
 try{if(file.size>8*1024*1024)throw Error('契约文件超过8MB');edit(JSON.parse(await file.text()));await validate();}catch(error){message(error.message,true);}
};
$('contract-json').oninput=()=>{refreshTicket=null;preview=null;$('import-contract').disabled=true;};
$('validate-contract').onclick=async()=>{try{await validate();}catch(error){message(error.message,true);}};
$('import-contract').onclick=async()=>{
 if(!preview){message('请先预览变更。',true);return;}
 if(preview.removed.length&&!$('allow-removals').checked){message('本次将移除工具，请确认影响后再发布。',true);return;}
 $('import-contract').disabled=true;
 try{
  const request=refreshTicket?{action:'apply_mcp_refresh',ticket:refreshTicket}:{action:'import_contract',document:JSON.parse($('contract-json').value)};
  const result=await api({...request,generation:preview.generation,allow_removals:$('allow-removals').checked});
  $('done').hidden=false;$('result').textContent='契约已保存，当前共 '+result.toolsets.length+' 个工具集。';
  preview=null;message(admissionMessage(result));await loadCatalog();
 }catch(error){message(error.message,true);$('import-contract').disabled=false;}
};
function admissionMessage(result){
 const groups=result.toolsets||[];
 const title=id=>{const group=groups.find(item=>item.id===id);return group&&group.title||id;};
 const held=(result.held_toolsets||[]).map(title);
 const updated=(result.updated_toolsets||[]).map(title);
 const parts=[];
 if(updated.length)parts.push('已开通的工具集已按这次读取更新：'+updated.join('、'));
 if(held.length)parts.push('已导入：'+held.join('、')+'。已在工作台，还没有开通。在卡片上开通后，外部客户端才能调用');
 return parts.length?parts.join('。')+'。':'契约已更新。已开通的工具集立即使用新契约，不必重启网关。';
}
async function activate(scope,enabled){
 try{await api({action:'set_activation',...scope,enabled});const provider=Object.prototype.hasOwnProperty.call(scope,'provider_id');message(provider?(enabled?'已上线。此前开通的工具集重新进入外部目录，停用的仍停用，不必重启。':'已下线。工具已从外部目录收回，各工具集自己的开通或停用状态仍保留。'):(enabled?'已开通。当前网关立即提供这些工具，不必重启。客户端刷新工具目录后可调用。':'已停用。当前网关立即收回这些工具，不必重启。再开通即可恢复。'));await loadCatalog();}
 catch(error){message(error.message,true);}
}
async function exportContract(scope,name){
 try{download(await api({action:'export_contract',...scope}),name);}catch(error){message(error.message,true);}
}
function button(label,handler){const element=document.createElement('button');element.textContent=label;element.onclick=handler;return element;}
async function revisions(registration,container){
 try{
  const result=await api({action:'history',registration_id:registration.registration_id});container.replaceChildren();
  if(!result.revisions.length){container.textContent='尚无覆盖修订；当前为随软件预注册版本。';return;}
  for(const revision of result.revisions){
   const row=document.createElement('div');const label=document.createElement('span');label.textContent=revision.version+' · '+revision.revision.slice(0,12)+' · '+revision.tools.length+' 个工具 ';
   row.append(label,button('加载此版本并预览回退',async()=>{try{edit(await api({action:'export_revision',registration_id:registration.registration_id,revision:revision.revision}));await validate();$('contract-json').scrollIntoView({behavior:'smooth'});}catch(error){message(error.message,true);}}));container.append(row);
  }
 }catch(error){message(error.message,true);}
}
function providerKey(group){return (group.metadata&&group.metadata.provider_id)||group.provider||'未标明提供方';}
function toolsetLocked(group){const levels=new Set((group.tool_selection||[]).map(item=>item.level).filter(Boolean));return levels.size===1&&levels.has('provider_global');}
async function loadCatalog(){
 try{
  const catalog=await api({action:'catalog'});const root=$('registered-catalog');root.replaceChildren();
  const buckets=new Map();
  for(const group of catalog.toolsets){
   const id=providerKey(group);
   if(!buckets.has(id))buckets.set(id,{id,name:group.provider||id,items:[]});
   const bucket=buckets.get(id);if(group.provider)bucket.name=group.provider;bucket.items.push(group);
  }
  const ordered=[...buckets.values()].sort((a,b)=>b.items.length-a.items.length||a.name.localeCompare(b.name,'zh'));
  for(const bucket of ordered){
   const block=document.createElement('section'),head=document.createElement('div'),copy=document.createElement('div'),heading=document.createElement('h3'),meta=document.createElement('p');
   block.className='provider-block';head.className='provider-block-head';
   const providerOn=bucket.items.every(group=>group.provider_enabled!==false);
   const opened=bucket.items.filter(group=>group.enabled).length;
   const sources=[...new Set(bucket.items.map(group=>group.metadata?.mcp_refresh?.connection_id).filter(Boolean))];
   const pendingCount=bucket.items.reduce((n,group)=>n+(group.metadata?.mcp_refresh?.pending_tools||[]).length,0);
   heading.textContent=bucket.name;
   meta.textContent=(bucket.id!==bucket.name?bucket.id+' · ':'')+bucket.items.length+' 个工具集 · '+(providerOn?'已上线':'已下线')+(providerOn&&opened?' · '+opened+' 个已开通':'')+(pendingCount?' · '+pendingCount+' 个工具待处理':'');
   copy.append(heading,meta);
   head.append(copy);
   for(const source of sources){const refresh=button('从上游预览刷新',()=>refreshProvider(source,refresh));head.append(refresh);}
   head.append(button(providerOn?'下线提供方':'上线提供方',()=>activate({generation:catalog.generation,provider_id:bucket.id},!providerOn)));
   block.append(head);
   for(const group of bucket.items){
    const detail=document.createElement('details'),title=document.createElement('summary'),body=document.createElement('pre');
    const suspended=!providerOn;
    const source=group.metadata?.mcp_refresh;
    const pending=source?.pending_tools||[];
    title.textContent=group.title+' · '+group.version+' · '+group.tools.length+' 个可接入工具'+(pending.length?' · '+pending.length+' 个待处理':'')+' · '+(group.enabled?'已开通':'已停用')+(source?.retired?' · 原分类已撤下':'')+(suspended?' · 提供方已下线':'');
    const {mcp_refresh:internal,...metadata}=group.metadata||{};
    body.style.whiteSpace='pre-wrap';body.textContent=JSON.stringify({说明:group.description,元数据声明:metadata,来源核验:group.metadata_verification,
     上游刷新:source?{时间:source.refreshed_at,分类处理:source.classification_message}:undefined},null,2);
    detail.append(title,body);
    if(!toolsetLocked(group)){
     const toggle=button(group.enabled?'停用工具集':'开通工具集',()=>activate({generation:catalog.generation,toolset_id:group.id},!group.enabled));
     if(suspended)toggle.title='提供方已下线，外部目录暂时看不到。开通或停用仍记在这个工具集上。';
     detail.append(toggle);
    }
    detail.append(button('导出整个工具集',()=>exportContract({toolset_id:group.id},group.id)));
    for(const registration of group.registrations||[]){
     const section=document.createElement('div'),registrationHeading=document.createElement('p'),history=document.createElement('div');
     registrationHeading.textContent='注册：'+registration.registration_id+' · '+registration.provider;
     section.append(registrationHeading,button('导出此注册契约',()=>exportContract({registration_id:registration.registration_id},registration.registration_id)),
      button('查看修订与回退',()=>revisions(registration,history)),history);detail.append(section);
    }
    const list=document.createElement('ul');
    for(const name of group.tools){const item=document.createElement('li');const state=catalog.tool_states[name];const toggle=button(state.enabled?'停用工具':'开通工具',()=>activate({generation:catalog.generation,tool_name:name},!state.enabled));toggle.disabled=!group.enabled||toolsetLocked(group);item.append(document.createTextNode(name+' · '+(state.enabled?'已开通':'已停用')+(suspended?' · 提供方已下线':'')+' '),toggle,button('导出此工具契约',()=>exportContract({tool_name:name},name)));list.append(item);}
    detail.append(list);
    if(pending.length){
     const label=document.createElement('p');label.textContent='以下工具已发现，尚未进入可调用目录：';detail.append(label);
     const unresolved=document.createElement('ul');
     for(const tool of pending){const item=document.createElement('li');item.textContent=tool.name+' · '+tool.reason;unresolved.append(item);}
     detail.append(unresolved);
    }
    block.append(detail);
   }
   root.append(block);
  }
 }catch(error){message(error.message,true);}
}
$('load-catalog').onclick=loadCatalog;
$('import-mcp').onclick=async()=>{
 $('import-mcp').disabled=true;message('正在按地址导入 MCP…');
 try{
  const authorization=$('auth').value.trim();
  const result=await api({action:'import_mcp',url:$('url').value.trim(),authorization,allow_removals:$('allow-mcp-removals').checked});
  $('auth').value='';
  $('done').hidden=false;$('result').textContent='已导入 '+result.toolsets.length+' 个工具集到运行管理。';
  message(admissionMessage(result));await loadCatalog();
 }catch(error){message(error.message,true);}finally{$('import-mcp').disabled=false;}
};
$('discover').onclick=async()=>{
 ticket=null;$('selection').hidden=true;$('done').hidden=true;$('discover').disabled=true;message('正在读取 MCP 工具契约…');
 try{
  const authorization=$('auth').value.trim();const result=await api({action:'discover',url:$('url').value.trim(),authorization});
  ticket=result.ticket;$('environment').textContent='当前实例数据环境：'+(result.environment||'未配置');$('tools').replaceChildren();
  for(const tool of result.tools){
   const row=document.createElement('tr'),choose=document.createElement('input'),label=document.createElement('div'),name=document.createElement('strong'),description=document.createElement('p'),publicName=document.createElement('input');
   choose.type='checkbox';choose.checked=true;choose.dataset.native=tool.name;name.textContent=tool.name;description.textContent=tool.description||'未提供说明';label.append(name,description);
   publicName.value=tool.name;publicName.setAttribute('aria-label',tool.name+'公开名称');
   for(const child of [choose,label,publicName]){const cell=document.createElement('td');cell.append(child);row.append(cell);}$('tools').append(row);
  }
  $('selection').hidden=false;message('已发现 '+result.tools.length+' 个工具。首次接入可由发现结果注册，后续建议导出契约持续维护。');
 }catch(error){message(error.message,true);}finally{$('discover').disabled=false;}
};
$('register').onclick=async()=>{
 $('register').disabled=true;
 try{
  const selections={};for(const row of $('tools').children){const checkbox=row.querySelector('input[type=checkbox]');if(checkbox.checked)selections[checkbox.dataset.native]=row.querySelector('input:not([type=checkbox])').value.trim();}
  const result=await api({action:'register',ticket,connection_id:$('connection').value.trim(),toolset_id:$('group').value.trim(),title:$('title').value.trim(),description:$('description').value.trim(),provider:$('provider').value.trim(),version:$('version').value.trim(),extend:$('mode').value==='extend',selections});
  $('done').hidden=false;$('result').textContent='已导入 '+Object.keys(selections).length+' 个工具；当前共 '+result.toolsets.length+' 个工具集。';ticket=null;message(admissionMessage(result));await loadCatalog();
 }catch(error){message(error.message,true);$('register').disabled=false;}
};
(async()=>{await loadCatalog();const tool=new URLSearchParams(location.search).get('export_tool');if(tool)await exportContract({tool_name:tool},tool);})();
