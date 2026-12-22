"""Monthly EADRIATIC JSONL partitions. Other history paths retain the single-file format."""
from collections import defaultdict
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from zoneinfo import ZoneInfo


def monthly_folder(path):
    path = Path(path)
    if path.parts[-3:] == ('eadriatic', 'data', 'match_history.jsonl'):
        return path.parent / 'history'
    return None


def history_files(path):
    path = Path(path)
    folder = monthly_folder(path)
    if folder is None or not folder.exists():
        return [path] if path.exists() else []
    if path.exists():
        raise ValueError('Both monthly and legacy histories present')
    index = json.loads((folder / 'index.json').read_text(encoding='utf-8'))
    files = sorted(folder.glob('????-??.jsonl'))
    if not files or [f.name for f in files] != sorted(index):
        raise ValueError('Missing or unexpected monthly history files')
    for f in files:
        if hashlib.sha256(f.read_bytes()).hexdigest() != index[f.name]:
            raise ValueError(f'History checksum mismatch: {f.name}')
    return files


def backup_history(path, target):
    with Path(target).open('xb') as out:
        for f in history_files(path):
            with f.open('rb') as src:
                shutil.copyfileobj(src, out)


def write_months(folder, ordered):
    """Stage changed partitions, publish the index last and roll back failed replacements."""
    madrid = ZoneInfo('Europe/Madrid')
    groups = defaultdict(list)
    for row in ordered:
        if row['league'] != 'EADRIATIC':
            raise ValueError('Wrong league in EADRIATIC history')
        month = datetime.fromisoformat(row['timestamp_utc']).astimezone(madrid).strftime('%Y-%m')
        groups[month + '.jsonl'].append(row)
    if not groups or any(f.name not in groups for f in folder.glob('????-??.jsonl')):
        raise ValueError('Refusing to drop an entire history month')
    folder.mkdir(exist_ok=True, parents=True)
    index, pending, previous = {}, {}, {}
    try:
        for name, rows in sorted(groups.items()):
            dest = folder / name
            data = ''.join(json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n'
                           for r in rows).encode('utf-8')
            index[name] = hashlib.sha256(data).hexdigest()
            if dest.exists() and dest.read_bytes() == data:
                continue
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as handle:
                pending[dest] = Path(handle.name)
                handle.write(data)
        if not pending:
            return
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as handle:
            pending[folder / 'index.json'] = Path(handle.name)
            handle.write((json.dumps(index, indent=2) + '\n').encode())
        for dest, stage in pending.items():
            previous[dest] = dest.read_bytes() if dest.exists() else None
            os.replace(stage, dest)
    except Exception:
        for dest, original in previous.items():
            if original is None:
                dest.unlink(missing_ok=True)
            elif not dest.exists() or dest.read_bytes() != original:
                dest.write_bytes(original)
        raise
    finally:
        for stage in pending.values():
            stage.unlink(missing_ok=True)
