# -*- coding: utf-8 -*-
"""
관리자 메뉴 정리(2026-12-22)에 한 번 쓰는 것 — 지운 메뉴(추적 리포트 · 2일선 하향 조건 · 상향 모양 · 아침 거래량 겹침)의 Firestore 저장분을 세거나 지운다.
정리가 끝나면 이 파일과 워크플로(admin_cleanup.yml)도 지운다.

  python scripts/admin_cleanup.py --mode count    모음마다 문서 수만 찍는다 (아무것도 바꾸지 않음)
  python scripts/admin_cleanup.py --mode delete   아래 모음의 문서를 모두 지운다

지우는 모음은 아래 COLLS 뿐이다. 녹색선 만남(meet_*) · 테마(theme_*) · 아침 09:15(meet_am*) · 녹색선 아래(green_*) · users 는 건드리지 않는다.
기록(log)에는 모음 이름과 문서 수만 찍는다.
"""
import os, sys, json

COLLS = ('track_days', 'track_meta', 'track_picks', 'track_weekly',
         'morning_days', 'morning_meta',
         'm2down_days', 'm2down_meta', 'm2up_days', 'm2up_meta')
KEEP = ('meet_days', 'meet_meta', 'meet_am', 'meet_am_meta', 'theme_weeks', 'theme_meta', 'green_days', 'green_meta')


def main():
    a = sys.argv[1:]
    mode = a[a.index("--mode") + 1] if "--mode" in a else "count"
    if mode not in ("count", "delete"): raise SystemExit("--mode 는 count | delete")
    import firebase_admin
    from firebase_admin import credentials, firestore
    try: cred = credentials.Certificate(json.loads(os.environ['FIREBASE_SERVICE_ACCOUNT_JSON']))
    except Exception: raise SystemExit("FIREBASE_SERVICE_ACCOUNT_JSON 을 읽지 못함") from None
    firebase_admin.initialize_app(cred)
    db = firestore.client()
    names = sorted(c.id for c in db.collections())
    print("지금 있는 모음:", ", ".join(n for n in names if n != 'users'), "(+ users)" if 'users' in names else "", flush=True)
    for c in COLLS:
        refs = [s.reference for s in db.collection(c).select([]).stream()]
        if mode == "delete":
            for i in range(0, len(refs), 400):
                b = db.batch()
                for r in refs[i:i + 400]: b.delete(r)
                b.commit()
            left = sum(1 for _ in db.collection(c).select([]).stream())
            print(f"{c}: 문서 {len(refs)}개 지움 / 남은 문서 {left}개", flush=True)
        else:
            print(f"{c}: 문서 {len(refs)}개", flush=True)
    for c in KEEP:
        print(f"(남김) {c}: 문서 {sum(1 for _ in db.collection(c).select([]).stream())}개", flush=True)


if __name__ == "__main__":
    main()
