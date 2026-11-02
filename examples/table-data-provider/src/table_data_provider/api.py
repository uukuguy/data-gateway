"""Independent HTTP JSON data service; no MCP or gateway server is started."""
import argparse
import os
from pathlib import Path
import anyio
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from .operations import TableOperations
from .authentication import Authentication

PATHS={'catalog_list_tables':'/api/tables/list','catalog_describe_table':'/api/tables/describe','catalog_read_rows':'/api/tables/read'}


def create_app(config):
    operations=TableOperations.from_file(config);limiter=anyio.CapacityLimiter(4)
    def endpoint(name):
        async def call(request):
            try:
                arguments=await request.json()
                if not isinstance(arguments,dict):raise ValueError('Expected JSON arguments')
                response=await anyio.to_thread.run_sync(lambda:getattr(operations,name)(**arguments),limiter=limiter)
                return JSONResponse(response)
            except (ValueError,TypeError):return JSONResponse({'error':'invalid_arguments'},400)
        return call
    async def health(request):return JSONResponse({'status':'ok','service':'table-data-api'})
    return Starlette(routes=[Route('/health',health),*[Route(path,endpoint(name),methods=['POST']) for name,path in PATHS.items()]])


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--host',default='127.0.0.1');parser.add_argument('--port',type=int,default=18019)
    args=parser.parse_args();token=os.getenv('TABLE_PROVIDER_TOKEN')
    if args.host not in {'127.0.0.1','localhost','::1'} and not token:parser.error('Remote listening requires TABLE_PROVIDER_TOKEN')
    import uvicorn
    uvicorn.run(Authentication(create_app(args.config),token),host=args.host,port=args.port)

if __name__=='__main__':main()
