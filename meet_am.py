# -*- coding: utf-8 -*-
"""
JOIN-CHART 녹색선 만남 · 아침 받기 — 평일 09:15(한국), GitHub Actions(meet_am.yml) 에서 실행.
관리자 화면 "녹색선 만남"의 테마 단추 줄(아침 등락률 순)과 "아침 %" 칸이 읽는 자료를 쌓는다. 회원이 보는 사이트와 다른 메뉴는 건드리지 않는다.
열쇠가 필요 없다(네이버 공개 주소만 읽는다).

  python meet_am.py                 지금 것을 Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON)
  python meet_am.py --wait          09:15:00(한국) 전이면 그 시각까지 기다렸다가 받는다 (예약 실행용. 지났으면 바로 받는다)
  python meet_am.py --redo          이미 있어도 다시 받아 바꾼다 (손으로 돌릴 때만)
  python meet_am.py --test          시험 저장: 문서에 test = True 를 적는다. 진짜 저장분이 이미 있으면 건드리지 않는다
  python meet_am.py --delete        가장 최근 날짜의 시험 저장분(test = True)만 지운다. 진짜 저장분은 지우지 않는다
  python meet_am.py --fill          09:15 에 받지 못한 날, 그날 안에 나중에 채운다: 종목마다 네이버 1분봉에서 09:15:00 의 가격을 잡는다. 진짜 저장분이 이미 있으면 건드리지 않는다
  python meet_am.py --dry 파일.json  Firestore 대신 파일을 읽고 쓴다 (시험용)

받는 것 (09:15:00 에 맞춰)
  테마: 네이버 테마 목록의 테마별 등락률 (m.stock.naver.com/api/stocks/theme 의 changeRate, 네이버 값 그대로). 테마 전부.
  종목: 가장 최근 "녹색선 만남" 저장분(전 거래일 저녁 목록)에 든 종목들의 그 시각 현재가 · 전일 대비 등락률 · 그때까지의 거래대금(원)
        (네이버 시가총액 목록 — morning.py 의 naver_now 그대로).
저장(Firestore): meet_am/{녹색선 만남 저장분 날짜 YYYYMMDD} — 그 목록에 묶어 쌓는다. meet_am_meta/state 에 마지막 실행.
  meetDate 묶인 목록 날짜 · amDate 아침 날짜 · slot "0915" · fetchedAt 실제로 받기 시작한 시각 · doneAt 다 받은 시각 · test 시험인가
  themes [{name, chg}] · stocks {종목코드: {p 현재가, chg 전일 대비 %, val 거래대금(원)}} · counts
장이 열리지 않는 날(네이버 목록의 거래일이 오늘이 아님)과 장 시작 전에는 저장하지 않는다.
가장 최근 저장분의 날짜가 오늘이면(그날 저녁 목록이 이미 쌓인 뒤) 아침 자료가 아니므로 저장하지 않는다 — 시험 저장은 예외.
나중에 채우기(--fill): 종목의 가격 = 네이버 1분봉(봉 이름 = 그 1분의 시작 시각)의 09:15 봉 시가, 그 봉이 없으면 09:15 앞의 마지막 봉 종가(= 09:15:00 에 보이던 현재가).
  등락률 = 그 가격 ÷ 네이버 일봉의 앞 거래일 종가 − 1 (소수 둘째 자리). 09:15 앞에 거래가 없던 종목은 넣지 않는다. 거래대금(val)은 구하지 않는다(None).
  테마 등락률은 네이버가 지난 시각의 값을 주지 않아 채우지 않는다(themes = 빈 목록). 지금 시각의 값을 대신 넣지 않는다.
  문서에 late = True, filledAt(채운 시각)을 적고, fetchedAt 에는 "09:15 기준, 나중에 채움 hh:mm:ss" 를 적어 구분한다.
기록(log)에는 건수와 시각만 찍는다 — 종목명·종목코드는 찍지 않는다.
"""
import sys, time, collections
import datetime as _dt
from concurrent.futures import ThreadPoolExecutor

import track as T
import morning as MO
import theme as TH

_KST = T._KST
SLOT = "0915"
OPEN_HM = "0900"


def read(st, coll, key):
    if hasattr(st, 'db'):
        s = st.db.collection(coll).document(key).get()
        return s.to_dict() if s.exists else None
    return st.all(coll).get(key)


def naver_theme_rates():
    """네이버 테마 목록 전부의 등락률. [{'name', 'chg'}] — 못 받으면 None"""
    out = []; page = 1
    while page < 30:
        j = T._get_json(f"{TH.NTHEME}?page={page}&pageSize=100")
        if j is None: return None
        g = j.get("groups") or []
        for x in g:
            if not x.get('name'): continue
            try: chg = float(str(x.get('changeRate')).replace(',', ''))
            except Exception: chg = None
            out.append({'name': str(x['name']).strip(), 'chg': chg})
        if not g or len(out) >= int(j.get("totalCount") or 0): break
        page += 1
    return out


def at_slot(code, today):
    """네이버 1분봉 · 일봉으로 그 종목의 09:15:00 가격과 전일 대비 %. 돌려주는 값: {'p', 'chg', 'val': None} / 'none' = 09:15 앞에 거래 없음 / None = 못 받음"""
    hm = SLOT
    j = T._get_json(f"https://api.stock.naver.com/chart/domestic/item/{code}/minute?startDateTime={today}0900&endDateTime={today}{hm}")
    d0 = (_dt.datetime.strptime(today, "%Y%m%d") - _dt.timedelta(days=20)).strftime("%Y%m%d")
    dj = T._get_json(f"https://api.stock.naver.com/chart/domestic/item/{code}/day?startDateTime={d0}0000&endDateTime={today}0000")
    if not isinstance(j, list) or not isinstance(dj, list): return None
    try:
        prev = [float(k['closePrice']) for k in sorted(dj, key=lambda k: k.get('localDate') or '') if k.get('localDate') and k['localDate'] < today]
        bars = sorted((k for k in j if str(k.get('localDateTime') or '')[:8] == today and str(k['localDateTime'])[8:12] <= hm), key=lambda k: k['localDateTime'])
        if not prev or not prev[-1]: return None
        if not bars: return 'none'
        last = bars[-1]
        p = float(last['openPrice']) if str(last['localDateTime'])[8:12] == hm else float(last['currentPrice'])
    except Exception: return None
    if not p: return None
    return {'p': p, 'chg': round((p / prev[-1] - 1) * 100, 2), 'val': None}


def fill(st, mdate, old):
    """09:15 에 받지 못한 날을 그날 안에 나중에 채운다 (종목만. 테마 등락률은 지난 시각 값을 구할 수 없어 비운다)"""
    if old and not old.get('test'):
        print(f"{mdate} 에 묶인 아침 자료가 이미 있음 (받은 시각 {old.get('fetchedAt')}) — 건너뜀"); return
    at = _dt.datetime.now(_KST); today = at.strftime("%Y%m%d")
    if at.strftime("%H%M") <= SLOT:
        print(f"아직 {SLOT[:2]}:{SLOT[2:]} 전({at.strftime('%H:%M')}) — 저장하지 않고 끝냄"); return
    if mdate >= today:
        print(f"가장 최근 저장분({mdate})이 오늘 것이라 아침 자료가 아님 — 저장하지 않고 끝냄"); return
    doc = read(st, 'meet_days', mdate) or {}
    codes = sorted({r.get('code') for r in (doc.get('rows') or []) if r.get('code')})
    with ThreadPoolExecutor(max_workers=4) as ex:
        got = dict(zip(codes, ex.map(lambda c: at_slot(c, today), codes)))
    for _ in range(3):                                            # 못 받은 종목만 쉬었다가 다시 받는다
        bad = [c for c in codes if got[c] is None]
        if not bad: break
        time.sleep(5)
        for c in bad: got[c] = at_slot(c, today)
    stocks = {c: v for c, v in got.items() if isinstance(v, dict)}
    if not stocks:
        print(f"오늘({today}) {SLOT[:2]}:{SLOT[2:]} 앞의 분봉이 하나도 없음(휴장일이거나 분봉을 받지 못함) — 저장하지 않고 끝냄"); return
    done = _dt.datetime.now(_KST)
    counts = {'themes': 0, 'themesWithRate': 0, 'listStocks': len(codes), 'stocks': len(stocks),
              'noTrade': sum(1 for v in got.values() if v == 'none'), 'noFetch': sum(1 for v in got.values() if v is None),
              'secs': round((done - at).total_seconds(), 1)}
    stamp = f"{at.strftime('%Y-%m-%d')} {SLOT[:2]}:{SLOT[2:]} 기준, 나중에 채움 {at.strftime('%H:%M:%S')}"
    out = {'meetDate': mdate, 'amDate': today, 'slot': SLOT, 'fetchedAt': stamp, 'doneAt': done.strftime("%Y-%m-%d %H:%M:%S"),
           'late': True, 'filledAt': at.strftime("%Y-%m-%d %H:%M:%S"), 'src': '네이버 1분봉 · 일봉',
           'test': False, 'themes': [], 'stocks': stocks, 'counts': counts}
    st.put('meet_am', mdate, out)
    st.put('meet_am_meta', 'state', {'meetDate': mdate, 'amDate': today, 'fetchedAt': stamp, 'doneAt': out['doneAt'], 'late': True})
    st.close()
    print(f"{mdate} 목록에 묶어 저장 (나중에 채움): 아침 날짜 {today} / {SLOT[:2]}:{SLOT[2:]} 기준 / 채운 시각 {at.strftime('%H:%M:%S')} ({counts['secs']}초)"
          f" / 목록 종목 {counts['listStocks']}개 가운데 채움 {counts['stocks']}개 · {SLOT[:2]}:{SLOT[2:]} 앞 거래 없음 {counts['noTrade']}개 · 못 받음 {counts['noFetch']}개"
          f" / 테마 등락률은 지난 시각 값을 구할 수 없어 채우지 않음", flush=True)


def main():
    a = sys.argv[1:]
    dry = a[a.index("--dry") + 1] if "--dry" in a else None
    test = "--test" in a; redo = "--redo" in a
    st = T.FileStore(dry) if dry else T.FireStore()
    dates = sorted((read(st, 'meet_meta', 'dates') or {}).get('list') or [])
    if not dates:
        print("녹색선 만남 저장분이 없음 — 저장하지 않고 끝냄"); return
    mdate = dates[-1]
    old = read(st, 'meet_am', mdate)

    if "--delete" in a:
        if old and old.get('test'):
            st.delete('meet_am', mdate); st.close()
            print(f"{mdate} 에 묶인 시험 저장분을 지움")
        else:
            print(f"{mdate} 에 묶인 시험 저장분이 없음 — 아무것도 지우지 않음")
        return

    if "--fill" in a:
        fill(st, mdate, old); return

    if old and not old.get('test') and (test or not redo):
        print(f"{mdate} 에 묶인 아침 자료가 이미 있음 (받은 시각 {old.get('fetchedAt')}) — 건너뜀"); return

    if "--wait" in a:                                             # 그 시각까지 기다린다 (예약 실행은 일찍 시작해 여기서 시각을 맞춘다)
        now = _dt.datetime.now(_KST)
        goal = now.replace(hour=int(SLOT[:2]), minute=int(SLOT[2:]), second=0, microsecond=0)
        wait = (goal - now).total_seconds()
        if 0 < wait <= 3 * 3600:
            print(f"지금 {now.strftime('%H:%M:%S')} — {SLOT[:2]}:{SLOT[2:]}:00 까지 {int(wait)}초 기다림", flush=True)
            time.sleep(wait)

    at = _dt.datetime.now(_KST)                                   # 실제로 받기 시작한 시각
    today = at.strftime("%Y%m%d")
    if at.strftime("%H%M") < OPEN_HM:
        print(f"장 시작 전({at.strftime('%H:%M')}) — 저장하지 않고 끝냄"); return
    if mdate >= today and not test:
        print(f"가장 최근 저장분({mdate})이 오늘 것이라 아침 자료가 아님 — 저장하지 않고 끝냄"); return

    themes = naver_theme_rates()
    if not themes or len(themes) < 50: raise SystemExit("네이버 테마 목록을 받지 못함 — 저장하지 않고 끝냄")
    try: lists = {mk: MO.naver_now(mk) for mk in ("코스피", "코스닥")}
    except RuntimeError as e: raise SystemExit(f"{e} — 저장하지 않고 끝냄")
    done = _dt.datetime.now(_KST)
    ldate = collections.Counter(x['ldate'] for mk in lists for x in lists[mk] if x['ldate']).most_common(1)[0][0]
    if ldate != today:
        print(f"오늘({today}) 거래가 없음(휴장일이거나 아직 장이 열리지 않음) — 저장하지 않고 끝냄"); return

    doc = read(st, 'meet_days', mdate) or {}
    codes = sorted({r.get('code') for r in (doc.get('rows') or []) if r.get('code')})
    now_by = {x['code']: x for mk in lists for x in lists[mk]}
    stocks = {}
    for c in codes:
        x = now_by.get(c)
        if x and x['ldate'] == today and x['lclose']:
            stocks[c] = {'p': x['lclose'], 'chg': x['chg'], 'val': x['lval']}
    counts = {'themes': len(themes), 'themesWithRate': sum(1 for t in themes if t['chg'] is not None),
              'listStocks': len(codes), 'stocks': len(stocks), 'secs': round((done - at).total_seconds(), 1)}
    out = {'meetDate': mdate, 'amDate': today, 'slot': SLOT, 'fetchedAt': at.strftime("%Y-%m-%d %H:%M:%S"), 'doneAt': done.strftime("%Y-%m-%d %H:%M:%S"),
           'test': test, 'themes': themes, 'stocks': stocks, 'counts': counts}
    st.put('meet_am', mdate, out)
    if not test:
        st.put('meet_am_meta', 'state', {'meetDate': mdate, 'amDate': today, 'fetchedAt': out['fetchedAt'], 'doneAt': out['doneAt']})
    st.close()
    print(f"{mdate} 목록에 묶어 저장{' (시험)' if test else ''}: 아침 날짜 {today} / 받기 시작 {out['fetchedAt'][11:]} · 다 받음 {out['doneAt'][11:]} ({counts['secs']}초)"
          f" / 테마 {counts['themes']}개 (등락률 있음 {counts['themesWithRate']}) / 목록 종목 {counts['listStocks']}개 가운데 값 받음 {counts['stocks']}개", flush=True)


if __name__ == "__main__":
    main()
