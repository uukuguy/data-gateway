import subprocess,unittest
from pathlib import Path
class PickerContractTests(unittest.TestCase):
 def test_object_and_relation_pickers_use_object_catalog(self):
  asset=Path(__file__).resolve().parents[1]/'src/data_gateway/assets/workbench-parameters.js'
  js="""
const fs=require('fs'),vm=require('vm');vm.runInThisContext(fs.readFileSync(process.argv[1],'utf8'));
(async()=>{for(const method of ['pickObject','pickRelation']){
let called;const fake={show(){},fetch:async(name)=>{called=name;return {object_types:[]}},error(){},read(){return {}}};
await ParameterAssistant.prototype[method].call(fake,'source_type',null,()=>{});
if(called!=='discover_object_catalog')throw Error(method+' used '+called);
}})().catch(e=>{console.error(e);process.exit(1)});
"""
  r=subprocess.run(['node','-e',js,str(asset)],capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stderr)
