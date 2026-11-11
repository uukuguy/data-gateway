"""SQL identifier and scalar encoding shared by query execution adapters."""
from datetime import date,datetime
from decimal import Decimal

def quote(name):
    if not isinstance(name,str) or not name or '\x00' in name:raise ValueError('Invalid identifier')
    return '"'+name.replace('"','""')+'"'

def scalar(value):
    if value is None or isinstance(value,(str,int,float,bool)):return value
    if isinstance(value,Decimal):return str(value)
    if isinstance(value,(datetime,date)):return value.isoformat(sep=' ') if isinstance(value,datetime) else value.isoformat()
    if isinstance(value,bytes):
        import base64
        return base64.b64encode(value).decode('ascii')
    return str(value)
