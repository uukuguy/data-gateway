const {chromium}=require(process.env.PLAYWRIGHT_MODULE || '/Users/sujiangwen/.npm/_npx/31e32ef8478fbf80/node_modules/playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 try {
 const page=await browser.newPage(); let calls=[], fail=true, removals=false, catalogFails=false;
 await page.route('**/*',async route=>{const url=new URL(route.request().url());
  if(url.pathname==='/'){return route.fulfill({path:'src/data_gateway/assets/mcp-services.html',contentType:'text/html'});}
  if(url.pathname==='/assets/mcp-services.js')return route.fulfill({path:'src/data_gateway/assets/mcp-services.js',contentType:'application/javascript'});
  if(url.pathname==='/api/mcp-services/manage')return route.fulfill({json:{services:[{service_id:'existing',name:'Existing',enabled:true}]}});
  if(url.pathname==='/api/toolsets/manage'){const body=route.request().postDataJSON();if(body.action!=='catalog')calls.push(body);
   if(body.action==='catalog' && catalogFails)return route.fulfill({status:500,json:{error:'failed'}});
   if(body.action==='catalog')return route.fulfill({json:{toolsets:[{provider:'Saved name',metadata:{mcp_service_id:'existing',provider_id:'saved'}}]}});
   if(body.action==='preview_mcp_provider'){
    if(fail){fail=false;return route.fulfill({status:400,json:{error:'连接失败'}});}
    return route.fulfill({json:{status:'preview',ticket:'ticket',generation:7,document:{registrations:[{tools:[{name:'demo__search',execution:{target:'search'}}]}]},preview:{added:['demo__search'],modified:[],removed:removals?['old']:[]},refresh:{pending:[],classification_message:'分类已读取'}}});
   }
   return route.fulfill({json:{toolsets:[]}});
  }
  return route.fulfill({status:404});
 });
 await page.goto('http://fixture.local/');
 await page.getByRole('button',{name:'注册为 provider / 更新预览'}).click();
 assert.equal(await page.locator('#provider-service').inputValue(),'existing');
 await page.waitForFunction(()=>document.querySelector('#provider-id').value==='saved');assert.equal(await page.locator('#provider-name').inputValue(),'Saved name');calls=[];
 await page.fill('#provider-id','demo');await page.fill('#provider-name','Demo');await page.fill('#provider-auth','secret-token');
 await page.locator('#provider-form button').click();await page.getByText('连接失败').waitFor();
 assert.equal(await page.locator('#provider-auth').inputValue(),'');
 await page.locator('#provider-form button').click();await page.getByText('search；网关调用标识：demo__search').waitFor();
 assert.equal(calls[1].service_id,'existing');assert.equal(calls[1].provider_id,'demo');
 assert.ok(!(await page.locator('body').innerText()).includes('secret-token'));
 await page.locator('#provider-apply').click();await page.getByText('已发布。新增工具集仍需在能力总览或工具集管理中开通后才能调用。').waitFor();
 assert.deepEqual(calls[2],{action:'apply_mcp_refresh',ticket:'ticket',generation:7,allow_removals:false});
 removals=true;await page.locator('#provider-form button').click();await page.getByText('search；网关调用标识：demo__search').waitFor();await page.locator('#provider-apply').click();await page.getByText('本次包含移除，请先确认允许移除工具。').waitFor();assert.equal(calls.length,4);
 await page.locator('#provider-removals').check();await page.locator('#provider-apply').click();await page.getByText('已发布。新增工具集仍需在能力总览或工具集管理中开通后才能调用。').waitFor();assert.equal(calls[4].allow_removals,true);
 await page.fill('#provider-service','');await page.fill('#provider-url','https://example.com/mcp');await page.fill('#provider-auth','another-secret');await page.locator('#provider-form button').click();await page.getByText('search；网关调用标识：demo__search').waitFor();assert.equal(calls[5].authorization,'another-secret');assert.equal(await page.locator('#provider-auth').inputValue(),'');assert.ok(!(await page.locator('body').innerText()).includes('another-secret'));
 catalogFails=true;await page.getByRole('button',{name:'注册为 provider / 更新预览'}).click();await page.getByText('无法查询已有 provider，已填入服务默认值，请核对身份后继续。').waitFor();assert.equal(await page.locator('#provider-id').inputValue(),'existing');assert.equal(await page.locator('#provider-name').inputValue(),'Existing');
 console.log('browser provider registration fixture passed');
 } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exit(1)});
