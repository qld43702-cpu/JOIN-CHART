# -*- coding: utf-8 -*-
"""
JOIN-CHART 주간 테마 — 일요일에 한 번, GitHub Actions(theme.yml) 에서 실행.
관리자 화면 "녹색선 만남"에 붙일 테마 순위와 테마별 종목을 쌓는다. 회원이 보는 사이트와 다른 메뉴는 건드리지 않는다.
열쇠가 필요 없다(공개 주소만 읽는다).

  python theme.py                  Firestore 에 쌓는다 (환경변수 FIREBASE_SERVICE_ACCOUNT_JSON)
  python theme.py --dry 파일.json   Firestore 대신 파일에 쌓는다 (시험용)
  python theme.py --limit 20       앞의 테마 20개만 (시험용)

후보: 네이버 테마 이름 전부 (m.stock.naver.com/api/stocks/theme).
검색어: 이름에서 괄호 설명을 뺀 말 + " 관련주". 이름이 "/" 로 나뉘면 각각 검색해 합친다(같은 기사는 한 번만 센다).
기사: 구글 뉴스 검색 피드(RSS, 한국어 · 한국 지역). 한 번에 주는 기사 수에 한도가 있어 30일 기사 수를 그대로 셀 수 없다.
    그래서 검색어마다 ① 최근 30일 ② 최근 7일 을 받고, ②가 DENSE 건 이상이면 ③ 지난 7일을 이틀 창으로 하루씩 밀며 더 받는다.
    받은 기사를 모두 합쳐(같은 기사 한 번) 작성일이 최근 30일 안인 것만 쓴다.
순위: 하루 기사 건수 = 작성일(한국 날짜)이 어제까지 7일 안인 기사 수 ÷ 7. 큰 순. 같으면 30일 안 기사 수가 많은 순.
종목 편성: 그 테마로 받은 기사 제목(매체 이름은 뗀다)에 종목명이 나온 기사 수를 센다. MINART 건 이상의 기사에 나온 종목이 그 테마의 종목.
    종목명은 긴 이름부터 맞춘다(짧은 이름이 긴 이름의 일부로 잡히지 않게). 이름 앞 글자가 한글·영문·숫자면 낱말 중간이라 보고 세지 않는다.
    빼는 이름: 두 글자 이하, 영문·숫자만으로 된 세 글자 이하, 검색어(괄호 설명을 뺀 테마 이름)에 들어 있는 이름,
               그리고 흔한 낱말 — 종목과 상관없는 일반 기사 제목에 PLAIN_MIN 건 이상 나오고, 거기서 나오는 비율이 테마 기사에서 나오는 비율의 PLAIN_X 배 이상인 이름.
    "증권"으로 끝나는 이름은 기사에 의견을 낸 곳으로 자주 나오므로, 검색어에 "증권"이 든 테마에서만 센다.
피드가 막히거나 비어 오면 저장하지 않고 끝낸다(지난주 것이 그대로 쓰인다).
저장(Firestore): theme_weeks/{YYYYMMDD} / theme_meta/dates · state.
기록(log)에는 건수만 찍는다 — 종목명·종목코드는 찍지 않는다.
"""
import sys, re, json, time, html
import urllib.request, urllib.parse, urllib.error
import datetime as _dt
import email.utils
from concurrent.futures import ThreadPoolExecutor

import track as T
import green as G
import morning as MO

_KST = T._KST
DAYS = 30             # 쓰는 기사: 작성일이 최근 30일 안
RATE_DAYS = 7         # 하루 건수를 내는 날 수 (어제까지)
DENSE = 30            # 최근 7일 피드가 이 건수 이상이면 하루씩 더 받는다
MINART = 3            # 종목 편성: 이 건수 이상의 기사에 나온 종목
GAP = 0.45            # 피드 요청 사이 쉬는 초
SRC = "구글 뉴스 검색 피드(RSS)"
GBASE = "https://news.google.com/rss/search?hl=ko&gl=KR&ceid=KR:ko&q="
NTHEME = "https://m.stock.naver.com/api/stocks/theme"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}

CALLS = {'feed': 0, 'retry': 0, 'fail': 0, 'naver': 0}
_last = [0.0]; _streak = [0]


class Blocked(Exception): pass


def feed(q):
    """구글 뉴스 검색 피드 한 번. 돌려주는 값: [(기사 id, 작성 시각(KST), 제목)] — 받지 못하면 None"""
    url = GBASE + urllib.parse.quote(q)
    for attempt in range(5):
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
            time.sleep((3, 8, 20, 40, 60)[attempt])
    CALLS['fail'] += 1; _streak[0] += 1
    if _streak[0] >= 6: raise Blocked()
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


def queries(name):
    """테마 이름 → 검색어들. 괄호 설명을 빼고, "/" 로 나눠 각각에 " 관련주" 를 붙인다."""
    s = re.sub(r"\([^)]*\)?", " ", name)
    out = []
    for p in s.split("/"):
        p = re.sub(r"\s+", " ", p).strip(" ·,-")
        if p and (p + " 관련주") not in out: out.append(p + " 관련주")
    return out


# ───────────── 종목명 맞추기 ─────────────
_WORD = re.compile(r"[0-9A-Za-z가-힣]")
_ASCII = re.compile(r"[0-9A-Za-z]")


class Names:
    def __init__(self, names, skip):
        """names = {종목명: 종목코드}, skip = 빼는 이름들"""
        self.by = {}
        for n in names:
            if n in skip: continue
            self.by.setdefault(n[0], []).append(n)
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


def auto_skip(names, themes):
    """규칙으로 빼는 이름: (이름, 까닭)"""
    words = " ".join(q for t in themes for q in queries(t['name']))
    out = {}
    for n in names:
        if len(n) <= 2: out[n] = '두 글자 이하'
        elif len(n) <= 3 and re.fullmatch(r"[0-9A-Za-z&.\- ]+", n): out[n] = '영문·숫자 세 글자 이하'
        elif n in words: out[n] = '검색어에 든 말'
    return out


# 종목과 상관없는 일반 기사를 받는 검색어 (종목명이 여기서 테마 기사만큼 자주 나오면 흔한 낱말로 본다)
PLAIN = ("날씨", "교통", "요리", "육아", "교육", "사건 사고", "지역 축제", "생활 정보", "문화 행사", "스포츠", "연예", "종교", "군대", "학교", "동네")
PLAIN_MIN = 5         # 일반 기사 이만큼 이상에 나오고
PLAIN_X = 2           # 나오는 비율이 테마 기사에서의 이 배수 이상이면 흔한 낱말


def plain_counts(nm):
    """"관련주"를 붙이지 않은 일반 기사 제목에 종목명이 나온 기사 수. ({이름: 건수}, 본 기사 수)"""
    seen = {}; cnt = {}
    for q in PLAIN:
        for w in ("when:7d", "when:30d"):
            for gid, when, title in (feed(f"{q} {w}") or []):
                if gid in seen: continue
                seen[gid] = 1
                for n in nm.find(title): cnt[n] = cnt.get(n, 0) + 1
    return cnt, len(seen)


def main():
    a = sys.argv[1:]
    dry = a[a.index("--dry") + 1] if "--dry" in a else None
    limit = int(a[a.index("--limit") + 1]) if "--limit" in a else 0
    t0 = time.time()
    now = _dt.datetime.now(_KST); today = now.date(); day = now.strftime("%Y%m%d")

    themes = naver_themes()
    if not themes or len(themes) < 50: raise SystemExit("네이버 테마 목록을 받지 못함 — 저장하지 않고 끝냄")
    if limit: themes = themes[:limit]
    stocks = {}
    for mk in ("코스피", "코스닥"):
        lst = MO.naver_now(mk); CALLS['naver'] += len(lst) // 100 + 1
        for x in lst:
            if G.keep(x) and x['name']: stocks.setdefault(x['name'].strip(), x['code'])
    if len(stocks) < 1500: raise SystemExit("종목 목록을 받지 못함 — 저장하지 않고 끝냄")
    skip = auto_skip(stocks, themes)
    print(f"테마 {len(themes)}개 / 종목명 {len(stocks)}개 / 규칙으로 뺀 이름 {len(skip)}개", flush=True)

    try:
        nm = Names(stocks, skip)
        pcnt, nplain = plain_counts(nm)

        qs = []
        for t in themes:
            t['q'] = queries(t['name'])
            for q in t['q']:
                if q not in qs: qs.append(q)
        lo = today - _dt.timedelta(days=DAYS)
        art = {}; dense = 0; empty = 0
        for i, q in enumerate(qs):
            got = {}
            r7 = feed(q + " when:7d"); r30 = feed(q + f" when:{DAYS}d")
            for r in (r7, r30):
                for gid, when, title in (r or []): got[gid] = (when, title)
            if r7 and len(r7) >= DENSE:
                dense += 1
                for k in range(0, RATE_DAYS + 1):
                    d = today - _dt.timedelta(days=k)
                    for gid, when, title in (feed(f"{q} after:{d - _dt.timedelta(days=1)} before:{d + _dt.timedelta(days=1)}") or []): got[gid] = (when, title)
            art[q] = {g: v for g, v in got.items() if lo <= v[0].date() <= today}
            if not art[q]: empty += 1
            if i % 40 == 0: print(f"  검색어 {i}/{len(qs)} · 호출 {CALLS['feed']} · {int(time.time() - t0)}초", flush=True)
    except Blocked:
        raise SystemExit(f"뉴스 피드가 막힘 (호출 {CALLS['feed']}, 실패 {CALLS['fail']}) — 저장하지 않고 끝냄")

    total = len({g for q in art for g in art[q]})
    print(f"검색어 {len(qs)}개 · 하루씩 더 받은 검색어 {dense}개 · 기사가 없는 검색어 {empty}개 · 기사 {total}건(겹치지 않게) · 실패 {CALLS['fail']}", flush=True)
    if CALLS['fail'] > len(qs) * 0.05 or empty > len(qs) * 0.5 or total < len(qs) * 3:
        raise SystemExit("뉴스 피드가 비어 오거나 실패가 많음 — 저장하지 않고 끝냄")

    # 흔한 낱말: 일반 기사에서 나오는 비율이 테마 기사에서 나오는 비율보다 높거나 같은 이름
    uniq = {}
    for q in art: uniq.update(art[q])
    found = {g: nm.find(v[1]) for g, v in uniq.items()}
    scnt = {}
    for names in found.values():
        for n in names: scnt[n] = scnt.get(n, 0) + 1
    for n, c in pcnt.items():
        if c >= PLAIN_MIN and c / max(1, nplain) >= PLAIN_X * scnt.get(n, 0) / max(1, len(uniq)): skip[n] = '흔한 낱말'
    print(f"일반 기사 {nplain}건과 견줘 흔한 낱말로 본 이름 {sum(1 for w in skip.values() if w == '흔한 낱말')}개", flush=True)

    r_lo = today - _dt.timedelta(days=RATE_DAYS); r_hi = today - _dt.timedelta(days=1)
    rows = []
    for t in themes:
        u = {}
        for q in t['q']: u.update(art.get(q) or {})
        n7 = sum(1 for when, _ in u.values() if r_lo <= when.date() <= r_hi)
        cnt = {}; broker = any("증권" in q for q in t['q'])
        for g in u:
            for n in found[g]:
                if n in skip or (n.endswith("증권") and not broker): continue
                cnt[n] = cnt.get(n, 0) + 1
        st = sorted(([n, c] for n, c in cnt.items() if c >= MINART), key=lambda x: (-x[1], x[0]))
        rows.append({'no': t['no'], 'name': t['name'], 'q': t['q'], 'perDay': round(n7 / RATE_DAYS, 2), 'n7': n7, 'n30': len(u),
                     'stocks': [{'code': stocks[n], 'name': n, 'n': c} for n, c in st]})
    rows.sort(key=lambda r: (-r['perDay'], -r['n30'], r['name']))
    for i, r in enumerate(rows, 1): r['rank'] = i

    secs = int(time.time() - t0)
    stamp = _dt.datetime.now(_KST).strftime("%Y-%m-%d %H:%M")
    byq = {}
    for t in themes: byq.setdefault(" + ".join(t['q']), []).append(t['name'])
    doc = {'date': day, 'updatedAt': stamp, 'src': SRC, 'themes': rows,
           'skipped': sorted([{'name': n, 'why': w} for n, w in skip.items() if w != '두 글자 이하'], key=lambda x: (x['why'], x['name'])),
           'counts': {'themes': len(rows), 'queries': len(qs), 'dense': dense, 'empty': empty, 'articles': total,
                      'feedCalls': CALLS['feed'], 'feedRetry': CALLS['retry'], 'feedFail': CALLS['fail'], 'naverCalls': CALLS['naver'], 'secs': secs,
                      'withStocks': sum(1 for r in rows if r['stocks']), 'pairs': sum(len(r['stocks']) for r in rows),
                      'stocks': len({s['code'] for r in rows for s in r['stocks']}),
                      'skipShort': sum(1 for w in skip.values() if w == '두 글자 이하'), 'skipOther': sum(1 for w in skip.values() if w != '두 글자 이하'),
                      'sameQuery': sum(len(v) for v in byq.values() if len(v) > 1)}}
    st = T.FileStore(dry) if dry else T.FireStore()
    dates = st.all('theme_meta').get('dates', {}).get('list', [])
    st.put('theme_weeks', day, doc)
    dates = sorted(set(dates + [day]))
    st.put('theme_meta', 'dates', {'list': dates})
    st.put('theme_meta', 'state', {'updatedAt': stamp, 'lastDate': dates[-1]})
    st.close()
    c = doc['counts']
    print(f"{day} 저장: 테마 {c['themes']} / 종목이 붙은 테마 {c['withStocks']} / 테마–종목 짝 {c['pairs']} (종목 {c['stocks']}) / 같은 검색어가 된 테마 {c['sameQuery']}", flush=True)
    print(f"  호출: 뉴스 피드 {c['feedCalls']} (다시 부름 {c['feedRetry']}, 끝내 실패 {c['feedFail']}) · 네이버 {c['naverCalls']} / {secs}초 / 출처 {SRC}", flush=True)
    print(f"  뺀 이름: 두 글자 이하 {c['skipShort']} · 그 밖 {c['skipOther']}", flush=True)
    print("  순위 상위 30 (테마 · 하루 건수 · 7일 · 30일 · 종목 수)", flush=True)
    for r in rows[:30]: print(f"   {r['rank']:>2}. {r['name']} · {r['perDay']} · {r['n7']} · {r['n30']} · {len(r['stocks'])}", flush=True)


if __name__ == "__main__":
    main()
