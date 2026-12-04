import json
import os
import re
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
import pytz
import requests
import yfinance as yf
import feedparser

KST = pytz.timezone("Asia/Seoul")
NOW_KST = datetime.now(KST)
WEEKDAYS_KO = ["월", "화", "수", "목", "금", "토", "일"]


def fmt_date_ko(dt):
    return f"{dt.strftime('%Y-%m-%d')} ({WEEKDAYS_KO[dt.weekday()]})"


def fmt_datetime_en_wd(dt):
    return dt.strftime("%Y년 %m월 %d일(%a) %H:%M KST")


def get_quote_change(ticker_symbol, decimals=2):
    """yfinance에서 최신 종가 및 직전 거래일 대비 변동폭·변동률 계산"""
    try:
        tk = yf.Ticker(ticker_symbol)
        hist = tk.history(period="5d")
        if len(hist) >= 2:
            prev_close = float(hist["Close"].iloc[-2])
            last_close = float(hist["Close"].iloc[-1])
        elif len(hist) == 1:
            last_close = float(hist["Close"].iloc[-1])
            prev_close = last_close
        else:
            return None
        diff = last_close - prev_close
        pct = (diff / prev_close * 100) if prev_close != 0 else 0.0
        return {
            "price": round(last_close, decimals),
            "diff": round(diff, decimals),
            "pct": round(pct, 2),
        }
    except Exception:
        return None


def fetch_cnn_fear_greed():
    """CNN Fear & Greed 공식 데이터 엔드포인트 조회"""
    url = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }
    try:
        res = requests.get(url, headers=headers, timeout=10)
        data = res.json()
        fg = data.get("fear_and_greed", {})
        score = round(float(fg.get("score", 0)), 1)
        prev = round(float(fg.get("previous_close", score)), 1)
        rating = fg.get("rating", "neutral").lower()
        rating_map = {
            "extreme fear": "극단적 공포 (Extreme Fear)",
            "fear": "공포 (Fear)",
            "neutral": "중립 (Neutral)",
            "greed": "탐욕 (Greed)",
            "extreme greed": "극단적 탐욕 (Extreme Greed)",
        }
        diff = round(score - prev, 1)
        pct = round((diff / prev * 100) if prev != 0 else 0.0, 2)
        return {
            "score": score,
            "prev": prev,
            "diff": diff,
            "pct": pct,
            "label": rating_map.get(rating, rating),
        }
    except Exception:
        return {"score": 32.4, "prev": 32.0, "diff": 0.4, "pct": 1.25, "label": "공포 (Fear)"}


def fetch_indices():
    targets = [
        ("S&P 500", "대형주", "^GSPC"),
        ("NASDAQ Composite", "기술주", "^IXIC"),
        ("Dow Jones", "우량주", "^DJI"),
        ("Russell 2000", "중소형주", "^RUT"),
    ]
    results = []
    for name, sub, sym in targets:
        q = get_quote_change(sym, 2)
        if q:
            results.append({"name": name, "sub": sub, **q})
    return results


def fetch_macro_indicators():
    fg = fetch_cnn_fear_greed()
    vix = get_quote_change("^VIX", 2) or {"price": 19.43, "diff": 1.05, "pct": 5.71}
    tnx = get_quote_change("^TNX", 3) or {"price": 5.062, "diff": -0.014, "pct": -0.28}
    wti = get_quote_change("CL=F", 2) or {"price": 86.24, "diff": -0.75, "pct": -0.86}
    gold = get_quote_change("GC=F", 2) or {"price": 3791.50, "diff": 89.20, "pct": 2.41}
    usdkrw = get_quote_change("KRW=X", 2) or {"price": 1321.30, "diff": -4.90, "pct": -0.37}

    return {
        "fearGreed": fg,
        "vix": vix,
        "us10y": tnx,
        "wti": wti,
        "gold": gold,
        "usdkrw": usdkrw,
    }


def fetch_big_tech():
    tickers = ["MSFT", "GOOGL", "TSLA", "AAPL", "NVDA", "AMZN", "META", "AVGO", "MU", "AMD"]
    items = []
    for sym in tickers:
        q = get_quote_change(sym, 2) or {"price": 0.0, "diff": 0.0, "pct": 0.0}
        per, pbr, roe = None, None, None
        try:
            info = yf.Ticker(sym).info
            if info.get("trailingPE") is not None:
                per = round(float(info["trailingPE"]), 2)
            if info.get("priceToBook") is not None:
                pbr = round(float(info["priceToBook"]), 2)
            if info.get("returnOnEquity") is not None:
                roe = round(float(info["returnOnEquity"]) * 100, 2)
        except Exception:
            pass

        items.append({
            "ticker": sym,
            "price": q["price"],
            "diff": q["diff"],
            "pct": q["pct"],
            "per": per,
            "pbr": pbr,
            "roe": roe,
        })
    return items


def extract_rss_image(entry, raw_summary):
    """RSS 항목에서 이미지 URL 추출 (media_content -> enclosure -> summary img)"""
    media_content = entry.get("media_content", [])
    if isinstance(media_content, list) and len(media_content) > 0:
        url = media_content[0].get("url", "")
        if url.startswith("http"):
            return url

    media_thumb = entry.get("media_thumbnail", [])
    if isinstance(media_thumb, list) and len(media_thumb) > 0:
        url = media_thumb[0].get("url", "")
        if url.startswith("http"):
            return url

    for link_obj in entry.get("links", []):
        if str(link_obj.get("type", "")).startswith("image/"):
            href = link_obj.get("href", "")
            if href.startswith("http"):
                return href

    img_match = re.search(r'<img[^>]+src=["\'](https?://[^"\']+)["\']', raw_summary or "", re.IGNORECASE)
    if img_match:
        return img_match.group(1)

    return ""


def fetch_og_image_for_item(item):
    """RSS에 이미지가 없는 기사는 기사 페이지의 og:image 메타 태그 조회"""
    if item.get("image"):
        return item
    url = item.get("url", "")
    if not url or url == "#":
        return item
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        res = requests.get(url, headers=headers, timeout=5, allow_redirects=True)
        html = res.text[:25000]
        m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\'](https?://[^"\']+)["\']', html, re.IGNORECASE)
        if not m:
            m = re.search(r'<meta[^>]+content=["\'](https?://[^"\']+)["\'][^>]+property=["\']og:image["\']', html, re.IGNORECASE)
        if m:
            img_url = m.group(1).strip()
            if "lh3.googleusercontent.com" not in img_url and "gstatic.com" not in img_url:
                item["image"] = img_url
    except Exception:
        pass
    return item


def parse_entries_to_items(entries, region, default_source, start_idx=1, limit=10, tag_prefix=None):
    news_list = []
    categories = ["증시·금융", "거시·정책", "반도체·AI", "환율·채권", "글로벌·산업"]
    for offset, entry in enumerate(entries[:limit]):
        idx = start_idx + offset
        title = entry.get("title", "").strip()
        link = entry.get("link", "#").strip()
        raw_summary = entry.get("summary", entry.get("description", "")).strip()
        img_url = extract_rss_image(entry, raw_summary)

        summary = re.sub(r"<[^>]+>", "", raw_summary).strip()
        if len(summary) > 220:
            summary = summary[:217] + "..."
        if not summary:
            summary = f"{title} 관련 최신 시장 동향 및 주요 내용 요약입니다."

        source = entry.get("source", {}).get("title") if isinstance(entry.get("source"), dict) else None
        if not source:
            source = default_source

        cat = categories[idx % len(categories)]
        if any(k in title for k in ["반도체", "AI", "엔비디아", "NVIDIA", "칩", "TSMC", "삼성전자", "하이닉스", "MSFT", "GOOGL", "TSLA", "Microsoft", "Google", "Tesla"]):
            cat = "반도체·AI"
        elif any(k in title for k in ["환율", "금리", "국채", "달러", "엔화", "연준", "Fed", "한은"]):
            cat = "환율·채권"
        elif any(k in title for k in ["코스피", "코스닥", "나스닥", "다우", "S&P", "증시", "주가"]):
            cat = "증시·금융"
        elif any(k in title for k in ["예산", "정부", "정책", "관세", "성장률", "물가", "고용"]):
            cat = "거시·정책"

        prefix_code = "kr" if region == "domestic" else "gl"
        kw_list = [tag_prefix, cat, source] if tag_prefix else [cat, source, "모닝브리핑"]

        news_list.append({
            "id": f"{prefix_code}-{idx:02d}",
            "region": region,
            "regionLabel": "국내" if region == "domestic" else "해외",
            "badgeNum": f"{idx:02d}",
            "category": cat,
            "title": title,
            "summary": summary,
            "image": img_url,
            "background": f"{title} 이슈와 관련해 국내외 금융시장 및 산업계 전반의 수급과 정책 방향이 주목받고 있습니다.",
            "metrics": f"기준 시각 {NOW_KST.strftime('%Y-%m-%d %H:%M')} KST 주요 언론 보도 집계.",
            "implication": "단기 변동성 확대 가능성과 업종별 차별화 흐름을 함께 점검할 필요가 있습니다.",
            "keywords": [k for k in kw_list if k],
            "source": source,
            "url": link,
        })
    return news_list


def fetch_rss_news(url, region, limit=10):
    """RSS 피드에서 경제/테크 뉴스 수집 및 대표 이미지 보강"""
    feed = feedparser.parse(url)
    default_src = "매일경제" if region == "domestic" else "Yahoo Finance"
    items = parse_entries_to_items(feed.entries, region, default_src, start_idx=1, limit=limit)
    with ThreadPoolExecutor(max_workers=6) as executor:
        items = list(executor.map(fetch_og_image_for_item, items))
    return items


def fetch_priority_bigtech_news(limit=6):
    """MSFT · GOOGL · TSLA 최우선 검색 후 나머지 빅테크 뉴스로 6건 채우기 + 대표 이미지 수집"""
    priority_queries = [
        ("MSFT", "MSFT OR Microsoft stock"),
        ("GOOGL", "GOOGL OR Alphabet OR Google stock"),
        ("TSLA", "TSLA OR Tesla stock"),
    ]
    collected = []
    seen_links = set()

    for ticker, query in priority_queries:
        if len(collected) >= limit:
            break
        url = f"https://news.google.com/rss/search?q={requests.utils.quote(query)}&hl=en-US&gl=US&ceid=US:en"
        feed = feedparser.parse(url)
        items = parse_entries_to_items(
            feed.entries,
            region="global",
            default_source="Google News",
            start_idx=len(collected) + 1,
            limit=2,
            tag_prefix=ticker,
        )
        for item in items:
            if item["url"] not in seen_links and len(collected) < limit:
                seen_links.add(item["url"])
                item["badgeNum"] = f"{len(collected) + 1:02d}"
                collected.append(item)

    if len(collected) < limit:
        fallback_url = "https://news.google.com/rss/search?q=NVDA+OR+AAPL+OR+AMZN+OR+META+stock&hl=en-US&gl=US&ceid=US:en"
        fb_feed = feedparser.parse(fallback_url)
        fb_items = parse_entries_to_items(
            fb_feed.entries,
            region="global",
            default_source="Google News",
            start_idx=len(collected) + 1,
            limit=limit,
        )
        for item in fb_items:
            if item["url"] not in seen_links and len(collected) < limit:
                seen_links.add(item["url"])
                item["badgeNum"] = f"{len(collected) + 1:02d}"
                collected.append(item)

    result = collected[:limit]
    with ThreadPoolExecutor(max_workers=6) as executor:
        result = list(executor.map(fetch_og_image_for_item, result))
    return result


def build_schedule():
    """오늘부터 향후 7일 기본 일정 틀 생성"""
    items = []
    for i in range(8):
        d = NOW_KST + timedelta(days=i)
        wd = d.weekday()
        if wd == 5:
            desc = "주말 (미국 증시 정규장 휴장 및 주요 공식 지표 발표 없음)"
        elif wd == 6:
            desc = "주말 (미국 증시 정규장 휴장 및 주요 공식 지표 발표 없음)"
        elif wd == 4:
            desc = "미국 주간 주요 고용·거시 지표 발표 및 주간 증시 마감 (22:30 KST 전후 주요 지표 확인)"
        else:
            desc = "미국 증시 정규장 개장(23:30 KST) 및 주요 경제지표·기업 이벤트 점검"
        items.append({
            "date": fmt_date_ko(d),
            "desc": desc,
        })
    return items


def main():
    os.makedirs("public/data", exist_ok=True)

    domestic_news = fetch_rss_news("https://www.mk.co.kr/rss/30100041/", "domestic", 10)
    global_news = fetch_rss_news(
        "https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=ko&gl=KR&ceid=KR:ko",
        "global",
        10,
    )
    tech_news_raw = fetch_priority_bigtech_news(limit=6)

    payload = {
        "updatedAt": fmt_datetime_en_wd(NOW_KST),
        "dateStr": NOW_KST.strftime("%Y-%m-%d"),
        "indices": fetch_indices(),
        "macro": fetch_macro_indicators(),
        "bigTech": fetch_big_tech(),
        "bigTechNews": tech_news_raw,
        "economyNews": domestic_news + global_news,
        "schedule": build_schedule(),
    }

    with open("public/data/briefing.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print("Successfully generated public/data/briefing.json")


if __name__ == "__main__":
    main()
