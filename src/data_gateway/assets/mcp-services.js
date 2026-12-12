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
   button(s.enabled?'停用原生入口':'启用原生入口',()=>manage({action:'set_enabled',service_id:s.service_id,enabled:!s.enabled}));
   button('删除',()=>{if(confirm(`确认删除 MCP 服务“${s.name||s.service_id}”？`))manage({action:'remove',service_id:s.service_id});});
   row.appendChild(actions);body.appendChild(row);
  }
 }
 el('register-form').onsubmit=async event=>{event.preventDefault();const auth=el('authorization');const payload={action:'register',service_id:el('service-id').value,name:el('name').value,url:el('url').value,authorization:auth.value};auth.value='';if(await manage(payload))event.target.reset();};
 let providerTicket=null, providerGeneration=null, removed=0;
 const status=el('provider-message');
 async function providerApi(payload){const response=await fetch('/api/toolsets/manage',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});const data=await response.json();if(!response.ok)throw Error(data.error||data.detail||'请求失败');return data;}
 // Publication and native MCP routing are independent. Bind actions only to
 // the provider identity returned by the gateway, never to a guessed service ID.
 const publication=document.createElement('section');
 publication.id='mcp-publication';
 publication.innerHTML=`
  <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap">
   <h2 style="margin:0">MCP 工具上线管理</h2>
   <button type="button" id="publication-refresh">刷新上线状态</button>
  </div>
  <p>上线后，已开通的工具集进入主网关目录。下线会收回该提供方的工具，保留工具集设置。原生服务地址和进程独立管理。</p>
  <div class="table"><table>
   <thead><tr><th>数据服务</th><th>主网关状态</th><th>已开通工具集</th><th>已发布工具</th><th>操作</th></tr></thead>
   <tbody id="publication-list"></tbody>
  </table></div>
  <p id="publication-status" role="status" aria-live="polite"></p>`;
 el('register-form').closest('section').before(publication);
 const publicationList=el('publication-list'), notice=el('publication-status');
 let updating=false;
 function showProviders(catalog){
  const providers=new Map();
  for(const group of catalog.toolsets){
   const id=group.metadata?.provider_id;
   if(!id)continue;
   if(!providers.has(id))providers.set(id,[]);
   providers.get(id).push(group);
  }
  publicationList.replaceChildren();
  for(const [id,groups] of providers){
   if(!groups.some(g=>g.metadata?.mcp_service_id || g.metadata?.mcp_refresh?.connection_id))continue;
   const online=groups.every(g=>g.provider_enabled===true);
   const offline=groups.every(g=>g.provider_enabled===false);
   const name=groups[0].provider||id;
   const row=publicationList.insertRow();
   row.dataset.provider=id;
   const label=row.insertCell();
   label.textContent=name;
   const detail=document.createElement('small');
   detail.textContent=id;
   label.append(document.createElement('br'),detail);
   const state=row.insertCell();
   state.textContent=online?'已上线':offline?'已下线':'状态未知';
   state.style.fontWeight='600';
   state.style.color=online?'var(--sg-accent,#136b73)':'var(--sg-ink-muted,#5d6a62)';
   row.insertCell().textContent=groups.filter(g=>g.enabled).length+' / '+groups.length;
   row.insertCell().textContent=String(new Set(groups.flatMap(g=>g.published_tools||[])).size);
   const action=row.insertCell();
   if(!online&&!offline)continue;
   const toggle=document.createElement('button');
   toggle.type='button';
   toggle.textContent=online?'下线':'上线';
   toggle.title=toggle.textContent+' '+name;
   if(offline&&groups.every(g=>g.configuration_status==='not_configured')){toggle.disabled=true;toggle.title='连接或必要能力未配置，暂不能上线';}
   toggle.onclick=()=>{
    if(online&&!confirm('确认下线“'+name+'”（'+id+'）？主网关将收回该提供方的全部工具。已派发的请求仍可能完成。已单独授权的原生 MCP 代理仍可访问。'))return;
    updatePublication({action:'set_activation',provider_id:id,enabled:!online,generation:catalog.generation},name);
   };
   action.append(toggle);
  }
 }
 async function updatePublication(payload={action:'catalog'},name=''){
  if(updating)return;
  updating=true;
  publication.querySelectorAll('button').forEach(button=>button.disabled=true);
  notice.textContent=name?'正在更新 '+name+'…':'正在读取上线状态…';
  try{
   const catalog=await providerApi(payload);
   showProviders(catalog);
   notice.textContent=publicationList.rows.length?'':'暂无已注册的 MCP 工具提供方。';
   if(name){
    const groups=catalog.toolsets.filter(g=>g.metadata?.provider_id===payload.provider_id);
    if(!groups.length||!groups.every(g=>g.provider_enabled===payload.enabled))throw Error('未确认提供方状态');
    notice.textContent=name+(payload.enabled?' 已上线。':' 已下线。')+'客户端刷新工具目录后可见变更。';
   }
  }catch(error){
   publicationList.replaceChildren();
   notice.textContent='无法确认上线状态，请刷新上线状态。'+error.message;
  }finally{
   updating=false;
   el('publication-refresh').disabled=false;
  }
 }
 el('publication-refresh').onclick=()=>updatePublication();
 updatePublication();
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
 el('provider-apply').onclick=async()=>{if(!providerTicket)return;if(removed&&!el('provider-removals').checked){status.textContent='本次包含移除，请先确认允许移除工具。';return;}try{await providerApi({action:'apply_mcp_refresh',ticket:providerTicket,generation:providerGeneration,allow_removals:el('provider-removals').checked});providerTicket=null;el('provider-preview').hidden=true;status.textContent='已发布。新增工具集仍需在能力总览或工具集管理中开通后才能调用。';updatePublication();}catch(error){status.textContent=String(error.message||error);}};
 el('load').onclick=()=>manage({action:'list'});manage({action:'list'});
})();
