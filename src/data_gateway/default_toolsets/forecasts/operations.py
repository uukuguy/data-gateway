"""Data operations owned by this toolset."""



class Operations:
    def query_transfer_plans(self, route_ref, trading_date, plan_type='day_ahead', source_id=None, data_type=None, case_id=None, max_records=20):
        return self._business_records('plans', 'query', route_ref=route_ref, trading_date=trading_date,
            plan_type=plan_type, source_id=source_id, data_type=data_type, case_id=case_id, max_records=max_records)

