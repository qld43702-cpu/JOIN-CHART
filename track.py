# -*- coding: utf-8 -*-
"""
JOIN-CHART 추적 관찰 — 매일 한 번(평일 장 마감 뒤) GitHub Actions 에서 실행. 관리자 화면 "추적 리포트"가 읽는 자료를 쌓는다.

  python track.py                 Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON)
  python track.py --dry 파일.json  Firestore 대신 파일에 쌓는다 (시험용)
  python track.py --redo          마지막 처리일을 다시 계산한다 (그날 뽑힌 건이 모두 "대기"일 때만)

하는 일
  1) 새 목록: 코스피·코스닥 시가총액 상위 50개씩 100종목 중, 그날 종가가 장기(일봉) 위험선 ±5% 안인 종목.
     이미 추적 중인 종목은 빼고 새 건으로 더한다. 뽑은 날 값(위험선·목표가·상태·거리·공방선·시작점)은 그 뒤로 고치지 않는다.
  2) 추적 갱신: 매수가 = 뽑은 날 다음 거래일 시가, 매수일 포함 5거래일. 이탈·도달 판정은 뽑은 날 고정값 기준.
  3) 비교군: 그날 100종목 중 위험선 ±5% 밖 종목. 같은 기간(다음 거래일 시가 → 5거래일째 종가).
  4) 주간 리포트: 실행할 때마다 마지막 거래일이 속한 주 것을 다시 계산해 덮어쓴다. 누적도 같이.
  수익률은 수수료·세금을 빼지 않은 값.

분석 함수(build_drawings / resolve_risk / build_projection 등)는 api/analyze.py 에서 그대로 읽어 실행한다(그 파일은 고치지 않음).
저장(Firestore): track_picks / track_days / track_weekly / track_meta
"""
import os, sys, re, json, ast, time, statistics, collections
import datetime as _dt
import urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

ROOT  = os.path.dirname(os.path.abspath(__file__))
START = "20261127"          # 첫 자료의 기준일
SEED  = os.path.join(ROOT, "track_seed_20261127.json")   # 첫 기준일의 100종목(코드·시총순위)
NEAR  = 0.05                # 위험선 ±5%
BAND  = 0.02                # 거리 구분 경계
HOLD  = 5                   # 매수일 포함 5거래일
THR   = 0.30                # 장기(일봉) 변곡 기준
CLOSE_HM = (15, 40)         # 이 시각(한국) 뒤에야 오늘 일봉을 끝난 봉으로 본다
YBASE = "https://query1.finance.yahoo.com/v8/finance/chart"
YHEAD = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
_KST  = _dt.timezone(_dt.timedelta(hours=9))
ST_WAIT, ST_ON, ST_END = "대기", "추적중", "종료"
B_IN, B_OUT = "2% 이내", "2~5%"


# ───────────── analyze.py 함수 읽기 (파일은 고치지 않는다) ─────────────
def load_site():
    src = open(os.path.join(ROOT, "api", "analyze.py"), encoding="utf-8").read()
    tree = ast.parse(src)
    want = ("ma", "turns", "last_down_slope", "trim_adjust", "build_drawings", "resolve_risk", "build_projection")
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in want]
    assert len(nodes) == len(want)
    mod = ast.Module(body=nodes, type_ignores=[])
    ast.fix_missing_locations(mod)
    ns = {}
    exec(compile(mod, "analyze_extract", "exec"), ns)
    return ns


# ───────────── 시세 ─────────────
def _get_json(url):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=YHEAD), timeout=15) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return None


def yfetch(ticker, rng, interval):
    """api/analyze.py 의 _yahoo_fetch 와 같은 모양."""
    j = _get_json(f"{YBASE}/{urllib.parse.quote(ticker)}?" + urllib.parse.urlencode({"range": rng, "interval": interval, "includePrePost": "false"}))
    if j is None: return None
    res = j.get("chart", {}).get("result")
    if not res: return None
    res = res[0]; ts = res.get("timestamp", []) or []
    q = res.get("indicators", {}).get("quote", [{}])[0]
    o = q.get("open", []); h = q.get("high", []); l = q.get("low", []); c = q.get("close", []); v = q.get("volume", [])
    out = []
    for i in range(len(ts)):
        if i >= len(c) or c[i] is None: continue
        dt = _dt.datetime.fromtimestamp(ts[i], _KST)
        row = {'d': dt.strftime("%Y%m%d"), 'o': float(o[i] or c[i]), 'h': float(h[i] or c[i]),
               'l': float(l[i] or c[i]), 'c': float(c[i]), 'v': float((v[i] if i < len(v) else 0) or 0)}
        if interval != "1d": row['t'] = dt.strftime("%H%M%S")
        out.append(row)
    return out or None


def naver_top(market):
    """네이버 증권 시가총액 순위. ETF 는 빼고 위에서 50개. 우선주는 그대로 둔다."""
    m = "KOSPI" if market == "코스피" else "KOSDAQ"
    out = []
    for page in (1, 2, 3):
        j = _get_json(f"https://m.stock.naver.com/api/stocks/marketValue/{m}?page={page}&pageSize=50")
        if j is None: raise RuntimeError("시가총액 순위를 받지 못함: " + market)
        for x in j.get("stocks", []):
            if x.get("stockEndType") == "stock" and re.fullmatch(r"\d{6}", x.get("itemCode", "")):
                out.append({'code': x["itemCode"], 'name': x["stockName"], 'market': market, 'rank': len(out) + 1})
        if len(out) >= 50: break
    if len(out) < 50: raise RuntimeError(f"시가총액 순위 {market} {len(out)}개")
    return out[:50]


def suffix(market): return ".KQ" if market == "코스닥" else ".KS"


# ───────────── 저장 ─────────────
class FireStore:
    def __init__(self):
        import firebase_admin
        from firebase_admin import credentials, firestore
        try:
            cred = credentials.Certificate(json.loads(os.environ['FIREBASE_SERVICE_ACCOUNT_JSON']))
        except Exception:
            raise SystemExit("FIREBASE_SERVICE_ACCOUNT_JSON 을 읽지 못함 (GitHub Secrets 확인)") from None   # 값은 찍지 않는다
        if not firebase_admin._apps: firebase_admin.initialize_app(cred)
        self.db = firestore.client()
    def all(self, coll): return {s.id: s.to_dict() for s in self.db.collection(coll).stream()}
    def put(self, coll, key, doc): self.db.collection(coll).document(key).set(doc)
    def delete(self, coll, key): self.db.collection(coll).document(key).delete()
    def close(self): pass


class FileStore:
    def __init__(self, path):
        self.path = path
        self.data = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    def all(self, coll): return json.loads(json.dumps(self.data.get(coll, {})))
    def put(self, coll, key, doc): self.data.setdefault(coll, {})[key] = doc
    def delete(self, coll, key): self.data.get(coll, {}).pop(key, None)
    def close(self): json.dump(self.data, open(self.path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


# ───────────── 계산 ─────────────
def pct(x): return None if x is None else round(x * 100, 2)


def zig_down(closes, thr):
    """api/analyze.py build_projection 안의 _pivots 와 같은 규칙. 최근 변곡이 고점이면 True(하방)."""
    tr = 1; ex = closes[0]
    for p in closes[1:]:
        if tr == 1:
            if p > ex: ex = p
            elif ex > 0 and (ex - p) / ex >= thr: tr = -1; ex = p
        else:
            if p < ex: ex = p
            elif ex > 0 and (p - ex) / ex >= thr: tr = 1; ex = p
    return tr == -1


def analyze_one(S, it, day, m60):
    """그날까지의 봉으로 사이트 장기 탭과 같은 값을 낸다. near_risk_now.py 와 같은 방법."""
    r = {'code': it['code'], 'name': it['name'], 'market': it['market'], 'rank': it['rank'],
         'close': None, 'risk': None, 'riskSrc': '', 'riskDist': None, 'upTarget': None, 'upDist': None, 'state': '',
         'xpoints': [], 'pivotDate': '', 'pivotPrice': None}
    if not day or len(day) < 15: return r
    try:
        dd = S['build_drawings'](day, kr=True)
        mm = S['build_drawings'](m60, kr=True) if m60 and len(m60) >= 15 else {}
        if 'draws' not in dd: return r
        S['resolve_risk'](dd, mm if 'draws' in mm else None)
        risk = dd['risks'][0]['yc'] if dd.get('risks') else None
        pj = S['build_projection'](dd['chart'], dd['draws'], risk, market=it['market'], period='quarter', all_risks=dd.get('all_risks'))
    except Exception:
        return r
    ch = dd['chart']; cur = float(ch[-1]['c'])
    r['close'] = cur
    r['state'] = "하방" if zig_down([b['c'] for b in ch], THR) else "상방"
    # 공방선(교차점) 전부 — analyze.py 가 projection.xpoints 에 담는 것과 같은 방법
    xp = [round(d['yc'], 1) for d in (dd.get('draws') or []) if d.get('yc', 0) > 0]
    xp += [round(d['yc'], 1) for d in (dd.get('all_risks') or []) if d.get('yc', 0) > 0]
    r['xpoints'] = xp
    if pj:
        r['upTarget'] = float(pj['up_target']); r['upDist'] = pct(r['upTarget'] / cur - 1)
        rp = pj.get('recent_pivot')
        if rp is not None and 0 <= rp < len(ch):
            r['pivotDate'] = ch[rp].get('rawd', ''); r['pivotPrice'] = float(pj.get('recent_pivot_price'))
    if risk is not None:
        r['risk'] = float(risk); r['riskSrc'] = dd.get('risk_src') or ''; r['riskDist'] = pct(cur / float(risk) - 1)
    return r


def window(bars, after, n=HOLD):
    """after 날짜 뒤의 봉 n 개 (모자라면 있는 만큼)."""
    return [b for b in bars if b['d'] > after][:n] if bars else []


def idx_ret(bars, d0, d1):
    """지수: d0 시가 → d1 종가."""
    if not bars: return None
    a = [b for b in bars if b['d'] == d0]; z = [b for b in bars if b['d'] == d1]
    if not a or not z or a[0]['o'] <= 0: return None
    return pct(z[0]['c'] / a[0]['o'] - 1)


def follow(buy, days, risk, target):
    """매수가·그 뒤 봉들 → 수익률·최대 상승/하락·이탈·도달. 판정은 넘겨받은 고정값(risk, target) 기준."""
    out = {'ret': pct(days[-1]['c'] / buy - 1), 'maxUp': pct(max(b['h'] for b in days) / buy - 1), 'maxDn': pct(min(b['l'] for b in days) / buy - 1),
           'brkLow': False, 'brkLowDate': '', 'brkClose': False, 'brkCloseDate': '', 'hit': False, 'hitDate': ''}
    for b in days:
        if risk is not None:
            if not out['brkLow'] and b['l'] < risk: out['brkLow'] = True; out['brkLowDate'] = b['d']
            if not out['brkClose'] and b['c'] < risk: out['brkClose'] = True; out['brkCloseDate'] = b['d']
        if target is not None and not out['hit'] and b['h'] >= target: out['hit'] = True; out['hitDate'] = b['d']
    return out


def stats(items):
    """items: {ret, maxUp, maxDn, brkLow, brkClose, hit, kospi, kosdaq, market}"""
    n = len(items)
    g = {'n': n}
    def mm(key, name):
        v = [x[key] for x in items if x.get(key) is not None]
        g[name + 'Mean'] = round(sum(v) / len(v), 2) if v else None
        g[name + 'Median'] = round(statistics.median(v), 2) if v else None
    mm('ret', 'ret'); mm('maxUp', 'maxUp'); mm('maxDn', 'maxDn')
    g['wins'] = sum(1 for x in items if x.get('ret') is not None and x['ret'] > 0)
    g['brkLow'] = sum(1 for x in items if x.get('brkLow')); g['brkClose'] = sum(1 for x in items if x.get('brkClose'))
    g['hit'] = sum(1 for x in items if x.get('hit'))
    for k in ('kospi', 'kosdaq'):
        v = [x[k] for x in items if x.get(k) is not None]
        g[k] = round(sum(v) / len(v), 2) if v else None
    ex = []
    for x in items:
        own = x.get('kosdaq') if x.get('market') == "코스닥" else x.get('kospi')
        if x.get('ret') is not None and own is not None: ex.append(x['ret'] - own)
    g['excess'] = round(sum(ex) / len(ex), 2) if ex else None      # 종목마다 자기 시장 지수를 뺀 값의 평균
    return g


GROUPS = ("전체", B_IN, B_OUT, "상방", "하방", "범위내", "60분", "비교군")

def group_table(picks, ctrl):
    def as_item(p): return {'ret': p.get('finalRet'), 'maxUp': p.get('maxUp'), 'maxDn': p.get('maxDn'), 'brkLow': p.get('brkLow'),
                            'brkClose': p.get('brkClose'), 'hit': p.get('hit'), 'kospi': p.get('kospiRet'), 'kosdaq': p.get('kosdaqRet'), 'market': p.get('market')}
    P = [(p, as_item(p)) for p in picks]
    return {
        "전체": stats([i for _, i in P]),
        B_IN: stats([i for p, i in P if p.get('distBand') == B_IN]),
        B_OUT: stats([i for p, i in P if p.get('distBand') == B_OUT]),
        "상방": stats([i for p, i in P if p.get('state') == "상방"]),
        "하방": stats([i for p, i in P if p.get('state') == "하방"]),
        "범위내": stats([i for p, i in P if p.get('riskSrc') == "범위내"]),
        "60분": stats([i for p, i in P if p.get('riskSrc') == "60분"]),
        "비교군": stats(ctrl),
    }


def week_of(d):
    dt = _dt.date(int(d[:4]), int(d[4:6]), int(d[6:8]))
    mon = dt - _dt.timedelta(days=dt.weekday()); fri = mon + _dt.timedelta(days=4)
    y, w, _ = dt.isocalendar()
    return f"{y}-W{w:02d}", mon.strftime("%Y%m%d"), fri.strftime("%Y%m%d")


# ───────────── 실행 ─────────────
def compare_saved(picks, D):
    """진단(--cmp): D 날짜에 저장된 봉(시·고·저·종)과 그날 채운 매수가를, 지금 다시 받은 야후 일봉·네이버 일봉과 견준다.
    건수와 차이(%)만 찍는다. 종목명·종목코드는 찍지 않고, 아무것도 저장하지 않는다."""
    tg = sorted([p for p in picks.values() if any(x['d'] == D for x in p.get('days', []))], key=lambda p: p['id'])
    d2 = (_dt.datetime.strptime(D, "%Y%m%d") + _dt.timedelta(days=1)).strftime("%Y%m%d")

    def job(p):
        y = yfetch(p['code'] + suffix(p['market']), "1mo", "1d")
        j = _get_json(f"https://api.stock.naver.com/chart/domestic/item/{p['code']}/day?startDateTime={D}0000&endDateTime={d2}0000")
        nv = next((k for k in (j or []) if isinstance(k, dict) and k.get('localDate') == D), None)
        return p, next((b for b in (y or []) if b['d'] == D), None), nv
    with ThreadPoolExecutor(max_workers=4) as ex: res = list(ex.map(job, tg))

    def num(v):
        try: return float(str(v).replace(",", ""))
        except Exception: return None
    def dif(a, b): return None if (a is None or b is None or not b) else (a / b - 1) * 100
    def bad(x): return x is not None and abs(x) > 1e-4
    KEYS = (('o', '시', 'openPrice'), ('h', '고', 'highPrice'), ('l', '저', 'lowPrice'), ('c', '종', 'closePrice'))
    ny = sum(1 for _, y, _n in res if y); nn = sum(1 for _, _y, n in res if n)
    print(f"CMP {D}: 대상 {len(tg)}건 / 야후 다시 받음 {ny} / 네이버 받음 {nn}", flush=True)
    cy = collections.Counter(); cn = collections.Counter(); cyn = collections.Counter(); my = mn = myn = 0.0; ky = kn = kyn = 0; kb = 0
    for i, (p, y, nv) in enumerate(res):
        s = next(x for x in p['days'] if x['d'] == D)
        a = {k: dif(s[k], y[k]) if y else None for k, _, _ in KEYS}                       # 저장값 ÷ 지금 야후 − 1
        b = {k: dif(s[k], num(nv.get(f))) if nv else None for k, _, f in KEYS}            # 저장값 ÷ 네이버 − 1
        c = {k: dif(y[k], num(nv.get(f))) if (y and nv) else None for k, _, f in KEYS}    # 지금 야후 ÷ 네이버 − 1
        bp = dif(p.get('buyPrice'), y['o']) if (y and p.get('buyDate') == D) else None    # 그날 채운 매수가 ÷ 지금 야후 시가 − 1
        for k, _, _ in KEYS:
            if bad(a[k]): cy[k] += 1; my = max(my, abs(a[k]))
            if bad(b[k]): cn[k] += 1; mn = max(mn, abs(b[k]))
            if bad(c[k]): cyn[k] += 1; myn = max(myn, abs(c[k]))
        ky += any(bad(a[k]) for k in a); kn += any(bad(b[k]) for k in b); kyn += any(bad(c[k]) for k in c); kb += bad(bp)
        if any(bad(v) for v in list(a.values()) + list(b.values()) + list(c.values()) + [bp]):
            def fmt(dct): return " ".join(f"{h}{'—' if dct[k] is None else format(dct[k], '+.2f')}" for k, h, _ in KEYS)
            print(f"CMP #{i + 1} 뽑은날 {p['pickDate']} {p['dayNo']}일째 | 저장÷야후 {fmt(a)} | 저장÷네이버 {fmt(b)} | 야후÷네이버 {fmt(c)} | 매수가÷야후시가 {'—' if bp is None else format(bp, '+.2f')}", flush=True)
    def cs(cc): return ", ".join(f"{h} {cc[k]}" for k, h, _ in KEYS)
    print(f"CMP 저장값≠지금 야후: {ky}건 ({cs(cy)}) 가장 큰 차이 {my:.2f}%", flush=True)
    print(f"CMP 저장값≠네이버: {kn}건 ({cs(cn)}) 가장 큰 차이 {mn:.2f}%", flush=True)
    print(f"CMP 지금 야후≠네이버: {kyn}건 ({cs(cyn)}) 가장 큰 차이 {myn:.2f}%", flush=True)
    print(f"CMP 그날 채운 매수가≠지금 야후 시가: {kb}건", flush=True)


def main():
    dry = None; start = START
    a = sys.argv[1:]
    if "--dry" in a: dry = a[a.index("--dry") + 1]
    if "--start" in a: start = a[a.index("--start") + 1]      # 시험용
    store = FileStore(dry) if dry else FireStore()
    S = load_site()
    now = _dt.datetime.now(_KST)
    today = now.strftime("%Y%m%d")
    closed_today = (now.hour, now.minute) >= CLOSE_HM

    picks = store.all("track_picks"); days = store.all("track_days"); meta = store.all("track_meta").get("state") or {}
    last = meta.get("lastDate") or ""

    # --cmp: 마지막 처리일에 저장된 봉을 지금 다시 받은 값과 견주기만 한다 (진단용. 저장하지 않음)
    if "--cmp" in a:
        if last: compare_saved(picks, last)
        return

    # --redo: 마지막 처리일을 다시 계산한다. 그날 뽑힌 건이 모두 "대기"(매수 전)일 때만.
    if "--redo" in a and last:
        mine = [p for p in picks.values() if p['pickDate'] == last]
        if any(p.get('status') != ST_WAIT for p in mine): raise SystemExit("다시 계산 불가: 마지막 처리일에 뽑힌 건 가운데 이미 매수된 건이 있음")
        for p in mine: store.delete("track_picks", p['id']); picks.pop(p['id'])
        store.delete("track_days", last); days.pop(last, None)
        print(f"{last} 를 다시 계산: 그날 뽑힌 {len(mine)}건을 지움", flush=True)
        last = max([d for d in days if d < last], default="")

    idx = {'kospi': yfetch("^KS11", "2y", "1d"), 'kosdaq': yfetch("^KQ11", "2y", "1d")}
    if not idx['kospi']: raise SystemExit("코스피 지수를 받지 못함")
    cal = [b['d'] for b in idx['kospi']]
    done_days = [d for d in cal if d < today or (d == today and closed_today)]      # 끝난 거래일
    todo = [d for d in done_days if d >= start and d > last]
    if "--stat" in a and not todo and last: todo = [last]
    print(f"지금 {now.strftime('%Y-%m-%d %H:%M')} KST / 마지막 처리일 {last or '없음'} / 처리할 거래일 {todo or '없음'}", flush=True)

    # 오늘의 100종목 (지난 날을 따라잡을 때도 이 목록을 쓴다. 첫 기준일만 seed 파일)
    universe = naver_top("코스피") + naver_top("코스닥") if todo else []
    seed = json.load(open(SEED, encoding="utf-8")) if os.path.exists(SEED) else None

    def uni_for(d): return seed['rows'] if (seed and seed.get('date') == d) else universe

    # 받을 종목: 뽑기 대상(일봉+60분) / 추적·비교군(일봉)
    need60 = {}
    for d in todo:
        for it in uni_for(d): need60[it['code']] = it['market']
    need = dict(need60)
    for p in picks.values():
        if p.get('status') != ST_END: need.setdefault(p['code'], p['market'])
    for dd in days.values():
        if not dd.get('ctrlDone'):
            for r in dd.get('rows', []):
                if r.get('role') == 'ctrl': need.setdefault(r['code'], r['market'])
    D1 = {}; M60 = {}
    def job(kv):
        code, mk = kv
        return code, yfetch(code + suffix(mk), "2y", "1d"), (yfetch(code + suffix(mk), "2y", "60m") if code in need60 else None)
    with ThreadPoolExecutor(max_workers=4) as ex:
        for code, d1, m60 in ex.map(job, list(need.items())):
            D1[code] = d1; M60[code] = m60
    # 못 받은 것은 잠깐 쉬었다가 하나씩 다시 받는다
    for rnd in range(3):
        again = [c for c in need if not D1.get(c) or (c in need60 and not M60.get(c))]
        if not again: break
        time.sleep(5 * (rnd + 1))
        for c in again:
            t = c + suffix(need[c])
            if not D1.get(c): D1[c] = yfetch(t, "2y", "1d")
            if c in need60 and not M60.get(c): M60[c] = yfetch(t, "2y", "60m")
    miss = [c for c in need if not D1.get(c)]
    # 일봉은 충분한데 60분봉만 못 받으면 위험선 출처가 달라지므로, 그대로 쌓지 않고 멈춘다 (종목명은 로그에 찍지 않는다 — 공개 저장소)
    miss60 = [c for c in need60 if D1.get(c) and len(D1[c]) >= 60 and not M60.get(c)]
    print(f"시세 받은 종목: 일봉 {len(need) - len(miss)} / {len(need)}, 60분봉 {len(need60) - len(miss60)} / {len(need60)}", flush=True)
    if todo and (miss60 or len(miss) > len(need) * 0.2): raise SystemExit("시세를 다 받지 못해 중단 (아무것도 저장하지 않음)")

    # --stat: 받은 시세의 모양만 찍고 끝낸다 (진단용. 분석 값·종목명은 찍지 않고, 아무것도 저장하지 않는다)
    if "--stat" in a:
        import hashlib
        def hs(bars, upto): return hashlib.md5(json.dumps([[b['d'], b.get('t', ''), b['o'], b['h'], b['l'], b['c'], b['v']] for b in (bars or []) if b['d'] <= upto]).encode()).hexdigest()[:8]
        for d in (todo or [last]):
            for i, it in enumerate(uni_for(d) or []):
                d1 = [b for b in (D1.get(it['code']) or []) if b['d'] <= d]; m = [b for b in (M60.get(it['code']) or []) if b['d'] <= d]
                print("STAT", d, i, len(d1), d1[0]['d'] if d1 else '', hs(d1, d), len(m), (m[0]['d'] + m[0]['t']) if m else '', (m[-1]['d'] + m[-1]['t']) if m else '', hs(m, d), flush=True)
        return

    changed_p = set(); changed_d = set()

    def fill_buy(p, upto):
        """매수가 = 뽑은 날 다음 거래일 시가."""
        if p.get('buyPrice'): return
        nb = [b for b in (D1.get(p['code']) or []) if b['d'] > p['pickDate'] and b['d'] <= upto and b['o'] > 0]
        if nb:
            p['buyDate'] = nb[0]['d']; p['buyPrice'] = nb[0]['o']; p['status'] = ST_ON; changed_p.add(p['id'])

    for D in todo:
        # ── 추적 갱신 ──
        for p in picks.values():
            if p.get('status') == ST_END or p['pickDate'] >= D: continue
            fill_buy(p, D)
            if not p.get('buyPrice'): continue
            bar = [b for b in (D1.get(p['code']) or []) if b['d'] == D]
            if not bar or any(x['d'] == D for x in p['days']): continue
            b = bar[0]
            p['days'].append({'d': D, 'o': b['o'], 'h': b['h'], 'l': b['l'], 'c': b['c'], 'ret': pct(b['c'] / p['buyPrice'] - 1)})
            p.update(follow(p['buyPrice'], p['days'], p.get('risk'), p.get('upTarget')))
            p['dayNo'] = len(p['days']); changed_p.add(p['id'])
            if p['dayNo'] >= HOLD:
                p['status'] = ST_END; p['finalRet'] = p['ret']; p['endDate'] = D
                p['kospiRet'] = idx_ret(idx['kospi'], p['buyDate'], D); p['kosdaqRet'] = idx_ret(idx['kosdaq'], p['buyDate'], D)

        # ── 새 목록 ──
        active = {p['code'] for p in picks.values() if p.get('status') != ST_END}
        rows = []; newn = 0
        for it in uni_for(D):
            d1 = [b for b in (D1.get(it['code']) or []) if b['d'] <= D]
            m60 = [b for b in (M60.get(it['code']) or []) if b['d'] <= D]
            if not d1 or d1[-1]['d'] != D:               # 그날 봉이 없는 종목(거래정지 등)
                rows.append({'code': it['code'], 'name': it['name'], 'market': it['market'], 'rank': it['rank'], 'role': 'none'}); continue
            r = analyze_one(S, it, d1, m60)
            near = r['riskDist'] is not None and abs(r['riskDist']) <= NEAR * 100
            if r['riskDist'] is None: role = 'none'                 # 위험선 없음 → 뽑지도, 비교군에 넣지도 않음
            elif not near: role = 'ctrl'                            # 위험선 ±5% 밖 → 비교군
            elif it['code'] in active: role = 'tracking'            # ±5% 안이지만 이미 추적 중 → 새로 뽑지 않고 비교군에도 넣지 않음
            else: role = 'pick'
            row = {k: r[k] for k in ('code', 'name', 'market', 'rank', 'close', 'risk', 'riskSrc', 'riskDist', 'upTarget', 'upDist', 'state')}
            row['role'] = role
            if near: row['distBand'] = B_IN if abs(r['riskDist']) <= BAND * 100 else B_OUT
            rows.append(row)
            if role == 'pick':
                pid = f"{D}_{it['code']}"
                picks[pid] = {'id': pid, 'code': it['code'], 'name': it['name'], 'market': it['market'], 'rank': it['rank'],
                              'pickDate': D, 'pickClose': r['close'], 'risk': r['risk'], 'riskSrc': r['riskSrc'], 'riskDist': r['riskDist'],
                              'distBand': row['distBand'], 'upTarget': r['upTarget'], 'upDist': r['upDist'], 'state': r['state'],
                              'xpoints': r['xpoints'], 'pivotDate': r['pivotDate'], 'pivotPrice': r['pivotPrice'],
                              'buyDate': '', 'buyPrice': None, 'status': ST_WAIT, 'dayNo': 0, 'days': [],
                              'ret': None, 'maxUp': None, 'maxDn': None, 'brkLow': False, 'brkLowDate': '', 'brkClose': False, 'brkCloseDate': '',
                              'hit': False, 'hitDate': '', 'finalRet': None, 'endDate': '', 'kospiRet': None, 'kosdaqRet': None}
                changed_p.add(pid); newn += 1
        days[D] = {'date': D, 'rows': rows, 'ctrlDone': False, 'ctrlBuy': '', 'ctrlEnd': '', 'kospiRet': None, 'kosdaqRet': None}
        changed_d.add(D); last = D
        print(f"{D}: 새로 뽑음 {newn} / 비교군 {sum(1 for r in rows if r['role'] == 'ctrl')} / 추적 중이라 뺌 {sum(1 for r in rows if r['role'] == 'tracking')} / 값 없음 {sum(1 for r in rows if r['role'] == 'none')}", flush=True)

    # 장이 열린 뒤(오늘 봉이 아직 안 끝났어도) 매수가는 채운다
    for p in picks.values():
        if p.get('status') == ST_WAIT: fill_buy(p, today)

    # ── 비교군: 그날 다음 거래일 시가 → 5거래일째 종가 ──
    for D, dd in days.items():
        if dd.get('ctrlDone'): continue
        after = [d for d in done_days if d > D][:HOLD]
        if len(after) < HOLD: continue
        for r in dd['rows']:
            if r.get('role') != 'ctrl': continue
            w = [b for b in window(D1.get(r['code']), D) if b['d'] <= after[-1]]
            if len(w) < HOLD or w[0]['o'] <= 0: continue
            r['buyPrice'] = w[0]['o']; r.update(follow(w[0]['o'], w, r.get('risk'), r.get('upTarget')))
        dd['ctrlBuy'] = after[0]; dd['ctrlEnd'] = after[-1]; dd['ctrlDone'] = True
        dd['kospiRet'] = idx_ret(idx['kospi'], after[0], after[-1]); dd['kosdaqRet'] = idx_ret(idx['kosdaq'], after[0], after[-1])
        changed_d.add(D)

    # ── 주간 리포트 (마지막 처리일이 속한 주) + 누적 ──
    weekly = None
    if last:
        wk, w0, w1 = week_of(last)
        ended = [p for p in picks.values() if p.get('status') == ST_END]
        def ctrl_items(lo, hi):
            out = []
            for dd in days.values():
                if not dd.get('ctrlDone') or not (lo <= dd['ctrlEnd'] <= hi): continue
                for r in dd['rows']:
                    if r.get('role') == 'ctrl' and r.get('ret') is not None:
                        out.append({'ret': r['ret'], 'maxUp': r['maxUp'], 'maxDn': r['maxDn'], 'brkLow': r['brkLow'], 'brkClose': r['brkClose'],
                                    'hit': r['hit'], 'kospi': dd.get('kospiRet'), 'kosdaq': dd.get('kosdaqRet'), 'market': r['market']})
            return out
        weekly = {'week': wk, 'from': w0, 'to': w1, 'lastDate': last,
                  'groups': group_table([p for p in ended if w0 <= p['endDate'] <= w1], ctrl_items(w0, w1)),
                  'cum': group_table(ended, ctrl_items("0", "9")),
                  'note': "수수료·세금은 빼지 않은 값"}
        store.put("track_weekly", wk, weekly)

    for pid in changed_p: store.put("track_picks", pid, picks[pid])
    for D in changed_d: store.put("track_days", D, days[D])
    store.put("track_meta", "state", {'lastDate': last, 'updatedAt': now.strftime("%Y-%m-%d %H:%M")})
    store.close()
    cnt = {s: sum(1 for p in picks.values() if p.get('status') == s) for s in (ST_WAIT, ST_ON, ST_END)}
    print(f"저장: 건 {len(changed_p)}개, 날 {len(changed_d)}개 바뀜 / 대기 {cnt[ST_WAIT]} · 추적중 {cnt[ST_ON]} · 종료 {cnt[ST_END]} / 주간 {weekly['week'] if weekly else '없음'}", flush=True)


if __name__ == "__main__":
    main()
