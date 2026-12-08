"""
把 events.json 塞進 map_template.html，產生可以直接用瀏覽器開的 map.html

用法：python make_map.py [events.json] [map_template.html] [map.html]
"""
import json
import sys

events_path = sys.argv[1] if len(sys.argv) > 1 else "events.json"
template_path = sys.argv[2] if len(sys.argv) > 2 else "map_template.html"
out_path = sys.argv[3] if len(sys.argv) > 3 else "map.html"

with open(events_path, encoding="utf-8") as f:
    data = json.load(f)

# 放進 <script> 裡，要避免資料中的 "</script>" 提前結束標籤
payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

with open(template_path, encoding="utf-8") as f:
    html = f.read()

with open(out_path, "w", encoding="utf-8") as f:
    f.write(html.replace("__EVENTS_JSON__", payload))

print(f"已產生 {out_path}（{data.get('count', len(data.get('events', [])))} 筆活動）")
