// Component fixtures only: no measurement query and no business-data acceptance claim.
async(page)=>{
 await page.goto('http://127.0.0.1:8787');
 const checks=await page.evaluate(()=>{
  const base={status:'partial',data:{count:1},gaps:[],provenance:{object_name:'界面测试对象',indicator:'界面测试指标',origin:'recorded_sample',unit:null},calculation:{valid_points:1}};
  const render=(value)=>{showManual({isError:false,structuredContent:value},{id:'a'.repeat(32),elapsed_seconds:0});return document.querySelector('#manual-statistics').textContent};
  let text=render({...base,provenance:{...base.provenance,source_access:{status:'not_attempted'},served_from_cache:true,source_queried_at:'2026-10-21T10:00:00+08:00'},calculation:{...base.calculation,cache:{hit:true,status:'hit'}}});
  if(!text.includes('未访问源服务')||!text.includes('不证明研发服务当前连通')||!text.includes('2026-10-21'))throw Error('Cache-only status hides freshness');
  text=render({...base,provenance:{...base.provenance,source_access:{status:'succeeded'},served_from_cache:true},calculation:{...base.calculation,cache:{hit:false,status:'partial_hit'}}});
  if(!text.includes('成功访问源服务补取')||!text.includes('不代表全部样本重新获取'))throw Error('Mixed cache status misrepresents freshness');
  text=render({...base,status:'unavailable',data:null,gaps:[{reason:'no_records',message:'No valid samples'}],provenance:{...base.provenance,source_access:{status:'succeeded'}}});
  if(!text.includes('源服务请求成功')||!text.includes('no_records'))throw Error('Empty source response is confused with failure');
  text=render({...base,status:'unavailable',data:null,provenance:{...base.provenance,source_access:{status:'not_attempted'}}});
  if(!text.includes('本次未访问源服务'))throw Error('Rejected request implies source access');
  return {cacheOnly:true,mixedCache:true,emptySource:true,notAttempted:true,fixtureOnly:true};
 });return checks;
}
