async(page)=>{
 await page.goto('http://127.0.0.1:8787');
 await page.waitForFunction(()=>document.querySelector('#catalog-count')?.textContent.includes('项'),{timeout:5000});
 if(await page.locator('#discovery-query').inputValue())throw Error('Browsing requires an opaque keyword');
 const all=await page.locator('#catalog-count').textContent();
 if(!all.includes('32'))throw Error('Expected all 32 registered entries');
 await page.locator('#catalog-state').selectOption('configured');
 if(await page.locator('#catalog-results button').count()!==1)throw Error('Expected exactly one configured entry');
 await page.locator('#catalog-results button').first().click();
 if(await page.locator('#dataset').inputValue()!=='epri.sample')throw Error('Cannot choose source without a keyword');
 await page.locator('#catalog-state').selectOption('all');
 await page.locator('#discovery-query').fill('用电量');
 if(!(await page.locator('#catalog-results').textContent()).includes('用电量'))throw Error('Chinese search failed');
 if(!(await page.locator('#catalog-results').textContent()).includes('待接入'))throw Error('Placeholder not labeled');
 await page.locator('#discovery-query').fill('不存在的对象123');
 if(!(await page.locator('#catalog-results').textContent()).includes('没有匹配'))throw Error('No empty-state guidance');
 await page.locator('#clear-catalog').click();
 if(await page.locator('#discovery-query').inputValue())throw Error('Clear failed');
 for(const width of [375,768,1440]){await page.setViewportSize({width,height:1000});if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth))throw Error('Overflow at '+width)}
 return {all,configured:1,search:'用电量',emptyState:true,widths:[375,768,1440]};
}
