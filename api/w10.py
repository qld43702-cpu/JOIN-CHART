# ============================================================
#  10분 W — 관리자(users/{uid}.role == "admin") 전용. 아무것도 저장하지 않는다.
#  GET  /api/w10                      → 지금의 거래대금 상위 TOPN 종목(코스피 + 코스닥 합친 순위, 보통주) — 네이버 시가총액 목록
#                                       정규장 시간(한국 평일, 늦게 여는 날 표를 따른다)이 아니면 closed 만 돌려준다.
#  POST /api/w10 {top:1, keep:[종목코드…]} → GET 과 같고, keep 의 종목이 상위에서 빠졌으면 그 현재가를 px 에 같이 돌려준다
#  POST /api/w10 {bars:[종목코드…]}    → 종목마다 오늘 정규장의 완성된 10분봉 [[봉이 끝난 시각 HHMM, 종가]…] — 네이버 10분봉(안 되면 네이버 1분봉을 묶는다), 한 번에 TOPN 종목
#  LS 는 부르지 않는다(네이버만).
#  W 계산은 화면(admin.html)에서 한다 — 되돌림 크기를 화면에서 바꿀 수 있게.
# ============================================================
import os, sys, re, json, time, collections, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from http.server import BaseHTTPRequestHandler
from concurrent.futures import ThreadPoolExecutor
import _auth
import admin as AD

TOPN = 100          # 거래대금 상위 종목 수
T_OPEN = '0900'; T_CLOSE = '1530'
_CODE = re.compile(r'^[0-9A-Z]{6}$')
_MEET = {}          # 날짜 → 녹색선 만남 그 날짜 목록의 종목코드 (이 서버가 살아 있는 동안만)

def _kst(): return _auth.now().astimezone(_auth._KST)

def _open_at(n): return AD._LATE_OPEN.get(n.strftime("%Y%m%d"), T_OPEN)

def _closed(n): return n.weekday() >= 5 or not (_open_at(n) <= n.strftime("%H%M") <= T_CLOSE)

def _num(s):
    try: return float(str(s).replace(',', ''))
    except Exception: return None

def _keep(x):
    """보통주만 (green.py 의 keep 과 같은 기준): ETF·ETN·스팩·우선주·상장 펀드를 뺀다"""
    c = str(x.get('itemCode') or ''); nm = str(x.get('stockName') or '')
    if x.get('stockEndType') != 'stock' or not _CODE.match(c): return False
    if '스팩' in nm or '기업인수목적' in nm or 'X클래스' in nm: return False
    return c[-1] == '0'

def _page(m, p):
    rq = urllib.request.Request(f'https://m.stock.naver.com/api/stocks/marketValue/{m}?page={p}&pageSize=100',
                                headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://m.stock.naver.com/'})
    for a in range(3):
        try:
            with urllib.request.urlopen(rq, timeout=6) as r: return json.loads(r.read().decode('utf-8'))
        except Exception:
            if a == 2: raise
            time.sleep(0.4)

def _meet_codes():
    """녹색선 만남 가장 최근 목록의 종목코드 (읽기만)"""
    db = _auth.db()
    d = db.collection('meet_meta').document('dates').get()
    dates = sorted((d.to_dict() or {}).get('list') or []) if d.exists else []
    if not dates: return '', []
    day = dates[-1]
    if day not in _MEET:
        s = db.collection('meet_days').document(day).get()
        _MEET.clear(); _MEET[day] = sorted({str(r.get('code')) for r in ((s.to_dict() or {}).get('rows') or [])})
    return day, _MEET[day]

def rank(keep=()):
    """keep = 상위에서 빠졌어도 현재가를 같이 돌려줄 종목(화면이 이미 보여 주고 있는 종목)"""
    n = _kst()
    out = {'at': n.strftime("%H:%M:%S"), 'today': n.strftime("%Y%m%d"), 'open': _open_at(n), 'closed': _closed(n), 'tday': '', 'top': [], 'px': {}, 'meetDate': '', 'meet': []}
    if out['closed']: return out
    with ThreadPoolExecutor(max_workers=12) as ex:
        first = list(ex.map(lambda m: _page(m, 1), ('KOSPI', 'KOSDAQ')))
        jobs = [(m, p) for m, j in zip(('KOSPI', 'KOSDAQ'), first) for p in range(2, (int(j.get('totalCount') or 0) + 99) // 100 + 1)]
        rest = list(ex.map(lambda a: _page(*a), jobs))
    rows = []; days = collections.Counter()
    for m, j in list(zip(('KOSPI', 'KOSDAQ'), first)) + list(zip([a[0] for a in jobs], rest)):
        for x in j.get('stocks') or []:
            if not _keep(x): continue
            v = _num(x.get('accumulatedTradingValueRaw')); p = _num(x.get('closePrice'))
            if not v or not p: continue
            d = str(x.get('localTradedAt') or '')[:10].replace('-', ''); days[d] += 1
            rows.append({'code': x['itemCode'], 'name': x.get('stockName') or '', 'mk': 'P' if m == 'KOSPI' else 'D', 'p': p,
                         'chg': _num(x.get('fluctuationsRatio')), 'val': v, 'd': d})
    out['tday'] = days.most_common(1)[0][0] if days else ''
    allr = sorted([r for r in rows if r['d'] == out['tday']], key=lambda r: -r['val']); rows = allr[:TOPN]
    for i, r in enumerate(allr, 1): r['rank'] = i; r.pop('d')
    out['top'] = rows
    kp = set(keep) - {r['code'] for r in rows}
    out['px'] = {r['code']: {'p': r['p'], 'chg': r['chg'], 'rank': r['rank']} for r in allr if r['code'] in kp}
    try: out['meetDate'], out['meet'] = _meet_codes()
    except Exception: pass
    return out

# ───── 10분봉: 네이버 ─────
NV = 'https://api.stock.naver.com/chart/domestic/item/%s/%s'
SETTLE = 120        # 봉이 끝나고 이 초가 지나야(그리고 다음 봉이 보여야) 완성된 봉으로 친다

def _nget(code, kind):
    rq = urllib.request.Request(NV % (code, kind), headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://m.stock.naver.com/'})
    for a in range(2):
        try:
            with urllib.request.urlopen(rq, timeout=5) as r: return json.loads(r.read().decode('utf-8'))
        except Exception: pass
    return None

def _norm(raw, today, op, grid):
    """네이버 분봉 → 오늘 정규장 봉 [(시작 시각 HHMM, 시가, 고가, 저가, 종가, 거래량)]. 값이 이상하면 None.
    정규장: 시작 시각이 여는 시각 ~ 15:30 인 봉(15:30 에 시작하는 봉은 종가 단일가 체결). 그 뒤(NXT 가 섞이는 장후) 봉은 버린다."""
    if not isinstance(raw, list): return None
    out = []; last = ''
    for x in raw:
        try:
            dt = str(x['localDateTime']); t = dt[8:12]
            o, h, l, c, v = (float(x['openPrice']), float(x['highPrice']), float(x['lowPrice']), float(x['currentPrice']), float(x.get('accumulatedTradingVolume') or 0))
        except Exception: return None
        if dt[:8] != today or not (op <= t <= T_CLOSE): continue
        if t <= last or (grid and int(t[2:]) % 10) or min(o, h, l, c) <= 0 or l > min(o, c) or h < max(o, c) or v < 0: return None
        last = t; out.append((t, o, h, l, c, v))
    return out

def _group(m1):
    """1분봉을 10분으로 묶는다 (15:30 봉은 그대로 한 봉)"""
    out = []
    for t, o, h, l, c, v in m1:
        k = t[:3] + '0'
        if out and out[-1][0] == k: p = out[-1]; out[-1] = (k, p[1], max(p[2], h), min(p[3], l), c, p[5] + v)
        else: out.append((k, o, h, l, c, v))
    return out

def _gap(b):
    """봉 사이에 빈 10분이 있는가"""
    mm = lambda t: int(t[:2]) * 60 + int(t[2:])
    return any(mm(y[0]) - mm(x[0]) > 10 for x, y in zip(b, b[1:]) if y[0] != T_CLOSE)

def _one(code, today, op):
    """한 종목의 오늘 10분봉과 받은 길('m10' 네이버 10분봉 · 'm1' 네이버 1분봉을 묶은 것 · None 못 받음).
    10분봉을 못 받았거나 값이 이상하거나 빈 10분이 있으면 1분봉을 묶는 길로 넘어간다(묶은 쪽에 봉이 더 많을 때만 그것을 쓴다)."""
    b = _norm(_nget(code, 'minute10'), today, op, True)
    if b and not _gap(b): return b, 'm10'
    m = _norm(_nget(code, 'minute'), today, op, False)
    g = _group(m) if m is not None else None
    if g is not None and (b is None or len(g) > len(b)): return g, 'm1'
    return (b, 'm10') if b is not None else (None, None)

def _end(t):
    if t == T_CLOSE: return t
    m = int(t[:2]) * 60 + int(t[2:]) + 10
    return '%02d%02d' % (m // 60, m % 60)

def bars(codes):
    """오늘 정규장의 완성된 10분봉 [[봉이 끝난 시각 HHMM, 종가]…]. 네이버 봉의 시각은 시작 시각이라 10분을 더해 끝난 시각으로 적는다.
    완성된 봉 = 그 종목에 다음 봉이 보이고, 그 봉이 끝난 지 SETTLE 초가 지난 봉 (네이버는 봉이 끝난 뒤에도 한동안 값이 덜 찬 채로 온다).
    방금 끝나 덜 찬 봉과 만들어지는 중인 봉은 넣지 않는다 — 화면이 1분 뒤 다시 받을 때 자연히 잡힌다."""
    codes = codes[:TOPN]; n = _kst(); today = n.strftime("%Y%m%d"); op = _open_at(n)
    with ThreadPoolExecutor(max_workers=8) as ex: got = list(ex.map(lambda c: _one(c, today, op), codes))
    n = _kst(); now = n.hour * 3600 + n.minute * 60 + n.second
    out = {}; src = {'m10': 0, 'm1': 0, 'none': 0}
    for c, (b, how) in zip(codes, got):
        src[how or 'none'] += 1
        if b is None: continue
        ends = [(_end(x[0]), x[4]) for x in b]
        out[c] = [[e, v] for e, v in ends[:-1] if int(e[:2]) * 3600 + int(e[2:]) * 60 + SETTLE <= now]     # 마지막 봉은 뒤에 봉이 없으므로 뺀다
    return {'at': n.strftime("%H:%M:%S"), 'bars': out, 'src': src}

class handler(BaseHTTPRequestHandler):
    def _ok(self):
        try: return AD.is_admin(self.headers)
        except Exception: return False

    def do_GET(self):
        if not self._ok(): return _auth.send_json(self, 403, {'error': 'forbidden'})
        try: return _auth.send_json(self, 200, rank())
        except Exception: return _auth.send_json(self, 500, {'error': 'server'})

    def do_POST(self):
        if not self._ok(): return _auth.send_json(self, 403, {'error': 'forbidden'})
        try:
            b = _auth.read_json(self)
            cl = lambda v: [str(c) for c in (v if isinstance(v, list) else []) if _CODE.match(str(c))]
            if _closed(_kst()): return _auth.send_json(self, 200, {'closed': True})
            if b.get('top'): return _auth.send_json(self, 200, rank(cl(b.get('keep'))))
            if b.get('bars'): return _auth.send_json(self, 200, bars(cl(b['bars'])))
            return _auth.send_json(self, 400, {'error': 'action'})
        except Exception:
            return _auth.send_json(self, 500, {'error': 'server'})
