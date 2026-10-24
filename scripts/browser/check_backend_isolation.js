async(page)=>{
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.setViewportSize({width:1440,height:1000});
 await page.goto('http://192.168.8.3:18787/');await page.reload();
 await page.waitForFunction(()=>document.querySelector('#backend-mode').textContent==='SQLite 数据库后端');
 await page.locator('.nav-item[data-page="tools"]').click();
 const names=await page.locator('#tool-selector option').evaluateAll(options=>options.map(x=>x.value));
 const excluded=['discover_measurement_services','query_measurement_history','query_source_series','query_source_statistics','get_operation_series','get_operation_statistics','query_operation_records','get_network_snapshot','search_operation_documents','find_operation_data'];
 if(excluded.some(n=>names.includes(n)))throw Error('Inapplicable tools remain visible');
 if(names.length!==41)throw Error('Unexpected active database profile');
 await page.locator('#tool-selector').selectOption('query_object_series');
 await page.getByRole('button',{name:'选择对象和指标',exact:true}).waitFor();
 const rejected=await page.request.post('http://192.168.8.3:18787/api/mcp/call',{data:{tool:'discover_measurement_services',arguments:{}}});
 if(rejected.status()!==400||!(await rejected.text()).includes('当前后端未发布此工具'))throw Error('Workbench failed to reject stale backend tool');
 await page.evaluate(()=>window.scrollTo(0,0));
 await page.screenshot({path:'output/playwright/backend-isolation.png',fullPage:true});
 const layout=[];for(const width of [375,768,1440]){await page.setViewportSize({width,height:1000});layout.push({width,overflow:await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)});}
 if(errors.length||layout.some(x=>x.overflow))throw Error(JSON.stringify({errors,layout}));
 return {backend:'SQLite 数据库后端',publishedTools:names.length,excluded,staleRequestStatus:rejected.status(),layout,errors};
}
