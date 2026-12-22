"""Known EADRIATIC spellings. Never infer identity from a similar name."""
from match_history import clean_name, name_key, perspective_id

SPELLINGS = {
    'martix': 'Matrix', 'matrix': 'Matrix',
    'donatelo': 'Donatello', 'donatello': 'Donatello',
    'spartan': 'Spartan', 'vangogh': 'VanGogh',
    'mister x': 'MisterX', 'misterx': 'MisterX', 'felix': 'Felix',
}


def display_name(raw):
    name = clean_name(raw)
    return SPELLINGS.get(name_key(name), name)


def normalize_row(row):
    """Preserve both raw labels when a known variant is standardized."""
    if row['league'] != 'EADRIATIC':
        return row
    result = dict(row)
    for field in ('player', 'rival'):
        original = row[field]
        canonical = display_name(original)
        if canonical != original:
            result.setdefault('source_' + field, original)
            result[field] = canonical
            result[field + '_key'] = name_key(canonical)
    if result['player_key'] == result['rival_key']:
        raise ValueError('Ambiguous EADRIATIC player names')
    result['perspective_id'] = perspective_id(row['match_id'], result['player'])
    return result
