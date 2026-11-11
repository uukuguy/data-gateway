"""Data operations owned by this toolset."""



class Operations:
    def find_weather_stations(self, scope=None, name=None, station_ref=None, limit=20, offset=0, expected_query_ref=None):
        return self._business_records('weather','find',scope=scope,name=name,station_ref=station_ref,
            limit=limit,offset=offset,expected_query_ref=expected_query_ref)


    def align_grid_weather_with_metric(self,metric_ref,start_time,end_time,measurement_source_id,weather_source_id):
        return self._business_records('weather','align',gateway=self,metric_ref=metric_ref,start_time=start_time,
            end_time=end_time,measurement_source_id=measurement_source_id,weather_source_id=weather_source_id)


    def query_grid_weather(self, object_ref, start_time, end_time, source_id=None, max_records=500):
        return self._business_records('observations', 'weather', object_ref=object_ref, start_time=start_time,
            end_time=end_time, source_id=source_id, max_records=max_records)

    def summarize_grid_weather_days(self, object_refs, start_time, end_time, source_id=None):
        return self._business_records('observations', 'summarize_days', object_refs=object_refs, start_time=start_time,
            end_time=end_time, source_id=source_id)

