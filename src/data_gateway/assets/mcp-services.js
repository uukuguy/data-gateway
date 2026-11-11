(()=>{
 const el=id=>document.getElementById(id), message=el('message');
 async function manage(payload){
  message.textContent='处理中…';
  try{const response=await fetch('/api/mcp-services/manage',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});const data=await response.json();if(Array.isArray(data.services))render(data.services);if(!response.ok)throw Error(data.error||data.detail||'请求失败');render(data.services||[]);message.textContent='操作完成';return true;}catch(error){message.textContent=String(error.message||error);return false;}
 }
 function render(services){const body=el('services');body.replaceChildren();
  for(const s of services){const row=document.createElement('tr');const caps=s.capabilities||{}, counts=s.counts||{};
   const values=[`${s.name||''} (${s.service_id||''})`,`${s.enabled?'已启用':'已停用'} / ${s.status||'未知'}`,String(counts.tools??0),`资源：${Object.hasOwn(caps,'resources')?'支持':'未声明'} / 提示词：${Object.hasOwn(caps,'prompts')?'支持':'未声明'}`,`${s.observed_at||'未观测'} / ${s.contract_revision||'—'}`,s.route||'—'];
   for(const value of values){const td=document.createElement('td');td.textContent=value;row.appendChild(td);}
   const actions=document.createElement('td');
   function button(label,handler){const b=document.createElement('button');b.type='button';b.textContent=label;b.onclick=handler;actions.appendChild(b);}
   button('注册为 provider / 更新预览',async()=>{el('provider-service').value=s.service_id;el('provider-url').value='';el('provider-id').value=s.service_id;el('provider-name').value=s.name||s.service_id;el('provider-preview').hidden=true;providerTicket=null;el('provider-section').scrollIntoView();status.textContent='正在查询已有 provider…';
    try{const catalog=await providerApi({action:'catalog'});if(el('provider-service').value!==s.service_id)return;const group=(catalog.toolsets||[]).find(g=>g.metadata?.mcp_service_id===s.service_id);if(group){el('provider-id').value=group.metadata.provider_id||s.service_id;el('provider-name').value=group.provider||s.name||s.service_id;status.textContent='已填入现有 provider 身份，请核对。';}else status.textContent='已填入服务信息作为默认值，请核对 provider 身份。';}catch(error){status.textContent='无法查询已有 provider，已填入服务默认值，请核对身份后继续。';}
   });
   button('验证刷新',()=>manage({action:'refresh',service_id:s.service_id}));
   button(s.enabled?'停用':'启用',()=>manage({action:'set_enabled',service_id:s.service_id,enabled:!s.enabled}));
   button('删除',()=>{if(confirm(`确认删除 MCP 服务“${s.name||s.service_id}”？`))manage({action:'remove',service_id:s.service_id});});
   row.appendChild(actions);body.appendChild(row);
  }
 }
 el('register-form').onsubmit=async event=>{event.preventDefault();const auth=el('authorization');const payload={action:'register',service_id:el('service-id').value,name:el('name').value,url:el('url').value,authorization:auth.value};auth.value='';if(await manage(payload))event.target.reset();};
 let providerTicket=null, providerGeneration=null, removed=0;
 const status=el('provider-message');
 async function providerApi(payload){const response=await fetch('/api/toolsets/manage',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});const data=await response.json();if(!response.ok)throw Error(data.error||data.detail||'请求失败');return data;}
 el('provider-form').onsubmit=async event=>{event.preventDefault();providerTicket=null;el('provider-preview').hidden=true;el('provider-removals').checked=false;
  const auth=el('provider-auth'), secret=auth.value, service=el('provider-service').value.trim(), url=el('provider-url').value.trim();
  const payload={action:'preview_mcp_provider',provider_id:el('provider-id').value.trim(),provider_name:el('provider-name').value.trim()};
  if(service)payload.service_id=service;else {payload.url=url;payload.authorization=auth.value;} auth.value='';
  if(!service&&!url){status.textContent='请填写已登记服务 ID 或完整上游地址。';return;}
  status.textContent='正在读取上游并生成预览…';
  try{const result=await providerApi(payload);providerTicket=result.ticket;providerGeneration=result.generation;const p=result.preview||{}, refresh=result.refresh||{};removed=(p.removed||[]).length;
   el('provider-summary').textContent=`provider：${payload.provider_name}（${payload.provider_id}）。新增 ${(p.added||[]).length}，移除 ${removed}，变更 ${(p.modified||[]).length}；待补 ${(refresh.pending||[]).length}。${refresh.classification_message||''}`;
   const list=el('provider-tools');list.replaceChildren();for(const doc of result.document.registrations||[result.document]){for(const tool of doc.tools||[]){const item=document.createElement('li');item.textContent=`${String(tool.execution?.target||tool.name).split('/').pop()}；网关调用标识：${tool.name}`;list.appendChild(item);}}
   for(const item of refresh.pending||[]){const line=document.createElement('li');line.textContent='待补：'+(typeof item==='string'?item:(item.name||item.tool||item.reason||'需要补充信息'));list.appendChild(line);}
   el('provider-preview').hidden=false;status.textContent='请核对预览后确认发布。';
  }catch(error){status.textContent=secret?String(error.message||error).split(secret).join('[已隐藏]'):String(error.message||error);}
 };
 el('provider-apply').onclick=async()=>{if(!providerTicket)return;if(removed&&!el('provider-removals').checked){status.textContent='本次包含移除，请先确认允许移除工具。';return;}try{await providerApi({action:'apply_mcp_refresh',ticket:providerTicket,generation:providerGeneration,allow_removals:el('provider-removals').checked});providerTicket=null;el('provider-preview').hidden=true;status.textContent='已发布。新增工具集仍需在能力总览或工具集管理中开通后才能调用。';}catch(error){status.textContent=String(error.message||error);}};
 el('load').onclick=()=>manage({action:'list'});manage({action:'list'});
})();
