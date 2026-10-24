async(page)=>{
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto('http://127.0.0.1:18787/');await page.reload();
 await page.waitForFunction(()=>document.querySelector('#tool-count').textContent==='41');
 await page.locator('.nav-item[data-page="tools"]').click();
 await page.locator('#tool-selector').selectOption('get_region_members');
 await page.getByRole('button',{name:'选择业务区域',exact:true}).click();
 await page.locator('#parameter-dialog button[data-scope]').filter({hasText:'华北'}).first().click();
 if(!(await page.evaluate(()=>readArguments())).scope)throw Error('Missing scope selection');
 await page.getByRole('button',{name:'执行验证',exact:true}).click();
 await page.waitForFunction(()=>!document.querySelector('#run-tool').disabled);
 await page.locator('#tool-selector').selectOption('profile_data_table');
 await page.getByRole('button',{name:'从语义目录选择表',exact:true}).click();
 await page.locator('#table-search').fill('气象站');
 await page.getByRole('button',{name:'搜索数据表',exact:true}).click();
 await page.locator('#table-results .picker-item').filter({hasText:'SG_DATACENTER.SG_COM_WEATHERSTATION_B'}).first().getByRole('button').click();
 await page.getByRole('button',{name:'选择字段',exact:true}).click();
 await page.locator('input[data-field-name="NAME"]').check();
 await page.getByRole('button',{name:'使用所选字段',exact:true}).click();
 let args=await page.evaluate(()=>readArguments());if(args.columns[0]!=='NAME')throw Error('Field selection failed');
 await page.getByRole('button',{name:'从语义目录选择表',exact:true}).click();
 await page.locator('#table-search').fill('气象站');await page.getByRole('button',{name:'搜索数据表',exact:true}).click();
 await page.locator('#table-results .picker-item').filter({hasText:'SG_DATACENTER.SG_COM_WEATHERSTATION_B'}).first().getByRole('button').click();
 if((await page.evaluate(()=>readArguments(false))).columns)throw Error('Changing table retained stale fields');
 await page.locator('#tool-selector').selectOption('prepare_data_query');
 await page.getByRole('button',{name:'用表和字段构建查询',exact:true}).click();
 await page.locator('#table-search').fill('气象站');await page.getByRole('button',{name:'搜索数据表',exact:true}).click();
 await page.locator('#table-results .picker-item').filter({hasText:'SG_DATACENTER.SG_COM_WEATHERSTATION_B'}).first().getByRole('button').click();
 await page.locator('input[data-field-name="NAME"]').check();
 await page.getByRole('button',{name:'使用查询定义',exact:true}).click();
 args=await page.evaluate(()=>readArguments());if(!args.request?.columns.includes('t.NAME'))throw Error('Query builder failed');
 await page.getByRole('button',{name:'执行验证',exact:true}).click();await page.getByRole('button',{name:'使用此预检执行查询 →'}).waitFor();
 await page.getByRole('button',{name:'使用此预检执行查询 →'}).click();
 if(!(await page.evaluate(()=>readArguments())).expected_query_ref)throw Error('Missing preflight token');
 await page.screenshot({path:'output/playwright/workbench-assisted-builder.png',fullPage:true});
 await page.locator('#tool-selector').selectOption('list_power_resources');
 await page.getByRole('button',{name:'选择电源资源类型',exact:true}).click();
 await page.locator('#parameter-dialog button[data-resource]').filter({hasText:'储能'}).first().click();
 if(!(await page.evaluate(()=>readArguments())).resource_type)throw Error('Missing resource subtype');
 // Closing a picker does not require an arbitrary identifier and restores the original form.
 await page.locator('#tool-selector').selectOption('get_business_object');
 await page.getByRole('button',{name:'从业务目录选择对象',exact:true}).click();
 await page.getByRole('button',{name:'关闭参数选择',exact:true}).click();
 await page.waitForFunction(()=>!document.querySelector('#parameter-dialog').open);
 const layout=[];
 for(const width of [375,768,1440]){
  await page.setViewportSize({width,height:1000});
  await page.getByRole('button',{name:'从业务目录选择对象',exact:true}).click();
  await page.locator('#pick-kind').waitFor();
  layout.push({width,overflow:await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)});
  if(width===375)await page.screenshot({path:'output/playwright/workbench-assisted-mobile.png',fullPage:true});
  await page.getByRole('button',{name:'关闭参数选择',exact:true}).click();
 }
 if(errors.length||layout.some(x=>x.overflow))throw Error(JSON.stringify({errors,layout}));
 return {region:true,table:true,fields:true,staleFieldsCleared:true,queryBuilder:true,preflightToken:true,resources:true,cancel:true,layout,errors};
}
