# -*- coding: utf-8 -*-
"""
JOIN-CHART 주간 테마 — 일요일에 한 번, GitHub Actions(theme.yml) 에서 실행.
관리자 화면 "녹색선 만남"에 붙일 테마 순위와 테마별 종목을 쌓는다. 회원이 보는 사이트와 다른 메뉴는 건드리지 않는다.
열쇠가 필요 없다(공개 주소만 읽는다).

  python theme.py                  Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON)
  python theme.py --dry 파일.json   Firestore 대신 파일에 쌓는다 (시험용)
  python theme.py --limit 20       앞의 테마 20개만 (시험용)
  python theme.py --src bing       구글을 건너뛰고 빙 뉴스 피드로 받는다 (시험용)
  python theme.py --queries 파일    검색어 목록만 파일로 남기고 끝낸다 (테마 이름 → 검색어. 뉴스는 받지 않음)

후보: 네이버 테마 이름 전부 (m.stock.naver.com/api/stocks/theme).
검색어 (queries): 이름에서 괄호 설명을 빼고 "/" 로 나눈 조각마다 " 관련주" 를 붙인다.
    뒤 조각이 한 낱말이면 첫 조각의 앞말을 이어 붙인다 ("반도체 재료/부품" → "반도체 재료", "반도체 부품").
    앞말을 이어 붙일 수 없어 홀로 남는 두 글자 이하 한 낱말 조각은 검색하지 않고 나머지 조각만 쓴다 (모든 조각이 그렇다면 그대로 둔다).
    검색은 정확한 구절로 한다 — 검색어를 따옴표로 묶어, "○○ 관련주" 가 붙어서 나온 기사만 받는다.
같은 테마 합치기: 검색어가 같아지는 테마들은 하나로 합친다. 이름은 가장 짧은 테마 이름, 종목은 합친 테마들의 구성을 모두 합친 것.
기사: 구글 뉴스 검색 피드(RSS, 한국어 · 한국 지역). 한 번에 주는 기사 수에 한도가 있어 30일 기사 수를 그대로 셀 수 없다.
    그래서 검색어마다 ① 최근 30일 ② 최근 7일 을 받고, ②가 DENSE 건 이상이면 ③ 지난 7일을 이틀 창으로 하루씩 밀며 더 받는다.
    받은 기사를 모두 합쳐(같은 기사 한 번) 작성일이 최근 30일 안인 것만 쓴다.
순위: 하루 기사 건수 = 작성일(한국 날짜)이 어제까지 7일 안인 기사 수 ÷ 7. 큰 순. 같으면 30일 안 기사 수가 많은 순.
종목 편성: 테마의 종목 = 네이버 테마 구성(그 테마에 든 종목). 네이버 구성에 없는 종목은 기사에 여러 번 나와도 넣지 않는다.
    종목마다 그 테마로 받은 기사 제목(매체 이름은 뗀다)에 종목명이 나온 기사 수(n)를 같이 쌓는다(안 나왔으면 0).
    종목명은 전체 종목 이름 가운데 긴 이름부터 맞춘다(짧은 이름이 긴 이름의 일부로 잡히지 않게). 이름 앞 글자가 한글·영문·숫자면 낱말 중간이라 보고 세지 않는다.
피드가 막히면(연속 실패) PAUSE 초 쉬었다가 못 받은 검색어부터 이어 받는다(PAUSE_MAX 번까지).
    그래도 구글에서 못 받은 검색어가 남으면, 받은 것을 버리고 빙 뉴스 검색 피드(RSS, 열쇠 없음)로 처음부터 다시 받는다 — 두 출처를 섞어 순위를 내지 않는다.
    빙: 검색어마다 최근 1주 를 쪽을 넘기며(한 쪽 10건, BING_PAGES 쪽까지) 받고 최근 1달 을 두 쪽 받는다. 종목명은 제목과 요약에서 찾는다.
    빙도 막히면 저장하지 않고 끝낸다(지난주 것이 그대로 쓰인다). 무엇으로 받았는지는 src 에 적는다.
저장(Firestore): theme_weeks/{YYYYMMDD} / theme_meta/dates · state.
기록(log)에는 건수만 찍는다 — 종목명·종목코드는 찍지 않는다.
"""
import sys, re, json, time, html
import urllib.request, urllib.parse, urllib.error
import datetime as _dt
import email.utils
from concurrent.futures import ThreadPoolExecutor

import track as T
import morning as MO

_KST = T._KST
DAYS = 30             # 쓰는 기사: 작성일이 최근 30일 안
RATE_DAYS = 7         # 하루 건수를 내는 날 수 (어제까지)
DENSE = 30            # 최근 7일 피드가 이 건수 이상이면 하루씩 더 받는다
GAP = 0.6             # 피드 요청 사이 쉬는 초
PAUSE = 300           # 피드가 막혔을 때 쉬는 초
PAUSE_MAX = 2         # 쉬었다 이어 받기를 되풀이하는 횟수
BING_PAGES = 10       # 빙: 최근 1주 를 넘겨 받는 쪽 수 (한 쪽 10건)
SRC = "구글 뉴스 검색 피드(RSS)"
SRC_BING = "빙 뉴스 검색 피드(RSS)"
BBASE = "https://www.bing.com/news/search?format=rss&setlang=ko&cc=KR&mkt=ko-KR&q="
GBASE = "https://news.google.com/rss/search?hl=ko&gl=KR&ceid=KR:ko&q="
NTHEME = "https://m.stock.naver.com/api/stocks/theme"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}

CALLS = {'feed': 0, 'retry': 0, 'fail': 0, 'naver': 0}
_last = [0.0]; _streak = [0]


class Blocked(Exception): pass


def feed(q):
    """구글 뉴스 검색 피드 한 번. 돌려주는 값: [(기사 id, 작성 시각(KST), 제목)] — 받지 못하면 None"""
    url = GBASE + urllib.parse.quote(q)
    for attempt in range(3):
        wait = GAP - (time.time() - _last[0])
        if wait > 0: time.sleep(wait)
        _last[0] = time.time(); CALLS['feed'] += 1
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
                txt = r.read().decode("utf-8", "replace")
            if "<rss" not in txt[:600]: raise ValueError("rss 아님")
            out = []
            for it in re.findall(r"<item>(.*?)</item>", txt, re.S):
                g = re.search(r"<guid[^>]*>(.*?)</guid>", it, re.S); p = re.search(r"<pubDate>(.*?)</pubDate>", it, re.S)
                t = re.search(r"<title>(.*?)</title>", it, re.S); s = re.search(r"<source[^>]*>(.*?)</source>", it, re.S)
                if not (g and p and t): continue
                try: when = email.utils.parsedate_to_datetime(p.group(1)).astimezone(_KST)
                except Exception: continue
                title = html.unescape(t.group(1)).strip(); src = html.unescape(s.group(1)).strip() if s else ''
                if src and title.endswith(" - " + src): title = title[:-(len(src) + 3)]
                else: title = re.sub(r"\s+-\s+[^-]{1,30}$", "", title)
                out.append((g.group(1).strip(), when, title))
            _streak[0] = 0
            return out
        except Exception:
            CALLS['retry'] += 1
            time.sleep((3, 8, 20)[attempt])
    CALLS['fail'] += 1; _streak[0] += 1
    if _streak[0] >= 3: raise Blocked()
    return None


def bing(q, interval, first):
    """빙 뉴스 검색 피드 한 쪽. interval: '8' = 최근 1주, '9' = 최근 1달. [(기사 id, 작성 시각(KST), 제목 + 요약)] — 받지 못하면 None"""
    url = BBASE + urllib.parse.quote(q) + "&qft=" + urllib.parse.quote(f'interval="{interval}"') + (f"&first={first}" if first > 1 else "")
    for attempt in range(3):
        wait = GAP - (time.time() - _last[0])
        if wait > 0: time.sleep(wait)
        _last[0] = time.time(); CALLS['feed'] += 1
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
                txt = r.read().decode("utf-8", "replace")
            if "<rss" not in txt[:600]: raise ValueError("rss 아님")
            out = []
            for it in re.findall(r"<item>(.*?)</item>", txt, re.S):
                t = re.search(r"<title>(.*?)</title>", it, re.S); p = re.search(r"<pubDate>(.*?)</pubDate>", it, re.S)
                l = re.search(r"<link>(.*?)</link>", it, re.S); d = re.search(r"<description>(.*?)</description>", it, re.S)
                if not (t and p): continue
                try: when = email.utils.parsedate_to_datetime(p.group(1)).astimezone(_KST)
                except Exception: continue
                title = html.unescape(t.group(1)).strip()
                m = re.search(r"[?&]url=([^&]+)", html.unescape(l.group(1))) if l else None
                gid = urllib.parse.unquote(m.group(1)) if m else title
                out.append((gid, when, title + " " + re.sub(r"<[^>]+>", " ", html.unescape(d.group(1))) if d else title))
            _streak[0] = 0
            return out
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
    return [p + " 관련주" for p in out]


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
        """제목에 나온 종목명들(겹치지 않게, 긴 이름 먼저)"""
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


def main():
    a = sys.argv[1:]
    dry = a[a.index("--dry") + 1] if "--dry" in a else None
    limit = int(a[a.index("--limit") + 1]) if "--limit" in a else 0
    qfile = a[a.index("--queries") + 1] if "--queries" in a else None
    t0 = time.time()
    now = _dt.datetime.now(_KST); today = now.date(); day = now.strftime("%Y%m%d")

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

    lo = today - _dt.timedelta(days=DAYS)

    def one_google(q):
        """검색어 하나. 한 번이라도 못 받으면 None (그 검색어는 나중에 처음부터 다시 받는다)"""
        got = {}; ph = '"' + q + '"'                        # 정확한 구절
        r7 = feed(ph + " when:7d"); r30 = feed(ph + f" when:{DAYS}d")
        if r7 is None or r30 is None: return None
        rs = [r7, r30]
        if len(r7) >= DENSE:
            for k in range(0, RATE_DAYS + 1):
                d = today - _dt.timedelta(days=k)
                r = feed(f"{ph} after:{d - _dt.timedelta(days=1)} before:{d + _dt.timedelta(days=1)}")
                if r is None: return None
                rs.append(r)
        for r in rs:
            for gid, when, title in r: got[gid] = (when, title)
        return {g: v for g, v in got.items() if lo <= v[0].date() <= today}, len(r7) >= DENSE

    def one_bing(q):
        got = {}; ph = '"' + q + '"'; pages = 0
        for iv, maxp in (('8', BING_PAGES), ('9', 2)):
            for k in range(maxp):
                r = bing(ph, iv, 1 + 10 * k)
                if r is None: return None
                new = [x for x in r if x[0] not in got]
                for gid, when, text in r: got[gid] = (when, text)
                if iv == '8': pages += 1
                if len(r) < 10 or not new: break
        return {g: v for g, v in got.items() if lo <= v[0].date() <= today}, pages > 3

    def collect(one, max_pause):
        """모든 검색어를 받는다. 돌려주는 값: (기사들, 하루씩·여러 쪽 더 받은 검색어 수, 쉰 횟수) — 끝내 못 받으면 None"""
        art = {}; dense = 0; pauses = 0; todo = list(qs); _streak[0] = 0
        while todo:
            left = []
            try:
                for q in todo:
                    v = one(q)
                    if v is None: left.append(q); continue
                    art[q] = v[0]; dense += 1 if v[1] else 0
                    if len(art) % 40 == 0: print(f"  검색어 {len(art)}/{len(qs)} · 호출 {CALLS['feed']} · {int(time.time() - t0)}초", flush=True)
            except Blocked:
                left += [x for x in todo if x not in art and x not in left]
            if not left: break
            pauses += 1
            if pauses > max_pause:
                print(f"  피드가 막힘 — 못 받은 검색어 {len(left)}개 (호출 {CALLS['feed']})", flush=True); return None
            print(f"  피드가 막힘 — {PAUSE}초 쉬고 못 받은 검색어 {len(left)}개를 이어 받음 ({pauses}번째)", flush=True)
            time.sleep(PAUSE); _streak[0] = 0
            todo = left
        return art, dense, pauses

    src = SRC; got = None
    if "--src" not in a or a[a.index("--src") + 1] != "bing":
        got = collect(one_google, PAUSE_MAX)
    if got is None:
        src = SRC_BING
        print(f"  {SRC_BING} 로 처음부터 다시 받음", flush=True)
        got = collect(one_bing, 1)
    if got is None: raise SystemExit("뉴스 피드가 모두 막힘 — 저장하지 않고 끝냄")
    art, dense, pauses = got
    empty = sum(1 for q in qs if not art[q])

    uniq = {}
    for q in art: uniq.update(art[q])
    print(f"검색어 {len(qs)}개 · 하루씩 더 받은 검색어 {dense}개 · 기사가 없는 검색어 {empty}개 · 기사 {len(uniq)}건(겹치지 않게) · 쉬었다 이어 받은 횟수 {pauses}", flush=True)
    if not limit and len(uniq) < 200:
        raise SystemExit("뉴스 피드가 비어 옴 — 저장하지 않고 끝냄")
    found = {g: nm.find(v[1]) for g, v in uniq.items()}

    r_lo = today - _dt.timedelta(days=RATE_DAYS); r_hi = today - _dt.timedelta(days=1)
    rows = []
    for g in groups:
        u = {}
        for q in g['q']: u.update(art.get(q) or {})
        n7 = sum(1 for when, _ in u.values() if r_lo <= when.date() <= r_hi)
        cnt = {}
        for gid in u:
            for n in found[gid]: cnt[n] = cnt.get(n, 0) + 1
        st = sorted(({'code': c, 'n': cnt.get(name, 0)} for c, name in g['stocks'].items()), key=lambda x: (-x['n'], x['code']))
        rows.append({'name': g['name'], 'members': g['members'], 'q': g['q'], 'perDay': round(n7 / RATE_DAYS, 2), 'n7': n7, 'n30': len(u),
                     'stocks': st, 'nStocks': len(st), 'nArt': sum(1 for s in st if s['n'] > 0)})
    rows.sort(key=lambda r: (-r['perDay'], -r['n30'], r['name']))
    for i, r in enumerate(rows, 1): r['rank'] = i

    secs = int(time.time() - t0)
    stamp = _dt.datetime.now(_KST).strftime("%Y-%m-%d %H:%M")
    doc = {'date': day, 'updatedAt': stamp, 'src': src, 'themes': rows,
           'counts': {'naverThemes': len(themes), 'themes': len(rows), 'merged': sum(len(r['members']) for r in rows if len(r['members']) > 1),
                      'queries': len(qs), 'dense': dense, 'empty': empty, 'articles': len(uniq),
                      'feedCalls': CALLS['feed'], 'feedRetry': CALLS['retry'], 'feedFail': CALLS['fail'], 'pauses': pauses, 'naverCalls': CALLS['naver'], 'secs': secs,
                      'noMembers': nomem, 'pairs': sum(r['nStocks'] for r in rows), 'pairsInArt': sum(r['nArt'] for r in rows),
                      'stocks': len({s['code'] for r in rows for s in r['stocks']}), 'zero': sum(1 for r in rows if r['n30'] == 0)}}
    st = T.FileStore(dry) if dry else T.FireStore()
    dates = st.all('theme_meta').get('dates', {}).get('list', [])
    st.put('theme_weeks', day, doc)
    dates = sorted(set(dates + [day]))
    st.put('theme_meta', 'dates', {'list': dates})
    st.put('theme_meta', 'state', {'updatedAt': stamp, 'lastDate': dates[-1]})
    st.close()
    c = doc['counts']
    print(f"{day} 저장: 네이버 테마 {c['naverThemes']} → 합친 뒤 {c['themes']} (합쳐진 테마 {c['merged']}) / 테마–종목 짝 {c['pairs']} (종목 {c['stocks']}), 그중 기사에 나온 짝 {c['pairsInArt']} / 30일 기사가 없는 테마 {c['zero']}", flush=True)
    print(f"  호출: 뉴스 피드 {c['feedCalls']} (다시 부름 {c['feedRetry']}, 쉬었다 이어 받음 {c['pauses']}번) · 네이버 {c['naverCalls']} / {secs}초 / 출처 {src}", flush=True)
    print("  순위 상위 30 (테마 · 하루 건수 · 7일 · 30일 · 종목 수 · 기사에 나온 종목 수)", flush=True)
    for r in rows[:30]: print(f"   {r['rank']:>2}. {r['name']} · {r['perDay']} · {r['n7']} · {r['n30']} · {r['nStocks']} · {r['nArt']}", flush=True)


if __name__ == "__main__":
    main()
