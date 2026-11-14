async (page) => {
 const errors=[]; page.on('pageerror', e=>errors.push(e.message));
 await page.goto('http://127.0.0.1:8787');
 await page.waitForFunction(()=>!document.querySelector('#discover').disabled);
 if(await page.locator('#sample').count()) throw Error('Retired sample remains');
 if(!(await page.locator('#source-choice').textContent()).includes('仅供浏览')) throw Error('Missing CSV guidance');
 if(await page.locator('#source-records button').count()) throw Error('CSV rows must not prepare bus requests');
 if(errors.length) throw Error(errors.join(';'));
 return 'Discovery and CSV browsing boundaries checked';
}
