async (page) => {
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.setViewportSize({width:1440,height:1050});
 await page.goto('http://127.0.0.1:18787');
 await page.waitForFunction(()=>document.querySelector('#tool-count').textContent==='41');
 await page.screenshot({path:'output/playwright/workbench-v2-overview.png',fullPage:true});
 await page.getByRole('button',{name:'打开语义目录 →'}).click();
 await page.locator('#catalog-query').fill('气象站');
 await page.getByRole('button',{name:'搜索目录',exact:true}).click();
 await page.getByText('SG_DATACENTER.SG_COM_WEATHERSTATION_B',{exact:true}).first().click();
 await page.waitForFunction(()=>document.querySelector('#table-detail').textContent.includes('NEAR_STATION'));
 await page.screenshot({path:'output/playwright/workbench-v2-catalog.png',fullPage:true});
 await page.getByRole('button',{name:'构造查询',exact:true}).click();
 await page.getByRole('button',{name:'执行验证',exact:true}).click();
 await page.getByRole('button',{name:'使用此预检执行查询 →'}).waitFor();
 await page.getByRole('button',{name:'使用此预检执行查询 →'}).click();
 await page.getByRole('button',{name:'执行验证',exact:true}).click();
 await page.waitForFunction(()=>document.querySelector('#result-status').textContent.includes('部分可用'));
 if(!await page.locator('#result-body').innerText().then(x=>x.includes('结果达到返回上限')))throw Error('Missing truncation warning');
 await page.locator('#case-name').fill('气象站目录 · 有界查询');
 await page.getByRole('button',{name:'保存案例',exact:true}).click();
 await page.waitForFunction(()=>document.querySelector('#case-message').textContent.includes('案例已保存'));
 await page.screenshot({path:'output/playwright/workbench-v2-result.png',fullPage:true});
 await page.getByRole('button',{name:'完整 JSON',exact:true}).click();
 await page.locator('#raw-arguments').fill('{');
 await page.getByRole('button',{name:'执行验证',exact:true}).click();
 if(!(await page.locator('#argument-error').textContent()))throw Error('Missing JSON validation');
 await page.locator('.nav-item[data-page="history"]').click();
 await page.locator('#cases-list button').first().click();
 await page.getByRole('button',{name:'执行验证',exact:true}).click();
 await page.waitForFunction(()=>document.querySelector('#result-status').textContent.includes('部分可用'));
 const evidence=await page.locator('#result-body a').first().getAttribute('href');
 if((await page.request.get('http://127.0.0.1:18787'+evidence)).status()!==200)throw Error('Evidence unavailable');
 await page.locator('.nav-item[data-page="history"]').click();
 await page.locator('#history-list button').first().click();
 await page.waitForFunction(()=>document.querySelector('#result-status').textContent.includes('部分可用'));
 const layouts=[];
 for(const width of [375,768,1440]) {
  await page.setViewportSize({width,height:1000});
  for(const name of ['overview','catalog','tools','history']) {
   await page.locator('.nav-item[data-page="'+name+'"]').click();
   layouts.push({width,page:name,overflow:await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)});
  }
 }
 if(layouts.some(x=>x.overflow))throw Error('Page horizontal overflow: '+JSON.stringify(layouts));
 await page.setViewportSize({width:375,height:900});await page.locator('.nav-item[data-page="overview"]').click();
 await page.screenshot({path:'output/playwright/workbench-v2-mobile.png',fullPage:true});
 if(errors.length)throw Error(errors.join(';'));
 return {tools:41,steps:['semantic catalog','declared relation','preflight','query','partial result','save case','invalid JSON','replay','history','evidence download'],layouts,errors};
}
