# -*- coding: utf-8 -*-
"""
JOIN-CHART 녹색선 만남 — 평일 밤, 그날 테마 갱신(theme.yml, 밤 9시)이 끝나면 GitHub Actions(meet.yml) 에서 이어서 실행 (green.py 저장도 끝난 뒤).
관리자 화면 "녹색선 만남"이 읽는 자료를 쌓는다. 회원이 보는 사이트의 계산은 건드리지 않는다(읽어서 쓰기만 한다).

  python meet.py                    가장 최근에 끝난 거래일 것을 Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON, LS_APP_KEY, LS_APP_SECRET)
  python meet.py --date YYYYMMDD    지난 날짜 것을 쌓는다 (그 날짜까지의 봉만 쓴다)
  python meet.py --redo             그 날짜 것이 이미 있어도 다시 계산해 바꾼다 (손으로 돌릴 때만)
  python meet.py --dry 파일.json     Firestore 대신 파일에 쌓는다 (시험용)
  python meet.py --tag              이미 쌓인 날짜 것(--date 가 없으면 가장 최근)에 테마 · 업종만 다시 붙인다 (봉을 받지 않고 다른 값은 그대로)
  python meet.py --streak           이미 쌓인 모든 날짜에 신규 · 중복(streak)만 다시 채운다 (봉을 받지 않고 다른 값은 그대로. 지난 날짜를 다시 쌓은 뒤에도 돌린다)
  python meet.py --amt              이미 쌓인 모든 날짜의 줄에 그날 거래량(vol) · 거래대금(val)만 채운다 (야후 일봉. 봉을 받지 않고 다른 값은 그대로)
  python meet.py --sig              이미 쌓인 모든 날짜의 줄에 하향 · 상방 횟수(down · up)만 다시 채운다 (네이버 일봉만 받고 다른 값은 그대로)
  python meet.py --carry            이미 쌓인 날짜를 앞에서부터 차례로: 앞 날짜 목록에 있다가 그날 순위에서 밀려 검사받지 못했던 종목을 그 날짜까지의 봉으로 검사해 통과한 줄만 더한다
                                    (이미 저장된 줄의 값은 그대로. 며칠째는 모든 날짜에 다시 맞춘다)
  python meet.py --fix              이미 쌓인 모든 날짜의 줄에 진짜 선 구분(riskReal) · 세 봉 판정(judge) · 고정 위험선(fixRisk · fixDate · fixPct)을 채운다
                                    (목록에 걸린 종목의 봉을 다시 받아 날짜마다 그 날짜까지의 봉으로 계산한다. 다른 값은 그대로)

무엇을 찾는가
  화면의 두 녹색선(진한 선 · 흐린 선)이 모두 위로 향하고, 그 끝인 상승 목표가까지 아직 많이 남은 종목.
  60분봉 · 일봉 · 주봉 각각 따로 계산한다(웹의 단기 · 중기 · 장기 탭과 같은 봉, 같은 계산).

두 선 (봉 종류마다, 화면 그대로 — chart-core.js 696~719 · 839 · 843)
  현재 선: 진한 녹색 점선. 최근 변곡(값은 그 봉의 2일선) → 미래 마지막 봉(봉 수 + fut − 1)의 상승 목표가(up_target).
  과거 선: 흐린 녹색 점선. 직전 변곡(anchor_idx, 값은 anchor_price) → 같은 봉, 같은 목표가.
  목표가 = 화면의 상승 목표가(up_target).

통과 조건 (차례로, 모두)
  ① 흐린 선이 있다  ② 목표가가 현재 선의 시작 가격보다 높고 과거 선의 시작 가격보다도 높다  ③ 목표가 ÷ 현재가 − 1 >= 30%
  ④ 현재 선이 출발한 봉 이후로 고가가 목표가에 닿은 적이 없다  ⑤ 그 봉의 판정(chart-core.js judgeDir)이 상방

함께 쌓는 값
  기울기(하루 %) = 봉당 기울기 ÷ 그 선의 시작 가격 × 100 × 하루 봉 수 (60분봉 = 최근 20거래일의 하루 봉 수 가운데값, 일봉 1, 주봉 1/5)
  위험선(dn_target)과 현재가가 위험선보다 몇 % 위인지,
  그 위험선이 교차점에서 나온 진짜 선인지(riskReal — 선이 없어 변동성으로 구한 값이 들어간 줄은 False),
  위험선 바로 아래의 다음 위험선(risk2 — 교차점 가운데 위험선보다 낮은 것 중 가장 높은 값. 없으면 None. 화면이 위험선이 깨졌을 때 보여 준다),
  세 봉의 판정(judge = {'60': · 'D': · 'W':} 각각 'up' 상방 · 'dn' 하방 · 'flat' 중립 · 계산이 없으면 None — 통과 조건 ⑤와 같은 함수의 결과, 회원용 웹이 탭마다 보여 주는 판정),
  2일선 하향 신호 횟수(down) · 상향 모양 횟수(up) — 지난 40거래일 안에서, 신호 봉의 2일선 값이 기준 가격(그 목록 날짜의 일봉 종가)의 위아래 10% 안인 것만 센다
  (신호 정의는 아래 signal_days · shape_days — 지운 메뉴 "2일선 하향 조건" · "상향 모양"이 쓰던 것 그대로, 네이버 일봉. 60분봉 · 일봉 · 주봉 어느 줄이든 일봉으로 센다),
  거래량 상위인지 · 거래대금 상위인지와 시장 안에서의 각 순위, 그날 거래량(vol, 주) · 거래대금(val, 원) — 화면의 정렬 단추가 쓴다.

대상 (이 메뉴만): 그날 거래량 상위(코스피 100 + 코스닥 100)와 거래대금 상위(코스피 100 + 코스닥 100)를 합친 종목 전부.
    빼는 종목은 green.py 의 keep() 그대로. 당일은 네이버 시가총액 목록의 거래량 · 거래대금 칸, 지난 날짜는 야후 일봉의 거래량 · 종가 × 거래량.
    거기에 더해, 바로 앞 날짜의 목록에 걸려 있던 종목도 그날 순위와 상관없이 같이 검사한다(통과 조건은 같다 — 통과하면 남고, 통과하지 못하면 빠진다).
    그렇게 남은 줄(그날 거래량 상위에도 거래대금 상위에도 들지 못한 종목)에는 thin = True("거래 줄어듦")를 적는다. 그날의 거래량 · 거래대금 값과 시장 안 순위(100위 밖 순위 그대로)도 같이 쌓는다.
봉: api/analyze.py 의 get_week_kr · get_day_kr · get_60m_kr 를 그대로 읽어 부른다(그 파일은 고치지 않음). 오늘 봉 덮어쓰기(t1102)는 하지 않는다(저녁에 돌아 봉이 끝난 뒤).
    주봉의 그 주 봉은 그 날짜까지의 일봉으로 만든다(지난 날짜를 쌓을 때 그 뒤 날짜가 섞이지 않게).
    LS 호출 한도(TR 마다 초당 1건) 때문에 종목을 하나씩 차례로 받는다.
테마 · 업종 (이 메뉴만): 통과한 줄마다 가장 최근 테마 갱신본(theme.py 가 매일 밤 쌓는 theme_weeks. 그날 갱신이 실패했으면 앞 날짜 것)에서 그 종목이 든 테마를 순위 순으로 붙이고(themes — 테마의 종목은 네이버 테마 구성, a = 블로그 글에 나온 횟수),
    네이버 업종 이름(sector)도 같이 붙인다. 화면이 "테마 상위 N개" 숫자에 따라 테마를 보이고, 그 안에 든 테마가 없으면 업종을 보인다.
    그날 쓴 테마 순위표는 문서의 theme 에 같이 쌓는다. 테마 · 업종을 못 받아도 나머지는 그대로 쌓는다.
신규 · 중복 (이 메뉴만): 그날 목록을 바로 앞에 쌓인 날짜의 목록과 비교해 줄마다 streak 를 넣는다(비교 단위 = 종목).
    앞 날짜에 어느 봉으로도 없던 종목 = 1(신규), 어느 봉으로든 있던 종목 = 앞 날짜 값 + 1(오늘을 포함해 연속으로 목록에 든 거래일 수).
    한 종목의 여러 줄은 모두 같은 값. 중복 종목인데 그 봉으로는 앞 날짜에 없던 줄은 tfNew = True("봉 추가"). 통과 조건과 다른 값은 그대로다.
고정 위험선 (이 메뉴만): 줄(종목 + 봉)마다, 그 줄이 목록에 이어서 걸려 있는 동안의 첫날 위험선을 fixRisk 로 쌓고 날마다 그대로 이어 간다(fixDate = 잡은 날짜).
    앞 날짜 목록에 그 줄이 없었으면(새로 걸렸거나, 빠졌다가 다시 걸렸으면) 그날 값으로 새로 잡는다. 진짜 선(riskReal)만 쓴다 — 첫날에 진짜 선이 없던 줄은 그 뒤 처음 선이 생긴 날의 값.
    fixPct = 그날 종가가 고정 위험선보다 몇 % 위인지(아래면 음수). 오늘 다시 계산한 위험선(risk · riskPct)은 그대로 따로 쌓는다.
W자 저점 높아짐 (이 메뉴만): 줄마다 wUp(그 종목의 일봉으로 판정 — 60분 · 일 · 주 어느 봉으로 걸린 줄이든 같은 값)과 w 를 쌓는다. 통과 조건이 아니다(줄을 빼지 않고 화면이 거른다).
    w = {t1d · t1(첫 골 날짜 · 2일선 값), pd · p(사이 봉우리), t2d · t2(두 번째 골), pct(두 번째 골이 첫 골보다 몇 % 높은지)}. 보는 법은 아래 '일봉 "W자 저점 높아짐"'에.
저장(Firestore): meet_days/{YYYYMMDD} / meet_meta/dates · state.  통과한 줄만 쌓는다(한 줄 = 종목 + 봉 종류). 단계별 건수는 counts 에.
기록(log)에는 건수만 찍는다 — 종목명·종목코드는 찍지 않는다.
"""
import sys, re, json, time, math, statistics, threading, collections
import urllib.request, urllib.error
import datetime as _dt
from concurrent.futures import ThreadPoolExecutor

import track as T
import green as G

PCT = 0.30            # 목표가까지 남은 폭
SIGDAYS = 40          # 신호 횟수를 세는 거래일 수
SIGPCT = 0.10         # 신호 봉의 2일선 값이 기준 가격(그 날짜 종가)의 위아래 이 폭 안일 때만 센다
TOPN = G.TOPN         # 시장마다 거래량 상위 100, 거래대금 상위 100
_KST = T._KST
# 봉 종류: (저장 이름, analyze.py 가 build_projection 에 주는 fut, period)
TFS = (('60', 39, 'week'), ('D', 52, 'month'), ('W', 63, 'quarter'))
STAGES = ('calc', 'past', 'above', 'pct30', 'noTouch', 'final')


def load_ls():
    """api/analyze.py 의 LS 주봉·일봉·60분봉 받기(웹 세 탭이 쓰는 것)를 그대로 읽어 온다.
    돌려주는 값: 받는 함수(종목코드 → (주봉, 일봉, 60분봉), 못 받으면 None), 같은 주인지 보는 함수"""
    import os, ast, requests, urllib3
    urllib3.disable_warnings()
    tree = ast.parse(open(os.path.join(T.ROOT, "api", "analyze.py"), encoding="utf-8").read())
    funcs = ("token", "_ls_chart", "_ls_t8410", "get_60m_kr", "_since", "get_week_kr", "get_day_kr", "_week_of", "_now_kst")
    names = ("BASE", "_LS_LAST", "_token_cache", "_KST")
    nodes = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name in funcs)
             or (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and n.targets[0].id in names)]
    assert len(nodes) == len(funcs) + len(names)
    mod = ast.Module(body=nodes, type_ignores=[]); ast.fix_missing_locations(mod)
    class _Msg(Exception): pass
    ns = {'requests': requests, 'os': os, '_dt': _dt, '_i18n': type('_I', (), {'Msg': _Msg})}
    exec(compile(mod, "analyze_ls3", "exec"), ns)
    try: ns['token']()
    except Exception: raise RuntimeError("LS 토큰을 받지 못함 (LS_APP_KEY / LS_APP_SECRET 확인)") from None   # 값은 찍지 않는다
    def once(code):
        tk = ns['token'](); h = {}
        def f60():                                         # analyze.py 처럼 60분봉(t8412)은 주봉·일봉(t8410)과 나란히 받는다
            try: h['v'] = ns['get_60m_kr'](tk, code)
            except Exception as e: h['e'] = e
        th = threading.Thread(target=f60); th.start()
        try:
            wk = ns['get_week_kr'](tk, code); dy = ns['get_day_kr'](tk, code)
        finally:
            th.join()
        if 'e' in h: raise h['e']
        return wk, dy, h.get('v')
    def fetch(code):
        for attempt in range(3):
            try: return once(code)
            except Exception: time.sleep(3 * (attempt + 1))
        return None
    return fetch, ns['_week_of']


def upto(wk, dy, h1, day, week_of):
    """그 날짜까지의 봉만. 주봉의 그 주 봉은 그 날짜까지의 일봉으로 만든다."""
    dy = [b for b in (dy or []) if b['d'] <= day]
    h1 = [b for b in (h1 or []) if b['d'] <= day]
    wd = week_of(day)
    wk = [b for b in (wk or []) if week_of(b['d']) < wd]
    cur = [b for b in dy if week_of(b['d']) == wd]
    if cur:
        wk.append({'d': cur[0]['d'], 'o': cur[0]['o'], 'h': max(b['h'] for b in cur), 'l': min(b['l'] for b in cur),
                   'c': cur[-1]['c'], 'v': sum(b.get('v', 0) for b in cur)})
    return wk, dy, h1


def site(S, wk, dy, h1, mk):
    """api/analyze.py handler 와 같은 차례로 세 탭을 계산한다. 돌려주는 값: {'W': 블록, 'D': 블록, '60': 블록} (블록에 projection)"""
    bd = S['build_drawings']; rr = S['resolve_risk']; bp = S['build_projection']
    def blk(b):
        try: return bd(b, kr=True) if b and len(b) >= 15 else {'error': '데이터 부족'}
        except Exception: return {'error': '계산 오류'}
    dd = blk(wk); mm = blk(dy); tt = blk(h1)
    if 'draws' in dd: rr(dd, mm if 'draws' in mm else None)
    if 'draws' in mm: rr(mm, tt if 'draws' in tt else None)
    if 'draws' in tt: rr(tt, None)
    def sr(b):
        out = []
        if 'draws' in b:
            for d in b.get('draws', []):
                if d.get('yc') and d['yc'] > 0: out.append(round(d['yc']))
            for k in b.get('risks', []):
                if k.get('yc') and k['yc'] > 0: out.append(round(k['yc']))
        return sorted(set(out))
    sr_levels = sr(mm); sr10 = sr(tt)
    def proj(b, srl, **kw):
        if 'draws' not in b or not b.get('chart'): return
        risk = b['risks'][0]['yc'] if b.get('risks') else None
        try:
            b['projection'] = bp(b['chart'], b['draws'], risk, market=mk, all_risks=b.get('all_risks'), **kw)
            if b['projection']: b['projection']['sr_levels'] = srl
        except Exception:
            b['projection'] = None
    proj(dd, sr_levels, period='quarter')
    proj(tt, sr10, fut=39, period='week')
    proj(mm, sr10, fut=52, period='month')
    return {'W': dd, 'D': mm, '60': tt}


# ───────────── chart-core.js 의 판정(buildSeq · waveShows · judgeDir) 을 그대로 옮긴 것 ─────────────
def _seq(pj, draws, up):
    cur = pj.get('cur') or 0
    start = pj.get('recent_pivot_price') or pj.get('anchor_price') or cur
    ceil_ = pj.get('up_target') or cur * 1.1; floor_ = pj.get('dn_target') or cur * 0.8
    lv = [v for v in (pj.get('sr_levels') or []) if v > 0] + [x['yc'] for x in (draws or []) if x.get('yc', 0) > 0]
    lv.sort(); clean = []
    for v in lv:
        if not clean or abs(v - clean[-1]) > cur * 0.015: clean.append(v)
    seq = [start]
    if up:
        ups = [v for v in clean if v > start * 1.005 and v <= ceil_ * 1.001]
        if not ups: ups = [ceil_]
        if ups[-1] < ceil_ * 0.97: ups.append(ceil_)
        prev = start
        for i, v in enumerate(ups):
            seq.append(v)
            if i < len(ups) - 1: seq.append(prev + (v - prev) * 0.45)
            prev = v
    else:
        dns = [v for v in clean if v < start * 0.995 and v >= floor_ * 0.999][::-1]
        if not dns: dns = [floor_]
        if dns[-1] > floor_ * 1.03: dns.append(floor_)
        prev = start
        for i, v in enumerate(dns):
            seq.append(v)
            if i < len(dns) - 1: seq.append(prev + (v - prev) * 0.45)
            prev = v
    return seq, start


def _wave(pj, draws, up):
    seq, start = _seq(pj, draws, up)
    if len(seq) < 2: return False
    front = seq[:min(max(3, math.ceil(len(seq) * 0.6)), len(seq))]
    if len(front) < 2: return False
    if up:
        reach = max(front)
        if reach <= start * 1.015: return False
    else:
        reach = min(front)
        if reach >= start * 0.985: return False
    turns = sum(1 for i in range(2, len(front)) if (front[i - 1] - front[i - 2]) * (front[i] - front[i - 1]) < 0)
    return turns >= 1 or (len(front) >= 4 and abs(reach - start) / (start or 1) >= 0.04)


def judge(pj, draws):
    if not pj or (pj.get('cur') or 0) <= 0: return 'flat'
    u = _wave(pj, draws, True); d = _wave(pj, draws, False)
    return 'up' if (u and not d) else ('dn' if (d and not u) else 'flat')


# ───────────── 대상 ─────────────
def yahoo_day(ticker, day):
    """지난 날짜의 일봉 (거래량, 종가). 없으면 None, 받지 못하면 'ERR'  (green.py 의 yahoo_vol 과 같은 주소)"""
    url = f"{T.YBASE}/{ticker}?range=1mo&interval=1d&includePrePost=false"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=T.YHEAD), timeout=12) as r:
                j = json.loads(r.read().decode("utf-8"))
            res = (j.get("chart", {}).get("result") or [None])[0]
            if not res: return None
            ts = res.get("timestamp", []) or []; q = res["indicators"]["quote"][0]
            v = q.get("volume", []); c = q.get("close", [])
            for i, t in enumerate(ts):
                if _dt.datetime.fromtimestamp(t, _KST).strftime("%Y%m%d") == day and i < len(v) and v[i] is not None:
                    return float(v[i]), (float(c[i]) if i < len(c) and c[i] is not None else None)
            return None
        except urllib.error.HTTPError as e:
            if e.code == 404: return None                # 야후에 없는 종목
            time.sleep(1.5 * (attempt + 1))
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return "ERR"


def targets(day):
    """그날 거래량 상위(코스피 100 + 코스닥 100)와 거래대금 상위(코스피 100 + 코스닥 100)를 합친 종목.
    종목마다 volRank · valRank(시장 안 순위), volTop · valTop(상위 100 안인가).
    돌려주는 값: (대상, 날짜, 당일 계산인가, {종목코드: 종목} — 대상이 아닌 종목까지 그날 값과 순위가 든 전체 목록)"""
    lists = {mk: T.naver_now(mk) for mk in ("코스피", "코스닥")}
    ldate = collections.Counter(x['ldate'] for mk in lists for x in lists[mk] if x['ldate']).most_common(1)[0][0]
    live = day is None or day == ldate
    if day is None: day = ldate
    uni = [x for mk in lists for x in lists[mk] if G.keep(x)]
    if live:
        for x in uni:
            x['vol'] = x['lvol'] if x['ldate'] == day else None
            x['val'] = x['lval'] if x['ldate'] == day else None
    else:
        tick = lambda x: x['code'] + T.suffix(x['market'])
        with ThreadPoolExecutor(max_workers=12) as ex:
            got = list(ex.map(lambda x: yahoo_day(tick(x), day), uni))
        for _ in range(2):
            bad = [i for i, v in enumerate(got) if v == "ERR"]
            if not bad: break
            time.sleep(5)
            for i in bad: got[i] = yahoo_day(tick(uni[i]), day)
        nbad = sum(1 for v in got if v == "ERR")
        if nbad > len(uni) * 0.02: raise SystemExit(f"거래량을 받지 못한 종목 {nbad}개 — 저장하지 않고 끝냄")
        for x, v in zip(uni, got):
            ok = isinstance(v, tuple)
            x['vol'] = v[0] if ok else None
            x['val'] = v[0] * v[1] if (ok and v[1]) else None
    items = []
    for mk in ("코스피", "코스닥"):
        sub = [x for x in uni if x['market'] == mk]
        for key, rk, tp in (('vol', 'volRank', 'volTop'), ('val', 'valRank', 'valTop')):
            s = sorted([x for x in sub if x[key]], key=lambda x: -x[key])
            if len(s) < TOPN: raise SystemExit(f"{mk} {'거래량' if key == 'vol' else '거래대금'} 있는 종목 {len(s)}개 — 저장하지 않고 끝냄")
            for x in sub: x[rk] = None; x[tp] = False
            for i, x in enumerate(s, 1): x[rk] = i; x[tp] = i <= TOPN
        items += [x for x in sub if x['volTop'] or x['valTop']]
    return items, day, live, {x['code']: x for x in uni}


# ───────────── 두 선 ─────────────
def line_of(blk):
    """블록의 진한 녹색 점선: (시작 봉, 시작 가격, 봉당 기울기). chart-core.js 696~704 · 839"""
    pj = blk['projection']; ch = blk['chart']; n = len(ch)
    a = pj['anchor_idx'] if pj.get('anchor_idx') is not None else n - 1
    r = pj.get('recent_pivot')
    mi = r if (r is not None and r < n) else a
    m2 = ch[mi].get('m2')
    mp = m2 if m2 is not None else (pj['anchor_price'] if (pj.get('anchor_price') is not None and mi == a) else ch[mi]['c'])
    total = n + (pj.get('fut') or 63)
    return mi, float(mp), (float(pj['up_target']) - float(mp)) / max(1, (total - 1) - mi)


def risk_kind(blk):
    """그 봉의 위험선(dn_target)과, 그것이 교차점에서 나온 진짜 선인가. 계산이 없으면 None
    (api/analyze.py build_projection: 위험선 값이 있고 현재가보다 낮으면 그 값, 아니면 변동성으로 구한 값. 끝에 현재가의 40% 를 바닥으로 둔다)"""
    pj = blk.get('projection') if isinstance(blk, dict) else None
    if not pj or not pj.get('dn_target') or not blk.get('chart'): return None
    dn = float(pj['dn_target']); cur = float(blk['chart'][-1]['c'])
    rk = blk['risks'][0].get('yc') if blk.get('risks') else None
    return dn, bool(rk and 0 < rk < cur and abs(dn - round(float(rk), 2)) < 0.01)


def judge3(blks):
    """세 봉의 판정: {'60': · 'D': · 'W':} 각각 'up' · 'dn' · 'flat', 계산이 없으면 None"""
    out = {}
    for tf, _, _ in TFS:
        b = blks.get(tf) if isinstance(blks, dict) else None
        pj = b.get('projection') if isinstance(b, dict) else None
        try: out[tf] = judge(pj, b.get('draws')) if pj else None
        except Exception: out[tf] = None
    return out


LOWER = {'W': 'D', 'D': '60', '60': None}      # 위험선을 끌어오는 한 칸 아래 봉


def next_risk(blks, tf, risk, real):
    """위험선 바로 아래의 다음 위험선(교차점). 위험선이 진짜 선이 아니거나 그 아래에 교차점이 없으면 None.
    후보: 그 봉의 하방 교차점 전부(all_risks). 위험선을 한 칸 아래 봉에서 끌어온 줄(risk_src '60분')은 그 아래 봉의 교차점들."""
    if not real or risk is None: return None
    b = blks.get(tf) if isinstance(blks.get(tf), dict) else {}
    src = blks.get(LOWER[tf]) if (b.get('risk_src') == '60분' and LOWER.get(tf)) else b
    ys = [float(r['yc']) for r in ((src or {}).get('all_risks') or []) if r.get('yc') and float(r['yc']) < float(risk) - 0.01]
    return round(max(ys), 2) if ys else None


def meet_one(raw, blk, bpd):
    """한 종목 · 한 봉 종류. 돌려주는 값: (지나간 단계들, 끝까지 통과했으면 줄 · 아니면 None)"""
    done = []
    pj = blk.get('projection') if isinstance(blk, dict) else None
    if not pj or pj.get('up_target') is None or not blk.get('chart'): return done, None
    done.append('calc')
    ch = blk['chart']; n = len(ch); cur = float(ch[-1]['c'])
    a = pj.get('anchor_idx'); r = pj.get('recent_pivot')
    if a is None or r is None or r >= n or a == r or cur <= 0: return done, None        # 흐린 선 없음 (chart-core.js 700)
    done.append('past')
    up = float(pj['up_target'])
    mi, mp, sc = line_of(blk)
    pp = float(pj['anchor_price']) if pj.get('anchor_price') is not None else float(ch[a]['c'])
    if not (up > mp and up > pp): return done, None
    done.append('above')
    if not (up / cur - 1 >= PCT): return done, None
    done.append('pct30')
    if max(float(ch[i]['h']) for i in range(mi, n)) >= up: return done, None
    done.append('noTouch')
    if judge(pj, blk.get('draws')) != 'up': return done, None
    done.append('final')
    off = len(raw) - n
    def at(i):
        b = raw[off + i]
        return b['d'] + ((" " + b['t'][:2] + ":" + b['t'][2:4]) if 't' in b else '')
    total = n + (pj.get('fut') or 63)
    sp = (up - pp) / max(1, (total - 1) - a)                                          # 흐린 선의 봉당 기울기
    dn = float(pj['dn_target']) if pj.get('dn_target') else None
    rk = risk_kind(blk)
    return done, {'close': cur, 'target': round(up, 2), 'remainPct': round((up / cur - 1) * 100, 2),
                  'slopeCur': round(sc / mp * 100 * bpd, 4) if mp > 0 else None, 'slopePast': round(sp / pp * 100 * bpd, 4) if pp > 0 else None,
                  'risk': None if dn is None else round(dn, 2), 'riskPct': None if not dn else round((cur / dn - 1) * 100, 2),
                  'riskReal': rk[1] if rk else None,
                  'mainAt': at(mi), 'mainPrice': round(mp, 2), 'pastAt': at(a), 'pastPrice': round(pp, 2)}


# ───────────── 2일선 신호 (일봉) — 관리자 메뉴 "2일선 하향 조건 (일봉)" · "상향 모양 (일봉)"을 지우면서(2026-12-22) 그 수집 스크립트(m2down.py)에서 옮겨 온 것. 정의는 그대로 ─────────────
def signal_days(bars, day, n):
    """하향 신호: m2[i] = (c[i] + c[i-1]) / 2 일 때, h[i] >= h[i-1] 이고 m2[i] < m2[i-1] 인 봉.
    일봉 → (그날 종가, 그날을 포함한 최근 n 거래일 안의 신호 봉 날짜들). 그날 봉이 없으면 None"""
    b = [x for x in (bars or []) if x['d'] <= day]
    if len(b) < 3 or b[-1]['d'] != day: return None
    m2 = [None] + [(b[i]['c'] + b[i - 1]['c']) / 2 for i in range(1, len(b))]
    hits = [b[i]['d'] for i in range(max(2, len(b) - n), len(b)) if b[i]['h'] >= b[i - 1]['h'] and m2[i] < m2[i - 1]]
    return float(b[-1]['c']), hits


def shape_days(bars, day, n):
    """상향 모양: m2[s] > m2[s-1] 이고 l[s] < l[s-1] 이고, 앞 봉이 그 앞 봉의 고가와 저가 안에 들어 있다
    (h[s-1] <= h[s-2] 이고 l[s-1] >= l[s-2]. 고가와 저가가 둘 다 같은 경우는 제외).
    일봉 → 그날을 포함한 최근 n 거래일 안의 모양 봉 날짜들"""
    b = [x for x in (bars or []) if x['d'] <= day]
    if len(b) < 3 or b[-1]['d'] != day: return []
    m2 = [None] + [(b[i]['c'] + b[i - 1]['c']) / 2 for i in range(1, len(b))]
    def inside(p, q):                      # 앞 봉 p 가 그 앞 봉 q 의 고가와 저가 안에 들어 있다 (고가·저가가 둘 다 같은 경우는 제외)
        return p['h'] <= q['h'] and p['l'] >= q['l'] and not (p['h'] == q['h'] and p['l'] == q['l'])
    return [b[i]['d'] for i in range(max(2, len(b) - n), len(b))
            if m2[i] > m2[i - 1] and b[i]['l'] < b[i - 1]['l'] and inside(b[i - 1], b[i - 2])]


def naver_day(code, day):
    """네이버 일봉. day 까지의 봉만(90일치). 못 받으면 None"""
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


def sig_counts(d1, day):
    """네이버 일봉 → (하향 신호 횟수, 상향 모양 횟수). 지난 SIGDAYS 거래일 안에서, 신호 봉의 2일선 값이 그 날짜 종가의 위아래 SIGPCT 안인 것만.
    신호 봉은 signal_days · shape_days 가 고른다. 그날 봉이 없으면 (None, None)"""
    sg = signal_days(d1, day, SIGDAYS) if d1 else None
    if not sg: return None, None
    ref = sg[0]
    b = [x for x in d1 if x['d'] <= day]
    m2 = {b[i]['d']: (b[i]['c'] + b[i - 1]['c']) / 2 for i in range(1, len(b))}
    near = lambda ds: sum(1 for d in ds if ref > 0 and abs(m2[d] / ref - 1) <= SIGPCT)
    return near(sg[1]), near(shape_days(d1, day, SIGDAYS))


def bars_per_day(h1):
    """60분봉의 실제 하루 봉 수: 최근 20거래일의 하루 봉 수 가운데값"""
    cnt = {}
    for b in h1: cnt[b['d']] = cnt.get(b['d'], 0) + 1
    v = [cnt[d] for d in sorted(cnt)[-20:]]
    return float(statistics.median(v)) if v else 1.0


# ───────────── 테마 · 업종 ─────────────
NIND = "https://m.stock.naver.com/api/stocks/industry"
THEME_TOP = 15        # 건수를 찍을 때 쓰는 기준 (화면 "테마 상위 N개"의 처음 값)


def sectors():
    """네이버 업종: {종목코드: 업종 이름}. 못 받으면 {}"""
    j = T._get_json(f"{NIND}?page=1&pageSize=100")
    groups = [g for g in ((j or {}).get("groups") or []) if g.get("no") is not None and g.get("name")]
    def one(g):
        out = []; page = 1
        while page < 20:
            d = T._get_json(f"{NIND}/{g['no']}?page={page}&pageSize=100")
            if d is None: return []
            st = d.get("stocks") or []; out += [x.get("itemCode") for x in st]
            if not st or len(out) >= int(d.get("totalCount") or 0): break
            page += 1
        return out
    with ThreadPoolExecutor(max_workers=6) as ex:
        got = list(ex.map(one, groups))
    out = {}
    for g, codes in zip(groups, got):
        for c in codes:
            if c: out.setdefault(c, str(g['name']).strip())
    return out


def latest_theme(st):
    """가장 최근 주간 테마 문서. 없으면 None"""
    dates = st.all('theme_meta').get('dates', {}).get('list', [])
    if not dates: return None
    if hasattr(st, 'db'):
        s = st.db.collection('theme_weeks').document(dates[-1]).get()
        return s.to_dict() if s.exists else None
    return st.all('theme_weeks').get(dates[-1])


def attach(doc, st):
    """통과한 줄마다 테마(순위 순)와 업종을 붙인다. 돌려주는 값: 건수 {테마 붙은 줄(상위 THEME_TOP 기준), 업종으로 붙은 줄, 둘 다 없는 줄, …}"""
    try: th = latest_theme(st)
    except Exception: th = None
    try: sec = sectors()
    except Exception: sec = {}
    by = {}; lst = []
    for t in ((th or {}).get('themes') or []):
        lst.append({'name': t.get('name'), 'rank': t.get('rank'), 'n30': t.get('n30'), 'n7': t.get('n7'), 'cap': bool(t.get('cap')),
                    'new': bool(t.get('new'))})            # new = 그 테마 갱신본의 앞 갱신본에 없던 테마 (화면의 "새" 표시)
        for s in t.get('stocks') or []:                    # a = 그 테마 블로그 글(제목·요약)에 이 종목이 나온 글 수 (화면에서 0보다 크면 굵게)
            by.setdefault(s.get('code'), []).append({'r': t.get('rank'), 'n': t.get('name'), 'a': s.get('n') or 0})
    rows = doc.get('rows') or []
    for r in rows:
        r['themes'] = sorted(by.get(r.get('code'), []), key=lambda x: x['r'] or 0)
        r['sector'] = sec.get(r.get('code'))
    doc['theme'] = {'date': th.get('date'), 'updatedAt': th.get('updatedAt'), 'src': th.get('src'), 'list': lst} if th else None
    doc['sectorSrc'] = '네이버 업종' if sec else None
    top = lambda r: any((x['r'] or 999) <= THEME_TOP for x in r['themes'])
    c = {'rows': len(rows), 'themeTop': sum(1 for r in rows if top(r)), 'themeAny': sum(1 for r in rows if r['themes']),
         'sector': sum(1 for r in rows if not top(r) and r['sector']), 'none': sum(1 for r in rows if not top(r) and not r['sector']),
         'themeDate': th.get('date') if th else None, 'sectorStocks': len(sec)}
    doc.setdefault('counts', {})['tag'] = c
    return c


def tag_line(c):
    return (f"테마 · 업종 붙이기: 주간 테마 {c['themeDate'] or '없음'} / 업종 {'네이버 업종 ' + str(c['sectorStocks']) + '종목' if c['sectorStocks'] else '받지 못함'} / "
            f"줄 {c['rows']} 가운데 테마 상위 {THEME_TOP}개에 든 줄 {c['themeTop']} (순위와 상관없이 테마가 있는 줄 {c['themeAny']}) · 업종으로 붙은 줄 {c['sector']} · 둘 다 없는 줄 {c['none']}")


# ───────────── 신규 · 중복 ─────────────
def get_day(st, d):
    """쌓인 그 날짜 문서. 없으면 None"""
    if hasattr(st, 'db'):
        s = st.db.collection('meet_days').document(d).get()
        return s.to_dict() if s.exists else None
    return st.all('meet_days').get(d)


def streak(doc, prev, pdate):
    """줄마다 streak 를 넣는다: 그 종목이 오늘을 포함해 어느 봉으로든 연속으로 목록에 든 거래일 수 (1 = 신규, 2 이상 = 중복).
    비교 단위는 종목이다 — 한 종목의 여러 줄(봉)은 모두 같은 값. tfNew = 중복 종목인데 그 봉으로는 앞 날짜 목록에 없던 줄("봉 추가").
    prev = 바로 앞에 쌓인 날짜의 문서(없으면 모두 신규), pdate = 그 날짜.
    돌려주는 값: 건수 {new, dup, tfNew(줄 수), newStocks, dupStocks(종목 수), dist: {'2': 줄 수, …}}"""
    p = {}; ptf = set()
    for r in ((prev or {}).get('rows') or []):
        p[r.get('code')] = max(p.get(r.get('code'), 1), r.get('streak') or 1)
        ptf.add((r.get('code'), r.get('tf')))
    rows = doc.get('rows') or []
    for r in rows:
        k = r.get('code')
        r['streak'] = p[k] + 1 if k in p else 1
        r['tfNew'] = k in p and (k, r.get('tf')) not in ptf
    dist = collections.Counter(r['streak'] for r in rows if r['streak'] >= 2)
    c = {'new': sum(1 for r in rows if r['streak'] == 1), 'dup': sum(dist.values()), 'tfNew': sum(1 for r in rows if r['tfNew']),
         'newStocks': len({r.get('code') for r in rows if r['streak'] == 1}), 'dupStocks': len({r.get('code') for r in rows if r['streak'] >= 2}),
         'dist': {str(k): dist[k] for k in sorted(dist)}}
    doc['prevDate'] = pdate if prev else None
    doc.setdefault('counts', {})['streak'] = c
    return c


def streak_line(c):
    return f"신규 {c['new']}줄({c['newStocks']}종목) · 중복 {c['dup']}줄({c['dupStocks']}종목) · 봉 추가 {c['tfNew']}줄" + ''.join(f" · {k}일째 {v}줄" for k, v in c['dist'].items())


# ───────────── 고정 위험선 ─────────────
def fixed(doc, prev, pdate):
    """줄(종목 + 봉)마다 고정 위험선을 넣는다: 그 줄이 목록에 이어서 걸려 있는 동안의 첫날 위험선(진짜 선만). fixDate = 잡은 날짜.
    앞 날짜 목록(prev)에 그 줄이 있고 이미 잡혀 있으면 그대로 이어 가고, 아니면 그날 위험선이 진짜 선일 때 그 값으로 잡는다(아니면 비워 둔다).
    fixPct = 그날 종가가 고정 위험선보다 몇 % 위인지(아래면 음수).
    돌려주는 값: 건수 {rows, fixed(잡힌 줄), new(그날 잡은 줄), below(종가가 고정 위험선 아래), noLine(진짜 선이 없는 줄), unknown(구분을 못 한 줄), allUp(세 봉 판정이 모두 상방)}"""
    p = {(r.get('code'), r.get('tf')): r for r in ((prev or {}).get('rows') or [])}
    rows = doc.get('rows') or []; day = doc.get('date')
    for r in rows:
        q = p.get((r.get('code'), r.get('tf')))
        if q and q.get('fixRisk') is not None:
            r['fixRisk'] = q['fixRisk']; r['fixDate'] = q.get('fixDate')
        elif r.get('riskReal') is True and r.get('risk') is not None:
            r['fixRisk'] = r['risk']; r['fixDate'] = day
        else:
            r['fixRisk'] = None; r['fixDate'] = None
        fr = r['fixRisk']; cl = r.get('close')
        r['fixPct'] = round((cl / fr - 1) * 100, 2) if (fr and cl) else None
    up3 = lambda r: isinstance(r.get('judge'), dict) and all(r['judge'].get(tf) == 'up' for tf, _, _ in TFS)
    c = {'rows': len(rows), 'fixed': sum(1 for r in rows if r['fixRisk'] is not None), 'new': sum(1 for r in rows if r['fixRisk'] is not None and r['fixDate'] == day),
         'below': sum(1 for r in rows if r['fixRisk'] is not None and r.get('close') is not None and r['close'] < r['fixRisk']),
         'noLine': sum(1 for r in rows if r.get('riskReal') is False), 'unknown': sum(1 for r in rows if r.get('riskReal') is None),
         'allUp': sum(1 for r in rows if up3(r)), 'prevDate': pdate if prev else None}
    doc.setdefault('counts', {})['fix'] = c
    return c


def fixed_line(c):
    return (f"고정 위험선: 줄 {c['rows']} 가운데 잡힌 줄 {c['fixed']} (그날 잡은 줄 {c['new']}) · 종가가 고정 위험선 아래 {c['below']} · 진짜 선이 없는 줄 {c['noLine']}"
            f" · 구분 못 한 줄 {c['unknown']} · 세 봉 판정이 모두 상방 {c['allUp']}")


def fix_fill(st):
    """이미 쌓인 모든 날짜의 줄에 진짜 선 구분 · 세 봉 판정 · 고정 위험선을 채운다. 목록에 걸린 종목의 봉을 한 번씩 받아, 날짜마다 그 날짜까지의 봉으로 계산한다.
    다시 계산한 위험선이 저장된 값과 다르면 그 줄의 구분은 비워 둔다(저장된 값은 바꾸지 않는다). 다른 값은 그대로."""
    dates = sorted(st.all('meet_meta').get('dates', {}).get('list', []))
    docs = {d: get_day(st, d) for d in dates}
    mkt = {}
    for doc in docs.values():
        for r in ((doc or {}).get('rows') or []): mkt[r.get('code')] = r.get('market')
    S = T.load_site()
    try: fetch, week_of = load_ls()
    except RuntimeError as e: raise SystemExit(f"{e} — 저장하지 않고 끝냄")
    t0 = time.time(); cache = {}
    for c in sorted(mkt): cache[c] = fetch(c)                # LS 호출 한도 때문에 하나씩 차례로
    nofetch = sum(1 for v in cache.values() if v is None)
    print(f"봉 받기: {len(mkt)}종목 · 못 받음 {nofetch} · {int(time.time() - t0)}초", flush=True)
    if nofetch > len(mkt) * 0.1: raise SystemExit("봉을 받지 못한 종목이 많음 — 저장하지 않고 끝냄")
    prev = None; pd = None
    for d in dates:
        doc = docs[d]
        if not doc: prev = None; pd = None; continue
        by = {}
        for r in (doc.get('rows') or []): by.setdefault(r.get('code'), []).append(r)
        nocalc = 0; diff = 0
        for code, rs in by.items():
            b3 = cache.get(code); blks = None
            if b3:
                wk, dy, h1 = upto(b3[0], b3[1], b3[2], d, week_of)
                if dy and dy[-1]['d'] == d:
                    try: blks = site(S, wk, dy, h1, mkt[code])
                    except Exception: blks = None
            if blks is None: nocalc += len(rs)
            j3 = judge3(blks) if blks else None
            for r in rs:
                r['judge'] = j3; real = None
                k = risk_kind(blks[r.get('tf')]) if blks else None
                if k and r.get('risk') is not None:
                    if abs(k[0] - float(r['risk'])) < 0.011: real = k[1]
                    else: diff += 1
                r['riskReal'] = real
        fc = fixed(doc, prev, pd)
        doc['counts']['fixFill'] = {'noCalc': nocalc, 'diff': diff}
        st.put('meet_days', d, doc)
        print(f"{d} 채우기: 계산 못 한 줄 {nocalc} · 다시 계산한 위험선이 저장값과 다른 줄 {diff} / " + fixed_line(fc), flush=True)
        prev = doc; pd = d
    st.close()


# ───────────── 일봉 "W자 저점 높아짐" (이 메뉴만. 통과 조건이 아니라 줄에 붙이는 값) ─────────────
# 최근 W_DAYS 거래일 안에서 2일선 m2[i] = (c[i] + c[i-1]) / 2 이 W자(골 – 봉우리 – 골)를 그리고, 두 번째 골이 첫 번째 골보다 높으면 wUp = True.
#   꺾임 = m2 가 지나온 끝값에서 그 끝값의 W_PCT % 이상 되돌아선 자리(그보다 작은 출렁임은 꺾임으로 보지 않는다). 골과 봉우리는 번갈아 나온다.
#   골은 다시 올라선 것이 확인된 것만 센다(m2 가 골 값보다 W_PCT % 이상 올라온 날에 확인. 아직 내려가는 중이면 골이 아니다). 그 목록 날짜까지의 일봉으로만 본다.
#   가장 최근의 두 골과 그 사이 봉우리가 모두 최근 W_DAYS 거래일(그 목록 날짜 포함) 안에 있어야 W자다. 위험선이 깨졌는지와는 상관없다.
#   꺾임은 W_DAYS 보다 앞(W_BACK 거래일 전)에서부터 따라가며 잡는다(창의 첫머리에서 방향을 잘못 잡지 않게).
W_PCT = 7.0; W_DAYS = 40; W_BACK = 100
# 매수일 카운트(wb — wUp 인 종목만): 기준 고점 = W 의 두 번째 골 뒤에 처음 생긴 2일선 봉우리.
#   그 봉우리가 W_PCT % 되돌림으로 확인됐으면 ok = True, 아직이면 두 번째 골 뒤 가장 높은 2일선 자리를 봉우리로 보고 ok = False(더 높은 값이 나오면 그 자리로 옮겨 다시 센다).
#   꺾인 봉 = 봉우리 뒤 2일선이 처음 내려간 봉. 그다음 봉을 1일째로 세어 그 목록 날짜가 n 일째(꺾인 봉 당일은 0, 아직 꺾이지 않았으면 None).
#   W_BUY 일째가 사는 날이다. ok 인 것만 st 를 붙인다: n = W_BUY - 1 → 'pre'(내일 매수, buy = True), W_BUY → 'day'(오늘 매수일), W_BUY + 1 → 'p1', W_BUY + 2 → 'p2'. 그 밖은 None.
#   n 이 W_BUY 이상이면 bc = 사는 날(W_BUY 일째) 종가, bpct = 그 종가에서 그 목록 날짜 종가까지 %. 그 목록 날짜까지의 일봉으로만 본다.
W_BUY = 4
# 주봉 W자(wwUp · ww · wwb): 위와 같은 방법을 주봉에 그대로 쓴다. 2주선 = (이번 주 종가 + 지난주 종가) / 2, 되돌림 W_PCT %, 창 W_DAYS 봉(주), W_BUY 주째가 사는 주.
#   주봉은 회원용 웹의 주봉 탭과 같은 봉(upto — 이번 주 봉은 그 목록 날짜까지의 일봉으로 만든 것). 날짜는 그 주 봉의 날짜.
#   wwb.st: 'pre' 다음 주 매수 · 'day' 이번 주 매수 · 'p1' 매수 주 +1 · 'p2' 매수 주 +2 (봉우리가 확인된 것만).
#   겹침(x) = 일봉 wb.st 가 있고(내일 매수 · 오늘 매수일 · +1 · +2) 주봉 wwb.st 가 'pre' 또는 'day' 인 종목.


def w_zig(m2, s, e, pct=None):
    """m2[s..e] 의 꺾임들 [(자리, 'P' 봉우리 | 'T' 골)]. 끝값에서 그 끝값의 W_PCT % 이상 되돌아서야 꺾임이다. (pct 를 주면 그 크기로 — 5일선 W 가 쓴다)"""
    k = (W_PCT if pct is None else pct) / 100.0; piv = []; hi = lo = m2[s]; hi_i = lo_i = s; dirn = 0
    for i in range(s + 1, e + 1):
        v = m2[i]
        if dirn >= 0 and v > hi: hi = v; hi_i = i
        if dirn <= 0 and v < lo: lo = v; lo_i = i
        if dirn >= 0 and hi - v >= hi * k:
            piv.append((hi_i, 'P')); dirn = -1; lo = v; lo_i = i
        elif dirn <= 0 and v - lo >= lo * k:
            piv.append((lo_i, 'T')); dirn = 1; hi = v; hi_i = i
    return piv


def w_stock(dy, day):
    """한 종목의 일봉 → 그 목록 날짜의 판정 {'wUp': 참/거짓, 'w': W자가 있으면 그 두 골과 사이 봉우리(없으면 None)}. 그날 봉이 없거나 봉이 모자라면 None"""
    bars = [b for b in sorted(dy or [], key=lambda b: b['d']) if b['d'] <= day]; n = len(bars) - 1
    if n < W_DAYS + 5 or bars[-1]['d'] != day: return None
    return w_bars(bars)


def ww_stock(wk, dy, day, week_of):
    """한 종목의 주봉 → 그 목록 날짜의 주봉 판정(w_stock 과 같은 모양). 그 주 봉이 없거나 봉이 모자라면 None"""
    bars = sorted(upto(wk, dy, None, day, week_of)[0], key=lambda b: b['d']); n = len(bars) - 1
    if n < W_DAYS + 5 or week_of(bars[-1]['d']) != week_of(day): return None
    return w_bars(bars)


def w_bars(bars):
    """봉 목록(마지막 봉이 판정하는 봉) → {'wUp', 'w', 'wb'}"""
    n = len(bars) - 1
    c = [b['c'] for b in bars]; m2 = [c[0]] + [(c[i] + c[i - 1]) / 2 for i in range(1, len(c))]
    s = max(1, n - W_BACK)
    piv = [p for p in w_zig(m2, s, n) if p[0] != s]
    tr = [k for k, p in enumerate(piv) if p[1] == 'T']
    if len(tr) < 2: return {'wUp': False, 'w': None}
    a, b = piv[tr[-2]], piv[tr[-1]]
    if a[0] < n - W_DAYS + 1: return {'wUp': False, 'w': None}          # 첫 골이 최근 W_DAYS 거래일 밖
    pk = piv[tr[-2] + 1]                                                 # 두 골 사이의 봉우리(골과 봉우리는 번갈아 나오므로 하나)
    pct = round((m2[b[0]] / m2[a[0]] - 1) * 100, 2)
    w = {'t1d': bars[a[0]]['d'], 't1': round(m2[a[0]], 2), 'pd': bars[pk[0]]['d'], 'p': round(m2[pk[0]], 2),
         't2d': bars[b[0]]['d'], 't2': round(m2[b[0]], 2), 'pct': pct}
    up = m2[b[0]] > m2[a[0]]
    return {'wUp': up, 'w': w, 'wb': w_count(bars, m2, piv, b[0], n) if up else None}


def w_count(bars, m2, piv, z, n):
    """두 번째 골(z) 뒤 첫 봉우리와 꺾임 카운트 {pd 봉우리 날짜, p 값, ok 확인 여부, kd 꺾인 봉 날짜, n 몇 일째, buy 내일 매수}"""
    k = next((p[0] for p in piv if p[1] == 'P' and p[0] > z), None); ok = k is not None
    if k is None:
        k = z
        for i in range(z + 1, n + 1):
            if m2[i] > m2[k]: k = i
        if k == z: return None
    kd = next((j for j in range(k + 1, n + 1) if m2[j] < m2[j - 1]), None)
    cnt = None if kd is None else n - kd
    stg = {W_BUY - 1: 'pre', W_BUY: 'day', W_BUY + 1: 'p1', W_BUY + 2: 'p2'}.get(cnt) if ok else None
    bc = bars[kd + W_BUY]['c'] if cnt is not None and cnt >= W_BUY else None
    return {'pd': bars[k]['d'], 'p': round(m2[k], 2), 'ok': ok, 'kd': bars[kd]['d'] if kd is not None else None, 'n': cnt, 'buy': stg == 'pre', 'st': stg,
            'm2': round(m2[n], 2), 'cf': round(m2[k] * (1 - W_PCT / 100.0), 2),   # 그 목록 날짜의 2일선 값 · 확인선(봉우리의 2일선 값에서 W_PCT % 아래 — 2일선이 여기까지 내려오면 봉우리가 확인된다)
            'bc': bc, 'bpct': round((bars[n]['c'] / bc - 1) * 100, 2) if bc else None}


def ww_put(doc, wks, dys, week_of):
    """줄마다 주봉 판정 wwUp · ww · wwb 와 겹침 x 를 넣는다(한 종목의 여러 줄은 같은 값). w_put 뒤에 부른다."""
    import statistics
    d = doc['date']; rows = doc.get('rows') or []; memo = {}
    for r in rows:
        code = r.get('code')
        if code not in memo:
            try: memo[code] = ww_stock(wks.get(code), dys.get(code), d, week_of)
            except Exception: memo[code] = None
        g = memo[code]
        r['wwUp'] = g['wUp'] if g else None
        r['ww'] = g['w'] if g else None
        r['wwb'] = g.get('wb') if g else None
        r['x'] = bool((r.get('wb') or {}).get('st') and (r.get('wwb') or {}).get('st') in ('pre', 'day'))
    st = {}
    for r in rows: st[r.get('code')] = r
    up = [r for r in st.values() if r['wwUp'] is True]; wb = [r['wwb'] for r in up if r.get('wwb')]
    gaps = []
    for r in up:
        try:
            ds = [b['d'] for b in sorted(upto(wks.get(r['code']), dys.get(r['code']), None, d, week_of)[0], key=lambda b: b['d'])]
            gaps.append(ds.index(r['ww']['t2d']) - ds.index(r['ww']['t1d']))
        except Exception: pass
    c = {'stocks': len(st), 'upStocks': len(up), 'upRows': sum(1 for r in rows if r['wwUp'] is True), 'noCalc': sum(1 for r in st.values() if r['wwUp'] is None),
         'gapMed': statistics.median(gaps) if gaps else None, 'gapMin': min(gaps) if gaps else None, 'gapMax': max(gaps) if gaps else None,
         'stg': {k: sum(1 for x in wb if x.get('st') == k) for k in ('pre', 'day', 'p1', 'p2')},
         'unconf': sum(1 for x in wb if x['n'] is not None and not x['ok']), 'none': sum(1 for x in wb if x['n'] is None),
         'both': sum(1 for r in st.values() if r['wwUp'] is True and r.get('wUp') is True), 'x': sum(1 for r in st.values() if r['x'])}
    doc.setdefault('counts', {})['ww'] = c
    return c


def ww_line(c):
    g = c['stg']
    return (f"주봉 W자(창 {W_DAYS}주 · 꺾임 {W_PCT:g}%): 종목 {c['stocks']} 가운데 {c['upStocks']} (줄 {c['upRows']}) / 계산 못 한 종목 {c['noCalc']} / 두 골 사이 주 수 가운데값 {c['gapMed']} (가장 짧음 {c['gapMin']} · 가장 긺 {c['gapMax']})"
            f" / 다음 주 매수 {g['pre']} · 이번 주 매수 {g['day']} · 매수 주 +1 {g['p1']} · 매수 주 +2 {g['p2']} · 미확인 {c['unconf']} · 아직 안 꺾임 {c['none']}"
            f" / 일봉 W 와 주봉 W 둘 다 {c['both']} / 일봉 · 주봉 매수 겹침 {c['x']}")


def w_put(doc, dys):
    """줄마다 wUp · w 를 넣는다(한 종목의 여러 줄은 같은 값). 계산하지 못한 종목의 줄은 wUp = None. 앞의 정의로 쌓았던 값(peakUp · wave)은 지운다."""
    d = doc['date']; rows = doc.get('rows') or []; memo = {}
    for r in rows:
        code = r.get('code')
        if code not in memo:
            try: memo[code] = w_stock(dys.get(code), d)
            except Exception: memo[code] = None
        g = memo[code]
        r['wUp'] = g['wUp'] if g else None
        r['w'] = g['w'] if g else None
        r['wb'] = g.get('wb') if g else None
        r.pop('peakUp', None); r.pop('wave', None)
    st = {}
    for r in rows: st[r.get('code')] = r
    c = {'pct': W_PCT, 'days': W_DAYS, 'rows': len(rows), 'stocks': len(st),
         'upRows': sum(1 for r in rows if r['wUp'] is True), 'upStocks': sum(1 for r in st.values() if r['wUp'] is True),
         'wStocks': sum(1 for r in st.values() if r.get('w')), 'noCalc': sum(1 for r in st.values() if r['wUp'] is None)}
    wb = [r['wb'] for r in st.values() if r.get('wb')]; ds = {}
    for x in wb:
        k = 'none' if x['n'] is None else ('unconf' if not x['ok'] else ('6+' if x['n'] >= 6 else str(x['n'])))
        ds[k] = ds.get(k, 0) + 1
    c['buyStocks'] = sum(1 for x in wb if x['buy']); c['buyRows'] = sum(1 for r in rows if (r.get('wb') or {}).get('buy')); c['cnt'] = ds
    c['stg'] = {k: sum(1 for x in wb if x.get('st') == k) for k in ('pre', 'day', 'p1', 'p2')}
    doc.setdefault('counts', {})['w'] = c
    doc['counts'].pop('wave', None)
    return c


def w_line(c):
    return (f"W자 저점 높아짐(일봉 · 최근 {c['days']}거래일 · 꺾임 {c['pct']:g}%): 줄 {c['rows']} 가운데 {c['upRows']} (종목 {c['stocks']} 가운데 {c['upStocks']})"
            f" / W자가 있는 종목 {c['wStocks']} / 계산 못 한 종목 {c['noCalc']}"
            f" / 내일 매수 {(c.get('stg') or {}).get('pre', 0)} · 오늘 매수일 {(c.get('stg') or {}).get('day', 0)} · 매수일 +1 {(c.get('stg') or {}).get('p1', 0)} · 매수일 +2 {(c.get('stg') or {}).get('p2', 0)} 종목 · 꺾임 카운트(확인된 것) " + " ".join(f"{k}일째 {(c.get('cnt') or {}).get(k, 0)}" for k in ('0', '1', '2', '3', '4', '5', '6+'))
            + f" · 미확인 {(c.get('cnt') or {}).get('unconf', 0)} · 아직 안 꺾임 {(c.get('cnt') or {}).get('none', 0)}")


# ───────────── 5일선 W (이 메뉴만. "W자 저점 높아짐"(2일선) · 매수일 카운트 · 통과 조건은 그대로) ─────────────
# 5일선 m5[i] = 종가 5일 평균. 저점 = 5일선이 내려가다 올라선 자리, 고점 = 올라가다 내려선 자리.
#   잔 흔들림은 거른다: 5일선이 끝값에서 W5_PCT % 이상 되돌아서야 꺾임이다(w_zig 와 같은 방법, 크기만 다르다). 저점은 다시 올라선 것이 확인된 것만 센다.
#   가장 최근 두 저점 가운데 뒤의 저점이 더 높고, 두 저점과 그 사이 고점이 최근 W_DAYS 거래일 안에 있으면 w5Up = True.
#   w5 = {t1d t1 첫 저점 · pd p 사이 고점 · t2d t2 두 번째 저점 · pct · bd 돌파한 날(두 번째 저점 뒤 5일선이 사이 고점보다 처음 높아진 날, 없으면 None)}
# 매수일 카운트(w5b — w5Up 이고 돌파까지 한 종목만): 봉우리 = 돌파한 날부터 그 목록 날짜까지 2일선이 가장 높은 자리(되돌림 확인을 기다리지 않는다.
#   2일선이 그 봉우리를 다시 넘으면 새 봉우리에서 다시 센다). 꺾인 봉 = 봉우리 뒤 2일선이 처음 내려간 봉, 그다음 봉이 1일째, W_BUY 일째가 사는 날.
#   두 번째 저점 뒤에 5일선이 그 저점 아래로 내려갔으면 세지 않는다(w5b = None).
#   w5b = {pd p 봉우리 · kd 꺾인 봉 · n 몇 일째 · st 'pre' | 'day' | 'p1' | 'p2' | None · buy · bc 사는 날 종가 · bpct}
W5_PCT = 2.0


def w5_stock(dy, day):
    """한 종목의 일봉 → 그 목록 날짜의 5일선 W 판정 {'w5Up', 'w5', 'w5b'}. 그날 봉이 없거나 봉이 모자라면 None"""
    bars = [b for b in sorted(dy or [], key=lambda b: b['d']) if b['d'] <= day]; n = len(bars) - 1
    if n < W_DAYS + 5 or bars[-1]['d'] != day: return None
    c = [b['c'] for b in bars]; m2 = [c[0]] + [(c[i] + c[i - 1]) / 2 for i in range(1, len(c))]
    m5 = [c[0]] * 4 + [sum(c[i - 4:i + 1]) / 5 for i in range(4, len(c))]
    s = max(4, n - W_BACK)
    piv = [p for p in w_zig(m5, s, n, W5_PCT) if p[0] != s]
    tr = [k for k, p in enumerate(piv) if p[1] == 'T']
    no = {'w5Up': False, 'w5': None, 'w5b': None}
    if len(tr) < 2: return no
    a, b = piv[tr[-2]][0], piv[tr[-1]][0]
    if a < n - W_DAYS + 1: return no                                     # 첫 저점이 최근 W_DAYS 거래일 밖
    pk = piv[tr[-2] + 1][0]
    brk = next((j for j in range(b + 1, n + 1) if m5[j] > m5[pk]), None)
    w = {'t1d': bars[a]['d'], 't1': round(m5[a], 2), 'pd': bars[pk]['d'], 'p': round(m5[pk], 2), 't2d': bars[b]['d'], 't2': round(m5[b], 2),
         'pct': round((m5[b] / m5[a] - 1) * 100, 2), 'bd': bars[brk]['d'] if brk is not None else None}
    up = m5[b] > m5[a]; wb = None
    if up and brk is not None and not any(m5[j] < m5[b] for j in range(b + 1, n + 1)):
        k = brk
        for i in range(brk + 1, n + 1):
            if m2[i] > m2[k]: k = i
        kd = next((j for j in range(k + 1, n + 1) if m2[j] < m2[j - 1]), None)
        cnt = None if kd is None else n - kd
        stg = {W_BUY - 1: 'pre', W_BUY: 'day', W_BUY + 1: 'p1', W_BUY + 2: 'p2'}.get(cnt)
        bc = bars[kd + W_BUY]['c'] if cnt is not None and cnt >= W_BUY else None
        wb = {'pd': bars[k]['d'], 'p': round(m2[k], 2), 'kd': bars[kd]['d'] if kd is not None else None, 'n': cnt, 'buy': stg == 'pre', 'st': stg,
              'bc': bc, 'bpct': round((bars[n]['c'] / bc - 1) * 100, 2) if bc else None}
    return {'w5Up': up, 'w5': w, 'w5b': wb}


def w5_put(doc, dys):
    """줄마다 w5Up · w5 · w5b 를 넣는다(한 종목의 여러 줄은 같은 값). 계산하지 못한 종목의 줄은 w5Up = None. w_put 뒤에 부른다."""
    d = doc['date']; rows = doc.get('rows') or []; memo = {}
    for r in rows:
        code = r.get('code')
        if code not in memo:
            try: memo[code] = w5_stock(dys.get(code), d)
            except Exception: memo[code] = None
        g = memo[code]
        r['w5Up'] = g['w5Up'] if g else None
        r['w5'] = g['w5'] if g else None
        r['w5b'] = g['w5b'] if g else None
    st = {}
    for r in rows: st[r.get('code')] = r
    up = [r for r in st.values() if r['w5Up'] is True]; wb = [r['w5b'] for r in up if r.get('w5b')]
    c = {'pct': W5_PCT, 'days': W_DAYS, 'rows': len(rows), 'stocks': len(st), 'upRows': sum(1 for r in rows if r['w5Up'] is True), 'upStocks': len(up),
         'noCalc': sum(1 for r in st.values() if r['w5Up'] is None), 'brk': sum(1 for r in up if (r.get('w5') or {}).get('bd')),
         'both': sum(1 for r in rows if r['w5Up'] is True and r.get('wUp') is True), 'only': sum(1 for r in rows if r['w5Up'] is True and r.get('wUp') is not True),
         'stg': {k: sum(1 for x in wb if x.get('st') == k) for k in ('pre', 'day', 'p1', 'p2')}}
    doc.setdefault('counts', {})['w5'] = c
    return c


def w5_line(c):
    g = c['stg']
    return (f"5일선 W(일봉 · 최근 {c['days']}거래일 · 꺾임 {c['pct']:g}%): 줄 {c['rows']} 가운데 {c['upRows']} (종목 {c['stocks']} 가운데 {c['upStocks']}) / 계산 못 한 종목 {c['noCalc']}"
            f" / 돌파한 종목 {c['brk']} / 2일선 W 와 겹치는 줄 {c['both']} · 5일선 W 로만 맞는 줄 {c['only']}"
            f" / 내일 매수 {g['pre']} · 오늘 매수일 {g['day']} · 매수일 +1 {g['p1']} · 매수일 +2 {g['p2']} 종목")


def w_fill(st):
    """이미 쌓인 모든 날짜의 줄에 wUp · w 를 채운다. 목록에 걸린 종목의 봉을 한 번씩 받아, 날짜마다 그 날짜까지의 일봉으로 본다. 다른 값은 그대로."""
    dates = sorted(st.all('meet_meta').get('dates', {}).get('list', []))
    docs = {d: get_day(st, d) for d in dates}
    codes = sorted({r.get('code') for doc in docs.values() for r in ((doc or {}).get('rows') or [])})
    try: fetch, week_of = load_ls()
    except RuntimeError as e: raise SystemExit(f"{e} — 저장하지 않고 끝냄")
    S = T.load_site()
    t0 = time.time(); dys = {}; wks = {}; b3s = {}; nofetch = 0
    for c in codes:                                          # LS 호출 한도 때문에 하나씩 차례로
        b3 = fetch(c)
        if b3 is None or not b3[1]: nofetch += 1
        else: dys[c] = b3[1]; wks[c] = b3[0]; b3s[c] = b3
    print(f"봉 받기: {len(codes)}종목 · 못 받음 {nofetch} · {int(time.time() - t0)}초", flush=True)
    if nofetch > len(codes) * 0.1: raise SystemExit("봉을 받지 못한 종목이 많음 — 저장하지 않고 끝냄")
    prev = None; pd = None
    for d in dates:
        doc = docs[d]
        if not doc: prev = None; pd = None; continue
        c = w_put(doc, dys)
        c5 = w5_put(doc, dys)
        cw = ww_put(doc, wks, dys, week_of)
        cd = drop_put(doc, prev, pd, lambda x: drop_why(S, b3s.get(x['code']), d, week_of, x))   # 탈락도 같이 채운다 (앞 날짜부터 차례로)
        st.put('meet_days', d, doc)
        print(f"{d} 채우기: " + w_line(c), flush=True)
        print(f"{d} 채우기: " + w5_line(c5), flush=True)
        print(f"{d} 채우기: " + ww_line(cw), flush=True)
        print(f"{d} 채우기: " + drop_line(cd), flush=True)
        prev = doc; pd = d
    st.close()


# ───────────── 탈락 (이 메뉴만. 통과 조건과 매수일 세는 방법은 그대로) ─────────────
# 앞 날짜 목록에서 일봉 매수일 단계가 붙어 있거나(꺾임 W_BUY-1 ~ W_BUY+2 일째, 봉우리 확인) 다음 거래일에 붙을 차례(W_BUY-2 일째, 확인)였던 종목이
# 그날 목록에 어느 봉으로도 없으면 문서의 drops 에 쌓는다. 한 종목에 하나.
#   code · name · market · date(빠진 날짜) · pdate(마지막으로 걸린 날짜) · tfs(걸려 있던 봉) · streak(며칠째였는지) · kd(꺾인 봉) · pkd · p(뒤 봉우리)
#   n = 이 문서의 날짜 기준 꺾임 몇 일째(빠진 뒤에도 하루에 하나씩 센다) · bd = 매수일(W_BUY 일째) 날짜(그 봉이 이미 있을 때만, 아니면 None — 화면이 거래일로 센다)
#   why = [{tf, t}] 걸려 있던 봉마다 떨어진 자리 한 마디 · close · chg = 빠진 날 종가와 전일 대비 % · themes · sector = 마지막으로 걸린 날의 값
# 앞 날짜 문서의 drops 는 n 을 하나 올려 이어 온다. n 이 W_BUY+2 를 넘거나(매수일에서 2거래일이 지남) 그 종목이 다시 목록에 걸리면 뺀다.
def drop_cands(prev):
    out = {}
    for r in ((prev or {}).get('rows') or []):
        wb = r.get('wb') or {}
        if r.get('wUp') is True and wb.get('ok') and wb.get('n') is not None and W_BUY - 2 <= wb['n'] <= W_BUY + 2:
            x = out.setdefault(r['code'], {'code': r['code'], 'name': r.get('name'), 'market': r.get('market'), 'tfs': [], 'streak': r.get('streak'),
                                           'n0': wb['n'], 'kd': wb.get('kd'), 'pkd': wb.get('pd'), 'p': wb.get('p'),
                                           'themes': json.loads(json.dumps(r.get('themes') or [])), 'sector': r.get('sector')})
            x['tfs'].append(r.get('tf'))
    return out


def why_tf(raw, blk):
    """한 봉이 통과 조건의 어디에서 떨어졌는지 한 마디"""
    done, v = meet_one(raw, blk, 1.0)
    if v: return '검사 대상 아님'                                      # 조건은 통과하는데 목록에 없음 = 그날 검사받지 못함
    if 'calc' not in done: return '계산 안 됨'
    if 'past' not in done: return '흐린 선 없음'
    if 'above' not in done: return '목표가가 시작 가격 아래'
    pj = blk['projection']
    if 'pct30' not in done: return f"남은 % 30 아래({(float(pj['up_target']) / float(blk['chart'][-1]['c']) - 1) * 100:.2f})"
    if 'noTouch' not in done: return '목표가 도달'
    return '판정 중립' if judge(pj, blk.get('draws')) == 'flat' else '판정 하방'


def drop_why(S, b3, day, week_of, x):
    """탈락 후보 한 종목(x = drop_cands 의 값)의 그날 값: {'why', 'close', 'chg', 'bd'}"""
    tfs = x['tfs']
    if b3 is None: return {'why': [{'tf': tf, 't': '봉을 받지 못함'} for tf in tfs]}
    wk, dy, h1 = upto(b3[0], b3[1], b3[2], day, week_of)
    if not dy or dy[-1]['d'] != day: return {'why': [{'tf': tf, 't': '그날 봉 없음'} for tf in tfs]}
    out = {'close': dy[-1]['c'], 'chg': round((dy[-1]['c'] / dy[-2]['c'] - 1) * 100, 2) if len(dy) > 1 and dy[-2]['c'] else None, 'bd': None}
    ds = [b['d'] for b in dy]
    if x.get('kd') in ds and ds.index(x['kd']) + W_BUY < len(ds): out['bd'] = ds[ds.index(x['kd']) + W_BUY]
    blks = site(S, wk, dy, h1, x.get('market')); raws = {'W': wk, 'D': dy, '60': h1}; why = []
    for tf in tfs:
        try: t = why_tf(raws[tf], blks[tf])
        except Exception: t = '계산 오류'
        why.append({'tf': tf, 't': t})
    out['why'] = why
    return out


def drop_put(doc, prev, pd, info):
    """문서에 drops 를 넣는다. info(x) = 탈락한 종목의 그날 값(drop_why 의 값). w_put 뒤에 부른다."""
    rows = doc.get('rows') or []; have = {r.get('code') for r in rows}; new = []
    for c, x in sorted(drop_cands(prev).items()):
        if c in have: continue
        w = info(x) or {}
        v = {k: x[k] for k in ('code', 'name', 'market', 'tfs', 'streak', 'kd', 'pkd', 'p', 'themes', 'sector')}
        v.update({'date': doc['date'], 'pdate': pd, 'n': x['n0'] + 1, 'why': w.get('why') or [], 'close': w.get('close'), 'chg': w.get('chg'), 'bd': w.get('bd')})
        new.append(v)
    newc = {v['code'] for v in new}
    old = [dict(v, n=v['n'] + 1) for v in ((prev or {}).get('drops') or [])
           if v.get('n') is not None and v['n'] + 1 <= W_BUY + 2 and v.get('code') not in have and v.get('code') not in newc]
    doc['drops'] = new + old
    dist = {}
    for v in new:
        for w in v['why']:
            k = re.sub(r'\(.*\)$', '', w['t']); dist[k] = dist.get(k, 0) + 1
    st = {}
    for r in rows: st[r.get('code')] = r
    wait = sum(1 for r in st.values() if r.get('wUp') is True and (r.get('wb') or {}).get('ok') is False and (r.get('wb') or {}).get('n') in (W_BUY - 2, W_BUY - 1))
    c = {'prevDate': pd, 'new': len(new), 'carried': len(old), 'why': [{'t': k, 'n': dist[k]} for k in sorted(dist, key=lambda k: -dist[k])], 'wait': wait}
    doc.setdefault('counts', {})['drop'] = c
    return c


def drop_line(c):
    return (f"탈락(앞 날짜 {c['prevDate'] or '없음'} 에서 매수일 단계였거나 붙을 차례였다가 빠진 종목): 새로 {c['new']} · 이어 온 것 {c['carried']}"
            f" / 이유(걸려 있던 봉마다) " + (' · '.join(f"{w['t']} {w['n']}" for w in c['why']) or '없음') + f" / 확인 대기(미확인 {W_BUY - 2} · {W_BUY - 1}일째) {c['wait']}종목")


# ───────────── 앞 날짜 목록에서 이어 검사 ─────────────
def carry_items(prev, have, uni):
    """바로 앞 날짜 목록에 걸려 있던 종목 가운데 그날 대상(거래량 상위 · 거래대금 상위)에 들지 못한 종목. 그날 순위와 상관없이 같이 검사한다.
    prev = 앞 날짜 문서, have = 그날 대상의 종목코드들, uni = targets 의 넷째 값. 돌려주는 값: (이어 검사할 종목들, 그날 종목 목록에서 찾지 못한 수)"""
    out = []; lost = 0
    for c in sorted({r.get('code') for r in ((prev or {}).get('rows') or []) if r.get('code')} - set(have)):
        x = uni.get(c)
        if x is None: lost += 1; continue
        x['carry'] = True; out.append(x)
    return out, lost


def read_doc(st, coll, key):
    if hasattr(st, 'db'):
        s = st.db.collection(coll).document(key).get()
        return s.to_dict() if s.exists else None
    return st.all(coll).get(key)


def tag_added(added, doc, prev, st):
    """되살린 줄에만 테마 · 업종을 붙인다(이미 있는 줄은 건드리지 않는다). 테마는 그 문서가 쓴 테마 갱신본(theme.date)의 구성으로.
    그 갱신본이 앞 날짜 문서와 같거나 읽을 수 없으면 앞 날짜 목록의 그 종목 줄에 붙어 있던 테마를 그대로 쓴다. 업종은 앞 날짜 줄의 값."""
    pt = {}
    for r in ((prev or {}).get('rows') or []): pt.setdefault(r.get('code'), r)
    tdate = (doc.get('theme') or {}).get('date'); by = None
    if tdate and tdate != ((prev or {}).get('theme') or {}).get('date'):
        try: th = read_doc(st, 'theme_weeks', tdate)
        except Exception: th = None
        if th:
            by = {}
            for t in (th.get('themes') or []):
                for s in t.get('stocks') or []:
                    by.setdefault(s.get('code'), []).append({'r': t.get('rank'), 'n': t.get('name'), 'a': s.get('n') or 0})
    for v in added:
        p = pt.get(v['code']) or {}
        v['themes'] = sorted(by.get(v['code'], []), key=lambda x: x['r'] or 0) if by is not None else json.loads(json.dumps(p.get('themes') or []))
        v['sector'] = p.get('sector')


def carry_fill(st):
    """이미 쌓인 날짜를 앞에서부터 차례로: 바로 앞 날짜 목록에 있던 종목 가운데 그날 순위에서 밀려 검사받지 못했던 종목을 그 날짜까지의 봉으로 검사해, 통과한 줄만 더한다.
    이미 저장된 줄의 값은 바꾸지 않는다. 며칠째(streak)는 모든 날짜에 다시 맞춘다. 되살린 종목은 다음 날짜의 검사 대상에 그대로 이어진다.
    그날 순위는 야후 일봉으로 다시 센다(지난 날짜를 쌓을 때와 같은 방법) — 그 순위로 상위 100 안인 종목은 그날 이미 검사받고 떨어진 것으로 보고 건드리지 않는다."""
    dates = sorted(st.all('meet_meta').get('dates', {}).get('list', []))
    S = T.load_site()
    try: fetch, week_of = load_ls()
    except RuntimeError as e: raise SystemExit(f"{e} — 저장하지 않고 끝냄")
    cache = {}; prev = None; pd = None
    for d in dates:
        doc = get_day(st, d)
        if not doc: prev = None; pd = None; continue
        rows = doc.get('rows') or []; n0 = len(rows); added = []; info = None
        cand = sorted({r.get('code') for r in ((prev or {}).get('rows') or [])} - {r.get('code') for r in rows}) if prev else []
        if cand:
            t0 = time.time()
            _, _, _, uni = targets(d)
            chk = [uni[c] for c in cand if c in uni and not uni[c]['volTop'] and not uni[c]['valTop']]
            cnt = new_counts(); nofetch = 0; nobar = 0
            for it in chk:
                it['carry'] = True
                if it['code'] not in cache: cache[it['code']] = fetch(it['code'])
                b3 = cache[it['code']]
                if b3 is None: nofetch += 1; continue
                got = calc_stock(S, it, b3, d, week_of, [cnt])
                if got is None: nobar += 1; continue
                if got:
                    dn, up = sig_counts(naver_day(it['code'], d), d)
                    for v in got: v['down'] = dn; v['up'] = up
                    added += got
            tag_added(added, doc, prev, st)
            doc['rows'] = sorted(rows + added, key=lambda r: -(r.get('slopeCur') or 0))
            info = {'prevDate': pd, 'gone': len(cand), 'wasTop': sum(1 for c in cand if c in uni and (uni[c]['volTop'] or uni[c]['valTop'])),
                    'notListed': sum(1 for c in cand if c not in uni), 'checked': len(chk), 'noFetch': nofetch, 'noBar': nobar,
                    'rows': len(added), 'stocks': len({v['code'] for v in added}), 'tf': cnt, 'secs': int(time.time() - t0), 'rankSrc': '야후'}
            c = doc.setdefault('counts', {})
            c['carryFill'] = info; c['rows'] = len(doc['rows']); c['stocks'] = len({r['code'] for r in doc['rows']})
            c['thin'] = sum(1 for r in doc['rows'] if r.get('thin'))
            if isinstance(c.get('final'), dict): c['final']['all'] = len(doc['rows']); c['final']['thin'] = c['thin']
        sc = streak(doc, prev, pd)
        fixed(doc, prev, pd)
        st.put('meet_days', d, doc)
        if info:
            print(f"{d} 이어 검사: 앞 날짜({pd}) 목록에 있다가 빠진 종목 {info['gone']}개 → 그날 상위 100 안(이미 검사받고 떨어짐) {info['wasTop']}개 · 종목 목록에 없음 {info['notListed']}개 · 검사 {info['checked']}개"
                  f" (봉 못 받음 {nofetch} · 그날 봉 없음 {nobar}) → 되살린 줄 {info['rows']} (종목 {info['stocks']}) / 줄 {n0} → {len(doc['rows'])} / 거래 줄어듦 줄 {doc['counts']['thin']} / {info['secs']}초", flush=True)
        else:
            print(f"{d} 이어 검사: {'앞 날짜 없음' if not prev else '앞 날짜 목록에 있다가 빠진 종목 없음'} / 줄 {n0}", flush=True)
        print(f"  앞 날짜 {pd or '없음'} 와 비교: " + streak_line(sc), flush=True)
        prev = doc; pd = d
    st.close()


def new_counts(): return {tf: {k: 0 for k in STAGES} for tf, _, _ in TFS}


def calc_stock(S, it, bars3, day, week_of, counts):
    """한 종목의 세 봉. 통과한 줄들을 돌려준다(함께 통과한 봉 포함). bars3 = (주봉, 일봉, 60분봉). counts = 건수를 올릴 표들"""
    wk, dy, h1 = upto(bars3[0], bars3[1], bars3[2], day, week_of)
    if not dy or dy[-1]['d'] != day: return None                       # 그날 봉이 없음
    blks = site(S, wk, dy, h1, it['market'])
    raws = {'W': wk, 'D': dy, '60': h1}; bpd = {'W': 0.2, 'D': 1.0, '60': bars_per_day(h1) if h1 else 1.0}
    got = []
    for tf, _, _ in TFS:
        try: done, v = meet_one(raws[tf], blks[tf], bpd[tf])
        except Exception:
            done, v = [], None
            for c in counts: c[tf]['error'] = c[tf].get('error', 0) + 1
        for c in counts:
            for k in done: c[tf][k] += 1
        if v:
            v.update({'code': it['code'], 'name': it['name'], 'market': it['market'], 'tf': tf,
                      'volTop': bool(it.get('volTop')), 'valTop': bool(it.get('valTop')), 'volRank': it.get('volRank'), 'valRank': it.get('valRank'),
                      'thin': not it.get('volTop') and not it.get('valTop'),      # 거래 줄어듦: 그날 거래량 상위에도 거래대금 상위에도 들지 못했지만 앞 날짜 목록에 있어 이어 검사한 종목
                      'vol': it.get('vol'), 'val': it.get('val')})                # 그날 거래량(주) · 거래대금(원) — 화면 정렬용
            got.append(v)
    j3 = judge3(blks) if got else None
    for v in got:
        v['with'] = [o['tf'] for o in got if o is not v]; v['judge'] = j3
        try: v['risk2'] = next_risk(blks, v['tf'], v.get('risk'), v.get('riskReal'))
        except Exception: v['risk2'] = None
    return got


def main():
    a = sys.argv[1:]
    dry = a[a.index("--dry") + 1] if "--dry" in a else None
    day = a[a.index("--date") + 1] if "--date" in a and a.index("--date") + 1 < len(a) else ''
    day = day if re.fullmatch(r"\d{8}", day or '') else None
    redo = "--redo" in a

    if "--streak" in a:                                   # 이미 쌓인 모든 날짜에 신규 · 중복(streak)만 다시 채운다 (가장 앞 날짜부터 차례로)
        st = T.FileStore(dry) if dry else T.FireStore()
        dates = sorted(st.all('meet_meta').get('dates', {}).get('list', []))
        prev = None; pd = None
        for d in dates:
            doc = get_day(st, d)
            if not doc: prev = None; pd = None; continue
            c = streak(doc, prev, pd)
            st.put('meet_days', d, doc)
            print(f"{d} " + streak_line(c), flush=True)
            prev = doc; pd = d
        st.close()
        return

    if "--amt" in a:                                      # 이미 쌓인 모든 날짜의 줄에 그날 거래량(vol) · 거래대금(val)만 채운다 (야후 일봉: 거래량, 종가 × 거래량)
        st = T.FileStore(dry) if dry else T.FireStore()
        for d in sorted(st.all('meet_meta').get('dates', {}).get('list', [])):
            doc = get_day(st, d)
            if not doc: continue
            rows = doc.get('rows') or []
            mk = {r.get('code'): r.get('market') for r in rows}
            codes = sorted(mk)
            with ThreadPoolExecutor(max_workers=8) as ex:
                got = dict(zip(codes, ex.map(lambda c: yahoo_day(c + T.suffix(mk[c]), d), codes)))
            for _ in range(3):                            # 못 받은 종목만 쉬었다가 다시 받는다
                bad = [c for c in codes if not isinstance(got[c], tuple)]
                if not bad: break
                time.sleep(5)
                for c in bad: got[c] = yahoo_day(c + T.suffix(mk[c]), d)
            for r in rows:
                v = got.get(r.get('code'))
                ok = isinstance(v, tuple)
                r['vol'] = v[0] if ok else None
                r['val'] = v[0] * v[1] if (ok and v[1]) else None
            nv = sum(1 for r in rows if r['vol'] is not None); na = sum(1 for r in rows if r['val'] is not None)
            doc.setdefault('counts', {})['amtFill'] = {'src': '야후', 'rows': len(rows), 'vol': nv, 'val': na}
            st.put('meet_days', d, doc)
            print(f"{d} 거래량 · 거래대금 채우기: 줄 {len(rows)} / 거래량 있음 {nv} / 거래대금 있음 {na}", flush=True)
        st.close()
        return

    if "--sig" in a:                                      # 이미 쌓인 모든 날짜의 줄에 하향 · 상방 횟수만 다시 채운다 (날짜마다 그 날짜까지의 네이버 일봉, 기준 가격 = 그 날짜 종가)
        st = T.FileStore(dry) if dry else T.FireStore()
        for d in sorted(st.all('meet_meta').get('dates', {}).get('list', [])):
            doc = get_day(st, d)
            if not doc: continue
            rows = doc.get('rows') or []
            codes = sorted({r.get('code') for r in rows})
            with ThreadPoolExecutor(max_workers=4) as ex:
                got = dict(zip(codes, ex.map(lambda c: naver_day(c, d), codes)))
            for _ in range(3):                            # 못 받은 종목만 쉬었다가 다시 받는다
                bad = [c for c in codes if not got[c]]
                if not bad: break
                time.sleep(5)
                for c in bad: got[c] = naver_day(c, d)
            cnt = {c: sig_counts(got[c], d) for c in codes}
            if any(cnt[c][0] is None for c in codes):     # 하나라도 못 세면 그 날짜는 그대로 둔다 (옛 방법 값과 새 방법 값이 섞이지 않게)
                print(f"{d} 하향 · 상방 다시 채우기: 일봉을 못 받은 종목 {sum(1 for c in codes if cnt[c][0] is None)}개 — 이 날짜는 바꾸지 않음", flush=True); continue
            for r in rows: r['down'], r['up'] = cnt[r.get('code')]
            doc.setdefault('counts', {})['sigFill'] = {'days': SIGDAYS, 'pct': SIGPCT, 'rows': len(rows), 'stocks': len(codes)}
            st.put('meet_days', d, doc)
            dist = lambda k: ' '.join(f"{n}번 {sum(1 for r in rows if r[k] == n)}" for n in (0, 1, 2)) + f" 3번 이상 {sum(1 for r in rows if r[k] >= 3)}"
            print(f"{d} 하향 · 상방 다시 채우기: 줄 {len(rows)} / 하향 {dist('down')} / 상방 {dist('up')}", flush=True)
        st.close()
        return

    if "--carry" in a:                                    # 이미 쌓인 날짜에, 앞 날짜 목록에 있다가 순위에서 밀려 빠졌던 종목을 되살린다 (앞 날짜부터 차례로)
        carry_fill(T.FileStore(dry) if dry else T.FireStore())
        return

    if "--wave" in a:                                     # 이미 쌓인 모든 날짜의 줄에 일봉 W자 판정(W자 저점 높아짐)을 채운다
        w_fill(T.FileStore(dry) if dry else T.FireStore())
        return

    if "--fix" in a:                                      # 이미 쌓인 모든 날짜의 줄에 진짜 선 구분 · 세 봉 판정 · 고정 위험선을 채운다
        fix_fill(T.FileStore(dry) if dry else T.FireStore())
        return

    if "--tag" in a:                                      # 이미 쌓인 날짜 것에 테마 · 업종만 붙인다
        st = T.FileStore(dry) if dry else T.FireStore()
        dates = st.all('meet_meta').get('dates', {}).get('list', [])
        if not dates or (day and day not in dates):
            print("그 날짜 자료가 없음 — 아무것도 바꾸지 않음"); return
        d = day or dates[-1]
        if hasattr(st, 'db'):
            s = st.db.collection('meet_days').document(d).get(); doc = s.to_dict() if s.exists else None
        else:
            doc = st.all('meet_days').get(d)
        if not doc:
            print("그 날짜 자료가 없음 — 아무것도 바꾸지 않음"); return
        c = attach(doc, st)
        st.put('meet_days', d, doc); st.close()
        print(f"{d} " + tag_line(c), flush=True)
        return

    items, day, live, uni = targets(day)
    nowk = _dt.datetime.now(_KST)
    if live and day == nowk.strftime("%Y%m%d") and nowk.strftime("%H%M") < "2000":
        print(f"저녁 8시 전이라 {day} 봉이 아직 끝나지 않음 — 저장하지 않고 끝냄"); return

    st = T.FileStore(dry) if dry else T.FireStore()
    dates = st.all('meet_meta').get('dates', {}).get('list', [])
    if day in dates and not redo:
        print(f"{day} 자료가 이미 있음 — 건너뜀"); return

    pd = max([d for d in dates if d < day], default=None)  # 바로 앞에 쌓인 날짜: 그 목록에 걸려 있던 종목은 그날 순위와 상관없이 같이 검사한다
    prev = get_day(st, pd) if pd else None
    ntop = len(items)
    carry, lost = carry_items(prev, [x['code'] for x in items], uni)
    items = items + carry

    S = T.load_site()
    try: fetch, week_of = load_ls()
    except RuntimeError as e: raise SystemExit(f"{e} — 저장하지 않고 끝냄")

    with ThreadPoolExecutor(max_workers=4) as ex:
        nav = list(ex.map(lambda it: naver_day(it['code'], day), items))

    call = new_counts(); cvol = new_counts(); cval = new_counts(); ccar = new_counts()   # 단계 건수: 합친 대상 / 거래량 상위 / 거래대금 상위 / 앞 날짜 목록에서 이어 검사
    rows = []; nofetch = 0; nobar = 0; t0 = time.time(); dys = {}; wks = {}
    dcand = drop_cands(prev); dkeep = {}                  # 탈락 후보(앞 날짜에 매수일 단계였거나 붙을 차례였던 종목)의 봉은 이유를 적을 때 쓰려고 둔다
    for it, d1 in zip(items, nav):                        # LS 호출 한도 때문에 하나씩 차례로
        b3 = fetch(it['code'])
        if it['code'] in dcand: dkeep[it['code']] = b3
        if b3 is None: nofetch += 1; continue
        got = calc_stock(S, it, b3, day, week_of, [ccar] if it.get('carry') else [call] + ([cvol] if it['volTop'] else []) + ([cval] if it['valTop'] else []))
        if got is None: nobar += 1; continue
        if got:
            dn, up = sig_counts(d1, day)                  # 지난 40거래일 · 그날 종가의 위아래 10% 안에서 나온 신호만
            for v in got: v['down'] = dn; v['up'] = up
            rows += got; dys[it['code']] = b3[1]; wks[it['code']] = b3[0]
    secs = int(time.time() - t0)
    print(f"봉 받기·계산: {len(items)}종목 {secs}초", flush=True)
    if nofetch + nobar > len(items) * 0.1:
        raise SystemExit(f"봉을 받지 못한 종목 {nofetch}개, 그날 봉이 없는 종목 {nobar}개 / 대상 {len(items)}개 — 저장하지 않고 끝냄")

    rows.sort(key=lambda r: -(r['slopeCur'] or 0))       # 현재 선 기울기가 큰 순
    now = _dt.datetime.now(_KST).strftime("%Y-%m-%d %H:%M")
    nvol = sum(1 for x in items if x['volTop']); nval = sum(1 for x in items if x['valTop']); nboth = sum(1 for x in items if x['volTop'] and x['valTop'])
    final = {'all': len(rows), 'vol': sum(1 for r in rows if r['volTop']), 'val': sum(1 for r in rows if r['valTop']),
             'volOnly': sum(1 for r in rows if r['volTop'] and not r['valTop']), 'valOnly': sum(1 for r in rows if r['valTop'] and not r['volTop']),
             'both': sum(1 for r in rows if r['volTop'] and r['valTop']), 'thin': sum(1 for r in rows if r.get('thin'))}
    doc = {'date': day, 'updatedAt': now, 'rows': rows,
           'counts': {'target': ntop, 'carry': len(carry), 'carryLost': lost, 'thin': final['thin'], 'tfCarry': ccar, 'targetVol': nvol, 'targetVal': nval, 'targetBoth': nboth, 'noFetch': nofetch, 'noBar': nobar,
                      'tf': call, 'tfVol': cvol, 'tfVal': cval, 'final': final, 'rows': len(rows),
                      'stocks': len({r['code'] for r in rows}), 'secs': secs, 'volSrc': '네이버' if live else '야후'}}
    try: tagc = attach(doc, st)
    except Exception: tagc = None
    sc = streak(doc, prev, pd)                             # 바로 앞에 쌓인 날짜와 비교해 신규 · 중복(streak)을 줄마다 넣는다
    fc = fixed(doc, prev, pd)                              # 줄마다 고정 위험선(그 줄이 이어서 걸려 있는 동안의 첫날 위험선)을 넣는다
    try: wc = w_put(doc, dys)                              # 줄마다 일봉 W자 판정(W자 저점 높아짐)을 넣는다. 실패해도 나머지는 그대로 쌓는다
    except Exception:
        wc = None
        for r in rows: r['wUp'] = None; r['w'] = None; r['wb'] = None
    try: w5c = w5_put(doc, dys)                            # 줄마다 5일선 W 판정과 그 매수일 카운트를 넣는다. 실패해도 나머지는 그대로 쌓는다
    except Exception:
        w5c = None
        for r in rows: r['w5Up'] = None; r['w5'] = None; r['w5b'] = None
    try: wwc = ww_put(doc, wks, dys, week_of)             # 줄마다 주봉 W자 판정과 일봉 · 주봉 매수 겹침을 넣는다. 실패해도 나머지는 그대로 쌓는다
    except Exception:
        wwc = None
        for r in rows: r['wwUp'] = None; r['ww'] = None; r['wwb'] = None; r['x'] = False
    try:                                                  # 탈락을 넣는다. 실패해도 나머지는 그대로 쌓는다
        drc = drop_put(doc, prev, pd, lambda x: drop_why(S, dkeep[x['code']], day, week_of, x) if x['code'] in dkeep
                       else {'why': [{'tf': tf, 't': '검사 대상 아님'} for tf in x['tfs']]})
    except Exception:
        drc = None; doc['drops'] = []
    st.put('meet_days', day, doc)
    dates = sorted(set(dates + [day]))
    st.put('meet_meta', 'dates', {'list': dates})
    st.put('meet_meta', 'state', {'updatedAt': now, 'lastDate': dates[-1]})
    st.close()
    print(f"{day} 저장: 대상 {ntop} (거래량 상위 {nvol} · 거래대금 상위 {nval} · 겹침 {nboth}) + 앞 날짜 목록에서 이어 검사 {len(carry)} / 봉 못 받음 {nofetch} / 그날 봉 없음 {nobar} / 통과 줄 {len(rows)} (종목 {doc['counts']['stocks']}) / 순위 출처 {doc['counts']['volSrc']}", flush=True)
    print(f"  최종 줄: 전체 {final['all']} / 거래량 상위 {final['vol']} / 거래대금 상위 {final['val']} / 거래량 상위만 {final['volOnly']} / 거래대금 상위만 {final['valOnly']} / 겹침 {final['both']} / 거래 줄어듦 {final['thin']}", flush=True)
    print("  " + (tag_line(tagc) if tagc else "테마 · 업종 붙이기: 실패(나머지는 그대로 쌓음)"), flush=True)
    print(f"  앞 날짜 {pd or '없음'} 와 비교: " + streak_line(sc), flush=True)
    print("  " + fixed_line(fc), flush=True)
    print("  " + (w_line(wc) if wc else "W자 저점 높아짐: 계산 실패(나머지는 그대로 쌓음)"), flush=True)
    print("  " + (w5_line(w5c) if w5c else "5일선 W: 계산 실패(나머지는 그대로 쌓음)"), flush=True)
    print("  " + (ww_line(wwc) if wwc else "주봉 W자: 계산 실패(나머지는 그대로 쌓음)"), flush=True)
    print("  " + (drop_line(drc) if drc else "탈락: 계산 실패(나머지는 그대로 쌓음)"), flush=True)
    name = {'60': '60분봉', 'D': '일봉', 'W': '주봉'}
    for label, cs in (("합친 대상", call), ("거래량 상위", cvol), ("거래대금 상위", cval), ("앞 날짜 목록에서 이어 검사", ccar)):
        for tf, _, _ in TFS:
            c = cs[tf]
            print(f"  [{label}] {name[tf]}: 계산 {c['calc']} → 흐린 선 있음 {c['past']} → 목표가가 두 시작가보다 높음 {c['above']} → 30% 이상 남음 {c['pct30']}"
                  f" → 닿은 적 없음 {c['noTouch']} → 판정 상방 {c['final']}" + (f" / 계산 오류 {c['error']}" if c.get('error') else ''), flush=True)


if __name__ == "__main__":
    main()
