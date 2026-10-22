async(page)=>{
 await page.goto('http://127.0.0.1:8787');await page.locator('#sample').click();await page.waitForFunction(()=>document.querySelector('#manual-tool').value==='get_operation_statistics');
 await page.locator('#manual-call').click();await page.waitForFunction(()=>document.querySelector('#manual-status').textContent.includes('调用已完成'));
 await page.locator('#manual-arguments').fill('{invalid');await page.locator('#manual-call').click();await page.waitForFunction(()=>document.querySelector('#manual-error').textContent);
 if(await page.locator('#manual-response').textContent())throw Error('Invalid new request retains previous response');
 if(await page.locator('#manual-links a').count())throw Error('Invalid new request retains previous download');
 return 'Invalid manual input clears old results';
}
