// Source discovery now uses the native MCP metadata catalog.
async(page)=>{
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.unrouteAll({behavior:'wait'});await page.goto('http://127.0.0.1:8787');
 await page.waitForFunction(()=>document.querySelector('#source-status').textContent.includes('4 张源表'));
 const status=await page.locator('#source-status').textContent();if(!status.includes('11486'))throw Error('Wrong metadata row total');
 await page.locator('#source-table').selectOption('sg_con_pwrgrid_b');await page.locator('#source-search').fill('北京电网');await page.locator('#source-search-button').click();await page.waitForFunction(()=>!document.querySelector('#source-search-button').disabled);
 if(!(await page.locator('#source-records').textContent()).includes('0101110000'))throw Error('Beijing object not visible via MCP');
 await page.locator('#source-filters').evaluate(el=>el.closest('details').open=true);await page.locator('#source-filters').fill('{invalid');await page.locator('#source-search-button').click();await page.waitForFunction(()=>document.querySelector('#source-error').textContent);if(await page.locator('#source-records .source-record').count())throw Error('Invalid metadata query retains stale records');
 await page.locator('#sample').click();await page.waitForFunction(()=>document.querySelector('#manual-tool').value==='query_source_statistics');
 const args=JSON.parse(await page.locator('#manual-arguments').inputValue());if(args.object_id!=='0101110000'||args.measurement_obj_id!=='0101'||args.measurement_id!=='11012001')throw Error('Source keys changed');
 await page.locator('#cache-mode').selectOption('bypass');await page.locator('#manual-call').click();await page.waitForFunction(()=>document.querySelector('#manual-status').textContent.includes('调用已完成'));
 const response=JSON.parse(await page.locator('#manual-response').textContent());const r=response.structuredContent.data[0].result;
 if(r.data.count!==75||r.provenance.object_name!=='北京电网'||r.provenance.indicator!=='电网发电有功'||r.provenance.unit!==null)throw Error('Source query or mapping incorrect');
 const layouts=[];for(const width of [375,768,1440]){await page.setViewportSize({width,height:1100});const overflow=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth);layouts.push({width,overflow});if(overflow)throw Error('Overflow at '+width)}
 await page.setViewportSize({width:1440,height:1100});await page.evaluate(()=>scrollTo(0,0));await page.screenshot({path:'output/playwright/source-catalog.png',fullPage:false});
 if(errors.length)throw Error(errors.join(';'));return {status,keys:args,result:r.data,object:r.provenance.object_name,indicator:r.provenance.indicator,unit:r.provenance.unit,layouts,errors};
}
