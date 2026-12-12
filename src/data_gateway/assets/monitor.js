(()=>{
'use strict';
const by=id=>document.getElementById(id), labels={'1s':'1 秒','5s':'5 秒','1m':'1 分钟','1h':'1 小时','1d':'1 天','1mo':'自然月'};
const widths={'1s':1,'5s':5,'1m':60,'1h':3600,'1d':86400,'1mo':2419200};
const names={provider:'提供方',task_id:'任务标识',run_id:'运行标识',request_id:'请求标识',job_id:'后台任务',tool:'工具',status:'状态'};
const format=t=>new Date(t*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});
const value=v=>v==null?'—':typeof v==='number'?String(Math.round(v*100)/100):String(v);
function el(tag,text,parent){const n=document.createElement(tag);n.textContent=text;parent.append(n);return n}
for(const id of ['interval','grain']){
 for(const [k,name] of Object.entries(labels))by(id).add(new Option(name,k));
 by(id).value='5s';
}
for(const [key,text] of Object.entries(names)){
 const input=el('input','',el('label',text,by('fields')));input.name=key;input.maxLength=128;
}
let timer,paused=false,offset=0,filters={},controller,token='',fixedEnd;
function schedule(){
 clearTimeout(timer);
 if(paused||document.hidden)return;
 const unit=by('interval').value,now=Date.now(),date=new Date(now+28800000);
 const due=unit==='1mo'?Date.UTC(date.getUTCFullYear(),date.getUTCMonth()+1,1)-28800000:now+1000*widths[unit];
 function tick(){const left=due-Date.now();if(left<=0)load();else timer=setTimeout(tick,Math.min(left,2147483647))}
 tick();
}
function chart(title,series,points){
 const article=el('article','',by('charts'));el('h2',title,article);
 const legend=el('div','',article);legend.className='legend';
 const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');article.append(svg);
 svg.setAttribute('viewBox','0 0 460 164');svg.setAttribute('role','img');svg.setAttribute('aria-label',title);
 function draw(tag,attrs,text){const node=document.createElementNS(svg.namespaceURI,tag);for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v);if(text!=null)node.textContent=text;svg.append(node);return node}
 const sets=series.map(([key])=>points.map(p=>{
  if(['tools','sources','request_errors','source_errors'].includes(key)&&!p.observed&&!p[key])return null;
  return key.startsWith('rss')&&p[key]!=null?p[key]/1048576:p[key];
 }));
 const max=Math.max(1,...sets.flat().filter(v=>v!=null));
 for(let i=0;i<=3;i++){
  const y=15+40*i;draw('line',{x1:51,x2:452,y1:y,y2:y,stroke:'#e4ecf1'});
  draw('text',{x:45,y:y+4,'text-anchor':'end',fill:'#52687c','font-size':11},value(max*(3-i)/3));
 }
 series.forEach(([key,name],i)=>{
  const color=['#00786e','#3659b3','#af4b13','#8846a8'][i],vals=sets[i];
  el('span','● '+name+' '+value(vals.at(-1)),legend).style.color=color;
  let path='',pen=false;
  vals.forEach((v,j)=>{
   if(v==null){pen=false;return}
   const x=51+401*j/Math.max(1,points.length-1),y=135-120*v/max;
   path+=(pen?'L':'M')+x+' '+y;pen=true;
   if(vals[j-1]==null&&vals[j+1]==null)draw('circle',{cx:x,cy:y,r:2.7,fill:color});
  });
  draw('path',{d:path,stroke:color,'stroke-width':2,fill:'none'});
 });
 if(points.length){for(const side of [0,1])draw('text',{x:side?452:51,y:156,'text-anchor':side?'end':'start',fill:'#52687c','font-size':11},format(points[side?points.length-1:0].at))}
}
function row(id,cells){const tr=el('tr','',by(id));for(const cell of cells)el('td',value(cell),tr);return tr}
function render(d){
 const rt=d.runtime,c=d.counts,coverage=d.coverage;
 const state={online:'在线',unreachable:'网关不可达',not_configured:'未配置管理连接',starting:'采集中'};
 const log={ok:'已接入',missing:'缺失',backfilling:'回填中',unavailable:'不可读',starting:'等待采集'};
 by('coverage').textContent=[rt?.instance_id||'实例未知',state[d.connection],d.updated?format(d.updated):'等待更新','日志'+log[coverage.state],coverage.truncated?'检测到截断':'',coverage.backfill?'首次读取或轮转':'',coverage.malformed?'异常行 '+coverage.malformed:'','源业务结果未知 '+c.unknown].filter(Boolean).join(' · ');
 by('coverage').className=d.connection==='online'&&coverage.state==='ok'?'':'warn';
 for(const id of ['metrics','charts','jobs','calls'])by(id).replaceChildren();
 const observed=d.points.some(p=>p.observed||p.tools||p.sources);
 for(const [title,num] of [['工具请求',c.tools],['源调用尝试',c.sources],['收到源响应',c.responses],['请求失败',c.request_errors],['源执行失败',c.source_errors],['当前在途',rt?.active]]){
  const card=el('div','',by('metrics'));card.className='metric';el('p',title,card);el('b',value(observed||title==='当前在途'?num:null),card)
 }
 chart('调用与失败',[['tools','工具'],['sources','源调用'],['request_errors','请求失败'],['source_errors','源失败']],d.points);
 chart('响应与源等待 P95 · ms',[['tool_ms','工具响应'],['source_ms','源等待']],d.points);
 chart('网关进程 · CPU % / RSS MiB',[['cpu','CPU 均值'],['cpu_peak','CPU 峰值'],['rss','RSS 均值'],['rss_peak','RSS 峰值']],d.points);
 chart('并发峰值',[['active','在途'],['jobs','后台任务']],d.points);
 for(const r of d.rows){
  const tr=row('calls',[format(r.at),r.kind==='tool'?'工具':'源调用',r.provider,r.tool,r.business||r.status,r.elapsed_ms,r.cache_hit==null?null:r.cache_hit?'命中':'未命中']);
  const detail=el('details','',el('td','',tr));el('summary',r.request_id,detail);
  for(const k of ['task_id','run_id','span_id','job_id','error_code','failure_stage','received'])el('p',k+' · '+value(r[k]),detail);
  if(r.task_id){const q=new URLSearchParams({task_id:r.task_id});if(r.run_id)q.set('run_id',r.run_id);el('a','查看诊断 ↗',detail).href='/diagnostics?'+q}
 }
 by('pagination').textContent=d.rows.length?'第 '+(offset/25+1)+' 页 · '+d.rows.length+' 条':'此范围内没有可用明细';
 by('prev').disabled=!offset;by('next').disabled=!d.more;
 const pair=(a,b)=>value(a)+' / '+value(b);
 for(const j of rt?.jobs||[]){
  const progress=j.completed_shards!=null?pair(j.completed_shards,j.total_shards)+' 片':
    j.completed_tasks!=null?pair(j.completed_tasks,j.total_tasks)+' 项':'—';
  const calls=j.reserved_calls==null?pair(j.source_calls,j.max_source_calls):'预留 '+pair(j.reserved_calls,j.max_source_calls);
  row('jobs',[j.provider,j.job_id,j.type,j.background_running?'后台执行中 · '+j.state:j.state,progress,j.page_size,
    pair(j.stored_rows,j.reported_count),calls,pair(j.elapsed_source_seconds,j.max_total_source_seconds),
    j.cost_warning?'小页成本高，请核对同条件重规划':'']);
 }
 by('unsupported').textContent=[rt?.jobs?.length?'仅显示已接入的本机任务':'暂无可用任务快照',
   rt?.jobs_truncated?'任务列表已截断，运行数仅覆盖可见样本':'',
   rt?.unknown?.length?'状态未知 · '+rt.unknown.join('、'):''].filter(Boolean).join(' · ');
}
async function load(){
 clearTimeout(timer);controller?.abort();const current=controller=new AbortController();
 const end=fixedEnd||Math.floor(Date.now()/1000)+1;
 const q=new URLSearchParams({...filters,grain:by('grain').value,start:end-Number(by('range').value),end,offset});
 try{
  const res=await fetch('/api/monitor?'+q,{signal:current.signal,cache:'no-store',headers:token?{Authorization:'Bearer '+token}:{}});
  by('access').hidden=res.status!==401;
  if(res.status===401)throw Error('请输入工作台访问令牌');
  const data=await res.json();if(!res.ok)throw Error(data.error||'当前无法刷新');
  if(current===controller)render(data);
 }catch(e){if(!current.signal.aborted){by('coverage').textContent='未更新 · '+e.message;by('coverage').className='warn'}}
 finally{if(current===controller&&!current.signal.aborted)schedule()}
}
function reset(){offset=0;fixedEnd=null;load()}
by('access').onsubmit=e=>{e.preventDefault();token=by('credential').value;by('credential').value='';reset()};
by('filters').onsubmit=e=>{e.preventDefault();filters=Object.fromEntries([...new FormData(e.target)].filter(([,v])=>v));reset()};
by('filters').onreset=()=>{filters={};reset()};
by('prev').onclick=()=>{offset=Math.max(0,offset-25);if(!offset)fixedEnd=null;load()};
by('next').onclick=()=>{offset+=25;fixedEnd??=Math.floor(Date.now()/1000)+1;load()};
by('pause').onclick=()=>{paused=!paused;by('pause').textContent=paused?'继续':'暂停';clearTimeout(timer);if(paused)controller?.abort();else load()};
by('now').onclick=reset;
by('interval').onchange=schedule;
by('range').onchange=()=>{
 if(Number(by('range').value)/widths[by('grain').value]>2046)by('grain').value=Object.keys(widths).find(k=>Number(by('range').value)/widths[k]<=2046);
 reset();
};
by('grain').onchange=()=>{if(Number(by('range').value)/widths[by('grain').value]>2046)by('range').value='900';reset()};
document.addEventListener('visibilitychange',()=>{clearTimeout(timer);if(document.hidden)controller?.abort();else if(!paused)load()});
load();
})();
