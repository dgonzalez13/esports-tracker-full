"""Eadriatic recovery. Always group by Madrid kickoff, never by download date."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import json
import os
import re
import time

import requests

from eadriatic_leagues import (MATCH_HISTORY_FILE, EADRIATIC_HEADERS,
                               build_df, request_day, season_pages, select_season, calendar_dates, parse_history_records, process, save_txt)
from eadriatic_saved_results import MADRID, event_records
from match_history import (clean_name, load_records, merge_records, name_key,
                           validate_perspective_pair, write_records_atomic)

DAY = timedelta(days=1)
URL = 'https://es.bsportsfan.com/football/le/33440/esoccer-adriatic-league--10-mins-play'
API = 'https://api.b365api.com/v3/events/ended'


def local_day(row):
    return datetime.fromisoformat(row['timestamp_utc']).astimezone(MADRID).date()


def txt_counts(path):
    counts = Counter()
    lines = path.read_text(encoding='utf-8').splitlines()
    has_streak = 'stk' in lines[2].split()
    for line in lines[3:]:
        if not line.strip():
            break
        player, wins, draws, losses, played, *_, seq = line.rsplit(None, 6 if has_streak else 5)
        if int(played) != len(seq):
            raise ValueError('TXT inválido: ' + path.name)
        for key, n in zip('VED', (wins, draws, losses)):
            counts[player, key] += int(n)
    if not counts:
        raise ValueError('TXT vacío: ' + path.name)
    return counts


def rebuild(records, days, folder, apply=True):
    grouped = defaultdict(list)
    stale = Counter()
    for row in records:
        day = local_day(row)
        if day in days:
            grouped[day].append(row)
        if day == date(2026, 12, 16) and row['source_type'] == 'eadriatic_html':
            stale[row['player'], row['result']] += 1
    report = {}
    for day in sorted(days):
        path = folder / (day.strftime('%Y%m%d') + '_eadriatic_player_stats.txt')
        old = txt_counts(path) if path.exists() else Counter()
        repeated = (date(2026, 12, 18) <= day <= date(2026, 12, 22)
                    and old.total() == 212 and old == stale)
        rows = grouped[day]
        counts = Counter((r['player'], r['result']) for r in rows)
        matches = defaultdict(list)
        for r in rows:
            matches[r['match_id']].append(r)
        info = report[str(day)] = dict(matches=len(matches), previous=old.total()/2)
        if not rows:
            info['state'] = 'sin resultados'
            if repeated:
                info['state'] = 'retirar copia del 16'
                if apply:
                    path.unlink()
            continue
        if any(len(pair) != 2 for pair in matches.values()):
            info['state'] = 'revisar perspectivas'
            continue
        if old - counts and not repeated:
            info['state'] = 'conservar TXT con datos adicionales o discrepancias'
            continue
        if old == counts and not repeated:
            info['state'] = 'totales coincidentes'
            continue
        for pair in matches.values():
            validate_perspective_pair(pair)
        home = sorted((r for r in rows if r['home_away'] == 'home'),
                      key=lambda r: (r['timestamp_utc'], r['match_id']))
        info['state'] = 'reconstruir con datos disponibles'
        if apply:
            games = [(r['player'], r['home_score'], r['away_score'], r['rival']) for r in home]
            save_txt(*build_df(process(games)), target_date=day, output_dir=folder)
    return report


def event(item, source):
    """Compact row: event ID, ISO UTC, home label, away label, score."""
    identifier, raw, first, second, score = item
    if not re.fullmatch(r'\d{1,20}', str(identifier)):
        raise ValueError('Identificador no válido')
    stamp = datetime.fromisoformat(raw)
    if stamp.tzinfo is None or stamp > datetime.now(timezone.utc):
        raise ValueError('Hora sin zona o futura')
    names, teams = [], []
    for label in (first, second):
        m = re.fullmatch(r'([^<>\r\n]{1,100})\(([^()<>\r\n]{1,50})\)(?:\s+Esports)?', label.strip(), re.I)
        if not m:
            raise ValueError('Falta el nombre de un jugador')
        teams.append(clean_name(m[1]))
        names.append(clean_name(m[2]))
    if name_key(names[0]) == name_key(names[1]):
        raise ValueError('Jugadores idénticos')
    m = re.fullmatch(r'(\d{1,2})\s*[-:]\s*(\d{1,2})', score.strip())
    if not m:
        raise ValueError('Marcador no válido')
    return event_records(str(identifier), stamp.astimezone(timezone.utc), names, teams,
                         int(m[1]), int(m[2]), source, API if source == 'betsapi_api' else URL)


def api_day(day, token, get=requests.get):
    found = {}
    for page in range(1, 101):
        try:
            response = get(API, params=dict(token=token, sport_id=1, league_id=33440,
                           day=day.strftime('%Y%m%d'), page=page), timeout=30, allow_redirects=False)
            response.raise_for_status()
            body = response.json()
        except (requests.RequestException, ValueError):
            raise RuntimeError('No se pudo consultar BetsAPI. Comprueba cuota y acceso.') from None
        if str(body.get('success')) != '1':
            raise RuntimeError('BetsAPI denegó la consulta. Comprueba el plan y el token.')
        pager = body['pager']
        total = int(pager['total'])
        if int(pager['page']) != page or int(pager['per_page']) <= 0:
            raise ValueError('Paginación no válida')
        for r in body['results']:
            if str(r['league']['id']) != '33440' or str(r['sport_id']) != '1':
                raise ValueError('Competición inesperada')
            if str(r['time_status']) != '3':
                continue
            stamp = datetime.fromtimestamp(int(r['time']), timezone.utc)
            fields = (r['id'], stamp.isoformat(), r['home']['name'], r['away']['name'], r['ss'])
            if found.setdefault(str(r['id']), fields) != fields:
                raise ValueError('Evento contradictorio')
        if page * int(pager['per_page']) >= total:
            return [row for fields in found.values() for row in event(fields, 'betsapi_api')]
        if not body['results']:
            break
        time.sleep(1)
    raise RuntimeError('Paginación incompleta. Reintenta con la misma fecha.')


def official(days):
    with requests.Session() as session:
        session.headers.update(EADRIATIC_HEADERS)
        for html, matching, season in season_pages(session, days):
            for day in sorted(matching, reverse=True):
                for attempt in range(3):
                    time.sleep(1)
                    if season and (attempt or day not in calendar_dates(html)):
                        html = select_season(session, season) or html
                    html = request_day(session, html, day)
                    rows = parse_history_records(html, 'leaguerepublic:' + str(day))
                    valid = [r for r in rows if local_day(r) == day]
                    if valid:
                        print(day, len(valid)//2, "matches")
                        yield from valid
                        break
                else:
                    print('No results returned for', day)


def select_new(existing, candidates):
    """Reject ambiguous IDs and nearby kickoffs before merging either perspective."""
    def identity(r):
        return (datetime.fromisoformat(r['timestamp_utc']),
                tuple(sorted((r['player_key'], r['rival_key']))))
    def score(r):
        return tuple(sorted(((r['player_key'], r['home_score']), (r['rival_key'], r['away_score']))))
    ids, by_pair = {}, defaultdict(dict)
    new, issues = set(), set()
    occupied = set()
    for incoming, batch in ((False, existing), (True, candidates)):
        for r in batch:
            if r['home_away'] != 'home':
                continue
            stamp, pair = identity(r)
            mid, result = r['match_id'], score(r)
            slots = by_pair[pair]
            if incoming:
                if mid in ids:
                    if ids[mid] != (stamp, pair, result):
                        issues.add(mid)
                    continue
                if stamp in slots:
                    if slots[stamp] != result:
                        issues.add(mid)
                    continue
                if any((stamp, player) in occupied for player in pair):
                    issues.add(mid)
                    continue
                if any(abs((t-stamp).total_seconds()) <= 300 for t in slots):
                    issues.add(mid)
                    continue
                new.add(mid)
            ids[mid] = stamp, pair, result
            slots[stamp] = result
            occupied.update((stamp, player) for player in pair)
    accepted = new - issues
    unique = {r['perspective_id']: r for r in candidates if r['match_id'] in accepted}
    return list(unique.values()), sorted(issues)


def run():
    today = datetime.now(MADRID).date()
    source = os.getenv('SOURCE') or 'local'
    apply = os.getenv('APPLY', '').lower() == 'true'
    start = date.fromisoformat(os.getenv('FROM_DAY') or str(today - DAY))
    end = date.fromisoformat(os.getenv('TO_DAY') or str(today))
    if not start <= end <= today or (end-start).days > 365:
        raise ValueError('Intervalo no válido. Máximo 366 días hasta hoy.')
    days = {start+i*DAY for i in range((end-start).days+1)}
    if source == 'mobile':
        data = json.loads(os.environ['BATCH'])
        if data['league'] != 33440 or not data['rows'] or len(data['rows']) > 1000:
            raise ValueError('Lote no válido')
        rows = [r for item in data['rows'] for r in event(item, 'chrome_mobile')]
        days = {local_day(r) for r in rows}
    elif source == 'betsapi':
        token = os.getenv('BETSAPI_TOKEN')
        if not token:
            raise ValueError('Falta el secreto BETSAPI_TOKEN en GitHub Actions.')
        # Query both UTC days straddling a Madrid day.
        rows = [r for d in sorted(days | {start-DAY}) for r in api_day(d, token) if local_day(r) in days]
        if not rows:
            raise ValueError('BetsAPI no devolvió resultados para este intervalo. Comprueba la cobertura.')
    elif source == 'official':
        rows = list(official(days))
    elif source == 'local':
        rows = []
    else:
        raise ValueError('Fuente desconocida')
    if source == 'official' and not rows:
        raise ValueError(f'LeagueRepublic no devolvio resultados entre {start} y {end}. Sin cambios.')
    existing = load_records(MATCH_HISTORY_FILE)
    added, conflicts = select_new(existing, rows)
    merged = merge_records(existing, added) if added else existing
    report = dict(source=source, apply=apply, received=len(rows)//2, new=len(added)//2,
                  conflicts=conflicts, days=rebuild(merged, days, MATCH_HISTORY_FILE.parent, apply=False))
    if apply:
        if added:
            write_records_atomic(MATCH_HISTORY_FILE, merged)
        rebuild(merged, days, MATCH_HISTORY_FILE.parent)
    if source in ('official', 'betsapi'):
        report['no_source_results'] = sorted(map(str, days - {local_day(r) for r in rows}))
        if report['no_source_results']:
            print('::warning::Fechas sin resultados en la fuente: ' + ', '.join(report['no_source_results']))
    output = json.dumps(report, ensure_ascii=False, indent=2)
    print(output)
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write('### EADRIATIC\n\n~~~json\n' + output + '\n~~~\n')


if __name__ == '__main__':
    run()
