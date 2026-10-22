"""Import reviewed measurement dictionaries without inferring codes or units."""
import argparse
import csv
import json
from pathlib import Path
import sys
import tempfile

from .contracts import Dataset, Settings

FIELDS = ['data_ref', 'template_ref', 'object_name', 'indicator', 'definition', 'station_id', 'object_id', 'measurement_id',
          'source_id', 'unit', 'interval_minutes', 'step_minutes', 'data_type', 'semantics_confirmed', 'metadata_source']


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def export_dictionary(base, output):
    base, output = Path(base).resolve(), Path(output).resolve()
    if base == output:
        raise ValueError('CSV output must differ from base configuration')
    settings = Settings.model_validate_json(base.read_text(encoding='utf-8'))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        for dataset in settings.datasets:
            if dataset.kind != 'timeseries' or dataset.backend == 'local':
                continue
            row = {field: getattr(dataset, field, '') for field in FIELDS}
            row.update(data_ref=dataset.id, template_ref=dataset.template_ref or dataset.id,
                       semantics_confirmed=str(dataset.semantics_confirmed).lower())
            writer.writerow(row)


def import_dictionary(base, dictionary, output):
    base, dictionary, output = (Path(p).resolve() for p in (base, dictionary, output))
    if output == dictionary:
        raise ValueError('Output must not overwrite the input dictionary')
    raw = json.loads(base.read_text(encoding='utf-8'))
    settings = Settings.model_validate(raw)
    templates = {dataset.id: dataset for dataset in settings.datasets}
    merged = {dataset['id']: dataset for dataset in raw['datasets']}
    imported = set()
    with dictionary.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or len(reader.fieldnames) != len(set(reader.fieldnames)) or set(reader.fieldnames) != set(FIELDS):
            raise ValueError('CSV must have exactly these columns: ' + ', '.join(FIELDS))
        for line, values in enumerate(reader, 2):
            if None in values or any(value is None for value in values.values()):
                raise ValueError(f'CSV line {line}: incorrect column count')
            row = {key: value.strip() for key, value in values.items()}
            data_ref, template_ref = row.pop('data_ref'), row.pop('template_ref')
            if not data_ref or data_ref in imported:
                raise ValueError(f'CSV line {line}: empty or duplicate data_ref')
            template = templates.get(template_ref)
            if template is None or template.kind != 'timeseries' or template.backend == 'local':
                raise ValueError(f'CSV line {line}: unknown or non-measurement template')
            flag = row['semantics_confirmed'].lower()
            if flag not in {'true', 'false'}:
                raise ValueError(f'CSV line {line}: semantics_confirmed must be true or false')
            if any(not row[key] for key in ('object_name', 'indicator', 'object_id', 'measurement_id')):
                raise ValueError(f'CSV line {line}: missing object/indicator name or code')
            if flag == 'true' and any(not row[key] for key in ('unit', 'definition', 'metadata_source')):
                raise ValueError(f'CSV line {line}: confirmed metadata requires unit, definition and metadata_source')
            for field in ('interval_minutes', 'step_minutes', 'data_type'):
                row[field] = int(row[field])
            row.update(id=data_ref, template_ref=template.template_ref or template.id, backend='measurement',
                       semantics_confirmed=flag == 'true', unit=row['unit'] or None,
                       source_id=row['source_id'] or None, station_id=row['station_id'] or None, metadata_source=row['metadata_source'] or None)
            dataset = Dataset.model_validate({**template.model_dump(), **row})
            merged[data_ref] = dataset.model_dump(mode='json')
            imported.add(data_ref)
    if not imported:
        raise ValueError('CSV contains no data rows')
    # Preserve existing local data references when deployment output moves.
    if output.parent != base.parent:
        if raw.get('source_metadata'):
            raw['source_metadata']['directory'] = str((base.parent / raw['source_metadata']['directory']).resolve())
        for dataset in merged.values():
            if dataset.get('backend') == 'local':
                dataset['path'] = str((base.parent / dataset['path']).resolve())
    raw['datasets'] = list(merged.values())
    Settings.model_validate(raw)
    atomic_write(output, json.dumps(raw, ensure_ascii=False, indent=2) + '\n')
    return {'imported': len(imported), 'data_refs': sorted(imported), 'output': str(output),
            'note': 'Dictionary import does not enable networking or verify live data.'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, default=Path('config/gateway.epri.json'))
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--export', type=Path, help='Export the current measurement mapping as UTF-8 CSV')
    action.add_argument('--csv', type=Path, help='Import a reviewed mapping')
    parser.add_argument('--output', type=Path, help='Output configuration; required with --csv')
    args = parser.parse_args(argv)
    try:
        if args.export:
            export_dictionary(args.base, args.export)
            summary = {'exported': str(args.export)}
        else:
            if args.output is None:
                parser.error('--csv requires --output')
            summary = import_dictionary(args.base, args.csv, args.output)
        print(json.dumps(summary, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f'Metadata import failed: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
