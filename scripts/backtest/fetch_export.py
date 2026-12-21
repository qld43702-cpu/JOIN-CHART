# -*- coding: utf-8 -*-
"""
분석 자료 받기 — /api/export (읽기 전용) 를 불러 scripts/backtest/data/ 아래에 저장한다.

  python fetch_export.py                       쌓인 자료 전부 (track · green · morning · m2down · m2up)
  python fetch_export.py --from 2026-11-27     그 날짜부터
  python fetch_export.py --to 2026-12-11       그 날짜까지
  python fetch_export.py --kind green          한 종류만 (track | green | morning | m2down | m2up | meet)
  python fetch_export.py --check               열쇠 없이 부르면 403 인지, 열쇠를 넣으면 받아지는지만 확인 (저장하지 않음)

열쇠: 사용자 홈 폴더의 .joinchart_export_token (저장소 밖). 값은 어디에도 찍지 않는다.
받는 방식: 종류마다 먼저 날짜 목록(list=1)을 받고, 하루씩 나눠 받아 합친다.
저장: data/track.json  {picks, days, weekly}   data/green.json  {days}   data/morning.json  {days}   data/m2down.json  {days}   data/m2up.json  {days}   data/_fetched.json (받은 시각·건수)
      data/ 는 .gitignore 에 들어 있다 — 종목명이 든 자료라 저장소에 올리지 않는다.
화면에는 건수만 찍는다. 종목명은 찍지 않는다.
"""
import os, sys, json, time
import datetime as dt
import urllib.request, urllib.error, urllib.parse

BASE = "https://join-chart.vercel.app/api/export"
TOKEN_FILE = os.path.join(os.path.expanduser("~"), ".joinchart_export_token")
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
KINDS = ("track", "green", "morning", "m2down", "m2up", "meet", "theme")


def token():
    if not os.path.exists(TOKEN_FILE): raise SystemExit(f"열쇠 파일이 없음: {TOKEN_FILE}")
    t = open(TOKEN_FILE, encoding="utf-8").read().strip()
    if not t: raise SystemExit(f"열쇠 파일이 비어 있음: {TOKEN_FILE}")
    return t


def call(params, tok):
    """(상태 코드, JSON 또는 None)"""
    url = BASE + "?" + urllib.parse.urlencode(params)
    head = {"User-Agent": "joinchart-export/1"}
    if tok: head["X-Export-Token"] = tok
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=head), timeout=90) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (400, 403, 404): return e.code, None
            last = e.code
        except Exception:
            last = None
        time.sleep(2 * (attempt + 1))
    return last, None


def get(params, tok):
    code, j = call(params, tok)
    if code != 200 or j is None: raise SystemExit(f"받지 못함: {params.get('kind')} {params.get('from', '')} (응답 {code})")
    return j


def fetch(kind, lo, hi, tok):
    rng = {}
    if lo: rng["from"] = lo
    if hi: rng["to"] = hi
    dates = get(dict(kind=kind, list=1, **rng), tok).get("dates") or []
    if kind == "track":
        out = {"picks": [], "days": [], "weekly": []}
        for d in dates:
            j = get({"kind": kind, "from": d, "to": d, "part": "daily"}, tok)
            out["picks"] += j.get("picks") or []; out["days"] += j.get("days") or []
        out["weekly"] = get({"kind": kind, "part": "weekly"}, tok).get("weekly") or []
        return dates, out
    out = {"days": []}
    for d in dates:
        out["days"] += get({"kind": kind, "from": d, "to": d}, tok).get("days") or []
    return dates, out


def counts(kind, dates, out):
    if kind == "track":
        p = out["picks"]
        st = {}
        for x in p: st[x.get("status") or ""] = st.get(x.get("status") or "", 0) + 1
        return {"dates": len(dates), "picks": len(p), "status": st, "days": len(out["days"]),
                "ctrlRows": sum(len(d.get("ctrl") or []) for d in out["days"]), "weekly": len(out["weekly"])}
    if kind == "green":
        return {"dates": len(dates), "docs": len(out["days"]), "rows": sum(len(d.get("rows") or []) for d in out["days"]),
                "base": sum(1 for d in out["days"] for r in (d.get("rows") or []) if r.get("base"))}
    if kind == "theme":
        return {"dates": len(dates), "docs": len(out["days"]), "themes": sum(len(d.get("themes") or []) for d in out["days"])}
    c = {"dates": len(dates), "docs": len(out["days"]), "rows": sum(len(d.get("rows") or []) for d in out["days"])}
    if kind in ("m2down", "m2up"):
        c["overlap"] = sum(1 for d in out["days"] for r in (d.get("rows") or []) if r.get("overlap") is True)
        return c
    for s in ("0910", "1400"):
        ds = [d for d in out["days"] if (d.get("slot") or "0910") == s]
        c[s] = {"docs": len(ds), "rows": sum(len(d.get("rows") or []) for d in ds)}
    return c


def check(tok):
    ok = True
    code, _ = call({"kind": "track", "list": 1}, None)
    print(f"열쇠 없이: 응답 {code}"); ok &= code == 403
    code, _ = call({"kind": "track", "list": 1}, "x" * len(tok))
    print(f"틀린 열쇠: 응답 {code}"); ok &= code == 403
    for k in KINDS:
        code, j = call({"kind": k, "list": 1}, tok)
        print(f"열쇠 넣고 {k}: 응답 {code}, 날짜 {len((j or {}).get('dates') or [])}개"); ok &= code == 200
    code, _ = call({"kind": "users", "list": 1}, tok)
    print(f"열쇠 넣고 다른 종류(users): 응답 {code}"); ok &= code == 400
    print("확인 " + ("통과" if ok else "실패"))
    return ok


def main():
    a = sys.argv[1:]
    arg = lambda k: a[a.index(k) + 1] if k in a and a.index(k) + 1 < len(a) else ""
    tok = token()
    if "--check" in a:
        sys.exit(0 if check(tok) else 1)
    kinds = [arg("--kind")] if arg("--kind") else list(KINDS)
    if any(k not in KINDS for k in kinds): raise SystemExit("--kind 는 track | green | morning | m2down | m2up | meet")
    os.makedirs(DATA, exist_ok=True)
    meta_path = os.path.join(DATA, "_fetched.json")
    meta = json.load(open(meta_path, encoding="utf-8")) if os.path.exists(meta_path) else {}
    for k in kinds:
        dates, out = fetch(k, arg("--from"), arg("--to"), tok)
        with open(os.path.join(DATA, k + ".json"), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)
        c = counts(k, dates, out)
        meta[k] = {"fetchedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "from": arg("--from"), "to": arg("--to"),
                   "first": dates[0] if dates else "", "last": dates[-1] if dates else "", "counts": c}
        print(f"{k}: {dates[0] if dates else '—'} ~ {dates[-1] if dates else '—'} / {json.dumps(c, ensure_ascii=False)}", flush=True)
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
