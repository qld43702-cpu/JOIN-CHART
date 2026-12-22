# ============================================================
#  분석 자료 내보내기 — 읽기 전용. 관리자 로그인 대신 열쇠(환경변수 EXPORT_TOKEN)로만 연다.
#  GET /api/export?kind=track|green|morning|m2down|m2up|meet|theme&from=YYYY-MM-DD&to=YYYY-MM-DD
#      요청 헤더 X-Export-Token 이 EXPORT_TOKEN 과 같을 때만 응답. 다르거나 없으면 403. EXPORT_TOKEN 이 비어 있으면 항상 403.
#      from / to 는 빼도 된다(뺀 쪽은 끝까지). 하루만 받으려면 from = to. 날짜는 YYYYMMDD 로 적어도 된다.
#      &list=1          → 그 기간에 자료가 있는 날짜 목록만 (무거우면 이 목록으로 하루씩 나눠 받는다)
#      &part=daily      → (track) 건·날짜별 자료만      &part=weekly → (track) 주간 리포트만
#  읽는 곳은 아래뿐이다. users 등 다른 모음은 읽지 않는다. 쓰기·삭제는 없다(GET 만 받는다).
#      track   : track_picks(뽑은 날이 기간 안인 건. 저장된 항목 전부 — 일자별 봉 days·공방선 xpoints 포함)
#                track_days(날짜가 기간 안인 날의 비교군 줄과 지수 값), track_weekly(전부)
#      green   : green_days(날짜가 기간 안인 문서 전부)
#      morning : morning_days(날짜가 기간 안인 문서 전부 — 수집 시각 0910 / 1400 각각)
#      m2down  : m2down_days(날짜가 기간 안인 문서 전부)
#      m2up    : m2up_days(날짜가 기간 안인 문서 전부)
#      meet    : meet_days(날짜가 기간 안인 문서 전부)
#      theme   : theme_weeks(날짜가 기간 안인 문서 전부 — theme.py 가 쌓은 주간 테마)
#  환경변수: EXPORT_TOKEN, FIREBASE_SERVICE_ACCOUNT_JSON
# ============================================================
import os, sys, re, json, hmac
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

KINDS=('track','green','morning','m2down','m2up','meet','theme')
_DAY=re.compile(r'^(\d{4})-?(\d{2})-?(\d{2})$')

def _allowed(headers):
    """X-Export-Token 이 EXPORT_TOKEN 과 같은가. EXPORT_TOKEN 이 비어 있으면 항상 False"""
    want=(os.environ.get('EXPORT_TOKEN') or '').strip()
    got=(headers.get('X-Export-Token') or '').strip()
    if not want or not got: return False
    return hmac.compare_digest(got.encode('utf-8'),want.encode('utf-8'))

def _send(h, code, obj):
    b=json.dumps(obj,ensure_ascii=False,default=str).encode('utf-8')
    h.send_response(code)
    h.send_header('Content-Type','application/json; charset=utf-8')
    h.send_header('Cache-Control','no-store')
    h.end_headers()
    h.wfile.write(b)

def _day(s, default):
    """'YYYY-MM-DD' 또는 'YYYYMMDD' → 'YYYYMMDD'. 비었으면 default, 모양이 다르면 None"""
    s=(s or '').strip()
    if not s: return default
    m=_DAY.match(s)
    return ''.join(m.groups()) if m else None

def _range(db, coll, field, lo, hi, only=None):
    """모음 coll 에서 field(YYYYMMDD 글자) 가 lo~hi 인 문서. only = 가져올 항목 이름들(날짜 목록용)"""
    q=db.collection(coll).where(field,'>=',lo).where(field,'<=',hi)
    if only: q=q.select(only)
    return [s.to_dict() or {} for s in q.stream()]

def _track(db, lo, hi, part, lst):
    if lst:
        d=set(x.get('pickDate') for x in _range(db,'track_picks','pickDate',lo,hi,['pickDate']))
        d|=set(x.get('date') for x in _range(db,'track_days','date',lo,hi,['date']))
        return {'dates':sorted(x for x in d if x)}
    out={}
    if part in ('','daily'):
        picks=_range(db,'track_picks','pickDate',lo,hi)
        picks.sort(key=lambda p:str(p.get('id') or ''))
        days=[]
        for dd in sorted(_range(db,'track_days','date',lo,hi),key=lambda x:str(x.get('date') or '')):
            rows=dd.get('rows') or []
            roles={}
            for r in rows: roles[r.get('role') or '']=roles.get(r.get('role') or '',0)+1
            days.append({'date':dd.get('date'),'ctrlDone':dd.get('ctrlDone'),'ctrlBuy':dd.get('ctrlBuy'),'ctrlEnd':dd.get('ctrlEnd'),
                         'kospiRet':dd.get('kospiRet'),'kosdaqRet':dd.get('kosdaqRet'),'roles':roles,
                         'ctrl':[r for r in rows if r.get('role')=='ctrl']})     # 비교군 줄만
        out['picks']=picks; out['days']=days
    if part in ('','weekly'):
        wk=[s.to_dict() or {} for s in db.collection('track_weekly').stream()]
        wk.sort(key=lambda w:str(w.get('week') or ''))
        out['weekly']=wk
    return out

def _green(db, lo, hi, lst, coll='green_days'):
    if lst: return {'dates':sorted(x.get('date') for x in _range(db,coll,'date',lo,hi,['date']) if x.get('date'))}
    return {'days':sorted(_range(db,coll,'date',lo,hi),key=lambda x:str(x.get('date') or ''))}

def _morning(db, lo, hi, lst):
    if lst:
        return {'dates':sorted(set(x.get('date') for x in _range(db,'morning_days','date',lo,hi,['date']) if x.get('date')))}
    docs=_range(db,'morning_days','date',lo,hi)
    for d in docs:
        if not d.get('slot'): d['slot']='0910'          # 수집 시각이 생기기 전에 쌓인 문서 = 09:10
    docs.sort(key=lambda x:(str(x.get('date') or ''),str(x.get('slot') or '')))
    return {'days':docs}

# ===== 점검용(임시) — LS 조회 TR 을 그대로 불러 응답을 돌려준다. 조회 TR 만(주문 경로 없음), 저장·기록 없음 =====
#  GET /api/export?kind=lsprobe   요청 헤더 X-Probe = JSON
#      {"tr":"t8410","path":"chart"|"md"|"sector","body":{…InBlock 인자},"repeat":1,"pages":1,"gap":0}
#      repeat = 같은 호출을 되풀이(호출 한도 확인)   pages = 이어 받기(연속조회) 쪽 수   gap = 호출 사이 쉬는 초
#  종목·인자는 주소가 아니라 헤더로 받는다(요청 주소는 서버 기록에 남는다).
_PROBE_PATH={'chart':'/stock/chart','md':'/stock/market-data','sector':'/stock/sector'}   # sector = 테마 조회(t1531·t1532·t1537·t8425)
def _lsprobe(headers):
    import time, requests
    import analyze as A
    try: sp=json.loads(headers.get('X-Probe') or '')
    except Exception: return 400,{'error':'probe'}
    tr=str(sp.get('tr') or ''); path=_PROBE_PATH.get(sp.get('path')); body=sp.get('body')
    if not re.match(r'^t\d{4}$',tr) or not path or not isinstance(body,dict): return 400,{'error':'probe'}
    rep=max(1,min(int(sp.get('repeat') or 1),15)); pages=max(1,min(int(sp.get('pages') or 1),40))
    gap=max(0.0,min(float(sp.get('gap') or 0),3.0))
    t0=time.time()
    try: tk=A.token()
    except Exception as e: return 200,{'error':'token','msg':str(e)[:200]}
    tok_ms=round((time.time()-t0)*1000)
    body=dict(body); cont='N'; ck=''; calls=[]; rows=[]; first=None; last={}; lh={}
    for i in range(rep if pages==1 else pages):
        if time.time()-t0>50: break
        if i and gap: time.sleep(gap)
        hd={"Content-Type":"application/json; charset=UTF-8","authorization":f"Bearer {tk}","tr_cd":tr,"tr_cont":cont}
        if ck: hd["tr_cont_key"]=ck
        s=time.time()
        try:
            r=requests.post(A.BASE+path,verify=False,timeout=15,headers=hd,json={tr+'InBlock':body})
            try: last=r.json()
            except Exception: last={'_raw':r.text[:300]}
            lh={'tr_cont':r.headers.get('tr_cont'),'tr_cont_key':r.headers.get('tr_cont_key')}
            http=r.status_code
        except Exception as e:
            last={'_err':str(e)[:200]}; lh={}; http=0
        rr=last.get(tr+'OutBlock1') if isinstance(last,dict) else None
        rr=rr if isinstance(rr,list) else []
        calls.append({'ms':round((time.time()-s)*1000),'http':http,'rsp_cd':last.get('rsp_cd'),'rsp_msg':last.get('rsp_msg'),'rows':len(rr)})
        if first is None: first=last
        if pages==1: continue
        rows.extend(rr)
        ob=last.get(tr+'OutBlock') or {}
        nd=str(ob.get('cts_date') or '').strip(); nt=str(ob.get('cts_time') or '').strip()
        if not rr or not nd or lh.get('tr_cont')!='Y': break
        if 'cts_date' in body: body['cts_date']=nd
        if 'cts_time' in body: body['cts_time']=nt
        cont='Y'; ck=lh.get('tr_cont_key') or ''
    out={'kind':'lsprobe','token_ms':tok_ms,'total_ms':round((time.time()-t0)*1000),'calls':calls,'head':lh}
    if pages==1: out['data']=last
    else: out['out']=(first or {}).get(tr+'OutBlock'); out['last_out']=last.get(tr+'OutBlock'); out['rows']=rows
    return 200,out

# ===== 백업용(임시) — 관리자 메뉴 정리(2026-12-22) 전에 지울 모음을 통째로 받아 둔다. 아래 모음만, 읽기만. 정리가 끝나면 지운다 =====
#  GET /api/export?kind=raw&coll=모음            → 문서 이름 목록
#  GET /api/export?kind=raw&coll=모음&id=문서이름  → 그 문서 전부
_RAW=('track_days','track_meta','track_picks','track_weekly','morning_days','morning_meta','m2down_days','m2down_meta','m2up_days','m2up_meta')
def _raw(db, coll, did):
    if coll not in _RAW: return 400,{'error':'coll'}
    if not did: return 200,{'coll':coll,'ids':sorted(s.id for s in db.collection(coll).select([]).stream())}
    s=db.collection(coll).document(did).get()
    return 200,{'coll':coll,'id':did,'exists':s.exists,'doc':s.to_dict() if s.exists else None}

class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            if not _allowed(self.headers): return _send(self,403,{'error':'forbidden'})
            q=parse_qs(urlparse(self.path).query)
            g=lambda k:(q.get(k) or [''])[0]
            kind=g('kind'); part=g('part'); lst=g('list')=='1'
            if kind=='lsprobe':
                st,body=_lsprobe(self.headers)
                return _send(self,st,body)
            if kind=='raw':
                import _auth
                st,body=_raw(_auth.db(),g('coll'),g('id'))
                return _send(self,st,body)
            lo=_day(g('from'),'00000000'); hi=_day(g('to'),'99999999')
            if kind not in KINDS: return _send(self,400,{'error':'kind'})
            if lo is None or hi is None or lo>hi: return _send(self,400,{'error':'date'})
            if part not in ('','daily','weekly'): return _send(self,400,{'error':'part'})
            import _auth
            db=_auth.db()
            if kind=='track': body=_track(db,lo,hi,part,lst)
            elif kind=='green': body=_green(db,lo,hi,lst)
            elif kind=='m2down': body=_green(db,lo,hi,lst,'m2down_days')
            elif kind=='m2up': body=_green(db,lo,hi,lst,'m2up_days')
            elif kind=='meet': body=_green(db,lo,hi,lst,'meet_days')
            elif kind=='theme': body=_green(db,lo,hi,lst,'theme_weeks')
            else: body=_morning(db,lo,hi,lst)
            out={'kind':kind,'from':lo,'to':hi}; out.update(body)
            _send(self,200,out)
        except Exception:
            _send(self,500,{'error':'server'})
