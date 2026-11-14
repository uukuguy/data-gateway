"""Optional delivery navigation; never invent source parameters or retry failures."""


def delivery_actions(operation, arguments, data):
    result = []
    def add(tool, values, purpose, condition=None):
        item = {'tool': tool, 'arguments': values, 'purpose': purpose}
        if condition:item['applicable_when'] = condition
        result.append(item)
    if operation in {'fetch_national_measurements', 'get_national_measurement_query'} and data.get('state') == 'succeeded':
        add('prepare_national_export', {'source_job_id': data['job_id']},
            '导出已保存原始采样及缺口报告，不重取源、不改时间或小时口径', '用户需要CSV文件交付时；空结果仍保留缺口')
    if operation in {'advance_national_query', 'get_national_query'} and data.get('state') == 'succeeded':
        add('prepare_national_export', {'source_job_id': data['job_id'], 'source_kind': 'records'},
            '导出已保存原列、源编码及缺口报告，不重取源', '用户需要结构化查询CSV交付时')
    job = data.get('job_ref')
    if job and operation.endswith(('_export', '_delivery')):
        kind = 'delivery' if operation.endswith('_delivery') else 'export'
        if data.get('background_running') or data.get('state') == 'running':
            add('get_national_' + kind, {'job_id': job}, '读取已有任务状态，不重复启动')
        elif data.get('state') == 'queued':
            add('advance_national_' + kind, {'job_id': job, **({'background': True} if kind == 'delivery' else {})},
                '在原预算内继续当前任务，不改变来源和范围')
        if kind == 'delivery':
            offset = data.get('next_delivery_offset')
            if offset is not None:
                add('get_national_delivery', {'job_id': job, 'delivery_offset': offset,
                    'delivery_limit': arguments.get('delivery_limit', 10)}, '继续读取交付列表，总进度不变')
            if data.get('deliveries'):
                add('get_national_export', {'job_id': data['deliveries'][0]['job_ref']},
                    '查看所需交付项的文件；其余交付使用各自job_ref', '需要下载该交付项时')
        else:
            offset = data.get('next_artifact_offset')
            if offset is not None:
                add('get_national_export', {'job_id': job, 'artifact_offset': offset,
                    'artifact_limit': arguments.get('artifact_limit', 50)}, '继续读取文件列表，不重新导出')
            if data.get('state') != 'unavailable':
                if data.get('report'):
                    add('read_national_artifact', {'artifact_id': data['report']['artifact_id']}, '下载范围、采样口径、缺口与哈希报告')
                if data.get('artifacts'):
                    add('read_national_artifact', {'artifact_id': data['artifacts'][0]['artifact_id']},
                        '按文件引用下载CSV；全部分片分别下载并核对SHA256', '需要该CSV分片时')
    if operation == 'read_national_artifact' and data.get('next_offset') is not None:
        add('read_national_artifact', {'artifact_id': arguments['artifact_id'], 'offset': data['next_offset'],
            'limit': arguments.get('limit', 65536)}, '继续下载同一文件字节；完整拼接后核对大小与SHA256')
    return result
