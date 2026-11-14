"""Run bounded existing suites with source-network access forbidden."""
import argparse,ipaddress,json,os,socket,sys,time,unittest
from pathlib import Path
from unittest.mock import patch
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output',type=Path,default=Path('runtime/validation/offline-regression/summary.json'))
args=parser.parse_args()
root=Path(__file__).resolve().parents[1];sys.path[:0]=[str(root),str(root/'tests'),str(root/'src'),str(root/'providers/epri-service-bus/src'),str(root/'providers/grid-database/src')]
os.environ['DATA_GATEWAY_AGGREGATE_AUTOSTART']='0'
connect=socket.socket.connect;connect_ex=socket.socket.connect_ex;resolve=socket.getaddrinfo
blocked=[]
def local(host):
    if host=='localhost':return True
    try:return ipaddress.ip_address(host).is_loopback
    except ValueError:return False

def permitted(address):
    if isinstance(address,tuple) and not local(address[0]):
        blocked.append(str(address[0]));raise AssertionError('Source network forbidden in offline regression')
def guarded_connect(self,address):permitted(address);return connect(self,address)
def guarded_connect_ex(self,address):permitted(address);return connect_ex(self,address)
def guarded_resolve(host,*args,**kwargs):
    if host is not None and not local(host):
        blocked.append(str(host));raise AssertionError('Remote name lookup forbidden in offline regression')
    return resolve(host,*args,**kwargs)
patterns=['test_instance_*.py','test_bus_*.py','test_measurement*.py','test_provider_readiness.py','test_provider_catalog_visibility.py','test_provider_lifecycle.py']
suite=unittest.TestSuite();loader=unittest.TestLoader()
for pattern in patterns:suite.addTests(loader.discover(str(root/'tests'),pattern=pattern))
began=time.monotonic()
with patch.object(socket.socket,'connect',guarded_connect),patch.object(socket.socket,'connect_ex',guarded_connect_ex),patch.object(socket,'getaddrinfo',guarded_resolve):
    result=unittest.TextTestRunner(verbosity=1).run(suite)
summary={'status':'passed' if result.wasSuccessful() and not blocked else 'failed','tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'seconds':round(time.monotonic()-began,3),'remote_network_attempts':len(blocked),'fixtures':'existing protocol fixtures and explicit synthetic computation boundaries; not live source replay','patterns':patterns}
args.output.parent.mkdir(parents=True,exist_ok=True)
args.output.write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps(summary));sys.exit(0 if summary['status']=='passed' else 1)
