# 台灣活動地圖

在地圖上查全台灣最近有什麼活動。資料來源：交通部觀光署「活動 - 觀光資訊資料庫」（https://data.gov.tw/dataset/7778）。

## 檔案

| 檔案 | 用途 |
|---|---|
| `build_events.py` | 下載觀光署資料，篩選、組連結、去重，輸出 `events.json` |
| `make_map.py` | 把 `events.json` 放進 `map_template.html`，產生網頁 |
| `map_template.html` | 地圖畫面（Leaflet） |
| `pwa/` | 加到手機主畫面用的圖示、manifest、Service Worker |
| `.github/workflows/update.yml` | GitHub Actions：每天自動更新並發布到 GitHub Pages |

## 在自己電腦上跑

```
python build_events.py --report
python make_map.py
```

然後用瀏覽器打開 `map.html`。

## 自動更新

GitHub Actions 每天台灣時間早上 04:23 會自動執行，也可以到 Actions 頁面按「Run workflow」手動執行。
注意：repo 超過 60 天沒有任何更新，GitHub 會自動暫停排程，到 Actions 頁面重新啟用即可。
