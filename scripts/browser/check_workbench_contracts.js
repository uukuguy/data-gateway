async (page) => {
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 const base=page.url().split('/').slice(0,3).join('/');
 await page.goto(base);
 await page.waitForFunction(()=>document.querySelector('#tool-count').textContent==='54');
 await page.getByRole('button',{name:'使用指引',exact:true}).click();
 await page.waitForFunction(()=>document.querySelector('#guide-links'));
 await page.locator('#guide-links [data-contract-ref="identity"]').click();
 await page.waitForFunction(()=>document.querySelector('#guide-detail').textContent.includes('source_instance'));
 await page.locator('#guide-load-args').click();
 if(await page.locator('#tool-selector').inputValue()!=='describe_gateway_contract')throw Error('guide did not load tool');
 await page.locator('#tool-contract summary').click();
 await page.locator('#tool-contract-load').click();
 await page.waitForFunction(()=>document.querySelector('#tool-contract-body').textContent.includes('输出边界'));
 // Submit a genuinely bad identity and verify recovery is visible.
 await page.locator('#tool-selector').selectOption('get_business_object');
 await page.locator('#json-mode').click();
 await page.locator('#raw-arguments').fill(JSON.stringify({object_ref:{source_instance:'different-source',object_type:'grid',object_id:'1'}}));
 await page.locator('#run-tool').click();
 await page.waitForFunction(()=>document.querySelector('#result-guidance')?.textContent.includes('修正参数后重试'));
 if(!(await page.locator('#result-body').textContent()).includes('invalid_arguments'))throw Error('error code missing');
 if(!(await page.locator('#result-guidance').textContent()).includes('请求追踪号'))throw Error('trace missing');
 let calls=0;const listener=r=>{if(r.url().endsWith('/api/mcp/call'))calls++};page.on('request',listener);
 await page.locator('#result-guidance button').first().click();
 if(await page.locator('#tool-selector').inputValue()!=='describe_gateway_contract')throw Error('repair did not load');
 if(calls!==0)throw Error('suggestion executed automatically');
 await page.locator('#run-tool').click();
 await page.waitForFunction(()=>document.querySelector('#result-status').textContent.includes('成功'));
 page.off('request',listener);
 const layouts=[];
 for(const width of [375,768,1440]){
  await page.setViewportSize({width,height:1000});
  for(const section of ['tools','guide']){
   await page.locator('.nav-item[data-page="'+section+'"]').click();
   if(section==='guide')await page.waitForFunction(()=>document.querySelector('#guide-links'));
   const overflow=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1);
   if(overflow)throw Error('horizontal overflow '+width+' '+section);
   layouts.push({width,section,overflow});
  }
 }
 await page.screenshot({path:'docs/validation/workbench-contracts-2026-10-27/guide.png',fullPage:true});
 // Simulate an incorrectly deployed gateway; it must fail explicitly, not fall back.
 await page.route('**/api/mcp/discover',async route=>{
  const r=await route.fetch(),d=await r.json();d.tools=d.tools.filter(t=>t.name!=='discover_gateway');
  await route.fulfill({response:r,json:d});
 });
 await page.locator('#refresh').click();
 await page.waitForFunction(()=>document.querySelector('#global-message').textContent.includes('部署版本不匹配'));
 if(!(await page.locator('#run-tool').isDisabled()))throw Error('incompatible server remains executable');
 await page.unroute('**/api/mcp/discover');
 await page.locator('#refresh').click();
 await page.waitForFunction(()=>document.querySelector('#tool-count').textContent==='54');
 if(errors.length)throw Error(errors.join('\n'));
 return {passed:true,base,checks:['live guide/concepts','live tool contract','structured error recovery','suggestion loads without execution','schema lookup executes','required current gateway','responsive layouts'],layouts,errors};
}
