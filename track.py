# -*- coding: utf-8 -*-
"""
JOIN-CHART 관리자 수집 스크립트들이 함께 쓰는 도구 (green.py · meet.py · meet_am.py · theme.py 가 불러 쓴다).

  이 파일은 원래 관리자 "추적 리포트"의 수집 스크립트였다. 그 메뉴를 지우면서(2026-12-22) 수집 부분은 없애고,
  다른 스크립트들이 불러 쓰던 것만 남겼다. 파일 이름은 불러 쓰는 쪽을 고치지 않으려고 그대로 둔다. 이 파일을 직접 실행하지 않는다.

남긴 것
  load_site()      api/analyze.py 의 분석 함수(build_drawings / resolve_risk / build_projection 등)를 그대로 읽어 온다(그 파일은 고치지 않음)
  _get_json(url)   공개 주소에서 JSON 받기 (몇 번 다시 시도)
  naver_now(시장)   네이버 시가총액 목록 전체 (현재가 · 전일 대비 % · 거래량 · 거래대금)
  suffix(시장)      야후 종목 꼬리표
  FireStore / FileStore   저장 (Firestore / 시험용 파일)
"""
import os, json, ast, time
import datetime as _dt
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT  = os.path.dirname(os.path.abspath(__file__))
YBASE = "https://query1.finance.yahoo.com/v8/finance/chart"
YHEAD = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
_KST  = _dt.timezone(_dt.timedelta(hours=9))


# ───────────── analyze.py 함수 읽기 (파일은 고치지 않는다) ─────────────
def load_site():
    src = open(os.path.join(ROOT, "api", "analyze.py"), encoding="utf-8").read()
    tree = ast.parse(src)
    want = ("ma", "turns", "last_down_slope", "trim_adjust", "build_drawings", "resolve_risk", "build_projection")
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in want]
    assert len(nodes) == len(want)
    mod = ast.Module(body=nodes, type_ignores=[])
    ast.fix_missing_locations(mod)
    ns = {}
    exec(compile(mod, "analyze_extract", "exec"), ns)
    return ns


# ───────────── 시세 ─────────────
def _get_json(url):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=YHEAD), timeout=15) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return None


def _num(s):
    try: return float(str(s).replace(",", ""))
    except Exception: return None


def naver_now(market):
    """네이버 시가총액 목록 전체 쪽(green.py 의 naver_all 과 같은 주소). 쪽을 한꺼번에 받고, 전일 대비 % 도 같이 읽는다."""
    m = "KOSPI" if market == "코스피" else "KOSDAQ"
    def page(p):
        j = _get_json(f"https://m.stock.naver.com/api/stocks/marketValue/{m}?page={p}&pageSize=100")
        if j is None: raise RuntimeError(f"종목 목록을 받지 못함: {market} {p}쪽")
        return j
    first = page(1)
    pages = (int(first.get("totalCount", 0)) + 99) // 100
    with ThreadPoolExecutor(max_workers=12) as ex:
        rest = list(ex.map(page, range(2, pages + 1)))
    out = []
    for j in [first] + rest:
        for x in j.get("stocks", []):
            out.append({'code': x.get("itemCode", ""), 'name': x.get("stockName", ""), 'type': x.get("stockEndType", ""), 'market': market,
                        'lvol': _num(x.get("accumulatedTradingVolume")), 'lclose': _num(x.get("closePrice")),
                        'chg': _num(x.get("fluctuationsRatio")),
                        'lval': _num(x.get("accumulatedTradingValueRaw")), 'lcap': _num(x.get("marketValueRaw")),      # 원
                        'ldate': str(x.get("localTradedAt") or "")[:10].replace("-", "")})
    return out


def suffix(market): return ".KQ" if market == "코스닥" else ".KS"


# ───────────── 저장 ─────────────
class FireStore:
    def __init__(self):
        import firebase_admin
        from firebase_admin import credentials, firestore
        try:
            cred = credentials.Certificate(json.loads(os.environ['FIREBASE_SERVICE_ACCOUNT_JSON']))
        except Exception:
            raise SystemExit("FIREBASE_SERVICE_ACCOUNT_JSON 을 읽지 못함 (GitHub Secrets 확인)") from None   # 값은 찍지 않는다
        if not firebase_admin._apps: firebase_admin.initialize_app(cred)
        self.db = firestore.client()
    def all(self, coll): return {s.id: s.to_dict() for s in self.db.collection(coll).stream()}
    def put(self, coll, key, doc): self.db.collection(coll).document(key).set(doc)
    def delete(self, coll, key): self.db.collection(coll).document(key).delete()
    def close(self): pass


class FileStore:
    def __init__(self, path):
        self.path = path
        self.data = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    def all(self, coll): return json.loads(json.dumps(self.data.get(coll, {})))
    def put(self, coll, key, doc): self.data.setdefault(coll, {})[key] = doc
    def delete(self, coll, key): self.data.get(coll, {}).pop(key, None)
    def close(self): json.dump(self.data, open(self.path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
