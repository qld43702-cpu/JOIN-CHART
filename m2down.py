# -*- coding: utf-8 -*-
"""
JOIN-CHART 2일선 하향 조건 (일봉) — 평일 저녁 8시 10분, GitHub Actions(m2down.yml) 에서 실행 (green.py 저장이 끝난 뒤).
관리자 화면 "2일선 하향 조건 (일봉)"이 읽는 자료를 쌓는다.

  python m2down.py                    가장 최근에 끝난 거래일 것을 Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON)
  python m2down.py --date YYYYMMDD    지난 날짜 것을 쌓는다
  python m2down.py --redo             그 날짜 것이 이미 있어도 다시 계산해 바꾼다 (손으로 돌릴 때만)
  python m2down.py --dry 파일.json     Firestore 대신 파일을 읽고 쓴다 (시험용)

조건 (일봉)
  m2[i] = (c[i] + c[i-1]) / 2
  신호 봉: h[i] >= h[i-1] 이고 m2[i] < m2[i-1]
  뽑는 날을 포함한 최근 10거래일 안에 신호 봉이 한 번이라도 있으면 "해당".

대상: green.py 가 네 조건을 걸기 전에 훑는 범위와 같다 — 코스피·코스닥 각각 그날 거래량 상위 100종목(ETF·ETN·스팩·우선주·상장 펀드 제외).
      고르는 방법도 green.py 와 같다(당일은 네이버 목록의 그날 거래량, 지난 날짜는 야후 일봉 거래량). green.py 의 함수를 그대로 불러 쓴다(그 파일은 고치지 않음).
일봉: 네이버 일봉(track.py 가 쓰는 주소). 저장하는 종가도 네이버 값. 일봉을 못 받았거나 그날 봉이 없는 종목은 건너뛰고 건수만 센다.
      네이버 일봉은 저녁 8시까지 값이 바뀌므로 당일 것은 저녁 8시 뒤에만 쌓는다.
모양: 목록에 든 종목마다 "상향 모양"(shape_days) 이 최근 10거래일 안에 있었는지와 가장 최근 모양 날짜를 함께 쌓는다(표시만. 같은 네이버 일봉으로 계산).
위험선 근처: 새로 계산하지 않는다. 같은 날짜의 track_days(추적 리포트, track.py 가 쌓음) 문서에서 그날 위험선 ±5% 안이던 종목
      (role 이 pick = 그날 새로 뽑힘, tracking = 이미 추적 중이라 새로 뽑지 않음)이면 True, 아니면 False. 그날 문서가 없으면 None(값 없음). 읽기만 한다.
겹침: 같은 날짜의 green_days 문서에서 기본 조건(base)인 종목이면 True, 아니면 False. 그날 green_days 문서가 없으면 None(값 없음).
저장(Firestore): m2down_days/{YYYYMMDD} / m2down_meta/dates · state.  "해당"인 종목만 줄로 쌓는다.
상향 모양 (일봉): 같은 실행에서 같은 일봉으로, 모양 봉이 최근 10거래일 안에 있는 종목을 따로 쌓는다(관리자 화면 "상향 모양 (일봉)").
      m2up_days/{YYYYMMDD} / m2up_meta/dates · state.  종목마다 2일선 하향 조건 해당 여부·가장 최근 하향 신호 날짜·겹침을 함께 둔다.
기록(log)에는 건수만 찍는다 — 종목명·종목코드는 찍지 않는다.
"""
import sys, re, time
import collections
import datetime as _dt
from concurrent.futures import ThreadPoolExecutor

import track as T
import green as G

TOPN = G.TOPN         # 시장마다 거래량 상위 100
WINDOW = 10           # 뽑는 날 포함 최근 10거래일
_KST = T._KST


def signal_days(bars, day):
    """일봉 → (그날 종가, 최근 10거래일 안의 신호 봉 날짜들). 그날 봉이 없으면 None"""
    b = [x for x in (bars or []) if x['d'] <= day]
    if len(b) < 3 or b[-1]['d'] != day: return None
    m2 = [None] + [(b[i]['c'] + b[i - 1]['c']) / 2 for i in range(1, len(b))]
    hits = [b[i]['d'] for i in range(max(2, len(b) - WINDOW), len(b)) if b[i]['h'] >= b[i - 1]['h'] and m2[i] < m2[i - 1]]
    return float(b[-1]['c']), hits


def shape_days(bars, day):
    """상향 모양: m2[s] > m2[s-1] 이고 l[s] < l[s-1] 이고, 앞 봉이 그 앞 봉의 고가와 저가 안에 들어 있다
    (h[s-1] <= h[s-2] 이고 l[s-1] >= l[s-2]. 고가와 저가가 둘 다 같은 경우는 제외).
    "상향 모양 (일봉)" 목록과 "2일선 하향 조건 (일봉)" 의 모양 표시가 모두 이 계산을 쓴다.
    일봉 → 최근 10거래일 안의 모양 봉 날짜들"""
    b = [x for x in (bars or []) if x['d'] <= day]
    if len(b) < 3 or b[-1]['d'] != day: return []
    m2 = [None] + [(b[i]['c'] + b[i - 1]['c']) / 2 for i in range(1, len(b))]
    def inside(p, q):                      # 앞 봉 p 가 그 앞 봉 q 의 고가와 저가 안에 들어 있다 (고가·저가가 둘 다 같은 경우는 제외)
        return p['h'] <= q['h'] and p['l'] >= q['l'] and not (p['h'] == q['h'] and p['l'] == q['l'])
    return [b[i]['d'] for i in range(max(2, len(b) - WINDOW), len(b))
            if m2[i] > m2[i - 1] and b[i]['l'] < b[i - 1]['l'] and inside(b[i - 1], b[i - 2])]


def naver_day(code, day):
    """네이버 일봉 (track.py 가 쓰는 주소). day 까지의 봉만. 못 받으면 None"""
    d0 = (_dt.datetime.strptime(day, "%Y%m%d") - _dt.timedelta(days=90)).strftime("%Y%m%d")
    d2 = (_dt.datetime.strptime(day, "%Y%m%d") + _dt.timedelta(days=1)).strftime("%Y%m%d")
    j = T._get_json(f"https://api.stock.naver.com/chart/domestic/item/{code}/day?startDateTime={d0}0000&endDateTime={d2}0000")
    if not isinstance(j, list): return None
    out = []
    for k in j:
        try:
            if not isinstance(k, dict) or not k.get('localDate') or k['localDate'] > day: continue
            out.append({'d': k['localDate'], 'o': float(k['openPrice']), 'h': float(k['highPrice']), 'l': float(k['lowPrice']), 'c': float(k['closePrice'])})
        except Exception: continue
    out.sort(key=lambda x: x['d'])
    return out or None


def targets(day):
    """green.py main 과 같은 방법으로 고른 대상 (그날 거래량 상위 코스피 100 + 코스닥 100). 돌려주는 값: (대상, 날짜, 당일 계산인가)"""
    lists = {}
    for mk in ("코스피", "코스닥"):
        lists[mk], _ = G.naver_all(mk)
    ldate = collections.Counter(x['ldate'] for mk in lists for x in lists[mk] if x['ldate']).most_common(1)[0][0]
    live = day is None or day == ldate
    if day is None: day = ldate
    uni = [x for mk in lists for x in lists[mk] if G.keep(x)]
    if live:
        for x in uni: x['vol'] = x['lvol'] if x['ldate'] == day else None
    else:
        with ThreadPoolExecutor(max_workers=12) as ex:
            vols = list(ex.map(lambda x: G.yahoo_vol(x['code'] + T.suffix(x['market']), day), uni))
        for _ in range(2):
            bad = [i for i, v in enumerate(vols) if v == "ERR"]
            if not bad: break
            time.sleep(5)
            for i in bad: vols[i] = G.yahoo_vol(uni[i]['code'] + T.suffix(uni[i]['market']), day)
        nbad = sum(1 for v in vols if v == "ERR")
        if nbad > len(uni) * 0.02: raise SystemExit(f"거래량을 받지 못한 종목 {nbad}개 — 저장하지 않고 끝냄")
        for x, v in zip(uni, vols): x['vol'] = None if v == "ERR" else v
    items = []
    for mk in ("코스피", "코스닥"):
        sub = sorted([x for x in uni if x['market'] == mk and x['vol']], key=lambda x: -x['vol'])
        if len(sub) < TOPN: raise SystemExit(f"{mk} 거래량 있는 종목 {len(sub)}개 — 저장하지 않고 끝냄")
        items += sub[:TOPN]
    return items, day, live


def main():
    a = sys.argv[1:]
    dry = a[a.index("--dry") + 1] if "--dry" in a else None
    day = a[a.index("--date") + 1] if "--date" in a and a.index("--date") + 1 < len(a) else ''
    day = day if re.fullmatch(r"\d{8}", day or '') else None
    redo = "--redo" in a

    items, day, live = targets(day)
    nowk = _dt.datetime.now(_KST)
    if live and day == nowk.strftime("%Y%m%d") and nowk.strftime("%H%M") < "2000":
        print(f"네이버 일봉이 저녁 8시까지 바뀌어 {day} 자료가 아직 끝나지 않음 — 저장하지 않고 끝냄"); return

    st = T.FileStore(dry) if dry else T.FireStore()
    if dry: read = lambda c, k: st.data.get(c, {}).get(k)
    else:
        def read(c, k):
            s = st.db.collection(c).document(k).get()
            return s.to_dict() if s.exists else None
    dates = (read('m2down_meta', 'dates') or {}).get('list') or []
    udates = (read('m2up_meta', 'dates') or {}).get('list') or []          # 상향 모양 (일봉) 목록
    do_dn = redo or day not in dates; do_up = redo or day not in udates
    if not do_dn and not do_up:
        print(f"{day} 자료가 이미 있음 — 건너뜀"); return

    gdoc = read('green_days', day)                               # 같은 날짜의 녹색선 아래 종목 (없으면 겹침은 값 없음)
    gset = {r.get('code') for r in (gdoc.get('rows') or []) if r.get('base')} if gdoc else None

    tdoc = read('track_days', day)                               # 같은 날짜의 추적 리포트 (없으면 위험선 근처는 값 없음)
    rset = {r.get('code') for r in (tdoc.get('rows') or []) if r.get('role') in ('pick', 'tracking')} if tdoc else None
    risk = lambda code: None if rset is None else (code in rset)

    def job(it): return it, naver_day(it['code'], day)
    rows = []; urows = []; nofetch = 0; nobar = 0; got = 0
    with ThreadPoolExecutor(max_workers=4) as ex:
        for it, d1 in ex.map(job, items):
            if not d1: nofetch += 1; continue
            r = signal_days(d1, day)
            if r is None: nobar += 1; continue
            got += 1
            close, hits = r
            sh = shape_days(d1, day)
            if sh:                                                     # 상향 모양 (일봉) 목록: 모양 봉이 최근 10거래일 안에 있으면 든다
                urows.append({'code': it['code'], 'name': it['name'], 'market': it['market'], 'close': close,
                              'lastShape': sh[-1], 'count': len(sh),
                              'down': bool(hits), 'downLast': hits[-1] if hits else None,
                              'overlap': None if gset is None else (it['code'] in gset), 'risk': risk(it['code'])})
            if not hits: continue
            rows.append({'code': it['code'], 'name': it['name'], 'market': it['market'], 'close': close,
                         'lastSignal': hits[-1], 'count': len(hits),
                         'shape': bool(sh), 'shapeLast': sh[-1] if sh else None,
                         'overlap': None if gset is None else (it['code'] in gset), 'risk': risk(it['code'])})
    if got < len(items) * 0.8:
        raise SystemExit(f"일봉을 받지 못한 종목 {nofetch}개, 그날 봉이 없는 종목 {nobar}개 / 대상 {len(items)}개 — 저장하지 않고 끝냄")

    rows.sort(key=lambda r: (r['lastSignal'], r['count']), reverse=True)      # 최근 신호 날짜가 가까운 순, 같으면 신호 횟수 많은 순
    now = nowk.strftime("%Y-%m-%d %H:%M")
    counts = {'target': len(items), 'checked': got, 'noFetch': nofetch, 'noBar': nobar, 'hit': len(rows),
              'overlap': None if gset is None else sum(1 for r in rows if r['overlap']),
              'shape': sum(1 for r in rows if r['shape']),
              'shapeOverlap': None if gset is None else sum(1 for r in rows if r['shape'] and r['overlap']),
              'risk': None if rset is None else sum(1 for r in rows if r['risk']),
              'riskOverlap': None if rset is None or gset is None else sum(1 for r in rows if r['risk'] and r['overlap']),
              'volSrc': '네이버' if live else '야후'}
    if do_dn:
        st.put('m2down_days', day, {'date': day, 'updatedAt': now, 'greenSaved': gset is not None, 'trackSaved': rset is not None, 'counts': counts, 'rows': rows})
        dates = sorted(set(dates + [day]))
        st.put('m2down_meta', 'dates', {'list': dates})
        st.put('m2down_meta', 'state', {'updatedAt': now, 'lastDate': dates[-1]})
    urows.sort(key=lambda r: (r['lastShape'], r['count']), reverse=True)     # 최근 모양 날짜가 가까운 순, 같으면 모양 횟수 많은 순
    ucounts = {'target': len(items), 'checked': got, 'noFetch': nofetch, 'noBar': nobar, 'hit': len(urows),
               'down': sum(1 for r in urows if r['down']),
               'overlap': None if gset is None else sum(1 for r in urows if r['overlap']),
               'downOverlap': None if gset is None else sum(1 for r in urows if r['down'] and r['overlap']),
               'risk': None if rset is None else sum(1 for r in urows if r['risk']),
               'riskOverlap': None if rset is None or gset is None else sum(1 for r in urows if r['risk'] and r['overlap']),
               'volSrc': '네이버' if live else '야후'}
    if do_up:
        st.put('m2up_days', day, {'date': day, 'updatedAt': now, 'greenSaved': gset is not None, 'trackSaved': rset is not None, 'counts': ucounts, 'rows': urows})
        udates = sorted(set(udates + [day]))
        st.put('m2up_meta', 'dates', {'list': udates})
        st.put('m2up_meta', 'state', {'updatedAt': now, 'lastDate': udates[-1]})
    st.close()
    ov = "값 없음(그날 녹색선 목록 없음)" if gset is None else str(counts['overlap'])
    nv = lambda v: '값 없음' if v is None else v
    if do_up: print(f"{day} 상향 모양 저장: 대상 {len(items)} / 모양 해당 {len(urows)} / 그중 하향 조건 해당 {ucounts['down']} / 그중 녹색선 겹침 {nv(ucounts['overlap'])} / 셋 다 {nv(ucounts['downOverlap'])} / 위험선 근처 {nv(ucounts['risk'])} / 위험선 근처이면서 겹침 {nv(ucounts['riskOverlap'])}", flush=True)
    if not do_dn: return
    print(f"{day} 저장: 대상 {len(items)} / 일봉 확인 {got} / 일봉 못 받음 {nofetch} / 그날 봉 없음 {nobar} / 해당 {len(rows)} / 겹침 {ov} / 모양 있음 {counts['shape']} / 모양 있음이면서 겹침 {nv(counts['shapeOverlap'])} / 위험선 근처 {nv(counts['risk'])} / 위험선 근처이면서 겹침 {nv(counts['riskOverlap'])}", flush=True)


if __name__ == "__main__":
    main()
