# ============================================================
#  10분 W — 관리자(users/{uid}.role == "admin") 전용. 아무것도 저장하지 않는다.
#  GET  /api/w10                      → 지금의 거래대금 상위 TOPN 종목(코스피 + 코스닥 합친 순위, 보통주) — 네이버 시가총액 목록
#                                       정규장 시간(한국 평일, 늦게 여는 날 표를 따른다)이 아니면 closed 만 돌려준다.
#  POST /api/w10 {bars:[종목코드…]}    → 종목마다 오늘 정규장의 끝난 10분봉 [[봉이 끝난 시각 HHMM, 종가]…] — LS t8412 (주기 10분, 종목당 1번)
#  POST /api/w10 {judge:[종목코드…]}   → 종목마다 60분봉 판정('up' 상방 · 'dn' 하방 · 'flat' 중립 · 계산이 없으면 null)
#                                       회원용 웹 단기 탭과 같은 봉 · 같은 함수(analyze.py 의 get_60m_kr · build_drawings · resolve_risk · build_projection),
#                                       판정은 chart-core.js 의 judgeDir 을 옮긴 것(meet.py 의 judge 와 같은 계산).
#  LS t8412 는 회원용 웹 단기 탭과 같은 TR 이라 한도(초당 1건)를 나눠 쓴다. analyze.py 의 _ls_chart 그대로(1.1초 간격 · 한도 오류면 다시).
#  한 번의 요청은 BUDGET 초까지만 받고, 못 받은 종목은 빼고 돌려준다(화면이 빠진 종목을 다시 청한다).
#  W 계산은 화면(admin.html)에서 한다 — 되돌림 크기를 화면에서 바꿀 수 있게.
# ============================================================
import os, sys, re, json, math, time, collections, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from http.server import BaseHTTPRequestHandler
from concurrent.futures import ThreadPoolExecutor
import _auth
import analyze as A
import admin as AD

TOPN = 100          # 거래대금 상위 종목 수
BUDGET = 45         # 한 요청에서 LS 를 부르는 시간(초)
MAX_BARS = 45       # 한 요청에 받는 10분봉 종목 수
MAX_JUDGE = 8       # 한 요청에 받는 판정 종목 수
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

def rank():
    n = _kst()
    out = {'at': n.strftime("%H:%M:%S"), 'today': n.strftime("%Y%m%d"), 'open': _open_at(n), 'closed': _closed(n), 'tday': '', 'top': [], 'meetDate': '', 'meet': []}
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
    rows = sorted([r for r in rows if r['d'] == out['tday']], key=lambda r: -r['val'])[:TOPN]
    for i, r in enumerate(rows, 1): r['rank'] = i; r.pop('d')
    out['top'] = rows
    try: out['meetDate'], out['meet'] = _meet_codes()
    except Exception: pass
    return out

def bars(codes):
    """오늘 정규장의 끝난 10분봉. LS 분봉의 시각은 그 봉이 끝나는 시각 — 지금 시각보다 뒤면 아직 만들어지는 봉이라 뺀다"""
    t0 = time.time(); tk = A.token(); out = {}
    for c in codes[:MAX_BARS]:
        if time.time() - t0 > BUDGET: break
        try:
            rows = A._ls_chart(tk, 't8412', {'shcode': c, 'ncnt': 10, 'qrycnt': 80, 'nday': '0', 'sdate': '', 'edate': '99999999',
                                            'cts_date': '', 'cts_time': '', 'comp_yn': 'N'}, 1)
        except Exception: continue
        n = _kst(); today = n.strftime("%Y%m%d"); now = n.strftime("%H%M%S"); op = _open_at(n); seen = set(); b = []
        for x in rows or []:
            t = str(x.get('time') or '').zfill(6)[:6]
            if x.get('date') != today or t in seen or not (op + '00' < t <= T_CLOSE + '00') or t > now: continue
            seen.add(t); b.append([t[:4], float(x['close'])])
        b.sort(); out[c] = b
    n = _kst()
    return {'at': n.strftime("%H:%M:%S"), 'bars': out}

# ───── chart-core.js 의 판정(buildSeq · waveShows · judgeDir) — meet.py 의 _seq · _wave · judge 와 같은 계산 ─────
def _seq(pj, draws, up):
    cur = pj.get('cur') or 0
    start = pj.get('recent_pivot_price') or pj.get('anchor_price') or cur
    ceil_ = pj.get('up_target') or cur * 1.1; floor_ = pj.get('dn_target') or cur * 0.8
    lv = [v for v in (pj.get('sr_levels') or []) if v > 0] + [x['yc'] for x in (draws or []) if x.get('yc', 0) > 0]
    lv.sort(); clean = []
    for v in lv:
        if not clean or abs(v - clean[-1]) > cur * 0.015: clean.append(v)
    seq = [start]
    if up:
        lst = [v for v in clean if v > start * 1.005 and v <= ceil_ * 1.001]
        if not lst: lst = [ceil_]
        if lst[-1] < ceil_ * 0.97: lst.append(ceil_)
    else:
        lst = [v for v in clean if v < start * 0.995 and v >= floor_ * 0.999][::-1]
        if not lst: lst = [floor_]
        if lst[-1] > floor_ * 1.03: lst.append(floor_)
    prev = start
    for i, v in enumerate(lst):
        seq.append(v)
        if i < len(lst) - 1: seq.append(prev + (v - prev) * 0.45)
        prev = v
    return seq, start

def _wave(pj, draws, up):
    seq, start = _seq(pj, draws, up)
    if len(seq) < 2: return False
    front = seq[:min(max(3, math.ceil(len(seq) * 0.6)), len(seq))]
    if len(front) < 2: return False
    if up:
        reach = max(front)
        if reach <= start * 1.015: return False
    else:
        reach = min(front)
        if reach >= start * 0.985: return False
    turns = sum(1 for i in range(2, len(front)) if (front[i - 1] - front[i - 2]) * (front[i] - front[i - 1]) < 0)
    return turns >= 1 or (len(front) >= 4 and abs(reach - start) / (start or 1) >= 0.04)

def _judge(pj, draws):
    if not pj or (pj.get('cur') or 0) <= 0: return 'flat'
    u = _wave(pj, draws, True); d = _wave(pj, draws, False)
    return 'up' if (u and not d) else ('dn' if (d and not u) else 'flat')

def judge_one(tk, code, mk):
    """회원용 웹 단기 탭(analyze.py handler 의 tt)과 같은 차례: 60분봉 → 오늘 현재가 씌우기 → 작도 → 위험선 → 미래 → 판정"""
    h1 = A.get_60m_kr(tk, code)
    if not h1 or len(h1) < 15: return None
    tb = A.get_today_bar_ls(tk, code); today = A._now_kst().strftime("%Y%m%d")
    if tb and h1[-1].get('d', '') == today: h1[-1]['c'] = tb['c']
    tt = A.build_drawings(h1, kr=True)
    if 'draws' not in tt or not tt.get('chart'): return None
    A.resolve_risk(tt, None)
    sr = []
    for d in tt.get('draws', []):
        if d.get('yc') and d['yc'] > 0: sr.append(round(d['yc']))
    for k in tt.get('risks', []):
        if k.get('yc') and k['yc'] > 0: sr.append(round(k['yc']))
    risk = tt['risks'][0]['yc'] if tt.get('risks') else None
    pj = A.build_projection(tt['chart'], tt['draws'], risk, fut=39, market=mk, period='week', all_risks=tt.get('all_risks'))
    if not pj: return None
    pj['sr_levels'] = sorted(set(sr))
    return _judge(pj, tt.get('draws'))

def judges(codes, hint):
    t0 = time.time(); tk = A.token(); out = {}; st = A._load_stocks()
    for c in codes[:MAX_JUDGE]:
        if time.time() - t0 > BUDGET - 10: break
        mk = (st.get(c) or {}).get('market') or ('코스닥' if hint.get(c) == 'D' else '코스피')
        try: out[c] = judge_one(tk, c, mk)
        except Exception: continue
    return {'at': _kst().strftime("%H:%M:%S"), 'judge': out}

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
            if b.get('bars'): return _auth.send_json(self, 200, bars(cl(b['bars'])))
            if b.get('judge'):
                hint = b.get('mk') if isinstance(b.get('mk'), dict) else {}
                return _auth.send_json(self, 200, judges(cl(b['judge']), hint))
            return _auth.send_json(self, 400, {'error': 'action'})
        except Exception:
            return _auth.send_json(self, 500, {'error': 'server'})
