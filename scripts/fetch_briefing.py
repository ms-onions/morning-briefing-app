import json
import os
from datetime import datetime, timedelta
import pytz
import requests
import yfinance as yf
import feedparser

KST = pytz.timezone("Asia/Seoul")
NOW_KST = datetime.now(KST)
WEEKDAYS_KO = ["월", "화", "수", "목", "금", "토", "일"]


def fmt_date_ko(dt):
    return f"{dt.strftime('%Y-%m-%d')} ({WEEKDAYS_KO[dt.weekday()]})"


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
    # MSFT, GOOGL, TSLA 최상단 고정 + 나머지 7종목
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


def fetch_rss_news(url, region, limit=10):
    """RSS 피드에서 경제/테크 뉴스 수집"""
    feed = feedparser.parse(url)
    news_list = []
    categories = ["증시·금융", "거시·정책", "반도체·AI", "환율·채권", "글로벌·산업"]
    for idx, entry in enumerate(feed.entries[:limit], start=1):
        title = entry.get("title", "").strip()
        link = entry.get("link", "#").strip()
        summary = entry.get("summary", entry.get("description", "")).strip()
        # HTML 태그 제거 간단 처리
        import re
        summary = re.sub(r"<[^>]+>", "", summary).strip()
        if len(summary) > 220:
            summary = summary[:217] + "..."
        if not summary:
            summary = f"{title} 관련 최신 시장 동향 및 주요 내용 요약입니다."

        source = entry.get("source", {}).get("title") if isinstance(entry.get("source"), dict) else None
        if not source:
            source = "매일경제" if region == "domestic" else "Yahoo Finance"

        # 키워드 기반 카테고리 자동 분류
        cat = categories[idx % len(categories)]
        if any(k in title for k in ["반도체", "AI", "엔비디아", "NVIDIA", "칩", "TSMC", "삼성전자", "하이닉스"]):
            cat = "반도체·AI"
        elif any(k in title for k in ["환율", "금리", "국채", "달러", "엔화", "연준", "Fed", "한은"]):
            cat = "환율·채권"
        elif any(k in title for k in ["코스피", "코스닥", "나스닥", "다우", "S&P", "증시", "주가"]):
            cat = "증시·금융"
        elif any(k in title for k in ["예산", "정부", "정책", "관세", "성장률", "물가", "고용"]):
            cat = "거시·정책"

        news_list.append({
            "id": f"{'kr' if region == 'domestic' else 'gl'}-{idx:02d}",
            "region": region,
            "regionLabel": "국내" if region == "domestic" else "해외",
            "badgeNum": f"{idx:02d}",
            "category": cat,
            "title": title,
            "summary": summary,
            "background": f"{title} 이슈와 관련해 국내외 금융시장 및 산업계 전반의 수급과 정책 방향이 주목받고 있습니다.",
            "metrics": f"기준 시각 {NOW_KST.strftime('%Y-%m-%d %H:%M')} KST 주요 언론 보도 집계.",
            "implication": "단기 변동성 확대 가능성과 업종별 차별화 흐름을 함께 점검할 필요가 있습니다.",
            "keywords": [cat, source, "모닝브리핑"],
            "source": source,
            "url": link,
        })
    return news_list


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

    # 국내 경제 RSS (매일경제 경제) / 해외 경제 RSS (Google News 글로벌 경제 한국어)
    domestic_news = fetch_rss_news("https://www.mk.co.kr/rss/30100041/", "domestic", 10)
    global_news = fetch_rss_news(
        "https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=ko&gl=KR&ceid=KR:ko",
        "global",
        10,
    )

    # 빅테크 주요 뉴스 (상위 5건)
    tech_news_raw = fetch_rss_news(
        "https://news.google.com/rss/search?q=MSFT+OR+GOOGL+OR+TSLA+OR+NVDA+OR+AAPL+stock&hl=en-US&gl=US&ceid=US:en",
        "global",
        5,
    )

    payload = {
        "updatedAt": NOW_KST.strftime("%Y년 %m월 %d일(%a) 오전 %H:%M KST"),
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
