"""Server dashboard for a small display: serves index.html and /api/data (standard library only)."""
import hmac, html, http.client, io, json, os, random, re, socket, tarfile, threading, time, urllib.error, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

E = os.environ.get
DATA = Path(E('DATA_DIR', '/data'))
SRC = {
    'radarr': (E('RADARR_URL', '').rstrip('/'), E('RADARR_KEY', '')),
    'sonarr': (E('SONARR_URL', '').rstrip('/'), E('SONARR_KEY', '')),
}
SAB = (E('SAB_URL', '').rstrip('/'), E('SAB_KEY', ''))
TAU = (E('TAUTULLI_URL', '').rstrip('/'), E('TAUTULLI_KEY', ''))
HEALTH = {'Radarr': ('RADARR', 'v3'), 'Sonarr': ('SONARR', 'v3'), 'Lidarr': ('LIDARR', 'v1'),
          'Prowlarr': ('PROWLARR', 'v1'), 'Chaptarr': ('CHAPTARR', 'v1')}
STATUS_URL = E('STATUS_URL', '')
INDEX = (Path(__file__).parent / 'index.html').read_bytes()
state = {'data': {'error': 'startet'}, 'weather': None, 'wtime': 0}
posters = {}
lock = threading.Lock()

def get(url, headers=None, timeout=8):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def jget(url, headers=None, timeout=8):
    if url.startswith('file://') and time.time() - os.path.getmtime(url[7:]) > 120: raise OSError('Statusdatei veraltet')
    return json.loads(get(url, headers, timeout))

def arr(name, path):
    base, key = SRC[name]
    return jget(base + '/api/v3' + path, {'X-Api-Key': key})

def last_movie():
    h = arr('radarr', '/history?pageSize=60&sortKey=date&sortDirection=descending&eventType=3&includeMovie=true')
    rec = next((r for r in h.get('records', []) if r.get('movie')), None)
    if not rec: return None
    m = rec['movie']
    codec = ''
    try: codec = (arr('radarr', '/movie/%d' % m['id']).get('movieFile') or {}).get('mediaInfo', {}).get('videoCodec', '')
    except Exception: pass
    return {'id': m['id'], 'title': m.get('title', ''), 'year': m.get('year'), 'quality': rec['quality']['quality']['name'],
            'codec': codec, 'date': rec['date']}

def last_show():
    h = arr('sonarr', '/history?pageSize=60&sortKey=date&sortDirection=descending&eventType=3&includeSeries=true&includeEpisode=true')
    rec = next((r for r in h.get('records', []) if r.get('series') and r.get('episode')), None)
    if not rec: return None
    s, e = rec['series'], rec['episode']
    codec = ''
    try:
        eps = arr('sonarr', '/episode?episodeIds=%d&includeEpisodeFile=true' % e['id'])
        codec = ((eps[0].get('episodeFile') or {}).get('mediaInfo') or {}).get('videoCodec', '')
    except Exception: pass
    return {'id': s['id'], 'title': s.get('title', ''), 'season': e['seasonNumber'], 'episode': e['episodeNumber'],
            'episodeTitle': e.get('title', ''), 'quality': rec['quality']['quality']['name'], 'codec': codec, 'date': rec['date']}

def recent():
    out, seen = [], set()
    for app, extra in (('radarr', '&includeMovie=true'), ('sonarr', '&includeSeries=true&includeEpisode=true')):
        h = arr(app, '/history?pageSize=60&sortKey=date&sortDirection=descending&eventType=3' + extra)
        n = 0
        for r in h.get('records', []):
            m = r.get('movie') if app == 'radarr' else r.get('series')
            if not m or (app, m['id']) in seen: continue
            seen.add((app, m['id'])); e = r.get('episode') or {}
            sub = 'Film' if app == 'radarr' else 'S%02dE%02d' % (e.get('seasonNumber', 0), e.get('episodeNumber', 0))
            out.append({'app': app, 'id': m['id'], 'title': m.get('title', ''), 'sub': sub, 'date': r['date']})
            n += 1
            if n == 8: break
    return sorted(out, key=lambda x: x['date'], reverse=True)[:8]

def queues():
    out = {}
    for n in ('radarr', 'sonarr'):
        try: out[n] = arr(n, '/queue?pageSize=1').get('totalRecords', 0)
        except Exception: out[n] = None
    try:
        out['sab'] = int(jget('%s/api?apikey=%s&output=json&mode=queue' % SAB)['queue']['noofslots'])
    except Exception: out['sab'] = None
    return out

def system():
    s = jget(STATUS_URL)
    hdd = [v for v in (s.get('hdds') or {}).values() if isinstance(v, (int, float))] if isinstance(s.get('hdds'), dict) else []
    fans = s.get('fans') or []
    st = s.get('storage') or {}
    return {'cpu': s.get('cpu'), 'cpuTemp': s.get('cpu_temp'), 'ram': s.get('memory'), 'hddMax': max(hdd) if hdd else None,
            'fan': max([f.get('rpm', 0) for f in fans]) if fans else None, 'docker': s.get('docker'),
            'storage': {'free': st.get('free_bytes'), 'total': st.get('total_bytes'), 'used': st.get('used_bytes')}}

def health():
    out = []
    for name, (env, ver) in HEALTH.items():
        base, key = E(env + '_URL', '').rstrip('/'), E(env + '_KEY', '')
        if not base: continue
        try:
            for h in jget('%s/api/%s/health' % (base, ver), {'X-Api-Key': key}, 6):
                out.append({'app': name, 'type': h.get('type', 'warning'), 'message': str(h.get('message', ''))[:800]})
        except Exception:
            out.append({'app': name, 'type': 'error', 'message': 'nicht erreichbar'})
    return out

def plex():
    if not TAU[0]: return None
    d = jget('%s/api/v2?apikey=%s&cmd=get_activity' % TAU, None, 8)['response']['data']
    s = []
    for x in d.get('sessions', [])[:3]:
        ep = x.get('media_type') == 'episode'
        sub = ('S%02dE%02d · %s' % (int(x.get('parent_media_index') or 0), int(x.get('media_index') or 0), x.get('title', ''))) if ep else str(x.get('year') or '')
        dur, pos = int(x.get('duration') or 0), int(x.get('view_offset') or 0)
        s.append({'title': x.get('grandparent_title') if ep else x.get('title', ''), 'sub': sub, 'user': x.get('friendly_name') or x.get('user', ''),
                  'player': x.get('player', ''), 'state': x.get('state', ''), 'progress': int(x.get('progress_percent') or 0), 'left': max(0, dur - pos) // 1000,
                  'decision': x.get('transcode_decision', ''), 'res': x.get('stream_video_full_resolution', ''),
                  'thumb': (x.get('grandparent_thumb') if ep else x.get('thumb')) or ''})
    return {'count': int(d.get('stream_count') or 0), 'sessions': s}

def downloads():
    q = jget('%s/api?apikey=%s&output=json&mode=queue' % SAB)['queue']
    try: today = int(jget('%s/api?apikey=%s&output=json&mode=server_stats' % SAB).get('day') or 0)
    except Exception: today = None
    return {'paused': bool(q.get('paused')), 'left': q.get('timeleft', ''), 'today': today, 'speed': q.get('speed', ''), 'items': [{'name': i.get('filename', '')[:70], 'pct': int(float(i.get('percentage') or 0)), 'left': i.get('timeleft', '')}
                                                    for i in q.get('slots', [])[:3]], 'count': int(q.get('noofslots') or 0)}

WMO = {0: 'Klar', 1: 'Überwiegend klar', 2: 'Leicht bewölkt', 3: 'Bedeckt', 45: 'Nebel', 48: 'Reifnebel', 51: 'Leichter Niesel', 53: 'Niesel',
       55: 'Starker Niesel', 61: 'Leichter Regen', 63: 'Regen', 65: 'Starker Regen', 66: 'Gefrierender Regen', 67: 'Gefrierender Regen',
       71: 'Leichter Schnee', 73: 'Schnee', 75: 'Starker Schnee', 77: 'Schneegriesel', 80: 'Regenschauer', 81: 'Regenschauer', 82: 'Starke Schauer',
       85: 'Schneeschauer', 86: 'Schneeschauer', 95: 'Gewitter', 96: 'Gewitter mit Hagel', 99: 'Gewitter mit Hagel'}

def weather():
    f = DATA / 'weather.txt'
    if not f.is_file() or not f.read_text().strip(): return None
    place = f.read_text().strip()
    geo = DATA / 'geo.json'
    g = json.loads(geo.read_text()) if geo.is_file() else {}
    parts = [p.strip() for p in place.split(',')]
    if len(parts) >= 2 and all(p.replace('.', '', 1).replace('-', '', 1).isdigit() for p in parts[:2]):
        g = {'place': place, 'lat': float(parts[0]), 'lon': float(parts[1]), 'name': parts[2] if len(parts) > 2 else place}  # "Latitude,Longitude,Name"
    elif g.get('place') != place:
        r = jget('https://geocoding-api.open-meteo.com/v1/search?count=1&language=de&name=' + urllib.parse.quote(place))
        if not r.get('results'): return {'error': 'Ort nicht gefunden'}
        x = r['results'][0]; g = {'place': place, 'lat': x['latitude'], 'lon': x['longitude'], 'name': x.get('name', place)}
        geo.write_text(json.dumps(g))
    q = ('https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s&timezone=auto&forecast_days=7&forecast_hours=24&hourly=temperature_2m,precipitation_probability'
         '&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m,surface_pressure'
         '&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code,sunrise,sunset,uv_index_max') % (g['lat'], g['lon'])
    w = jget(q)
    c, d = w['current'], w['daily']
    days = [{'date': d['time'][i], 'max': round(d['temperature_2m_max'][i]), 'min': round(d['temperature_2m_min'][i]),
             'rain': d['precipitation_probability_max'][i], 'text': WMO.get(d['weather_code'][i], '')} for i in range(1, 4)]
    return {'place': g['name'], 'temp': round(c['temperature_2m']), 'feels': round(c['apparent_temperature']), 'wind': round(c['wind_speed_10m']),
            'text': WMO.get(c['weather_code'], ''), 'days': days,
            'humidity': c.get('relative_humidity_2m'), 'pressure': round(c.get('surface_pressure') or 0), 'code': c['weather_code'],
            'sunrise': d['sunrise'][0][-5:], 'sunset': d['sunset'][0][-5:], 'uv': round(d['uv_index_max'][0] or 0),
            'today': {'max': round(d['temperature_2m_max'][0]), 'min': round(d['temperature_2m_min'][0])},
            'hours': [{'t': w['hourly']['time'][i][-5:], 'temp': round(w['hourly']['temperature_2m'][i]), 'rain': w['hourly']['precipitation_probability'][i] or 0} for i in range(len(w['hourly']['time']))],
            'week': [{'date': d['time'][i], 'max': round(d['temperature_2m_max'][i]), 'min': round(d['temperature_2m_min'][i]), 'rain': d['precipitation_probability_max'][i] or 0, 'code': d['weather_code'][i]} for i in range(len(d['time']))]}

# Warnings for page 1: cache full, heat, containers that went down
CACHE_WARN, DISK_WARN, CPU_WARN = 85, 48, 90
hot = {'cpu': 0}

def autostart():
    f = host_files('/var/lib/docker/unraid-autostart')
    text = next(iter(f.values()), b'')
    text = text.decode() if isinstance(text, bytes) else text
    return [l.split()[0] for l in text.splitlines() if l.strip()]

def alerts():
    out = []; st_ = settings()
    v = os.statvfs(DATA)
    pct = round(100 - 100 * v.f_bavail / v.f_blocks) if v.f_blocks else 0
    if pct >= st_['cacheWarn']: out.append('Cache fast voll: %d %% belegt, %d GB frei' % (pct, v.f_bavail * v.f_frsize / 1e9))
    s = jget(STATUS_URL)
    for n, (_, t) in enumerate(sorted((s.get('hdds') or {}).items()), 1):
        if isinstance(t, (int, float)) and t >= st_['diskWarn']: out.append('Platte %d ist %d °C heiss' % (n, t))
    cpu = s.get('cpu_temp') or 0
    hot['cpu'] = hot['cpu'] + 1 if cpu >= st_['cpuWarn'] else 0
    if hot['cpu'] >= 2: out.append('CPU ist %d °C heiss' % cpu)
    if s.get('array') and s.get('array') != 'STARTED': out.append('Array ist nicht gestartet')
    st, b = dk('GET', '/containers/json?all=1')
    have = {c['Names'][0][1:]: c for c in json.loads(b)}
    for name in cached('autostart', 60, autostart):
        c = have.get(name)
        if c and c['State'] != 'running': out.append('Container %s läuft nicht' % name)
        elif c and '(unhealthy)' in c.get('Status', ''): out.append('Container %s ist gestört' % name)
    return out

# Unraid version, available updates and changelogs
def unraid_installed():
    f = host_files('/etc/unraid-version')
    t = next(iter(f.values()), b'')
    t = t.decode() if isinstance(t, bytes) else t
    return t.split('"')[1] if '"' in t else None

def unraid_releases():
    with urllib.request.urlopen(urllib.request.Request('https://releases.unraid.net/json', headers={'User-Agent': 'dashboard/1.0'}), timeout=8) as r: return json.load(r)

def vkey(v): return [int(x) if x.isdigit() else 0 for x in str(v).split('.')]

def unraid_info():
    inst = cached('unraidver', 600, unraid_installed)
    out = {'installed': inst, 'latest': None, 'newer': [], 'date': None, 'error': None}
    try:
        rel = [r for r in cached('unraidrel', 3600, unraid_releases) if '-' not in r['version']]
        rel.sort(key=lambda r: vkey(r['version']), reverse=True)
        out['latest'] = rel[0]['version']
        out['date'] = next((r.get('date') for r in rel if r['version'] == inst), None)
        out['newer'] = [{'version': r['version'], 'date': r.get('date')} for r in rel if inst and vkey(r['version']) > vkey(inst)]
    except Exception:
        out['error'] = 'Update-Server nicht erreichbar'
    return out

def unraid_changelog(version):
    for r in cached('unraidrel', 3600, unraid_releases):
        url = str(r.get('changelog', ''))
        if r['version'] == version and url.startswith('https://releases.unraid.net/'):
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'dashboard/1.0'}), timeout=8) as res: return {'version': version, 'text': res.read(200000).decode('utf-8', 'replace')}
    return {'version': version, 'text': None}

def docker_updates():
    return [c['name'] for c in docker_list()['items'] if c['update']]

def refresh():
    d = {'time': time.time()}
    for k, fn in (('movie', last_movie), ('show', last_show), ('queues', queues), ('system', system), ('health', health), ('plex', plex), ('downloads', downloads), ('recent', recent), ('alerts', alerts), ('unraid', unraid_info), ('dockerUpdates', docker_updates), ('settings', settings)):
        try: d[k] = fn()
        except Exception as e: d[k] = None; d.setdefault('errors', []).append('%s: %s' % (k, type(e).__name__))
    if time.time() - state['wtime'] > 900:
        try: state['weather'] = weather(); state['wtime'] = time.time()
        except Exception: state['wtime'] = time.time() - 600  # try again after 5 minutes
    d['weather'] = state['weather']
    with lock: state['data'] = d

def worker():
    while True:
        try: refresh()
        except Exception: pass
        time.sleep(30)

def poster(kind, ident):
    key = (kind, ident)
    if key in posters and time.time() - posters[key][0] < 3600: return posters[key][1]
    base, k = SRC[kind]
    body = get('%s/api/v3/mediacover/%d/poster-250.jpg' % (base, ident), {'X-Api-Key': k})
    if len(posters) > 16: posters.clear()
    posters[key] = (time.time(), body)
    return body

def pic(images):
    for i in images or []:
        u = i.get('remoteUrl') or i.get('url') or ''
        if u.startswith('http'): return u.replace('/t/p/original/', '/t/p/w185/')
    return ''

def credit_cast(call, ident):
    """The first five cast members from Radarr."""
    try:
        c = [x for x in call('/credit?movieId=%d' % ident) if x.get('type') == 'cast']
        c.sort(key=lambda x: x.get('order', 99))
        return [{'name': x.get('personName') or '', 'role': x.get('character') or '', 'img': pic(x.get('images'))} for x in c[:5]]
    except Exception: return []

def tv_cast(tvdb):
    """Sonarr has no cast information: taken from TVmaze."""
    try:
        ua = {'User-Agent': 'dashboard/1.0'}
        show = jget('https://api.tvmaze.com/lookup/shows?thetvdb=%d' % int(tvdb), ua)
        out, seen = [], set()
        for x in jget('https://api.tvmaze.com/shows/%d/cast' % show['id'], ua):
            p = x.get('person') or {}
            if p.get('id') in seen: continue
            seen.add(p.get('id'))
            out.append({'name': p.get('name') or '', 'role': (x.get('character') or {}).get('name') or '', 'img': (p.get('image') or {}).get('medium') or ''})
            if len(out) == 5: break
        return out
    except Exception: return []

def movie_detail(ident):
    m = arr('radarr', '/movie/%d' % ident)
    f = m.get('movieFile') or {}; mi = f.get('mediaInfo') or {}; r = m.get('ratings') or {}
    return {'title': m.get('title'), 'original': m.get('originalTitle'), 'year': m.get('year'), 'runtime': m.get('runtime'),
            'genres': m.get('genres', [])[:3], 'imdb': (r.get('imdb') or {}).get('value'), 'tmdb': (r.get('tmdb') or {}).get('value'),
            'overview': m.get('overview', ''), 'collection': (m.get('collection') or {}).get('title'), 'studio': m.get('studio'),
            'resolution': mi.get('resolution'), 'codec': mi.get('videoCodec'), 'audio': mi.get('audioLanguages'),
            'size': f.get('size'), 'added': f.get('dateAdded'),
            'cast': credit_cast(lambda p: arr('radarr', p), ident)}

def series_detail(ident):
    s = arr('sonarr', '/series/%d' % ident); st = s.get('statistics') or {}
    seasons = [{'n': x['seasonNumber'], 'have': (x.get('statistics') or {}).get('episodeFileCount', 0),
                'all': (x.get('statistics') or {}).get('totalEpisodeCount', 0)} for x in s.get('seasons', []) if x['seasonNumber'] > 0]
    return {'title': s.get('title'), 'first': s.get('firstAired'), 'last': s.get('lastAired'), 'status': s.get('status'),
            'network': s.get('network'), 'runtime': s.get('runtime'), 'genres': s.get('genres', [])[:3],
            'rating': (s.get('ratings') or {}).get('value'), 'overview': s.get('overview', ''), 'seasons': seasons,
            'files': st.get('episodeFileCount', 0), 'size': st.get('sizeOnDisk', 0), 'cast': tv_cast(s.get('tvdbId') or 0)}

def video_hevc():
    # All videos: movies (Radarr) and episodes (Sonarr); (total, of which HEVC)
    is_h = lambda f: any(c in (((f or {}).get('mediaInfo') or {}).get('videoCodec') or '').lower() for c in ('265', 'hevc'))
    files = [m.get('movieFile') for m in arr('radarr', '/movie') if m.get('hasFile')]
    for s in arr('sonarr', '/series'):
        if (s.get('statistics') or {}).get('episodeFileCount'):
            files += arr('sonarr', '/episodefile?seriesId=%d' % s['id'])
    return len(files), sum(1 for f in files if is_h(f))

def storage_detail():
    movies = arr('radarr', '/movie'); series = arr('sonarr', '/series')
    have = [m for m in movies if m.get('hasFile')]
    hevc = [m for m in have if any(c in ((m.get('movieFile') or {}).get('mediaInfo') or {}).get('videoCodec', '').lower() for c in ('265', 'hevc'))]
    nv, nvh = cached('videohevc', 3600, video_hevc)
    s = jget(STATUS_URL); st = s.get('storage') or {}
    disks = [v for _, v in sorted((s.get('hdds') or {}).items())]
    v = os.statvfs(DATA)  # /data lives in appdata and therefore on the NVMe cache
    return {'free': st.get('free_bytes'), 'total': st.get('total_bytes'), 'used': st.get('used_bytes'),
            'movies': sum(m.get('sizeOnDisk') or 0 for m in movies), 'series': sum((x.get('statistics') or {}).get('sizeOnDisk', 0) for x in series),
            'nMovies': len(have), 'nHevc': len(hevc), 'nSeries': len(series),
            'nEpisodes': sum((x.get('statistics') or {}).get('episodeFileCount', 0) for x in series),
            'nVideos': nv, 'nVideoHevc': nvh,
            'disks': disks, 'cacheFree': v.f_bavail * v.f_frsize, 'cacheTotal': v.f_blocks * v.f_frsize}

def fanart(kind, ident):
    base, k = SRC[kind]
    return get('%s/api/v3/mediacover/%d/fanart-360.jpg' % (base, ident), {'X-Api-Key': k})

details = {}
def season_detail(sid, num):
    eps = arr('sonarr', '/episode?seriesId=%d&seasonNumber=%d&includeEpisodeFile=true' % (sid, num))
    title = arr('sonarr', '/series/%d' % sid).get('title')
    now = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    out = []
    for e in sorted(eps, key=lambda x: x.get('episodeNumber', 0)):
        f = e.get('episodeFile') or {}; m = f.get('mediaInfo') or {}
        out.append({'n': e.get('episodeNumber'), 'title': e.get('title'), 'air': e.get('airDateUtc'), 'aired': bool(e.get('airDateUtc')) and e['airDateUtc'] <= now,
                    'overview': e.get('overview', ''), 'have': bool(e.get('hasFile')), 'runtime': e.get('runtime'),
                    'quality': ((f.get('quality') or {}).get('quality') or {}).get('name'), 'codec': m.get('videoCodec'), 'size': f.get('size'),
                    'audio': m.get('audioLanguages'), 'res': m.get('resolution')})
    return {'title': title, 'season': num, 'episodes': out}

def detail(kind, ident):
    key = (kind, ident); ttl = 600 if kind == 'storage' else 120
    if key in details and time.time() - details[key][0] < ttl: return details[key][1]
    d = movie_detail(ident) if kind == 'movie' else series_detail(ident) if kind == 'series' else storage_detail()
    if len(details) > 16: details.clear()
    details[key] = (time.time(), d)
    return d

# CPU cores: /proc and /sys inside the container show the server's values
cpu_hist = []  # per entry: (total, [per core]) in percent, every 2 s, 5 minutes

def read(path, default=''):
    try:
        with open(path) as f: return f.read().strip()
    except Exception: return default

def cpu_times():
    out = {}
    for line in read('/proc/stat').splitlines():
        p = line.split()
        if p and p[0].startswith('cpu'):
            v = [int(x) for x in p[1:9]]
            out[p[0]] = (sum(v), v[3] + v[4])
    return out

gpu_hist = []  # GPU load in percent, like cpu_hist

def gpu_now():
    try: g = jget(STATUS_URL, None, 2).get('gpu') or {}
    except Exception: g = {}
    engines = [round(g.get(k) or 0) for k in ('render', 'video', 'video_enhance')]
    base = '/sys/class/drm/card0/'
    return {'name': g.get('name'), 'use': max(engines), 'render': engines[0], 'video': engines[1], 'enhance': engines[2], 'ok': bool(g),
            'mhz': int(read(base + 'gt_act_freq_mhz', '0')), 'maxMhz': int(read(base + 'gt_max_freq_mhz', '0'))}

def cpu_sampler():
    prev = cpu_times()
    while True:
        time.sleep(2)
        try:
            now = cpu_times(); use = {}
            for k, (tot, idle) in now.items():
                dt = tot - prev.get(k, (0, 0))[0]; di = idle - prev.get(k, (0, 0))[1]
                use[k] = round(100 * (dt - di) / dt) if dt > 0 else 0
            prev = now
            cores = [use[k] for k in sorted((k for k in use if k != 'cpu'), key=lambda x: int(x[3:]))]
            cpu_hist.append((use.get('cpu', 0), cores)); del cpu_hist[:-150]
            gpu_hist.append(gpu_now()['use']); del gpu_hist[:-150]
        except Exception: pass

def cpu_list(text):
    out = []
    for part in filter(None, text.split(',')):
        a, _, b = part.partition('-'); out += range(int(a), int(b or a) + 1)
    return out

def temps():
    package, cores = None, {}
    for h in Path('/sys/class/hwmon').glob('hwmon*'):
        if read(h / 'name') != 'coretemp': continue
        for f in h.glob('temp*_input'):
            label = read(str(f).replace('_input', '_label')); v = int(read(f, '0')) // 1000
            if label.startswith('Package'): package = v
            elif label.startswith('Core'): cores[int(label.split()[1])] = v
    return package, cores

def cpu_detail():
    hist = list(cpu_hist)
    n = len(hist[-1][1]) if hist else (os.cpu_count() or 1)
    package, ctemp = temps()
    fast = cpu_list(read('/sys/devices/cpu_core/cpus')); slow = cpu_list(read('/sys/devices/cpu_atom/cpus'))
    cores = []
    for i in range(n):
        base = '/sys/devices/system/cpu/cpu%d/' % i
        cid = read(base + 'topology/core_id')
        cores.append({'use': hist[-1][1][i] if hist else 0, 'mhz': int(read(base + 'cpufreq/scaling_cur_freq', '0')) // 1000,
                      'temp': ctemp.get(int(cid)) if cid.isdigit() else None,
                      'type': 'Leistungskern' if i in fast else 'Effizienzkern' if i in slow else 'Kern',
                      'hist': [h[1][i] for h in hist if i < len(h[1])]})
    model = next((l.split(':', 1)[1].strip() for l in read('/proc/cpuinfo').splitlines() if l.startswith('model name')), 'Prozessor')
    gpu = gpu_now(); gpu['hist'] = list(gpu_hist)
    with lock: plex = state['data'].get('plex') or {}
    gpu['transcodes'] = sum(1 for x in plex.get('sessions', []) if 'transcode' in (x.get('decision') or ''))
    return {'gpu': gpu, 'model': model, 'total': hist[-1][0] if hist else 0, 'temp': package, 'cores': cores,
            'load': read('/proc/loadavg').split()[:3], 'uptime': int(float(read('/proc/uptime', '0').split()[0]))}

# ---- Docker list and power (only with the key of the attached display) ----
ACTION_KEY = E('ACTION_KEY', '')
SELF = {'Claude-Maintenance', 'dashboard', 'dashboard-kiosk'}  # are never updated from here
HELPER = 'dashboard-action'

class UnixHTTP(http.client.HTTPConnection):
    def __init__(self): super().__init__('localhost', timeout=30)
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); self.sock.settimeout(30); self.sock.connect('/var/run/docker.sock')

def dk(method, path, body=None):
    c = UnixHTTP()
    try:
        c.request(method, path, json.dumps(body) if body is not None else None, {'Content-Type': 'application/json'} if body is not None else {})
        r = c.getresponse(); return r.status, r.read()
    finally: c.close()

def host_files(source):
    """Reads a file or folder from the server through a helper container that is never started."""
    st, b = dk('POST', '/containers/create', {'Image': 'dashboard:latest', 'Labels': {'dashboard.helper': '1'},
               'HostConfig': {'NetworkMode': 'none', 'Mounts': [{'Type': 'bind', 'Source': source, 'Target': '/x', 'ReadOnly': True}]}})
    if st != 201: return {}
    cid = json.loads(b)['Id']
    try:
        st, b = dk('GET', '/containers/%s/archive?path=/x' % cid)
        if st != 200: return {}
        with tarfile.open(fileobj=io.BytesIO(b)) as t:
            return {m.name.split('/')[-1]: t.extractfile(m).read() for m in t.getmembers() if m.isfile()}
    finally: dk('DELETE', '/containers/%s' % cid)

cache = {}
def cached(key, ttl, fn):
    if key not in cache or time.time() - cache[key][0] > ttl: cache[key] = (time.time(), fn())
    return cache[key][1]

def update_status():
    f = host_files('/var/lib/docker/unraid-update-status.json')
    return json.loads(next(iter(f.values()))) if f else {}

def busy():
    st, b = dk('GET', '/containers/%s/json' % HELPER)
    if st != 200: return None
    d = json.loads(b)
    return d['Config']['Labels'].get('dashboard.target') if d['State']['Running'] else None

lastjob = {'name': None}

def docker_list():
    st, b = dk('GET', '/containers/json?all=1')
    status = cached('updates', 60, update_status)
    now = busy(); out = []
    auto = cached('autostart', 60, lambda: {l.split()[0] for f in host_files('/var/lib/docker/unraid-autostart').values() for l in f.decode('utf-8', 'replace').splitlines() if l.strip()})
    if lastjob['name'] and not now: cache.pop('updates', None)
    lastjob['name'] = now
    for c in json.loads(b):
        if (c.get('Labels') or {}).get('dashboard.helper'): continue
        name = c['Names'][0][1:]; image = c['Image']
        ref = image if ':' in image.split('/')[-1] else image + ':latest'
        ref = ref if '/' in ref else 'library/' + ref
        u = status.get(ref) or status.get(ref.replace('docker.io/', '')) or {}
        update = u.get('status') == 'false'
        short = 'eigenes Abbild' if image.startswith('sha256') or '/' not in image else image.split(':')[0].replace('ghcr.io/', '').replace('lscr.io/', '')
        net = (c.get('HostConfig') or {}).get('NetworkMode', '')
        net = 'Netz von ' + 'anderem Container' if net.startswith('container:') else net
        ports = sorted({p['PublicPort'] for p in c.get('Ports') or [] if p.get('PublicPort')})
        since = c.get('Status', '') if c['State'] == 'running' else ''
        for en, de in (('About an hour', '1 Std'), ('About a minute', '1 Min'), ('Less than a second', '1 Sek'), (' hours', ' Std'), (' hour', ' Std'), (' minutes', ' Min'), (' minute', ' Min'), (' seconds', ' Sek'),
                       (' days', ' Tagen'), (' day', ' Tag'), (' weeks', ' Wochen'), (' week', ' Woche'), (' months', ' Monaten'), (' month', ' Monat'), ('(healthy)', ''), ('(unhealthy)', '· fehlerhaft'), ('Up ', 'seit ')):
            since = since.replace(en, de)
        out.append({'net': net, 'ports': ports[:3], 'since': since.strip(), 'auto': name in auto, 'name': name, 'image': short, 'running': c['State'] == 'running', 'update': update, 'current': u.get('status') == 'true',
                    'can': update and name not in SELF, 'self': name in SELF, 'busy': bool(now) and (now == name or (now == '*' and update and name not in SELF))})
    out.sort(key=lambda x: (not x['update'], not x['running'], x['name'].lower()))
    return {'items': out, 'busy': bool(now), 'job': now}

def icon(name):
    files = cached('icons', 3600, lambda: host_files('/var/lib/docker/unraid/images'))
    return files.get(name + '-icon.png')

def on_host(target, *cmd):
    """Runs a command directly on the server (only one job at a time)."""
    if busy(): return False
    dk('DELETE', '/containers/%s' % HELPER)
    st, b = dk('POST', '/containers/create?name=' + HELPER, {'Image': 'dashboard:latest', 'Labels': {'dashboard.helper': '1', 'dashboard.target': target},
               'Cmd': ['nsenter', '-t', '1', '-m', '-u', '-i', '-n', '-p', '--', *cmd],
               'HostConfig': {'Privileged': True, 'PidMode': 'host', 'NetworkMode': 'none'}})
    if st != 201: return False
    return dk('POST', '/containers/%s/start' % HELPER)[0] == 204

UPDATE = '/usr/local/emhttp/plugins/dynamix.docker.manager/scripts/update_container'
CHECK = '/usr/local/emhttp/plugins/dynamix.docker.manager/scripts/dockerupdate'
# System update: Unraid's own plugin tool with the official address of the latest version
PLUGIN = '/usr/local/emhttp/plugins/dynamix.plugin.manager/scripts/plugin'

def os_update():
    info = unraid_info()
    if not info['newer']: return False
    rel = next((r for r in cached('unraidrel', 3600, unraid_releases) if r['version'] == info['latest']), {})
    url = str(rel.get('plugin_url', '')).split('?')[0]
    if not (url.startswith('https://releases.unraid.net/dl/') and url.endswith('/unRAIDServer.plg')): return False
    return on_host('osupdate', PLUGIN, 'install', url)

def os_job():
    st, b = dk('GET', '/containers/%s/json' % HELPER)
    if st != 200: return {'state': None}
    d = json.loads(b)
    if d['Config']['Labels'].get('dashboard.target') != 'osupdate': return {'state': None}
    s = d['State']
    _, raw = dk('GET', '/containers/%s/logs?stdout=1&stderr=1&tail=4' % HELPER)
    lines = [''.join(c for c in l if c.isprintable())[-110:] for l in raw.decode('utf-8', 'replace').replace('\r', '\n').split('\n')]
    return {'state': 'running' if s['Running'] else 'done' if s['ExitCode'] == 0 else 'failed', 'log': [l for l in lines if l.strip()][-3:]}

# "Get": add the suggestion to Radarr/Sonarr and search. Only entries from our own suggestion list.
def post_arr(app, path, body):
    base, key = E(app.upper() + '_URL', '').rstrip('/'), E(app.upper() + '_KEY', '')
    req = urllib.request.Request(base + '/api/v3' + path, data=json.dumps(body).encode(), headers={'X-Api-Key': key, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=60) as r: return r.status in (200, 201, 202)

MISSING = {'radarr': 'MissingMoviesSearch', 'sonarr': 'MissingEpisodeSearch'}

def search_missing(which):
    """Triggers a search for all monitored missing titles in the app."""
    apps = list(MISSING) if which == 'all' else [which] if which in MISSING else []
    done = 0
    for app in apps:
        try: done += bool(post_arr(app, '/command', {'name': MISSING[app]}))
        except Exception: pass
    return bool(apps) and done == len(apps)

def fetch_direct(key):
    prefix, _, num = key.partition(':')
    if not num.isdigit(): return False
    if prefix == 'tmdb':
        m = arr('radarr', '/movie/lookup/tmdb?tmdbId=%s' % num)
        if m.get('id'): return True
        anime = 'Animation' in (m.get('genres') or []) and (m.get('originalLanguage') or {}).get('name') == 'Japanese'
        m.update({'qualityProfileId': 1, 'rootFolderPath': '/anime' if anime else '/data', 'monitored': True, 'addOptions': {'searchForMovie': True}})
        ok = post_arr('radarr', '/movie', m)
    else:
        found = arr('sonarr', '/series/lookup?term=tvdb%%3A%s' % num)
        if not found: return False
        s = found[0]
        if s.get('id'): return True
        anime = s.get('seriesType') == 'anime' or 'Anime' in (s.get('genres') or [])
        s.update({'qualityProfileId': 1, 'rootFolderPath': '/anime' if anime else '/data', 'monitored': True, 'seasonFolder': True,
                  'addOptions': {'monitor': 'firstSeason', 'searchForMissingEpisodes': True}})
        ok = post_arr('sonarr', '/series', s)
    if ok: cache.pop('films', None); cache.pop('series', None)
    return ok

def fetch_title(key):
    if key.startswith(('tmdb:', 'tvdb:')): return fetch_direct(key)
    kind = 'newmovies' if key.startswith('m') else 'newshows'
    item = next((x for x in cached(kind, 24 * 3600, new_movies if kind == 'newmovies' else new_shows) if x['key'] == key), None)
    if not item: return False
    if kind == 'newmovies':
        m = arr('radarr', '/movie/lookup/tmdb?tmdbId=%d' % int(key[1:]))
        if m.get('id'): return True
        anime = 'Animation' in (m.get('genres') or []) and (m.get('originalLanguage') or {}).get('name') == 'Japanese'
        m.update({'qualityProfileId': 1, 'rootFolderPath': '/anime' if anime else '/data', 'monitored': True, 'addOptions': {'searchForMovie': True}})
        ok = post_arr('radarr', '/movie', m)
    else:
        if not item.get('tvdb'): return False
        found = arr('sonarr', '/series/lookup?term=tvdb%%3A%d' % item['tvdb'])
        if not found: return False
        s = found[0]
        if s.get('id'): return True
        anime = s.get('seriesType') == 'anime' or 'Anime' in (s.get('genres') or [])
        s.update({'qualityProfileId': 1, 'rootFolderPath': '/anime' if anime else '/data', 'monitored': True, 'seasonFolder': True,
                  'addOptions': {'monitor': 'firstSeason', 'searchForMissingEpisodes': True}})
        ok = post_arr('sonarr', '/series', s)
    if ok:
        item_list = cache[kind][1]
        item_list[:] = [x for x in item_list if x['key'] != key]
        cache.pop('films', None)
    return ok

# Settings, search, history
DEFAULTS = {'nightFrom': 23, 'nightTo': 7, 'nightIdle': 5, 'cacheWarn': 85, 'diskWarn': 48, 'cpuWarn': 90, 'dark': 0, 'bright': 100, 'restArt': 1}
LIMITS = {'nightFrom': (0, 23), 'nightTo': (0, 23), 'nightIdle': (1, 60), 'cacheWarn': (50, 99), 'diskWarn': (35, 65), 'cpuWarn': (60, 100), 'dark': (0, 1), 'bright': (40, 100), 'restArt': (0, 1)}

def settings():
    try: saved = json.loads((DATA / 'settings.json').read_text())
    except Exception: saved = {}
    return {k: saved.get(k, v) for k, v in DEFAULTS.items()}

def set_setting(spec):
    key, _, value = str(spec).partition('=')
    if key not in LIMITS or not value.lstrip('-').isdigit(): return False
    s = settings(); lo, hi = LIMITS[key]; s[key] = max(lo, min(hi, int(value)))
    (DATA / 'settings.json').write_text(json.dumps(s))
    with lock:
        if state.get('data'): state['data']['settings'] = settings()
    return True

def search(q):
    q = q.strip().lower()[:40]
    if len(q) < 2: return {'items': []}
    have_m = cached('films', 900, lambda: arr('radarr', '/movie'))
    have_s = cached('series', 900, lambda: arr('sonarr', '/series'))
    hit = lambda x: q in str(x.get('title', '')).lower() or q in str(x.get('originalTitle', '')).lower()
    items = [{'type': 'movie', 'id': m['id'], 'title': m.get('title', ''), 'year': m.get('year'), 'have': bool(m.get('hasFile'))} for m in have_m if hit(m)]
    items += [{'type': 'series', 'id': s['id'], 'title': s.get('title', ''), 'year': s.get('year'), 'have': bool((s.get('statistics') or {}).get('episodeFileCount'))} for s in have_s if hit(s)]
    items.sort(key=lambda x: (not x['title'].lower().startswith(q), x['title'].lower()))
    items = items[:12]
    remote = lambda x: str(x.get('remotePoster') or '').replace('/original/', '/w500/')
    term = urllib.parse.quote(q)
    groups = []
    for app, path, kind, ident, prefix in (('radarr', '/movie/lookup?term=', 'movie', 'tmdbId', 'tmdb:'), ('sonarr', '/series/lookup?term=', 'series', 'tvdbId', 'tvdb:')):
        try: found = arr(app, path + term)
        except Exception: found = []
        groups.append([{'type': kind, 'key': prefix + str(x[ident]), 'title': x.get('title', ''), 'year': x.get('year'), 'poster': remote(x), 'have': False}
                       for x in found if not x.get('id') and x.get(ident) and remote(x)][:9])
    mixed = [g[n] for n in range(9) for g in groups if n < len(g)]
    keep = max(6 - min(3, len(mixed)), 0)
    local = items
    first = local[:keep]
    first += mixed[:6 - len(first)]
    rest = [x for x in local + mixed if x not in first]
    return {'items': first + rest[:12]}

def lookup_detail(key):
    """Overview of a title that is not in the library yet."""
    prefix, _, num = str(key).partition(':')
    if prefix not in ('tmdb', 'tvdb') or not num.isdigit(): return None
    img = lambda x, t: next((i.get('remoteUrl') for i in x.get('images', []) if i.get('coverType') == t), None)
    if prefix == 'tmdb':
        m = arr('radarr', '/movie/lookup/tmdb?tmdbId=%s' % num); r = m.get('ratings') or {}
        return {'kind': 'movie', 'title': m.get('title'), 'original': m.get('originalTitle'), 'year': m.get('year'), 'runtime': m.get('runtime'),
                'genres': m.get('genres', [])[:3], 'rating': (r.get('imdb') or {}).get('value') or (r.get('tmdb') or {}).get('value'),
                'overview': m.get('overview', ''), 'collection': (m.get('collection') or {}).get('title'), 'studio': m.get('studio'),
                'poster': img(m, 'poster') or m.get('remotePoster'), 'fanart': img(m, 'fanart'), 'have': bool(m.get('id'))}
    found = arr('sonarr', '/series/lookup?term=tvdb%%3A%s' % num)
    if not found: return None
    s = found[0]
    seasons = {x['seasonNumber']: 0 for x in s.get('seasons', []) if x.get('seasonNumber', 0) > 0}
    try:
        ua = {'User-Agent': 'dashboard/1.0'}
        show = jget('https://api.tvmaze.com/lookup/shows?thetvdb=%s' % num, ua)
        for e in jget('https://api.tvmaze.com/shows/%d/episodes' % show['id'], ua):
            if e.get('season') in seasons: seasons[e['season']] += 1
    except Exception: pass
    return {'kind': 'series', 'title': s.get('title'), 'year': s.get('year'), 'first': s.get('firstAired'), 'last': s.get('lastAired'), 'status': s.get('status'),
            'network': s.get('network'), 'runtime': s.get('runtime'), 'genres': s.get('genres', [])[:3], 'rating': (s.get('ratings') or {}).get('value'),
            'overview': s.get('overview', ''), 'seasons': [{'n': n, 'all': c} for n, c in sorted(seasons.items())],
            'poster': img(s, 'poster') or s.get('remotePoster'), 'fanart': img(s, 'fanart'), 'have': bool(s.get('id'))}

def timeline():
    out = []
    for app, extra, name in (('radarr', '&includeMovie=true', 'movie'), ('sonarr', '&includeSeries=true&includeEpisode=true', 'series')):
        h = arr(app, '/history?pageSize=80&sortKey=date&sortDirection=descending' + extra)
        for r in h.get('records', []):
            ev = r.get('eventType')
            if ev not in ('downloadFolderImported', 'downloadFailed', 'grabbed'): continue
            m = r.get(name) or {}; e = r.get('episode') or {}
            title = m.get('title') or r.get('sourceTitle', '')
            if name == 'series' and e: title += ' · S%02dE%02d' % (e.get('seasonNumber', 0), e.get('episodeNumber', 0))
            out.append({'app': app, 'id': m.get('id'), 'title': title, 'event': ev, 'date': r.get('date')})
    out.sort(key=lambda x: x['date'] or '', reverse=True)
    seen, res = set(), []
    for x in out:
        k = (x['title'], x['event'])
        if k not in seen: seen.add(k); res.append(x)
    return {'items': res[:40]}

def action(what, name):
    if what == 'rescan': return rescan()
    if what == 'indexers': return test_indexers()
    if what == 'trim': return trim()
    if what == 'trimplan': return trim_plan(name)
    if what == 'log':
        print(time.strftime('%F %T'), 'touch', str(name)[:80], flush=True); return True
    if what == 'shutdown': return on_host('shutdown', '/usr/local/sbin/powerdown')
    if what == 'reboot': return on_host('reboot', '/usr/local/sbin/powerdown', '-r')
    if what == 'get': return fetch_title(str(name or ''))
    if what == 'set': return set_setting(name)
    if what == 'missing': return search_missing(str(name or ''))
    if what in ('pause', 'resume'): return bool(jget('%s/api?apikey=%s&output=json&mode=' % SAB + what).get('status'))
    if what == 'osupdate': return os_update()
    if what == 'check': return on_host('check', CHECK, 'check', 'nonotify')
    if what in ('stop', 'start', 'restart'):
        if name in SELF or name not in [c['name'] for c in docker_list()['items']] or busy(): return False
        st, _ = dk('POST', '/containers/%s/%s%s' % (urllib.parse.quote(name), what, '' if what == 'start' else '?t=30'))
        return st in (204, 304)
    if what in ('update', 'updateall'):
        cache.pop('updates', None)
        names = [c['name'] for c in docker_list()['items'] if c['can'] and (what == 'updateall' or c['name'] == name)]
        if not names: return False
        return on_host('*' if what == 'updateall' else name, UPDATE, '*'.join(names))
    return False

# Upcoming, random movie, downloads
def calendar():
    now = time.time(); day = lambda o: time.strftime('%Y-%m-%d', time.gmtime(now + o * 86400))
    q = '/calendar?start=%s&end=%s' % (day(0), day(21))
    shows = [{'id': e.get('seriesId'), 'title': (e.get('series') or {}).get('title', ''), 'code': 'S%02dE%02d' % (e.get('seasonNumber', 0), e.get('episodeNumber', 0)),
              'name': '' if e.get('title') == 'TBA' else e.get('title', ''), 'date': e.get('airDateUtc'), 'have': bool(e.get('hasFile'))} for e in arr('sonarr', q + '&includeSeries=true')]
    movies = []
    for m in arr('radarr', '/calendar?start=%s&end=%s' % (day(0), day(120))):
        dates = sorted(d for d in (m.get('digitalRelease'), m.get('physicalRelease'), m.get('inCinemas')) if d and d[:10] >= day(0))
        if dates and not m.get('hasFile'): movies.append({'id': m['id'], 'title': m.get('title', ''), 'year': m.get('year'), 'date': dates[0]})
    return {'shows': sorted(shows, key=lambda x: x['date'] or '')[:12], 'movies': sorted(movies, key=lambda x: x['date'])[:6]}

def kurz(t, n):
    return t if len(t) <= n else t[:n].rsplit(' ', 1)[0] + ' …'

GENRES = {'action': ('Action', 'Adventure'), 'comedy': ('Comedy',), 'family': ('Family', 'Animation'), 'horror': ('Horror',), 'thriller': ('Thriller', 'Crime'), 'scifi': ('Science Fiction', 'Fantasy')}

def random_movie(genre, short, skip):
    films = [m for m in cached('films', 900, lambda: arr('radarr', '/movie')) if m.get('hasFile')]
    if genre in GENRES: films = [m for m in films if set(GENRES[genre]) & set(m.get('genres') or [])]
    if short: films = [m for m in films if 0 < (m.get('runtime') or 0) <= 110]
    pool = [m for m in films if m['id'] != skip] or films
    if not pool: return {'movie': None, 'count': 0}
    m = random.choice(pool); r = m.get('ratings') or {}
    return {'count': len(films), 'movie': {'id': m['id'], 'title': m.get('title', ''), 'year': m.get('year'), 'runtime': m.get('runtime'), 'genres': (m.get('genres') or [])[:3],
            'rating': round((r.get('tmdb') or {}).get('value') or 0, 1), 'overview': kurz(m.get('overview', ''), 420)}}

def downloads_full():
    q = jget('%s/api?apikey=%s&output=json&mode=queue' % SAB)['queue']
    return {'paused': bool(q.get('paused')), 'speed': q.get('speed', ''), 'left': q.get('timeleft', ''), 'count': int(q.get('noofslots') or 0), 'status': q.get('status', ''),
            'items': [{'name': i.get('filename', '')[:80], 'pct': int(float(i.get('percentage') or 0)), 'left': i.get('timeleft', ''), 'size': i.get('size', ''), 'status': i.get('status', '')} for i in q.get('slots', [])[:6]]}

# Suggestions for missing titles: movies from Radarr's discover list, series from TVmaze
TVG = {'action': ('Action', 'Adventure'), 'comedy': ('Comedy',), 'family': ('Family', 'Children', 'Anime'), 'horror': ('Horror',), 'thriller': ('Thriller', 'Crime'), 'scifi': ('Science-Fiction', 'Fantasy')}

def taste():
    """How often each genre appears in your own collection (0..1)."""
    c = {}
    for x in [m for m in arr('radarr', '/movie') if m.get('hasFile')] + arr('sonarr', '/series'):
        for g in x.get('genres') or []:
            g = g.replace('Science-Fiction', 'Science Fiction'); c[g] = c.get(g, 0) + 1
    top = max(c.values() or [1])
    return {g: n / top for g, n in c.items()}

def new_movies():
    base, key = E('RADARR_URL', '').rstrip('/'), E('RADARR_KEY', '')
    out = []
    for m in jget(base + '/api/v3/importlist/movie?includeRecommendations=true&includePopular=true', {'X-Api-Key': key}, 90):
        if m.get('isExisting') or m.get('isExcluded') or not m.get('remotePoster') or not (m.get('isRecommendation') or m.get('isPopular')): continue
        r = (m.get('ratings') or {}).get('tmdb') or {}
        fan = next((i.get('remoteUrl') for i in m.get('images') or [] if i.get('coverType') == 'fanart'), None)
        out.append({'type': 'movie', 'key': 'm%s' % m.get('tmdbId'), 'title': m.get('title', ''), 'year': m.get('year'), 'runtime': m.get('runtime'), 'genres': m.get('genres') or [],
                    'rating': round(r.get('value') or 0, 1), 'overview': m.get('overview') or '', 'poster': m['remotePoster'].replace('/original/', '/w500/'),
                    'fanart': fan.replace('/original/', '/w1280/') if fan else None, 'mine': bool(m.get('isRecommendation'))})
    return out

def new_shows():
    have = {x.get('tvdbId') for x in arr('sonarr', '/series')}
    imdb = {x.get('imdbId') for x in arr('sonarr', '/series') if x.get('imdbId')}
    names = {str(x.get('title', '')).lower() for x in arr('sonarr', '/series')}
    out = []
    for page in range(8):
        req = urllib.request.Request('https://api.tvmaze.com/shows?page=%d' % page, headers={'User-Agent': 'dashboard/1.0'})
        with urllib.request.urlopen(req, timeout=15) as r: shows = json.load(r)
        for s in shows:
            rating = (s.get('rating') or {}).get('average') or 0
            if rating < 7.5 or (s.get('weight') or 0) < 85 or s.get('language') not in ('English', 'German') or not s.get('image'): continue
            if (s.get('externals') or {}).get('thetvdb') in have or (s.get('externals') or {}).get('imdb') in imdb or s.get('name', '').lower() in names: continue
            summary = re.sub('<[^>]+>', '', s.get('summary') or '')
            out.append({'type': 'tv', 'tvdb': (s.get('externals') or {}).get('thetvdb'), 'key': 't%s' % s['id'], 'title': s.get('name', ''), 'year': int(str(s.get('premiered') or '0')[:4] or 0) or None, 'runtime': s.get('averageRuntime'),
                        'genres': s.get('genres') or [], 'rating': round(rating, 1), 'overview': html.unescape(summary), 'poster': s['image'].get('original'), 'fanart': None, 'mine': False})
    return out

def season_count(key):
    """Seasons and already aired episodes of a series (TVmaze, without specials)."""
    today = time.strftime('%Y-%m-%d')
    eps = jget('https://api.tvmaze.com/shows/%d/episodes' % int(key[1:]), {'User-Agent': 'dashboard/1.0'})
    aired = [e for e in eps if e.get('airdate') and e['airdate'] <= today]
    return {'seasons': len({e['season'] for e in aired}), 'episodes': len(aired)}

def discover(kind, genre, short, skip):
    pool = []
    if kind != 'tv': pool += cached('newmovies', 6 * 3600, new_movies)
    if kind != 'movie': pool += cached('newshows', 24 * 3600, new_shows)
    if genre in GENRES: pool = [x for x in pool if set((GENRES if x['type'] == 'movie' else TVG)[genre]) & set(x['genres'])]
    if short: pool = [x for x in pool if 0 < (x['runtime'] or 0) <= (110 if x['type'] == 'movie' else 35)]
    count = len(pool); pool = [x for x in pool if x['key'] != skip] or pool
    if not pool: return {'item': None, 'count': 0}
    t = cached('taste', 3600, taste)
    def score(x):
        g = [t.get(n.replace('Science-Fiction', 'Science Fiction'), 0) for n in x['genres']]
        return (0.1 + (sum(g) / len(g) if g else 0)) ** 2 * (x['rating'] or 5) ** 2 * (1.6 if x['mine'] else 1)
    pick = dict(random.choices(pool, weights=[score(x) for x in pool])[0])
    pick['overview'] = kurz(pick['overview'], 360); pick['genres'] = pick['genres'][:3]
    if pick['type'] == 'tv':
        try: pick.update(cached('eps' + pick['key'], 24 * 3600, lambda: season_count(pick['key'])))
        except Exception: pass
    return {'item': pick, 'count': count}

def warm():
    time.sleep(20)
    for k in ('movie', 'tv'):
        try: discover(k, '', False, '')
        except Exception: pass
    while True:  # refresh the HEVC share in the background so the storage view is ready at once
        try: cache['videohevc'] = (time.time(), video_hevc())
        except Exception: pass
        time.sleep(3000)

# Control centre and statistics
WORK = E('HEVC_DIR', '/mnt/user/appdata/claude-maintenance/work/hevc')
APPS = (('Radarr', 'RADARR', 'v3'), ('Sonarr', 'SONARR', 'v3'), ('Lidarr', 'LIDARR', 'v1'),
        ('Prowlarr', 'PROWLARR', 'v1'), ('Chaptarr', 'CHAPTARR', 'v1'))

def app_get(env, ver, path, timeout=15):
    base, key = E(env + '_URL', '').rstrip('/'), E(env + '_KEY', '')
    return jget('%s/api/%s%s' % (base, ver, path), {'X-Api-Key': key}, timeout)

def app_post(env, ver, path, body=None, timeout=60):
    base, key = E(env + '_URL', '').rstrip('/'), E(env + '_KEY', '')
    req = urllib.request.Request('%s/api/%s%s' % (base, ver, path), data=json.dumps(body or {}).encode(), headers={'X-Api-Key': key, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r: return r.status < 300

def services():
    with lock: h = state['data'].get('health')
    out = []
    for name, _, _ in APPS:
        m = [x for x in (h or []) if x['app'] == name]
        level = 'unknown' if h is None else 'ok' if not m else 'error' if any(x['type'] == 'error' for x in m) else 'warning'
        out.append({'name': name, 'level': level, 'msg': m[0]['message'][:160] if m else ''})
    for name, fn in (('SABnzbd', downloads), ('Plex', plex)):
        try: ok = fn() is not None
        except Exception: ok = False
        out.append({'name': name, 'level': 'ok' if ok else 'error', 'msg': '' if ok else 'nicht erreichbar'})
    return out

def stuck():
    items, hidden = [], 0
    for name, env, ver in APPS[:4]:
        try: q = app_get(env, ver, '/queue?pageSize=100&includeMovie=true&includeSeries=true&includeArtist=true')['records']
        except Exception: continue
        for r in q:
            if r.get('trackedDownloadState') not in ('importBlocked', 'importFailed', 'importPending') and r.get('trackedDownloadStatus') not in ('warning', 'error'): continue
            t = (r.get('movie') or r.get('series') or {}).get('title') or (r.get('artist') or {}).get('artistName') or r.get('title', '')
            why = [m for s in r.get('statusMessages') or [] for m in s.get('messages') or []]
            items.append({'app': name, 'title': str(t)[:60], 'why': str(why[0] if why else r.get('errorMessage') or r.get('status', ''))[:140]})
    return {'items': items[:5], 'count': len(items), 'hidden': hidden}

def host_text(path):
    f = host_files(path)
    return next(iter(f.values())).decode('utf-8', 'replace') if f else ''

def hevc_job():
    st, b = dk('GET', '/containers/HEVC-Convert/json')
    running = st == 200 and json.loads(b)['State']['Running']
    done, saved = 0, 0
    for line in host_text(WORK + '/done.tsv').splitlines():
        p = line.split('\t')
        if len(p) > 2 and p[1].isdigit() and p[2].isdigit(): done += 1; saved += max(0, int(p[1]) - int(p[2]))
    queue = len([x for x in host_text(WORK + '/queue.txt').splitlines() if x.strip()])
    log = host_text(WORK + '/convert.log').splitlines()
    last = next((x for x in reversed(log) if re.match(r'\d{4}-\d\d-\d\d \d\d:\d\d:\d\d (START|OK|FEHL|VERWORFEN)', x)), '')
    current = ''
    if last:
        word = last.split()[2]; title = last.rsplit('/', 1)[-1].rsplit('.', 1)[0]
        current = {'START': 'Aktuell: ' if running else 'Abgebrochen bei: ', 'OK': 'Zuletzt fertig: '}.get(word, 'Zuletzt fehlgeschlagen: ') + title
    return {'running': running, 'done': done, 'savedGB': round(saved / 1e9), 'queue': queue, 'current': current}

def center():
    q = None
    try: q = downloads_full()
    except Exception: pass
    s = cached('centerstore', 600, storage_detail)
    return {'services': services(), 'stuck': stuck(), 'hevc': cached('hevcjob', 30, hevc_job),
            'cacheFree': s.get('cacheFree'), 'cacheTotal': s.get('cacheTotal'), 'nVideos': s.get('nVideos'), 'nVideoHevc': s.get('nVideoHevc'),
            'paused': bool(q and q['paused']), 'downloads': q['count'] if q else None}

def top(stat):
    d = jget('%s/api/v2?apikey=%s&cmd=get_home_stats&time_range=30&stats_count=4&stat_id=%s' % (TAU[0], TAU[1], stat), None, 20)['response']['data']
    rows = d.get('rows', []) if isinstance(d, dict) else d[0].get('rows', []) if d else []
    return [{'title': r.get('title', ''), 'plays': r.get('total_plays', 0), 'thumb': r.get('thumb') or r.get('grandparent_thumb') or ''} for r in rows[:4]]

def latest(env, who, what, namekey):
    d = app_get(env, 'v1', '/history?pageSize=80&sortKey=date&sortDirection=descending&includeArtist=true&includeAuthor=true&includeAlbum=true&includeBook=true', 30)
    out, seen = [], set()
    for r in d.get('records', []):
        ev = str(r.get('eventType', ''))
        if 'mported' not in ev: continue
        t = (r.get(what) or {}).get('title') or r.get('sourceTitle', '')
        if t in seen: continue
        seen.add(t); out.append({'title': str(t)[:70], 'by': str((r.get(who) or {}).get(namekey, ''))[:50], 'date': r.get('date', '')})
        if len(out) == 3: break
    return out

def stats():
    out = {}
    def part(k, fn):
        try: out[k] = fn()
        except Exception: out[k] = None
    def sab():
        d = jget('%s/api?apikey=%s&output=json&mode=server_stats' % SAB, None, 20)
        days = {}
        for srv in d.get('servers', {}).values():
            for k, v in srv.get('daily', {}).items(): days[k] = days.get(k, 0) + v
        today = time.localtime()
        keys = [time.strftime('%Y-%m-%d', time.localtime(time.mktime((today.tm_year, today.tm_mon, today.tm_mday - i, 12, 0, 0, 0, 0, -1)))) for i in range(13, -1, -1)]
        return {'day': d.get('day', 0), 'week': d.get('week', 0), 'month': d.get('month', 0), 'total': d.get('total', 0), 'days': [[k, days.get(k, 0)] for k in keys]}
    part('sab', sab)
    part('movies', lambda: top('top_movies'))
    part('tv', lambda: top('top_tv'))
    part('books', lambda: latest('CHAPTARR', 'author', 'book', 'authorName'))
    part('music', lambda: latest('LIDARR', 'artist', 'album', 'artistName'))
    return out

def rescan():
    ok = 0
    for _, env, ver in APPS[:3]:
        try: ok += app_post(env, ver, '/command', {'name': 'RefreshMonitoredDownloads'})
        except Exception: pass
    return ok == 3

lastIndexers = {}

def test_indexers():
    """Tests all enabled indexers in Prowlarr and remembers the result per indexer."""
    base, key = E('PROWLARR_URL', '').rstrip('/'), E('PROWLARR_KEY', '')
    try:
        names = {i['id']: i['name'] for i in app_get('PROWLARR', 'v1', '/indexer') if i.get('enable')}
        req = urllib.request.Request(base + '/api/v1/indexer/testall', data=b'{}', headers={'X-Api-Key': key, 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=150) as r: res = json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code != 400: return False
            res = json.loads(e.read())  # 400 = at least one indexer failed
        items = []
        for x in res:
            if x.get('id') not in names: continue
            why = '; '.join(str(f.get('errorMessage', '')) for f in x.get('validationFailures') or [])
            why = re.sub(r'(https?://[^\s?]+)\?\S+', r'\1', SECRET.sub(r'\1***', why))
            items.append({'name': names[x['id']], 'ok': bool(x.get('isValid')), 'msg': why[:200]})
        lastIndexers.clear(); lastIndexers.update({'at': time.time(), 'items': sorted(items, key=lambda i: (i['ok'], i['name'].lower()))})
        return True
    except Exception: return False

def trim():
    return on_host('trim', '/bin/sh', '-c', '/sbin/fstrim /mnt/cache; /sbin/fstrim /var/lib/docker')

# Apps area: load, history, network, log, recently watched
import collections
HIST = collections.deque(maxlen=1440)

def history_sampler():
    try: HIST.extend(json.loads((DATA / 'history.json').read_text()))
    except Exception: pass
    n = 0
    while True:
        with lock: s = state['data'].get('system')
        if s:
            ram = s.get('ram') or {}
            pct = ram.get('percent') if isinstance(ram, dict) else ram
            if pct is None and isinstance(ram, dict) and ram.get('total'): pct = round(100 * ram.get('used', 0) / ram['total'])
            HIST.append([int(time.time()), s.get('cpu'), s.get('cpuTemp'), pct, s.get('hddMax')])
            n += 1
            if n % 5 == 1:
                try: (DATA / 'history.json').write_text(json.dumps(list(HIST)))
                except Exception: pass
        time.sleep(60)

def one_stat(c, out):
    try:
        st, b = dk('GET', '/containers/%s/stats?stream=false' % c['Id'])
        d = json.loads(b); cp, pr, m = d['cpu_stats'], d['precpu_stats'], d['memory_stats']
        sysd = cp.get('system_cpu_usage', 0) - pr.get('system_cpu_usage', 0)
        used = cp['cpu_usage']['total_usage'] - pr['cpu_usage']['total_usage']
        cpu = 100.0 * used / sysd if sysd > 0 else 0
        mem = max(0, m.get('usage', 0) - m.get('stats', {}).get('inactive_file', 0))
        out.append({'name': c['Names'][0][1:], 'cpu': round(cpu, 1), 'mem': mem})
    except Exception: pass

def app_top():
    st, b = dk('GET', '/containers/json')
    out = []
    ts = [threading.Thread(target=one_stat, args=(c, out)) for c in json.loads(b) if not (c.get('Labels') or {}).get('dashboard.helper')]
    for t in ts: t.start()
    for t in ts: t.join(25)
    return {'cpu': sorted(out, key=lambda x: -x['cpu'])[:8], 'mem': sorted(out, key=lambda x: -x['mem'])[:8], 'count': len(out)}

def ping(host, port):
    t = time.time()
    try:
        socket.create_connection((host, port), 3).close()
        return round((time.time() - t) * 1000, 1)
    except Exception: return None

ROUTER = os.environ.get('ROUTER_IP', '192.168.178.1')

def fritz(control, service, action):
    """Queries the FRITZ!Box via UPnP (without login)."""
    ns = 'urn:schemas-upnp-org:service:%s:1' % service
    body = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:%s xmlns:u="%s"/></s:Body></s:Envelope>') % (action, ns)
    req = urllib.request.Request('http://%s:49000/igdupnp/control/%s' % (ROUTER, control), body.encode(),
                                 {'Content-Type': 'text/xml; charset="utf-8"', 'SOAPAction': '%s#%s' % (ns, action)})
    with urllib.request.urlopen(req, timeout=4) as r:
        return dict(re.findall(r'<New(\w+)>([^<]*)<', r.read().decode('utf-8', 'replace')))

def run_in(container, script):
    """Runs a read-only command in a running container; '' if that is not possible."""
    try:
        st, b = dk('POST', '/containers/%s/exec' % container, {'Cmd': ['sh', '-c', script], 'AttachStdout': True, 'Tty': True})
        if st != 201: return ''
        st, b = dk('POST', '/exec/%s/start' % json.loads(b)['Id'], {'Detach': False, 'Tty': True})
        return b.decode('utf-8', 'replace').replace('\r', '') if st == 200 else ''
    except Exception: return ''

def nic_bytes(text, name):
    m = re.search(r'^\s*%s:\s*(.*)$' % name, text, re.M)
    if not m: return None
    f = m.group(1).split()
    return int(f[0]), int(f[8])

def app_net():
    wan = {}
    try:
        for c in (('WANCommonIFC1', 'WANCommonInterfaceConfig', 'GetCommonLinkProperties'), ('WANCommonIFC1', 'WANCommonInterfaceConfig', 'GetAddonInfos'),
                  ('WANIPConn1', 'WANIPConnection', 'GetStatusInfo'), ('WANIPConn1', 'WANIPConnection', 'GetExternalIPAddress')):
            wan.update(fritz(*c))
    except Exception: pass
    num = lambda k: int(wan[k]) if wan.get(k, '').isdigit() else None
    inet = {'ok': wan.get('ConnectionStatus') == 'Connected', 'reachable': bool(wan), 'type': wan.get('WANAccessType', ''),
            'since': num('Uptime'), 'ip': wan.get('ExternalIPAddress', ''), 'dns': [wan[k] for k in ('DNSServer1', 'DNSServer2') if wan.get(k)],
            'ping': ping('1.1.1.1', 443), 'down': num('ByteReceiveRate'), 'up': num('ByteSendRate'),
            'maxDown': num('Layer1DownstreamMaxBitRate'), 'maxUp': num('Layer1UpstreamMaxBitRate'),
            'totalDown': num('X_AVM_DE_TotalBytesReceived64'), 'totalUp': num('X_AVM_DE_TotalBytesSent64')}
    # The display runs in the server's network, so the real network cards are visible there
    raw = run_in('dashboard-kiosk', 'cat /proc/net/dev; sleep 1; echo ===; cat /proc/net/dev; echo ===; cat /sys/class/net/bond0/speed').split('===')
    server = {'ip': os.environ.get('SERVER_IP', ''), 'gateway': ROUTER, 'link': None, 'down': None, 'up': None}
    if len(raw) == 3:
        a, b = nic_bytes(raw[0], 'bond0'), nic_bytes(raw[1], 'bond0')
        if a and b: server.update(down=b[0] - a[0], up=b[1] - a[1])
        if raw[2].strip().isdigit(): server['link'] = int(raw[2].strip())
    vpn = []
    for name, container, nic in (('SABnzbd', 'binhex-sabnzbdvpn', 'wg0'), ('qBittorrent', 'binhex-qbittorrentvpn', 'tun0')):
        got = nic_bytes(run_in(container, 'cat /proc/net/dev'), nic)
        vpn.append({'name': name, 'ok': got is not None, 'down': got[0] if got else None, 'up': got[1] if got else None,
                    'type': 'WireGuard' if nic == 'wg0' else 'OpenVPN', **(vpn_place(container, nic) if got else {})})
    return {'inet': inet, 'server': server, 'vpn': vpn}

VPN_CITIES = {'ams': 'Amsterdam', 'ber': 'Berlin', 'cdg': 'Paris', 'fra': 'Frankfurt', 'prg': 'Prag', 'waw': 'Warschau', 'zrh': 'Zürich'}

def vpn_place(container, nic):
    """Active server according to the container's settings/log. A location is only named if the server name reveals it."""
    log = '/config/supervisord.log'
    if nic == 'wg0':  # read only the server line, the file also contains the private key
        line = run_in(container, "grep -i '^ *Endpoint' /config/wireguard/wg0.conf | head -1")
        m = re.search(r'=\s*([^:\s]+):\d+', line)
    else:
        line = run_in(container, "grep -a 'Peer Connection Initiated' %s | tail -1" % log)
        m = re.search(r'\[([a-z0-9.-]+)\] Peer Connection', line)
    host = m.group(1) if m else ''
    name = re.match(r'([a-z]{3})-\d+', host)
    ip = re.findall(r'external IP address (\d+\.\d+\.\d+\.\d+)', run_in(container, "grep -a 'external IP address' %s | tail -1" % log))
    return {'city': VPN_CITIES.get(name.group(1), '') if name else '', 'host': host.split('.vpn.')[0], 'exit': ip[-1] if ip else ''}

SECRET = re.compile(r'(?i)((?:api_?key|token|passw(?:or)?d|passkey|secret|\br)=)[^&\s"\']+')

def app_log():
    out = []
    for name, env, ver in APPS:
        try:
            for r in app_get(env, ver, '/log?page=1&pageSize=8&level=error&sortKey=time&sortDirection=descending', 10).get('records', []):
                msg = SECRET.sub(r'\1***', str(r.get('message', '')))
                out.append({'app': name, 'time': r.get('time', ''), 'msg': re.sub(r'(https?://[^\s?]+)\?\S+', r'\1', msg)[:260]})
        except Exception: pass
    return {'items': sorted(out, key=lambda x: x['time'], reverse=True)[:30]}

def app_watched():
    d = jget('%s/api/v2?apikey=%s&cmd=get_history&length=14' % TAU, None, 20)['response']['data']['data']
    return {'items': [{'title': r.get('full_title', ''), 'user': r.get('friendly_name', ''), 'date': int(r.get('date') or 0), 'pct': int(r.get('percent_complete') or 0),
                       'thumb': r.get('thumb', ''), 'player': r.get('player', '')} for r in d]}

# TRIM schedule: the same setting as in Unraid under Settings > Scheduler > TRIM
TRIM_PLAN = {1: ('2', '3'), 3: ('1', '*/8'), 4: ('1', '*/6'), 6: ('1', '*/4'), 12: ('1', '*/2')}

def app_trim():
    f = host_files('/boot/config/plugins/dynamix/ssd-trim.cron')
    line = next((l for l in next(iter(f.values()), b'').decode().splitlines() if 'ssd_trim' in l), '')
    hour = (line.split() + ['', ''])[1]
    per = next((n for n, (m, h) in TRIM_PLAN.items() if h == hour or (n == 1 and hour.isdigit())), 0)
    return {'per': per, 'free': center().get('cacheFree'), 'running': busy() == 'trim'}

def trim_plan(name):
    if not str(name).isdigit() or int(name) not in TRIM_PLAN: return False
    mode, hour = TRIM_PLAN[int(name)]
    script = ('cd /boot/config/plugins/dynamix && cp dynamix.cfg dynamix.cfg.bak-dashboard && cp ssd-trim.cron ssd-trim.cron.bak-dashboard; '
              'sed -i \'/^\\[ssd\\]/,/^\\[[a-rt-z]/{s#^hour=.*#hour="%s"#;s#^mode=.*#mode="%s"#;s#^min=.*#min="0"#}\' dynamix.cfg && '
              'printf "# Generated TRIM schedule:\\n0 %s * * * /usr/local/emhttp/plugins/dynamix/scripts/ssd_trim cron|logger &> /dev/null\\n" > ssd-trim.cron && '
              '/usr/local/sbin/update_cron') % (hour, mode, hour)
    name = HELPER + '-plan'
    dk('DELETE', '/containers/%s?force=1' % name)
    st, _ = dk('POST', '/containers/create?name=' + name, {'Image': 'dashboard:latest', 'Labels': {'dashboard.helper': '1'},
               'Cmd': ['nsenter', '-t', '1', '-m', '-u', '-i', '-n', '-p', '--', '/bin/sh', '-c', script],
               'HostConfig': {'Privileged': True, 'PidMode': 'host', 'NetworkMode': 'none'}})
    ok = st == 201 and dk('POST', '/containers/%s/start' % name)[0] == 204
    if ok:
        st, b = dk('POST', '/containers/%s/wait' % name)
        ok = st == 200 and json.loads(b).get('StatusCode') == 0
    dk('DELETE', '/containers/%s?force=1' % name)
    cache.pop('app-trim', None)
    return ok

APPDATA = {'trim': (5, app_trim), 'top': (10, app_top), 'net': (4, app_net), 'log': (60, app_log), 'watched': (60, app_watched)}

def app_data(name):
    if name == 'indexers': return lastIndexers or {'items': []}
    if name == 'history': return {'items': list(HIST)[::max(1, len(HIST) // 240)]}
    ttl, fn = APPDATA[name]
    return cached('app-' + name, ttl, fn)

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, ctype, body, extra=None):
        self.send_response(code); self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(body)))
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        p = urllib.parse.urlsplit(self.path).path
        try:
            if p in ('/', '/index.html'): self.send(200, 'text/html; charset=utf-8', INDEX, {'Cache-Control': 'no-cache'})
            elif p == '/api/data':
                with lock: d = state['data']
                d = dict(d, uptime=int(float(read('/proc/uptime', '0').split()[0])))
                self.send(200, 'application/json', json.dumps(d).encode(), {'Cache-Control': 'no-store'})
            elif p.startswith('/poster/'):
                parts = p.split('/')
                if len(parts) != 4 or parts[2] not in SRC or not parts[3].isdigit(): self.send(404, 'text/plain', b'nicht gefunden'); return
                self.send(200, 'image/jpeg', poster(parts[2], int(parts[3])), {'Cache-Control': 'max-age=3600'})
            elif p == '/plexposter':
                img = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('img', [''])[0]
                if not img.startswith('/library/'): self.send(404, 'text/plain', b'nicht gefunden'); return
                body = get('%s/api/v2?apikey=%s&cmd=pms_image_proxy&width=190&height=282&fallback=poster&img=%s' % (TAU[0], TAU[1], urllib.parse.quote(img)))
                self.send(200, 'image/jpeg', body, {'Cache-Control': 'max-age=600'})
            elif p.startswith('/fanart/'):
                parts = p.split('/')
                if len(parts) != 4 or parts[2] not in SRC or not parts[3].isdigit(): self.send(404, 'text/plain', b'nicht gefunden'); return
                self.send(200, 'image/jpeg', fanart(parts[2], int(parts[3])), {'Cache-Control': 'max-age=3600'})
            elif p.startswith('/api/season/'):
                parts = p.split('/')
                if len(parts) != 5 or not (parts[3].isdigit() and parts[4].isdigit()): self.send(404, 'text/plain', b'nicht gefunden'); return
                self.send(200, 'application/json', json.dumps(season_detail(int(parts[3]), int(parts[4]))).encode(), {'Cache-Control': 'no-store'})
            elif p.startswith('/api/detail/'):
                parts = p.split('/')
                kind = parts[3] if len(parts) > 3 else ''
                ident = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
                if kind not in ('movie', 'series', 'storage', 'cpu') or (kind in ('movie', 'series') and not ident): self.send(404, 'text/plain', b'nicht gefunden'); return
                self.send(200, 'application/json', json.dumps(cpu_detail() if kind == 'cpu' else detail(kind, ident)).encode(), {'Cache-Control': 'no-store'})
            elif p == '/api/calendar': self.send(200, 'application/json', json.dumps(cached('calendar', 600, calendar)).encode(), {'Cache-Control': 'no-store'})
            elif p == '/api/downloads': self.send(200, 'application/json', json.dumps(downloads_full()).encode(), {'Cache-Control': 'no-store'})
            elif p == '/api/search': self.send(200, 'application/json', json.dumps(search(urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('q', [''])[0])).encode(), {'Cache-Control': 'no-store'})
            elif p == '/api/lookup': self.send(200, 'application/json', json.dumps(lookup_detail(urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('key', [''])[0])).encode(), {'Cache-Control': 'no-store'})
            elif p.startswith('/api/app/'): self.send(200, 'application/json', json.dumps(app_data(p[9:])).encode(), {'Cache-Control': 'no-store'})
            elif p == '/api/center': self.send(200, 'application/json', json.dumps(center()).encode(), {'Cache-Control': 'no-store'})
            elif p == '/api/stats': self.send(200, 'application/json', json.dumps(cached('stats', 300, stats)).encode(), {'Cache-Control': 'no-store'})
            elif p == '/api/timeline': self.send(200, 'application/json', json.dumps(timeline()).encode(), {'Cache-Control': 'no-store'})
            elif p == '/api/discover':
                a = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query); g = lambda k: a.get(k, [''])[0]
                self.send(200, 'application/json', json.dumps(discover(g('type'), g('genre'), g('short') == '1', g('skip'))).encode(), {'Cache-Control': 'no-store'})
            elif p == '/api/random':
                a = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query); g = lambda k: a.get(k, [''])[0]
                self.send(200, 'application/json', json.dumps(random_movie(g('genre'), g('short') == '1', int(g('skip')) if g('skip').isdigit() else 0)).encode(), {'Cache-Control': 'no-store'})
            elif p == '/api/unraid/job': self.send(200, 'application/json', json.dumps(os_job()).encode(), {'Cache-Control': 'no-store'})
            elif p == '/api/unraid/changelog':
                v = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('v', [''])[0]
                self.send(200, 'application/json', json.dumps(unraid_changelog(v)).encode(), {'Cache-Control': 'no-store'})
            elif p == '/api/docker': self.send(200, 'application/json', json.dumps(docker_list()).encode(), {'Cache-Control': 'no-store'})
            elif p.startswith('/api/dicon/'):
                img = icon(urllib.parse.unquote(p[11:]))
                if img: self.send(200, 'image/png', img, {'Cache-Control': 'max-age=3600'})
                else: self.send(404, 'text/plain', b'kein Bild')
            elif p == '/health': self.send(200, 'text/plain', b'ok')
            else: self.send(404, 'text/plain', b'nicht gefunden')
        except Exception: self.send(502, 'text/plain', b'Quelle nicht erreichbar')

    def do_POST(self):
        try:
            if urllib.parse.urlsplit(self.path).path != '/api/action': self.send(404, 'text/plain', b'nicht gefunden'); return
            if not ACTION_KEY or not hmac.compare_digest(self.headers.get('X-Key', ''), ACTION_KEY): self.send(403, 'text/plain', b'nur am Kassenmonitor'); return
            d = json.loads(self.rfile.read(min(int(self.headers.get('Content-Length', 0)), 2000)) or b'{}')
            ok = action(d.get('action'), d.get('name'))
            if d.get('action') != 'log': print(time.strftime('%F %T'), 'aktion', str(d.get('action'))[:20], 'ok' if ok else 'abgelehnt', flush=True)
            self.send(200 if ok else 409, 'application/json', json.dumps({'ok': ok}).encode())
        except Exception: self.send(502, 'text/plain', b'Fehler')

if __name__ == '__main__':
    DATA.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=cpu_sampler, daemon=True).start()
    threading.Thread(target=warm, daemon=True).start()
    threading.Thread(target=history_sampler, daemon=True).start()
    ThreadingHTTPServer(('0.0.0.0', int(E('PORT', '8080'))), H).serve_forever()
