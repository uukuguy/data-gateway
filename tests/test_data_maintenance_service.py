import asyncio
import threading
from types import SimpleNamespace
import unittest

from data_gateway.data_maintenance import DataMaintenanceService


class DataMaintenanceTests(unittest.IsolatedAsyncioTestCase):
    async def test_provider_work_serializes_only_the_same_provider(self):
        entered=threading.Event();release=threading.Event();calls=[]
        def slow(operation,arguments,**kwargs):
            calls.append(operation);entered.set()
            if not release.wait(3):raise TimeoutError()
            return {'operation':operation}
        gateway=SimpleNamespace(_resources={'slow':SimpleNamespace(manage_data=slow),
            'fast':SimpleNamespace(manage_data=lambda *args,**kwargs:{'ok':True})})
        service=DataMaintenanceService(gateway,lambda provider:True)
        first=asyncio.create_task(service.provider_data({'provider_id':'slow','operation':'first'}))
        await asyncio.wait_for(asyncio.to_thread(entered.wait),1)
        second=asyncio.create_task(service.provider_data({'provider_id':'slow','operation':'second'}))
        try:
            fast=await asyncio.wait_for(service.provider_data({'provider_id':'fast','operation':'status'}),.5)
            self.assertTrue(fast['ok'])
            self.assertEqual(calls,['first'])
        finally:
            release.set();await first;await second
        self.assertEqual(calls,['first','second'])

    async def test_aggregate_start_does_not_block_event_loop(self):
        entered=threading.Event();release=threading.Event()
        def start(**kwargs):
            entered.set()
            if not release.wait(3):raise TimeoutError()
            return kwargs
        manager=SimpleNamespace(start=start)
        service=DataMaintenanceService(SimpleNamespace(),lambda provider:True,aggregate_factory=lambda gateway:manager)
        work=asyncio.create_task(service.aggregate({'action':'aggregate_rebuild','table_ref':'t'}))
        try:
            self.assertTrue(await asyncio.wait_for(asyncio.to_thread(entered.wait),.5))
            self.assertFalse(work.done())
        finally:
            release.set();result=await work
        self.assertEqual(result,({'force':True,'table_ref':'t'},202))

    async def test_invalid_provider_payload_is_rejected_before_dispatch(self):
        service=DataMaintenanceService(SimpleNamespace(_resources={}),lambda provider:True)
        for payload in ({'provider_id':[]},{'provider_id':'x','unknown':1},{'provider_id':'x'}):
            with self.assertRaises(ValueError):await service.provider_data(payload)

    async def test_cancelling_waiter_keeps_provider_lock_until_worker_finishes(self):
        entered=threading.Event();release=threading.Event();calls=[]
        def maintain(operation,arguments,**kwargs):
            calls.append(operation);entered.set()
            if operation=='first' and not release.wait(3):raise TimeoutError()
            return {}
        service=DataMaintenanceService(SimpleNamespace(_resources={'p':SimpleNamespace(manage_data=maintain)}),lambda provider:True)
        first=asyncio.create_task(service.provider_data({'provider_id':'p','operation':'first'}))
        await asyncio.wait_for(asyncio.to_thread(entered.wait),1)
        first.cancel()
        second=asyncio.create_task(service.provider_data({'provider_id':'p','operation':'second'}))
        try:
            await asyncio.sleep(.03)
            self.assertEqual(calls,['first'])
        finally:
            release.set()
            with self.assertRaises(asyncio.CancelledError):await first
            await second
        self.assertEqual(calls,['first','second'])
