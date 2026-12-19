import asyncio
import csv
import hashlib
import io
import json
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from scripts.export_national_sections import collect, write_export
from epri_national_dispatch_bus.section_atlas import candidate_digest, root_groups


class Pages:
    def __init__(self, fault=None):
        self.fault = fault
        self.rows = [dict(section_id=str(10**17+i), grid_id='A' if i == 0 else 'B',
                          section_root='A', name=' =2+2', grid_relation='same_root',
                          modes=['ac'], operating_area_verified=False) for i in range(51)]

    async def call_tool(self, tool, args):
        assert tool == 'discover_national_bus' and args['choice_page_size'] == 50
        page = args['choice_page']
        names = {'A':'甲'}
        summary = dict(top_grids=names, model_generations={'grid':'a'}, total_candidates=51,
                       root_groups=root_groups(self.rows, names), candidates_sha256=candidate_digest(self.rows),
                       choice_page=page, choice_page_size=50, next_choice_page=2 if page == 1 else None,
                       operating_area_verified=False, complete_inventory=False,
                       candidates=self.rows[:50] if page == 1 else self.rows[50:])
        if page == 2:
            if self.fault == 'drift':
                summary['model_generations']['grid'] = 'b'
            if self.fault == 'duplicate':
                summary['candidates'] = self.rows[:1]
            if self.fault == 'content':
                summary['candidates'] = [dict(self.rows[-1], name='changed')]
            if self.fault == 'short':
                summary['candidates'] = []
        return SimpleNamespace(structuredContent=dict(status='ok', data=dict(section_summary=summary)))


@pytest.mark.parametrize('fault', ['drift','duplicate','content','short'])
def test_reject_partial_delivery(fault):
    with pytest.raises(ValueError):
        asyncio.run(collect(Pages(fault)))


def test_export_is_private_and_keeps_descendants(tmp_path):
    summary, rows = asyncio.run(collect(Pages()))
    path = tmp_path / 'test.zip'
    write_export(path, summary, rows)
    assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        write_export(path, summary, rows)
    with ZipFile(path) as z:
        raw = z.read('section-candidates.csv')
        manifest = json.loads(z.read('manifest.json'))
    assert hashlib.sha256(raw).hexdigest() == manifest['csv_sha256']
    data = list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
    assert len(data) == 51 and data[-1]['section_id'] == rows[-1]['section_id']
    assert data[-1]['name'].startswith("'") and data[-1]['attachment'] == 'descendant'
    assert manifest['root_groups'][0]['descendant'] == 50
