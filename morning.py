# -*- coding: utf-8 -*-
"""
JOIN-CHART 아침 거래량 겹침 — 평일 09:10(한국) 에 GitHub Actions 에서 실행. 관리자 화면 "아침 거래량 겹침"이 읽는 자료를 쌓는다.

  python morning.py                 지금 것을 Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON)
  python morning.py --at 0910       그 시각(한국) 전이면 그 시각까지 기다렸다가 받는다 (예약 실행용. 지났으면 바로 받는다)
  python morning.py --redo          오늘 것이 이미 있어도 다시 받아 바꾼다 (손으로 돌릴 때만)
  python morning.py --dry 파일.json  Firestore 대신 파일을 읽고 쓴다 (시험용)

하는 일
  그 시각의 회전율 상위: 코스피 100 + 코스닥 100. 네이버 목록의 전 종목에서 계산해 고른다.
        ETF·ETN·스팩·우선주·상장 펀드 제외(green.py 의 keep 과 같은 기준). 거래대금이 MIN_VALUE(억 원) 미만인 종목은 뺀다.
        회전율(%) = 거래대금 ÷ 시가총액 × 100.  거래대금·시가총액·거래량·현재가·전일 대비 % = 네이버 목록에 같이 오는 값.
        거래량 순위 = 예전 기준(거래량 상위 코스피 100 + 코스닥 100, 합쳐 200) 안의 순위. 그 안에 없으면 비운다.
        평소 대비 배수 = 그 시각까지의 거래대금 ÷ 직전 20거래일 평균 하루 거래대금.
              하루 거래대금은 받을 곳이 없어 야후 일봉의 (고가+저가+종가)÷3 × 거래량 으로 어림한다(겹친 종목만 계산).
  두 목록 중 하나라도 겹치는 종목만 남겨 회전율이 큰 순으로 쌓는다.
        녹색선 = green_days 의 가장 최근 날짜에서 기본 조건(base)인 종목
        위험선 = track_days 의 가장 최근 날짜에서 위험선 ±5% 안인 종목(새로 뽑힌 pick + 추적 중이라 안 뽑힌 tracking)
  겹친 종목마다 그 시각 기준으로 다시 계산한다(사이트와 같은 방식 — 야후 봉에 오늘 봉을 현재가로 씌움. api/analyze.py 865~883행):
        단기 상태 = 15분봉 변곡 10% 상방/하방, 장기 상태 = 일봉 변곡 30% 상방/하방
        녹색 선 값·선까지 % (녹색선 목록인 종목. green.py 의 calc), 위험선·위험선 대비 % (위험선 목록인 종목. track.py 의 analyze_one)
  날짜마다 문서 하나. 이미 있는 날짜는 건너뛴다. 휴장일·장 시작 전이면 저장하지 않는다.

green.py · track.py · api/analyze.py 의 함수를 그대로 불러 쓴다(그 파일들은 고치지 않음).
저장(Firestore): morning_days/{YYYYMMDD} / morning_meta/dates / morning_meta/state
기록(log)에는 건수만 찍는다 — 종목명은 찍지 않는다.
"""
import sys, time, collections
import datetime as _dt
from concurrent.futures import ThreadPoolExecutor

import track as T
import green as G

MIN_VALUE = 0         # 거래대금 하한(억 원). 이 값 미만인 종목은 대상에서 뺀다
TOPN = 100
AVG_DAYS = 20         # 평소 대비 배수의 기준: 직전 20거래일
THR_S = 0.10         # 단기(15분봉) 변곡 기준
OPEN_HM = "0900"
L_GREEN, L_RISK, L_BOTH = "녹색선", "위험선", "둘 다"
_KST = T._KST


def naver_now(market):
    """네이버 시가총액 목록 전체 쪽(green.py 의 naver_all 과 같은 주소). 쪽을 한꺼번에 받고, 전일 대비 % 도 같이 읽는다."""
    m = "KOSPI" if market == "코스피" else "KOSDAQ"
    def page(p):
        j = T._get_json(f"https://m.stock.naver.com/api/stocks/marketValue/{m}?page={p}&pageSize=100")
        if j is None: raise RuntimeError(f"종목 목록을 받지 못함: {market} {p}쪽")
        return j
    first = page(1)
    pages = (int(first.get("totalCount", 0)) + 99) // 100
    with ThreadPoolExecutor(max_workers=12) as ex:
        rest = list(ex.map(page, range(2, pages + 1)))
    out = []
    for j in [first] + rest:
        for x in j.get("stocks", []):
            out.append({'code': x.get("itemCode", ""), 'name': x.get("stockName", ""), 'type': x.get("stockEndType", ""), 'market': market,
                        'lvol': G._num(x.get("accumulatedTradingVolume")), 'lclose': G._num(x.get("closePrice")),
                        'chg': G._num(x.get("fluctuationsRatio")),
                        'lval': G._num(x.get("accumulatedTradingValueRaw")), 'lcap': G._num(x.get("marketValueRaw")),      # 원
                        'ldate': str(x.get("localTradedAt") or "")[:10].replace("-", "")})
    return out


def with_today(bars, day, price, minute):
    """야후 봉에 오늘 봉을 현재가로 씌운다 (api/analyze.py 865~883행과 같은 처리. 값은 LS 대신 네이버 현재가)."""
    if not bars: return bars
    bars = [b for b in bars if b['d'] <= day]
    if not bars: return bars
    if bars[-1]['d'] != day:
        bars.append({'d': day, 't': '0900', 'o': price, 'h': price, 'l': price, 'c': price})
    else:
        last = dict(bars[-1]); last['c'] = price
        if not minute:
            if price > last.get('h', 0): last['h'] = price
            if price < last.get('l', 999999999): last['l'] = price
        bars[-1] = last
    return bars


def avg_mult(val, d1, day):
    """평소 대비 배수 = 지금까지의 거래대금(원) ÷ 직전 20거래일 평균 하루 거래대금(야후 일봉으로 어림). 못 구하면 None"""
    past = [b for b in (d1 or []) if b['d'] < day][-AVG_DAYS:]
    if len(past) < AVG_DAYS or not val: return None
    avg = sum((b['h'] + b['l'] + b['c']) / 3 * b['v'] for b in past) / len(past)
    return round(val / avg, 2) if avg > 0 else None


def targets(lists, ldate):
    """(회전율 상위 코스피 100 + 코스닥 100, 예전 기준인 거래량 상위 200의 {종목코드: 순위})"""
    top = []; old = []
    for mk in ("코스피", "코스닥"):
        base = [x for x in lists[mk] if G.keep(x) and x['ldate'] == ldate and x['lvol']]
        bv = sorted(base, key=lambda x: -x['lvol'])
        if len(bv) < TOPN: raise RuntimeError(f"{mk} 거래량 있는 종목 {len(bv)}개")
        old += bv[:TOPN]
        bt = [x for x in base if x['lval'] and x['lcap'] and x['lval'] / 1e8 >= MIN_VALUE]
        for x in bt: x['turn'] = round(x['lval'] / x['lcap'] * 100, 2); x['_turn'] = x['lval'] / x['lcap']
        top += sorted(bt, key=lambda x: -x['_turn'])[:TOPN]
    old.sort(key=lambda x: -x['lvol'])
    vrank = {x['code']: i for i, x in enumerate(old, 1)}
    top.sort(key=lambda x: -x['_turn'])
    for i, x in enumerate(top, 1): x['vol'] = x['lvol']; x['turnRank'] = i; x['volRank'] = vrank.get(x['code'])
    return top, vrank


def one(S, it, day, m15, d1, m60, in_green, in_risk):
    """한 종목의 줄. 계산하지 못한 값은 None / ''."""
    price = it['lclose']
    r = {'code': it['code'], 'name': it['name'], 'market': it['market'], 'vol': int(it['vol']), 'volRank': it['volRank'],
         'turn': it['turn'], 'turnRank': it['turnRank'], 'value': round(it['lval'] / 1e8, 1), 'mcap': round(it['lcap'] / 1e8),
         'avgMult': avg_mult(it['lval'], d1, day),
         'price': price, 'chgPct': it['chg'], 'lists': L_BOTH if (in_green and in_risk) else (L_GREEN if in_green else L_RISK),
         'stateShort': '', 'stateLong': '', 'line': None, 'upPct': None, 'risk': None, 'riskDist': None}
    if not price or price <= 0: return r
    b15 = with_today(m15, day, price, True)
    if b15 and len(b15) >= 15:
        try:
            dd = S['build_drawings'](b15, kr=True)
            r['stateShort'] = '하방' if T.zig_down([float(b['c']) for b in dd['chart']], THR_S) else '상방'
        except Exception:
            pass
        if in_green:
            g, _ = G.calc(S, it, b15, price, day)
            if g: r['line'] = g['line']; r['upPct'] = g['upPct']
    bd = with_today(d1, day, price, False)
    if bd and len(bd) >= 15:
        a = T.analyze_one(S, {'code': it['code'], 'name': it['name'], 'market': it['market'], 'rank': 0}, bd, m60)
        r['stateLong'] = a['state']
        if in_risk and a['risk'] is not None:
            r['risk'] = round(a['risk'], 2); r['riskDist'] = a['riskDist']
    return r


def collect(read, S=None):
    """지금의 거래량 상위에서 두 목록과 겹치는 종목을 계산해 문서 하나로 돌려준다. 저장하지 않는다.
    read(모음, 문서 이름) → 문서(dict) 또는 None.  돌려주는 값: (문서, 시세를 못 받은 종목 수)"""
    lists = {mk: naver_now(mk) for mk in ("코스피", "코스닥")}
    at = _dt.datetime.now(_KST)                                   # 실제로 받은 시각
    ldate = collections.Counter(x['ldate'] for mk in lists for x in lists[mk] if x['ldate']).most_common(1)[0][0]
    top, vrank = targets(lists, ldate)

    gdates = sorted((read('green_meta', 'dates') or {}).get('list') or [])
    gdate = gdates[-1] if gdates else ''
    gset = {r.get('code') for r in ((read('green_days', gdate) or {}).get('rows') or []) if r.get('base')} if gdate else set()
    rdate = (read('track_meta', 'state') or {}).get('lastDate') or ''
    rset = {r.get('code') for r in ((read('track_days', rdate) or {}).get('rows') or []) if r.get('role') in ('pick', 'tracking')} if rdate else set()

    hit = [x for x in top if x['code'] in gset or x['code'] in rset]
    if S is None: S = T.load_site()

    def job(it):
        t = it['code'] + T.suffix(it['market'])
        return it, T.yfetch(t, "60d", "15m"), T.yfetch(t, "2y", "1d"), T.yfetch(t, "2y", "60m")
    rows = []; nofetch = 0
    with ThreadPoolExecutor(max_workers=10) as ex:
        for it, m15, d1, m60 in ex.map(job, hit):
            if m15 is None or d1 is None: nofetch += 1
            rows.append(one(S, it, ldate, m15, d1, m60, it['code'] in gset, it['code'] in rset))
    rows.sort(key=lambda r: r['turnRank'])
    counts = {'green': sum(1 for r in rows if r['lists'] == L_GREEN), 'risk': sum(1 for r in rows if r['lists'] == L_RISK),
              'both': sum(1 for r in rows if r['lists'] == L_BOTH), 'total': len(rows), 'target': len(top),
              'oldTotal': sum(1 for c in vrank if c in gset or c in rset)}       # 예전 기준(거래량 상위 200)일 때의 겹친 건수
    return {'date': ldate, 'fetchedAt': at.strftime("%Y-%m-%d %H:%M:%S"), 'greenDate': gdate, 'riskDate': rdate,
            'counts': counts, 'rows': rows}, nofetch


def main():
    a = sys.argv[1:]
    dry = a[a.index("--dry") + 1] if "--dry" in a else None
    at = a[a.index("--at") + 1] if "--at" in a and a.index("--at") + 1 < len(a) else ''
    redo = "--redo" in a

    st = T.FileStore(dry) if dry else T.FireStore()
    if dry: read = lambda c, k: st.data.get(c, {}).get(k)
    else:
        def read(c, k):
            s = st.db.collection(c).document(k).get()
            return s.to_dict() if s.exists else None

    today = _dt.datetime.now(_KST).strftime("%Y%m%d")
    dates = (read('morning_meta', 'dates') or {}).get('list') or []
    if today in dates and not redo:
        print(f"{today} 자료가 이미 있음 — 건너뜀"); return

    if len(at) == 4 and at.isdigit():                             # 그 시각까지 기다린다 (예약 실행은 일찍 시작해 여기서 시각을 맞춘다)
        now = _dt.datetime.now(_KST)
        goal = now.replace(hour=int(at[:2]), minute=int(at[2:]), second=0, microsecond=0)
        wait = (goal - now).total_seconds()
        if 0 < wait <= 3 * 3600:
            print(f"지금 {now.strftime('%H:%M:%S')} — {at[:2]}:{at[2:]} 까지 {int(wait)}초 기다림", flush=True)
            time.sleep(wait)

    now = _dt.datetime.now(_KST)
    if now.strftime("%H%M") < OPEN_HM:
        print(f"장 시작 전({now.strftime('%H:%M')}) — 저장하지 않고 끝냄"); return
    try:
        doc, nofetch = collect(read)
    except RuntimeError as e:
        raise SystemExit(f"{e} — 저장하지 않고 끝냄")
    if doc['date'] != today:
        print(f"오늘({today}) 거래가 없음(휴장일이거나 아직 장이 열리지 않음) — 저장하지 않고 끝냄"); return
    c = doc['counts']
    if nofetch > max(1, c['total'] * 0.2):
        raise SystemExit(f"시세를 받지 못한 종목 {nofetch}개 / 겹친 종목 {c['total']}개 — 저장하지 않고 끝냄")

    st.put('morning_days', today, doc)
    dates = sorted(set(dates + [today]))
    st.put('morning_meta', 'dates', {'list': dates})
    st.put('morning_meta', 'state', {'updatedAt': doc['fetchedAt'], 'lastDate': dates[-1]})
    st.close()
    print(f"{today} 저장: 받은 시각 {doc['fetchedAt'][11:]} / 회전율 상위 {c['target']} / 겹침 {c['total']}"
          f" (녹색선 {c['green']}, 위험선 {c['risk']}, 둘 다 {c['both']}) / 예전 기준(거래량 상위)이면 겹침 {c['oldTotal']} / 시세 못 받음 {nofetch}"
          f" / 녹색선 목록 {doc['greenDate'] or '없음'}, 위험선 목록 {doc['riskDate'] or '없음'}")


if __name__ == "__main__":
    main()
