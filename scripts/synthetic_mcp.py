"""Offline-only MCP descriptions of generated models, business data and cases."""
import json
from pathlib import Path


def configure(gateway, root):
    root=Path(root)
    catalog=json.loads((root/'catalog.json').read_text())
    entries=catalog['entries']
    gateway.synthetic_context={
        'origin':'synthetic','profile':catalog['profile'],
        'catalog_resource':'gateway://synthetic-catalog',
        'business_resource':'gateway://synthetic-business',
        'case_resource_template':'gateway://synthetic-case/{case_id}',
        'case_page_template':'gateway://synthetic-case/{case_id}/{section}/{offset}',
        'note':'All content is fictional. Research and specialist families are separate; do not aggregate parents and children or mix scenarios.',
    }



def register(mcp, gateway, root):
    root=Path(root)
    catalog=json.loads((root/'catalog.json').read_text())
    # Whitelist canonical, already validated files; no caller-controlled paths.
    cases={p.stem:p for folder in ['cases','variants'] for p in (root/folder).glob('*.json')}
    def case(identifier):
        if identifier not in cases:raise ValueError('Unknown case; use the synthetic catalog')
        return json.loads(cases[identifier].read_text())

    @mcp.resource('gateway://synthetic-catalog',mime_type='application/json')
    def synthetic_catalog() -> str:
        return json.dumps({**catalog,'cases':sorted(cases),'access':gateway.synthetic_context},ensure_ascii=False)

    @mcp.resource('gateway://synthetic-business',mime_type='application/json')
    def synthetic_business() -> str:
        manifest=json.loads((root/'business-manifest.json').read_text())
        return json.dumps({k:v for k,v in manifest.items() if k!='oracle'},ensure_ascii=False)

    @mcp.resource('gateway://synthetic-case/{case_id}',mime_type='application/json')
    def synthetic_case(case_id: str) -> str:
        value=case(case_id)
        sections={k:len(v) for k,v in value.items() if isinstance(v,list)}
        return json.dumps({'case_id':case_id,'name':value.get('name'), 'description':value.get('description'),
                           'sections':sections,'page_size':200,
                           'pages':{key:f'gateway://synthetic-case/{case_id}/{key}/0' for key in sections},
                           'assembly':'Assemble all section pages into a ModelScenario with name and description; pass to build_network_model. Do not truncate.'},ensure_ascii=False)

    @mcp.resource('gateway://synthetic-case/{case_id}/{section}/{offset}',mime_type='application/json')
    def synthetic_case_page(case_id: str,section: str,offset: int) -> str:
        if section not in {'loads','generators','switches','equipment','transformers'} or offset<0:
            raise ValueError('Invalid case section or offset')
        rows=case(case_id).get(section,[])
        return json.dumps({'case_id':case_id,'section':section,'rows':rows[offset:offset+200],
                           'total':len(rows),'next_offset':offset+200 if offset+200<len(rows) else None},ensure_ascii=False)
