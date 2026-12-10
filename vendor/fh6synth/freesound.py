"""Freesound APIv2-zoeker voor bruikbare motoropnames (alleen CC0 en CC-BY, nooit NonCommercial).

De API-key wordt gelezen uit de omgevingsvariabele FREESOUND_API_KEY of uit het bestand
~/.config/fh6synth/freesound_key (Windows: %USERPROFILE%\\.config\\fh6synth\\freesound_key).
De key wordt nooit geprint of gelogd. Gratis aanvragen: https://freesound.org/apiv2/apply
"""
import json
import os
import urllib.parse
import urllib.request

API = 'https://freesound.org/apiv2/search/text/'
LICENSE_FILTER = 'license:("Creative Commons 0" OR "Attribution")'
FIELDS = 'id,name,license,username,url,duration,samplerate,channels,tags,description,previews,num_downloads,avg_rating'
UA = 'fh6synth/1.0 (+freesound apiv2 client)'


def api_key():
    k = os.environ.get('FREESOUND_API_KEY', '').strip()
    if k:
        return k
    p = os.path.join(os.path.expanduser('~'), '.config', 'fh6synth', 'freesound_key')
    if os.path.isfile(p):
        txt = open(p, encoding='utf-8', errors='replace').read()
        # Het bestand mag ook de hele tabel van freesound.org/apiv2/apply bevatten
        # (Client id + Client secret/Api key): neem dan het token van 40 tekens.
        import re
        toks = re.findall(r'[A-Za-z0-9]{40}', txt)
        if toks:
            return toks[-1]
        t = txt.strip()
        return t if t and t.isascii() and not any(c.isspace() for c in t) else None
    return None


def license_ok(lic):
    l = (lic or '').lower()
    if 'noncommercial' in l or 'nc' in l.split('/') or 'sampling' in l:
        return False
    return 'publicdomain/zero' in l or '/by/' in l or l in ('creative commons 0', 'attribution')


def license_short(lic):
    l = (lic or '').lower()
    if 'publicdomain/zero' in l or l == 'creative commons 0':
        return 'CC0'
    if '/by/' in l or l == 'attribution':
        return 'CC-BY'
    return lic


def search(query, key, min_dur=4, max_dur=180, page_size=50, pages=1):
    """Eén zoekopdracht. Geeft lijst dicts (alleen toegestane licenties)."""
    out = []
    for page in range(1, pages + 1):
        params = {
            'query': query,
            'filter': f'{LICENSE_FILTER} duration:[{min_dur} TO {max_dur}]',
            'fields': FIELDS, 'page_size': page_size, 'page': page, 'sort': 'score',
        }
        url = API + '?' + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={'User-Agent': UA, 'Authorization': f'Token {key}'})
        data = _get_json(req)
        for s in data.get('results', []):
            if license_ok(s.get('license')):
                out.append(s)
        if not data.get('next'):
            break
    return out


def _get_json(req, tries=6):
    """GET met nette pauze en herhalen bij 429 (Freesound: max ~60 verzoeken/min)."""
    import time
    import urllib.error
    for i in range(tries):
        time.sleep(1.1)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and i < tries - 1:
                time.sleep(10 * (i + 1))
                continue
            raise


USEFUL = ('rev', 'revving', 'idle', 'start', 'engine', 'exhaust', 'onboard', 'dyno', 'acceleration', 'accelerate')
BAD = ('passby', 'pass by', 'drive by', 'driveby', 'interior', 'door', 'horn', 'crash', 'traffic', 'ambience', 'race track crowd')


def score(s, terms):
    """Grove bruikbaarheidsscore: naam/tags met motor-relevante woorden, geen voorbijrijders."""
    txt = (s.get('name', '') + ' ' + ' '.join(s.get('tags', [])) + ' ' + s.get('description', '')[:500]).lower()
    sc = sum(2 for t in terms if t.lower() in txt)
    sc += sum(1 for u in USEFUL if u in txt)
    sc -= sum(3 for b in BAD if b in txt)
    sc += 1 if (s.get('samplerate') or 0) >= 44100 else 0
    return sc


def search_group(group, key, log=print):
    seen, res = set(), []
    qs = [(q, False) for q in group['queries']] + [(q, True) for q in group.get('generic', [])]
    for q, generic in qs:
        try:
            hits = search(q, key)
        except Exception as e:  # netwerk/HTTP: melden, doorgaan
            log(f'   ! zoekopdracht "{q}" mislukt: {e.__class__.__name__}')
            continue
        for s in hits:
            if s['id'] in seen:
                continue
            seen.add(s['id'])
            s['_score'] = score(s, group.get('terms', []))
            s['_query'] = q
            s['_generic'] = generic
            if generic:
                s['_score'] -= 2  # generieke treffer: benadering
            res.append(s)
    res.sort(key=lambda s: -s['_score'])
    return res


def download_preview(s, key, dest_dir):
    """Download de hq-mp3-preview (mag met token). Origineel downloaden vereist OAuth2/account."""
    url = s['previews']['preview-hq-mp3']
    os.makedirs(dest_dir, exist_ok=True)
    fn = os.path.join(dest_dir, f"fs{s['id']}_preview.mp3")
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Authorization': f'Token {key}'})
    with urllib.request.urlopen(req, timeout=60) as r, open(fn, 'wb') as f:
        f.write(r.read())
    return fn
