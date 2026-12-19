"""Produce read-only psql input from the frozen original-intent manifest.

No text, identifiers or answer contents leave the database. A matching digest
only identifies the instruction, not its context, attachments or correctness.
"""
import argparse
import csv
from pathlib import Path
import re

MANIFEST = Path(__file__).resolve().parents[1] / 'docs/validation/national-atlas-intents.csv'


def query(source):
    with MANIFEST.open() as f:
        rows = list(csv.DictReader(f))
    if ([int(r['case_id']) for r in rows] != list(range(1, 27))
            or len({r['instruction_sha256'] for r in rows}) != 26):
        raise ValueError('Expected the 26 unique original cases in order')
    values = []
    for row in rows:
        number = int(row['case_id'])
        if (number <= 18) != (source == 'store'):
            continue
        digest = row['instruction_sha256']
        lane = row['execution_lane']
        if not re.fullmatch('[0-9a-f]{64}', digest) or lane not in ('default','dky3-stable','dky3-dev'):
            raise ValueError('Invalid case identity')
        values.append(f"({number},'{digest}','{lane}')")
    workspace = "AND t.workspace_name LIKE '%f5643e66%'" if source == 'store' else ''
    return f"""BEGIN READ ONLY;
SET LOCAL statement_timeout = '30s';
WITH cases(n,h,lane) AS (VALUES {','.join(values)}),
ranked AS (
    SELECT c.n,a.attempt_id,a.phase,
           row_number() OVER (PARTITION BY c.n ORDER BY a.created_at DESC,a.attempt_id) AS rn
    FROM capstone_thread_attempts a JOIN capstone_threads t USING(thread_id)
    JOIN cases c ON c.lane=a.execution_lane
      AND c.h=encode(sha256(convert_to(a.instruction,'UTF8')),'hex')
    WHERE a.kind='send_auto' AND a.created_at < '2026-12-18 08:21:00+00' {workspace}
)
SELECT c.n,coalesce(a.phase,'missing'),
       nullif(count(DISTINCT e.payload->'model_context_usage'->>'request_id')
              FILTER (WHERE e.payload->'model_context_usage'->>'kind'='main'),0),
       count(DISTINCT e.payload->>'tool_call_id')
              FILTER (WHERE e.payload->>'tool_name' LIKE 'data_gateway_%')
FROM cases c LEFT JOIN ranked a ON a.n=c.n AND a.rn=1
LEFT JOIN capstone_thread_events e ON e.attempt_id=a.attempt_id
GROUP BY c.n,a.phase ORDER BY c.n;
COMMIT;"""


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', choices=('store','dev'))
    print(query(parser.parse_args().source))
