async (page) => {
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto('http://127.0.0.1:8787');
 await page.locator('#sample').click();
 await page.waitForFunction(()=>document.querySelector('#manual-tool').value==='get_operation_statistics');
 await page.locator('#manual-call').click();
 await page.waitForFunction(()=>document.querySelector('#manual-status').textContent.includes('调用已完成'));
 const summary=await page.locator('#manual-summary').innerText();if(!summary.includes('partial'))throw Error('Expected unconfirmed source partial');
 const result=JSON.parse(await page.locator('#manual-response').textContent());
 if(result.structuredContent.data[0].result.data.summary.count!==75)throw Error('Expected 75 source points');
 await page.locator('#review-notes').fill('浏览器自动操作测试：真实样本75点，业务语义待数据侧核准；非用户正式验收。');
 await page.locator('#save-review').click();await page.waitForFunction(()=>document.querySelector('#review-message').textContent.includes('已保存'));
 const links=await page.locator('#review-links a').evaluateAll(as=>as.map(a=>({href:a.getAttribute('href'),text:a.textContent})));
 const download=await page.request.get('http://127.0.0.1:8787'+links.find(a=>a.href.endsWith('evidence.zip')).href);if(download.status()!==200)throw Error('Evidence download failed');
 const layouts=[];
 for(const width of [375,768,1440]){await page.setViewportSize({width,height:1000});layouts.push({width,overflow:await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)});}
 if(layouts.some(x=>x.overflow))throw Error('Horizontal overflow');
 await page.setViewportSize({width:1440,height:1050});await page.screenshot({path:'output/playwright/workbench-manual.png',fullPage:false});
 if(errors.length)throw Error(errors.join(';'));
 return {summary,layouts,links,errors};
}
