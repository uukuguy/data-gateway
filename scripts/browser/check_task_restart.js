async (page) => {
  await page.goto('http://127.0.0.1:8787');
  let starts=0;
  let release;
  await page.route('**/api/runs', async route => {
    if(route.request().method()!=='POST') return route.continue();
    starts++;
    if(starts===2) await new Promise(resolve=>{release=resolve});
    await route.fulfill({json:{id:'run'+starts}});
  });
  await page.route('**/api/runs/run*', route => route.fulfill({json:{status:'complete',turns:9,tool_calls:15,data_queries:3,elapsed_seconds:99,artifact:'report.html',progress:{phase:'complete',message:'旧任务完成',events:[{at:new Date().toISOString(),phase:'querying',message:'上一轮运行记录'}]}}}));
  await page.locator('#question').fill('first');
  await page.locator('#run').click();
  await page.locator('#artifact a').waitFor();
  await page.locator('details').filter({has:page.locator('#json')}).locator('summary').click();
  await page.locator('#json').fill('{invalid');
  await page.locator('#run').click();
  await page.waitForFunction(()=>document.querySelector('#error').textContent.length>0);
  if(await page.locator('#activity-log li').count()) throw Error('Previous activity remains after a new attempt with invalid requirements');
  if(await page.locator('#artifact a').count()) throw Error('Previous artifact remains');
  await page.locator('#json').fill('{}');
  await page.locator('#run').click();
  await page.waitForFunction(()=>document.querySelector('#progress-title').textContent==='任务已提交');
  if(await page.locator('#activity-log li').count()) throw Error('Queued run retains previous activity');
  if(!(await page.locator('#counts').innerText()).includes('模型轮次 0')) throw Error('Counters not reset');
  release();
  return 'Restart clears previous progress, including validation failure and queued state';
}
