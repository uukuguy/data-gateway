"""Site-local authenticated SDK bridge; not a public data API."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import math
from pathlib import Path
from .source import JavaBridge, BridgeError, BRIDGE_FAILURE_REASONS

def bridge_failure(error):
    reason = error.reason if isinstance(error, BridgeError) and error.reason in BRIDGE_FAILURE_REASONS else 'bridge_execution_failed'
    return {'success': False, 'error': reason}


def request_timeout_seconds(headers,query_class=None):
    from .record_execution import DEFAULTS
    if query_class is not None and query_class not in DEFAULTS:
        raise ValueError('Invalid query class')
    raw = headers.get('X-National-Timeout-Seconds')
    if raw is None:
        return 25
    requested = float(raw)
    if not math.isfinite(requested) or not 0 < requested <= 120:
        raise ValueError('Invalid bridge deadline')
    return requested * 0.98  # Leave transport time for the classified result.

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--bind',default='172.17.0.1');parser.add_argument('--port',type=int,default=19021)
    parser.add_argument('--token-file',required=True);parser.add_argument('--java',required=True);parser.add_argument('--classpath',required=True);parser.add_argument('--cwd',required=True)
    args=parser.parse_args();token=Path(args.token_file).read_text().strip()
    if len(token)<32:raise ValueError('Bridge token must contain at least 32 characters')
    bridges=[JavaBridge([args.java,'-cp',args.classpath,'NationalBusReadBridge'],cwd=args.cwd) for _ in range(2)]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def send(self,status,data):
            raw=json.dumps(data,ensure_ascii=True).encode();self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def do_GET(self):
            if self.path=='/health':self.send(200,{'status':'ready','source_checked':False})
            else:self.send(404,{'error':'not_found'})
        def do_POST(self):
            if self.path!='/call':return self.send(404,{'error':'not_found'})
            if not hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+token):return self.send(401,{'error':'unauthorized'})
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=65536:return self.send(413,{'error':'request_budget'})
                request=json.loads(self.rfile.read(length));query_class=request.get('query_class')
                budget=request_timeout_seconds(self.headers,query_class)
                bridge=bridges[1 if query_class in {'aggregate','historical_aggregate','history_detail'} else 0]
                result=bridge.call(request,budget)
                self.send(200,result)
            except Exception as error:self.send(502,bridge_failure(error))
    server=ThreadingHTTPServer((args.bind,args.port),Handler)
    try:server.serve_forever()
    finally:
        for bridge in bridges:bridge.close()
        server.server_close()
if __name__=='__main__':main()
