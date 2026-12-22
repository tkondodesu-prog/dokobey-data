#!/usr/bin/env python3
"""どこベイ 静的ページ（G1予選・GP決勝）の抽出

使い方:
  python3 scripts/build_static.py            # data/static_raw/ の保存済みHTMLから再生成
  python3 scripts/build_static.py --refresh  # 対象ページを各1回だけ取得し直す

出力: data/static_events.json（build_data.py がマージする）
ページ構造が変わって抽出が0件になったら、標準エラーに「0件」と出して気付けるようにしている。
"""
import html
import json
import os
import re
import sys
import urllib.request
import zlib
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAWDIR = os.path.join(ROOT, "data", "static_raw")
OUT = os.path.join(ROOT, "data", "static_events.json")
BASE = "https://beyblade.takaratomy.co.jp/beyblade-x/event/{}.html"
UA = "Mozilla/5.0 (DokoBey data builder; daily)"
JST = timezone(timedelta(hours=9))
WEEK = "月火水木金土日"
PAGES = ["g1_pre2026_27", "g1_jcs2027"]

PREF_OF_CITY = {"東京": "東京都", "大阪": "大阪府", "愛知": "愛知県", "新潟": "新潟県", "福岡": "福岡県",
                "宮城": "宮城県", "北海道": "北海道", "広島": "広島県", "京都": "京都府", "神奈川": "神奈川県"}


def log(*a):
    print(*a, file=sys.stderr)


def lines_of(name, refresh):
    path = os.path.join(RAWDIR, name + ".html")
    if refresh or not os.path.exists(path):
        req = urllib.request.Request(BASE.format(name), headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read()
        os.makedirs(RAWDIR, exist_ok=True)
        open(path, "wb").write(body)
    t = open(path, encoding="utf-8", errors="ignore").read()
    t = re.sub(r"(?s)<script.*?</script>|<style.*?</style>", "", t)
    t = re.sub(r"<br\s*/?>", "\n", t)
    t = re.sub(r"<[^>]+>", "\n", t)
    t = html.unescape(t)
    return [l.strip() for l in t.split("\n") if l.strip()]


DATE_RE = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日（[^）]*）\s*(?:(\d{1,2}):(\d{2})\s*[～~〜-]\s*(\d{1,2}):(\d{2}))?")


def ymd(m):
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def section(lines, head, stop_heads):
    """見出し head の次の行から、stop_heads のどれかが出るまでの行を返す。"""
    try:
        i = lines.index(head)
    except ValueError:
        return []
    out = []
    for l in lines[i + 1:]:
        if l in stop_heads:
            break
        out.append(l)
    return out


def parse_g1(lines, url):
    heads = ["開催日時", "開催場所", "参加資格", "参加費", "当選者提供品", "定員"]
    sched = section(lines, "開催日時", heads)
    shikaku = section(lines, "参加資格", heads)
    fee = section(lines, "参加費", heads)
    cap = section(lines, "定員", heads)
    venue_note = " ".join(section(lines, "開催場所", heads)) or None

    def by_class(sec):
        cur, out = None, {}
        for l in sec:
            if l in ("レギュラークラス", "オープンクラス"):
                cur = l.replace("クラス", "")
                continue
            if cur and cur not in out and not l.startswith("※"):
                out[cur] = l
        return out

    shikaku_c = by_class(shikaku)
    fee_c = by_class(fee)
    cap_n = None
    for l in cap:
        m = re.search(r"(\d+)名", l)
        if m:
            cap_n = int(m.group(1))
            break

    # 応募期間: 「◯◯予選 G1◯◯」→「開催日時：」→ 日付 →「応募期間：」→ 期間
    periods = {}
    for i, l in enumerate(lines):
        if l == "応募期間：" and i + 1 < len(lines):
            m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日（[^）]*）[～~〜](?:(\d{4})年)?(\d{1,2})月(\d{1,2})日（[^）]*）\s*(\d{1,2}):(\d{2})", lines[i + 1])
            name = None
            for j in range(i - 1, max(0, i - 6), -1):
                if re.match(r"^\S+予選 G1\S+$", lines[j]):
                    name = lines[j]
                    break
            if m and name:
                y2 = int(m.group(4) or m.group(1))
                start = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                end = datetime(y2, int(m.group(5)), int(m.group(6)), int(m.group(7)), int(m.group(8)), tzinfo=JST)
                periods[name] = (start.isoformat(), end.isoformat())

    events, cur = [], None
    for l in sched:
        if l in ("レギュラークラス", "オープンクラス"):
            cur = l.replace("クラス", "")
            continue
        m = re.match(r"^(\S+予選) (G1(\S+?)) (.*)$", l)
        if not (m and cur):
            continue
        d = DATE_RE.search(m.group(4))
        if not d:
            continue
        day = ymd(d)
        t = "{:02d}:{}".format(int(d.group(4)), d.group(5)) if d.group(4) else None
        et = "{:02d}:{}".format(int(d.group(6)), d.group(7)) if d.group(6) else None
        name = "{} {}".format(m.group(1), m.group(2))
        ps = periods.get(name, (None, None))
        city = m.group(3)
        events.append({
            "title": "X-TREME CUP G1 2026-27 {}（{}クラス）".format(name, cur),
            "type": "G1大会",
            "type_label": "G1大会{}".format(cur),
            "series": "X-TREME",
            "format": None,
            "class": cur,
            "shikaku": shikaku_c.get(cur),
            "start_jst": datetime(day.year, day.month, day.day, int(t[:2]), int(t[3:]), tzinfo=JST).isoformat() if t else None,
            "end_time": et,
            "date": day.isoformat(),
            "time": t,
            "weekday": WEEK[day.weekday()],
            "venue_name": "会場非公開（当選者に個別連絡）",
            "venue_address": None,
            "venue_is_shop": False,
            "prefecture": PREF_OF_CITY.get(city),
            "organizer": "タカラトミー（ベイブレードエックス事務局）",
            "tel": None,
            "capacity": cap_n,
            "price": fee_c.get(cur),
            "entry_method": "事前応募制（応募多数の場合は抽選）。公式ページのエントリーフォームから応募",
            "same_day_entry": False,
            "entry_start": ps[0],
            "entry_end": ps[1],
            "media": None,
            "keishiki": None,
            "motimono": None,
            "annai": venue_note,
            "tyuui": None,
            "needs_check": True,
            "check_reason": "会場は非公開（当選者に個別連絡）",
            "source_url": url,
            "source_kind": "static",
        })
    return events


def parse_gp(lines, url):
    heads = ["開催日時", "開催場所", "参加資格", "大会ルール"]
    sched = section(lines, "開催日時", heads)
    place = section(lines, "開催場所", heads)
    shikaku = section(lines, "参加資格", heads)
    out = []
    for l in sched:
        d = DATE_RE.search(l)
        if not d:
            continue
        day = ymd(d)
        t = "{:02d}:{}".format(int(d.group(4)), d.group(5)) if d.group(4) else None
        title = None
        for x in lines[:5]:
            m = re.search(r"「(BEYBLADE X GP[^」]+)」", x)
            if m:
                title = m.group(1)
                break
        out.append({
            "title": title or "BEYBLADE X GP",
            "type": "GP大会",
            "type_label": "GP大会",
            "series": "X-TREME",
            "format": None,
            "class": "その他",
            "shikaku": "／".join(shikaku[:4]) or None,
            "start_jst": None,
            "end_time": None,
            "date": day.isoformat(),
            "time": t,
            "weekday": WEEK[day.weekday()],
            "venue_name": place[0] if place else None,
            "venue_address": None,
            "venue_is_shop": False,
            "prefecture": "東京都" if place and "東京" in place[0] else None,
            "organizer": "タカラトミー（ベイブレードエックス事務局）",
            "tel": None,
            "capacity": None,
            "price": None,
            "entry_method": "出場資格者のみ（一般応募なし）",
            "same_day_entry": False,
            "entry_start": None,
            "entry_end": None,
            "media": None,
            "keishiki": None,
            "motimono": None,
            "annai": None,
            "tyuui": None,
            "needs_check": True,
            "check_reason": "開始時刻・会場詳細は未公表",
            "source_url": url,
            "source_kind": "static",
        })
        break
    return out


def main():
    refresh = "--refresh" in sys.argv
    allev = []
    for name in PAGES:
        url = BASE.format(name)
        lines = lines_of(name, refresh)
        evs = parse_gp(lines, url) if "jcs" in name else parse_g1(lines, url)
        log("{}: {}件".format(name, len(evs)) + ("  ← 0件です。ページ構造の変更を確認してください" if not evs else ""))
        allev.extend(evs)
    # ID は（日付・タイトル）のハッシュから決める。ページから別の大会が消えても番号がずれず、
    # お気に入りや将来のバトル記録の紐付けが壊れない。範囲 900000〜989999（API側は5桁なので衝突しない）。
    allev.sort(key=lambda e: (e["date"], e["time"] or "99:99", e["title"]))
    used = set()
    for e in allev:
        n = 900000 + zlib.crc32("{}|{}".format(e["date"], e["title"]).encode("utf-8")) % 90000
        while n in used:
            n += 1
        used.add(n)
        e["id"] = n
    json.dump(allev, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    log("合計", len(allev), "件 →", OUT)


if __name__ == "__main__":
    main()
