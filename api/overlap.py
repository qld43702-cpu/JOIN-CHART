# ============================================================
#  아침 거래량 겹침 — 관리자(users/{uid}.role == "admin") 전용
#  GET /api/overlap?slot=0910|1400&date=YYYYMMDD → morning.py 가 Firestore 에 쌓은 자료 (date 없거나 쌓인 날짜가 아니면 가장 최근) + 비교 표(stats)
#  GET /api/overlap?live=1        → 지금의 거래량 상위로 같은 계산을 해서 돌려주기만 한다 (저장하지 않음)
#  계산은 저장소 맨 위의 morning.py (collect) 를 그대로 쓴다.
# ============================================================
import os, sys
_HERE=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0,_HERE)
sys.path.insert(1,os.path.dirname(_HERE))
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
import _auth

def _read(c,k):
    s=_auth.db().collection(c).document(k).get()
    return s.to_dict() if s.exists else None

SLOTS=('0910','1400')   # 수집 시각. 09:10 = morning_days/{날짜}, 14:00 = morning_days/{날짜}_1400

def _saved(date, slot):
    if slot not in SLOTS: slot=SLOTS[0]
    dates=sorted((_read('morning_meta','dates') or {}).get('list' if slot=='0910' else 'list'+slot) or [])
    out={'slot':slot,'dates':dates[::-1],'date':'','fetchedAt':'','counts':{},'rows':[],'stats':_read('morning_meta','stats') or {}}
    if not dates: return out
    if date not in dates: date=dates[-1]
    doc=_read('morning_days',date if slot=='0910' else date+'_'+slot) or {}
    out.update({'date':date,'fetchedAt':doc.get('fetchedAt') or '','counts':doc.get('counts') or {},'rows':doc.get('rows') or []})
    return out

def _live():
    import morning
    doc,_=morning.collect(_read)
    return {'live':True,'date':doc['date'],'fetchedAt':doc['fetchedAt'],'counts':doc['counts'],'rows':doc['rows']}

class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            uid,u,_=_auth.access(self.headers)
            if not (u and u.get('role')=='admin'): return _auth.send_json(self,403,{'error':'forbidden'})
            q=parse_qs(urlparse(self.path).query)
            if (q.get('live') or [''])[0]=='1': return _auth.send_json(self,200,_live())
            _auth.send_json(self,200,_saved((q.get('date') or [''])[0],(q.get('slot') or [''])[0]))
        except Exception:
            _auth.send_json(self,500,{'error':'server'})
