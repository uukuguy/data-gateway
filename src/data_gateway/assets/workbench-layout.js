(async()=>{
 const el=id=>document.getElementById(id);
 el('refresh').onclick=()=>location.reload();
 try{
  const response=await fetch('/api/config');if(!response.ok)throw Error('无法读取实例信息');
  const c=await response.json();
  const label=c.environment?.label||'环境未标明';
  el('deployment-environment').textContent=label;
  document.title='业务数据网关 · '+label;
  el('deployment-offline').hidden=!c.offline;
  el('deployment-version').textContent='工作台 '+(c.build?.display||'版本未知');
  el('connection-text').textContent='目标网关身份未知';
  const url=c.gateway?.url;
  el('endpoint-transport').textContent=c.gateway?.transport==='stdio'?'stdio':'HTTP MCP';
  el('mcp-endpoint').textContent=url||'本地 stdio';
  el('mcp-endpoint-note').textContent=url?'供网络应用连接的 HTTP MCP 地址':'';
  el('copy-mcp-address').disabled=!url;
  el('copy-mcp-address').onclick=()=>navigator.clipboard.writeText(url);
 }catch(e){el('connection-text').textContent=e.message;}
})();
