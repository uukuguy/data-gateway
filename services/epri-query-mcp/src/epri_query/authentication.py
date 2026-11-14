import hmac
from starlette.responses import JSONResponse

class Authentication:
    def __init__(self, app, token):
        if not token or len(token) < 24:
            raise ValueError('A bearer token of at least 24 characters is required')
        self.app, self.expected = app, ('Bearer '+token).encode()
    async def __call__(self, scope, receive, send):
        if scope['type']=='http' and scope['path']!='/health':
            values=[v for k,v in scope.get('headers',[]) if k.lower()==b'authorization']
            if len(values)!=1 or not hmac.compare_digest(values[0],self.expected):
                await JSONResponse({'error':'unauthorized'},status_code=401)(scope,receive,send)
                return
        await self.app(scope,receive,send)
