import asyncio
import unittest
from data_gateway.client import LocalMCPClient

class DiscoveryProfilesTests(unittest.TestCase):
    def discover(self,names,query='',kind=None):
        calls=[]
        class Client(LocalMCPClient):
            async def request(self,method,params=None):
                calls.append((method,params))
                if method=='tools/list':return {'tools':[{'name':n} for n in names]}
                return {'structuredContent':{'status':'ok','data':[]}}
        response=asyncio.run(Client(None).discover(query,kind))
        return calls,response
    def test_database_discovery_uses_business_entry_not_absent_dataset_tool(self):
        calls,_=self.discover(['discover_business_services','search_data_catalog'])
        self.assertEqual(calls[-1][1],{'name':'discover_business_services','arguments':{}})
        calls,_=self.discover(['discover_business_services','search_data_catalog'],'气象')
        self.assertEqual(calls[-1][1],{'name':'search_data_catalog','arguments':{'query':'气象'}})
    def test_native_bus_and_local_catalog_keep_their_entrypoints(self):
        calls,_=self.discover(['discover_measurement_services'])
        self.assertEqual(calls[-1][1]['name'],'discover_measurement_services')
        calls,_=self.discover(['find_operation_data'],'负荷','timeseries')
        self.assertEqual(calls[-1][1]['arguments'],{'query':'负荷','kind':'timeseries'})
