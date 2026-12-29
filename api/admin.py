# ============================================================
#  회원 관리 — 관리자(users/{uid}.role == "admin") 전용
#  GET  /api/admin                       → 가입자 목록
#  GET  /api/admin?view=green&date=YYYYMMDD → 녹색선 아래 종목 (green.py 가 Firestore 에 쌓은 것. date 없으면 가장 최근)
#  GET  /api/admin?view=meet&date=YYYYMMDD → 녹색선 만남 (meet.py 가 Firestore 에 쌓은 것. date 없으면 가장 최근)
#  GET  /api/admin?view=nxt&date=YYYYMMDD → NXT (nxt.py 가 Firestore 에 쌓은 것. date 없으면 가장 최근)
#  GET  /api/admin?view=twin&date=YYYYMMDD → 쌍끌이 (twin.py 가 Firestore 에 쌓은 것. date 없으면 가장 최근)
#  GET  /api/admin?view=meetpx&date=YYYYMMDD → 녹색선 만남 그 날짜 목록 종목의 현재가 (네이버 종목별 시세. 정규장 시간에만 받고, 저장하지 않는다)
#  POST /api/admin {uid, action}          action: approve(승인 30일) / extend(연장 +30일) / suspend(정지) / unsuspend(해제)
#  POST /api/admin {uid, action:'memo', memo}        회원 메모 저장 (입금자명 등)
#  POST /api/admin {uid, action:'setexp', date}      만료일 직접 지정 (YYYY-MM-DD, 한국 날짜의 그날 끝까지)
#  처리 기록: 승인 approvedAt · 연장 extendedAt 을 남기고, 승인·연장·정지·해제·만료일 변경은 log(목록)에 시각과 함께 쌓는다.
# ============================================================
import os, sys, re, datetime as _dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from firebase_admin import firestore
import _auth

DAYS=_dt.timedelta(days=30)
MEMO_MAX=200
LOG_SHOW=50

def is_admin(headers):
    uid,u,_=_auth.access(headers)
    return bool(u) and u.get('role')=='admin'

def _ts(t):
    """정렬용 시각(초). 없으면 None"""
    try: return int(t.timestamp()) if t else None
    except Exception: return None

def _log(action, n, to=None):
    """처리 기록 한 줄 (회원 문서의 log 에 덧붙임). to = 바뀐 만료일(한국 날짜)"""
    e={'at':n,'action':action}
    if to: e['to']=to
    return firestore.ArrayUnion([e])

def _log_rows(u):
    out=[]
    for e in (u.get('log') or []):
        if not isinstance(e,dict): continue
        out.append({'_at':e.get('at'),'at':_auth.kst(e.get('at'),"%Y-%m-%d %H:%M"),'action':str(e.get('action') or ''),'to':str(e.get('to') or '')})
    out.sort(key=lambda r:_ts(r['_at']) or 0, reverse=True)    # 최근 것부터
    for r in out: r.pop('_at')
    return out[:LOG_SHOW]

def _green(date):
    """녹색선 아래 종목 (green.py 가 쌓은 자료를 읽기만 한다). date 가 없거나 쌓인 날짜가 아니면 가장 최근 날짜.
    prevCodes = 바로 앞 날짜에 기본 조건으로 목록에 있던 종목코드 (앞 날짜가 없으면 None)."""
    db=_auth.db()
    m=db.collection('green_meta').document('state').get()
    meta=m.to_dict() if m.exists else {}
    d=db.collection('green_meta').document('dates').get()
    dates=sorted((d.to_dict() or {}).get('list') or []) if d.exists else []
    out={'updatedAt':meta.get('updatedAt') or '','dates':dates[::-1],'date':'','prevDate':'','prevCodes':None,'counts':{},'rows':[]}
    if not dates: return out
    if date not in dates: date=dates[-1]
    s=db.collection('green_days').document(date).get()
    doc=s.to_dict() if s.exists else {}
    out.update({'date':date,'counts':doc.get('counts') or {},'rows':doc.get('rows') or [],'dayUpdatedAt':doc.get('updatedAt') or ''})
    i=dates.index(date)
    if i>0:
        p=db.collection('green_days').document(dates[i-1]).get()
        out['prevDate']=dates[i-1]
        out['prevCodes']=[r.get('code') for r in ((p.to_dict() or {}).get('rows') or []) if r.get('base')] if p.exists else []
    return out

def _meet(date):
    """녹색선 만남 (meet.py 가 쌓은 자료를 읽기만 한다). date 가 없거나 쌓인 날짜가 아니면 가장 최근 날짜. 저장된 값 그대로."""
    db=_auth.db(); pre='meet'
    m=db.collection(pre+'_meta').document('state').get()
    meta=m.to_dict() if m.exists else {}
    d=db.collection(pre+'_meta').document('dates').get()
    dates=sorted((d.to_dict() or {}).get('list') or []) if d.exists else []
    out={'updatedAt':meta.get('updatedAt') or '','dates':dates[::-1],'date':'','counts':{},'rows':[]}
    if not dates: return out
    if date not in dates: date=dates[-1]
    s=db.collection(pre+'_days').document(date).get()
    doc=s.to_dict() if s.exists else {}
    out.update({'date':date,'counts':doc.get('counts') or {},'rows':doc.get('rows') or [],'dayUpdatedAt':doc.get('updatedAt') or ''})
    out['drops']=doc.get('drops') or []                     # 탈락 줄 (meet.py 가 같이 쌓은 것)
    out['theme']=doc.get('theme')                          # 그날 붙인 테마 순위표 (meet.py 가 같이 쌓은 것)
    a=db.collection('meet_am').document(date).get()        # 그 목록에 묶인 아침 자료 (meet_am.py 가 다음 거래일 09:15 에 쌓은 것. 없으면 None)
    out['am']=a.to_dict() if a.exists else None
    return out

def _nxt(date):
    """NXT (nxt.py 가 평일 19:00 에 쌓은 자료를 읽기만 한다). date 가 없거나 쌓인 날짜가 아니면 가장 최근 날짜. 저장된 값 그대로."""
    db=_auth.db()
    d=db.collection('nxt_meta').document('dates').get()
    dates=sorted((d.to_dict() or {}).get('list') or []) if d.exists else []
    out={'dates':dates[::-1],'date':'','doc':None}
    if not dates: return out
    if date not in dates: date=dates[-1]
    s=db.collection('nxt_days').document(date).get()
    out.update({'date':date,'doc':s.to_dict() if s.exists else None})
    return out

def _twin(date):
    """쌍끌이 (twin.py 가 평일 밤에 쌓은 자료를 읽기만 한다). date 가 없거나 쌓인 날짜가 아니면 가장 최근 날짜. 저장된 값 그대로."""
    db=_auth.db()
    d=db.collection('twin_meta').document('dates').get()
    dates=sorted((d.to_dict() or {}).get('list') or []) if d.exists else []
    out={'dates':dates[::-1],'date':'','doc':None}
    if not dates: return out
    if date not in dates: date=dates[-1]
    s=db.collection('twin_days').document(date).get()
    out.update({'date':date,'doc':s.to_dict() if s.exists else None})
    return out

# 정규시장이 늦게 열리는 날: 날짜 → 여는 시각 (admin.html 의 MT_OPEN, meet_am.py 의 LATE_OPEN 과 같은 값)
_LATE_OPEN={"20270104":"1000"}   # 새해 첫 거래일 10:00 개장

def _meetpx(date):
    """녹색선 만남 목록 종목의 현재가와 전일 대비 % (네이버 종목별 시세, 50종목씩 나눠 받는다). 아무것도 저장하지 않는다.
    정규장 시간(한국 평일 09:00 ~ 15:30)이 아니면 받지 않고 closed 만 돌려준다.
    돌려주는 값: at = 받은 시각(HH:MM:SS), today = 오늘 날짜, tday = 받은 시세의 체결 날짜(휴장일이면 today 와 다르다), px = {종목코드: {p: 현재가, chg: 전일 대비 %}}"""
    import json, collections, urllib.request
    from concurrent.futures import ThreadPoolExecutor
    n=_auth.now().astimezone(_auth._KST)
    out={'date':'','at':n.strftime("%H:%M:%S"),'today':n.strftime("%Y-%m-%d"),'tday':'','closed':False,'px':{}}
    if n.weekday()>=5 or not (_LATE_OPEN.get(n.strftime("%Y%m%d"),"0900")<=n.strftime("%H%M")<="1530"):
        out['closed']=True; return out
    db=_auth.db()
    d=db.collection('meet_meta').document('dates').get()
    dates=sorted((d.to_dict() or {}).get('list') or []) if d.exists else []
    if not dates: return out
    if date not in dates: date=dates[-1]
    s=db.collection('meet_days').document(date).get()
    codes=sorted({str(r.get('code')) for r in ((s.to_dict() or {}).get('rows') or []) if re.match(r'^[0-9A-Z]{6}$',str(r.get('code') or ''))})
    out['date']=date
    def one(part):
        rq=urllib.request.Request('https://polling.finance.naver.com/api/realtime/domestic/stock/'+','.join(part),
                                  headers={'User-Agent':'Mozilla/5.0','Referer':'https://m.stock.naver.com/'})
        with urllib.request.urlopen(rq,timeout=6) as r: return json.loads(r.read().decode('utf-8')).get('datas') or []
    parts=[codes[i:i+50] for i in range(0,len(codes),50)]
    with ThreadPoolExecutor(max_workers=4) as ex: got=list(ex.map(one,parts))     # 하나라도 못 받으면 오류로 끝난다(화면이 "받기 실패"로 적고 마지막 값을 둔다)
    num=lambda x: float(str(x).replace(',',''))
    days=collections.Counter()
    for part in got:
        for x in part:
            try: out['px'][str(x['itemCode'])]={'p':num(x['closePrice']),'chg':num(x['fluctuationsRatio'])}
            except Exception: continue
            days[str(x.get('localTradedAt') or '')[:10]]+=1
    out['tday']=days.most_common(1)[0][0] if days else ''
    return out

class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            if not is_admin(self.headers): return _auth.send_json(self,403,{'error':'forbidden'})
            q=parse_qs(urlparse(self.path).query); view=(q.get('view') or [''])[0]
            if view=='green': return _auth.send_json(self,200,_green((q.get('date') or [''])[0]))
            if view=='meet': return _auth.send_json(self,200,_meet((q.get('date') or [''])[0]))
            if view=='nxt': return _auth.send_json(self,200,_nxt((q.get('date') or [''])[0]))
            if view=='twin': return _auth.send_json(self,200,_twin((q.get('date') or [''])[0]))
            if view=='meetpx': return _auth.send_json(self,200,_meetpx((q.get('date') or [''])[0]))
            rows=[]; n=_auth.now(); today=n.astimezone(_auth._KST).date()
            for s in _auth.db().collection('users').stream():
                u=s.to_dict(); exp=u.get('expiresAt')
                # 가입 방식: 휴대폰(문서에 phone, 또는 문서 키가 휴대폰번호) / 이메일(영어 화면 이메일 링크 회원)
                if u.get('phone') or re.match(r'^010\d{8}$', s.id): method='phone'
                elif u.get('email'): method='email'
                else: method=''
                rows.append({'uid':s.id,'phone':u.get('phone') or u.get('email') or s.id,'method':method,
                    'status':_auth.status_of(u),
                    'createdAt':_auth.kst(u.get('createdAt')),'expiresAt':_auth.kst(exp),
                    'lastLoginAt':_auth.kst(u.get('lastLoginAt'),"%Y-%m-%d %H:%M"),
                    'approvedAt':_auth.kst(u.get('approvedAt')),'extendedAt':_auth.kst(u.get('extendedAt')),
                    'memo':str(u.get('memo') or ''),
                    # 남은 일수(한국 날짜 기준): 만료일 − 오늘. 만료일이 없으면 None
                    'daysLeft':((exp.astimezone(_auth._KST).date()-today).days if exp else None),
                    # 지금 연장하면 되는 만료일 (아래 extend 와 같은 계산): 만료 전이면 기존 만료일 +30일, 지났으면 오늘 +30일
                    'extendTo':_auth.kst((exp if exp and exp>n else n)+DAYS),
                    'log':_log_rows(u),
                    'createdTs':_ts(u.get('createdAt')),'expiresTs':_ts(exp),'lastLoginTs':_ts(u.get('lastLoginAt')),
                    '_c':u.get('createdAt')})
            rows.sort(key=lambda r:r['_c'] or _auth.now(),reverse=True)
            for r in rows: r.pop('_c')
            _auth.send_json(self,200,{'users':rows})
        except Exception:
            _auth.send_json(self,500,{'error':'server'})

    def do_POST(self):
        try:
            if not is_admin(self.headers): return _auth.send_json(self,403,{'error':'forbidden'})
            b=_auth.read_json(self); uid=str(b.get('uid') or ''); action=b.get('action')
            ref=_auth.db().collection('users').document(uid); s=ref.get()
            if not uid or not s.exists: return _auth.send_json(self,404,{'error':'not_found'})
            n=_auth.now()
            if action=='approve':
                ref.update({'approved':True,'expiresAt':n+DAYS,'approvedAt':n,'log':_log('approve',n,_auth.kst(n+DAYS))})
            elif action=='extend':
                exp=s.to_dict().get('expiresAt')
                # 만료 전이면 기존 만료일 +30일, 이미 만료됐으면 오늘 +30일
                new=(exp if exp and exp>n else n)+DAYS
                ref.update({'expiresAt':new,'extendedAt':n,'log':_log('extend',n,_auth.kst(new))})
            elif action=='suspend':
                ref.update({'suspended':True,'log':_log('suspend',n)})
            elif action=='unsuspend':
                ref.update({'suspended':False,'log':_log('unsuspend',n)})   # 해제 → 원래 상태(대기/이용중/만료)로
            elif action=='memo':
                ref.update({'memo':str(b.get('memo') or '')[:MEMO_MAX]})
            elif action=='setexp':
                # 만료일 직접 지정: 그 날짜(한국 시간)의 끝까지 이용. 승인 여부·정지 여부는 건드리지 않는다
                d=str(b.get('date') or '')
                try: day=_dt.datetime.strptime(d,"%Y-%m-%d")
                except Exception: return _auth.send_json(self,400,{'error':'date'})
                if not (2020<=day.year<=2100): return _auth.send_json(self,400,{'error':'date'})
                new=day.replace(hour=23,minute=59,second=59,tzinfo=_auth._KST)
                ref.update({'expiresAt':new,'log':_log('setexp',n,d)})
            else:
                return _auth.send_json(self,400,{'error':'action'})
            _auth.send_json(self,200,{'ok':True})
        except Exception:
            _auth.send_json(self,500,{'error':'server'})
