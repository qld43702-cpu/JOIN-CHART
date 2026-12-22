# -*- coding: utf-8 -*-
"""
JOIN-CHART 테마 — 매일 밤 9시(한국, 주말 포함), GitHub Actions(theme.yml) 에서 실행. (처음에는 일요일 주 1회였다. 모음 이름 theme_weeks 는 그대로 쓴다.)
관리자 화면 "녹색선 만남"에 붙일 테마 순위와 테마별 종목을 쌓는다. 회원이 보는 사이트와 다른 메뉴는 건드리지 않는다.
열쇠가 필요 없다(공개 주소만 읽는다).

  python theme.py                  Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON)
  python theme.py --dry 파일.json   Firestore 대신 파일에 쌓는다 (시험용)
  python theme.py --limit 20       앞의 테마 20개만 (시험용)
  python theme.py --queries 파일    검색어 목록만 파일로 남기고 끝낸다 (테마 이름 → 검색어. 글은 받지 않음)
  python theme.py --probe 300      블로그 검색 주소를 쉬지 않고 300번 불러 막히는지만 본다 (저장하지 않음)

후보: 네이버 테마 이름 전부 (m.stock.naver.com/api/stocks/theme). 그날 목록에 새로 생긴 테마는 그대로 후보에 들고, 없어진 테마는 그대로 빠진다.
새 테마: 바로 앞 갱신본(앞 날짜 문서)의 어느 테마에도 이름이 없던 네이버 테마로만 이뤄진 테마. 테마 줄에 new = True, 문서의 newThemes 에 이름 목록.
    앞 갱신본이 없으면 새 테마는 없는 것으로 둔다.
실행 기록: theme_meta/runs 의 list 에 실행마다 한 줄(최근 RUNS_KEEP 건) — 시각, 저장했는가, 블로그 검색 호출 수 · 다시 부른 수 · 실패 수 · 쉬었다 이어 받은 횟수,
    네이버 호출 수, 걸린 초, 못 끝낸 까닭. 저장하지 못하고 끝난 실행도 남긴다(매일 돌려도 블로그 검색이 막히지 않는지 보려는 것).
검색어 (queries): 이름에서 괄호 설명을 빼고 "/" 로 나눈 조각마다, 끝의 "주" 를 떼고 " 관련주" 를 붙인다 ("보안주" → "보안 관련주").
    뒤 조각이 한 낱말이면 첫 조각의 앞말을 이어 붙인다 ("반도체 재료/부품" → "반도체 재료", "반도체 부품").
    앞말을 이어 붙일 수 없어 홀로 남는 두 글자 이하 한 낱말 조각은 검색하지 않고 나머지 조각만 쓴다 (모든 조각이 그렇다면 그대로 둔다).
    검색은 정확한 구절로 한다 — 검색어를 따옴표로 묶는다.
같은 테마 합치기: 검색어가 같아지는 테마들은 하나로 합친다. 이름은 가장 짧은 테마 이름, 종목은 합친 테마들의 구성을 모두 합친 것.
글 수: 네이버 블로그 검색(블로그 검색 화면이 쓰는 주소 BLOG, 열쇠 없음). 기간(시작일~종료일)을 정하면 그 기간의 전체 글 수(totalCount)를 준다.
    다만 한 번에 주는 전체 글 수는 CAP(1,000)에서 멈춘다. 그래서 30일 글 수가 CAP 이면 하루씩 나눠 받아 더한다(하루가 CAP 이면 그날은 CAP 으로 세고 cap 표시).
    n30 = 오늘까지 30일의 글 수, n7 = 오늘까지 7일의 글 수(참고값). 검색어가 여럿인 테마는 검색어별 글 수를 더한다.
순위: n30 이 큰 순. 같으면 n7 이 큰 순.
종목 편성: 테마의 종목 = 네이버 테마 구성(그 테마에 든 종목). 구성에 없는 종목은 글에 여러 번 나와도 넣지 않는다.
    종목마다 그 테마의 최근 30일 글(검색어마다 관련도순 POSTS 건까지)의 제목과 요약에 종목명이 나온 글 수(n)를 같이 쌓는다(안 나왔으면 0).
    종목명은 전체 종목 이름 가운데 긴 이름부터 맞춘다(짧은 이름이 긴 이름의 일부로 잡히지 않게). 이름 앞 글자가 한글·영문·숫자면 낱말 중간이라 보고 세지 않는다.
주소가 막히면(연속 실패) PAUSE 초 쉬었다가 못 받은 검색어부터 이어 받는다(PAUSE_MAX 번까지). 그래도 남으면 저장하지 않고 끝낸다(앞 날짜 것이 그대로 쓰인다).
    다른 출처로 바꾸지 않는다.
저장(Firestore): theme_weeks/{YYYYMMDD} / theme_meta/dates · state.
기록(log)에는 건수만 찍는다 — 종목명·종목코드는 찍지 않는다.
"""
import sys, re, json, time, html
import urllib.request, urllib.parse, urllib.error
import datetime as _dt
from concurrent.futures import ThreadPoolExecutor

import track as T
import morning as MO

_KST = T._KST
DAYS = 30             # 순위를 매기는 기간 (오늘까지)
RECENT = 7            # 참고값: 최근 며칠
CAP = 1000            # 블로그 검색이 한 번에 주는 전체 글 수의 한도
PAGE = 20             # 한 쪽에 받는 글 수 (이 주소의 최대)
POSTS = 200           # 종목명을 세려고 검색어마다 받는 글 수
GAP = 0.2             # 요청 사이 쉬는 초
PAUSE = 180           # 막혔을 때 쉬는 초
PAUSE_MAX = 3         # 쉬었다 이어 받기를 되풀이하는 횟수
SRC = "네이버 블로그 검색"
RUNS_KEEP = 90        # 실행 기록을 남기는 건수
BLOG = "https://section.blog.naver.com/ajax/SearchList.naver"
NTHEME = "https://m.stock.naver.com/api/stocks/theme"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
      "Referer": "https://section.blog.naver.com/Search/Post.naver"}

CALLS = {'blog': 0, 'retry': 0, 'fail': 0, 'naver': 0}
_last = [0.0]; _streak = [0]
RUN = {'pauses': 0, 'saved': False, 'date': None}       # 실행 기록에 남길 값


class Blocked(Exception): pass


def blog(q, start, end, page=1, n=PAGE):
    """블로그 검색 한 번. 돌려주는 값: (전체 글 수, [(글 주소, 제목 + 요약)]) — 받지 못하면 None"""
    url = BLOG + "?" + urllib.parse.urlencode({'countPerPage': n, 'currentPage': page, 'endDate': str(end), 'keyword': q,
                                               'orderBy': 'sim', 'startDate': str(start), 'type': 'post'})
    for attempt in range(3):
        wait = GAP - (time.time() - _last[0])
        if wait > 0: time.sleep(wait)
        _last[0] = time.time(); CALLS['blog'] += 1
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
                txt = r.read().decode("utf-8", "replace")
            res = json.loads(txt[txt.index("{"):])['result']
            out = []
            for x in res.get('searchList') or []:
                text = re.sub(r"<[^>]+>", "", html.unescape(str(x.get('title') or '') + " " + str(x.get('contents') or '')))
                out.append((x.get('postUrl') or str(x.get('logNo')), html.unescape(text)))
            _streak[0] = 0
            return int(res.get('totalCount') or 0), out
        except Exception:
            CALLS['retry'] += 1
            time.sleep((3, 8, 20)[attempt])
    CALLS['fail'] += 1; _streak[0] += 1
    if _streak[0] >= 3: raise Blocked()
    return None


def naver_themes():
    """네이버 테마 이름 전부. [{'no', 'name'}]"""
    out = []; page = 1
    while page < 30:
        j = T._get_json(f"{NTHEME}?page={page}&pageSize=100"); CALLS['naver'] += 1
        if j is None: return None
        g = j.get("groups") or []
        out += [{'no': x.get('no'), 'name': str(x.get('name') or '').strip()} for x in g if x.get('name')]
        if not g or len(out) >= int(j.get("totalCount") or 0): break
        page += 1
    return out


def naver_members(no):
    """네이버 테마 구성 종목: [(종목코드, 종목명)]. 못 받으면 None"""
    out = []; page = 1
    while page < 20:
        j = T._get_json(f"{NTHEME}/{no}?page={page}&pageSize=100"); CALLS['naver'] += 1
        if j is None: return None
        st = j.get("stocks") or []
        out += [(x.get("itemCode"), str(x.get("stockName") or '').strip()) for x in st if x.get("itemCode")]
        if not st or len(out) >= int(j.get("totalCount") or 0): break
        page += 1
    return out


def queries(name):
    """테마 이름 → 검색어들 (맨 위 설명의 "검색어" 규칙)."""
    s = re.sub(r"\([^)]*\)?", " ", name)
    parts = [re.sub(r"\s+", " ", p).strip(" ·,-") for p in s.split("/")]
    parts = [p for p in parts if p]
    if not parts: return []
    head = " ".join(parts[0].split(" ")[:-1])            # 첫 조각의 앞말 ("반도체 재료" → "반도체")
    out = []
    for i, p in enumerate(parts):
        if i > 0 and head and " " not in p: p = head + " " + p
        if p not in out: out.append(p)
    if len(out) > 1:
        keep = [p for p in out if " " in p or len(p) > 2]   # 홀로 남는 두 글자 이하 한 낱말은 검색하지 않는다
        if keep: out = keep
    res = []
    for p in out:
        if len(p) > 1 and p.endswith("주"): p = p[:-1].rstrip()   # 끝의 "주" 를 뗀다 ("보안주" → "보안")
        if p and (p + " 관련주") not in res: res.append(p + " 관련주")
    return res


# ───────────── 종목명 맞추기 ─────────────
_WORD = re.compile(r"[0-9A-Za-z가-힣]")
_ASCII = re.compile(r"[0-9A-Za-z]")


class Names:
    def __init__(self, names):
        self.by = {}
        for n in names:
            if n: self.by.setdefault(n[0], []).append(n)
        for k in self.by: self.by[k].sort(key=lambda x: -len(x))

    def find(self, text):
        """글에 나온 종목명들(겹치지 않게, 긴 이름 먼저)"""
        got = set(); i = 0; n = len(text)
        while i < n:
            c = self.by.get(text[i])
            if c and not (i > 0 and _WORD.match(text[i - 1])):
                for name in c:
                    if text.startswith(name, i):
                        j = i + len(name)
                        if _ASCII.match(name[-1]) and j < n and _ASCII.match(text[j]): continue
                        got.add(name); i = j - 1; break
            i += 1
        return got


def groups_of(themes):
    """검색어가 같아지는 테마를 하나로. [{'name': 가장 짧은 이름, 'members': [이름들], 'nos': [번호들], 'q': [검색어들]}]"""
    by = {}
    for t in themes:
        q = queries(t['name'])
        g = by.setdefault(tuple(q), {'q': q, 'members': [], 'nos': []})
        g['members'].append(t['name']); g['nos'].append(t['no'])
    out = []
    for g in by.values():
        g['members'].sort(key=lambda n: (len(n), n)); g['name'] = g['members'][0]
        out.append(g)
    return out


def probe(n, today):
    """블로그 검색 주소를 쉬지 않고 n 번 부른다(막히는지 보기). 저장하지 않는다."""
    global GAP
    GAP = 0
    d0 = today - _dt.timedelta(days=DAYS - 1); bad = 0; t0 = time.time(); first = None
    for i in range(n):
        try: r = blog(f'"시험{i % 50} 관련주"', d0, today, page=1 + i % 3)
        except Blocked: r = None; _streak[0] = 0
        if r is None:
            bad += 1; first = first or i + 1
            if bad >= 10: break
    r = None
    try: r = blog('"로봇 관련주"', today, today)
    except Blocked: pass
    print(f"블로그 검색 시험: {i + 1}번 부름 · {int(time.time() - t0)}초 · 실패 {bad}번" + (f" (처음 실패 {first}번째)" if first else "")
          + f" · 다시 부름 {CALLS['retry']} · 글 수·글 목록을 주는가: {'예' if r and r[0] > 0 and r[1] else '아니오'}", flush=True)


def log_run(dry, t0, note):
    """실행 기록 한 줄을 theme_meta/runs 에 더한다. 기록을 남기다 난 오류는 삼킨다(본 실행의 결과를 바꾸지 않게)."""
    try:
        st = T.FileStore(dry) if dry else T.FireStore()
        runs = (st.all('theme_meta').get('runs') or {}).get('list') or []
        runs.append({'at': _dt.datetime.now(_KST).strftime("%Y-%m-%d %H:%M:%S"), 'date': RUN['date'], 'saved': RUN['saved'],
                     'blogCalls': CALLS['blog'], 'blogRetry': CALLS['retry'], 'blogFail': CALLS['fail'], 'pauses': RUN['pauses'],
                     'naverCalls': CALLS['naver'], 'secs': int(time.time() - t0), 'note': note})
        st.put('theme_meta', 'runs', {'list': runs[-RUNS_KEEP:]})
        st.close()
        r = runs[-1]
        print(f"실행 기록: 저장 {'함' if r['saved'] else '못 함'} · 블로그 검색 호출 {r['blogCalls']} (다시 부름 {r['blogRetry']}, 실패 {r['blogFail']}, 쉬었다 이어 받음 {r['pauses']}번)"
              f" · 네이버 호출 {r['naverCalls']} · {r['secs']}초", flush=True)
    except BaseException:
        print("실행 기록을 남기지 못함", flush=True)


def main():
    a = sys.argv[1:]
    dry = a[a.index("--dry") + 1] if "--dry" in a else None
    keep = not ("--probe" in a or "--queries" in a or "--limit" in a)      # 시험 실행은 기록하지 않는다
    t0 = time.time(); note = ''
    try:
        run(a)
    except SystemExit as e:
        note = str(e.code) if isinstance(e.code, str) else ''
        raise
    except BaseException as e:
        note = type(e).__name__
        raise
    finally:
        if keep: log_run(dry, t0, note)


def run(a):
    dry = a[a.index("--dry") + 1] if "--dry" in a else None
    limit = int(a[a.index("--limit") + 1]) if "--limit" in a else 0
    qfile = a[a.index("--queries") + 1] if "--queries" in a else None
    t0 = time.time()
    now = _dt.datetime.now(_KST); today = now.date(); day = now.strftime("%Y%m%d")
    RUN['date'] = day
    if "--probe" in a: return probe(int(a[a.index("--probe") + 1]), today)

    themes = naver_themes()
    if not themes or len(themes) < 50: raise SystemExit("네이버 테마 목록을 받지 못함 — 저장하지 않고 끝냄")
    if limit: themes = themes[:limit]
    groups = groups_of(themes)
    if qfile:
        with open(qfile, "w", encoding="utf-8") as f:
            for g in sorted(groups, key=lambda g: g['name']):
                f.write(" | ".join(g['members']) + "\t→\t" + (" , ".join('"' + q + '"' for q in g['q']) or "(검색어 없음)") + "\n")
        print(f"검색어 목록 저장: 테마 {len(themes)}개 → 합친 뒤 {len(groups)}개 / 검색어 {len({q for g in groups for q in g['q']})}개"); return

    # 네이버 테마 구성 (합친 테마는 구성을 모두 합친다)
    nos = [n for g in groups for n in g['nos']]
    with ThreadPoolExecutor(max_workers=6) as ex:
        mem = dict(zip(nos, ex.map(naver_members, nos)))
    nomem = sum(1 for v in mem.values() if v is None)
    if nomem > len(nos) * 0.05: raise SystemExit(f"네이버 테마 구성을 받지 못한 테마 {nomem}개 — 저장하지 않고 끝냄")
    allnames = set()
    for mk in ("코스피", "코스닥"):
        lst = MO.naver_now(mk); CALLS['naver'] += len(lst) // 100 + 1
        allnames |= {x['name'].strip() for x in lst if x.get('name')}
    for g in groups:
        g['stocks'] = {}
        for n in g['nos']:
            for code, name in (mem.get(n) or []): g['stocks'].setdefault(code, name)
        allnames |= set(g['stocks'].values())
    nm = Names(allnames)
    qs = []
    for g in groups:
        for q in g['q']:
            if q not in qs: qs.append(q)
    print(f"테마 {len(themes)}개 → 합친 뒤 {len(groups)}개 / 검색어 {len(qs)}개 / 구성을 못 받은 테마 {nomem}개 / 종목명 {len(allnames)}개", flush=True)

    d30 = today - _dt.timedelta(days=DAYS - 1); d7 = today - _dt.timedelta(days=RECENT - 1)

    def one(q):
        """검색어 하나: {'n30', 'n7', 'cap', 'posts': {글 주소: 제목 + 요약}}. 한 번이라도 못 받으면 None (나중에 처음부터 다시)"""
        ph = '"' + q + '"'                                  # 정확한 구절
        r = blog(ph, d30, today)
        if r is None: return None
        n30, posts = r[0], dict(r[1]); cap = False
        for page in range(2, POSTS // PAGE + 1):
            if len(posts) >= min(n30, POSTS) or not r[1]: break
            r = blog(ph, d30, today, page)
            if r is None: return None
            posts.update(dict(r[1]))
        if n30 < CAP:
            r = blog(ph, d7, today, 1, 1)
            if r is None: return None
            n7 = r[0]
        else:                                               # 한도에 걸림 → 하루씩 나눠 받아 더한다
            n30 = 0; n7 = 0
            for k in range(DAYS):
                d = today - _dt.timedelta(days=k)
                r = blog(ph, d, d, 1, 1)
                if r is None: return None
                c = min(r[0], CAP); cap = cap or c >= CAP
                n30 += c
                if k < RECENT: n7 += c
        return {'n30': n30, 'n7': n7, 'cap': cap, 'posts': posts}

    got = {}; pauses = 0; todo = list(qs)
    while todo:
        left = []
        try:
            for q in todo:
                v = one(q)
                if v is None: left.append(q); continue
                got[q] = v
                if len(got) % 40 == 0: print(f"  검색어 {len(got)}/{len(qs)} · 호출 {CALLS['blog']} · {int(time.time() - t0)}초", flush=True)
        except Blocked:
            left += [x for x in todo if x not in got and x not in left]
        if not left: break
        pauses += 1; RUN['pauses'] = pauses
        if pauses > PAUSE_MAX:
            raise SystemExit(f"블로그 검색이 막힘 (호출 {CALLS['blog']}, 못 받은 검색어 {len(left)}개) — 저장하지 않고 끝냄")
        print(f"  블로그 검색이 막힘 — {PAUSE}초 쉬고 못 받은 검색어 {len(left)}개를 이어 받음 ({pauses}번째)", flush=True)
        time.sleep(PAUSE); _streak[0] = 0
        todo = left

    empty = sum(1 for q in qs if not got[q]['n30']); split = sum(1 for q in qs if got[q]['n30'] >= CAP)
    nposts = sum(len(got[q]['posts']) for q in qs)
    print(f"검색어 {len(qs)}개 · 하루씩 나눠 센 검색어 {split}개 · 30일 글이 없는 검색어 {empty}개 · 받은 글 {nposts}건 · 쉬었다 이어 받은 횟수 {pauses}", flush=True)
    if not limit and sum(got[q]['n30'] for q in qs) < 1000:
        raise SystemExit("블로그 검색이 비어 옴 — 저장하지 않고 끝냄")
    found = {}
    for q in qs:
        for u, text in got[q]['posts'].items():
            if u not in found: found[u] = nm.find(text)

    rows = []
    for g in groups:
        posts = set(); n30 = n7 = 0; cap = False
        for q in g['q']:
            v = got[q]; n30 += v['n30']; n7 += v['n7']; cap = cap or v['cap']; posts |= set(v['posts'])
        cnt = {}
        for u in posts:
            for n in found[u]: cnt[n] = cnt.get(n, 0) + 1
        st = sorted(({'code': c, 'n': cnt.get(name, 0)} for c, name in g['stocks'].items()), key=lambda x: (-x['n'], x['code']))
        rows.append({'name': g['name'], 'members': g['members'], 'q': g['q'], 'n30': n30, 'n7': n7, 'cap': cap, 'posts': len(posts),
                     'stocks': st, 'nStocks': len(st), 'nPost': sum(1 for s in st if s['n'] > 0)})
    rows.sort(key=lambda r: (-r['n30'], -r['n7'], r['name']))
    for i, r in enumerate(rows, 1): r['rank'] = i

    secs = int(time.time() - t0)
    stamp = _dt.datetime.now(_KST).strftime("%Y-%m-%d %H:%M")
    doc = {'date': day, 'updatedAt': stamp, 'src': SRC, 'themes': rows,
           'counts': {'naverThemes': len(themes), 'themes': len(rows), 'merged': sum(len(r['members']) for r in rows if len(r['members']) > 1),
                      'queries': len(qs), 'split': split, 'empty': empty, 'posts': nposts, 'capped': sum(1 for r in rows if r['cap']),
                      'blogCalls': CALLS['blog'], 'blogRetry': CALLS['retry'], 'blogFail': CALLS['fail'], 'pauses': pauses, 'naverCalls': CALLS['naver'], 'secs': secs,
                      'noMembers': nomem, 'pairs': sum(r['nStocks'] for r in rows), 'pairsInPost': sum(r['nPost'] for r in rows),
                      'stocks': len({s['code'] for r in rows for s in r['stocks']}), 'zero': sum(1 for r in rows if r['n30'] == 0)}}
    st = T.FileStore(dry) if dry else T.FireStore()
    dates = st.all('theme_meta').get('dates', {}).get('list', [])
    # 새 테마: 바로 앞 갱신본(앞 날짜 문서)에 이름이 없던 네이버 테마로만 이뤄진 테마
    pday = max([d for d in dates if d < day], default=None); prev = None
    if pday:
        if hasattr(st, 'db'):
            s = st.db.collection('theme_weeks').document(pday).get(); prev = s.to_dict() if s.exists else None
        else:
            prev = st.all('theme_weeks').get(pday)
    old = {m for t in ((prev or {}).get('themes') or []) for m in ([t.get('name')] + (t.get('members') or []))}
    for r in rows: r['new'] = bool(old) and not any(m in old for m in r['members'])
    doc['prevDate'] = pday if prev else None
    doc['newThemes'] = [r['name'] for r in rows if r['new']]
    doc['counts']['newThemes'] = len(doc['newThemes'])
    st.put('theme_weeks', day, doc)
    dates = sorted(set(dates + [day]))
    st.put('theme_meta', 'dates', {'list': dates})
    st.put('theme_meta', 'state', {'updatedAt': stamp, 'lastDate': dates[-1]})
    st.close()
    RUN['saved'] = True
    c = doc['counts']
    print(f"  앞 갱신본 {doc['prevDate'] or '없음'} 에 없던 테마 {c['newThemes']}개", flush=True)
    print(f"{day} 저장: 네이버 테마 {c['naverThemes']} → 합친 뒤 {c['themes']} (합쳐진 테마 {c['merged']}) / 테마–종목 짝 {c['pairs']} (종목 {c['stocks']}), 그중 글에 나온 짝 {c['pairsInPost']} / 30일 글이 없는 테마 {c['zero']} / 하루 한도에 걸린 날이 있는 테마 {c['capped']}", flush=True)
    print(f"  호출: 블로그 검색 {c['blogCalls']} (다시 부름 {c['blogRetry']}, 쉬었다 이어 받음 {c['pauses']}번) · 네이버 테마·종목 목록 {c['naverCalls']} / {secs}초 / 출처 {SRC}", flush=True)
    print("  순위 상위 30 (테마 · 30일 글 수 · 7일 글 수 · 종목 수 · 글에 나온 종목 수)", flush=True)
    for r in rows[:30]: print(f"   {r['rank']:>2}. {r['name']} · {r['n30']}{' 이상' if r['cap'] else ''} · {r['n7']} · {r['nStocks']} · {r['nPost']}", flush=True)


if __name__ == "__main__":
    main()
