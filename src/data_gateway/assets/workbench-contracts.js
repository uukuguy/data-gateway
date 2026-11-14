/* MCP-owned guidance. UI labels only; no duplicate business contract registry. */
'use strict';
const GatewayGuidance = {
  escape: value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
  concept: code => ({gateway:'网关总则',identity:'对象身份',time:'时间口径',quality:'质量与错误处理',pagination:'分页与完整性',tables:'数据表与查询',models:'电网模型',scope:'区域范围',measurements:'运行量测',resources:'电源与储能',weather:'气象数据',events:'事件与状态',plans:'输电计划',service_bus:'服务总线',datasets:'登记数据集',diagnostics:'任务诊断',mcp_services:'服务连接（技术详情）','structured-query':'结构化查询 Schema'}[code] || code),
  policy: code => ({after_correction:'修正参数后重试',rediscover:'重新发现并获取引用',alternative_or_prerequisite:'选择可用能力或补齐前置条件',operator_required:'需检查服务或联系运维',unknown:'原因待确认，不自动重试'}[code] || '按服务说明处理'),
  actions(value, names) {
    const g=value?.provenance?.agent_guidance || {};
    const candidates=[...(['ok','partial'].includes(value?.status)?g.next_actions||[]:[]),...g.recovery_actions||[]];
    const seen=new Set();
    return candidates.filter(a=>{
      if(!a || !names.includes(a.tool) || !a.arguments || typeof a.arguments!=='object' || Array.isArray(a.arguments))return false;
      const key=JSON.stringify([a.tool,a.arguments]);if(seen.has(key))return false;seen.add(key);return true;
    });
  },
  target(action){
    const args=action.arguments||{};
    const ref=args.object_ref||args.table||args.table_ref||args.artifact_ref||args.view_ref||args.scope_id||args.metric_ref||args.schema_ref||args.cursor;
    if(ref!=null && ref!=='')return String(ref);
    const keys=Object.keys(args);
    if(keys.length===1)return keys[0]+' = '+JSON.stringify(args[keys[0]]);
    if(action.purpose)return action.purpose;
    return '当前参数';
  }
};

class WorkbenchContracts {
  constructor({call,tools,openTool,title}) {
    Object.assign(this,{call,tools,openTool,title});this.epoch=0;this.guideTicket=0;this.toolTicket=0;this.detailTicket=0;
    document.getElementById('guide-refresh').onclick=()=>this.loadGuide();
    document.getElementById('tool-contract-load').onclick=()=>this.loadTool(this.selected);
  }
  get names(){return this.tools().map(t=>t.name)}
  requireCurrent(){
    if(!['discover_gateway','describe_gateway_contract'].every(n=>this.names.includes(n)))
      throw Error('部署版本不匹配：当前网关缺少必需的自描述接口。请更新网关后刷新能力。');
  }
  reset(){
    this.epoch++;this.guideTicket++;this.toolTicket++;this.detailTicket++;
    document.getElementById('guide-body').textContent='能力已刷新，打开使用指引以读取当前服务契约。';
    this.select(this.selected);
  }
  select(name){
    this.selected=name;this.toolTicket++;
    document.getElementById('tool-contract-body').textContent='按需读取用途、输入来源、组合条件和输出契约。';
    document.getElementById('tool-contract-load').disabled=!name;
  }
  async read(args){
    this.requireCurrent();
    const r=await this.call('describe_gateway_contract',args), value=r.response?.structuredContent;
    if(r.response?.isError || !value?.data)throw Error((value?.gaps||[]).map(g=>g.message).join('；') || '契约读取失败，请检查服务响应。');
    return value.data;
  }
  json(value){return `<pre>${GatewayGuidance.escape(JSON.stringify(value,null,2))}</pre>`}
  rules(rules){
    const e=GatewayGuidance.escape;
    if(Array.isArray(rules))return '<ul>'+rules.map(r=>'<li>'+e(typeof r==='string'?r:JSON.stringify(r))+'</li>').join('')+'</ul>';
    if(!rules || typeof rules!=='object')return rules?'<p>'+e(rules)+'</p>':'';
    return Object.entries(rules).map(([name,c])=>{
      if(typeof c==='string')return `<p><strong>${e(GatewayGuidance.concept(name))}</strong>：${e(c)}</p>`;
      if(Array.isArray(c))return `<h3>${e(GatewayGuidance.concept(name))}</h3>${this.rules(c)}`;
      if(!c || typeof c!=='object')return '';
      const extra=Object.fromEntries(Object.entries(c).filter(([k])=>!['meaning','rules'].includes(k)));
      return `<details class="contract-rule"><summary>${e(GatewayGuidance.concept(name))}${c.meaning?' · '+e(c.meaning):''}</summary>${this.rules(c.rules)}${Object.keys(extra).length?'<details><summary>技术详情</summary>'+this.json(extra)+'</details>':''}</details>`;
    }).join('');
  }
  async loadGuide(){
    const epoch=this.epoch,ticket=++this.guideTicket,body=document.getElementById('guide-body');body.textContent='正在通过 MCP 读取使用指引…';
    try {
      this.requireCurrent();
      const r=await this.call('discover_gateway',{}), inventory=r.response?.structuredContent?.data;
      if(r.response?.isError || !inventory)throw Error('网关能力发现失败。');
      const guide=await this.read({});
      if(epoch!==this.epoch || ticket!==this.guideTicket)return;
      if(inventory.contract_revision!==guide.contract_revision)throw Error('读取期间契约版本发生变化，请刷新能力后重试。');
      const e=GatewayGuidance.escape;
      body.innerHTML=`<p>当前发布 <strong>${e(inventory.tools.length)}</strong> 个工具。能力发布不证明数据完整或源服务在线。</p><h2>如何开始</h2><ol><li>在能力总览选择数据提供方和工具集。</li><li>阅读工具契约及使用规则。</li><li>在工具验证中填写参数并验证结果。</li></ol><details><summary>服务连接与原生入口（技术详情）</summary><p>需要原生资源或提示词时，可在 <a href="/mcp-services">服务管理</a> 查看独立服务地址。</p></details><p class="footnote">${e(guide.usage)}</p><details><summary>契约版本与修订</summary><code>${e(guide.contract_version)} · ${e(guide.contract_revision)}</code></details><h2>共同使用规则</h2>${this.rules(guide.rules)}<h2>按需查阅</h2><p class="muted">身份、时间、质量、业务概念和机器 Schema 均由当前 MCP 服务提供。</p><div id="guide-links" class="toolbar"></div><div id="guide-detail" aria-live="polite"></div><details><summary>原始指引（技术详情）</summary>${this.json(guide)}</details>`;
      const links=[...(inventory.concepts||[]).map(c=>({label:GatewayGuidance.concept(c.id),arguments:{concept:c.id}})),...(inventory.schemas||[]).map(s=>({label:GatewayGuidance.concept(s.id),arguments:{schema_ref:s.id}}))];
      const target=document.getElementById('guide-links');
      for(const link of links){const b=document.createElement('button');b.textContent=link.label;b.dataset.contractRef=link.arguments.concept||link.arguments.schema_ref;b.onclick=()=>this.loadDetail(link.arguments);target.append(b)}
    } catch(error){if(epoch===this.epoch&&ticket===this.guideTicket)body.textContent=error.message}
  }
  async loadDetail(args){
    const epoch=this.epoch,ticket=++this.detailTicket,body=document.getElementById('guide-detail');
    body.textContent='正在读取…';
    try{const data=await this.read(args);if(epoch!==this.epoch||ticket!==this.detailTicket)return;
      body.innerHTML=`<h3>${GatewayGuidance.escape(GatewayGuidance.concept(args.concept||args.schema_ref))}</h3>${args.concept?(args.concept==='mcp_services'?'<p>在 MCP服务 页面查看服务状态和网关地址；使用 MCP 客户端连接对应地址，读取该服务自身的工具、资源与提示词说明。</p>':'')+this.rules({[args.concept]:data.definition||data}):'<details><summary>Schema 技术详情</summary>'+this.json(data)+'</details>'}<div class="toolbar"><button id="guide-load-args">载入此查询到工具验证</button></div>`;
      document.getElementById('guide-load-args').onclick=()=>this.openTool('describe_gateway_contract',args);
    }catch(error){if(epoch===this.epoch&&ticket===this.detailTicket)body.textContent=error.message}
  }
  async loadTool(name){
    if(!name)return;
    const epoch=this.epoch,ticket=++this.toolTicket,body=document.getElementById('tool-contract-body');body.textContent='正在读取工具契约…';
    try{
      const c=await this.read({tool_name:name});if(epoch!==this.epoch||ticket!==this.toolTicket)return;
      const e=GatewayGuidance.escape;
      body.innerHTML=`<p>${e(c.description)}</p><details open><summary>提供方与数据源（提供方声明）</summary>${this.json({提供方:c.provider,注册标识:c.registration_id,执行方式:c.execution_kind,工具元数据:c.metadata,提供方元数据:c.provider_metadata||c.toolset_metadata})}</details><p><a href="/toolsets?export_tool=${encodeURIComponent(name)}">导出此工具契约</a></p><h3>输入从哪里获得</h3>${Object.entries(c.input_bindings||{}).map(([k,b])=>`<div class="gap"><strong>${e(k)}</strong><ul>${b.candidates.map(x=>`<li><code>${e(x.tool)}</code> → <code>${e(x.output_path)}</code></li>`).join('')}</ul><p>${e(b.selection)}</p></div>`).join('')||'<p>以输入 Schema 和工具说明为准。</p>'}<h3>组合条件</h3>${this.rules(c.semantic_contracts)}<details><summary>输出边界与数据结构</summary>${this.json(c.output_contract)}${this.json(c.output_schema)}</details><details><summary>输入与载荷 Schema 查询</summary>${this.json({input:c.input_schema,details:c.input_schema_details,payload:c.payload_schemas})}</details><details><summary>完整工具契约</summary>${this.json(c)}</details>`;
      const links=[...(c.input_schema_details||[]),...(c.payload_schemas||[])];
      for(const a of links){if(a.tool!=='describe_gateway_contract')continue;const b=document.createElement('button');b.className='compact';b.textContent='载入 Schema 查询：'+(a.arguments?.schema_ref||'');b.onclick=()=>this.openTool(a.tool,a.arguments);body.append(b)}
    }catch(error){if(epoch===this.epoch&&ticket===this.toolTicket)body.textContent=error.message}
  }
  renderGuidance(value, container){
    const g=value?.provenance?.agent_guidance,e=GatewayGuidance.escape;
    if(!g)return;
    const actions=GatewayGuidance.actions(value,this.names);
    if(g.contract?.tool==='describe_gateway_contract' && this.names.includes(g.contract.tool))actions.push(g.contract);
    const panel=document.createElement('details');panel.className='result-guidance';panel.id='result-guidance';
    const summary=document.createElement('summary');summary.textContent='使用建议与错误处理'+(actions.length?'（'+actions.length+'）':'');panel.append(summary);
    if(value.provenance.request_id){const trace=document.createElement('p');trace.className='footnote';trace.textContent='追踪号 '+value.provenance.request_id;panel.append(trace)}
    for(const r of g.recovery||[]){const gap=document.createElement('p');gap.className='footnote';gap.textContent=(GatewayGuidance.policy(r.retry_policy)||r.reason||'')+'：'+(r.instruction||'');panel.append(gap)}
    const list=document.createElement('div');list.className='guidance-list';
    const byTool=new Map();
    for(const a of actions){if(!byTool.has(a.tool))byTool.set(a.tool,[]);byTool.get(a.tool).push(a)}
    for(const [tool,items] of byTool){
      const group=document.createElement('div');group.className='guidance-group';
      const head=document.createElement('p');head.className='footnote';head.textContent=this.title(tool);group.append(head);
      for(const a of items){const b=document.createElement('button');b.type='button';b.className='guidance-item';b.textContent=GatewayGuidance.target(a);b.onclick=()=>this.openTool(a.tool,structuredClone(a.arguments));group.append(b)}
      list.append(group);
    }
    panel.append(list);
    container.append(panel);
  }
}
