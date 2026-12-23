# -*- coding: utf-8 -*-
"""
JOIN-CHART NXT 받기 — 평일 19:00(한국, NXT 장 마감 20:00 의 1시간 전), GitHub Actions(nxt.yml) 에서 실행.
관리자 화면 "NXT" 메뉴가 읽는 자료를 쌓는다. 회원이 보는 사이트와 다른 메뉴는 건드리지 않는다.
열쇠가 필요 없다(네이버 공개 주소만 읽는다).

  python nxt.py                 지금 것을 Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON)
  python nxt.py --wait          19:00:00(한국) 전이면 그 시각까지 기다렸다가 받는다 (예약 실행용. 지났으면 바로 받는다)
  python nxt.py --redo          그날 것이 이미 있어도 다시 받아 바꾼다 (손으로 돌릴 때만)
  python nxt.py --dry 파일.json  Firestore 대신 파일을 읽고 쓴다 (시험용)

받는 것
  네이버 NXT 등락률 순위(tradeType=NXT, orderType=up, 시장 전체 = 코스피 + 코스닥)의 위 50개.
  그 50개 가운데, 받는 시점에 저장돼 있는 "녹색선 만남"의 가장 최근 목록(meet_days 의 마지막 날짜)에 있는 종목만 골라 저장한다.
  겹치는 종목이 없어도 그날 치를 저장한다(겹침 0).
받지 않는 때
  20:00 이 지났으면 받지 않는다(장이 끝난 뒤). NXT 애프터마켓이 열려 있지 않으면(네이버 목록의 장 구분) 받지 않는다.
  휴일(네이버 코스피 목록의 거래일이 오늘이 아님)에는 저장하지 않는다. 그날 것이 이미 있으면 건너뛴다.
저장(Firestore): nxt_days/{YYYYMMDD}. nxt_meta/dates 에 날짜 목록, nxt_meta/state 에 마지막 실행.
  date 날짜 · fetchedAt 실제로 받기 시작한 시각 · doneAt 다 받은 시각 · session 장 구분(네이버 값 그대로) · meetDate 견준 목록의 날짜 · top 견준 순위 개수(50)
  rows [{rank NXT 순위(50개 안에서), code, name, market, price 현재가, chg 등락률 %, vol 거래량, val 거래대금(원),
         meet [{tf 봉, streak 며칠째, target 목표가, remainPct 남은 %, thin 거래 줄어듦}] = 녹색선 만남 목록의 그 종목 줄들(저장된 값 그대로)}]
  counts {top 받은 순위 개수, overlap 겹친 종목 수, meetStocks 견준 목록의 종목 수}
기록(log)에는 건수와 시각만 찍는다 — 종목명·종목코드는 찍지 않는다.
"""
import sys, json, time, collections, urllib.request
import datetime as _dt

import track as T

_KST = T._KST
SLOT = "1900"       # 받는 시각
END_HM = "2000"     # NXT 장 마감 — 이 시각부터는 받지 않는다
TOP = 50
URL = f"https://stock.naver.com/api/domestic/market/stock/default?tradeType=NXT&marketType=ALL&orderType=up&startIdx=0&pageSize={TOP}"
HEAD = {"User-Agent": "Mozilla/5.0", "Referer": "https://stock.naver.com/"}


def read(st, coll, key):
    if hasattr(st, 'db'):
        s = st.db.collection(coll).document(key).get()
        return s.to_dict() if s.exists else None
    return st.all(coll).get(key)


def nxt_top():
    """네이버 NXT 등락률 순위 위 TOP 개 (받은 순서 = 순위). 못 받으면 None"""
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(URL, headers=HEAD), timeout=15) as r:
                j = json.loads(r.read().decode("utf-8"))
            if isinstance(j, list): return j[:TOP]
        except Exception:
            pass
        time.sleep(1.5 * (attempt + 1))
    return None


def main():
    a = sys.argv[1:]
    dry = a[a.index("--dry") + 1] if "--dry" in a else None
    redo = "--redo" in a
    st = T.FileStore(dry) if dry else T.FireStore()

    if "--wait" in a:                                             # 그 시각까지 기다린다 (예약 실행은 일찍 시작해 여기서 시각을 맞춘다)
        now = _dt.datetime.now(_KST)
        goal = now.replace(hour=int(SLOT[:2]), minute=int(SLOT[2:]), second=0, microsecond=0)
        wait = (goal - now).total_seconds()
        if 0 < wait <= 3 * 3600:
            print(f"지금 {now.strftime('%H:%M:%S')} — {SLOT[:2]}:{SLOT[2:]}:00 까지 {int(wait)}초 기다림", flush=True)
            time.sleep(wait)

    at = _dt.datetime.now(_KST)                                   # 실제로 받기 시작한 시각
    today = at.strftime("%Y%m%d")
    if at.strftime("%H%M") >= END_HM:
        print(f"{END_HM[:2]}:{END_HM[2:]} 이 지남({at.strftime('%H:%M')}) — 받지 않고 끝냄"); return
    if at.weekday() >= 5:
        print("주말 — 받지 않고 끝냄"); return
    old = read(st, 'nxt_days', today)
    if old and not redo:
        print(f"{today} 치가 이미 있음 (받은 시각 {old.get('fetchedAt')}) — 건너뜀"); return

    top = nxt_top()
    done = _dt.datetime.now(_KST)
    if top is None: raise SystemExit("NXT 등락률 순위를 받지 못함 — 저장하지 않고 끝냄")
    sess = collections.Counter(str(x.get('tradingSessionType') or '') for x in top).most_common(1)[0][0] if top else ''
    mstat = collections.Counter(str(x.get('marketStatus') or '') for x in top).most_common(1)[0][0] if top else ''
    if sess != 'AFTER_MARKET' or mstat != 'OPEN':
        print(f"NXT 애프터마켓이 열려 있지 않음(장 구분 {sess or '없음'} · 상태 {mstat or '없음'} · 받은 줄 {len(top)}) — 저장하지 않고 끝냄"); return
    k = T._get_json("https://m.stock.naver.com/api/stocks/marketValue/KOSPI?page=1&pageSize=100")
    ld = collections.Counter(str(x.get("localTradedAt") or "")[:10].replace("-", "") for x in ((k or {}).get("stocks") or [])).most_common(1)
    if not ld or ld[0][0] != today:
        print(f"오늘({today}) 거래가 없음(휴일) — 저장하지 않고 끝냄"); return

    dates = sorted((read(st, 'meet_meta', 'dates') or {}).get('list') or [])
    mdate = dates[-1] if dates else ''
    by = collections.OrderedDict()
    for r in ((read(st, 'meet_days', mdate) or {}).get('rows') or []) if mdate else []:
        if r.get('code'): by.setdefault(r['code'], []).append(r)

    rows = []
    for i, x in enumerate(top):
        c = str(x.get('itemcode') or '')
        if c not in by: continue
        m0 = by[c][0]
        rows.append({'rank': i + 1, 'code': c, 'name': x.get('itemname') or m0.get('name'),
                     'market': m0.get('market') or ('코스닥' if str(x.get('sosok')) == '1' else '코스피'),
                     'price': T._num(x.get('nowPrice')), 'chg': T._num(x.get('prevChangeRate')), 'vol': T._num(x.get('tradeVolume')), 'val': T._num(x.get('tradeAmount')),
                     'meet': [{'tf': r.get('tf'), 'streak': r.get('streak'), 'target': r.get('target'), 'remainPct': r.get('remainPct'), 'thin': bool(r.get('thin'))} for r in by[c]]})
    counts = {'top': len(top), 'overlap': len(rows), 'meetStocks': len(by), 'secs': round((done - at).total_seconds(), 1)}
    out = {'date': today, 'slot': SLOT, 'fetchedAt': at.strftime("%Y-%m-%d %H:%M:%S"), 'doneAt': done.strftime("%Y-%m-%d %H:%M:%S"),
           'session': sess, 'meetDate': mdate, 'top': TOP, 'src': '네이버 NXT 등락률 순위', 'rows': rows, 'counts': counts}
    st.put('nxt_days', today, out)
    dl = sorted(set(((read(st, 'nxt_meta', 'dates') or {}).get('list') or []) + [today]))
    st.put('nxt_meta', 'dates', {'list': dl})
    st.put('nxt_meta', 'state', {'date': today, 'fetchedAt': out['fetchedAt'], 'doneAt': out['doneAt'], 'updatedAt': out['doneAt']})
    st.close()
    print(f"{today} 저장: 받기 시작 {out['fetchedAt'][11:]} · 다 받음 {out['doneAt'][11:]} ({counts['secs']}초) / 장 구분 {sess} / 순위 {len(top)}개"
          f" / 견준 목록 {mdate or '없음'} (종목 {len(by)}개) / 겹친 종목 {len(rows)}개", flush=True)


if __name__ == "__main__":
    main()
