const {chromium}=require(process.env.PLAYWRIGHT_MODULE || '/Users/sujiangwen/.npm/_npx/31e32ef8478fbf80/node_modules/playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 try{
  const page=await browser.newPage();
  const fs=require('node:fs');
  const asset=name=>fs.readFileSync('src/data_gateway/assets/'+name,'utf8');
  const home=asset('workbench.html').replace('<!-- provider-data-script -->',()=>'<script>'+asset('workbench-provider-data.js')+'</script>');
  const changes=[], errors=[], confirmations=[];
  let online=true,fail=false;
  page.on('pageerror',error=>errors.push(error.message));
  await page.route('**/*',route=>{
   const url=new URL(route.request().url()), path=url.pathname;
   if(path==='/'||path==='/mcp-services')return route.fulfill({body:path==='/'?home:asset('mcp-services.html'),contentType:'text/html'});
   if(/^\/assets\/[a-z-]+\.js$/.test(path))return route.fulfill({path:'src/data_gateway'+path,contentType:'application/javascript'});
   if(path==='/api/mcp-services/manage'){
    assert.equal(route.request().postDataJSON().action,'list');
    return route.fulfill({json:{services:[{service_id:'source',name:'Source',enabled:true,counts:{tools:99}},{service_id:'unregistered',name:'Pending'}]}});
   }
   if(path==='/api/toolsets/manage'){
    const body=route.request().postDataJSON();
    if(body.action==='set_activation'){
     changes.push(body);
     if(fail)return route.fulfill({status:403,json:{error:'拒绝修改'}});
     online=body.enabled;
    }
    return route.fulfill({json:{toolsets:[{id:'set',title:'Demo',provider:'Provider',enabled:true,
      provider_enabled:online,published_tools:online?['one']:[],tools:['one'],metadata:{provider_id:'p',mcp_service_id:'source'}}]}});
   }
   if(path==='/api/config')return route.fulfill({json:{gateway:{}}});
   return route.fulfill({json:{tools:[{name:'discover_gateway'},{name:'describe_gateway_contract'}],cases:[],runs:[]}});
  });
  const base='http://127.0.0.1:18797';
  await page.goto(base+'/');
  const overview=page.locator('#service-overview');
  await page.waitForFunction(()=>document.querySelector('#service-overview strong')||document.querySelector('#global-message')?.textContent);
  assert.deepEqual(errors,[]);
  assert.equal(await overview.locator('strong').textContent({timeout:2500}).catch(()=>null),'Provider',await page.locator('#global-message').textContent());
  assert.match(await overview.innerText(),/1 个工具集.*1 个已发布工具/);
  assert.match(await overview.innerText(),/尚未接入/);
  assert.doesNotMatch(await overview.innerText(),/99|资源|提示词|网关地址/);
  await page.evaluate(()=>{Element.prototype.scrollIntoView=function(){window.lastSection=this.dataset.providerSection;};});
  await overview.getByRole('button',{name:'查看工具集'}).click();
  assert.equal(await page.evaluate(()=>window.lastSection),'p');
  for(const panel of [overview,page.locator('#mcp-publication')]){
   if(panel!==overview)await page.goto(base+'/mcp-services');
   const toggle=name=>panel.getByRole('button',{name,exact:true});
   const before=changes.length;
   page.once('dialog',d=>d.dismiss());
   await toggle('下线').click();
   assert.equal(changes.length,before);
   page.once('dialog',d=>{confirmations.push(d.message());return d.accept()});
   await toggle('下线').click();
   await toggle('上线').waitFor();
   assert.match(await panel.innerText(),/已下线/);
   await toggle('上线').click();
   await toggle('下线').waitFor();
   assert.match(await panel.innerText(),/已上线/);
   assert.deepEqual(changes.slice(before),[false,true].map(enabled=>({action:'set_activation',provider_id:'p',enabled})));
  }
  fail=true;
  page.once('dialog',d=>{confirmations.push(d.message());return d.accept()});
  await page.locator('#mcp-publication').getByRole('button',{name:'下线',exact:true}).click();
  assert.ok(confirmations.length>=2);
  for(const message of confirmations)assert.match(message,/已单独授权的原生 MCP 代理仍可访问/);
  await page.getByText(/拒绝修改/).waitFor();
  await page.getByRole('button',{name:'刷新上线状态'}).click();
  await page.locator('#mcp-publication').getByText('已上线',{exact:true}).waitFor();
  assert.deepEqual(errors,[]);
  console.log('data service overview and publication controls passed');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exit(1)});
