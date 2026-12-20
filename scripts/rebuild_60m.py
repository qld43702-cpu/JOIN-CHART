# -*- coding: utf-8 -*-
"""
관리자 자료 정리 (2026-12-20 한 번 쓰는 것) — 판정 봉을 15분봉 → 60분봉으로 바꾸면서 쌓인 자료를 맞춘다. GitHub Actions(rebuild60.yml) 에서 손으로 돌린다.

  python scripts/rebuild_60m.py --mode morning   12/14 ~ 12/18 아침 거래량 겹침을 60분봉 기준으로 다시 만든다
  python scripts/rebuild_60m.py --mode m2        12/14 ~ 12/18 m2down · m2up 의 녹색선 겹침 · 위험선 근처 값을 다시 만든다
  python scripts/rebuild_60m.py --mode delete    green · morning · m2down · m2up 의 12/14 이전 저장분을 지우고 날짜 목록·상태 문서를 맞춘다
  --dry 파일.json   Firestore 대신 파일을 읽고 쓴다 (시험용)

차례: 녹색선 아래 종목 다시 쌓기(green.py --date 날짜 --redo, 닷새) → morning → m2 → delete.
      morning · m2 는 그 닷새의 녹색선 문서가 60분봉 기준으로 바뀐 뒤(SINCE 이후에 다시 쌓인 것)에만 돈다.

아침 거래량 겹침: 그날 09:10 · 14:00 시점의 회전율 상위 목록은 저장돼 있지 않아 다시 만들 수 없다.
  → 저장돼 있던 줄(그때 겹쳤던 종목)만 놓고 판정을 60분봉으로 다시 한다.
     녹색선 목록인가 = 그 문서가 본 날짜(greenDate)의 60분봉 기준 기본 조건. 12/11 것은 저장하지 않고 그 자리에서 계산해 본다.
     위험선 목록인가 = 저장돼 있던 값 그대로(추적 리포트는 바뀌지 않았다).
     단기 상태 · 녹색 선 값 · 선까지 % = 그 시각까지 끝난 60분봉 + 저장돼 있던 그때 가격으로 다시 계산(morning.py 의 one 과 같은 방법).
     두 목록 어디에도 안 들게 된 줄은 뺀다. 그때 목록에 없었지만 60분봉 기준으로는 새로 겹쳤을 종목은 찾을 수 없다.
기록(log)에는 건수만 찍는다 — 종목명·종목코드는 찍지 않는다.
"""
import os, sys, time, collections
import datetime as _dt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import track as T
import green as G
import morning as M

KEEP_FROM = "20261214"       # 이 날짜부터 남긴다
KEEP_TO = "20261218"
SINCE = "2026-12-20"         # 녹색선 문서의 updatedAt 이 이 날짜 이후여야 60분봉 기준으로 다시 쌓인 것
_KST = T._KST


def base_set(st_docs, date):
    d = st_docs.get(date)
    if not d: raise SystemExit(f"녹색선 문서가 없음: {date}")
    if (d.get('updatedAt') or '') < SINCE: raise SystemExit(f"{date} 녹색선 문서가 아직 60분봉 기준으로 다시 쌓이지 않음 — 끝냄")
    return {r.get('code') for r in (d.get('rows') or []) if r.get('base')}


def do_morning(st, fetch=None):
    S = T.load_site()
    if fetch is None: fetch = G.load_ls()
    greens = st.all('green_days'); docs = st.all('morning_days')
    todo = sorted(k for k, d in docs.items() if KEEP_FROM <= (d.get('date') or '') <= KEEP_TO)
    bars = {}                                             # 종목마다 한 번만 받는다
    def get(code):
        if code not in bars: bars[code] = fetch(code)
        return bars[code]
    gsets = {}                                            # greenDate → 기본 조건인 종목 (저장된 60분봉 기준 문서에서)
    old = {}                                              # 12/14 이전 greenDate: 그 자리에서 계산 (저장하지 않음)
    def in_green(r, gdate):
        if gdate >= KEEP_FROM:
            if gdate not in gsets: gsets[gdate] = base_set(greens, gdate)
            return r['code'] in gsets[gdate]
        k = (gdate, r['code'])
        if k not in old:
            b = [x for x in (get(r['code']) or []) if x['d'] <= gdate]
            close = b[-1]['c'] if b and b[-1]['d'] == gdate else None
            g, _ = G.calc(S, {'code': r['code'], 'name': r['name'], 'market': r['market'], 'vol': r.get('vol') or 0, 'volRank': r.get('volRank')}, b, close, gdate)
            old[k] = bool(g and g['base'])
        return old[k]
    t0 = time.time()
    for k in todo:
        d = docs[k]; day = d['date']; slot = d.get('slot') or '0910'
        cut = (d.get('fetchedAt') or '')[11:19].replace(":", "")
        if len(cut) != 6: raise SystemExit(f"{k}: 받은 시각이 없음 — 끝냄")
        was = collections.Counter(r.get('lists') for r in d.get('rows') or [])
        rows = []; nofetch = 0
        for r in d.get('rows') or []:
            ing = in_green(r, d.get('greenDate') or '')
            inr = r.get('lists') in (M.L_RISK, M.L_BOTH)
            if not (ing or inr): continue
            r = dict(r); price = r.get('price')
            r['lists'] = M.L_BOTH if (ing and inr) else (M.L_GREEN if ing else M.L_RISK)
            r['stateShort'] = ''; r['line'] = None; r['upPct'] = None
            src = get(r['code'])
            if src is None: nofetch += 1
            if price and price > 0:
                # 그 시각까지 끝난 60분봉(LS 의 봉 시각 = 봉이 끝나는 시각) + 그때 가격 (morning.py 의 one 과 같은 방법)
                b = M.with_today([x for x in (src or []) if x['d'] < day or (x['d'] == day and x['t'] <= cut)], day, price, True)
                if b and len(b) >= 15:
                    try:
                        dd = S['build_drawings'](b, kr=True)
                        r['stateShort'] = '하방' if T.zig_down([float(x['c']) for x in dd['chart']], M.THR_S) else '상방'
                    except Exception:
                        pass
                    if ing:
                        g, _ = G.calc(S, {'code': r['code'], 'name': r['name'], 'market': r['market'], 'vol': r.get('vol') or 0, 'volRank': r.get('volRank')}, b, price, day)
                        if g: r['line'] = g['line']; r['upPct'] = g['upPct']
            rows.append(r)
        if nofetch: raise SystemExit(f"{k}: 60분봉을 받지 못한 종목 {nofetch}개 — 저장하지 않고 끝냄")
        c = dict(d.get('counts') or {})
        c.pop('oldTotal', None)                            # 그때의 거래량 상위 목록이 없어 다시 셀 수 없다
        c.update({'green': sum(1 for r in rows if r['lists'] == M.L_GREEN), 'risk': sum(1 for r in rows if r['lists'] == M.L_RISK),
                  'both': sum(1 for r in rows if r['lists'] == M.L_BOTH), 'total': len(rows)})
        d['counts'] = c; d['rows'] = rows
        st.put('morning_days', k, d)
        print(f"아침 {day} {slot}: 전(15분봉) {sum(was.values())}줄 (녹색선 {was[M.L_GREEN]}, 위험선 {was[M.L_RISK]}, 둘 다 {was[M.L_BOTH]})"
              f" → 60분봉 {c['total']}줄 (녹색선 {c['green']}, 위험선 {c['risk']}, 둘 다 {c['both']})"
              f" / 선 값 있음 {sum(1 for r in rows if r['line'] is not None)} / 단기 상방 {sum(1 for r in rows if r['stateShort'] == '상방')}, 하방 {sum(1 for r in rows if r['stateShort'] == '하방')}", flush=True)
    print(f"아침: 문서 {len(todo)}개 / 60분봉 받은 종목 {len(bars)}개 / {int(time.time() - t0)}초", flush=True)
    put_stats(st)


def put_stats(st):
    now = _dt.datetime.now(_KST)
    stats = M.build_stats(st.all('morning_days'))
    st.put('morning_meta', 'stats', {'updatedAt': now.strftime("%Y-%m-%d %H:%M"), 'slots': stats, 'note': M.NOTE})
    print("비교 표: " + " / ".join(f"{s} {stats[s]['days']}일 {stats[s]['groups']['전체']['n']}건" for s in M.SLOTS), flush=True)


def do_m2(st):
    greens = st.all('green_days'); tracks = st.all('track_days')
    for coll, a, b in (('m2down_days', 'shape', 'shapeOverlap'), ('m2up_days', 'down', 'downOverlap')):
        docs = st.all(coll)
        for k in sorted(docs):
            if not (KEEP_FROM <= k <= KEEP_TO): continue
            d = docs[k]; rows = d.get('rows') or []
            gset = base_set(greens, k)
            t = tracks.get(k)
            rset = {r.get('code') for r in (t.get('rows') or []) if r.get('role') in ('pick', 'tracking')} if t else None
            was = (sum(1 for r in rows if r.get('overlap') is True), sum(1 for r in rows if r.get('risk') is True))
            for r in rows:
                r['overlap'] = r['code'] in gset
                r['risk'] = None if rset is None else (r['code'] in rset)
            c = d.get('counts') or {}
            c['overlap'] = sum(1 for r in rows if r['overlap'])
            c[b] = sum(1 for r in rows if r.get(a) and r['overlap'])
            c['risk'] = None if rset is None else sum(1 for r in rows if r['risk'])
            c['riskOverlap'] = None if rset is None else sum(1 for r in rows if r['risk'] and r['overlap'])
            d['counts'] = c; d['greenSaved'] = True; d['trackSaved'] = rset is not None
            st.put(coll, k, d)
            print(f"{coll} {k}: 줄 {len(rows)} / 녹색선 겹침 {was[0]} → {c['overlap']} / 위험선 근처 {was[1]} → {c['risk']} / {b} {c[b]} / 위험선 근처이면서 겹침 {c['riskOverlap']}", flush=True)


def do_delete(st):
    now = _dt.datetime.now(_KST).strftime("%Y-%m-%d %H:%M")
    for kind in ('green', 'm2down', 'm2up'):
        docs = st.all(kind + '_days')
        gone = sorted(k for k in docs if k[:8] < KEEP_FROM); left = sorted(k for k in docs if k[:8] >= KEEP_FROM)
        for k in gone: st.delete(kind + '_days', k)
        st.put(kind + '_meta', 'dates', {'list': left})
        st.put(kind + '_meta', 'state', {'updatedAt': now, 'lastDate': left[-1] if left else ''})
        print(f"{kind}: 지운 날짜 {len(gone)}개 ({gone[0] if gone else '—'} ~ {gone[-1] if gone else '—'}) / 남은 날짜 {len(left)}개 ({', '.join(left)})", flush=True)
    docs = st.all('morning_days')
    gone = sorted(k for k in docs if k[:8] < KEEP_FROM)
    for k in gone: st.delete('morning_days', k)
    left = {s: sorted(d['date'] for k, d in docs.items() if k not in gone and (d.get('slot') or '0910') == s) for s in M.SLOTS}
    meta = st.all('morning_meta').get('dates') or {}
    for s in M.SLOTS: meta[M.dates_key(s)] = left[s]
    st.put('morning_meta', 'dates', meta)
    state = st.all('morning_meta').get('state') or {}
    state['lastDate'] = left['0910'][-1] if left['0910'] else ''
    st.put('morning_meta', 'state', state)
    print(f"morning: 지운 문서 {len(gone)}개 ({', '.join(gone)}) / 남은 날짜 " + " / ".join(f"{s} {len(left[s])}개" for s in M.SLOTS), flush=True)
    put_stats(st)


def main():
    a = sys.argv[1:]
    mode = a[a.index("--mode") + 1] if "--mode" in a and a.index("--mode") + 1 < len(a) else ''
    dry = a[a.index("--dry") + 1] if "--dry" in a else None
    if mode not in ('morning', 'm2', 'delete'): raise SystemExit("--mode 는 morning | m2 | delete")
    st = T.FileStore(dry) if dry else T.FireStore()
    if mode == 'morning': do_morning(st)
    elif mode == 'm2': do_m2(st)
    else: do_delete(st)
    st.close()


if __name__ == "__main__":
    main()
