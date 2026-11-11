"""Data operations owned by this toolset."""



class Operations:
    def summarize_distribution_outages(self,start_time,end_time,device_id=None,feeder_id=None,source_id=None,max_records=500):
        return self._business_records('outages','query',start_time=start_time,end_time=end_time,device_id=device_id,
            feeder_id=feeder_id,source_id=source_id,max_records=max_records)


    def query_distribution_events(self, event_type, start_time, end_time, device_id=None, feeder_id=None, source_id=None, max_records=500, time_selection='start'):
        return self._business_records('observations', 'events', event_type=event_type, start_time=start_time,
            end_time=end_time, device_id=device_id, feeder_id=feeder_id, source_id=source_id, max_records=max_records, time_selection=time_selection)

