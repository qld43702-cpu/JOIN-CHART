# -*- coding: utf-8 -*-
"""
JOIN-CHART 녹색선 아래 종목 — 매일 한 번(평일 저녁 8시 넘어, 장후 거래까지 끝난 뒤) GitHub Actions 에서 실행. 관리자 화면 "녹색선 아래 종목"이 읽는 자료를 쌓는다.

  python green.py                    가장 최근에 끝난 거래일 것을 Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON, LS_APP_KEY, LS_APP_SECRET)
  python green.py --date YYYYMMDD    지난 날짜 것을 쌓는다
  python green.py --redo             그 날짜 것이 이미 있어도 다시 계산해 바꾼다 (손으로 돌릴 때만)
  python green.py --dry 파일.json     Firestore 대신 파일에 쌓는다 (시험용)

하는 일 (scripts/backtest/below_past_green.py 와 같은 계산)
  대상: 코스피·코스닥 각각 그날 거래량 상위 100종목. ETF·ETN·스팩·우선주·상장 펀드 제외.
        거래량 = 당일 계산은 네이버 목록에 같이 오는 그날 거래량, 지난 날짜는 야후 일봉.
  단기(60분봉) 탭 기준. 60분봉은 웹 단기 탭과 같은 출처·같은 방식(LS t8412, api/analyze.py 의 get_60m_kr — 장후 거래 봉 포함)으로 받는다.
        그 날짜까지의 봉만 쓴다. 종가 = 그날 마지막 60분봉의 종가.
        LS 호출 한도(초당 1건) 때문에 종목을 하나씩 차례로 받는다(200종목에 15분쯤).
  녹색 선 값 = chart-core.js 841행 fwave(..., PAST_I, PAST_P) 의 현재 봉 위치 값
        시작 (anchor_idx, anchor_price) → 끝 (봉 수 + fut − 1, up_target) 직선.
  기본 조건(base): ① 현재가 < 녹색 선 값  ② 상태 상방  ③ 녹색 선 값 ≤ up_target
        ④ 최근 변곡(recent_pivot) 봉부터 마지막 봉까지 어떤 60분봉의 고가도 그 봉 위치의 녹색 선 값 이상이 된 적 없음
           (닿은 적이 있으면 touched=True, 처음 닿은 봉의 날짜·시각 touchAt). base3 = ①②③ 만 본 것.
  선을 계산한 종목은 조건에 안 맞아도 모두 저장한다. 날짜마다 문서 하나, 이미 있는 날짜는 건너뛴다.

분석 함수와 60분봉 받기는 api/analyze.py 에서 그대로 읽어 실행한다(그 파일은 고치지 않음).
저장(Firestore): green_days/{YYYYMMDD} / green_meta/state
기록(log)에는 건수만 찍는다 — 종목명은 찍지 않는다.
"""
import sys, re, json, time, collections
import datetime as _dt
import urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

import track as T

TOPN = 100
THR = 0.10            # 단기(60분봉) 변곡 기준
FUT = 39              # api/analyze.py 938행
_KST = T._KST


def _num(s):
    try: return float(str(s).replace(",", ""))
    except Exception: return None


def naver_all(market):
    """네이버 시가총액 목록 전체 쪽. (목록, 장 상태)"""
    m = "KOSPI" if market == "코스피" else "KOSDAQ"
    out = []; page = 1; status = ''
    while True:
        j = T._get_json(f"https://m.stock.naver.com/api/stocks/marketValue/{m}?page={page}&pageSize=100")
        if j is None: raise RuntimeError(f"종목 목록을 받지 못함: {market} {page}쪽")
        status = j.get("marketStatus") or status
        st = j.get("stocks", [])
        if not st: break
        for x in st:
            out.append({'code': x.get("itemCode", ""), 'name': x.get("stockName", ""), 'type': x.get("stockEndType", ""), 'market': market,
                        'lvol': _num(x.get("accumulatedTradingVolume")), 'lclose': _num(x.get("closePrice")),
                        'ldate': str(x.get("localTradedAt") or "")[:10].replace("-", "")})
        if page * 100 >= int(j.get("totalCount", 0)): break
        page += 1
    return out, status


def keep(x):
    """ETF·ETN·스팩·우선주·상장 펀드를 뺀다."""
    if x['type'] != "stock": return False
    if not re.fullmatch(r"[0-9A-Z]{6}", x['code']): return False
    if "스팩" in x['name'] or "기업인수목적" in x['name']: return False
    if x['code'][-1] != "0": return False            # 보통주는 코드 끝자리가 0
    if "X클래스" in x['name']: return False
    return True


def yahoo_vol(ticker, day):
    """지난 날짜의 일봉 거래량. 없으면 None, 받지 못하면 'ERR'"""
    url = f"{T.YBASE}/{ticker}?range=1mo&interval=1d&includePrePost=false"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=T.YHEAD), timeout=12) as r:
                j = json.loads(r.read().decode("utf-8"))
            res = (j.get("chart", {}).get("result") or [None])[0]
            if not res: return None
            ts = res.get("timestamp", []) or []; v = res["indicators"]["quote"][0].get("volume", [])
            for i, t in enumerate(ts):
                if _dt.datetime.fromtimestamp(t, _KST).strftime("%Y%m%d") == day and i < len(v) and v[i] is not None:
                    return float(v[i])
            return None
        except urllib.error.HTTPError as e:
            if e.code == 404: return None                # 야후에 없는 종목
            time.sleep(1.5 * (attempt + 1))
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return "ERR"


def load_ls():
    """api/analyze.py 의 LS 60분봉 받기(웹 단기 탭이 쓰는 것)를 그대로 읽어 온다. 돌려주는 값: 받는 함수(종목코드 → 60분봉 목록, 못 받으면 None)
    LS 호출 한도(초당 1건)는 읽어 온 함수가 1.1초 간격 + 다시 부르기로 지킨다 — 종목을 하나씩 차례로 부를 것."""
    import os, ast, requests, urllib3
    urllib3.disable_warnings()
    tree = ast.parse(open(os.path.join(T.ROOT, "api", "analyze.py"), encoding="utf-8").read())
    funcs = ("token", "_ls_chart", "get_60m_kr"); names = ("BASE", "_LS_LAST", "_token_cache")
    nodes = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name in funcs)
             or (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and n.targets[0].id in names)]
    assert len(nodes) == len(funcs) + len(names)
    mod = ast.Module(body=nodes, type_ignores=[]); ast.fix_missing_locations(mod)
    class _Msg(Exception): pass
    ns = {'requests': requests, 'os': os, '_i18n': type('_I', (), {'Msg': _Msg})}
    exec(compile(mod, "analyze_ls", "exec"), ns)
    try: ns['token']()
    except Exception: raise RuntimeError("LS 토큰을 받지 못함 (LS_APP_KEY / LS_APP_SECRET 확인)") from None   # 값은 찍지 않는다
    def fetch(code):
        for attempt in range(3):
            try: return ns['get_60m_kr'](ns['token'](), code)
            except Exception: time.sleep(3 * (attempt + 1))
        return None
    return fetch


def zig_down(cc, thr):
    """build_projection 의 _pivots 와 같은 규칙. 최근 변곡이 고점이면 True(하방)"""
    tr = 1; ex = cc[0]
    for p in cc[1:]:
        if tr == 1:
            if p > ex: ex = p
            elif ex > 0 and (ex - p) / ex >= thr: tr = -1; ex = p
        else:
            if p < ex: ex = p
            elif ex > 0 and (p - ex) / ex >= thr: tr = 1; ex = p
    return tr == -1


def calc(S, it, m15, close, day):
    """한 종목. m15 = 60분봉(이름은 옛 자리 그대로). 선을 계산하지 못하면 (None, 까닭)"""
    m15 = [b for b in (m15 or []) if b['d'] <= day]
    if len(m15) < 15 or m15[-1]['d'] != day: return None, '60분봉 부족'
    if close is None: return None, '종가 없음'
    m15[-1] = dict(m15[-1]); m15[-1]['c'] = close
    if close > m15[-1]['h']: m15[-1]['h'] = close
    if close < m15[-1]['l']: m15[-1]['l'] = close
    try:
        dd = S['build_drawings'](m15, kr=True)
        if 'draws' not in dd: return None, '작도 불가'
        S['resolve_risk'](dd, None)
        risk = dd['risks'][0]['yc'] if dd.get('risks') else None
        pj = S['build_projection'](dd['chart'], dd['draws'], risk, fut=FUT, market=it['market'], period='week', all_risks=dd.get('all_risks'))
    except Exception:
        return None, '계산 오류'
    if not pj or pj.get('up_target') is None: return None, '예측 없음'
    ch = dd['chart']; n = len(ch); cur = float(ch[-1]['c']); upT = float(pj['up_target'])
    # chart-core.js 564, 694~700, 703~716, 841
    fut = pj.get('fut') or 63; total = n + fut
    anchor_i = pj['anchor_idx'] if pj.get('anchor_idx') is not None else n - 1
    recent_i = pj.get('recent_pivot')
    past_i = anchor_i if (recent_i is not None and recent_i < n and anchor_i != recent_i) else None
    if past_i is None: return None, '전 시작점 없음'
    past_p = float(pj['anchor_price']) if pj.get('anchor_price') is not None else float(ch[past_i]['c'])
    line = past_p + (upT - past_p) * ((n - 1) - past_i) / max(1, (total - 1) - past_i)
    if line <= 0 or cur <= 0: return None, '선 값이 0 이하'
    def bar_at(i):                                      # 잘린 앞 봉 수만큼 밀어 원본 봉에서 날짜·시각을 읽는다
        k0 = len(m15) - n + i
        src = m15[k0] if 0 <= k0 < len(m15) and abs(m15[k0]['c'] - float(ch[i]['c'])) < 0.006 else None
        return (src['d'] + " " + src['t'][:2] + ":" + src['t'][2:4]) if src else str(ch[i].get('rawd') or ch[i].get('d') or '')
    at = bar_at(past_i)
    state = '하방' if zig_down([float(b['c']) for b in ch], THR) else '상방'
    # ④ 최근 변곡(recent_pivot) 봉부터 마지막 봉까지, 고가가 그 봉 위치의 녹색 선 값 이상이 된 첫 봉
    den = max(1, (total - 1) - past_i); touch_i = None
    for i in range(max(0, int(recent_i)), n):
        if float(ch[i]['h']) >= past_p + (upT - past_p) * (i - past_i) / den: touch_i = i; break
    touched = touch_i is not None
    return {'code': it['code'], 'name': it['name'], 'market': it['market'], 'close': cur, 'line': round(line, 2),
            'upPct': round((line / cur - 1) * 100, 2), 'vol': int(it['vol']), 'volRank': it['volRank'],
            'anchorAt': at, 'anchorPrice': past_p, 'anchorFirst': past_i == 0, 'state': state,
            'risk': None if risk is None else round(float(risk), 2), 'upTarget': round(upT, 2), 'tgtPct': round((upT / cur - 1) * 100, 2),
            'noSite': not it['code'].isdigit(),
            'touched': touched, 'touchAt': bar_at(touch_i) if touched else '',
            'base3': bool(cur < line and state == '상방' and line <= upT),
            'base': bool(cur < line and state == '상방' and line <= upT and not touched)}, ''


def main():
    a = sys.argv[1:]
    dry = a[a.index("--dry") + 1] if "--dry" in a else None
    day = a[a.index("--date") + 1] if "--date" in a and a.index("--date") + 1 < len(a) else ''
    day = day if re.fullmatch(r"\d{8}", day or '') else None
    redo = "--redo" in a

    lists = {}; status = ''
    for mk in ("코스피", "코스닥"):
        lists[mk], s = naver_all(mk); status = s or status
    ldate = collections.Counter(x['ldate'] for mk in lists for x in lists[mk] if x['ldate']).most_common(1)[0][0]
    live = day is None or day == ldate                   # 목록의 거래량이 곧 그날 거래량인가
    if day is None: day = ldate
    # 그날 봉이 끝났는지는 시각으로 본다 (네이버 장 상태는 정규장이 끝난 16:45 에도 OPEN 이어서 12/1 예약 실행이 저장하지 않고 끝났음)
    # 60분봉에는 장후 거래 봉(~20:00)이 들어 있어 저녁 8시 전에는 그날 봉이 다 차지 않는다
    nowk = _dt.datetime.now(_KST)
    if live and day == nowk.strftime("%Y%m%d") and nowk.strftime("%H%M") < "2000":
        print(f"저녁 8시 전이라 {day} 60분봉이 아직 끝나지 않음 — 저장하지 않고 끝냄"); return

    st = T.FileStore(dry) if dry else T.FireStore()
    if day in st.all('green_meta').get('dates', {}).get('list', []) and not redo:
        print(f"{day} 자료가 이미 있음 — 건너뜀"); return

    uni = [x for mk in lists for x in lists[mk] if keep(x)]
    if live:
        for x in uni: x['vol'] = x['lvol'] if x['ldate'] == day else None
    else:
        with ThreadPoolExecutor(max_workers=12) as ex:
            vols = list(ex.map(lambda x: yahoo_vol(x['code'] + T.suffix(x['market']), day), uni))
        for _ in range(2):
            bad = [i for i, v in enumerate(vols) if v == "ERR"]
            if not bad: break
            time.sleep(5)
            for i in bad: vols[i] = yahoo_vol(uni[i]['code'] + T.suffix(uni[i]['market']), day)
        nbad = sum(1 for v in vols if v == "ERR")
        if nbad > len(uni) * 0.02: raise SystemExit(f"거래량을 받지 못한 종목 {nbad}개 — 저장하지 않고 끝냄")
        for x, v in zip(uni, vols): x['vol'] = None if v == "ERR" else v

    items = []; cnt_uni = {}
    for mk in ("코스피", "코스닥"):
        sub = sorted([x for x in uni if x['market'] == mk and x['vol']], key=lambda x: -x['vol'])
        cnt_uni[mk] = len(sub)
        if len(sub) < TOPN: raise SystemExit(f"{mk} 거래량 있는 종목 {len(sub)}개 — 저장하지 않고 끝냄")
        for rank, x in enumerate(sub[:TOPN], 1):
            x['volRank'] = rank; items.append(x)

    S = T.load_site()
    try: fetch = load_ls()
    except RuntimeError as e: raise SystemExit(f"{e} — 저장하지 않고 끝냄")

    rows = []; why = collections.Counter(); nofetch = 0; t0 = time.time()
    for it in items:                                     # LS 호출 한도 때문에 하나씩 차례로
        m60 = fetch(it['code'])
        if m60 is None: nofetch += 1
        upto = [b for b in (m60 or []) if b['d'] <= day]
        close = upto[-1]['c'] if upto and upto[-1]['d'] == day else None      # 그날 마지막 60분봉의 종가
        r, w = calc(S, it, m60, close, day)
        if r: rows.append(r)
        else: why[w] += 1
    print(f"60분봉 받기·계산: {len(items)}종목 {int(time.time() - t0)}초", flush=True)
    if nofetch > len(items) * 0.1 or len(rows) < len(items) * 0.5:
        raise SystemExit(f"60분봉을 받지 못한 종목 {nofetch}개, 계산한 종목 {len(rows)}개 — 저장하지 않고 끝냄")

    rows.sort(key=lambda r: -r['vol'])
    def cnt(fn): return {'kospi': sum(1 for r in rows if r['market'] == "코스피" and fn(r)), 'kosdaq': sum(1 for r in rows if r['market'] == "코스닥" and fn(r))}
    now = _dt.datetime.now(_KST).strftime("%Y-%m-%d %H:%M")
    counts = {'target': len(items), 'calc': len(rows), 'noLine': dict(why),
              'below': cnt(lambda r: r['close'] < r['line']), 'base': cnt(lambda r: r['base']), 'base3': cnt(lambda r: r['base3']),
              'universe': {'kospi': cnt_uni["코스피"], 'kosdaq': cnt_uni["코스닥"]}, 'volSrc': '네이버' if live else '야후'}
    st.put('green_days', day, {'date': day, 'updatedAt': now, 'counts': counts, 'rows': rows})
    dates = sorted(set(st.all('green_meta').get('dates', {}).get('list', []) + [day]))
    st.put('green_meta', 'dates', {'list': dates})
    st.put('green_meta', 'state', {'updatedAt': now, 'lastDate': dates[-1]})
    st.close()
    b, c, c3 = counts['below'], counts['base'], counts['base3']
    print(f"{day} 저장: 대상 {len(items)} / 선 계산 {len(rows)} / 선 아래 {b['kospi'] + b['kosdaq']} (코스피 {b['kospi']}, 코스닥 {b['kosdaq']})"
          f" / 세 조건 {c3['kospi'] + c3['kosdaq']} (코스피 {c3['kospi']}, 코스닥 {c3['kosdaq']})"
          f" / 기본 조건(네 가지) {c['kospi'] + c['kosdaq']} (코스피 {c['kospi']}, 코스닥 {c['kosdaq']}) / 못 그림 {sum(why.values())} / 거래량 {counts['volSrc']}")


if __name__ == "__main__":
    main()
