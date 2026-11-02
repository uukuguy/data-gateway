'use strict';
const $=id=>document.getElementById(id);
let ticket=null,preview=null;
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
 $('contract-json').value=JSON.stringify(value,null,2);preview=null;$('import-contract').disabled=true;
 $('removal-confirmation').hidden=true;$('allow-removals').checked=false;
}
async function validate(){
 const result=await api({action:'validate_contract',document:JSON.parse($('contract-json').value)});
 edit(result.document);preview=result.preview;
 const docs=result.document.registrations||[result.document];
 $('contract-preview').textContent=JSON.stringify({注册:docs.map(d=>({标识:d.registration_id,工具集:d.title,提供方:d.provider,版本:d.version,范围:d.scope,执行绑定:d.tools.map(t=>({工具:t.name,方式:t.execution.kind,目标:t.execution.target,环境:t.execution.environment_ref||t.execution.environment_id})),元数据:d.metadata||{}})),
  新增:preview.added,修改:preview.modified,移除:preview.removed,未变化:preview.unchanged,重命名:preview.renamed,修改字段:preview.tool_changes,注册修订:preview.registrations},null,2);
 $('removal-confirmation').hidden=preview.removed.length===0;$('import-contract').disabled=false;
 message('契约有效。请核对差异；发布时继续检查实现、环境和上游契约。');
}
$('contract-file').onchange=async()=>{
 const file=$('contract-file').files[0];if(!file)return;
 $('contract-file').value='';
 try{if(file.size>8*1024*1024)throw Error('契约文件超过8MB');edit(JSON.parse(await file.text()));await validate();}catch(error){message(error.message,true);}
};
$('contract-json').oninput=()=>{preview=null;$('import-contract').disabled=true;};
$('validate-contract').onclick=async()=>{try{await validate();}catch(error){message(error.message,true);}};
$('import-contract').onclick=async()=>{
 if(!preview){message('请先预览变更。',true);return;}
 if(preview.removed.length&&!$('allow-removals').checked){message('本次将移除工具，请确认影响后再发布。',true);return;}
 $('import-contract').disabled=true;
 try{
  const result=await api({action:'import_contract',document:JSON.parse($('contract-json').value),generation:preview.generation,allow_removals:$('allow-removals').checked});
  $('done').hidden=false;$('result').textContent='契约已保存，当前共 '+result.toolsets.length+' 个工具集。';
  preview=null;message(admissionMessage(result));await loadCatalog();
 }catch(error){message(error.message,true);$('import-contract').disabled=false;}
};
function admissionMessage(result){
 if(result.held_toolsets&&result.held_toolsets.length)return '已导入运行管理，尚未开通：'+result.held_toolsets.join('、')+'。在下方目录开通后，当前网关立即提供这些工具，不必重启。';
 return '契约已更新。已开通的工具集立即使用新契约，不必重启网关。';
}
async function activate(scope,enabled){
 try{await api({action:'set_activation',...scope,enabled});message(enabled?'已开通。当前网关立即提供这些工具，不必重启。客户端刷新工具目录后可调用。':'已停用。当前网关立即收回这些工具，不必重启。');await loadCatalog();}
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
async function loadCatalog(){
 try{
  const catalog=await api({action:'catalog'});$('registered-catalog').replaceChildren();
  for(const group of catalog.toolsets){
   const detail=document.createElement('details'),title=document.createElement('summary'),body=document.createElement('pre');
   title.textContent=group.title+' · '+group.provider+' · '+group.version+' · '+group.tools.length+' 个工具';
   body.style.whiteSpace='pre-wrap';body.textContent=JSON.stringify({说明:group.description,元数据声明:group.metadata,来源核验:group.metadata_verification},null,2);
   detail.append(title,body,button(group.enabled?'禁用工具集':'开通工具集',()=>activate({toolset_id:group.id},!group.enabled)),button('导出整个工具集',()=>exportContract({toolset_id:group.id},group.id)));
   for(const registration of group.registrations||[]){
    const section=document.createElement('div'),heading=document.createElement('p'),history=document.createElement('div');
    heading.textContent='注册：'+registration.registration_id+' · '+registration.provider;
    section.append(heading,button('导出此注册契约',()=>exportContract({registration_id:registration.registration_id},registration.registration_id)),
     button('查看修订与回退',()=>revisions(registration,history)),history);detail.append(section);
   }
   const list=document.createElement('ul');
   for(const name of group.tools){const item=document.createElement('li');const state=catalog.tool_states[name];const toggle=button(state.enabled?'禁用工具':'开通工具',()=>activate({tool_name:name},!state.enabled));toggle.disabled=!group.enabled;item.append(document.createTextNode(name+' · '+(state.enabled?'已开通':'未开通')+' '),toggle,button('导出此工具契约',()=>exportContract({tool_name:name},name)));list.append(item);}
   detail.append(list);$('registered-catalog').append(detail);
  }
 }catch(error){message(error.message,true);}
}
$('load-catalog').onclick=loadCatalog;
$('import-mcp').onclick=async()=>{
 $('import-mcp').disabled=true;message('正在按地址导入 MCP…');
 try{
  const auth=$('auth').value.trim();
  const result=await api({action:'import_mcp',url:$('url').value.trim(),headers_env:auth?{Authorization:auth}:{},allow_removals:$('allow-mcp-removals').checked});
  $('done').hidden=false;$('result').textContent='已导入 '+result.toolsets.length+' 个工具集到运行管理。';
  message(admissionMessage(result));await loadCatalog();
 }catch(error){message(error.message,true);}finally{$('import-mcp').disabled=false;}
};
$('discover').onclick=async()=>{
 ticket=null;$('selection').hidden=true;$('done').hidden=true;$('discover').disabled=true;message('正在读取 MCP 工具契约…');
 try{
  const auth=$('auth').value.trim();const result=await api({action:'discover',url:$('url').value.trim(),headers_env:auth?{Authorization:auth}:{}});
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
