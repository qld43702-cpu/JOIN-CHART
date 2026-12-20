# -*- coding: utf-8 -*-
"""
JOIN-CHART 녹색선 만남 — 평일 저녁 9시 20분, GitHub Actions(meet.yml) 에서 실행 (green.py · m2down.py 저장이 끝난 뒤).
관리자 화면 "녹색선 만남"이 읽는 자료를 쌓는다. 회원이 보는 사이트의 계산은 건드리지 않는다(읽어서 쓰기만 한다).

  python meet.py                    가장 최근에 끝난 거래일 것을 Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON, LS_APP_KEY, LS_APP_SECRET)
  python meet.py --date YYYYMMDD    지난 날짜 것을 쌓는다 (그 날짜까지의 봉만 쓴다)
  python meet.py --redo             그 날짜 것이 이미 있어도 다시 계산해 바꾼다 (손으로 돌릴 때만)
  python meet.py --dry 파일.json     Firestore 대신 파일에 쌓는다 (시험용)

무엇을 찾는가
  과거 녹색선과 현재 녹색선이 앞에서(미래에) 만나는 종목. 두 선은 각자 자기 기울기로 뻗는 독립된 직선으로 본다.
  만나는 자리의 가격 = 교차 목표가. 60분봉 · 일봉 · 주봉 각각 따로 계산한다(웹의 단기 · 중기 · 장기 탭과 같은 봉, 같은 계산).

두 선 (봉 종류마다)
  현재 선: 차트의 진한 녹색 점선. 최근 변곡점(MAIN_I, 값은 그 봉의 2일선) → (봉 수 + fut − 1, up_target) 직선의 봉당 기울기.
  과거 선: 과거 시작점(PAST_I = anchor_idx, 값은 anchor_price)에서 출발. 기울기는 그 점이 처음 메인 시작점(최근 변곡점)으로 잡힌 봉까지만
           잘라 같은 계산을 돌렸을 때의 녹색선(그때의 메인 시작점 → 그때의 미래 끝 · up_target) 봉당 기울기.
           처음 잡힌 봉 = 그 변곡이 확정된 봉(종가 ZigZag 가 기준 % 만큼 되돌린 첫 봉). 자른 계산의 최근 변곡점이 그 점과 같은지 확인하고, 다르면 구하지 못한 것으로 센다.
  과거 시작점이 따로 없으면(흐린 선이 없으면) 대상이 아니다.

통과 조건 (차례로, 모두)
  ① 두 기울기가 모두 0 보다 크다  ② 마지막 봉보다 뒤에서 만난다  ③ 교차 목표가 ÷ 현재가 − 1 >= 30%
  ④ 현재 선의 시작점 이후로 고가가 교차 목표가에 닿은 적이 없다  ⑤ 그 봉의 판정(chart-core.js judgeDir)이 상방

함께 쌓는 값
  기울기(하루 %) = 봉당 기울기 ÷ 그 선의 시작 가격 × 100 × 하루 봉 수 (60분봉 = 최근 20거래일의 하루 봉 수 가운데값, 일봉 1, 주봉 1/5)
  만나는 때까지 남은 봉 수 · 거래일 수, 위험선(dn_target)과 현재가가 위험선보다 몇 % 위인지,
  지난 20거래일의 2일선 하향 신호 횟수 · 상향 모양 횟수 (m2down.py 의 signal_days · shape_days 그대로, 네이버 일봉)

대상: m2down.py 와 같은 그날 200종목(코스피 · 코스닥 거래량 상위 100씩). m2down.targets 를 그대로 부른다.
봉: api/analyze.py 의 get_week_kr · get_day_kr · get_60m_kr 를 그대로 읽어 부른다(그 파일은 고치지 않음). 오늘 봉 덮어쓰기(t1102)는 하지 않는다(저녁에 돌아 봉이 끝난 뒤).
    주봉의 그 주 봉은 그 날짜까지의 일봉으로 만든다(지난 날짜를 쌓을 때 그 뒤 날짜가 섞이지 않게).
    LS 호출 한도(TR 마다 초당 1건) 때문에 종목을 하나씩 차례로 받는다.
저장(Firestore): meet_days/{YYYYMMDD} / meet_meta/dates · state.  통과한 줄만 쌓는다(한 줄 = 종목 + 봉 종류). 단계별 건수는 counts 에.
기록(log)에는 건수만 찍는다 — 종목명·종목코드는 찍지 않는다.
"""
import sys, re, time, math, statistics, threading
import datetime as _dt
from concurrent.futures import ThreadPoolExecutor

import track as T
import green as G
import m2down as M

PCT = 0.30            # 교차 목표가까지 남은 폭
SIGDAYS = 20          # 신호 횟수를 세는 거래일 수
_KST = T._KST
# 봉 종류: (저장 이름, analyze.py 가 build_projection 에 주는 fut, period)
TFS = (('60', 39, 'week'), ('D', 52, 'month'), ('W', 63, 'quarter'))
THR = {'week': 0.10, 'month': 0.20, 'quarter': 0.30}
STAGES = ('calc', 'past', 'slope', 'up2', 'future', 'pct30', 'noTouch', 'final')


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


# ───────────── 과거 선 기울기 ─────────────
def confirm_bar(cc, thr):
    """build_projection 의 _pivots 와 같은 규칙으로 (직전 변곡, 최근 변곡, 직전 변곡이 확정된 봉). 변곡이 모자라면 기준을 낮춰 다시 찾는 것도 같다."""
    def piv(t):
        pv = [0]; cf = [None]; tr = 1; ex = cc[0]; exi = 0
        for i in range(1, len(cc)):
            p = cc[i]
            if tr == 1:
                if p > ex: ex = p; exi = i
                elif ex > 0 and (ex - p) / ex >= t: pv.append(exi); cf.append(i); tr = -1; ex = p; exi = i
            else:
                if p < ex: ex = p; exi = i
                elif ex > 0 and (p - ex) / ex >= t: pv.append(exi); cf.append(i); tr = 1; ex = p; exi = i
        return pv, cf
    for f in (1, 0.6, 0.35, 0.2):
        pv, cf = piv(thr * f)
        if len(pv) >= 2: return pv[-2], pv[-1], cf[-2]
    return None, None, None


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


def past_slope(S, raw, blk, fut, period, mk):
    """과거 시작점이 처음 메인 시작점으로 잡힌 봉까지만 잘라 같은 계산을 돌렸을 때의 녹색선 봉당 기울기. 구하지 못하면 None"""
    pj = blk['projection']; ch = blk['chart']; n = len(ch); off = len(raw) - n
    a, r, k = confirm_bar([b['c'] for b in ch], THR[period])
    if k is None or a != pj.get('anchor_idx') or r != pj.get('recent_pivot'): return None
    cut = raw[:off + k + 1]
    if len(cut) < 15: return None
    try:
        b2 = S['build_drawings'](cut, kr=True)
        if 'draws' not in b2 or not b2.get('chart'): return None
        b2['projection'] = S['build_projection'](b2['chart'], b2['draws'], None, fut=fut, market=mk, period=period)
    except Exception:
        return None
    p2 = b2['projection']
    if not p2 or p2.get('up_target') is None or p2.get('recent_pivot') is None: return None
    off2 = len(cut) - len(b2['chart'])
    if off2 + p2['recent_pivot'] != off + a: return None        # 그때의 메인 시작점이 지금의 과거 시작점과 같은 봉이어야 한다
    return line_of(b2)[2]


def meet_one(S, raw, blk, fut, period, mk, bpd, c):
    """한 종목 · 한 봉 종류. 단계마다 c 를 올리고, 끝까지 통과하면 줄(값들)을 돌려준다."""
    pj = blk.get('projection') if isinstance(blk, dict) else None
    if not pj or pj.get('up_target') is None or not blk.get('chart'): return None
    c['calc'] += 1
    ch = blk['chart']; n = len(ch); cur = float(ch[-1]['c'])
    a = pj.get('anchor_idx'); r = pj.get('recent_pivot')
    if a is None or r is None or r >= n or a == r or cur <= 0: return None        # 과거 시작점(흐린 선) 없음
    c['past'] += 1
    mi, mp, sc = line_of(blk)
    pp = float(pj['anchor_price']) if pj.get('anchor_price') is not None else float(ch[a]['c'])
    sp = past_slope(S, raw, blk, fut, period, mk)
    if sp is None or mp <= 0 or pp <= 0: return None
    c['slope'] += 1
    if not (sc > 0 and sp > 0): return None
    c['up2'] += 1
    if sc == sp: return None
    x = (pp - sp * a - mp + sc * mi) / (sc - sp)
    if not (x > n - 1): return None
    c['future'] += 1
    tgt = mp + sc * (x - mi)
    if not (tgt / cur - 1 >= PCT): return None
    c['pct30'] += 1
    if max(float(ch[i]['h']) for i in range(mi, n)) >= tgt: return None
    c['noTouch'] += 1
    if judge(pj, blk.get('draws')) != 'up': return None
    c['final'] += 1
    off = len(raw) - n
    def at(i):
        b = raw[off + i]
        return b['d'] + ((" " + b['t'][:2] + ":" + b['t'][2:4]) if 't' in b else '')
    bars = x - (n - 1); dn = float(pj['dn_target']) if pj.get('dn_target') else None
    return {'close': cur, 'target': round(tgt, 2), 'remainPct': round((tgt / cur - 1) * 100, 2),
            'bars': round(bars, 1), 'days': round(bars / bpd, 1),
            'slopeCur': round(sc / mp * 100 * bpd, 4), 'slopePast': round(sp / pp * 100 * bpd, 4),
            'risk': None if dn is None else round(dn, 2), 'riskPct': None if not dn else round((cur / dn - 1) * 100, 2),
            'mainAt': at(mi), 'mainPrice': round(mp, 2), 'pastAt': at(a), 'pastPrice': round(pp, 2)}


def bars_per_day(h1):
    """60분봉의 실제 하루 봉 수: 최근 20거래일의 하루 봉 수 가운데값"""
    cnt = {}
    for b in h1: cnt[b['d']] = cnt.get(b['d'], 0) + 1
    v = [cnt[d] for d in sorted(cnt)[-20:]]
    return float(statistics.median(v)) if v else 1.0


def calc_stock(S, it, bars3, day, week_of, counts):
    """한 종목의 세 봉. 통과한 줄들을 돌려준다(함께 통과한 봉 포함). bars3 = (주봉, 일봉, 60분봉)"""
    wk, dy, h1 = upto(bars3[0], bars3[1], bars3[2], day, week_of)
    if not dy or dy[-1]['d'] != day: return None                       # 그날 봉이 없음
    blks = site(S, wk, dy, h1, it['market'])
    raws = {'W': wk, 'D': dy, '60': h1}; bpd = {'W': 0.2, 'D': 1.0, '60': bars_per_day(h1) if h1 else 1.0}
    got = []
    for tf, fut, period in TFS:
        try: v = meet_one(S, raws[tf], blks[tf], fut, period, it['market'], bpd[tf], counts[tf])
        except Exception: v = None; counts[tf]['error'] = counts[tf].get('error', 0) + 1
        if v: v.update({'code': it['code'], 'name': it['name'], 'market': it['market'], 'tf': tf}); got.append(v)
    for v in got: v['with'] = [o['tf'] for o in got if o is not v]
    return got


def main():
    a = sys.argv[1:]
    dry = a[a.index("--dry") + 1] if "--dry" in a else None
    day = a[a.index("--date") + 1] if "--date" in a and a.index("--date") + 1 < len(a) else ''
    day = day if re.fullmatch(r"\d{8}", day or '') else None
    redo = "--redo" in a

    items, day, live = M.targets(day)
    nowk = _dt.datetime.now(_KST)
    if live and day == nowk.strftime("%Y%m%d") and nowk.strftime("%H%M") < "2000":
        print(f"저녁 8시 전이라 {day} 봉이 아직 끝나지 않음 — 저장하지 않고 끝냄"); return

    st = T.FileStore(dry) if dry else T.FireStore()
    dates = st.all('meet_meta').get('dates', {}).get('list', [])
    if day in dates and not redo:
        print(f"{day} 자료가 이미 있음 — 건너뜀"); return

    S = T.load_site()
    try: fetch, week_of = load_ls()
    except RuntimeError as e: raise SystemExit(f"{e} — 저장하지 않고 끝냄")

    M.WINDOW = SIGDAYS                                    # 이 실행 안에서만: 신호를 지난 20거래일로 센다 (m2down.py 파일은 그대로)
    with ThreadPoolExecutor(max_workers=4) as ex:
        nav = list(ex.map(lambda it: M.naver_day(it['code'], day), items))

    counts = {tf: {k: 0 for k in STAGES} for tf, _, _ in TFS}
    rows = []; nofetch = 0; nobar = 0; t0 = time.time()
    for it, d1 in zip(items, nav):                        # LS 호출 한도 때문에 하나씩 차례로
        b3 = fetch(it['code'])
        if b3 is None: nofetch += 1; continue
        got = calc_stock(S, it, b3, day, week_of, counts)
        if got is None: nobar += 1; continue
        if got:
            sg = M.signal_days(d1, day) if d1 else None
            dn = len(sg[1]) if sg else None; up = len(M.shape_days(d1, day)) if sg else None
            for v in got: v['down'] = dn; v['up'] = up
            rows += got
    secs = int(time.time() - t0)
    print(f"봉 받기·계산: {len(items)}종목 {secs}초", flush=True)
    if nofetch + nobar > len(items) * 0.1:
        raise SystemExit(f"봉을 받지 못한 종목 {nofetch}개, 그날 봉이 없는 종목 {nobar}개 / 대상 {len(items)}개 — 저장하지 않고 끝냄")

    rows.sort(key=lambda r: -r['slopeCur'])              # 현재 선 기울기가 큰 순
    now = _dt.datetime.now(_KST).strftime("%Y-%m-%d %H:%M")
    doc = {'date': day, 'updatedAt': now, 'rows': rows,
           'counts': {'target': len(items), 'noFetch': nofetch, 'noBar': nobar, 'tf': counts, 'rows': len(rows),
                      'stocks': len({r['code'] for r in rows}), 'secs': secs, 'volSrc': '네이버' if live else '야후'}}
    st.put('meet_days', day, doc)
    dates = sorted(set(dates + [day]))
    st.put('meet_meta', 'dates', {'list': dates})
    st.put('meet_meta', 'state', {'updatedAt': now, 'lastDate': dates[-1]})
    st.close()
    print(f"{day} 저장: 대상 {len(items)} / 봉 못 받음 {nofetch} / 그날 봉 없음 {nobar} / 통과 줄 {len(rows)} (종목 {doc['counts']['stocks']}) / 거래량 {doc['counts']['volSrc']}", flush=True)
    name = {'60': '60분봉', 'D': '일봉', 'W': '주봉'}
    for tf, _, _ in TFS:
        c = counts[tf]
        print(f"  {name[tf]}: 계산 {c['calc']} → 과거 시작점 있음 {c['past']} → 과거 기울기 구함 {c['slope']} → 두 선 모두 상승 {c['up2']} → 미래에서 만남 {c['future']}"
              f" → 30% 이상 남음 {c['pct30']} → 찍고 내려온 것 제외 {c['noTouch']} → 판정 상방 {c['final']}" + (f" / 계산 오류 {c['error']}" if c.get('error') else ''), flush=True)


if __name__ == "__main__":
    main()
