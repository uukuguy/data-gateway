from datetime import timedelta

import pytest

from scripts.replay_national_grid_day import START, METRICS, load_pack, replay, replay_grid


def test_reject_corrupt_pack(tmp_path):
    path = tmp_path / 'day.json'
    path.write_text('{}')
    path.with_suffix('.sha256').write_text('0' * 64)
    with pytest.raises(ValueError, match='校验失败'):
        load_pack(path)


@pytest.mark.parametrize('grid,day', [('安徽电网', '2026-12-02'), ('安徽合肥电网', '2026-12-01')])
def test_scope(grid, day):
    with pytest.raises(ValueError, match='回放仅包含'):
        replay_grid(grid, day)


def test_duplicate_minute():
    rows = [dict(time=START.isoformat(), value='1', quality='valid')] * 1440
    with pytest.raises(ValueError, match='第 2 点'):
        replay('安徽电网', {'series': dict.fromkeys(METRICS, rows)})


def test_ties_and_zero_denominator(monkeypatch):
    from scripts import replay_national_grid_day as module
    series = {a: [dict(time=(START + timedelta(minutes=i)).isoformat(),
                       value='1', quality='valid') for i in range(1440)] for a in METRICS}
    series['received'][0]['value'] = '0'
    case = {'series': series}
    original = module.analyze_aligned_series

    def capture(*args):
        result = original(*args)
        case['reference'] = result['results'][0]
        return result

    monkeypatch.setattr(module, 'analyze_aligned_series', capture)
    answer = replay('安徽电网', case)
    assert answer['skipped_zero'] == 1
    assert len(answer['peak_times']) == answer['aligned'] == 1439
    assert answer['peak_times'][0] == '2026-12-01T00:01:00+08:00'
    assert answer['peak_percent'] == '200'
