# -*- coding: utf-8 -*-
"""
JOIN-CHART NXT 받기 — 평일 19:00(한국, NXT 장 마감 20:00 의 1시간 전), GitHub Actions(nxt.yml) 에서 실행.
관리자 화면 "NXT" 메뉴가 읽는 자료를 쌓는다. 회원이 보는 사이트와 다른 메뉴는 건드리지 않는다.

  python nxt.py                 지금 것을 Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON, LS_APP_KEY, LS_APP_SECRET)
  python nxt.py --wait          19:00:00(한국) 전이면 그 시각까지 기다렸다가 받는다 (예약 실행용. 지났으면 바로 받는다)
  python nxt.py --redo          그날 것이 이미 있어도 다시 받아 바꾼다 (손으로 돌릴 때만)
  python nxt.py --dry 파일.json  Firestore 대신 파일을 읽고 쓴다 (시험용)

찾는 것
  "녹색선 만남"의 가장 최근 목록(meet_days 의 마지막 날짜)에 있는 종목 가운데, 정규장이 끝난 뒤 NXT 애프터마켓에서 오른 종목.
  장후 등락률 = 받는 시점의 NXT 현재가 ÷ 그날 정규장 종가(KRX 15:30 종가) − 1.  0 보다 큰 종목만 저장한다(숫자 기준 없음).
  NXT 에서 거래되지 않는 종목, 정규장 뒤 NXT 체결이 없는 종목은 뺀다.
출처
  NXT 현재가: 네이버 종목별 시세(polling)의 overMarketPriceInfo.overPrice. 그 칸이 없거나 NXT 거래량이 비어 있으면 NXT 에서 거래되지 않은 종목으로 본다.
  전일 종가: 같은 응답의 KRX 현재가 − 전일 대비 (정규장 등락률 계산용).
  정규장 종가: LS t8452 1분봉(거래소 구분 K)의 15:30 봉 종가. 네이버의 KRX 현재가는 15:30 뒤에도 움직여서 쓰지 않는다.
  NXT 장후 거래량 · 거래대금: LS t8452 1분봉(거래소 구분 N)의 15:30 뒤 봉 합계 — 장후에 오른 종목만 받는다. 합계가 0 이면 정규장 뒤 체결이 없는 종목으로 보고 뺀다.
받지 않는 때
  20:00 이 지났으면 받지 않는다(장이 끝난 뒤). 주말, 휴일(네이버 코스피 목록의 거래일이 오늘이 아님)에는 저장하지 않는다.
  NXT 애프터마켓이 열려 있지 않으면(대상 종목의 장 구분) 저장하지 않는다. 그날 것이 이미 있으면 건너뛴다.
저장(Firestore): nxt_days/{YYYYMMDD}. nxt_meta/dates 에 날짜 목록, nxt_meta/state 에 마지막 실행.
  date 날짜 · fetchedAt 실제로 받기 시작한 시각(NXT 현재가를 받은 시각) · doneAt 다 받은 시각 · session 장 구분 · meetDate 견준 목록의 날짜 · mode "after"
  rows [{code, name, market, close 정규장 종가, nxt NXT 현재가, after 장후 등락률 %, reg 정규장 등락률 %(전일 대비), avol NXT 장후 거래량, aval NXT 장후 거래대금(원),
         meet [{tf 봉, streak 며칠째, target 목표가, remainPct 남은 %, thin 거래 줄어듦}] = 녹색선 만남 목록의 그 종목 줄들(저장된 값 그대로)}]
  counts {meetStocks 견준 종목 수, nxtStocks 그중 NXT 에서 거래된 종목 수, up 장후에 오른 종목 수, noClose 정규장 종가를 못 받은 종목 수, noAfter 오른 것으로 보였지만 정규장 뒤 체결이 없어 뺀 종목 수}
기록(log)에는 건수와 시각, 등락률 숫자만 찍는다 — 종목명·종목코드는 찍지 않는다.
"""
import os, sys, json, time, collections, urllib.request
import datetime as _dt

import track as T

_KST = T._KST
SLOT = "1900"       # 받는 시각
END_HM = "2000"     # NXT 장 마감 — 이 시각부터는 받지 않는다
REG_END = "153000"  # 정규장 종가 봉
POLL = "https://polling.finance.naver.com/api/realtime/domestic/stock/"
LS = "https://openapi.ls-sec.co.kr:8080"
_last = [0.0]


def read(st, coll, key):
    if hasattr(st, 'db'):
        s = st.db.collection(coll).document(key).get()
        return s.to_dict() if s.exists else None
    return st.all(coll).get(key)


def naver_poll(codes):
    """네이버 종목별 시세를 50개씩 묶어 받는다. {종목코드: 응답 한 줄}. 못 받은 묶음은 빠진다"""
    out = {}
    for i in range(0, len(codes), 50):
        j = T._get_json(POLL + ",".join(codes[i:i + 50]))
        for x in ((j or {}).get('datas') or []):
            if x.get('itemCode'): out[x['itemCode']] = x
    return out


def ls_token():
    import requests, urllib3
    urllib3.disable_warnings()
    key = os.environ.get("LS_APP_KEY", "").strip(); sec = os.environ.get("LS_APP_SECRET", "").strip()
    try:
        r = requests.post(LS + "/oauth2/token", verify=False, timeout=8, headers={"Content-Type": "application/x-www-form-urlencoded"},
                          params={"grant_type": "client_credentials", "appkey": key, "appsecretkey": sec, "scope": "oob"})
        return r.json()["access_token"]
    except Exception: raise RuntimeError("LS 토큰을 받지 못함 (LS_APP_KEY / LS_APP_SECRET 확인)") from None   # 값은 찍지 않는다


def ls_min(tk, code, ex):
    """LS t8452 1분봉(거래소 구분 ex = K / N), 최근 400봉. 호출 한도(초당 1건)에 맞춰 1.1초 간격, 한도 오류면 다시 부른다. 못 받으면 None"""
    import requests
    body = {"shcode": code, "ncnt": 1, "qrycnt": 400, "nday": "1", "sdate": "", "stime": "", "edate": "99999999", "etime": "",
            "cts_date": "", "cts_time": "", "comp_yn": "N", "exchgubun": ex}
    for _ in range(6):
        w = 1.1 - (time.time() - _last[0])
        if w > 0: time.sleep(w)
        _last[0] = time.time()
        try:
            j = requests.post(LS + "/stock/chart", verify=False, timeout=10, json={"t8452InBlock": body},
                              headers={"Content-Type": "application/json; charset=UTF-8", "authorization": f"Bearer {tk}", "tr_cd": "t8452", "tr_cont": "N"}).json()
        except Exception: continue
        if j.get("rsp_cd") == "IGW00201": continue
        return j.get("t8452OutBlock1") or []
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

    dates = sorted((read(st, 'meet_meta', 'dates') or {}).get('list') or [])
    if not dates:
        print("녹색선 만남 저장분이 없음 — 저장하지 않고 끝냄"); return
    mdate = dates[-1]
    by = collections.OrderedDict()
    for r in ((read(st, 'meet_days', mdate) or {}).get('rows') or []):
        if r.get('code'): by.setdefault(r['code'], []).append(r)
    codes = list(by)

    now_by = naver_poll(codes)                                    # 받는 시점의 NXT 현재가
    if not now_by: raise SystemExit("네이버 종목별 시세를 받지 못함 — 저장하지 않고 끝냄")
    k = T._get_json("https://m.stock.naver.com/api/stocks/marketValue/KOSPI?page=1&pageSize=100")
    ld = collections.Counter(str(x.get("localTradedAt") or "")[:10].replace("-", "") for x in ((k or {}).get("stocks") or [])).most_common(1)
    if not ld or ld[0][0] != today:
        print(f"오늘({today}) 거래가 없음(휴일) — 저장하지 않고 끝냄"); return

    cand = []                                                     # NXT 에서 거래된 종목: (코드, NXT 현재가, 전일 종가)
    sess = collections.Counter()
    for c in codes:
        x = now_by.get(c) or {}; o = x.get('overMarketPriceInfo') or {}
        p = T._num(o.get('overPrice')); v = T._num(o.get('accumulatedTradingVolumeRaw'))
        if not p or not v: continue
        sess[str(o.get('tradingSessionType') or '')] += 1
        kc = T._num(x.get('closePriceRaw') or x.get('closePrice')); chg = T._num(x.get('fluctuationsRatio'))
        prev = round(kc / (1 + chg / 100)) if kc and chg is not None else None      # 전일 종가 = KRX 현재가 ÷ (1 + 전일 대비 %)
        cand.append((c, p, prev))
    s0 = sess.most_common(1)[0][0] if sess else ''
    if s0 != 'AFTER_MARKET':
        print(f"NXT 애프터마켓이 열려 있지 않음(장 구분 {s0 or '없음'} · NXT 거래 종목 {len(cand)}개) — 저장하지 않고 끝냄"); return

    tk = ls_token()
    rows = []; noclose = 0; noafter = 0
    for c, p, prev in cand:
        kb = ls_min(tk, c, "K")
        reg = [b for b in (kb or []) if str(b.get('date')) == today and str(b.get('time')) <= REG_END]
        close = T._num(reg[-1].get('close')) if reg else None      # 정규장 종가 = 15:30 봉(없으면 그 앞 마지막 봉) 종가
        if not close: noclose += 1; continue
        after = round((p / close - 1) * 100, 2)
        if not p > close: continue
        nb = ls_min(tk, c, "N")
        aft = [b for b in (nb or []) if str(b.get('date')) == today and str(b.get('time')) > REG_END]
        avol = sum(int(T._num(b.get('jdiff_vol')) or 0) for b in aft)
        if nb is not None and not avol: noafter += 1; continue     # 정규장 뒤 NXT 체결이 없음
        m0 = by[c][0]
        rows.append({'code': c, 'name': m0.get('name'), 'market': m0.get('market'), 'close': close, 'nxt': p, 'after': after,
                     'reg': round((close / prev - 1) * 100, 2) if prev else None,
                     'avol': avol if nb is not None else None, 'aval': sum(int(T._num(b.get('value')) or 0) for b in aft) * 1000000 if nb is not None else None,
                     'meet': [{'tf': r.get('tf'), 'streak': r.get('streak'), 'target': r.get('target'), 'remainPct': r.get('remainPct'), 'thin': bool(r.get('thin'))} for r in by[c]]})
    rows.sort(key=lambda r: -r['after'])
    done = _dt.datetime.now(_KST)
    counts = {'meetStocks': len(codes), 'nxtStocks': len(cand), 'up': len(rows), 'noClose': noclose, 'noAfter': noafter, 'secs': round((done - at).total_seconds(), 1)}
    out = {'date': today, 'slot': SLOT, 'mode': 'after', 'fetchedAt': at.strftime("%Y-%m-%d %H:%M:%S"), 'doneAt': done.strftime("%Y-%m-%d %H:%M:%S"),
           'session': s0, 'meetDate': mdate, 'src': 'NXT 현재가 = 네이버 종목별 시세 · 정규장 종가 · 장후 거래 = LS t8452 1분봉', 'rows': rows, 'counts': counts}
    st.put('nxt_days', today, out)
    dl = sorted(set(((read(st, 'nxt_meta', 'dates') or {}).get('list') or []) + [today]))
    st.put('nxt_meta', 'dates', {'list': dl})
    st.put('nxt_meta', 'state', {'date': today, 'fetchedAt': out['fetchedAt'], 'doneAt': out['doneAt'], 'updatedAt': out['doneAt']})
    st.close()
    print(f"{today} 저장: 받기 시작 {out['fetchedAt'][11:]} · 다 받음 {out['doneAt'][11:]} ({counts['secs']}초) / 장 구분 {s0} / 견준 목록 {mdate} (종목 {len(codes)}개)"
          f" / NXT 거래 종목 {len(cand)}개 / 장후에 오른 종목 {len(rows)}개 (정규장 종가 못 받음 {noclose} · 정규장 뒤 체결 없음 {noafter})"
          f" / 장후 등락률 큰 값 {[r['after'] for r in rows[:5]]}", flush=True)


if __name__ == "__main__":
    main()
