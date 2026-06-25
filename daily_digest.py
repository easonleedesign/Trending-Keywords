#!/usr/bin/env python3
"""
每日台美熱門簡報 -> Slack（多來源整合版，取代 trends_to_slack.py）

來源分三層可靠度：
  第一層（預設開）：Google 熱搜 RSS、YouTube 發燒（官方 API）、Reddit r/popular RSS
  第二層（預設關，best-effort 爬蟲）：PTT 熱門、Dcard 熱門
  第三層（沒有免費路徑，僅留接點）：X trending、Threads 脆

每個來源各自獨立、各自 try/except；單一來源失敗只會被跳過，不影響其他來源。

環境變數：
  SLACK_WEBHOOK_URL   (必填)  Slack Incoming Webhook
  YOUTUBE_API_KEY     (選填)  有填才會抓 YouTube 發燒影片
  TOP_N               (選填)  每個來源顯示幾筆，預設 8
  ENABLE_PTT          (選填)  "1" 開啟 PTT（best-effort），預設 "0"
  ENABLE_DCARD        (選填)  "1" 開啟 Dcard（best-effort），預設 "0"
  REDDIT_USER_AGENT   (選填)  Reddit 要求帶可辨識的 UA，建議填成 "app/1.0 by /u/你的帳號"
"""

import os
import re
import sys
import html
import json
import xml.etree.ElementTree as ET

import requests

TIMEOUT = 20
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

# ---- 共用：正規化後的單筆資料長這樣 -------------------------------------
# {"title": str, "meta": str, "url": str}


def _http_get(url, headers=None):
    h = {"User-Agent": BROWSER_UA}
    if headers:
        h.update(headers)
    resp = requests.get(url, headers=h, timeout=TIMEOUT)
    resp.raise_for_status()
    return resp


# ============================================================
# 第一層：穩定來源
# ============================================================

HT_NS = "{https://trends.google.com/trending/rss}"


def google_trends(geo, top_n):
    """Google Trends Trending Now RSS"""
    resp = _http_get(f"https://trends.google.com/trending/rss?geo={geo}")
    root = ET.fromstring(resp.content)
    out = []
    for item in root.iter("item"):
        kw = (item.findtext("title") or "").strip()
        if not kw:
            continue
        traffic = (item.findtext(f"{HT_NS}approx_traffic") or "").strip()
        url = ""
        news = item.find(f"{HT_NS}news_item")
        if news is not None:
            url = (news.findtext(f"{HT_NS}news_item_url") or "").strip()
        out.append({"title": kw, "meta": traffic, "url": url})
        if len(out) >= top_n:
            break
    return out


def youtube_popular(region, top_n, api_key):
    """YouTube 發燒影片（官方 Data API v3，chart=mostPopular）"""
    url = (
        "https://www.googleapis.com/youtube/v3/videos"
        f"?part=snippet&chart=mostPopular&regionCode={region}"
        f"&maxResults={min(top_n, 50)}&key={api_key}"
    )
    data = _http_get(url).json()
    out = []
    for it in data.get("items", []):
        sn = it.get("snippet", {})
        vid = it.get("id", "")
        title = html.unescape((sn.get("title") or "").strip())
        channel = (sn.get("channelTitle") or "").strip()
        out.append(
            {
                "title": title,
                "meta": channel,
                "url": f"https://youtu.be/{vid}" if vid else "",
            }
        )
        if len(out) >= top_n:
            break
    return out


ATOM_NS = "{http://www.w3.org/2005/Atom}"


def reddit_popular(top_n, user_agent):
    """Reddit r/popular（Atom RSS）。一天一抓，避免 2026/6 起的限流。"""
    resp = _http_get(
        "https://www.reddit.com/r/popular/.rss",
        headers={"User-Agent": user_agent},
    )
    root = ET.fromstring(resp.content)
    out = []
    for entry in root.iter(f"{ATOM_NS}entry"):
        title = (entry.findtext(f"{ATOM_NS}title") or "").strip()
        link_el = entry.find(f"{ATOM_NS}link")
        url = link_el.get("href", "") if link_el is not None else ""
        if not title:
            continue
        # 從 URL 撈出 subreddit 當 meta，例如 /r/AskReddit/...
        m = re.search(r"/r/([^/]+)/", url)
        meta = f"r/{m.group(1)}" if m else ""
        out.append({"title": html.unescape(title), "meta": meta, "url": url})
        if len(out) >= top_n:
            break
    return out


# ============================================================
# 第二層：best-effort 爬蟲（沒有官方 feed，容易壞，預設關閉）
# ============================================================


def dcard_popular(top_n):
    """
    Dcard 熱門（非官方 API）。
    注意：此端點受 Cloudflare 保護，GitHub Actions 機房 IP 常被 403。
    若一直失敗，改用自架代理或 Apify 的 Dcard actor。
    """
    url = f"https://www.dcard.tw/service/api/v2/posts?popular=true&limit={top_n}"
    data = _http_get(url, headers={"Accept": "application/json"}).json()
    out = []
    for p in data:
        title = (p.get("title") or "").strip()
        pid = p.get("id")
        likes = p.get("likeCount", 0)
        forum = p.get("forumName", "")
        out.append(
            {
                "title": title,
                "meta": f"{forum}・♥{likes}" if forum else f"♥{likes}",
                "url": f"https://www.dcard.tw/f/{p.get('forumAlias','')}/p/{pid}"
                if pid
                else "",
            }
        )
        if len(out) >= top_n:
            break
    return out


def ptt_hot(top_n):
    """
    PTT 熱門文章（best-effort）。
    PTT 沒有官方熱門 feed，這裡抓網頁版 pttweb 的即時熱門 JSON 端點。
    pttweb 是 SPA，端點與欄位可能隨時改版；失敗屬正常，請以實際回應調整。
    """
    url = "https://www.pttweb.cc/api/hot/all"  # 端點不保證穩定，請自行驗證
    data = _http_get(url, headers={"Accept": "application/json"}).json()
    items = data.get("data", data if isinstance(data, list) else [])
    out = []
    for it in items:
        title = (it.get("title") or "").strip()
        board = it.get("board", "") or it.get("boardName", "")
        push = it.get("pushCount", "") or it.get("nrec", "")
        link = it.get("url", "") or ""
        if link and link.startswith("/"):
            link = "https://www.pttweb.cc" + link
        out.append(
            {
                "title": title,
                "meta": f"{board}・推{push}" if board else f"推{push}",
                "url": link,
            }
        )
        if len(out) >= top_n:
            break
    return out


# ============================================================
# 第三層：沒有免費路徑（不實作，僅在 README 說明接法）
#   - X trending：X API 2026 起無免費層、trends 不開放，需付費或爬 trends24
#   - Threads 脆：無公開 trending 端點，實務上用 Apify 的 Threads actor
# ============================================================


# ---- 來源註冊表 ---------------------------------------------------------
# (section 標題, emoji, 產生 items 的 callable)
def build_registry(cfg):
    reg = []
    n = cfg["top_n"]

    # 第一層
    reg.append(("Google 熱搜・台灣", "📈🇹🇼", lambda: google_trends("TW", n)))
    reg.append(("Google 熱搜・美國", "📈🇺🇸", lambda: google_trends("US", n)))
    if cfg["youtube_api_key"]:
        reg.append(("YouTube 發燒・台灣", "▶️🇹🇼",
                    lambda: youtube_popular("TW", n, cfg["youtube_api_key"])))
        reg.append(("YouTube 發燒・美國", "▶️🇺🇸",
                    lambda: youtube_popular("US", n, cfg["youtube_api_key"])))
    reg.append(("Reddit r/popular", "👽🇺🇸",
                lambda: reddit_popular(n, cfg["reddit_ua"])))

    # 第二層（預設關）
    if cfg["enable_ptt"]:
        reg.append(("PTT 熱門", "💬🇹🇼", lambda: ptt_hot(n)))
    if cfg["enable_dcard"]:
        reg.append(("Dcard 熱門", "🟢🇹🇼", lambda: dcard_popular(n)))

    return reg


# ---- Slack 訊息組裝 -----------------------------------------------------


def section_lines(items):
    lines = []
    for i, it in enumerate(items, 1):
        meta = f"  `{it['meta']}`" if it.get("meta") else ""
        title = (it.get("title") or "").replace("<", "").replace(">", "")
        if it.get("url"):
            lines.append(f"{i}. <{it['url']}|{title}>{meta}")
        else:
            lines.append(f"{i}. {title}{meta}")
    return "\n".join(lines) if lines else "_（無資料）_"


def build_blocks(results):
    blocks = [{
        "type": "header",
        "text": {"type": "plain_text", "text": "🗞️ 今日熱門簡報", "emoji": True},
    }]
    for label, emoji, items in results:
        blocks.append({"type": "divider"})
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn",
                     "text": f"*{emoji} {label}*\n{section_lines(items)}"},
        })
    return blocks


def build_fallback(results):
    parts = ["🗞️ 今日熱門簡報"]
    for label, emoji, items in results:
        parts.append(f"\n{emoji} {label}")
        for i, it in enumerate(items, 1):
            meta = f" ({it['meta']})" if it.get("meta") else ""
            parts.append(f"{i}. {it.get('title','')}{meta}")
    return "\n".join(parts)


def post_to_slack(webhook_url, results):
    payload = {"text": build_fallback(results), "blocks": build_blocks(results)}
    _ = requests.post(webhook_url, json=payload, timeout=TIMEOUT).raise_for_status()


# ---- 主流程 -------------------------------------------------------------


def main():
    webhook = os.environ.get("SLACK_WEBHOOK_URL")
    if not webhook:
        print("ERROR: 缺少 SLACK_WEBHOOK_URL", file=sys.stderr)
        sys.exit(1)

    cfg = {
        "top_n": int(os.environ.get("TOP_N", "8")),
        "youtube_api_key": os.environ.get("YOUTUBE_API_KEY", "").strip(),
        "enable_ptt": os.environ.get("ENABLE_PTT", "0") == "1",
        "enable_dcard": os.environ.get("ENABLE_DCARD", "0") == "1",
        "reddit_ua": os.environ.get(
            "REDDIT_USER_AGENT", "daily-trends-digest/1.0 (by /u/anonymous)"
        ),
    }

    results = []
    for label, emoji, fn in build_registry(cfg):
        try:
            items = fn()
            results.append((label, emoji, items))
            print(f"[OK] {label}: {len(items)} 筆")
        except Exception as e:
            results.append((label, emoji, []))  # 失敗也保留區塊，標示無資料
            print(f"[FAIL] {label}: {e}", file=sys.stderr)

    post_to_slack(webhook, results)
    print("已推播到 Slack。")


if __name__ == "__main__":
    main()
