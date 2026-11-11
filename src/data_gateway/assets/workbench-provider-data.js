/* Provider-scoped workbench data. Source totals, cached counts and coverage stay distinct. */
(function(root){
'use strict';
const NATIONAL='epri-national-dispatch-bus',INTRANET='epri-service-bus',SCOPE_KEY='workbench.provider-scope/1';
const providerOf=g=>g.metadata?.provider_id||g.provider;
function providers(groups){const map=new Map();for(const g of groups){const id=providerOf(g);if(!id)continue;if(!map.has(id))map.set(id,{id,name:g.provider||id,enabled:true,groups:[]});const p=map.get(id);p.groups.push(g);if(g.provider_enabled===false)p.enabled=false;}return [...map.values()];}
const unknown=()=>({services:null,tables:null,types:null,objects:null});
class SummaryController{
 constructor(load,paint){this.load=load;this.paint=paint;this.serial=0;}
 async select(id){const serial=++this.serial;this.paint({provider_id:id,loading:true,...unknown()});try{const data=await this.load(id);if(serial===this.serial)this.paint({...data,provider_id:id,loading:false});}catch(e){if(serial===this.serial)this.paint({provider_id:id,loading:false,...unknown(),error:e.message});}}
}
class Client{
 constructor(post,tools=[]){this.post=post;this.tools=tools;this.tail=Promise.resolve();}
 async tool(provider,name,args){const matches=this.tools.filter(t=>{const meta=(t._meta||t.meta||{})['data-gateway/capability'];return meta?.provider_id===provider&&(t.name===name||meta.id===name);});if(matches.length!==1)throw Error('当前提供方未发布此操作，请刷新能力。');const run=()=>this.post('/api/mcp/call',{tool:matches[0].name,arguments:args});const pending=this.tail.then(run);this.tail=pending.catch(()=>{});const r=await pending;const d=r.response?.structuredContent;if(!d||r.response?.isError||!['ok','partial'].includes(d.status))throw Error(d?.gaps?.map(g=>[g.reason,g.message].filter(Boolean).join('：')).join('；')||'查询未成功，保留原条件，不自动重试。');return d;}
 async summary(provider){
  if(provider.id===NATIONAL&&provider.enabled){const results=await Promise.allSettled(['tables','types'].map(kind=>this.tool(provider.id,'search_national_directory',{kind,limit:1})));const data=results.map(r=>r.status==='fulfilled'?r.value.data?.reported_count:null);return {...unknown(),tables:Number.isInteger(data[0])?data[0]:null,types:Number.isInteger(data[1])?data[1]:null,mode:[...new Set(results.filter(r=>r.status==='fulfilled').map(r=>({source:'总线核实',local_index:'本地索引',query_cache:'已核实查询页缓存'})[r.value.data?.read_from]||'总线核实'))].join(' / ')||'未能核实',services_note:'完整服务清单尚未核实',objects_note:'按对象表直接读取，未汇总总量',error:results.some(r=>r.status==='rejected')?'部分源统计读取失败，可刷新重试':null,updated_at:new Date().toISOString()};}
  if(provider.id===INTRANET){const d=await this.post('/api/toolsets/manage',{action:'provider_data',provider_id:provider.id,operation:'status',arguments:{}});const sources=d.sources||[],targets=sources.flatMap(s=>s.targets||[]);const sum=kind=>{const rows=targets.filter(t=>t.target==='dictionary:'+kind);return rows.length&&rows.every(t=>t.complete)?rows.reduce((n,t)=>n+(t.indexed_count||0),0):null;};const model=targets.filter(t=>t.kind==='model');const complete=sources.length&&sources.every(s=>s.targets?.some(t=>t.target==='dictionary:services'&&t.complete));return {services:complete?sources.reduce((n,s)=>n+(s.discovered_service_count||0),0):null,tables:sum('tables'),types:sum('types'),objects:model.length?model.reduce((n,t)=>n+(t.indexed_count||0),0):null,mode:provider.enabled?'本地索引':'已下线 · 已保存索引',services_note:'登记接口数，不代表连通性',objects_note:`${model.length} 个已配置对象目录${model.every(t=>t.complete)?'':' · 含未完整索引'}`,updated_at:targets.map(t=>t.last_successful_sync_at).filter(Boolean).sort().at(-1)||null};}
  return {...unknown(),mode:provider.enabled?'未提供统一目录统计':'已下线',services_note:'此提供方未提供该统计',objects_note:provider.enabled?'请使用该提供方已发布的查询工具':'下线提供方不执行源端查询'};
 }
}
function readScope(){try{return sessionStorage.getItem(SCOPE_KEY)||'';}catch{return '';}}
function saveScope(id){try{sessionStorage.setItem(SCOPE_KEY,id);}catch{}}
function selected(list,preferred=readScope()){return list.find(p=>p.id===preferred)||list.find(p=>p.enabled)||list[0]||null;}
async function post(path,body){const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const d=await r.json();if(!r.ok)throw Error(d.error||'请求失败');return d;}
const text=(id,value)=>{const el=document.getElementById(id);if(el)el.textContent=value;};
const number=v=>Number.isInteger(v)?v.toLocaleString():'—';
function mountHome(groups,tools,platformNames,force=false){
 const list=providers(groups),picker=document.getElementById('summary-provider');if(!picker)return;
 const prior=picker.value||readScope(),p=selected(list,prior);picker.replaceChildren();for(const entry of list){const o=document.createElement('option');o.value=entry.id;o.textContent=entry.name+(entry.enabled?'':' · 已下线');picker.append(o);}if(p)picker.value=p.id;
 const link=document.getElementById('summary-directory-link');const client=new Client(post,tools);
 const render=data=>{const current=list.find(p=>p.id===data.provider_id);const label=current?.name||'未选择提供方';const loading=data.loading;const prefix=loading?'正在读取':data.error?'部分统计不可用':data.mode||'未统计';text('summary-provider-note',`${label} · ${prefix}${!loading&&data.updated_at?' · '+new Date(data.updated_at).toLocaleString():''}`);for(const [id,key] of [['home-bus-count','services'],['home-directory-count','tables'],['home-object-count','objects']])text(id,number(data[key]));text('home-bus-note',loading?'正在读取当前提供方':data.services_note||prefix);text('home-directory-note',loading?'正在读取当前提供方':`${data.mode||'未统计'} · ${number(data.types)} 个类型${data.error?' · 部分读取失败':''}`);text('home-object-note',loading?'正在读取当前提供方':data.objects_note||'未统计');};
 const controller=root.__providerSummaryController||(root.__providerSummaryController=new SummaryController(null,render));controller.load=id=>client.summary(list.find(p=>p.id===id));controller.paint=render;
 function paintCounts(current){const published=new Set(current.groups.flatMap(g=>g.published_tools||[]).filter(n=>tools.some(t=>t.name===n)));const opened=current.groups.filter(g=>g.enabled&&g.provider_enabled!==false&&(g.published_tools||[]).length);text('summary-tool-label','当前提供方工具');text('tool-count',published.size);text('tool-count-note',`全站 ${tools.length} · 网关工具 ${[...platformNames].filter(n=>tools.some(t=>t.name===n)).length}`);text('domain-count',opened.length);text('domain-count-note',`${current.enabled?'当前提供方':'已下线'} · 已登记 ${current.groups.length} 组`);}
 function choose(){const current=list.find(p=>p.id===picker.value);if(!current){render({});return;}saveScope(current.id);text('backend-mode',current.name);link.href=current.id==='grid-default'?'/database-catalog':'/bus-catalog?provider='+encodeURIComponent(current.id);paintCounts(current);controller.select(current.id);}
 if(p)paintCounts(p);
 picker.onchange=()=>{root.__providerHomeKey='';choose();};const key=JSON.stringify([p?.id,groups.map(g=>[g.id,g.provider_enabled,g.enabled,g.published_tools])]);if(force||root.__providerHomeKey!==key){root.__providerHomeKey=key;choose();}
}
function escapeHTML(value){return String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
class Directory{
 constructor(options){this.legacyStart=options.legacyStart;this.selection=0;this.provider=null;this.list=[];}
 isActive(){return !!this.provider;}
 isNational(){return this.provider?.id===NATIONAL;}
 isLegacy(){return this.provider?.id===INTRANET;}
 async start(){try{const [catalog,discovery]=await Promise.all([post('/api/toolsets/manage',{action:'catalog'}),post('/api/mcp/discover',{})]);this.tools=discovery.tools||[];this.client=new Client(post,this.tools);this.list=providers(catalog.toolsets||[]);const picker=document.getElementById('directory-provider');picker.replaceChildren();for(const p of this.list){const o=document.createElement('option');o.value=p.id;o.textContent=p.name+(p.enabled?'':' · 已下线');picker.append(o);}const initial=selected(this.list,new URL(location.href).searchParams.get('provider')||readScope());if(!initial){text('directory-provider-note','当前没有已登记提供方');return;}picker.value=initial.id;picker.onchange=()=>this.choose(picker.value).catch(e=>text('directory-provider-note',e.message));await this.choose(initial.id);}catch(e){text('directory-provider-note','无法读取提供方：'+e.message);}}
 async choose(id){++this.selection;this.provider=this.list.find(p=>p.id===id);saveScope(id);const url=new URL(location.href);url.searchParams.set('provider',id);history.replaceState(null,'',url);text('directory-provider-note',this.provider?.name+(this.provider?.enabled?' · 已上线':' · 已下线'));text('backend-mode',this.provider?.name||'未选择提供方');text('connection-text','MCP 已连接');document.getElementById('connection-dot')?.classList.add('online');await this.legacyStart(this.provider);}
 async manage(operation,args){return post('/api/toolsets/manage',{action:'provider_data',provider_id:this.provider.id,operation,arguments:args});}
 async prepareTable(ctx,query){
  if(query.order_by?.length)throw Error('此提供方尚未声明自定义排序，不能忽略排序条件。');
  const filters=query.where.map(item=>{if(!['eq','ne','gt','gte','lt','lte','like','in'].includes(item.op))throw Error('此提供方不支持该条件：'+item.op);return {field:item.column.replace(/^t\./,''),op:item.op,value:item.value};});
  const columns=query.select.map(c=>c.replace(/^t\./,''));

  const r=await this.client.tool(this.provider.id,'prepare_national_query',{table:ctx.table,columns,filters,...(ctx.model_domain?{domain:ctx.model_domain}:{}),page_size:Math.min(50,query.limit),max_source_calls:Math.max(1,Math.ceil(query.limit/50))});
  return {data:{query_ref:r.data.job_id,job_id:r.data.job_id,max_rows:query.limit,execution_location:'national_source',compiled_sql:r.data.sql||r.data.plan?.sql||'已验证的具名模型查询',performance_guidance:'本地索引加速目录，不替代本次业务查询；源扫描成本和事务快照未知。'},request:r.provenance?.request_id};
 }
 async executeTable(ctx,pageIndex){
  const loaded=ctx.pages.reduce((n,p)=>n+(p?.rows.length||0),0),before=ctx.pages[pageIndex-2];
  if(!ctx.nativeStatus||(!['succeeded','cancelled','failed','budget_exhausted'].includes(ctx.nativeStatus.state)&&ctx.nativeStatus.stored_rows<=loaded)){
   const r=await this.client.tool(this.provider.id,'advance_national_query',{job_id:ctx.plan.job_id,max_pages:1});ctx.nativeStatus=r.data;
  }
  const remaining=ctx.plan.max_rows-loaded;if(remaining<=0)throw Error('已达到本次查询返回上限');
  const read=await this.client.tool(this.provider.id,'read_national_result',{job_id:ctx.plan.job_id,...(before?.cursor?{cursor:before.cursor}:{}),limit:Math.min(50,remaining)});
  const count=loaded+read.data.rows.length,hasNext=!!read.data.next_cursor&&count<ctx.plan.max_rows;
  return {rows:read.data.rows,columns:ctx.fields.filter(f=>ctx.record&&ctx.plan).map(f=>f.code).filter(c=>ctx.selectedColumns?.includes(c)),ref:'国调查询任务：'+ctx.plan.job_id,next:hasNext?pageIndex+1:null,cursor:read.data.next_cursor,truncated:count>=ctx.plan.max_rows&&(ctx.nativeStatus.reported_count>count||read.data.partial),request:read.provenance?.request_id};
 }
}

const exported={Client,SummaryController,providers,mountHome,Directory};root.WorkbenchProviderData=exported;if(typeof module!=='undefined')module.exports=exported;
})(typeof window==='undefined'?globalThis:window);
