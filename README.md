# 每日台美熱門簡報 → Slack

把多個來源的熱門內容整理成一則 Slack 訊息，每天自動推播。
主檔案是 `daily_digest.py`（取代舊的 `trends_to_slack.py`）。

## 來源可靠度分層

| 來源 | 地區 | 取得方式 | 可靠度 | 預設 |
|------|------|----------|--------|------|
| Google 熱搜 | TW / US | 官方 Trending Now RSS | 高 | 開 |
| YouTube 發燒 | TW / US | 官方 Data API v3（免費 key） | 高 | 有填 key 才開 |
| Reddit r/popular | US | Atom RSS（一天一抓） | 中高 | 開 |
| PTT 熱門 | TW | 網頁版 pttweb 端點（爬蟲） | 低・易壞 | 關 |
| Dcard 熱門 | TW | 非官方 API（Cloudflare 易擋） | 低・易壞 | 關 |
| X trending | US | 無免費路徑 | — | 未實作 |
| Threads 脆 | TW | 無公開 trending 端點 | — | 未實作 |

## 檔案放置

```
你的 repo/
├── daily_digest.py
└── .github/workflows/daily-trends.yml
```

## 必做設定

1. **Slack Webhook** → 存成 GitHub Secret `SLACK_WEBHOOK_URL`
   （repo → Settings → Secrets and variables → Actions → New repository secret）

2. 推上 GitHub → Actions 分頁 → Run workflow 手動測一次。

只做這兩步，就會有 Google 熱搜（台美）+ Reddit r/popular。

## 開啟 YouTube 發燒影片（建議，官方且穩定）

1. 到 Google Cloud Console 建一個專案，啟用 **YouTube Data API v3**。
2. 建立 API key，存成 GitHub Secret `YOUTUBE_API_KEY`。
3. 完成。免費額度每天 10,000 units，這個用途一天用不到 10 units。

## 開啟第二層（PTT / Dcard，自行承擔易壞風險）

在 workflow 的 env 把 `ENABLE_PTT` 或 `ENABLE_DCARD` 改成 `"1"`。
注意：

- **Dcard** 受 Cloudflare 保護，GitHub Actions 機房 IP 常被 403。
  若一直失敗，改走自架代理或 **Apify 的 Dcard actor**。
- **PTT** 沒有官方熱門 feed，腳本抓的是 pttweb 端點，**欄位與網址隨時可能改版**。
  失敗很正常，請用實際回應調整 `ptt_hot()` 裡的解析。

## 沒有免費路徑的兩個（X / Threads）

這兩個刻意不假裝實作，給你目前可行的接法：

- **X trending**：X API 2026 年 2 月起取消免費層、改 pay-per-use，且 trends
  端點不在便宜方案內。可行做法：(a) 付費第三方 X data API；(b) 爬 trends24.in
  的台/美 Twitter trends 頁面（脆弱，需自行維護）。
- **Threads 脆**：沒有公開的熱門/趨勢端點。實務上用 **Apify 的 Threads actor**
  撈熱門貼文，再照 `daily_digest.py` 的來源函式格式接進 registry。

## 加新來源的方式

每個來源就是一個函式，回傳一串
`{"title": ..., "meta": ..., "url": ...}`，再到 `build_registry()` 註冊一行即可。
壞掉的來源會被 try/except 接住、只跳過該區塊，不影響其他來源。

## 本地測試

```bash
pip install requests
export SLACK_WEBHOOK_URL="https://hooks.slack.com/services/..."
export YOUTUBE_API_KEY="..."   # 選填
python daily_digest.py
```

## 時間設定

cron 是 UTC：`0 0 * * *` = 台灣 08:00；想改台灣 09:00 就設 `0 1 * * *`。
