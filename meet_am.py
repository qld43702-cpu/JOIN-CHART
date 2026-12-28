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
  python meet_am.py --fill          09:15 에 받지 못한 날, 그날 안에 나중에 채운다: 종목마다 네이버 1분봉에서 09:15:00 의 가격을 잡는다. 진짜 저장분이 이미 있으면 건드리지 않는다.
                                    저장분이 이미 있으면 저장된 종목 값은 그대로 두고, 대상 종목 가운데 값이 없는 종목만 분봉의 09:15 값으로 더 받아 테마 등락률을 다시 구해 넣는다
  python meet_am.py --show          읽기만: 가장 최근 날짜 저장분의 테마 등락률 건수와 위 · 아래 10개를 찍는다
  python meet_am.py --dry 파일.json  Firestore 대신 파일을 읽고 쓴다 (시험용)

받는 것 (09:15:00 에 맞춰)
  종목: 대상 종목(targets) = 저장돼 있는 모든 날짜의 "녹색선 만남" 목록에 한 번이라도 걸린 종목 전부(같은 종목은 한 번)의 그 시각 현재가 · 전일 대비 등락률 · 그때까지의 거래대금(원)
        (네이버 시가총액 목록 — track.py 의 naver_now).
  테마 등락률: 따로 받지 않고 위 종목 값으로 구한다(theme_rates) — 테마마다, 그 테마로 묶인 대상 종목들의 등락률 평균.
        테마 묶기는 가장 최근 목록이 쓴 테마 구성 그대로(최근 목록의 줄에 붙어 있는 themes, 그 전 목록에만 걸렸던 종목은 같은 테마 갱신본의 구성).
        대상 종목이 하나뿐인 테마는 그 종목의 등락률. 값이 있는 대상 종목이 하나도 없는 테마는 넣지 않는다. 네이버의 테마 전체 등락률은 쓰지 않는다.
저장(Firestore): meet_am/{녹색선 만남 저장분 날짜 YYYYMMDD} — 그 목록에 묶어 쌓는다. meet_am_meta/state 에 마지막 실행.
  meetDate 묶인 목록 날짜 · amDate 아침 날짜 · slot "0915" · fetchedAt 실제로 받기 시작한 시각 · doneAt 다 받은 시각 · test 시험인가
  themes [{name, chg, n 평균에 든 대상 종목 수}] · stocks {종목코드: {p 현재가, chg 전일 대비 %, val 거래대금(원)}} · counts
  past [{code, name, market, last 마지막으로 걸린 날짜, themes [테마 이름]}] = 가장 최근 목록에는 없지만 그 전 목록에 걸렸던 종목 (화면이 테마 단추 아래에 따로 보여 준다)
장이 열리지 않는 날(네이버 목록의 거래일이 오늘이 아님)과 장 시작 전에는 저장하지 않는다.
가장 최근 저장분의 날짜가 오늘이면(그날 저녁 목록이 이미 쌓인 뒤) 아침 자료가 아니므로 저장하지 않는다 — 시험 저장은 예외.
나중에 채우기(--fill): 종목의 가격 = 네이버 1분봉(봉 이름 = 그 1분의 시작 시각)의 09:15 봉 시가, 그 봉이 없으면 09:15 앞의 마지막 봉 종가(= 09:15:00 에 보이던 현재가).
  등락률 = 그 가격 ÷ 네이버 일봉의 앞 거래일 종가 − 1 (소수 둘째 자리). 09:15 앞에 거래가 없던 종목은 넣지 않는다. 거래대금(val)은 구하지 않는다(None).
  테마 등락률은 평소와 같은 방법(theme_rates)으로, 그렇게 채운 종목 값으로 구한다.
  문서에 late = True, filledAt(채운 시각)을 적고, fetchedAt 에는 "09:15 기준, 나중에 채움 hh:mm:ss" 를 적어 구분한다.
기록(log)에는 건수와 시각만 찍는다 — 종목명·종목코드는 찍지 않는다(--show 는 테마 이름을 찍는다).
"""
import sys, time, collections
import datetime as _dt
from concurrent.futures import ThreadPoolExecutor

import track as T

_KST = T._KST
SLOT = "0915"
OPEN_HM = "0900"
# 정규시장이 늦게 열리는 날: 날짜 → (여는 시각, 받는 시각). 그날만 SLOT · OPEN_HM 을 바꿔 쓴다 (admin.html 의 MT_OPEN, api/admin.py 의 _LATE_OPEN 과 같은 날짜)
LATE_OPEN = {"20270104": ("1000", "1015")}   # 새해 첫 거래일 10:00 개장 → 10:15 에 받는다


def read(st, coll, key):
    if hasattr(st, 'db'):
        s = st.db.collection(coll).document(key).get()
        return s.to_dict() if s.exists else None
    return st.all(coll).get(key)


def targets(st, mdate, doc):
    """대상 종목 = 저장돼 있는 모든 날짜(mdate 까지)의 목록에 한 번이라도 걸린 종목. 같은 종목은 한 번.
    돌려주는 값: (가장 최근 목록의 종목코드들, 그 전 목록에만 걸렸던 종목들 [{'code', 'name', 'market', 'last' 마지막으로 걸린 날짜, 'themes' [테마 이름]}])
    그 전 목록 종목의 테마는 가장 최근 목록이 쓴 테마 구성(그 목록의 theme.date 갱신본) 그대로 붙인다. 그 갱신본을 못 읽으면 마지막으로 걸린 날의 줄에 붙어 있던 테마."""
    cur = sorted({r.get('code') for r in (doc.get('rows') or []) if r.get('code')})
    days = st.all('meet_days'); last = {}
    for d in sorted(days):
        if d >= mdate: continue
        for r in (days[d].get('rows') or []):
            c = r.get('code')
            if c and c not in cur:
                last[c] = {'code': c, 'name': r.get('name'), 'market': r.get('market'), 'last': d, 'themes': [x.get('n') for x in (r.get('themes') or []) if x.get('n')]}
    tdate = (doc.get('theme') or {}).get('date')
    th = read(st, 'theme_weeks', tdate) if tdate else None
    if th:
        by = {}
        for t in (th.get('themes') or []):
            for s in (t.get('stocks') or []):
                if t.get('name'): by.setdefault(s.get('code'), []).append(t['name'])
        for c in last: last[c]['themes'] = by.get(c, [])
    return cur, [last[c] for c in sorted(last)]


def theme_rates(doc, stocks, past=()):
    """테마 등락률 = 그 테마로 묶인 대상 종목들의 아침 등락률 평균 (같은 종목은 한 번. 값이 없는 종목은 뺀다).
    doc = 가장 최근 목록(meet_days 문서), stocks = {종목코드: {'chg'}}, past = 그 전 목록에만 걸렸던 종목들(targets 의 둘째 값).
    돌려주는 값: [{'name', 'chg', 'n' 평균에 든 대상 종목 수}] — 그 목록의 테마 순위표 순서"""
    by = collections.OrderedDict()
    for t in ((doc.get('theme') or {}).get('list') or []):
        if t.get('name'): by[t['name']] = {}
    for r in (doc.get('rows') or []):
        v = (stocks.get(r.get('code')) or {}).get('chg')
        if v is None: continue
        for x in (r.get('themes') or []):
            if x.get('n'): by.setdefault(x['n'], {})[r['code']] = v
    for p in past:
        v = (stocks.get(p.get('code')) or {}).get('chg')
        if v is None: continue
        for n in (p.get('themes') or []): by.setdefault(n, {})[p['code']] = v
    return [{'name': n, 'chg': round(sum(m.values()) / len(m), 2), 'n': len(m)} for n, m in by.items() if m]


def top_table(doc, before, after, k=15):
    """글 수 순위 상위 k 개 테마의 등락률 · 종목 수를 바꾸기 전과 후로 찍는다 (테마 이름만. 종목은 찍지 않는다)"""
    b = {t['name']: t for t in (before or [])}; a = {t['name']: t for t in (after or [])}
    f = lambda t: "—" if not t else f"{t['chg']:+.2f}% · {t.get('n')}종목"
    lst = sorted(((doc.get('theme') or {}).get('list') or []), key=lambda t: t.get('rank') or 0)
    for t in lst[:k]:
        print(f"  글 수 순위 {t.get('rank')}. {t.get('name')}: 전 {f(b.get(t.get('name')))} → 후 {f(a.get(t.get('name')))}")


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


def fetch_slot(codes, day):
    """종목들의 09:15 값을 네이버 1분봉으로 받는다. 못 받은 종목만 쉬었다가 다시 받는다. {종목코드: {…} / 'none' / None}"""
    with ThreadPoolExecutor(max_workers=4) as ex:
        got = dict(zip(codes, ex.map(lambda c: at_slot(c, day), codes)))
    for _ in range(3):
        bad = [c for c in codes if got[c] is None]
        if not bad: break
        time.sleep(5)
        for c in bad: got[c] = at_slot(c, day)
    return got


def fill(st, mdate, old):
    """09:15 에 받지 못한 날을 그날 안에 나중에 채운다.
    저장분이 이미 있으면(09:15 에 받은 것이든 나중에 채운 것이든) 저장된 종목 값은 그대로 두고, 대상 종목 가운데 값이 없는 종목만 그 아침 날짜의 분봉 09:15 값으로 더 받은 뒤 테마 등락률을 다시 구해 넣는다."""
    doc = read(st, 'meet_days', mdate) or {}
    cur, past = targets(st, mdate, doc)
    codes = cur + [p['code'] for p in past]
    at = _dt.datetime.now(_KST); today = at.strftime("%Y%m%d")
    if old and not old.get('test'):
        day = old.get('amDate') or today
        stocks = dict(old.get('stocks') or {})
        need = [c for c in codes if c not in stocks]
        got = fetch_slot(need, day)
        stocks.update({c: v for c, v in got.items() if isinstance(v, dict)})
        before = old.get('themes') or []
        old['themes'] = theme_rates(doc, stocks, past); old['stocks'] = stocks; old['past'] = past
        for k in ('themesSrc', 'themesFilledAt'): old.pop(k, None)
        done = _dt.datetime.now(_KST)
        c = old.setdefault('counts', {}); c.pop('themeFill', None)
        c.update({'themes': len(old['themes']), 'themesWithRate': len(old['themes']), 'listStocks': len(cur), 'pastStocks': len(past), 'targetStocks': len(codes),
                  'stocks': len(stocks), 'added': sum(1 for v in got.values() if isinstance(v, dict)),
                  'addNoTrade': sum(1 for v in got.values() if v == 'none'), 'addNoFetch': sum(1 for v in got.values() if v is None),
                  'addSecs': round((done - at).total_seconds(), 1)})
        old['addedAt'] = at.strftime("%Y-%m-%d %H:%M:%S"); old['addedSrc'] = '네이버 1분봉 · 일봉'
        st.put('meet_am', mdate, old); st.close()
        print(f"{mdate} 에 묶인 저장분(아침 날짜 {day}, 받은 시각 {old.get('fetchedAt')})에 대상 종목을 더함: 최근 목록만 {len(cur)}개 → 모든 날짜 목록 {len(codes)}개 (그 전 목록에만 있던 종목 {len(past)}개)"
              f" / 값이 없어 더 받은 종목 {len(need)}개 가운데 채움 {c['added']}개 · {SLOT[:2]}:{SLOT[2:]} 앞 거래 없음 {c['addNoTrade']}개 · 못 받음 {c['addNoFetch']}개 ({c['addSecs']}초)"
              f" / 값 있는 종목 {len(stocks)}개 / 테마 {len(before)}개 → {len(old['themes'])}개", flush=True)
        top_table(doc, before, old['themes'])
        return
    if at.strftime("%H%M") <= SLOT:
        print(f"아직 {SLOT[:2]}:{SLOT[2:]} 전({at.strftime('%H:%M')}) — 저장하지 않고 끝냄"); return
    if mdate >= today:
        print(f"가장 최근 저장분({mdate})이 오늘 것이라 아침 자료가 아님 — 저장하지 않고 끝냄"); return
    got = fetch_slot(codes, today)
    stocks = {c: v for c, v in got.items() if isinstance(v, dict)}
    if not stocks:
        print(f"오늘({today}) {SLOT[:2]}:{SLOT[2:]} 앞의 분봉이 하나도 없음(휴장일이거나 분봉을 받지 못함) — 저장하지 않고 끝냄"); return
    themes = theme_rates(doc, stocks, past)
    done = _dt.datetime.now(_KST)
    counts = {'themes': len(themes), 'themesWithRate': len(themes), 'listStocks': len(cur), 'pastStocks': len(past), 'targetStocks': len(codes), 'stocks': len(stocks),
              'noTrade': sum(1 for v in got.values() if v == 'none'), 'noFetch': sum(1 for v in got.values() if v is None),
              'secs': round((done - at).total_seconds(), 1)}
    stamp = f"{at.strftime('%Y-%m-%d')} {SLOT[:2]}:{SLOT[2:]} 기준, 나중에 채움 {at.strftime('%H:%M:%S')}"
    out = {'meetDate': mdate, 'amDate': today, 'slot': SLOT, 'fetchedAt': stamp, 'doneAt': done.strftime("%Y-%m-%d %H:%M:%S"),
           'late': True, 'filledAt': at.strftime("%Y-%m-%d %H:%M:%S"), 'src': '네이버 1분봉 · 일봉',
           'test': False, 'themes': themes, 'stocks': stocks, 'past': past, 'counts': counts}
    st.put('meet_am', mdate, out)
    st.put('meet_am_meta', 'state', {'meetDate': mdate, 'amDate': today, 'fetchedAt': stamp, 'doneAt': out['doneAt'], 'late': True})
    st.close()
    print(f"{mdate} 목록에 묶어 저장 (나중에 채움): 아침 날짜 {today} / {SLOT[:2]}:{SLOT[2:]} 기준 / 채운 시각 {at.strftime('%H:%M:%S')} ({counts['secs']}초)"
          f" / 대상 종목 {len(codes)}개 (최근 목록 {len(cur)}개 + 그 전 목록에만 있던 종목 {len(past)}개) 가운데 채움 {counts['stocks']}개 · {SLOT[:2]}:{SLOT[2:]} 앞 거래 없음 {counts['noTrade']}개 · 못 받음 {counts['noFetch']}개"
          f" / 테마 {counts['themes']}개", flush=True)


def main():
    global SLOT, OPEN_HM
    a = sys.argv[1:]
    late = LATE_OPEN.get(_dt.datetime.now(_KST).strftime("%Y%m%d"))
    if late:
        OPEN_HM, SLOT = late
        print(f"오늘은 {OPEN_HM[:2]}:{OPEN_HM[2:]} 개장 — {SLOT[:2]}:{SLOT[2:]} 기준으로 받음", flush=True)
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

    if "--show" in a:                                             # 읽기만: 저장분의 테마 등락률 건수와 위 · 아래 10개 (테마 이름만. 종목은 찍지 않는다)
        if not old: print(f"{mdate} 에 묶인 아침 자료가 없음"); return
        ts = [t for t in (old.get('themes') or []) if t.get('chg') is not None]
        ts.sort(key=lambda t: -t['chg'])
        print(f"{mdate} 아침 자료: 받은 시각 {old.get('fetchedAt')} / 테마 {len(old.get('themes') or [])}개 (등락률 있음 {len(ts)}) / 종목 {len(old.get('stocks') or {})}개"
              f" / 목록 종목 수별 테마: 1종목 {sum(1 for t in ts if t.get('n') == 1)} · 2종목 {sum(1 for t in ts if t.get('n') == 2)} · 3종목 이상 {sum(1 for t in ts if (t.get('n') or 0) >= 3)}"
              f" / 남은 칸: {sorted(k for k in old if k.startswith('themes') and k != 'themes')}")
        for i, t in enumerate(ts[:10]): print(f"위 {i + 1}. {t['name']} {t['chg']:+.2f}% (목록 종목 {t.get('n')})")
        for t in ts[-10:]: print(f"아래. {t['name']} {t['chg']:+.2f}% (목록 종목 {t.get('n')})")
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

    try: lists = {mk: T.naver_now(mk) for mk in ("코스피", "코스닥")}
    except RuntimeError as e: raise SystemExit(f"{e} — 저장하지 않고 끝냄")
    done = _dt.datetime.now(_KST)
    ldate = collections.Counter(x['ldate'] for mk in lists for x in lists[mk] if x['ldate']).most_common(1)[0][0]
    if ldate != today:
        print(f"오늘({today}) 거래가 없음(휴장일이거나 아직 장이 열리지 않음) — 저장하지 않고 끝냄"); return

    doc = read(st, 'meet_days', mdate) or {}
    cur, past = targets(st, mdate, doc)
    codes = cur + [p['code'] for p in past]
    now_by = {x['code']: x for mk in lists for x in lists[mk]}
    stocks = {}
    for c in codes:
        x = now_by.get(c)
        if x and x['ldate'] == today and x['lclose']:
            stocks[c] = {'p': x['lclose'], 'chg': x['chg'], 'val': x['lval']}
    themes = theme_rates(doc, stocks, past)                       # 테마 등락률 = 그 테마로 묶인 대상 종목들의 등락률 평균
    counts = {'themes': len(themes), 'themesWithRate': len(themes),
              'listStocks': len(cur), 'pastStocks': len(past), 'targetStocks': len(codes), 'stocks': len(stocks), 'secs': round((done - at).total_seconds(), 1)}
    out = {'meetDate': mdate, 'amDate': today, 'slot': SLOT, 'fetchedAt': at.strftime("%Y-%m-%d %H:%M:%S"), 'doneAt': done.strftime("%Y-%m-%d %H:%M:%S"),
           'test': test, 'themes': themes, 'stocks': stocks, 'past': past, 'counts': counts}
    st.put('meet_am', mdate, out)
    if not test:
        st.put('meet_am_meta', 'state', {'meetDate': mdate, 'amDate': today, 'fetchedAt': out['fetchedAt'], 'doneAt': out['doneAt']})
    st.close()
    print(f"{mdate} 목록에 묶어 저장{' (시험)' if test else ''}: 아침 날짜 {today} / 받기 시작 {out['fetchedAt'][11:]} · 다 받음 {out['doneAt'][11:]} ({counts['secs']}초)"
          f" / 테마 {counts['themes']}개 (대상 종목의 평균) / 대상 종목 {len(codes)}개 (최근 목록 {len(cur)}개 + 그 전 목록에만 있던 종목 {len(past)}개) 가운데 값 받음 {counts['stocks']}개", flush=True)


if __name__ == "__main__":
    main()
