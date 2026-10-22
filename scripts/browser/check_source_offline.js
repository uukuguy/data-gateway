// Run only while the configured research measurement service is unavailable.
async(page)=>{
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.unrouteAll({behavior:'wait'});await page.goto('http://127.0.0.1:8787');
 await page.waitForFunction(()=>document.querySelector('#source-status').textContent.includes('4 张源表'));
 if(!(await page.locator('#connection-status').textContent()).includes('不代表研发量测服务连通'))throw Error('MCP status implies source connectivity');
 await page.locator('#sample').click();await page.waitForFunction(()=>document.querySelector('#manual-tool').value==='query_source_statistics');
 const args=JSON.parse(await page.locator('#manual-arguments').inputValue());
 delete args.statistics;delete args.resolution;delete args.cache_mode;args.step_minutes=1;args.end_time='2021-01-05T00:01:00+08:00';
 await page.locator('#manual-tool').selectOption('query_source_series');await page.locator('#manual-arguments').fill(JSON.stringify(args,null,2));
 await page.locator('#manual-call').click();await page.waitForFunction(()=>!document.querySelector('#manual-call').disabled,null,{timeout:45000});
 const response=JSON.parse(await page.locator('#manual-response').textContent()).structuredContent;
 if(response.status!=='error'||response.provenance.source_access.status!=='failed')throw Error('Expected an actual source failure; run this check only offline');
 if(!(await page.locator('#manual-statistics').textContent()).includes('源服务访问失败'))throw Error('Missing source failure explanation');
 if(!(await page.locator('#manual-statistics').textContent()).includes('北京电网'))throw Error('Failure lost selected source identity');
 if(!(await page.locator('#manual-statistics').textContent()).includes('不能据此判断源中没有数据'))throw Error('Failure is confused with no records');
 if(!(await page.locator('#manual-status').textContent()).includes('MCP 调用完成，源请求失败'))throw Error('Manual completion implies data success');
 for(const width of [375,768,1440]){await page.setViewportSize({width,height:1000});if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth))throw Error('Overflow at '+width)}
 if(errors.length)throw Error(errors.join(';'));
 return {status:response.status,source_access:response.provenance.source_access,gaps:response.gaps,object:response.provenance.object_name,unit:response.provenance.unit,errors};
}
