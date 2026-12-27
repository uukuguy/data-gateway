#!/usr/bin/env python3
"""Refresh existing bus schemas and usage; preserve ownership, switches and groups."""
import argparse
import json
from pathlib import Path
from epri_service_bus import implementation as impl
from epri_service_bus.tool_guidance import usage_for, capability_for

ROOT = Path(__file__).resolve().parents[1] / 'src/data_gateway/assets/toolsets/defaults'


def refresh(document):
    for item in document['tools']:
        name=item['name'];function=getattr(impl,name);tool=impl.make_tool(function,name)
        item.update(description=function.__doc__, input_schema=tool.parameters,
                    output_schema=tool.fn_metadata.output_schema,
                    annotations=impl.annotations_for(name).model_dump(exclude_none=True,by_alias=True))
        item.setdefault('contract',{})['usage']=usage_for(document['id'],name)
        # Names and links are declared by each registration. Refreshing the
        # provider schema must not erase these catalog-only selection hints.
        previous = item['contract'].get('capability_summary') or {}
        summary = capability_for(document['id'], name)
        for key in ('search_aliases', 'companion_tools'):
            if key in previous:
                summary.setdefault(key, previous[key])
        item['contract']['capability_summary'] = summary
    return document


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args();changed=[]
    for path in sorted(ROOT.glob('epri_*.json')):
        before=path.read_text();document=refresh(json.loads(before))
        after=json.dumps(document,ensure_ascii=False,indent=2)+'\n'
        if before!=after:
            changed.append(path.name)
            if not args.check:path.write_text(after)
    if args.check and changed:
        raise SystemExit('Stale bus contracts: '+', '.join(changed))
    print(('Checked' if args.check else 'Updated')+' bus contracts: '+str(len(changed)))

if __name__=='__main__':main()
