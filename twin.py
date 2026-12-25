# -*- coding: utf-8 -*-
"""
JOIN-CHART 쌍끌이 — 평일 밤, 녹색선 만남 저녁 실행(meet.yml)이 끝나면 GitHub Actions(twin.yml) 에서 이어서 실행.
관리자 화면 "쌍끌이" 메뉴가 읽는 자료를 쌓는다. 회원이 보는 사이트와 다른 메뉴는 건드리지 않는다.

  python twin.py                    가장 최근 거래일 것을 Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON, LS_APP_KEY, LS_APP_SECRET)
  python twin.py --date YYYYMMDD    지난 날짜 것을 쌓는다 (그 날짜까지의 값만 쓴다)
  python twin.py --redo             그 날짜 것이 이미 있어도 다시 받아 바꾼다 (손으로 돌릴 때만)
  python twin.py --etf              ETF 구성 종목 표를 갱신 주기와 상관없이 다시 받는다
  python twin.py --dry 파일.json     Firestore 대신 파일을 읽고 쓴다 (시험용)

찾는 것
  외국인과 기관이 같은 날 둘 다 순매수(수량 > 0)한 날이 그 거래일까지 2거래일 이상 이어진 종목(코스피 + 코스닥).
  외국인 = 외국인계(등록 + 미등록), 기관 = 기관계. 네이버 · HTS 의 투자자별 매매동향에 보이는 값과 같은 것.
  연속 일수가 긴 순, 같으면 그 기간 외국인 + 기관 순매수 금액 합이 큰 순.
자료
  후보: 네이버 종목별 투자자 매매동향(m.stock.naver.com/api/stock/{code}/trend, 날짜별 외국인 · 기관 순매수 수량)을 전 종목(green.py 의 keep() 을 통과한 보통주)에 대해 받아
        그 날짜까지 2거래일 이상 이어진 종목을 고른다(순매수 상위 목록은 쓰지 않는다 — 상위에 들지 못한 종목도 빠지지 않게).
  값:   후보만 LS t1702(외인기관종목별동향)를 수량 · 금액으로 한 번씩 불러, 그 값으로 연속 일수를 다시 세고 저장한다(금액 단위 = 백만 원).
        LS 값으로 2거래일이 안 되는 종목은 뺀다. LS 호출 한도(TR 마다 초당 1건) 때문에 1.1초 간격으로 하나씩 받는다.
  종가 · 등락률: 같은 t1702 응답의 그 날짜 줄.
녹색선 만남: 같은 날짜의 녹색선 만남 목록(meet_days/{날짜})에 있는 종목이면 그 줄들의 봉 · 며칠째 · 목표가 · 남은 % · W자 저점 높아짐 · 거래 줄어듦을 같이 쌓는다(저장된 값 그대로).
ETF: 종목마다 그 종목을 담고 있는 국내 상장 ETF(비중 높은 순)를 붙인다.
     ETF 목록 = 네이버 ETF 목록(finance.naver.com/api/sise/etfItemList.nhn), 구성 종목 · 비중 · 순자산 = LS t1904(ETF 구성종목조회).
     전체 ETF 의 구성 종목을 "종목 → 담고 있는 ETF 들"로 뒤집어 twin_etf 에 저장해 두고, 7일이 지나면 다시 받는다(ETF 1,200여 개에 20분쯤).
     국내 개별 종목을 담지 않는 ETF(레버리지 · 인버스 · 채권 · 해외)는 구성 종목이 비어 있거나 종목 코드가 없어 자연히 빠진다.
받지 않는 때: 그 날짜 것이 이미 있으면 건너뛴다. 그 날짜의 투자자 값이 아직 올라오지 않았으면(전 종목의 절반 미만) 저장하지 않는다.
저장(Firestore)
  twin_days/{YYYYMMDD}: date · fetchedAt · doneAt · meetDate(견준 녹색선 만남 날짜. 없으면 '') · etfDate(쓴 ETF 표의 날짜) · etfs {ETF 코드: {n 이름, nav 순자산(억 원)}} · counts
      rows [{code, name, market, streak 연속 일수, days [{d 날짜, f 외국인 순매수 수량, o 기관 순매수 수량, fa 외국인 순매수 금액(백만 원), oa 기관 순매수 금액(백만 원)}] 최근 날짜부터,
             fSum · oSum(연속 기간 수량 합) · faSum · oaSum(연속 기간 금액 합, 백만 원), close 종가, chg 등락률 %,
             meet [{tf 봉, streak 며칠째, target 목표가, remainPct 남은 %, wUp W자 저점 높아짐, thin 거래 줄어듦}] (목록에 없으면 빈 목록),
             etfN 담고 있는 ETF 수, etf "ETF코드:비중,ETF코드:비중,…" 비중 높은 순}]
  twin_meta/dates · state.   twin_etf/meta · names · p0 … (뒤집은 표를 나눠 저장)
기록(log)에는 건수와 시각만 찍는다 — 종목명·종목코드는 찍지 않는다.
"""
import os, sys, re, json, time, collections
import datetime as _dt
from concurrent.futures import ThreadPoolExecutor

import track as T
import green as G

_KST = T._KST
MIN_DAYS = 2            # 연속 일수
TREND = "https://m.stock.naver.com/api/stock/%s/trend?pageSize=%d"
ETF_LIST = "https://finance.naver.com/api/sise/etfItemList.nhn"
LS = "https://openapi.ls-sec.co.kr:8080"
ETF_AGE = 7             # ETF 구성 종목 표를 다시 받는 간격(일)
PART = 400              # 뒤집은 표를 한 문서에 담는 종목 수
_last = collections.defaultdict(float)
_calls = collections.Counter()


def read(st, coll, key):
    if hasattr(st, 'db'):
        s = st.db.collection(coll).document(key).get()
        return s.to_dict() if s.exists else None
    return st.all(coll).get(key)


def ls_token():
    import requests, urllib3
    urllib3.disable_warnings()
    key = os.environ.get("LS_APP_KEY", "").strip(); sec = os.environ.get("LS_APP_SECRET", "").strip()
    try:
        r = requests.post(LS + "/oauth2/token", verify=False, timeout=8, headers={"Content-Type": "application/x-www-form-urlencoded"},
                          params={"grant_type": "client_credentials", "appkey": key, "appsecretkey": sec, "scope": "oob"})
        return r.json()["access_token"]
    except Exception: raise RuntimeError("LS 토큰을 받지 못함 (LS_APP_KEY / LS_APP_SECRET 확인)") from None   # 값은 찍지 않는다


def ls_call(tk, path, tr, body):
    """LS 조회 TR 한 번. TR 마다 1.1초 간격, 한도 오류(IGW00201)면 다시 부른다. 못 받으면 None"""
    import requests
    for _ in range(6):
        w = 1.1 - (time.time() - _last[tr])
        if w > 0: time.sleep(w)
        _last[tr] = time.time(); _calls[tr] += 1
        try:
            j = requests.post(LS + path, verify=False, timeout=15, json={tr + "InBlock": body},
                              headers={"Content-Type": "application/json; charset=UTF-8", "authorization": f"Bearer {tk}", "tr_cd": tr, "tr_cont": "N"}).json()
        except Exception: continue
        if j.get("rsp_cd") == "IGW00201": continue
        return j
    return None


# ───────────── 외국인 · 기관 ─────────────
def naver_trend(code, n=20):
    """네이버 종목별 투자자 매매동향 [(날짜, 외국인 순매수 수량, 기관 순매수 수량)] 최근 날짜부터. 못 받으면 None"""
    j = T._get_json(TREND % (code, n))
    if not isinstance(j, list): return None
    out = []
    for x in j:
        f = T._num(x.get('foreignerPureBuyQuant')); o = T._num(x.get('organPureBuyQuant'))
        if x.get('bizdate'): out.append((str(x['bizdate']), f, o))
    return out


def run_len(rows, day):
    """rows = [(날짜, 외국인, 기관)] 최근 날짜부터. 그 날짜 줄이 없으면 None, 있으면 그 날짜부터 둘 다 > 0 인 날이 이어진 수"""
    rows = [r for r in rows if r[0] <= day]
    if not rows or rows[0][0] != day: return None
    n = 0
    for _, f, o in rows:
        if f is not None and o is not None and f > 0 and o > 0: n += 1
        else: break
    return n


def ls_days(tk, code, day):
    """LS t1702 를 수량 · 금액으로 한 번씩. [{d, f, o, fa, oa, close, chg}] 최근 날짜부터(그 날짜까지). 못 받으면 None"""
    got = {}
    for gb in ("1", "0"):                                   # 1 = 수량, 0 = 금액(백만 원)
        j = ls_call(tk, "/stock/frgr-itt", "t1702", {"shcode": code, "todt": day, "volvalgb": gb, "msmdgb": "0", "cumulgb": "0", "cts_date": "", "cts_idx": 0})
        rows = (j or {}).get("t1702OutBlock1")
        if not isinstance(rows, list) or not rows: return None
        got[gb] = {str(r.get('date')): r for r in rows}
    out = []
    for d in sorted(got["1"], reverse=True):
        if d > day: continue
        q = got["1"][d]; a = got["0"].get(d) or {}
        out.append({'d': d, 'f': T._num(q.get('tjj0016')), 'o': T._num(q.get('tjj0018')), 'fa': T._num(a.get('tjj0016')), 'oa': T._num(a.get('tjj0018')),
                    'close': T._num(q.get('close')), 'chg': T._num(q.get('diff'))})
    return out


# ───────────── ETF ─────────────
def etf_list():
    """네이버 ETF 목록 [(코드, 이름)]. 못 받으면 None"""
    import urllib.request
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(ETF_LIST, headers=T.YHEAD), timeout=20) as r:
                j = json.loads(r.read().decode("euc-kr", "replace"))
            return [(str(x['itemcode']), str(x.get('itemname') or '')) for x in j['result']['etfItemList'] if x.get('itemcode')]
        except Exception: time.sleep(2 * (attempt + 1))
    return None


def etf_refresh(st, tk, day):
    """전체 ETF 의 구성 종목(LS t1904)을 받아 "종목 → [(ETF, 비중)]"으로 뒤집어 twin_etf 에 저장한다. 돌려주는 값: 건수 요약(못 바꿨으면 None)"""
    t0 = time.time(); c0 = _calls['t1904']
    lst = etf_list()
    if not lst: print("ETF 목록을 받지 못함 — ETF 표는 그대로 둠", flush=True); return None
    names = {}; by = collections.defaultdict(list); fail = 0; empty = 0
    for code, name in lst:
        j = ls_call(tk, "/stock/etf", "t1904", {"shcode": code, "date": day, "sgb": "1"})
        if not isinstance(j, dict) or not isinstance(j.get("t1904OutBlock"), dict): fail += 1; continue
        rows = [r for r in (j.get("t1904OutBlock1") or []) if re.fullmatch(r"[0-9A-Z]{6}", str(r.get('shcode') or '')) and (T._num(r.get('weight')) or 0) > 0]
        if not rows: empty += 1; continue
        names[code] = {'n': name, 'nav': T._num(j["t1904OutBlock"].get('etftotcap'))}
        for r in rows: by[str(r['shcode'])].append((code, round(T._num(r['weight']), 2)))
    if fail > len(lst) * 0.1:
        print(f"ETF 구성 종목을 못 받은 ETF {fail}개 — ETF 표는 그대로 둠", flush=True); return None
    codes = sorted(by)
    parts = [codes[i:i + PART] for i in range(0, len(codes), PART)]
    for i, part in enumerate(parts):
        st.put('twin_etf', f"p{i}", {'map': {c: ",".join(f"{e}:{w}" for e, w in sorted(by[c], key=lambda x: -x[1])) for c in part}})
    st.put('twin_etf', 'names', {'map': names})
    now = _dt.datetime.now(_KST)
    meta = {'date': day, 'updatedAt': now.strftime("%Y-%m-%d %H:%M:%S"), 'parts': len(parts), 'etfAll': len(lst), 'etfs': len(names), 'empty': empty, 'fail': fail,
            'stocks': len(codes), 'calls': _calls['t1904'] - c0, 'secs': round(time.time() - t0), 'src': 'ETF 목록 = 네이버 · 구성 종목 = LS t1904'}
    st.put('twin_etf', 'meta', meta)
    print(f"ETF 표 갱신: ETF {len(lst)}개 가운데 국내 종목을 담은 것 {len(names)}개 (구성 종목 없음 {empty} · 못 받음 {fail}) / 담긴 종목 {len(codes)}개 / 호출 {meta['calls']}번 · {meta['secs']}초", flush=True)
    return meta


def etf_load(st):
    """저장해 둔 뒤집은 표. (meta, {ETF: {n, nav}}, {종목: "ETF:비중,…"})"""
    meta = read(st, 'twin_etf', 'meta')
    if not meta: return None, {}, {}
    names = (read(st, 'twin_etf', 'names') or {}).get('map') or {}
    by = {}
    for i in range(int(meta.get('parts') or 0)): by.update((read(st, 'twin_etf', f"p{i}") or {}).get('map') or {})
    return meta, names, by


def main():
    a = sys.argv[1:]
    dry = a[a.index("--dry") + 1] if "--dry" in a else None
    day = a[a.index("--date") + 1] if "--date" in a and a.index("--date") + 1 < len(a) else ''
    day = day if re.fullmatch(r"\d{8}", day or '') else None
    redo = "--redo" in a
    st = T.FileStore(dry) if dry else T.FireStore()
    at = _dt.datetime.now(_KST)

    lists = {mk: T.naver_now(mk) for mk in ("코스피", "코스닥")}
    ldate = collections.Counter(x['ldate'] for mk in lists for x in lists[mk] if x['ldate']).most_common(1)[0][0]
    if day is None: day = ldate
    if read(st, 'twin_days', day) and not redo:
        print(f"{day} 치가 이미 있음 — 건너뜀"); return
    uni = [x for mk in lists for x in lists[mk] if G.keep(x)]

    # ① 후보: 네이버 종목별 매매동향으로 전 종목의 연속 일수
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=8) as ex: got = list(ex.map(lambda x: naver_trend(x['code']), uni))
    for _ in range(2):                                       # 못 받은 종목만 쉬었다가 다시 받는다
        bad = [i for i, v in enumerate(got) if v is None]
        if not bad: break
        time.sleep(5)
        for i in bad: got[i] = naver_trend(uni[i]['code'])
    nbad = sum(1 for v in got if v is None)
    runs = [run_len(v, day) if v is not None else None for v in got]
    has = sum(1 for r in runs if r is not None)
    nsec = round(time.time() - t0)
    if has < len(uni) * 0.5:
        print(f"{day} 의 투자자 값이 있는 종목 {has}개(전체 {len(uni)}개) — 아직 올라오지 않은 것으로 보고 저장하지 않고 끝냄"); return
    cand = [x for x, r in zip(uni, runs) if r is not None and r >= MIN_DAYS]
    print(f"{day} 후보: 전체 {len(uni)}종목 / 그 날짜 값 있음 {has} · 못 받음 {nbad} / 네이버로 {MIN_DAYS}거래일 이상 {len(cand)}종목 ({len(uni)}번 호출 · {nsec}초)", flush=True)

    # ② 값: 후보만 LS t1702 (수량 · 금액)
    tk = ls_token(); t1 = time.time()
    rows = []; lsfail = 0; drop = 0
    for x in cand:
        ds = ls_days(tk, x['code'], day)
        if not ds: lsfail += 1; continue
        n = run_len([(d['d'], d['f'], d['o']) for d in ds], day)
        if n is None or n < MIN_DAYS: drop += 1; continue
        use = ds[:n]; s = lambda k: sum((d[k] or 0) for d in use)
        rows.append({'code': x['code'], 'name': x['name'], 'market': x['market'], 'streak': n,
                     'days': [{k: d[k] for k in ('d', 'f', 'o', 'fa', 'oa')} for d in use],
                     'fSum': s('f'), 'oSum': s('o'), 'faSum': s('fa'), 'oaSum': s('oa'), 'close': ds[0]['close'], 'chg': ds[0]['chg'], 'meet': []})
    rows.sort(key=lambda r: (-r['streak'], -(r['faSum'] + r['oaSum'])))
    lsec = round(time.time() - t1)

    # ③ 녹색선 만남 (같은 날짜 목록만)
    mdoc = read(st, 'meet_days', day)
    by = collections.defaultdict(list)
    for r in ((mdoc or {}).get('rows') or []):
        if r.get('code'): by[r['code']].append(r)
    for r in rows:
        r['meet'] = [{'tf': m.get('tf'), 'streak': m.get('streak'), 'target': m.get('target'), 'remainPct': m.get('remainPct'), 'wUp': m.get('wUp'), 'thin': bool(m.get('thin'))} for m in by.get(r['code'], [])]
    nmeet = sum(1 for r in rows if r['meet'])

    # ④ ETF (저장해 둔 표. 없거나 7일이 지났으면 다시 받는다 — 지난 날짜를 쌓을 때는 없을 때만)
    meta, names, emap = etf_load(st)
    old = meta is None or (_dt.datetime.strptime(ldate, "%Y%m%d") - _dt.datetime.strptime(str(meta.get('date')), "%Y%m%d")).days >= ETF_AGE
    if "--etf" in a or meta is None or (old and day == ldate):
        try:
            if etf_refresh(st, tk, ldate): meta, names, emap = etf_load(st)
        except Exception as e: print(f"ETF 표 갱신 실패({type(e).__name__}) — 있던 표를 씀", flush=True)
    used = {}
    for r in rows:
        s = emap.get(r['code']) or ''
        r['etf'] = s; r['etfN'] = len(s.split(',')) if s else 0
        for p in (s.split(',') if s else []):
            e = p.split(':')[0]
            if e in names: used[e] = names[e]
    netf = sum(1 for r in rows if r['etfN'])

    done = _dt.datetime.now(_KST)
    dist = collections.Counter(r['streak'] for r in rows)
    counts = {'uni': len(uni), 'has': has, 'noTrend': nbad, 'cand': len(cand), 'rows': len(rows), 'lsFail': lsfail, 'drop': drop,
              'dist': {str(k): dist[k] for k in sorted(dist)}, 'meetStocks': nmeet, 'meetList': len(by), 'etfStocks': netf,
              'naverCalls': len(uni), 'naverSecs': nsec, 'lsCalls': _calls['t1702'], 'lsSecs': lsec, 'secs': round((done - at).total_seconds())}
    out = {'date': day, 'fetchedAt': at.strftime("%Y-%m-%d %H:%M:%S"), 'doneAt': done.strftime("%Y-%m-%d %H:%M:%S"), 'meetDate': day if mdoc else '',
           'etfDate': (meta or {}).get('date') or '', 'etfs': used, 'minDays': MIN_DAYS,
           'src': '후보 = 네이버 종목별 투자자 매매동향(전 종목) · 값 = LS t1702(수량 · 금액) · ETF = 네이버 ETF 목록 + LS t1904', 'rows': rows, 'counts': counts}
    st.put('twin_days', day, out)
    dl = sorted(set(((read(st, 'twin_meta', 'dates') or {}).get('list') or []) + [day]))
    st.put('twin_meta', 'dates', {'list': dl})
    st.put('twin_meta', 'state', {'date': day, 'updatedAt': out['doneAt']})
    st.close()
    print(f"{day} 저장: 쌍끌이 {MIN_DAYS}거래일 이상 {len(rows)}종목 (LS 로 다시 세어 뺀 것 {drop} · LS 못 받음 {lsfail}) / 연속 일수 분포 {counts['dist']}"
          f" / 녹색선 만남과 겹침 {nmeet}종목 (그날 목록 {len(by)}종목{'' if mdoc else ' — 그날 목록 없음'}) / ETF 에 담긴 종목 {netf}"
          f" / LS t1702 {counts['lsCalls']}번 · {lsec}초 / 전체 {counts['secs']}초", flush=True)


if __name__ == "__main__":
    main()
