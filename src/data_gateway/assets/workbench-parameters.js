/* Human parameter acquisition uses the same MCP tools as the final request. */
(function () {
'use strict';
const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const kindLabels = {grid:'电网',plant:'电厂',substation:'变电站',line:'交流线路',generator:'发电机',transformer:'主变',winding:'变压器绕组',busbar:'母线设备',load:'负荷',storage_unit:'储能单元',line_end:'线路端点',section:'输电断面',connection:'电网联络线组',weather_station:'气象站',common_station:'统一厂站',feeder:'配网馈线',distribution_breaker:'配网断路器',distribution_transformer:'配电变压器'};
const relationLabels={parent_grid:'上级电网',grid:'所属电网',station:'所属厂站',start_station:'起点厂站',end_station:'终点厂站',transformer:'所属主变',line:'所属线路',declared_grid:'源声明电网',first_grid:'第一侧电网',second_grid:'第二侧电网',feeder:'所属馈线',declared_near_station:'源声明邻近厂站'};
const optionLabels={breaker_signal:'配网开关信号',breaker_change:'配网开关变位',transformer_outage:'配变停电',corridor:'市场通道',tie_line:'跨省联络线',day_ahead:'日前计划',intraday:'日内计划',start:'按发生时间',overlap:'与窗口重叠',use:'复用有效缓存',refresh:'刷新数据',bypass:'不使用缓存',period:'整个时段',hour:'按小时',day:'按天',month:'按月',fault:'故障',disaster:'灾害',maintenance:'检修',risk:'风险',demand_response:'需求响应',capacity:'容量',project:'工程项目',plan:'计划',forecast:'预测',constraint:'约束',operation:'运行',timeseries:'时间序列',records:'记录',snapshot:'快照',documents:'文档',min:'最小值',max:'最大值',mean:'样本均值',sum:'求和（需核准可加性）',count:'有效点数',above_count:'超过阈值点数',above_days:'超过阈值日期数'};
const explanations = {
 object_ref:'从业务目录选择对象，页面会带入完整引用，不需要手填编码。',
 metric_ref:'先选择业务对象，再选择实际登记且可查询的指标。',
 station_refs:'逐个选择厂站，可添加多个；这里只描述源连接，不代表完整电气拓扑。',
 scope:'选择已确认的业务区域，或选择一个省/地级电网作为范围。',
 source_id:'选择指定时间窗口实际返回的数据来源；多个来源不会自动合并。',
 measurement_source_id:'选择量测在指定时间窗口的实际数据来源。',
 weather_source_id:'查询该电网、该时间窗口的天气记录后选择来源。',
 route_ref:'从输电通道或联络线目录选择，页面自动携带准确引用。',
 table:'按业务中文名称检索数据表，查看源定义后选择。',
 left_table:'先选左侧业务表，再选择关联字段。',right_table:'选择右侧业务表；字段名称相同不代表业务关系相同。',
 columns:'先选择表，再勾选需要返回的字段。',left_field:'从左侧表的实际字段选择。',right_field:'从右侧表的实际字段选择。',
 start_time:'只需选择日期，从当天零点开始。留空取已登记数据来源的最早记录；查询预算仍适用。',
 end_time:'包含所选日期当天；留空使用执行时的当前时间。',at_time:'按北京时间选择需要核对的时点；有目录数据不等于有历史状态。',
 start_year:'可先选指标，页面会使用已发现分区的年度；分区存在不证明记录完整。',end_year:'年度区间包含结束年；一次最多10年。',
 trading_date:'选择计划业务日期，并非计划发布时间；不要假定当前日期有数据。',
 bin_seconds:'时间桶宽度，必须是每项指标原生采样周期的整数倍。例如分钟数据可选300秒。',
 expected_query_ref:'由“查询预检”返回并自动带入；不是需要自己填写的业务编码。',
 object_id:'从业务对象目录选择准确编码，不根据名称或编码前缀猜测。',
 name:'按准确名称匹配；不知道名称时可留空浏览目录。同名对象需要分别核对。',
 object_name:'填写业务对象名称；可从对象目录选择。',
 measurement_id:'选择实际对象指标后自动带入指标编码。',measurement_obj_id:'选择指标时带入源对象类别编码，与设备ID不同。',
 mapping:'选择已配置的原生表族/采样周期映射；不是物理表名。',
 request:'使用构建器选择表、字段和条件；高级连接/聚合仍可切换完整JSON。',
 queries:'通过选择对象和指标添加查询项；各指标独立处理，不会自动合并来源。',
 resource_type:'从当前可读取的电源/储能分类选择；分类可能重叠，数量不可直接跨类相加。',
 source_type:'选择反向关系的起始对象类型，例如从变电站反查线路时选“交流线路”。',
 relation:'按选定起始对象类型发现已登记关系，不自行拼写关系名。',
 data_ref:'从当前服务实际登记的数据目录选择；没有登记时可使用“对象指标曲线”。',
 service:'从服务发现结果选择已接入的源服务；数据库模式建议使用对象指标流程。',
 method:'先选源服务，再选择该服务明确支持的方法。',
 filters:'可用字段条件构建器；条件值来自真实字典时优先选择字典，未解释值不猜。',
 limit:'只限制返回条数，不等于数据库扫描规模。',offset:'上一页返回的next_offset用于继续翻页，首次保持0。',
 max_records:'本次最多返回的源记录数；达到上限时结果可能不完整。',
 threshold:'阈值与所选指标使用相同单位。仅超过阈值统计需要填写，未知单位时先核对指标定义。',
 statistics:'选择统计项；sum仅适用于已确认可相加的数据，不用功率求和代替电量。',
 query:'业务名称或关键词。语义目录支持中文检索；准确对象名称查询仍是精确匹配。'
};
const important = new Set(['name','query','source_id','measurement_source_id','weather_source_id','columns','filters','limit','source_type','relation','scope']);
function localTime(value) {
 if(!value) return '';
 // Source availability timestamps without offsets are declared source-local Shanghai time.
 if(!/(?:Z|[+-]\d\d:\d\d)$/.test(value)) return value.replace(' ','T').slice(0,19);
 const date = new Date(value);
 if(!Number.isFinite(date.getTime())) return '';
 const parts = Object.fromEntries(new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).formatToParts(date).map(p=>[p.type,p.value]));
 return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}:${parts.second}`;
}
function resolveType(property, schema) {
 if(property.$ref) return resolveType(schema.$defs?.[property.$ref.split('/').pop()] || {}, schema);
 if(property.type) return property.type;
 const branch=(property.anyOf||[]).find(x=>x.type!=='null');
 return branch ? resolveType(branch,schema) : 'object';
}
function dateBound(value,key){
 if(!value)return undefined;
 if(value.length!==10)return value+(value.length===16?':00':'')+'+08:00';
 const start=new Date(value+'T00:00:00+08:00');
 if(key==='end_time')start.setTime(start.getTime()+86400000);
 return localTime(start.toISOString()).slice(0,19)+'+08:00';
}
class ParameterAssistant {
 constructor(hooks) {
  this.hooks=hooks;this.names=new Map();this.metricOptions=new Map();this.generation=0;
  this.dialog=document.createElement('dialog');this.dialog.id='parameter-dialog';this.dialog.setAttribute('aria-labelledby','picker-title');
  this.dialog.innerHTML='<div class="picker-head"><h2 id="picker-title"></h2><button id="picker-close" type="button" aria-label="关闭参数选择">关闭</button></div><div id="picker-body"></div>';
  document.body.append(this.dialog);this.dialog.querySelector('#picker-close').onclick=()=>this.dialog.close();
  this.dialog.addEventListener('close',()=>{this.generation++;});
 }
 label(value) {
  if(value===undefined||value===null||value==='') return '尚未选择';
  return this.names.get(JSON.stringify(value)) || (Array.isArray(value)?`已配置 ${value.length} 项`:typeof value==='object' ?
    value.object_id?`${kindLabels[value.object_type]||'对象'} · ${value.object_id}`:value.measurement_id?`指标 ${value.measurement_id} · ${value.object_ref?.object_id||''}`:value.route_id?`通道 ${value.route_id}`:'已配置，可修改':String(value));
 }
 remember(value,name){this.names.set(JSON.stringify(value),name);return value;}
 supported(name){return this.hooks.tools().some(t=>t.name===name);}
 schema(){return this.hooks.selected()?.inputSchema||{};}
 tool(){return this.hooks.selected()?.name||'';}
 control(key,value,property) {
  const schema=this.schema(), type=resolveType(property,schema);
  const enumeration=property.enum||(property.anyOf||[]).find(x=>x.enum)?.enum;
  const picker=this.pickerFor(key);
  const id='arg-'+key;
  if(picker) {
   const json=type==='object'||type==='array'||(typeof value==='object'&&value!==null);
   const encoded=value===undefined?'':json?JSON.stringify(value):String(value);
   return `<input type="hidden" id="${escape(id)}" data-key="${escape(key)}" data-format="${json?'json':'string'}" value="${escape(encoded)}"><div class="chosen-value">${escape(this.label(value))}</div><button type="button" class="pick-button" data-pick="${escape(key)}">${escape(picker.label)}</button>${value!==undefined?` <button type="button" class="link-button" data-clear="${escape(key)}">清除</button>`:''}`;
  }
  if(['start_time','end_time'].includes(key))return `<input type="date" id="${escape(id)}" data-key="${escape(key)}" data-timezone="shanghai" value="${escape(localTime(value).slice(0,10))}">`;
  if(key.endsWith('_time')) return `<input type="datetime-local" step="1" id="${escape(id)}" data-key="${escape(key)}" data-timezone="shanghai" value="${escape(localTime(value))}">`;
  if(key==='trading_date')return `<input type="date" id="${id}" data-key="${key}" value="${escape(value||'')}">`;
  if(enumeration)return `<select id="${id}" data-key="${key}"><option value="">请选择</option>${enumeration.map(o=>`<option value="${escape(o)}" ${value===o?'selected':''}>${escape(kindLabels[o]||optionLabels[o]||o)}</option>`).join('')}</select>`;
  if(type==='boolean')return `<select id="${id}" data-key="${key}"><option value="">使用默认值</option><option value="true" ${value===true?'selected':''}>是</option><option value="false" ${value===false?'selected':''}>否</option></select>`;
  if(type==='object'||type==='array')return `<textarea id="${id}" data-key="${key}" data-format="json" spellcheck="false" placeholder="${type==='array'?'[]':'{}'}">${value===undefined?'':escape(JSON.stringify(value,null,2))}</textarea>`;
  return `<input id="${id}" data-key="${key}" type="${['integer','number'].includes(type)?'number':'text'}" ${type==='integer'?'step="1"':''} value="${value===undefined?'':escape(value)}">`;
 }
 pickerFor(key) {
  const tool=this.tool();
  if(key==='object_ref')return {label:'从业务目录选择对象'};
  if(key==='metric_ref')return {label:'选择对象和指标'};
  if(key==='station_refs')return {label:'添加厂站'};
  if(key==='scope')return {label:'选择业务区域'};
  if(key==='route_ref')return {label:'选择输电通道或联络线'};
  if(['table','left_table','right_table'].includes(key)&&this.supported('search_data_catalog'))return {label:'从语义目录选择表'};
  if(['columns','left_field','right_field','order_by'].includes(key)&&this.supported('describe_data_table'))return {label:key==='columns'||key==='order_by'?'选择字段':'选择关联字段'};
  if(['source_id','measurement_source_id'].includes(key)&&['query_object_series','discover_metric_sources','align_grid_weather_with_metric'].includes(tool))return {label:'发现并选择数据来源'};
  if(key==='weather_source_id'&&tool==='align_grid_weather_with_metric')return {label:'发现天气来源'};
  if(key==='data_ref')return {label:'选择已登记数据'};
  if(key==='request'&&['prepare_data_query','execute_data_query'].includes(tool))return {label:'用表和字段构建查询'};
  if(key==='filters'&&['profile_data_table','query_source_records','query_source_metadata'].includes(tool))return {label:'添加筛选条件'};
  if(['object_id','object_name'].includes(key)&&this.supported('find_business_objects'))return {label:'查找业务对象'};
  if(['measurement_id','measurement_obj_id','mapping'].includes(key)&&this.supported('list_object_metrics'))return {label:'选择对象指标与映射'};
  if(key==='queries'&&['align_object_metrics','get_metric_coverage_report'].includes(tool))return {label:'添加指标查询'};
  if(key==='resource_type')return {label:'选择电源资源类型'};
  if(key==='statistics')return {label:'选择统计项'};
  if(key==='source_type')return {label:'选择关系起始类型'};
  if(key==='relation')return {label:'发现已登记关系'};
  if(key==='service'||key==='method')return {label:'发现源服务与方法'};
  return null;
 }
 render(args) {
  const schema=this.schema();this.currentTool=this.tool();
  const required=schema.required||[], primary=[],secondary=[];
  for(const [key,p] of Object.entries(schema.properties||{})) {
   const help=explanations[key]||p.description||'请依据当前工具说明填写；不确定时先使用对应发现工具，勿猜测编码。';
   const html=`<div class="parameter-field" data-field="${escape(key)}"><label for="arg-${escape(key)}">${escape(this.hooks.labels[key]||p.title||key)}${required.includes(key)?'<span class="required">必填</span>':''}</label>${this.control(key,args[key],p)}<div class="field-help">${escape(help)} <code>${escape(key)}</code></div></div>`;
   (required.includes(key)||important.has(key)?primary:secondary).push(html);
  }
  const legacy=['query_database_series','query_measurement_history','get_operation_statistics'].includes(this.tool());
  let intro=legacy?'<div class="notice">这是底层接口，面向已有准确源定义的验证。常规取数可使用“对象指标曲线”的选择流程。<button type="button" id="guided-alternative" class="link-button">切换到对象指标流程 →</button></div>':'';
  document.getElementById('tool-fields').innerHTML=intro+primary.join('')+(secondary.length?`<details class="optional-fields"><summary>其它可选参数（${secondary.length}）</summary><div class="fields" style="margin-top:16px">${secondary.join('')}</div></details>`:'')||'<div class="notice">这个工具无需参数，可以直接执行。</div>';
  if(schema.properties?.start_time&&schema.properties?.metric_ref) {
   const dateButton=document.createElement('button');dateButton.type='button';dateButton.id='available-dates';dateButton.textContent='查询可用历史日期';dateButton.className='pick-button';dateButton.onclick=()=>this.open('dates');
   document.querySelector('[data-field="start_time"]').append(dateButton);
  }
  document.querySelectorAll('#tool-fields [data-pick]').forEach(b=>b.onclick=()=>this.open(b.dataset.pick));
  document.querySelectorAll('#tool-fields [data-clear]').forEach(b=>b.onclick=()=>this.set(b.dataset.clear,undefined));
  document.querySelectorAll('#tool-fields [data-key]').forEach(e=>e.addEventListener('change',()=>this.invalidate(e.dataset.key)));
  const alternative=document.getElementById('guided-alternative');if(alternative)alternative.onclick=()=>this.hooks.openTool('query_object_series',{});
 }
 read(requireFields=true) {
  const result={},schema=this.schema();
  for(const e of document.querySelectorAll('#tool-fields [data-key]')) {
   const key=e.dataset.key,type=resolveType(schema.properties[key],schema),raw=e.value;
   if(raw==='') {if(requireFields&&(schema.required||[]).includes(key))throw Error('请先填写或选择：'+(this.hooks.labels[key]||key));continue;}
   let value;
   if(e.dataset.timezone)value=dateBound(raw,key);
   else if(e.dataset.format==='json') {try{value=JSON.parse(raw)}catch{throw Error((this.hooks.labels[key]||key)+'的JSON格式不正确')}}
   else if(e.dataset.format==='string')value=raw;
   else if(type==='boolean')value=raw==='true';
   else if(['number','integer'].includes(type)){value=Number(raw);if(!Number.isFinite(value)||(type==='integer'&&!Number.isInteger(value)))throw Error((this.hooks.labels[key]||key)+'必须是'+(type==='integer'?'整数':'数字'));}
   else value=raw;
   result[key]=value;
  }
  if(requireFields&&result.start_time&&result.end_time&&new Date(result.start_time)>=new Date(result.end_time))throw Error('结束时间必须晚于开始时间。');
  return result;
 }
 invalidate(key) {
  const args=this.read(false), remove=this.dependents(key);let changed=false;
  if(['start_time','end_time'].includes(key)&&this.tool()==='align_object_metrics'&&args.queries){delete args.queries;changed=true;}
  for(const field of remove)if(args[field]!==undefined){delete args[field];changed=true;}
  if(changed){this.render(args);document.getElementById('argument-error').textContent='前置参数已变化，相关字段/来源已清除，请重新选择。';}
 }
 dependents(key){return {metric_ref:['source_id','measurement_source_id','weather_source_id'],object_ref:['metric_ref','source_id','source_type','relation'],start_time:['source_id','measurement_source_id','weather_source_id'],end_time:['source_id','measurement_source_id','weather_source_id'],table:['columns','filters','order_by'],left_table:['left_field'],right_table:['right_field'],source_type:['relation'],request:['expected_query_ref'],service:['method','request']}[key]||[];}
 set(key,value,extra={}) {
  const args=this.read(false);if(['start_time','end_time'].includes(key)&&this.tool()==='align_object_metrics')delete args.queries;for(const dependent of this.dependents(key))delete args[dependent];
  if(value===undefined)delete args[key];else args[key]=value;
  for(const [k,v] of Object.entries(extra))if(this.schema().properties?.[k])args[k]=v;
  this.render(args);document.getElementById('raw-arguments').value=JSON.stringify(args,null,2);
 }
 show(title,html) {
  this.generation++;document.getElementById('picker-title').textContent=title;document.getElementById('picker-body').innerHTML=html;
  if(!this.dialog.open)this.dialog.showModal();
  return this.generation;
 }
 error(error) {
  if(error.stale)return;
  const body=document.getElementById('picker-body');let box=body.querySelector('.picker-error');
  if(!box){box=document.createElement('div');box.className='notice error picker-error';box.setAttribute('role','alert');body.prepend(box)}box.textContent=error.message;
 }
 async fetch(name,args) {
  if(!this.supported(name))throw Error('当前服务没有提供 '+name+'，请刷新能力或连接新版数据库网关。');
  const generation=this.generation, response=await this.hooks.call(name,args);
  if(generation!==this.generation||!this.dialog.open)throw Object.assign(Error('Expired picker'),{stale:true});
  const value=response.response?.structuredContent;
  if(!value||['unavailable','error'].includes(value.status))throw Error((value?.gaps||[]).map(x=>x.message).join('；')||(response.response?.content||[]).filter(c=>c.type==='text').map(c=>c.text).join('；')||'无法获取候选数据');
  return value.data;
 }
 async run(button,action){button.disabled=true;try{await action()}catch(error){this.error(error)}finally{button.disabled=false}}
 choose(key,value,name,extra={}){if(name)this.remember(value,name);this.set(key,value,extra);this.dialog.close();}
 async open(key) {
  try {
   this.read(false);
   if(['metric_ref','measurement_id','measurement_obj_id','mapping'].includes(key))return this.pickObject('选择指标所属对象',this.tool()==='align_grid_weather_with_metric'?['grid']:null,object=>this.pickMetric(object,key));
   if(key==='object_ref')return this.pickObject('选择业务对象',({query_grid_weather:['grid'],get_power_resource:['plant'],get_section_definition:['section']}[this.tool()]),object=>this.choose(key,object.object_ref,object.name));
   if(key==='station_refs')return this.pickObject('添加厂站',['substation','plant'],object=>{this.remember(object.object_ref,object.name);const current=this.read(false)[key]||[];if(!current.some(x=>JSON.stringify(x)===JSON.stringify(object.object_ref)))current.push(object.object_ref);this.choose(key,current,current.map(x=>this.label(x)).join('、')) });
   if(key==='queries')return this.pickObject('选择指标所属对象',this.tool()==='align_grid_weather_with_metric'?['grid']:null,object=>this.pickMetric(object,key));
   if(key==='scope')return this.pickScope();
   if(key==='route_ref')return this.pickRoute();
   if(['table','left_table','right_table'].includes(key))return this.pickTable(table=>this.choose(key,table.table_ref,this.hooks.businessName(table)));
   if(['columns','order_by','left_field','right_field'].includes(key))return this.pickFields(key);
   if(['source_id','measurement_source_id','weather_source_id'].includes(key))return this.pickSource(key);
   if(key==='dates')return this.pickDates();
   if(key==='request')return this.queryBuilder();
   if(key==='filters')return this.filterBuilder();
   if(['object_id','object_name'].includes(key))return this.pickObject('选择业务对象',null,object=>this.choose(key,key==='object_id'?object.object_ref.object_id:object.name,object.name));
   if(key==='data_ref')return this.pickDataset();
   if(key==='resource_type')return this.pickResourceType();
   if(key==='statistics')return this.pickStatistics();
   if(key==='source_type'||key==='relation')return this.pickRelation(key);
   if(key==='service'||key==='method')return this.pickService(key);
  }catch(error){this.show('参数获取','');this.error(error)}
 }
 async pickObject(title,allowed,onChoose) {
  this.show(title,'<p class="muted">正在读取实际业务对象类型…</p>');
  try {
   const catalog=await this.fetch('discover_object_catalog',{}), types=catalog.object_types.filter(t=>t.queryable&&(!allowed||allowed.includes(t.object_type)));
   if(!types.length)throw Error('当前数据源没有可查询的相应对象类型。');
   // Type order is presentation only; no object or identity is selected automatically.
   types.sort((a,b)=>(a.object_type==='grid'?-1:b.object_type==='grid'?1:0));
   this.show(title,`<p class="picker-note">请选择对象类型，再按名称关键词查找。留空可浏览目录；候选对象不会自动择一。</p><div class="picker-form"><label for="pick-kind">对象类型</label><select id="pick-kind">${types.map(t=>`<option value="${t.object_type}">${escape(t.label)}</option>`).join('')}</select><label for="pick-search">名称关键词（可留空）</label><input id="pick-search" placeholder="例如：北京电网"><button id="pick-find" class="primary">查找对象</button></div><div id="pick-results"></div>`);
   const load=async(offset=0)=>{const type=document.getElementById('pick-kind').value,name=document.getElementById('pick-search').value.trim();
    document.getElementById('pick-results').innerHTML='<p class="muted">正在查找对象…</p>';
    const data=await this.fetch('find_business_objects',{object_type:type,...(name?{query:name}:{}),limit:20,offset});
    document.getElementById('pick-results').innerHTML=(data.objects||[]).map((o,i)=>`<div class="picker-item"><div><strong>${escape(o.name)}</strong><code>${escape(o.object_ref.object_id)} · ${escape(o.object_type_label)}</code></div><button data-object="${i}">${escape(o.name||'选择此对象')}</button></div>`).join('')||'<div class="empty">没有找到对象。可尝试更短的关键词或清空名称浏览。</div>';
    document.querySelectorAll('[data-object]').forEach(b=>b.onclick=()=>this.run(b,()=>onChoose(data.objects[Number(b.dataset.object)])));
    if(data.next_offset!==null){const b=document.createElement('button');b.textContent='下一页';b.onclick=()=>this.run(b,()=>load(data.next_offset));document.getElementById('pick-results').append(b)}
   };
   const button=document.getElementById('pick-find');button.onclick=()=>this.run(button,()=>load());
   document.getElementById('pick-kind').onchange=()=>{this.generation++;document.getElementById('pick-results').innerHTML='';};
   document.getElementById('pick-search').oninput=()=>{this.generation++;document.getElementById('pick-results').innerHTML='';};
   document.getElementById('pick-search').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();button.click()}};
  }catch(e){this.error(e)}
 }
 async pickMetric(object,key) {
  this.remember(object.object_ref,object.name);
  this.show('选择 '+object.name+' 的指标','<p>正在读取指标定义…</p>');
  const render=async(search='',offset=0)=>{
   const previous=document.getElementById('metric-results');if(previous)previous.innerHTML='<p class="muted">正在查找指标…</p>';
   const data=await this.fetch('list_object_metrics',{object_ref:object.object_ref,limit:20,offset,...(search?{query:search}:{})});
   const options=[];
   for(const m of data.metrics||[])for(const option of m.query_options||[])options.push({metric:m,option});
   this.show('选择 '+object.name+' 的指标',`<p class="picker-note">只展示当前已映射的查询选项。单位与可用年度来自源定义；分区存在不表示该窗口有数据。</p><label for="metric-search">指标名称或编码（可留空浏览）</label><div class="searchbar"><input id="metric-search" value="${escape(search)}" placeholder="例如：发电有功、负荷、频率"><button id="metric-find">查找指标</button></div><div id="metric-results">${options.map(({metric:m,option:o},i)=>`<div class="picker-item"><div><strong>${escape(m.name||m.measurement_id)}</strong><code>${escape(m.measurement_id)} · ${o.sample_seconds} 秒 · ${escape(m.unit||'单位未核准')}</code><small>分区年度：${escape(o.available_partition_years.join('、')||'无可读分区')}</small></div><button data-metric="${i}" data-metric-id="${escape(m.measurement_id)}">选择此指标</button></div>`).join('')||'<div class="empty">本页没有已映射指标。可查看下一页或输入指标编码；没有映射时不能生成可用引用。</div>'}</div>`);
   document.getElementById('metric-search').oninput=()=>{this.generation++;document.getElementById('metric-results').innerHTML='';};
   const find=document.getElementById('metric-find');find.onclick=()=>this.run(find,()=>render(document.getElementById('metric-search').value.trim()));
   if(data.next_offset!==null){const next=document.createElement('button');next.textContent='下一页指标';next.onclick=()=>this.run(next,()=>render(search,data.next_offset));document.getElementById('metric-results').append(next)}
   document.querySelectorAll('[data-metric]').forEach(button=>button.onclick=()=>{
    const {metric,option}=options[Number(button.dataset.metric)],ref=option.metric_ref;
    this.remember(ref,`${object.name} / ${metric.name||metric.measurement_id} / ${option.sample_seconds} 秒`);this.metricOptions.set(JSON.stringify(ref),option);
    if(key==='queries') {
     const entry={metric_ref:ref};
     if(this.tool()==='align_object_metrics'){const selectSource=()=>this.pickSourceFor(ref,source=>{entry.source_id=source;this.appendQuery(entry)});const args=this.read(false);return selectSource();}
     return this.appendQuery(entry);
    }
    if(key==='metric_ref') {
     const years=option.available_partition_years,extra={};if(years.length){extra.start_year=years[0];extra.end_year=years[years.length-1];}
     return this.choose(key,ref,null,extra);
    }
    this.set(key,key==='mapping'?ref.mapping_id:key==='measurement_obj_id'?ref.measurement_object_type:ref.measurement_id,
     {object_id:object.object_ref.object_id,measurement_id:ref.measurement_id,measurement_obj_id:ref.measurement_object_type,mapping:ref.mapping_id,table:object.source_evidence?.table});this.dialog.close();
   });
  };
  try{await render()}catch(e){this.error(e)}
 }
 appendQuery(entry){const entries=this.read(false).queries||[];if(!entries.some(x=>JSON.stringify(x)===JSON.stringify(entry)))entries.push(entry);this.choose('queries',entries,entries.map(x=>this.label(x.metric_ref)+(x.source_id?' / 来源 '+x.source_id:'')).join('；'));}
 async pickDates(refOverride=null,onWindow=null) {
  const args=this.read(false),ref=refOverride||args.metric_ref;
  if(!ref)return this.show('先选择指标','<div class="notice">请先关闭此窗口，点击“选择对象和指标”。可用日期需要根据准确对象和指标查询。</div>');
  this.show('查询可用历史日期','<p>正在核对实际年度记录…</p>');
  try {
   let option=this.metricOptions.get(JSON.stringify(ref));
   if(!option){const metrics=await this.fetch('list_object_metrics',{object_ref:ref.object_ref,measurement_id:ref.measurement_id,limit:20});option=metrics.metrics.flatMap(m=>m.query_options||[]).find(o=>JSON.stringify(o.metric_ref)===JSON.stringify(ref));}
   const years=option?.available_partition_years||[];
   if(!years.length)throw Error('该指标没有可读年度分区。请检查数据接入，不能假定今天有数据。');
   const end=Math.max(...years),start=Math.max(Math.min(...years),end-9);
   const data=await this.fetch('get_metric_availability',{metric_ref:ref,start_year:start,end_year:end});
   const choices=data.years.flatMap(y=>(y.sources||[]).map(s=>({...s,year:y.year})));
   this.show('选择实际记录窗口',`<p class="picker-note">查询年度 ${start}—${end}。下面是源记录的首末时间，不保证每个采样点有效。选择后先查记录起点的5分钟，再发现实际来源。</p>${choices.map((s,i)=>`<div class="picker-item"><div><strong>${s.year} · 来源 ${escape(s.source_id)}</strong><small>${escape(s.first_record_time)} 至 ${escape(s.last_record_time)}</small><small>${Number(s.record_count).toLocaleString()} 条源记录</small></div><button data-date="${i}">使用该日期</button></div>`).join('')||'<div class="empty">已检查年度没有匹配记录。不要用空结果推断其它年度。</div>'}`);
   document.querySelectorAll('[data-date]').forEach(b=>b.onclick=()=>{
    const s=choices[Number(b.dataset.date)],start=localTime(s.first_record_time)+'+08:00',date=new Date(start);
    if(!Number.isFinite(date.getTime()))return this.error(Error('源时间无法解析，请检查原始记录。'));
    const end=new Date(date.getTime()+300000).toISOString();this.set('start_time',start,{end_time:localTime(end)+'+08:00'});if(onWindow)return onWindow();this.dialog.close();
   });
  }catch(e){this.error(e)}
 }
 async pickSourceFor(ref,onChoose) {
  const args=this.read(false);
  this.show('选择实际数据来源','<p>正在查询指定窗口…</p>');
  if(new Date(args.start_time)>=new Date(args.end_time))return this.error(Error('结束时间必须晚于开始时间。'));
  try {
   const data=await this.fetch('discover_metric_sources',{metric_ref:ref,start_time:args.start_time,end_time:args.end_time});
   this.show('选择实际数据来源',`<p class="picker-note">来源候选仅对应当前对象、指标和时间窗口。请选择一个来源；不会自动取第一项或合并。</p>${data.sources.map((s,i)=>`<div class="picker-item"><div><strong>${escape(s.source_id)}</strong><small>有效点 ${s.coverage?.valid_points??'未知'} / 预期 ${s.coverage?.expected_points??'未知'} · 原始记录 ${s.sample_records??'未知'}</small></div><button data-source="${i}" ${s.source_id===null||s.source_id===''?'disabled':''}>选择此来源</button></div>`).join('')||'<div class="empty">该窗口没有发现来源。请调整日期或查看可用历史日期。</div>'}`);
   document.querySelectorAll('[data-source]').forEach(b=>b.onclick=()=>onChoose(data.sources[Number(b.dataset.source)].source_id));
  }catch(e){this.error(e)}
 }
 async pickSource(key) {
  const args=this.read(false);
  if(key==='weather_source_id') {
   this.show('选择天气来源','<p>正在查询天气记录…</p>');
   try {
    if(!args.metric_ref)throw Error('请先选择电网指标。');
    const data=await this.fetch('query_grid_weather',{object_ref:args.metric_ref.object_ref,start_time:args.start_time,end_time:args.end_time,max_records:100});
    const rows=data.records||data.observations||[];const sources=[...new Set(rows.map(r=>r.source_id).filter(Boolean))];
    this.show('选择天气来源',sources.map((source,i)=>`<div class="picker-item"><strong>${escape(source)}</strong><button data-weather="${i}">选择此来源</button></div>`).join('')||'<div class="empty">当前返回记录中没有天气来源。可缩短或调整窗口。</div>');
    document.querySelectorAll('[data-weather]').forEach(b=>b.onclick=()=>this.choose(key,sources[Number(b.dataset.weather)]));
   }catch(e){this.error(e)}
   return;
  }
  if(!args.metric_ref)return this.show('先选择指标','<div class="notice">请先选择对象和指标，再发现来源。日期可留空。</div>');
  return this.pickSourceFor(args.metric_ref,source=>this.choose(key,source));
 }
 async pickScope() {
  this.show('选择业务区域','<p>正在读取已确认区域…</p>');
  try {
   const data=await this.fetch('discover_region_scopes',{}),scopes=[...data.regions,...data.groups];
   this.show('选择业务区域',`<p class="picker-note">这些名称来自网关已确认的区域规则。经营区作为范围不等于统计口径。</p>${scopes.map((s,i)=>`<button class="scope-choice" data-scope="${i}">${escape(s.name)}<small>${escape(s.members.map(m=>m.name).join('、'))}</small></button>`).join('')}${this.tool()!=='resolve_region_scope'?'<button id="scope-object">选择省/地级电网 →</button>':''}`);
   document.querySelectorAll('[data-scope]').forEach(b=>b.onclick=()=>this.choose('scope',scopes[Number(b.dataset.scope)].scope_id,scopes[Number(b.dataset.scope)].name));
   const button=document.getElementById('scope-object');if(button)button.onclick=()=>this.pickGridScope();
  }catch(e){this.error(e)}
 }
 async pickGridScope() {
  this.show('选择范围电网','<p>正在读取国网所属目录…</p>');
  try {
   const members=[],seen=new Set();let offset=0,scopeRef=null,rootIds=null;
   while(offset!==null) {
    const page=await this.fetch('get_region_members',{scope:'state_grid',limit:500,offset,...(scopeRef?{expected_scope_ref:scopeRef}:{})});
    if(!page.directory_membership_verified)throw Error('当前源尚未验证电网目录归属。');
    if(scopeRef&&page.scope_ref!==scopeRef)throw Error('目录版本已变化，请重新打开选择器。');
    scopeRef=page.scope_ref;rootIds=page.root_grid_ids;
    for(const member of page.members) {
     if(seen.has(member.object_ref.object_id))throw Error('目录返回重复对象，请重新读取。');
     seen.add(member.object_ref.object_id);members.push(member);
    }
    if(members.length>50000)throw Error('目录超出浏览范围，请使用区域成员查询。');
    if(page.next_offset!==null&&page.next_offset<=offset)throw Error('目录分页未前进。');
    offset=page.next_offset;
   }
   const byId=new Map(members.map(m=>[m.object_ref.object_id,m])),children=new Map();
   for(const member of members) {
    const parent=member.source_parent_id;
    if(!children.has(parent))children.set(parent,[]);
    children.get(parent).push(member);
   }
   if(rootIds?.length!==1||!byId.has(rootIds[0]))throw Error('国网目录根节点缺失。');
   const root=rootIds[0];
   const render=(parentId)=>{
    const parent=byId.get(parentId),items=children.get(parentId)||[];
    this.show('选择范围电网',`<p class="picker-note">当前：${escape(parent.name)}。按源目录逐级选择；目录归属不代表模型完整或设备在运。</p>${parentId!==root?'<button id="scope-up">返回上级</button>':''}<div id="grid-scope-results">${items.map((m,i)=>`<div class="picker-item"><div><strong>${escape(m.name||'未命名电网')}</strong><code>${escape(m.object_ref.object_id)}</code></div><button data-grid-select="${i}">选择此范围</button>${children.has(m.object_ref.object_id)?`<button data-grid-down="${i}">查看下级</button>`:''}</div>`).join('')||'<div class="empty">没有下级目录。</div>'}</div>`);
    const up=document.getElementById('scope-up');if(up)up.onclick=()=>render(parent.source_parent_id);
    document.querySelectorAll('[data-grid-select]').forEach(b=>b.onclick=()=>{const m=items[Number(b.dataset.gridSelect)];this.choose('scope',m.object_ref,m.name)});
    document.querySelectorAll('[data-grid-down]').forEach(b=>b.onclick=()=>render(items[Number(b.dataset.gridDown)].object_ref.object_id));
   };
   render(root);
  }catch(e){this.error(e)}
 }
 async pickRoute() {
  this.show('选择输电通道或联络线','<label for="route-kind">类型</label><select id="route-kind"><option value="corridor">市场通道</option><option value="tie_line">跨省联络线</option></select><label for="route-name">准确名称（可留空浏览）</label><input id="route-name"><button id="route-find" class="primary">查找通道</button><div id="route-results"></div>');
  if(this.tool()==='get_transfer_route_paths')document.getElementById('route-kind').querySelector('[value="tie_line"]').remove();
  const button=document.getElementById('route-find');const load=async(offset=0)=>{
   const name=document.getElementById('route-name').value.trim(),type=document.getElementById('route-kind').value;
   const data=await this.fetch('find_transfer_routes',{route_type:type,...(name?{name}:{}),limit:20,offset});
   document.getElementById('route-results').innerHTML=data.routes.map((r,i)=>`<div class="picker-item"><div><strong>${escape(r.name)}</strong><code>${escape(r.route_ref.route_id)}</code></div><button data-route="${i}">选择通道</button></div>`).join('')||'<div class="empty">没有匹配通道，请调整准确名称或留空浏览。</div>';
   document.querySelectorAll('[data-route]').forEach(b=>b.onclick=()=>{const r=data.routes[Number(b.dataset.route)];this.choose('route_ref',r.route_ref,r.name)});
   if(data.next_offset!==null){const next=document.createElement('button');next.textContent='下一页';next.onclick=()=>this.run(next,()=>load(data.next_offset));document.getElementById('route-results').append(next)}
  };button.onclick=()=>this.run(button,()=>load());
 }
 async pickTable(onChoose) {
  this.show('从语义目录选择表','<label for="table-search">业务中文名称或表名</label><div class="searchbar"><input id="table-search" placeholder="例如：气象站、电网"><button id="table-find" class="primary">搜索数据表</button></div><div id="table-results"></div>');
  const button=document.getElementById('table-find');const load=async(offset=0)=>{
   const data=await this.fetch('search_data_catalog',{query:document.getElementById('table-search').value,limit:20,offset});
   document.getElementById('table-results').innerHTML=data.tables.map((t,i)=>`<div class="picker-item"><div><strong>${escape(this.hooks.businessName(t))}</strong><code>${escape(t.table_ref)}</code><small>${t.readable?'可读':'未连接'} · 目录估计 ${t.estimated_rows??'未知'} 行</small></div><button data-table="${i}" ${t.readable?'':'disabled'}>选择此表</button></div>`).join('')||'<div class="empty">没有匹配数据表，试试更短的业务词。</div>';
   document.querySelectorAll('[data-table]').forEach(b=>b.onclick=()=>this.run(b,()=>onChoose(data.tables[Number(b.dataset.table)])));
   if(data.next_offset!==null){const next=document.createElement('button');next.textContent='下一页';next.onclick=()=>this.run(next,()=>load(data.next_offset));document.getElementById('table-results').append(next)}
  };button.onclick=()=>this.run(button,()=>load());
 }
 async pickFields(key) {
  const args=this.read(false),table=args[key==='left_field'?'left_table':key==='right_field'?'right_table':'table'];
  this.show('选择字段','<p>正在读取字段业务定义…</p>');
  try {
   if(!table)throw Error('请先从语义目录选择相应数据表。');
   const data=await this.fetch('describe_data_table',{table,include_column_details:true});
   const multiple=['columns','order_by'].includes(key),selected=new Set(Array.isArray(args[key])?args[key]:args[key]?[args[key]]:[]);
   this.show('选择字段',`<p class="picker-note">${escape(this.hooks.businessName(data))} · ${escape(table)}</p><div class="field-choices">${data.columns.map((c,i)=>`<label><input type="${multiple?'checkbox':'radio'}" name="field-choice" data-field-name="${escape(c.name)}" value="${i}" ${selected.has(c.name)?'checked':''}> <strong>${escape(this.fieldLabel(c))}</strong><code>${escape(c.name)} · ${escape(c.data_type)}</code></label>`).join('')}</div><button id="fields-apply" class="primary">使用所选字段</button>`);
   document.getElementById('fields-apply').onclick=()=>{const chosen=[...document.querySelectorAll('[name="field-choice"]:checked')].map(e=>data.columns[Number(e.value)]);if(!chosen.length)return this.error(Error('请至少选择一个字段。'));this.choose(key,multiple?chosen.map(c=>c.name):chosen[0].name,chosen.map(c=>this.fieldLabel(c)).join('、'))};
  }catch(e){this.error(e)}
 }
 fieldLabel(c){const active=(c.business_definitions||[]).filter(x=>x.EFFECT_FLAG==='Y');return active.length===1?active[0].PROPERTY_NAME_CHN||c.name:c.name+'（含义待核准）';}
 async queryBuilder(){return this.pickTable(table=>this.buildQuery(table));}
 async buildQuery(table) {
  this.show('构建查询','<p>正在读取字段…</p>');
  try {
   const data=await this.fetch('describe_data_table',{table:table.table_ref,include_column_details:true});
   this.show('构建查询',`<p class="picker-note">${escape(this.hooks.businessName(table))}。先选择字段和条件，提交后建议先预检。连接和聚合可在完整JSON中扩展。</p><div class="field-choices">${data.columns.map((c,i)=>`<label><input type="checkbox" name="query-column" data-field-name="${escape(c.name)}" value="${i}" ${['ID','NAME'].includes(c.name)?'checked':''}> ${escape(this.fieldLabel(c))}<code>${escape(c.name)}</code></label>`).join('')}</div><h3>筛选条件（可选）</h3><div id="builder-filters"></div><button id="builder-add-filter">添加条件</button><label for="builder-limit">最多返回条数</label><input id="builder-limit" type="number" min="1" max="1000" value="20"><p class="field-help">全部条件按“并且”组合；不填条件时仍受返回条数和执行超时限制。</p><button id="builder-apply" class="primary">使用查询定义</button>`);
   this.conditionRows(data.columns);
   document.getElementById('builder-apply').onclick=()=>{
    try {
     const columns=[...document.querySelectorAll('[name="query-column"]:checked')].map(e=>'t.'+data.columns[Number(e.value)].name),limit=Number(document.getElementById('builder-limit').value);
     if(!columns.length)throw Error('请至少选择一个返回字段。');if(!Number.isInteger(limit)||limit<1||limit>1000)throw Error('返回条数应为1至1000的整数。');
     const filters=this.readConditions(data.columns,true);this.choose('request',{table:table.table_ref,columns,filters,limit},`${this.hooks.businessName(table)} · ${columns.length} 字段 · ${filters.length} 条件`);
    }catch(e){this.error(e)}
   };
  }catch(e){this.error(e)}
 }
 conditionRows(columns) {
  document.getElementById('builder-add-filter').onclick=()=>{
   const row=document.createElement('div');row.className='condition-row';
   row.innerHTML=`<select aria-label="条件字段">${columns.map((c,i)=>`<option value="${i}">${escape(this.fieldLabel(c))} · ${escape(c.name)}</option>`).join('')}</select><select aria-label="条件操作"><option value="eq">等于</option><option value="ne">不等于</option><option value="gte">大于等于</option><option value="lt">小于</option><option value="null">为空</option></select><input aria-label="条件值" placeholder="按源编码或值填写"><button type="button" aria-label="删除条件">删除</button>`;
   row.querySelector('button').onclick=()=>row.remove();row.querySelectorAll('select')[1].onchange=e=>row.querySelector('input').disabled=e.target.value==='null';document.getElementById('builder-filters').append(row);
  };
 }
 readConditions(columns,qualified) {
  const conditions=[];
  for(const row of document.querySelectorAll('.condition-row')) {
   const selects=row.querySelectorAll('select'),field=columns[Number(selects[0].value)],op=selects[1].value;
   let value=op==='null'?null:row.querySelector('input').value;
   if(op!=='null'&&value==='')throw Error('请填写条件值；空值请使用“为空”。');
   if(value!==null&&/^(INT|INTEGER|BIGINT|SMALLINT|FLOAT|DOUBLE|REAL)/i.test(field.data_type)){value=Number(value);if(!Number.isFinite(value))throw Error('数值字段条件必须是有限数字。');}
   conditions.push({field:(qualified?'t.':'')+field.name,op:op==='null'?'eq':op,value});
  }
  return conditions;
 }
 async filterBuilder() {
  this.show('构建筛选条件','<p>正在读取字段…</p>');
  try {
   const table=this.read(false).table;if(!table)throw Error('请先选择数据表。');
   const data=await this.fetch('describe_data_table',{table,include_column_details:true});
   this.show('构建筛选条件','<p class="picker-note">条件全部按“并且”组合；每个字段在该单表接口中只设一个条件。</p><div id="builder-filters"></div><button id="builder-add-filter">添加条件</button><button id="filters-apply" class="primary">使用这些条件</button>');this.conditionRows(data.columns);
   document.getElementById('filters-apply').onclick=()=>{try{const filters={};for(const c of this.readConditions(data.columns,false)){if(c.field in filters)throw Error('同一字段不能重复，复杂范围请用完整JSON。');filters[c.field]={op:c.op,value:c.value};}this.choose('filters',filters,`${Object.keys(filters).length} 个条件`)}catch(e){this.error(e)}};
  }catch(e){this.error(e)}
 }
 async pickDataset() {
  this.show('选择已登记数据','<label for="dataset-query">对象或指标关键词</label><input id="dataset-query"><button id="dataset-find">搜索已登记数据</button><div id="dataset-results"></div>');
  const button=document.getElementById('dataset-find');button.onclick=()=>this.run(button,async()=>{
   const data=await this.fetch('find_operation_data',{query:document.getElementById('dataset-query').value});
   document.getElementById('dataset-results').innerHTML=data.map((d,i)=>`<div class="picker-item"><div><strong>${escape(d.object_name)} / ${escape(d.indicator)}</strong><code>${escape(d.data_ref||d.id)}</code></div><button data-dataset="${i}">选择数据</button></div>`).join('')||'<p>没有已登记数据，可改用对象指标流程。</p>';
   document.querySelectorAll('[data-dataset]').forEach(b=>b.onclick=()=>{const d=data[Number(b.dataset.dataset)];this.choose('data_ref',d.data_ref||d.id,`${d.object_name} / ${d.indicator}`)});
  });
 }
 async pickRelation(key) {
  this.show('选择已登记关系','<p>正在读取业务关系…</p>');
  try {
   const data=await this.fetch('discover_object_catalog',{}),args=this.read(false);
   if(key==='source_type'){
    const types=data.object_types.filter(t=>t.queryable&&t.direct_relation_types.length&&(!args.object_ref||!t.direct_relations||t.direct_relations.some(r=>r.target_object_types.includes(args.object_ref.object_type))));
    this.show('选择关系起始类型',types.map((t,i)=>`<button class="scope-choice" data-type="${i}">${escape(t.label)}<small>${escape(t.direct_relation_types.map(r=>relationLabels[r]||r).join('、'))}</small></button>`).join(''));
    document.querySelectorAll('[data-type]').forEach(b=>b.onclick=()=>{const t=types[Number(b.dataset.type)];this.choose(key,t.object_type,t.label)});
   }else{
    const original=data.object_types.find(t=>t.object_type===args.source_type),type=original?{...original,direct_relation_types:original.direct_relations&&args.object_ref?original.direct_relations.filter(r=>r.target_object_types.includes(args.object_ref.object_type)).map(r=>r.relation):original.direct_relation_types}:null;if(!type)throw Error('请先选择关系起始类型。');
    this.show('选择已登记关系',`<p class="picker-note">这些关系从 ${escape(type.label)} 指向其它对象；目标类型兼容性仍由网关核验。</p>`+type.direct_relation_types.map((r,i)=>`<button class="scope-choice" data-relation="${i}">${escape(relationLabels[r]||r)}<small>${escape(r)}</small></button>`).join(''));
    document.querySelectorAll('[data-relation]').forEach(b=>b.onclick=()=>this.choose(key,type.direct_relation_types[Number(b.dataset.relation)],relationLabels[type.direct_relation_types[Number(b.dataset.relation)]]));
   }
  }catch(e){this.error(e)}
 }
 async pickResourceType() {
  this.show('选择电源资源类型','<p>正在读取实际可用分类…</p>');
  try {
   const data=await this.fetch('discover_power_resource_types',{}),types=data.resource_types;
   this.show('选择电源资源类型','<p class="picker-note">来源类别允许重叠；可读取不代表全部资源在运。</p>'+types.map((t,i)=>`<button class="scope-choice" data-resource="${i}" ${t.available?'':'disabled'}>${escape(t.name)}<small>${t.available?'源表可读':'未接入'}</small></button>`).join(''));
   document.querySelectorAll('[data-resource]').forEach(b=>b.onclick=()=>{const t=types[Number(b.dataset.resource)];this.choose('resource_type',t.resource_type,t.name)});
  }catch(e){this.error(e)}
 }
 pickStatistics() {
  const property=this.schema().properties.statistics,branch=property.items?property:(property.anyOf||[]).find(x=>x.items),options=branch?.items?.enum||[],selected=new Set(this.read(false).statistics||[]);
  this.show('选择统计项','<p class="picker-note">默认按源采样值统计，不填补缺测。超过阈值统计还需在可选参数中填写threshold；sum需核准可加性。</p><div class="field-choices">'+options.map((o,i)=>`<label><input type="checkbox" name="stat-choice" value="${i}" ${selected.has(o)?'checked':''}>${escape(optionLabels[o]||o)}</label>`).join('')+'</div><button id="stats-apply" class="primary">使用这些统计项</button>');
  document.getElementById('stats-apply').onclick=()=>{const values=[...document.querySelectorAll('[name="stat-choice"]:checked')].map(e=>options[Number(e.value)]);if(!values.length)return this.error(Error('请至少选择一个统计项，或关闭窗口保留原始曲线查询。'));this.choose('statistics',values,values.map(v=>optionLabels[v]||v).join('、'))};
 }
 async pickService(key) {
  this.show('选择源服务与方法','<p>正在发现源服务…</p>');
  try {
   const data=await this.fetch('discover_measurement_services',{}),options=data.services.flatMap(s=>s.methods.filter(m=>m.callable).map(m=>({service:s.service,method:m.method,kind:m.object_kind})));
   this.show('选择源服务与方法','<p class="picker-note">原生请求DTO仍需依据该方法的request_schema构造；常规业务查询优先使用对象指标流程。</p>'+options.map((o,i)=>`<div class="picker-item"><div><strong>${escape(o.kind)}</strong><code>${escape(o.service)} / ${escape(o.method)}</code></div><button data-method="${i}">使用此方法</button></div>`).join(''));
   document.querySelectorAll('[data-method]').forEach(b=>b.onclick=()=>{const o=options[Number(b.dataset.method)];this.set('service',o.service,{method:o.method});this.dialog.close()});
  }catch(e){this.error(e)}
 }
}
globalThis.ParameterAssistant=ParameterAssistant;
if(typeof module!=='undefined')module.exports={localTime,resolveType,dateBound};
})();
