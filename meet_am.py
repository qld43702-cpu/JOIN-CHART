# -*- coding: utf-8 -*-
"""
JOIN-CHART 녹색선 만남 · 아침 받기 — 평일 09:15(한국), GitHub Actions(meet_am.yml) 에서 실행.
관리자 화면 "녹색선 만남"의 테마 단추 줄(아침 등락률 순)과 "아침 %" 칸이 읽는 자료를 쌓는다. 회원이 보는 사이트와 다른 메뉴는 건드리지 않는다.
평소 실행은 열쇠가 필요 없다(네이버 공개 주소만 읽는다). 나중에 채우기(--fill)의 테마 등락률만 LS 열쇠를 쓴다.

  python meet_am.py                 지금 것을 Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON)
  python meet_am.py --wait          09:15:00(한국) 전이면 그 시각까지 기다렸다가 받는다 (예약 실행용. 지났으면 바로 받는다)
  python meet_am.py --redo          이미 있어도 다시 받아 바꾼다 (손으로 돌릴 때만)
  python meet_am.py --test          시험 저장: 문서에 test = True 를 적는다. 진짜 저장분이 이미 있으면 건드리지 않는다
  python meet_am.py --delete        가장 최근 날짜의 시험 저장분(test = True)만 지운다. 진짜 저장분은 지우지 않는다
  python meet_am.py --fill          09:15 에 받지 못한 날, 그날 안에 나중에 채운다: 종목마다 네이버 1분봉에서 09:15:00 의 가격을 잡고, 테마 등락률은 LS 로 구한다(환경변수 LS_APP_KEY, LS_APP_SECRET).
                                    진짜 저장분이 이미 있으면 건드리지 않는다. 종목만 채워 둔 저장분이면 테마만 더한다
  python meet_am.py --fill --probe  저장하지 않고 LS 응답 모양과 테마 3개만 찍어 본다
  python meet_am.py --show          읽기만: 가장 최근 날짜 저장분의 테마 등락률 건수와 위 · 아래 10개를 찍는다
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
  테마 등락률: 네이버가 지난 시각의 값을 주지 않으므로 LS 로 구한다 — 테마의 구성 종목(LS 테마 t8425 · t1537 에 이름이 같은 테마가 있으면 그 구성 종목, 없으면 테마 갱신본에 쌓아 둔 구성 종목)마다
  LS 1분봉(t8412)의 09:15:00 값 ÷ 전일 종가 − 1 을 구해 평균한다(09:15 앞에 거래가 없던 종목은 뺀다. 네이버 값과 조금 다를 수 있다). 지금 시각의 값을 대신 넣지 않는다.
  LS 호출은 TR 마다 1.1초 간격, 같은 종목은 한 번만. 화면 단추에 나오는 테마부터 채워 저장하고 나머지를 채워 다시 저장한다. themes 의 줄: {name, chg, n 평균에 든 종목 수, of 구성 종목 수, src}
  문서에 late = True, filledAt(채운 시각)을 적고, fetchedAt 에는 "09:15 기준, 나중에 채움 hh:mm:ss" 를 적어 구분한다.
기록(log)에는 건수와 시각만 찍는다 — 종목명·종목코드는 찍지 않는다.
"""
import sys, re, time, collections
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


def ls_open():
    """LS 를 부르는 함수를 만든다 (토큰은 api/analyze.py 의 token 을 그대로 읽어 쓴다. 그 파일은 고치지 않는다).
    call(path, tr, body, cont, ck) → (응답, 머리말). TR 마다 1.1초 간격, 한도 오류(IGW00201)면 다시 부른다. 열쇠가 없거나 토큰을 못 받으면 RuntimeError"""
    import os, ast, requests, urllib3
    urllib3.disable_warnings()
    tree = ast.parse(open(os.path.join(T.ROOT, "api", "analyze.py"), encoding="utf-8").read())
    nodes = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name == "token")
             or (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and n.targets[0].id in ("BASE", "_token_cache", "_KST"))]
    assert len(nodes) == 4
    mod = ast.Module(body=nodes, type_ignores=[]); ast.fix_missing_locations(mod)
    class _Msg(Exception): pass
    ns = {'requests': requests, 'os': os, '_dt': _dt, '_i18n': type('_I', (), {'Msg': _Msg})}
    exec(compile(mod, "analyze_ls_token", "exec"), ns)
    try: ns['token']()
    except Exception: raise RuntimeError("LS 토큰을 받지 못함 (LS_APP_KEY / LS_APP_SECRET 확인)") from None   # 값은 찍지 않는다
    last = {}
    def call(path, tr, body, cont="N", ck=""):
        j = {}; r = None
        for _try in range(8):
            w = 1.1 - (time.time() - last.get(tr, 0))
            if w > 0: time.sleep(w)
            last[tr] = time.time()
            hd = {"Content-Type": "application/json; charset=UTF-8", "authorization": f"Bearer {ns['token']()}", "tr_cd": tr, "tr_cont": cont}
            if ck: hd["tr_cont_key"] = ck
            try:
                r = requests.post(ns['BASE'] + path, verify=False, timeout=10, headers=hd, json=body); j = r.json()
            except Exception:
                j = {}; r = None; time.sleep(2); continue
            if j.get("rsp_cd") != "IGW00201": break
        return j, (r.headers if r is not None else {})
    return call


def ls_slot(call, code, day):
    """LS 1분봉(t8412)으로 그 종목의 day 09:15:00 등락률(%). 봉 시각은 그 1분이 끝나는 시각이라 09:15:00 봉까지의 마지막 종가를 쓴다.
    전일 종가는 같은 응답의 jiclose. 돌려주는 값: 등락률 / 'none' = 09:15 앞에 거래 없음 / None = 못 받음"""
    end = SLOT + "00"
    body = {"shcode": code, "ncnt": 1, "qrycnt": 500, "nday": "0", "sdate": day, "edate": day, "cts_date": "", "cts_time": "", "comp_yn": "N"}
    rows = []; ob0 = None; cont = "N"; ck = ""
    for _ in range(3):                                            # 500봉에 09:15 앞 봉이 안 들어오면(늦은 시각에 돌릴 때) 이어 받는다
        j, h = call("/stock/chart", "t8412", {"t8412InBlock": body}, cont, ck)
        ob = j.get("t8412OutBlock"); rr = j.get("t8412OutBlock1") or []
        if ob is None and not rr: break
        if ob0 is None: ob0 = ob or {}
        rows += rr
        if not rr or any(str(x.get('date')) < day or str(x.get('time')).zfill(6) <= end for x in rr): break
        nd = str((ob or {}).get("cts_date") or "").strip(); nt = str((ob or {}).get("cts_time") or "").strip()
        if h.get("tr_cont") != "Y" or not nd: break
        body = dict(body, cts_date=nd, cts_time=nt); cont = "Y"; ck = h.get("tr_cont_key") or ""
    if ob0 is None: return None
    try:
        prev = float(ob0.get('jiclose') or 0)
        bars = sorted((str(x['time']).zfill(6), float(x['close'])) for x in rows if str(x.get('date')) == day and str(x['time']).zfill(6) <= end)
    except Exception: return None
    if not bars: return 'none'
    if not prev or not bars[-1][1]: return None
    return (bars[-1][1] / prev - 1) * 100


_norm = lambda s: re.sub(r"[\s/·()\-,.&+]", "", str(s or "")).lower()


def fill_themes(st, mdate, out, probe=False):
    """나중에 채운 저장분(out)에 테마 등락률을 더한다. 테마 = 그 목록에 쌓인 테마 순위표(doc.theme.list)의 테마 전부.
    구성 종목: LS 테마(t8425 목록 · t1537 구성 종목)에 이름이 같은 것이 있으면 LS 것, 없으면 그 테마 갱신본(theme_weeks)에 쌓인 구성 종목.
    종목 등락률: LS 1분봉의 09:15:00 값 ÷ 전일 종가 − 1 (같은 종목은 한 번만 받는다). 테마 등락률 = 구성 종목 등락률의 평균(09:15 앞에 거래가 없던 종목은 뺀다).
    그 목록에 종목이 1개 이상 있는 테마(화면 단추에 나오는 테마)부터 채워 한 번 저장하고, 나머지를 채워 다시 저장한다."""
    t0 = time.time(); day = out['amDate']
    doc = read(st, 'meet_days', mdate) or {}
    th = doc.get('theme') or {}
    names = [t.get('name') for t in (th.get('list') or []) if t.get('name')]
    if not names:
        print("그 목록에 테마 순위표가 없음 — 테마 등락률을 채우지 않음"); return False
    tw = read(st, 'theme_weeks', str(th.get('date') or '')) or {}
    info = {t.get('name'): t for t in (tw.get('themes') or [])}
    try: call = ls_open()
    except RuntimeError as e:
        print(f"{e} — 테마 등락률을 채우지 않음"); return False

    j, _h = call("/stock/sector", "t8425", {"t8425InBlock": {"dummy": ""}})
    lst = j.get("t8425OutBlock") or []
    lsn = {}
    for x in lst:
        if x.get('tmname') and x.get('tmcode'): lsn.setdefault(_norm(x['tmname']), x['tmcode'])
    tm = {}                                                       # 테마 이름 → LS 테마 코드 (대표 이름이나 합쳐진 이름 가운데 하나가 LS 테마 이름과 같을 때)
    for n in names:
        for m in [n] + list((info.get(n) or {}).get('members') or []):
            if _norm(m) in lsn: tm[n] = lsn[_norm(m)]; break
    print(f"LS 테마 {len(lst)}개 / 목록의 테마 {len(names)}개 가운데 LS 에 같은 이름이 있는 것 {len(tm)}개, 없는 것 {len(names) - len(tm)}개(쌓아 둔 구성 종목을 씀)", flush=True)

    shown = {x.get('n') for r in (doc.get('rows') or []) for x in (r.get('themes') or [])}
    order = [n for n in names if n in shown] + [n for n in names if n not in shown]
    nshown = sum(1 for n in names if n in shown)
    if probe: order = order[:3]

    memb = {}; src = {}
    def members(n):
        if n in memb: return memb[n]
        got = None
        if n in tm:
            j, _h = call("/stock/sector", "t1537", {"t1537InBlock": {"tmcode": tm[n]}})
            rr = j.get("t1537OutBlock1")
            if probe: print("t1537 응답 칸:", sorted(k for k in j if k != 'rsp_msg'), "/ 줄 칸:", sorted((rr or [{}])[0].keys()), "/ 줄 수:", len(rr or []), flush=True)
            if rr: got = [str(x.get('shcode')) for x in rr if x.get('shcode')]; src[n] = 'LS'
        if not got:
            got = [str(s.get('code')) for s in ((info.get(n) or {}).get('stocks') or []) if s.get('code')]; src[n] = '쌓아 둔 구성 종목' if got else None
        memb[n] = got
        return got

    rate = {}; res = {}; stat = {'ok': 0, 'none': 0, 'fail': 0}
    def one(n):
        cs = members(n); vals = []
        for c in cs:
            if c not in rate:
                v = ls_slot(call, c, day)
                if v is None: v = ls_slot(call, c, day)             # 못 받으면 한 번 더
                rate[c] = v
                stat['ok' if isinstance(v, float) else ('none' if v == 'none' else 'fail')] += 1
            if isinstance(rate[c], float): vals.append(rate[c])
        res[n] = {'name': n, 'chg': round(sum(vals) / len(vals), 2) if vals else None, 'n': len(vals), 'of': len(cs), 'src': src.get(n)}

    def save(stage):
        out['themes'] = [res[n] for n in names if n in res]
        c = out.setdefault('counts', {})
        c['themes'] = len(out['themes']); c['themesWithRate'] = sum(1 for t in out['themes'] if t['chg'] is not None)
        c['themeFill'] = {'stage': stage, 'listThemes': len(names), 'shown': nshown, 'lsMatched': len(tm), 'fromLS': sum(1 for n in res if res[n]['src'] == 'LS'),
                          'stocks': len(rate), 'stocksOk': stat['ok'], 'noTrade': stat['none'], 'noFetch': stat['fail'], 'secs': int(time.time() - t0)}
        out['themesSrc'] = 'LS 테마 구성 종목(t1537) · LS 1분봉(t8412) 09:15 값의 평균. LS 에 같은 이름이 없는 테마는 쌓아 둔 구성 종목'
        out['themesFilledAt'] = _dt.datetime.now(_KST).strftime("%Y-%m-%d %H:%M:%S")
        st.put('meet_am', mdate, out)
        print(f"테마 등락률 저장({stage}): 테마 {c['themes']}개 (등락률 있음 {c['themesWithRate']}) / 받은 종목 {len(rate)}개 (값 있음 {stat['ok']} · 09:15 앞 거래 없음 {stat['none']} · 못 받음 {stat['fail']}) / {int(time.time() - t0)}초", flush=True)

    for i, n in enumerate(order):
        one(n)
        if probe and i == 0:
            c0 = (memb[n] or [None])[0]
            if c0:
                j, _h = call("/stock/chart", "t8412", {"t8412InBlock": {"shcode": c0, "ncnt": 1, "qrycnt": 500, "nday": "0", "sdate": day, "edate": day, "cts_date": "", "cts_time": "", "comp_yn": "N"}})
                rr = j.get("t8412OutBlock1") or []; ob = j.get("t8412OutBlock") or {}
                ts = sorted(str(x.get('time')).zfill(6) for x in rr)
                print("t8412 머리 칸:", sorted(ob.keys()), "/ 줄 칸:", sorted((rr or [{}])[0].keys()), "/ 줄 수:", len(rr), "/ 날짜:", sorted({str(x.get('date')) for x in rr}),
                      "/ 시각 처음 3:", ts[:3], "끝 2:", ts[-2:], "/ 응답:", j.get('rsp_cd'), flush=True)
                nv = at_slot(c0, day); lv = rate.get(c0)
                print("같은 종목 하나의 09:15 등락률 — LS:", (round(lv, 2) if isinstance(lv, float) else lv), "/ 네이버:", (nv.get('chg') if isinstance(nv, dict) else nv), flush=True)
        if not probe and i + 1 == nshown: save('화면에 나오는 테마')
    if probe:
        print("시험: 테마 3개 —", [(res[n]['chg'], res[n]['n'], res[n]['of'], res[n]['src']) for n in order], "/ 저장하지 않음", flush=True)
        return False
    save('모두')
    return True


def fill(st, mdate, old, probe=False):
    """09:15 에 받지 못한 날을 나중에 채운다. 종목 = 네이버 1분봉의 09:15 값(그날 안에만), 테마 = fill_themes (LS). 이미 종목만 채워 둔 저장분이면 테마만 더한다."""
    if old and not old.get('test') and not old.get('late'):
        print(f"{mdate} 에 묶인 아침 자료가 이미 있음 (받은 시각 {old.get('fetchedAt')}) — 건너뜀"); return
    if old and old.get('late'):
        if any(t.get('chg') is not None for t in (old.get('themes') or [])) and (old.get('counts') or {}).get('themeFill', {}).get('stage') == '모두' and not probe:
            print(f"{mdate} 에 묶인 아침 자료가 이미 있음 (나중에 채움, 테마까지) — 건너뜀"); return
        fill_themes(st, mdate, old, probe); st.close(); return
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
    if probe:
        print("시험: 종목은 저장하지 않음"); fill_themes(st, mdate, out, True); st.close(); return
    st.put('meet_am', mdate, out)
    st.put('meet_am_meta', 'state', {'meetDate': mdate, 'amDate': today, 'fetchedAt': stamp, 'doneAt': out['doneAt'], 'late': True})
    print(f"{mdate} 목록에 묶어 저장 (나중에 채움): 아침 날짜 {today} / {SLOT[:2]}:{SLOT[2:]} 기준 / 채운 시각 {at.strftime('%H:%M:%S')} ({counts['secs']}초)"
          f" / 목록 종목 {counts['listStocks']}개 가운데 채움 {counts['stocks']}개 · {SLOT[:2]}:{SLOT[2:]} 앞 거래 없음 {counts['noTrade']}개 · 못 받음 {counts['noFetch']}개", flush=True)
    fill_themes(st, mdate, out)
    st.close()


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

    if "--show" in a:                                           # 읽기만: 저장분의 테마 등락률 건수와 위 · 아래 10개 (테마 이름만. 종목은 찍지 않는다)
        if not old: print(f"{mdate} 에 묶인 아침 자료가 없음"); return
        ts = [t for t in (old.get('themes') or []) if t.get('chg') is not None]
        ts.sort(key=lambda t: -t['chg'])
        print(f"{mdate} 아침 자료: 받은 시각 {old.get('fetchedAt')} / 테마 {len(old.get('themes') or [])}개 (등락률 있음 {len(ts)}) / 종목 {len(old.get('stocks') or {})}개 / {(old.get('counts') or {}).get('themeFill')}")
        print("등락률 없음:", [(t.get('name'), t.get('of'), t.get('src')) for t in (old.get('themes') or []) if t.get('chg') is None])
        for i, t in enumerate(ts[:10]): print(f"위 {i + 1}. {t['name']} {t['chg']:+.2f}% (종목 {t.get('n')}/{t.get('of')}, {t.get('src')})")
        for t in ts[-10:]: print(f"아래. {t['name']} {t['chg']:+.2f}% (종목 {t.get('n')}/{t.get('of')}, {t.get('src')})")
        return

    if "--fill" in a:
        fill(st, mdate, old, "--probe" in a); return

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
