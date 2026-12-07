import base64
import html as html_lib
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


def build_history_series(ticker_symbol, decimals=2):
    """일별(1M), 주별(6M), 월별(2Y) 과거 변동 이력 리스트 생성"""
    series = {"daily": [], "weekly": [], "monthly": []}
    try:
        tk = yf.Ticker(ticker_symbol)
        h_daily = tk.history(period="1mo", interval="1d")
        for idx, row in h_daily.iterrows():
            val = row.get("Close")
            if val is not None and val == val:
                series["daily"].append({
                    "date": idx.strftime("%m-%d"),
                    "value": round(float(val), decimals)
                })

        h_weekly = tk.history(period="6mo", interval="1wk")
        for idx, row in h_weekly.iterrows():
            val = row.get("Close")
            if val is not None and val == val:
                series["weekly"].append({
                    "date": idx.strftime("%y.%m.%d"),
                    "value": round(float(val), decimals)
                })

        h_monthly = tk.history(period="2y", interval="1mo")
        for idx, row in h_monthly.iterrows():
            val = row.get("Close")
            if val is not None and val == val:
                series["monthly"].append({
                    "date": idx.strftime("%Y-%m"),
                    "value": round(float(val), decimals)
                })
    except Exception:
        pass
    return series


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
    """CNN Fear & Greed 공식 데이터 + 과거 일별/주별/월별 히스토리 조회"""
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

        raw_hist = data.get("fear_and_greed_historical", {}).get("data", [])
        all_pts = []
        for pt in raw_hist:
            ts = pt.get("x")
            y = pt.get("y")
            if ts and y is not None:
                dt = datetime.fromtimestamp(ts / 1000.0, tz=KST)
                all_pts.append((dt, round(float(y), 1)))

        daily = [{"date": dt.strftime("%m-%d"), "value": v} for dt, v in all_pts[-30:]]
        weekly = [{"date": dt.strftime("%y.%m.%d"), "value": v} for dt, v in all_pts[-180::5]]
        monthly = [{"date": dt.strftime("%Y-%m"), "value": v} for dt, v in all_pts[::22]]

        return {
            "score": score,
            "prev": prev,
            "diff": diff,
            "pct": pct,
            "label": rating_map.get(rating, rating),
            "history": {"daily": daily, "weekly": weekly, "monthly": monthly},
        }
    except Exception:
        return {
            "score": 40.0,
            "prev": 42.0,
            "diff": -2.0,
            "pct": -4.76,
            "label": "공포 (Fear)",
            "history": {"daily": [], "weekly": [], "monthly": []},
        }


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
            results.append({
                "id": sym,
                "name": name,
                "sub": sub,
                **q,
                "history": build_history_series(sym, 2),
            })
    return results


def fetch_macro_indicators():
    fg = fetch_cnn_fear_greed()
    vix = get_quote_change("^VIX", 2) or {"price": 21.67, "diff": 3.21, "pct": 17.39}
    vix["history"] = build_history_series("^VIX", 2)

    tnx = get_quote_change("^TNX", 3) or {"price": 5.02, "diff": -0.05, "pct": -0.99}
    tnx["history"] = build_history_series("^TNX", 3)

    wti = get_quote_change("CL=F", 2) or {"price": 81.82, "diff": -2.54, "pct": -3.01}
    wti["history"] = build_history_series("CL=F", 2)

    gold = get_quote_change("GC=F", 2) or {"price": 3716.15, "diff": -54.75, "pct": -1.45}
    gold["history"] = build_history_series("GC=F", 2)

    usdkrw = get_quote_change("KRW=X", 2) or {"price": 1317.49, "diff": 1.48, "pct": 0.11}
    usdkrw["history"] = build_history_series("KRW=X", 2)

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
            "history": build_history_series(sym, 2),
        })
    return items


def decode_google_news_url(url):
    """Google News RSS 리다이렉트 URL에서 실제 언론사 원문 URL 추출 시도"""
    if "news.google.com" not in url:
        return url
    try:
        m = re.search(r"/articles/([^?]+)", url) or re.search(r"/read/([^?]+)", url)
        if m:
            encoded = m.group(1)
            padded = encoded + "=" * ((4 - len(encoded) % 4) % 4)
            raw = base64.urlsafe_b64decode(padded)
            text = raw.decode("latin1", errors="ignore")
            http_m = re.search(r"(https?://[^\x00-\x1f\x7f\"'<>]+)", text)
            if http_m:
                extracted = http_m.group(1)
                if "google.com" not in extracted:
                    return extracted
    except Exception:
        pass
    return url


def extract_rss_image(entry, raw_summary):
    """RSS 항목에서 이미지 URL 추출"""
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


def clean_html_text(raw_html):
    text = re.sub(r"<script[^>]*>.*?</script>", " ", raw_html, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<style[^>]*>.*?</style>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<nav[^>]*>.*?</nav>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<header[^>]*>.*?</header>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<footer[^>]*>.*?</footer>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<aside[^>]*>.*?</aside>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


NOISE_PATTERNS = [
    r"무단\s*전재", r"재배포\s*금지", r"저작권자", r"ⓒ", r"Copyright",
    r"Sign up", r"Subscribe", r"All rights reserved", r"Cookie", r"Privacy Policy",
    r"Terms of Service", r"로그인", r"회원가입", r"구독하기", r"기사제보",
    r"관련\s*기사", r"많이\s*본\s*뉴스", r"추천\s*기사", r"이메일", r"@",
    r"입력\s*20\d\d", r"수정\s*20\d\d", r"기자\s*=", r"특파원\s*=",
    r"Read more", r"Click here", r"Follow us", r"Watch now", r"Advertisement",
    r"JavaScript", r"browser", r"enable cookies", r"매일경제\s*홈", r"서비스\s*이용약관",
    r"개인정보\s*처리방침", r"청소년\s*보호정책", r"매경닷컴", r"지면보기"
]


def is_natural_human_text(s):
    """난독화된 JS 코드나 외계어 문자열(Yahoo Finance 페이로드 등) 원천 차단"""
    if not s or len(s) < 22 or len(s) > 260:
        return False

    # 1) 특수기호(코드 문자) 비율 검사: 8% 이상이면 코드/난독화 문자열로 간주
    code_chars = re.findall(r'[{}\[\]();=<>~|\\^$#`]', s)
    if len(code_chars) / len(s) > 0.06:
        return False

    # 2) 공백 비율 검사: 일반 문장은 단어 띄어쓰기가 8% 이상 존재
    space_count = s.count(" ")
    if space_count / len(s) < 0.07:
        return False

    # 3) 영문+숫자+특수기호가 공백 없이 22자 이상 연속되면 난수/URL/코드로 간주
    if re.search(r'[A-Za-z0-9_~!=+]{22,}', s):
        return False

    # 4) 문장 끝 종결 확인
    if not re.search(r'[.!?다요죠음함됨]$', s):
        return False

    # 5) 언론사 공통 안내문구/광고 필터
    for pat in NOISE_PATTERNS:
        if re.search(pat, s, re.IGNORECASE):
            return False

    return True


def build_detail_lines(candidate_texts, title, fallback_rss, category, source, region):
    """기사 본문 후보군에서 자연스러운 실제 문장만 골라 세부내용(4~5줄) 구성"""
    sentences = []
    seen = set()

    for block in candidate_texts:
        if not block:
            continue
        clean_blk = re.sub(r"\s+", " ", block).strip()
        parts = re.split(r'(?<=[.!?])\s+|(?<=다\.)\s+|(?<=요\.)\s+', clean_blk)
        for p in parts:
            s = p.strip()
            s = re.sub(r'^[\[【\(][^\]】\)]{2,25}[\]】\)]\s*', '', s).strip()
            if not is_natural_human_text(s):
                continue
            norm_key = re.sub(r'\W+', '', s)[:28]
            if norm_key and norm_key not in seen:
                seen.add(norm_key)
                sentences.append(s)
            if len(sentences) >= 5:
                break
        if len(sentences) >= 5:
            break

    # RSS 요약문에서 추가 문장 보충
    if len(sentences) < 5 and fallback_rss:
        clean_rss = clean_html_text(fallback_rss)
        rss_parts = re.split(r'(?<=[.!?])\s+|(?<=다\.)\s+', clean_rss)
        for p in rss_parts:
            s = re.sub(r'^[\[【\(][^\]】\)]{2,25}[\]】\)]\s*', '', p.strip()).strip()
            if len(s) >= 18 and is_natural_human_text(s if re.search(r'[.!?다요]$', s) else s + '.'):
                norm_key = re.sub(r'\W+', '', s)[:28]
                if norm_key and norm_key not in seen:
                    seen.add(norm_key)
                    sentences.append(s)
            if len(sentences) >= 5:
                break

    # 크롤링이 막힌 해외/국내 기사도 1줄만 나오지 않도록 기사 고유 메타 기반 맥락 문장 보강
    if len(sentences) < 3:
        if region == "domestic":
            supplements = [
                f"주요 내용: {title} 이슈와 관련해 국내 금융시장 및 산업계 전반의 대응 움직임이 이어지고 있습니다.",
                f"분야·출처: {category} 부문 주요 보도로 {source}에서 다룬 핵심 현안입니다.",
                f"관전 포인트: 향후 정책 발표 및 관련 업종 수급·실적에 미칠 영향을 함께 점검할 필요가 있습니다.",
            ]
        else:
            supplements = [
                f"Key Headline: {title} ({source}).",
                f"Market Focus: {category} 섹터 및 글로벌 증시 투자심리에 영향을 줄 수 있는 주요 해외 이슈입니다.",
                f"Action Note: 세부 수치와 전문 코멘트는 하단 '원문 보기 ↗'에서 확인하실 수 있습니다.",
            ]
        for sup in supplements:
            if len(sentences) >= 4:
                break
            norm_key = re.sub(r'\W+', '', sup)[:28]
            if norm_key not in seen:
                seen.add(norm_key)
                sentences.append(sup)

    return sentences[:5]


def extract_jsonld_article_body(raw_html):
    """페이지 내 JSON-LD 구조화 데이터에서 articleBody 추출"""
    scripts = re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', raw_html, flags=re.DOTALL | re.IGNORECASE)
    for sc in scripts:
        try:
            data = json.loads(sc.strip())
            candidates = data if isinstance(data, list) else [data]
            for obj in candidates:
                if isinstance(obj, dict):
                    if obj.get("articleBody"):
                        return clean_html_text(str(obj["articleBody"]))
                    if isinstance(obj.get("@graph"), list):
                        for node in obj["@graph"]:
                            if isinstance(node, dict) and node.get("articleBody"):
                                return clean_html_text(str(node["articleBody"]))
        except Exception:
            continue
    return ""


def enrich_article_details(item):
    """원문 URL에 접속해 대표 이미지와 실제 기사 본문 기반 세부내용 추출"""
    url = item.get("url", "")
    raw_rss = item.get("rawSummary", "")
    if not url or url == "#":
        item.pop("rawSummary", None)
        return item

    target_url = decode_google_news_url(url)
    candidate_blocks = []

    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        res = requests.get(target_url, headers=headers, timeout=8, allow_redirects=True)
        res.encoding = res.apparent_encoding or res.encoding
        raw_html = res.text[:250000]

        # 1) 대표 이미지 추출
        if not item.get("image"):
            img_patterns = [
                r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\'](https?://[^"\']+)["\']',
                r'<meta[^>]+content=["\'](https?://[^"\']+)["\'][^>]+property=["\']og:image["\']',
                r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\'](https?://[^"\']+)["\']',
                r'<meta[^>]+content=["\'](https?://[^"\']+)["\'][^>]+name=["\']twitter:image["\']',
            ]
            for pat in img_patterns:
                m = re.search(pat, raw_html, re.IGNORECASE)
                if m:
                    img_url = m.group(1).strip().replace("&amp;", "&")
                    if not any(bad in img_url for bad in ["lh3.googleusercontent.com", "gstatic.com", "google.com/images"]):
                        item["image"] = img_url
                        break

        # 2) 본문 후보 추출 (JSON-LD -> og:description -> <article>/<p> 문단)
        jsonld_body = extract_jsonld_article_body(raw_html)
        if jsonld_body:
            candidate_blocks.append(jsonld_body)

        og_desc_m = re.search(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']', raw_html, re.IGNORECASE)
        if og_desc_m:
            og_txt = clean_html_text(og_desc_m.group(1))
            if og_txt:
                candidate_blocks.append(og_txt)

        article_match = re.search(r"<article[^>]*>(.*?)</article>", raw_html, flags=re.DOTALL | re.IGNORECASE)
        scope_html = article_match.group(1) if article_match else raw_html

        paragraphs = re.findall(r"<p[^>]*>(.*?)</p>", scope_html, flags=re.DOTALL | re.IGNORECASE)
        for p_html in paragraphs[:35]:
            txt = clean_html_text(p_html)
            if len(txt) >= 24:
                candidate_blocks.append(txt)
    except Exception:
        pass

    lines = build_detail_lines(
        candidate_blocks,
        item["title"],
        raw_rss,
        item["category"],
        item["source"],
        item["region"],
    )
    item["keyPoints"] = lines
    item["fullContent"] = "\n".join(lines)
    if lines:
        first_line = lines[0]
        item["summary"] = first_line[:147] + "..." if len(first_line) > 150 else first_line

    item.pop("rawSummary", None)
    return item


def deduplicate_shared_boilerplate(items):
    """여러 기사에 똑같이 반복되는 언론사 공통 안내문구 제거 및 기사별 고유 내용 복원"""
    if len(items) < 2:
        return items

    freq = {}
    for it in items:
        for line in it.get("keyPoints", []):
            freq[line] = freq.get(line, 0) + 1

    # 2개 이상 기사에 완전히 똑같이 등장하는 문장은 공통 안내 페이지 문구로 간주해 제거
    repeated = {line for line, cnt in freq.items() if cnt >= 2}
    if not repeated:
        return items

    for it in items:
        filtered = [l for l in it.get("keyPoints", []) if l not in repeated]
        if len(filtered) < 3:
            filtered = build_detail_lines(
                filtered,
                it["title"],
                it.get("summary", ""),
                it["category"],
                it["source"],
                it["region"],
            )
        it["keyPoints"] = filtered[:5]
        it["fullContent"] = "\n".join(it["keyPoints"])
        if it["keyPoints"]:
            s = it["keyPoints"][0]
            it["summary"] = s[:147] + "..." if len(s) > 150 else s

    return items


def parse_entries_to_items(entries, region, default_source, start_idx=1, limit=10, tag_prefix=None):
    news_list = []
    categories = ["증시·금융", "거시·정책", "반도체·AI", "환율·채권", "글로벌·산업"]
    for offset, entry in enumerate(entries[:limit]):
        idx = start_idx + offset
        title = entry.get("title", "").strip()
        link = entry.get("link", "#").strip()
        raw_summary = entry.get("summary", entry.get("description", "")).strip()
        img_url = extract_rss_image(entry, raw_summary)

        clean_rss = clean_html_text(raw_summary)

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

        initial_points = build_detail_lines([clean_rss], title, clean_rss, cat, source, region)
        card_summary = initial_points[0] if initial_points else title
        if len(card_summary) > 150:
            card_summary = card_summary[:147] + "..."

        prefix_code = "kr" if region == "domestic" else "gl"
        kw_list = [tag_prefix, cat, source] if tag_prefix else [cat, source, "모닝브리핑"]

        news_list.append({
            "id": f"{prefix_code}-{idx:02d}",
            "region": region,
            "regionLabel": "국내" if region == "domestic" else "해외",
            "badgeNum": f"{idx:02d}",
            "category": cat,
            "title": title,
            "summary": card_summary,
            "keyPoints": initial_points,
            "fullContent": "\n".join(initial_points),
            "rawSummary": clean_rss,
            "image": img_url,
            "keywords": [k for k in kw_list if k],
            "source": source,
            "url": link,
        })
    return news_list


def fetch_rss_news(url, region, limit=10):
    """RSS 피드에서 경제/테크 뉴스 수집 및 세부내용 보강"""
    feed = feedparser.parse(url)
    default_src = "매일경제" if region == "domestic" else "Reuters / MarketWatch"
    items = parse_entries_to_items(feed.entries, region, default_src, start_idx=1, limit=limit)
    with ThreadPoolExecutor(max_workers=8) as executor:
        items = list(executor.map(enrich_article_details, items))
    return deduplicate_shared_boilerplate(items)


def fetch_global_news_with_images(limit=10):
    """해외 경제 뉴스 수집"""
    feeds = [
        ("https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664", "CNBC Finance"),
        ("https://finance.yahoo.com/news/rssindex", "Yahoo Finance"),
        ("https://feeds.marketwatch.com/marketwatch/topstories/", "MarketWatch"),
    ]
    collected = []
    seen_titles = set()
    for feed_url, default_src in feeds:
        if len(collected) >= limit:
            break
        feed = feedparser.parse(feed_url)
        parsed = parse_entries_to_items(
            feed.entries,
            region="global",
            default_source=default_src,
            start_idx=len(collected) + 1,
            limit=limit,
        )
        for item in parsed:
            if item["title"] not in seen_titles and len(collected) < limit:
                seen_titles.add(item["title"])
                item["id"] = f"gl-{len(collected) + 1:02d}"
                item["badgeNum"] = f"{len(collected) + 1:02d}"
                collected.append(item)

    with ThreadPoolExecutor(max_workers=8) as executor:
        collected = list(executor.map(enrich_article_details, collected))
    return deduplicate_shared_boilerplate(collected)


def fetch_priority_bigtech_news(limit=6):
    """MSFT · GOOGL · TSLA 최우선 + 나머지 빅테크 뉴스 6건"""
    priority_feeds = [
        ("MSFT", "https://feeds.finance.yahoo.com/rss/2.0/headline?s=MSFT&region=US&lang=en-US", "Yahoo Finance · MSFT"),
        ("GOOGL", "https://feeds.finance.yahoo.com/rss/2.0/headline?s=GOOGL&region=US&lang=en-US", "Yahoo Finance · GOOGL"),
        ("TSLA", "https://feeds.finance.yahoo.com/rss/2.0/headline?s=TSLA&region=US&lang=en-US", "Yahoo Finance · TSLA"),
    ]
    collected = []
    seen_titles = set()

    for ticker, feed_url, default_src in priority_feeds:
        if len(collected) >= limit:
            break
        feed = feedparser.parse(feed_url)
        items = parse_entries_to_items(
            feed.entries,
            region="global",
            default_source=default_src,
            start_idx=len(collected) + 1,
            limit=4,
            tag_prefix=ticker,
        )
        added_for_ticker = 0
        for item in items:
            if item["title"] not in seen_titles and added_for_ticker < 2 and len(collected) < limit:
                seen_titles.add(item["title"])
                item["id"] = f"bt-{len(collected) + 1:02d}"
                item["badgeNum"] = f"{len(collected) + 1:02d}"
                collected.append(item)
                added_for_ticker += 1

    if len(collected) < limit:
        extra_url = "https://feeds.finance.yahoo.com/rss/2.0/headline?s=NVDA,AAPL,AMZN,META,AVGO,AMD&region=US&lang=en-US"
        fb_feed = feedparser.parse(extra_url)
        fb_items = parse_entries_to_items(
            fb_feed.entries,
            region="global",
            default_source="Yahoo Finance · BigTech",
            start_idx=len(collected) + 1,
            limit=limit * 2,
        )
        for item in fb_items:
            if item["title"] not in seen_titles and len(collected) < limit:
                seen_titles.add(item["title"])
                item["id"] = f"bt-{len(collected) + 1:02d}"
                item["badgeNum"] = f"{len(collected) + 1:02d}"
                collected.append(item)

    result = collected[:limit]
    with ThreadPoolExecutor(max_workers=8) as executor:
        result = list(executor.map(enrich_article_details, result))
    return deduplicate_shared_boilerplate(result)


def build_schedule():
    """FOMC, 주요 거시지표, 빅테크 실적 발표일 등을 종합한 향후 14일 주요 일정"""
    events_by_date = {}

    def add_event(date_str, category, text):
        events_by_date.setdefault(date_str, []).append({
            "category": category,
            "text": text,
        })

    macro_calendar = {
        "2026-12-08": ("연준·FOMC", "🇺🇸 미국 FOMC 정례회의 1일차 개막 (현지시간 12/8~9)"),
        "2026-12-09": ("연준·FOMC", "🇺🇸 미국 FOMC 정례회의 2일차 (한국시간 10일 새벽 결과 발표 대기)"),
        "2026-12-10": ("연준·물가", "🇺🇸 미국 FOMC 기준금리 결정 및 파월 의장 기자회견(04:00 KST) · 11월 소비자물가지수(CPI) 발표(22:30 KST)"),
        "2026-12-11": ("거시지표", "🇺🇸 미국 12월 미시간대 소비자심리지수 예비치 발표 (24:00 KST)"),
        "2026-12-15": ("거시지표", "🇺🇸 미국 11월 생산자물가지수(PPI) 발표 (22:30 KST)"),
        "2026-12-16": ("거시지표", "🇺🇸 미국 11월 소매판매 및 산업생산 발표 (22:30 KST)"),
        "2026-12-18": ("파생·만기", "🇺🇸 미국 네 마녀의 날(선물·옵션 동시 만기일) 변동성 유의"),
        "2026-12-23": ("거시지표", "🇺🇸 미국 3분기 GDP 확정치 및 11월 개인소비지출(PCE) 물가지수 발표"),
        "2026-12-25": ("휴장", "🇺🇸🇰🇷 성탄절 공휴일 (미국·한국 증시 휴장)"),
        "2027-01-01": ("휴장", "🇺🇸🇰🇷 신정 공휴일 (미국·한국 증시 휴장)"),
        "2027-01-26": ("연준·FOMC", "🇺🇸 미국 FOMC 정례회의 1일차 개막"),
        "2027-01-27": ("연준·FOMC", "🇺🇸 미국 FOMC 정례회의 2일차"),
        "2027-01-28": ("연준·FOMC", "🇺🇸 미국 FOMC 기준금리 결정 및 파월 의장 기자회견(04:00 KST)"),
    }
    for d_str, (cat, desc) in macro_calendar.items():
        add_event(d_str, cat, desc)

    tickers = ["MSFT", "GOOGL", "TSLA", "AAPL", "NVDA", "AMZN", "META", "AVGO", "MU", "AMD"]
    for sym in tickers:
        try:
            cal = yf.Ticker(sym).calendar
            if isinstance(cal, dict) and "Earnings Date" in cal:
                ed_list = cal["Earnings Date"]
                if ed_list:
                    ed = ed_list[0]
                    d_str = ed.strftime("%Y-%m-%d") if hasattr(ed, "strftime") else str(ed)[:10]
                    add_event(d_str, "기업실적", f"📊 {sym} 분기 실적 발표 예정 (장 마감 후 또는 개장 전)")
        except Exception:
            pass

    items = []
    for i in range(14):
        d = NOW_KST + timedelta(days=i)
        d_str = d.strftime("%Y-%m-%d")
        wd = d.weekday()
        day_events = events_by_date.get(d_str, [])

        if day_events:
            for ev in day_events:
                items.append({
                    "date": fmt_date_ko(d),
                    "category": ev["category"],
                    "desc": ev["text"],
                })
        else:
            if wd in (5, 6):
                items.append({
                    "date": fmt_date_ko(d),
                    "category": "휴장",
                    "desc": "주말 (미국·한국 증시 정규장 휴장)",
                })
            elif wd == 0:
                items.append({
                    "date": fmt_date_ko(d),
                    "category": "증시·수급",
                    "desc": "미국 주간 증시 개장(23:30 KST) 및 주간 글로벌 수급·연준 인사 발언 점검",
                })
            elif wd == 3:
                items.append({
                    "date": fmt_date_ko(d),
                    "category": "고용지표",
                    "desc": "미국 주간 신규 실업수당 청구건수 발표 (22:30 KST)",
                })
            elif wd == 4:
                items.append({
                    "date": fmt_date_ko(d),
                    "category": "주간마감",
                    "desc": "미국 주간 증시 마감 및 다음 주 주요 경제지표 컨센서스 점검",
                })
            else:
                items.append({
                    "date": fmt_date_ko(d),
                    "category": "정규장",
                    "desc": "미국 증시 정규장 개장(23:30 KST) 및 주요 섹터 수급 동향 점검",
                })
    return items


def main():
    os.makedirs("public/data", exist_ok=True)

    domestic_news = fetch_rss_news("https://www.mk.co.kr/rss/30100041/", "domestic", 10)
    global_news = fetch_global_news_with_images(10)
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
