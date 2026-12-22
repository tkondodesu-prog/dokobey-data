#!/usr/bin/env python3
"""どこベイ データパイプライン（API分の正規化・静的分のマージ・座標化）

使い方:
  python3 scripts/build_data.py            # 保存済みの data/raw_events.json から再生成
  python3 scripts/build_data.py --refresh  # 公式APIを1回だけ取得し直してから再生成

出力: data/events.json（アプリ同梱用）、data/geocode_cache.json（住所→座標キャッシュ）
仕様の正は 仕様書.md 8章。Python 3.9 で動くように書いている。
"""
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
RAW = os.path.join(DATA, "raw_events.json")
STATIC = os.path.join(DATA, "static_events.json")
OUT = os.path.join(DATA, "events.json")
META = os.path.join(DATA, "events_meta.json")
CACHE = os.path.join(DATA, "geocode_cache.json")

API = "https://beyblade.takaratomy.co.jp/beyblade-x/shop_event/event_manage/public/api/open_all_event"
DETAIL = "https://beyblade.takaratomy.co.jp/beyblade-x/shop_event/event_manage/public/open_detail_all.html?id={}"
GSI = "https://msearch.gsi.go.jp/address-search/AddressSearch?q={}"
UA = "Mozilla/5.0 (DokoBey data builder; daily)"
JST = timezone(timedelta(hours=9))
WEEK = "月火水木金土日"

# 公式サイトの一覧画面と同じ区分（X-TREME / ENJOY マーク）
XTREME_IDS = {5, 6, 7, 12, 13, 18, 19, 20, 28, 29, 30, 31}
ENJOY_IDS = {1, 2, 3, 4, 10, 11, 14, 15, 16, 17, 21, 22, 23, 24, 25, 26, 27, 32, 33, 34, 35}

PREFS = ["北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県", "茨城県", "栃木県", "群馬県",
         "埼玉県", "千葉県", "東京都", "神奈川県", "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県",
         "岐阜県", "静岡県", "愛知県", "三重県", "滋賀県", "京都府", "大阪府", "兵庫県", "奈良県", "和歌山県",
         "鳥取県", "島根県", "岡山県", "広島県", "山口県", "徳島県", "香川県", "愛媛県", "高知県", "福岡県",
         "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県"]


def log(*a):
    print(*a, file=sys.stderr)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def clean(s):
    """前後の空白を落とし、空文字は None にする。改行コードは \n に揃える。"""
    if s is None:
        return None
    s = str(s).replace("\r\n", "\n").replace("\r", "\n").strip()
    return s or None


def norm_type(open_name):
    n = open_name or ""
    if n.startswith("G3大会"):
        return "G3大会"
    if "G2大会" in n:
        return "G2大会"
    if n.startswith("S1イベント"):
        return "S1イベント"
    if n.startswith("体験会"):
        return "体験会"
    if n.startswith("連勝バトル"):
        return "連勝バトル"
    if n.startswith("アンバサダーイベント"):
        return "アンバサダーイベント"
    return "その他"


def norm_format(open_name):
    n = open_name or ""
    if "チーム戦" in n:
        return "チーム戦"
    if "タッグ戦" in n:
        return "タッグ戦"
    return None


def norm_class(open_name, shikaku):
    n = open_name or ""
    if "レギュラー" in n:
        return "レギュラー"
    if "オープン" in n:
        return "オープン"
    s = unicodedata.normalize("NFKC", shikaku or "")
    if not s.strip():
        return "指定なし"
    if re.search(r"6歳[〜~～-]12歳|小学生限定|6[〜~～-]12歳", s):
        return "レギュラー"
    if "6歳以上" in s:
        return "オープン"
    return "その他"


def norm_price(p):
    p = clean(p)
    if p is None:
        return None
    z = unicodedata.normalize("NFKC", p).replace(" ", "")
    if z in ("0", "0円", "無料", "0円(無料)", "無料(0円)"):
        return "無料"
    return p


def norm_tel(t, shubetsu):
    t = clean(t)
    # 公式サイトは種別3・5のときだけ電話番号を出し、000-000-0000 はダミーとして出さない。同じ扱いにする。
    if t is None or t == "000-000-0000" or str(shubetsu) not in ("3", "5"):
        return None
    return t


def pref_of(addr):
    a = addr or ""
    for p in PREFS:
        if a.startswith(p):
            return p
    return None


def norm_addr(a):
    a = clean(a)
    if not a:
        return None
    a = re.sub(r"[ 　]+", " ", a)
    if a.upper() in ("NONE", "NULL", "なし", "-"):
        return None
    for p in PREFS:  # 「宮城県宮城県仙台市…」のような都道府県の二重を直す
        rest = a[len(p):].lstrip(" ") if a.startswith(p) else None
        if rest is not None and rest.startswith(p):
            a = p + rest[len(p):].lstrip(" ")
            break
    return a


def geo_candidates(addr):
    """住所の表記ゆれ・建物名で失敗しにくいよう、段階的に短くした候補を作る。"""
    z = unicodedata.normalize("NFKC", addr).replace(" ", "")
    cands = [z]
    m = re.match(r"^(.*?\d+(?:-\d+){0,3})", z)  # 番地までで打ち切る
    if m:
        cands.append(m.group(1))
    m = re.match(r"^(.*?(?:丁目|\d+-\d+))", z)  # 丁目・番地まで
    if m:
        cands.append(m.group(1))
    m = re.match(r"^(.*?[市区町村])", z)  # 最後の手段: 市区町村まで（精度が落ちる）
    if m:
        cands.append(m.group(1))
    out = []
    for c in cands:
        if c and c not in out:
            out.append(c)
    return out


def geocode(addr, cache, budget):
    if addr in cache:
        return cache[addr]
    if budget[0] <= 0:
        return None
    pref = pref_of(addr)
    result = {"lat": None, "lng": None, "level": None}
    cands = geo_candidates(addr)
    for i, c in enumerate(cands):
        budget[0] -= 1
        try:
            js = json.loads(fetch(GSI.format(urllib.parse.quote(c))))
        except Exception as e:  # 通信失敗はキャッシュしない
            log("geocode error", addr, e)
            return None
        time.sleep(0.25)
        hit = None
        for f in js:
            title = f.get("properties", {}).get("title", "")
            if pref is None or title.startswith(pref):
                hit = f
                break
        if hit:
            lng, lat = hit["geometry"]["coordinates"]
            level = "city" if i == len(cands) - 1 and re.search(r"[市区町村]$", c) and len(cands) > 1 else "address"
            result = {"lat": round(lat, 6), "lng": round(lng, 6), "level": level}
            break
    cache[addr] = result
    return result


def build_api(raw, fetched_at):
    events = []
    for e in raw:
        dt = datetime.strptime(e["start_date"], "%Y-%m-%d %H:%M") + timedelta(hours=9)  # API は UTC 格納
        date = dt.strftime("%Y-%m-%d")
        # 公式サイトは JST 0時ちょうどを「時刻なし」として表示しない。同じ扱いにする。
        time_s = None if dt.hour == 0 and dt.minute == 0 else dt.strftime("%H:%M")
        open_name = clean(e.get("event_type_open_name")) or ""
        type_label = clean(e.get("event_type_other")) or open_name
        shop = clean(e.get("shop_name"))
        organizer = None if (shop or "").startswith("【") else shop
        place_name = clean(e.get("place_name"))
        place_addr = norm_addr(e.get("place_address"))
        a2 = norm_addr(e.get("address2"))
        shop_addr = norm_addr((e.get("address1") or "") + (a2 or "")) if a2 else None
        venue_is_shop = not (place_name or place_addr)
        venue_name = place_name or shop
        venue_address = place_addr if not venue_is_shop else shop_addr
        annai = clean(e.get("annai"))
        needs, reasons = False, []
        if not venue_address:
            needs = True
            reasons.append("会場住所がデータに未登録")
        elif venue_is_shop and annai and re.search(r"【会場】|会場名[:：]|会場[:：]", annai):
            needs = True
            reasons.append("会場が案内文に記載されている可能性あり（店舗と別会場かもしれません）")
        if time_s is None:
            needs = True
            reasons.append("開始時刻が未公表")
        # 大会名が無いときは「種別（店舗名）」。クラス等はバッジで出すので名前には入れない
        title = clean(e.get("name")) or "{}（{}）".format(norm_type(open_name) if norm_type(open_name) != "その他" else type_label, organizer or venue_name or "")
        tid = e.get("event_type_id")
        u = e.get("uketsuke")
        cap = e.get("capacity")
        try:
            cap = int(cap) if cap not in (None, "") else None
        except ValueError:
            cap = None
        events.append({
            "id": int(e["id"]),
            "title": title,
            "type": norm_type(open_name),
            "type_label": type_label,
            "series": "X-TREME" if tid in XTREME_IDS else ("ENJOY" if tid in ENJOY_IDS else None),
            "format": norm_format(open_name),
            "class": norm_class(open_name, e.get("shikaku")),
            "shikaku": clean(e.get("shikaku")),
            "start_jst": dt.replace(tzinfo=JST).isoformat() if time_s else None,
            "end_time": None,
            "date": date,
            "time": time_s,
            "weekday": WEEK[dt.weekday()],
            "venue_name": venue_name,
            "venue_address": venue_address,
            "venue_is_shop": venue_is_shop,
            "prefecture": clean(e.get("place_address1")) if not venue_is_shop and clean(e.get("place_address1")) else (pref_of(venue_address) or clean(e.get("address1"))),
            "organizer": organizer,
            "tel": norm_tel(e.get("tel"), e.get("event_shubetsu")),
            "capacity": cap,
            "price": norm_price(e.get("price") or e.get("fee")),
            "entry_method": clean(e.get("houhou")),
            "same_day_entry": True if str(u) == "1" else (False if str(u) == "0" else None),
            "entry_start": None,
            "entry_end": None,
            "media": clean(e.get("media")),
            "keishiki": clean(e.get("keishiki")),
            "motimono": clean(e.get("motimono")),
            "annai": annai,
            "tyuui": clean(e.get("tyuui")),
            "needs_check": needs,
            "check_reason": "／".join(reasons) or None,
            "source_url": clean(e.get("detail_link_url")) or DETAIL.format(e["id"]),
            "fetched_at": fetched_at,
            "_shop_address": shop_addr,
        })
    return events


def main():
    refresh = "--refresh" in sys.argv
    if refresh or not os.path.exists(RAW):
        log("公式APIを取得します（1回）")
        body = fetch(API)
        js = json.loads(body)
        if not js.get("events"):
            log("APIの応答に events がありません。前回のデータを使い続けます。")
            sys.exit(1)
        with open(RAW, "wb") as f:
            f.write(body)
        fetched = datetime.now(JST)
    else:
        fetched = datetime.fromtimestamp(os.path.getmtime(RAW), JST)
    fetched_at = fetched.strftime("%Y-%m-%d %H:%M JST")
    raw = json.load(open(RAW, encoding="utf-8"))["events"]
    events = build_api(raw, fetched_at)
    log("API分", len(events), "件")

    if os.path.exists(STATIC):
        static = json.load(open(STATIC, encoding="utf-8"))
        min_date = min(e["date"] for e in events)
        keys1 = {(e["date"], e["time"], e["title"]) for e in events}
        keys2 = {(e["date"], e["time"], e["type"]) for e in events}
        added = dup = old = 0
        for s in static:
            if s["date"] < min_date:
                old += 1
                continue
            if (s["date"], s["time"], s["title"]) in keys1 or (s["date"], s["time"], s["type"]) in keys2:
                dup += 1
                continue
            s.setdefault("fetched_at", fetched_at)
            events.append(s)
            added += 1
        log("静的分 追加", added, "重複除外", dup, "期間外", old)

    cache = json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {}
    budget = [4000]
    for i, e in enumerate(events):
        lat = lng = src = None
        for addr, kind in ((e.get("venue_address"), "venue"), (e.get("_shop_address"), "shop")):
            if not addr or (kind == "venue" and e.get("venue_address") is None):
                continue
            g = geocode(addr, cache, budget)
            if g and g.get("lat") is not None:
                lat, lng, src = g["lat"], g["lng"], kind if g.get("level") == "address" else kind + "_city"
                break
        e["lat"], e["lng"], e["coord_source"] = lat, lng, src
        if src and src.endswith("_city"):
            e["needs_check"] = True
            e["check_reason"] = "／".join(filter(None, [e.get("check_reason"), "地図の位置は市区町村の中心（おおよそ）"]))
        e.pop("_shop_address", None)
        if i % 200 == 0:
            json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False, indent=0)

    events.sort(key=lambda e: (e["date"], e["time"] or "99:99", e["id"]))
    ids = [e["id"] for e in events]
    assert len(ids) == len(set(ids)), "id が重複しています"
    for e in events:
        assert e["source_url"] and e["fetched_at"], e["id"]
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(events, f, ensure_ascii=False, separators=(",", ":"))

    from collections import Counter
    meta = {
        "fetched_at": fetched_at,
        "count": len(events),
        "date_min": events[0]["date"],
        "date_max": events[-1]["date"],
        "types": Counter(e["type"] for e in events).most_common(),
        "with_coord": sum(1 for e in events if e["lat"] is not None),
        "needs_check": sum(1 for e in events if e["needs_check"]),
        "size_bytes": os.path.getsize(OUT),
    }
    json.dump(meta, open(META, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    log(json.dumps(meta, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
