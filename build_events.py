"""
把交通部觀光署「活動 - 觀光資訊資料庫」的 EventList.json 轉成 APP 用的精簡 events.json

用法：
    python build_events.py                                # 從 SOURCE_URL 下載（要先填網址）
    python build_events.py EventList.json                 # 讀本機檔案
    python build_events.py https://.../EventList.json     # 從指定網址下載
    python build_events.py EventList.json -o events.json --report

輸出（events.json）：
{
  "generated_at": "...",       # 這份檔案產生的時間
  "source_updated_at": "...",  # 觀光署資料的更新時間
  "count": 113,
  "events": [ {id, city, town, title, start, end, address, lat, lng, image,
               url(官網，可能是 null), url_type, map_url(Google 地圖，一定有), classes,
               merged_ids(有合併重複活動時才有)}, ... ]
}
"""

import argparse
import io
import json
import math
import os
import zipfile
import re
import sys
from difflib import SequenceMatcher
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone

TW = timezone(timedelta(hours=8))

# 觀光署「活動 - 觀光資訊資料庫」的下載網址（資料集頁面：https://data.gov.tw/dataset/7778）
# 下載下來是 zip 壓縮檔，程式會自動解壓縮、讀出裡面的 JSON
SOURCE_URL = "https://media.taiwan.net.tw/XMLReleaseAll_public/v2.0/Zh_tw/Event-json.zip"
# 每次下載成功都會存一份在這裡；下次下載失敗（網站掛了、沒網路）就用這份
CACHE_PATH = "EventList.json"

# ---------------------------------------------------------------------------
# 縣市旅遊網的活動詳細頁網址樣板
#
# key 是 EventID 中間那段「發布機關代碼」，不是縣市名稱：
#   Event_397000000A_007952  ->  機關代碼 397000000A（高雄市政府），編號 007952
# 只有縣市政府自己發布的活動，編號才會對應到該縣市旅遊網的頁面；
# 觀光署（A15010000H）或各國家風景區（A150101xxH…）發布的活動即使在高雄，
# 編號也不是 khh.travel 的編號，所以不能用縣市來對應。
#
# {id} 會被換成 EventID 最後一段的編號（保留前面的 0，例如 007952）；
# 如果某個網站不吃前導零，樣板改用 {num}（例如 7952）。
# 填 None 代表沒有可用的詳細頁格式，該活動就沒有官網連結（只顯示 Google 地圖）。
# 基隆市：旅遊網的活動會直接連到各場館網站，無法用 ID 組網址，所以不設樣板。
# ---------------------------------------------------------------------------
AGENCY_URL_TEMPLATES = {
    "397000000A": "https://khh.travel/zh-tw/event/calendardetail/{id}/",  # 高雄市（已確認）
    "382000000A": "https://newtaipei.travel/zh-tw/calendar/detail/{id}/",  # 新北市
    "387000000A": "https://travel.taichung.gov.tw/zh-tw/event/activitydetail/{id}/",  # 臺中市
    "395000000A": "https://www.twtainan.net/zh-tw/event/activitydetail/{id}/",  # 臺南市
    "376430000A": "https://travel.tycg.gov.tw/zh-tw/event/calendardetail/{id}/",  # 桃園市
    "376420000A": None,  # 宜蘭縣（旅遊網沒有用 ID 的活動詳細頁）
    "376440000A": None,  # 新竹縣
    "376470000A": None,  # 彰化縣
    "376490000A": None,  # 雲林縣
    "376540000A": "https://tour.taitung.gov.tw/zh-tw/event-calendar/details/{id}/",  # 臺東縣
    "376550000A": "https://hualien.travel/zh-tw/event/{num}/",  # 花蓮縣（不吃前導零：001119 -> 1119）
    "371020000A": None,  # 金門縣（旅遊網的編號和 API 的 EventID 對不上）
}

# 台灣本島 + 澎湖 + 金門 + 馬祖 + 蘭嶼綠島 的經緯度範圍（金門經度約 118.3，馬祖緯度約 26.2）
LAT_RANGE = (21.8, 26.5)
LNG_RANGE = (118.0, 122.1)

# 查詢範圍：今年 1/1 起，到今年 12/31；
# 如果「本月往後 MONTHS_AHEAD 個月」已經跨到明年，就延長到明年前 MONTHS_AHEAD 個月（明年 3/31）
#   2026/05、2026/09 -> 2026/01/01 ~ 2026/12/31
#   2026/10、11、12  -> 2026/01/01 ~ 2027/03/31
MONTHS_AHEAD = 3

# 結束日期超過「今天 + 這麼多年」就視為資料錯誤（目前資料最晚合理的是 2028 年）
MAX_YEARS_AHEAD = 3


def parse_bytes(body: bytes):
    """把下載或讀到的內容轉成 dict。zip 檔（開頭是 PK）會先解壓縮，取裡面的 .json。
    回傳 (資料, JSON 原始內容)，JSON 原始內容拿來存備份"""
    if body[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".json")]
            if not names:
                raise ValueError(f"zip 裡沒有 .json 檔（裡面有：{z.namelist()}）")
            body = z.read(names[0])
    return json.loads(body.decode("utf-8-sig")), body


def load(source: str, cache_path: str = CACHE_PATH) -> dict:
    """
    source 是網址：下載，成功就順便存一份到 cache_path；下載失敗時改用上次存的那份
    source 是檔案路徑：直接讀
    """
    if source.startswith(("http://", "https://")):
        try:
            req = urllib.request.Request(source, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read()
            data, json_body = parse_bytes(body)
            with open(cache_path, "wb") as f:
                f.write(json_body)
            print(f"已下載最新資料，並存一份到 {cache_path}", file=sys.stderr)
            return data
        except Exception as err:
            if os.path.exists(cache_path):
                print(f"下載失敗（{err}），改用上次存的 {cache_path}", file=sys.stderr)
                return load(cache_path)
            sys.exit(f"下載失敗（{err}），本機也沒有 {cache_path} 可以用")
    if not os.path.exists(source):
        sys.exit(f"找不到檔案：{source}\n可以改給 API 網址，或在程式最上面的 SOURCE_URL 填入網址後直接執行")
    with open(source, "rb") as f:          # .json 或 .zip 都可以
        return parse_bytes(f.read())[0]


def parse_dt(s):
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=TW)


def split_event_id(event_id: str):
    """Event_397000000A_007952 -> ('397000000A', '007952')"""
    parts = (event_id or "").split("_")
    if len(parts) >= 3:
        return parts[1], parts[2]
    return None, None


def build_url(e: dict):
    """官網連結，回傳 (url, url_type)。url_type: official / city_site；都沒有就回傳 (None, None)，APP 就不顯示官網按鈕"""
    if e.get("WebsiteURL"):
        return e["WebsiteURL"], "official"
    agency, num = split_event_id(e.get("EventID"))
    template = AGENCY_URL_TEMPLATES.get(agency)
    if template and num:
        return template.format(id=num, num=num.lstrip("0") or "0"), "city_site"
    return None, None


def build_map_url(lat, lng):
    """Google 地圖連結：每筆活動都有經緯度，所以一定有"""
    return f"https://www.google.com/maps/search/?api=1&query={lat},{lng}"


def query_range(now: datetime):
    """回傳 (範圍開始, 範圍結束)"""
    start = datetime(now.year, 1, 1, tzinfo=TW)
    if now.month + MONTHS_AHEAD > 12:
        # 明年第 MONTHS_AHEAD 個月的月底 = 明年第 MONTHS_AHEAD+1 個月的 1 號往前 1 秒
        end = datetime(now.year + 1, MONTHS_AHEAD + 1, 1, tzinfo=TW) - timedelta(seconds=1)
    else:
        end = datetime(now.year + 1, 1, 1, tzinfo=TW) - timedelta(seconds=1)
    return start, end


def transform(raw: dict, now: datetime):
    kept, skipped = [], Counter()
    since, until = query_range(now)
    for e in raw.get("Events", []):
        start, end = parse_dt(e.get("StartDateTime")), parse_dt(e.get("EndDateTime"))
        if end is None:
            skipped["沒有結束日期"] += 1
            continue
        # 日期異常：結束日期在 MAX_YEARS_AHEAD 年以後（例如 2126 年）、早於 2000 年（例如 1970-01-01 這種預設值），
        # 或開始日期比結束日期晚
        if (end > now + timedelta(days=365 * MAX_YEARS_AHEAD) or end.year < 2000
                or (start and (start.year < 2000 or start > end))):
            skipped["日期異常"] += 1
            continue
        if end < since:
            skipped["今年以前就結束"] += 1
            continue
        if start and start > until:
            skipped[f"查詢範圍（到 {until:%Y/%m/%d}）以後才開始"] += 1
            continue
        if e.get("EventStatus") not in (None, "", "EventScheduled"):   # 取消、延期的不顯示
            skipped[f"狀態 {e.get('EventStatus')}"] += 1
            continue

        lat, lng = e.get("PositionLat"), e.get("PositionLon")
        if not (isinstance(lat, (int, float)) and isinstance(lng, (int, float))
                and LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LNG_RANGE[0] <= lng <= LNG_RANGE[1]):
            skipped["座標缺少或不在台灣範圍"] += 1
            continue

        addr = e.get("PostalAddress") or {}
        url, url_type = build_url(e)
        images = e.get("Images") or []

        kept.append({
            "id": e["EventID"],
            "city": addr.get("City") or "",
            "town": addr.get("Town") or "",
            "title": (e.get("EventName") or "").strip(),
            "start": start.isoformat() if start else None,
            "end": end.isoformat(),
            "address": f"{addr.get('City') or ''}{addr.get('Town') or ''}{addr.get('StreetAddress') or ''}",
            "lat": lat,
            "lng": lng,
            "image": images[0].get("URL") if images else None,
            "url": url,
            "url_type": url_type,
            "map_url": build_map_url(lat, lng),
            "classes": e.get("EventClasses") or [],
        })

    kept.sort(key=lambda x: (x["start"] or "", x["id"]))
    return kept, skipped


# ---------------------------------------------------------------------------
# 去重：同一個活動可能同時由縣市政府、觀光署、國家風景區各發布一筆
# 判定為重複：開始、結束日期都相同，而且
#   (1) 名稱去掉年份和標點後完全相同（不管縣市和距離），或
#   (2) 同縣市 + 距離 3 公里內 + 名稱相似
# 保留連結最好的那筆（official > city_site > 沒有官網），其他的 ID 記在 merged_ids
# ---------------------------------------------------------------------------
URL_RANK = {"official": 0, "city_site": 1, None: 2}


def _norm_name(s: str) -> str:
    s = re.sub(r"\d{4}(-\d{4})?", "", s)               # 去掉年份 2026、2026-2027
    s = re.sub(r"[\s\W_第屆]+", "", s)                  # 去掉空白與標點
    return s.replace("臺", "台")                         # 臺、台視為同一字


def _similar(a: str, b: str) -> bool:
    a, b = _norm_name(a), _norm_name(b)
    if not a or not b:
        return False
    return a in b or b in a or SequenceMatcher(None, a, b).ratio() >= 0.7


def _km(a, b) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, (a["lat"], a["lng"], b["lat"], b["lng"]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def _is_dup(a, b) -> bool:
    # 跨縣市活動（例如雲嘉南觀鳥）各機關會填不同的座標和縣市，所以名稱完全相同時不看距離
    if _norm_name(a["title"]) == _norm_name(b["title"]):
        return True
    return a["city"] == b["city"] and _km(a, b) <= 3 and _similar(a["title"], b["title"])


def dedupe(events):
    merged_pairs = []

    # 同樣的開始、結束日期 + 名稱相同或相近 -> 同一個活動，保留連結最好的
    groups = {}
    for ev in events:
        groups.setdefault(((ev["start"] or "")[:10], ev["end"][:10]), []).append(ev)
    result = []
    for group in groups.values():
        group.sort(key=lambda e: URL_RANK[e["url_type"]])   # 連結最好的排前面
        kept = []
        for ev in group:
            dup_of = next((k for k in kept if _is_dup(k, ev)), None)
            if dup_of:
                dup_of.setdefault("merged_ids", []).append(ev["id"])
                merged_pairs.append((dup_of["title"], ev["title"], "名稱相同或相近"))
            else:
                kept.append(ev)
        result.extend(kept)

    result.sort(key=lambda x: (x["start"] or "", x["id"]))
    return result, merged_pairs


def print_report(raw_count, events, skipped):
    print(f"原始活動數：{raw_count}")
    print(f"保留（在查詢範圍內、正常舉辦、座標有效）：{len(events)}")
    for reason, n in skipped.most_common():
        print(f"  排除 - {reason}：{n}")

    print("\n各縣市保留數 / 官網連結來源（official 官方網址、city_site 縣市旅遊網、none 沒有官網只顯示地圖）")
    by_city = {}
    for ev in events:
        by_city.setdefault(ev["city"] or "(未填)", Counter())[ev["url_type"] or "none"] += 1
    for city, c in sorted(by_city.items(), key=lambda kv: -sum(kv[1].values())):
        print(f"  {city:<5} {sum(c.values()):>4}   " +
              "  ".join(f"{k}:{c[k]}" for k in ("official", "city_site", "none") if c[k]))

    missing = Counter(split_event_id(ev["id"])[0] for ev in events if ev["url"] is None)
    if missing:
        print("\n沒有官網連結的活動，依發布機關代碼（填好 AGENCY_URL_TEMPLATES 可以改善縣市政府這幾類）：")
        for agency, n in missing.most_common():
            note = "縣市政府，待填樣板" if agency in AGENCY_URL_TEMPLATES else "觀光署 / 國家風景區"
            print(f"  {agency}  {n:>3}  ({note})")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("source", nargs="?", default=SOURCE_URL,
                   help="EventList.json 的路徑或網址；不填就用 SOURCE_URL")
    p.add_argument("-o", "--output", default="events.json")
    p.add_argument("--report", action="store_true", help="印出統計報告")
    args = p.parse_args()

    if not args.source:
        sys.exit("請在程式最上面的 SOURCE_URL 填入觀光署活動資料的網址，或執行時指定檔案路徑")
    raw = load(args.source)
    now = datetime.now(TW)
    events, skipped = transform(raw, now)
    events, merged_pairs = dedupe(events)
    skipped["重複活動（已合併）"] += len(merged_pairs)

    since, until = query_range(now)
    out = {
        "generated_at": now.isoformat(timespec="seconds"),
        "range_start": since.isoformat(),
        "range_end": until.isoformat(),
        "source_updated_at": raw.get("UpdateTime"),
        "count": len(events),
        "events": events,
    }
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    print(f"已輸出 {len(events)} 筆到 {args.output}", file=sys.stderr)
    if args.report:
        print_report(len(raw.get("Events", [])), events, skipped)
        if merged_pairs:
            print("\n合併的重複活動（保留 ← 併入）：")
            for kept, dropped, why in merged_pairs:
                print(f"  {kept}  ←  {dropped}（{why}）")


if __name__ == "__main__":
    main()
