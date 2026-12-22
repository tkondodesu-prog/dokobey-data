#!/usr/bin/env python3
"""できあがった data/events.json を公開してよいか確かめ、アプリ用の data/meta.json を作る。

おかしいとき（件数が少なすぎる、前回から急に減った、必要な項目が無い）は 1 で終わり、公開しない。
"""
import hashlib
import json
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "events.json")
META = os.path.join(ROOT, "data", "meta.json")
PREV = "https://raw.githubusercontent.com/{}/data/meta.json".format(os.environ.get("GITHUB_REPOSITORY", ""))
NEED = ["id", "title", "type", "class", "date", "weekday", "venue_is_shop", "needs_check", "source_url", "fetched_at"]


def main():
    body = open(OUT, "rb").read()
    events = json.loads(body)
    n = len(events)
    if n < 300:
        sys.exit("件数が少なすぎます: {}".format(n))
    for e in events:
        for k in NEED:
            if e.get(k) is None:
                sys.exit("項目 {} が無い大会があります: id={}".format(k, e.get("id")))
    prev = None
    if os.environ.get("GITHUB_REPOSITORY"):
        try:
            prev = json.loads(urllib.request.urlopen(PREV, timeout=30).read())
        except Exception as ex:  # 初回は無い
            print("前回の meta は読めませんでした:", ex, file=sys.stderr)
    if prev and n < prev.get("count", 0) * 0.5:
        sys.exit("前回 {} 件から {} 件に急に減りました。公開しません。".format(prev.get("count"), n))
    meta = {
        "version": 1,
        "fetched_at": max(e["fetched_at"] for e in events),
        "count": n,
        "date_min": min(e["date"] for e in events),
        "date_max": max(e["date"] for e in events),
        "size_bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
    }
    json.dump(meta, open(META, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(meta, ensure_ascii=False))


if __name__ == "__main__":
    main()
