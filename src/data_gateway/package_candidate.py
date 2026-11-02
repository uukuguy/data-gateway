"""Isolated MCP candidate for reviewed Python business packages, not a sandbox."""
import argparse
from datetime import timedelta
import importlib.util
import inspect
from pathlib import Path
from uuid import uuid4
import anyio
from mcp import types
from mcp.server.lowlevel import Server
from .business_packages import load_package
from .contracts import Result, gap, result
from .execution_budget import run_with_budget
from .measurement import SourceError


def create_candidate(directory):
    return create_candidates([directory])


def create_candidates(directories):
    # Validate every catalog before executing any package code.
    packages=[];names=set()
    for directory in directories:
        package=load_package(directory,reserved_names=names)
        names.update(t['name'] for t in package['tools'])
        packages.append((Path(directory).resolve(),package))
    if not packages:raise ValueError('No enabled business packages')
    server=Server('business-package-candidate',version='1.0.0')
    tools={};handlers={}
    for root,package in packages:
        for tool in package['tools']:
            name=tool['name'];tools[name]=tool
            filename,function=tool['handler'].split(':')
            spec=importlib.util.spec_from_file_location('gateway_package_'+uuid4().hex,root/filename)
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            handler=getattr(module,function,None)
            if not callable(handler):raise ValueError('Declared handler is not callable')
            handlers[name]=handler
    limiter=anyio.CapacityLimiter(4)

    @server.list_tools()
    async def listing():
        return [types.Tool(name=t['name'],title=t['title'],description=t['description'],
            inputSchema=t['input_schema'],outputSchema=t['output_schema'],
            annotations=types.ToolAnnotations(readOnlyHint=t['read_only'])) for t in tools.values()]

    @server.call_tool()
    async def call(name,arguments):
        handler=handlers[name]
        def invoke():
            if inspect.iscoroutinefunction(handler):return anyio.from_thread.run(lambda:handler(**arguments))
            return handler(**arguments)
        try:
            response=Result.model_validate(await run_with_budget(invoke,30,limiter)).model_dump(mode='json')
        except SourceError as exc:
            response=result('error',gaps=[gap(exc.reason,str(exc))])
        except Exception:
            response=result('error',gaps=[gap('package_execution_error','Candidate package execution failed')])
        return types.CallToolResult(content=[types.TextContent(type='text',text='业务包候选结果')],structuredContent=response,isError=response['status']=='error')
    return server


def main():
    parser=argparse.ArgumentParser(description='Serve an isolated reviewed business package over MCP stdio')
    parser.add_argument('directory',type=Path,nargs='?')
    parser.add_argument('--store',type=Path,help='Load the enabled package snapshot from an isolated instance store')
    args=parser.parse_args()
    if bool(args.directory)==bool(args.store):parser.error('Choose one package directory or --store')
    if args.store:
        from .package_store import PackageStore
        server=create_candidates(PackageStore(args.store).selected_directories())
    else:
        server=create_candidate(args.directory)
    async def run():
        from mcp.server.stdio import stdio_server
        async with stdio_server() as (reader,writer):
            await server.run(reader,writer,server.create_initialization_options())
    anyio.run(run)


if __name__=='__main__':main()
