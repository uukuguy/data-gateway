"""Synchronize provider-owned descriptions and Python schemas; no business data."""
import json
from pathlib import Path
from epri_national_dispatch_bus import implementation
from epri_national_dispatch_bus.guidance import SELF_DESCRIPTION
from data_gateway.registration_contract import validate_contract
root=Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/contracts'
for path in root.glob('*.json'):
    doc=json.loads(path.read_text());doc['version']='1.2';doc['metadata']['self_description']=SELF_DESCRIPTION
    for entry in doc['tools']:
        name=entry['name'];tool=implementation.make_tool(getattr(implementation,name),name)
        entry['description']=tool.description;entry['input_schema']=tool.parameters;entry['output_schema']=tool.output_schema
        entry['annotations']=tool.annotations.model_dump(exclude_none=True)
        entry['contract']['usage']['purpose']=tool.description
    validate_contract(doc);path.write_text(json.dumps(doc,ensure_ascii=False,indent=2)+'\n')
print('Validated national contracts and provider-owned descriptions.')
