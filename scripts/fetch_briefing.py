import base64
import html as html_lib
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
import pytz
import requests
import yfinance as yf
import feedparser

try:
    from bs4 import BeautifulSoup
    HAS_BS4 = True
except Exception:
    try:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "beautifulsoup4"])
        from bs4 import BeautifulSoup
        HAS_BS4 = True
    except Exception:
        HAS_BS4 = False

KST = pytz.timezone("Asia/Seoul")
NOW_KST = datetime.now(KST)
WEEKDAYS_KO = ["월", "화", "수", "목", "금", "토", "일"]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}

NOISE_PATTERNS = [
    r"무단\s*전재", r"재배포\s*금지", r"저작권자", r"ⓒ", r"Copyright",
    r"Sign up", r"Subscribe", r"All rights reserved", r"Cookie", r"Privacy Policy",
    r"Terms of Service", r"로그인", r"회원가입", r"구독하기", r"기사제보",
    r"관련\s*기사", r"많이\s*본\s*뉴스", r"추천\s*기사", r"이메일", r"@",
    r"입력\s*20\d\d", r"수정\s*20\d\d", r"기자\s*=", r"특파원\s*=",
    r"Google\s*검색에서\s*매일경제", r"더\s*자주\s*볼\s*수\s*있습니다",
    r"Thank you for your patience",
]

BIGTECH_PATTERNS = [
    ("Tesla", r"\b(tsla|tesla|elon musk|cybertruck|optimus|fsd|autopilot)\b"),
    ("Microsoft", r"\b(msft|microsoft|satya nadella|copilot|azure|xbox)\b"),
    ("Google", r"\b(googl|goog|google|alphabet|sundar pichai|gemini|deepmind|waymo|youtube)\b"),
    ("NVIDIA", r"\b(nvda|nvidia|jensen huang|cuda|blackwell|rubin|geforce)\b"),
    ("Apple", r"\b(aapl|apple|tim cook|iphone|ipad|macbook|ios|vision pro|siri)\b"),
    ("Amazon", r"\b(amzn|amazon|andy jassy|aws|prime)\b"),
    ("Meta", r"\b(meta|facebook|instagram|whatsapp|mark zuckerberg|llama|quest)\b"),
    ("Broadcom", r"\b(avgo|broadcom|vmware)\b"),
    ("Micron", r"\b(mu|micron|hbm)\b"),
    ("AMD", r"\b(amd|advanced micro devices|lisa su|ryzen|epyc|instinct)\b"),
    ("OpenAI", r"\b(openai|chatgpt|sam altman|sora)\b"),
]


def safe_num(val, decimals=2, default=0.0):
    try:
        if val is None:
            return default
        num = float(val)
        if not math.isfinite(num):
            return default
        return round(num, decimals)
    except Exception:
        return default


def safe_opt_num(val, decimals=2):
    try:
        if val is None:
            return None
        num = float(val)
        if not math.isfinite(num):
            return None
        return round(num, decimals)
    except Exception:
        return None


def detect_bigtech_label(title, summary="", default_tag="BigTech"):
    haystack = f"{title or ''} {summary or ''}"
    for brand, pat in BIGTECH_PATTERNS:
        if re.search(pat, haystack, re.IGNORECASE):
            return brand
    if default_tag and default_tag not in ("BigTech", "TechCrunch", "The Verge", "Ars Technica", "WIRED", "CNBC Tech"):
        return default_tag
    return "BigTech"


def is_korean_domestic_article(title, summary=""):
    t = str(title or "").strip()
    if not t:
        return False
    if re.search(r"[ぁ-んァ-ン]", t) or re.search(r"[ぁ-んァ-ン]", str(summary or "")):
        return False
    ko_chars = len(re.findall(r"[가-힣]", t))
    en_chars = len(re.findall(r"[A-Za-z]", t))
    if ko_chars < 2:
        return False
    if en_chars > ko_chars * 1.5:
        return False
    return True


def normalize_title_key(title):
    s = str(title or "").strip()
    s = re.sub(r"^[\[\(【][^\]\)】]{1,12}[\]\)】]\s*", "", s)
    s = re.sub(r"[^\w가-힣]", "", s).lower()
    return s[:30]


def fmt_date_ko(dt):
    return f"{dt.strftime('%Y-%m-%d')} ({WEEKDAYS_KO[dt.weekday()]})"


def fmt_datetime_en_wd(dt):
    return dt.strftime("%Y년 %m월 %d일(%a) %H:00 KST")


def build_history_series(ticker_symbol, decimals=2):
    series = {"daily": [], "weekly": [], "monthly": []}
    try:
        tk = yf.Ticker(ticker_symbol)
        h_daily = tk.history(period="1mo", interval="1d")
        for idx, row in h_daily.iterrows():
            v = safe_opt_num(row.get("Close"), decimals)
            if v is not None:
                series["daily"].append({"date": idx.strftime("%m-%d"), "value": v})

        h_weekly = tk.history(period="6mo", interval="1wk")
        for idx, row in h_weekly.iterrows():
            v = safe_opt_num(row.get("Close"), decimals)
            if v is not None:
                series["weekly"].append({"date": idx.strftime("%y.%m.%d"), "value": v})

        h_monthly = tk.history(period="2y", interval="1mo")
        for idx, row in h_monthly.iterrows():
            v = safe_opt_num(row.get("Close"), decimals)
            if v is not None:
                series["monthly"].append({"date": idx.strftime("%Y-%m"), "value": v})
    except Exception:
        pass
    return series


def get_quote_change(ticker_symbol, decimals=2):
    try:
        tk = yf.Ticker(ticker_symbol)
        hist = tk.history(period="5d")
        closes = [safe_opt_num(x, 6) for x in hist["Close"].tolist()] if len(hist) > 0 else []
        closes = [x for x in closes if x is not None]
        if len(closes) >= 2:
            prev_close = closes[-2]
            last_close = closes[-1]
        elif len(closes) == 1:
            last_close = closes[-1]
            prev_close = last_close
        else:
            return None
        diff = last_close - prev_close
        pct = (diff / prev_close * 100) if prev_close != 0 else 0.0
        return {
            "price": safe_num(last_close, decimals, 0.0),
            "diff": safe_num(diff, decimals, 0.0),
            "pct": safe_num(pct, 2, 0.0),
        }
    except Exception:
        return None


def fetch_cnn_fear_greed():
    url = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
    try:
        res = requests.get(url, headers=HEADERS, timeout=10)
        data = res.json()
        fg = data.get("fear_and_greed", {})
        score = safe_num(fg.get("score"), 1, 40.0)
        prev = safe_num(fg.get("previous_close"), 1, score)
        rating = str(fg.get("rating", "neutral")).lower()
        rating_map = {
            "extreme fear": "극단적 공포 (Extreme Fear)",
            "fear": "공포 (Fear)",
            "neutral": "중립 (Neutral)",
            "greed": "탐욕 (Greed)",
            "extreme greed": "극단적 탐욕 (Extreme Greed)",
        }
        diff = safe_num(score - prev, 1, 0.0)
        pct = safe_num((diff / prev * 100) if prev != 0 else 0.0, 2, 0.0)

        raw_hist = data.get("fear_and_greed_historical", {}).get("data", [])
        all_pts = []
        for pt in raw_hist:
            ts = pt.get("x")
            y = safe_opt_num(pt.get("y"), 1)
            if ts and y is not None:
                dt = datetime.fromtimestamp(float(ts) / 1000.0, tz=KST)
                all_pts.append((dt, y))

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
            results.append({"id": sym, "name": name, "sub": sub, **q, "history": build_history_series(sym, 2)})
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

    return {"fearGreed": fg, "vix": vix, "us10y": tnx, "wti": wti, "gold": gold, "usdkrw": usdkrw}


def fetch_big_tech():
    tickers = ["MSFT", "GOOGL", "TSLA", "AAPL", "NVDA", "AMZN", "META", "AVGO", "MU", "AMD"]
    items = []
    for sym in tickers:
        q = get_quote_change(sym, 2) or {"price": 0.0, "diff": 0.0, "pct": 0.0}
        per, pbr, roe = None, None, None
        try:
            info = yf.Ticker(sym).info or {}
            per = safe_opt_num(info.get("trailingPE"), 2)
            pbr = safe_opt_num(info.get("priceToBook"), 2)
            raw_roe = safe_opt_num(info.get("returnOnEquity"), 6)
            if raw_roe is not None:
                roe = safe_num(raw_roe * 100, 2, None)
        except Exception:
            pass
        items.append({
            "ticker": sym,
            "price": safe_num(q.get("price"), 2, 0.0),
            "diff": safe_num(q.get("diff"), 2, 0.0),
            "pct": safe_num(q.get("pct"), 2, 0.0),
            "per": per,
            "pbr": pbr,
            "roe": roe,
            "history": build_history_series(sym, 2),
        })
    return items


def decode_google_news_url(url):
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
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def is_clean_sentence(s):
    if not s or len(s) < 14 or len(s) > 280:
        return False
    code_chars = re.findall(r'[{}\[\]();=<>~|\\^$#`]', s)
    if len(code_chars) / len(s) > 0.06:
        return False
    if re.search(r'[A-Za-z0-9_~!=+]{24,}', s):
        return False
    for pat in NOISE_PATTERNS:
        if re.search(pat, s, re.IGNORECASE):
            return False
    return True


def extract_page_details(target_url, need_image=False):
    result = {"paragraphs": [], "image": ""}
    if not target_url or not target_url.startswith("http") or not HAS_BS4:
        return result
    try:
        res = requests.get(target_url, headers=HEADERS, timeout=7, allow_redirects=True)
        if not res.ok:
            return result
        res.encoding = res.apparent_encoding or res.encoding
        soup = BeautifulSoup(res.text[:280000], "html.parser")

        if need_image:
            for meta_sel in [
                'meta[property="og:image"]',
                'meta[name="twitter:image"]',
                'meta[name="twitter:image:src"]',
                'link[rel="image_src"]',
            ]:
                m_tag = soup.select_one(meta_sel)
                if m_tag:
                    cand = (m_tag.get("content") or m_tag.get("href") or "").strip()
                    if cand.startswith("http") and "logo" not in cand.lower():
                        result["image"] = cand
                        break

        for tag in soup(["script", "style", "nav", "header", "footer", "aside", "figure", "button"]):
            tag.decompose()

        candidates = []
        for sel in ["#articletxt", ".story-news", ".news_body", ".text_area", ".caas-body", "article", "main"]:
            node = soup.select_one(sel)
            if node:
                for p in node.find_all(["p", "div"]):
                    txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
                    if 20 <= len(txt) <= 280 and is_clean_sentence(txt):
                        candidates.append(txt)
                if len(candidates) >= 5:
                    break
        result["paragraphs"] = candidates[:8]
    except Exception:
        pass
    return result


def compose_four_to_five_lines(page_lines, title, raw_rss, source, category, region):
    lines = []
    seen = set()

    def push(s):
        cleaned = re.sub(r"^[\[【\(][^\]】\)]{2,25}[\]】\)]\s*", "", (s or "")).strip()
        cleaned = re.sub(r"^[가-힣]{2,4}\s*기자\s*=\s*", "", cleaned).strip()
        if not is_clean_sentence(cleaned):
            return
        key = re.sub(r"\W+", "", cleaned)[:24]
        if key and key not in seen:
            seen.add(key)
            lines.append(cleaned)

    if raw_rss:
        for part in re.split(r"(?<=[.!?])\s+|(?<=다\.)\s+|(?<=요\.)\s+", raw_rss):
            push(part)
            if len(lines) >= 5:
                break

    if len(lines) < 5:
        for p in page_lines:
            for part in re.split(r"(?<=[.!?])\s+|(?<=다\.)\s+|(?<=요\.)\s+", p):
                push(part)
                if len(lines) >= 5:
                    break
            if len(lines) >= 5:
                break

    if region == "domestic":
        extra_pool = [
            f"보도 출처는 {source}이며 주요 분류는 {category}입니다.",
            f"핵심 주제는 '{title}'으로 관련 동향과 시장 반응이 주목됩니다.",
            f"정책 방향, 업종별 수급 변화 및 기업 실적에 미칠 영향을 함께 살펴볼 필요가 있습니다.",
            f"자세한 원문 기사와 추가 내용은 하단 '원문 보기 ↗'에서 바로 확인할 수 있습니다.",
        ]
    else:
        extra_pool = [
            f"Source: {source} ({category}).",
            f"Topic: {title}.",
            f"Market implications for global equities, interest rates, and sector sentiment are in focus.",
            f"Full article details are available via the original source link below.",
        ]

    for extra in extra_pool:
        if len(lines) >= 4:
            break
        push(extra)

    return lines[:5]


def enrich_article_details(item):
    url = item.get("url", "")
    raw_rss = item.get("rawSummary", "")
    orig_title = item["title"]
    region = item.get("region", "domestic")
    target_url = decode_google_news_url(url) if (url and url != "#") else ""
    need_img = not bool(item.get("image"))

    page_info = extract_page_details(target_url, need_image=need_img) if target_url else {"paragraphs": [], "image": ""}
    if need_img and page_info.get("image"):
        item["image"] = page_info["image"]

    lines = compose_four_to_five_lines(
        page_info.get("paragraphs", []),
        orig_title,
        raw_rss,
        item.get("source", ""),
        item.get("category", ""),
        region,
    )

    if item.get("regionLabel") == "빅테크":
        item["badgeTag"] = detect_bigtech_label(orig_title, raw_rss, item.get("badgeTag", "BigTech"))

    item["keyPoints"] = lines
    item["fullContent"] = "\n".join(lines)
    if lines:
        item["summary"] = lines[0][:147] + "..." if len(lines[0]) > 150 else lines[0]

    item.pop("rawSummary", None)
    return item


def deduplicate_shared_boilerplate(items):
    if len(items) < 2:
        return items

    freq = {}
    for it in items:
        for line in it.get("keyPoints", []):
            freq[line] = freq.get(line, 0) + 1

    repeated = {line for line, cnt in freq.items() if cnt >= 2}
    if not repeated:
        return items

    for it in items:
        filtered = [l for l in it.get("keyPoints", []) if l not in repeated]
        if not filtered:
            filtered = [it["title"]]
        it["keyPoints"] = filtered[:5]
        it["fullContent"] = "\n".join(it["keyPoints"])
        it["summary"] = it["keyPoints"][0][:147] + "..." if len(it["keyPoints"][0]) > 150 else it["keyPoints"][0]

    return items


def parse_entries_to_items(entries, region, default_source, start_idx=1, limit=25, tag_prefix=None, region_label=None):
    news_list = []
    categories = ["증시·금융", "거시·정책", "반도체·AI", "환율·채권", "글로벌·산업"]
    for offset, entry in enumerate(entries[:limit]):
        idx = start_idx + offset
        title = entry.get("title", "").strip()
        link = entry.get("link", "#").strip()
        content_list = entry.get("content", [])
        raw_content = content_list[0].get("value", "") if (isinstance(content_list, list) and content_list) else ""
        raw_summary = raw_content or entry.get("summary", entry.get("description", "")).strip()

        img_url = extract_rss_image(entry, raw_summary)
        clean_rss = clean_html_text(raw_summary)

        if region == "domestic" and not is_korean_domestic_article(title, clean_rss):
            continue

        source = entry.get("source", {}).get("title") if isinstance(entry.get("source"), dict) else None
        if not source:
            source = default_source

        cat = categories[idx % len(categories)]
        if any(k in title for k in ["반도체", "AI", "엔비디아", "NVIDIA", "칩", "TSMC", "삼성전자", "하이닉스", "MSFT", "GOOGL", "TSLA", "Microsoft", "Google", "Tesla", "OpenAI", "Apple", "Meta", "Amazon"]):
            cat = "반도체·AI"
        elif any(k in title for k in ["환율", "금리", "국채", "달러", "엔화", "연준", "Fed", "한은", "Treasury", "Yield"]):
            cat = "환율·채권"
        elif any(k in title for k in ["코스피", "코스닥", "나스닥", "다우", "S&P", "증시", "주가", "Stock", "Nasdaq", "Dow", "Wall Street"]):
            cat = "증시·금융"
        elif any(k in title for k in ["예산", "정부", "정책", "관세", "성장률", "물가", "고용", "Inflation", "Tariff", "GDP"]):
            cat = "거시·정책"

        badge_tag = detect_bigtech_label(title, clean_rss, tag_prefix) if region_label == "빅테크" else cat

        initial_points = compose_four_to_five_lines([], title, clean_rss, source, cat, region)
        card_summary = initial_points[0] if initial_points else title
        if len(card_summary) > 150:
            card_summary = card_summary[:147] + "..."

        prefix_code = "kr" if region == "domestic" else "gl"
        kw_list = [tag_prefix, cat, source] if tag_prefix else [cat, source, "DailyBriefing"]

        news_list.append({
            "id": f"{prefix_code}-{idx:02d}",
            "region": region,
            "regionLabel": region_label or ("국내" if region == "domestic" else "해외"),
            "badgeNum": f"{idx:02d}",
            "badgeTag": badge_tag,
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


def fetch_domestic_news(limit=20):
    """국내 경제 뉴스 20건 (조선비즈 제외 · 주요 경제전문지 중심)"""
    feeds = [
        ("https://www.hankyung.com/feed/economy", "한국경제", 2),
        ("https://www.mk.co.kr/rss/30100041/", "매일경제", 2),
        ("https://m.sedaily.com/rss/economy", "서울경제", 2),
        ("https://www.fnnews.com/rss/r20/fn_realnews_all.xml", "파이낸셜뉴스", 2),
        ("https://view.asiae.co.kr/rss/all.htm", "아시아경제", 2),
        ("https://rss.edaily.co.kr/economy_news.xml", "이데일리", 2),
        ("https://www.yna.co.kr/rss/economy.xml", "연합뉴스", 2),
        ("https://www.hankyung.com/feed/stock", "한국경제 증권", 2),
        ("https://www.mk.co.kr/rss/50200011/", "매일경제 증권", 2),
        ("https://m.sedaily.com/rss/market", "서울경제 마켓시그널", 2),
    ]
    collected = []
    seen_keys = set()

    for feed_url, default_src, quota in feeds:
        if len(collected) >= limit:
            break
        feed = feedparser.parse(feed_url)
        parsed = parse_entries_to_items(
            feed.entries,
            region="domestic",
            default_source=default_src,
            start_idx=len(collected) + 1,
            limit=quota + 10,
            region_label="국내",
        )
        added = 0
        for item in parsed:
            key = normalize_title_key(item["title"])
            if key and key not in seen_keys and added < quota and len(collected) < limit:
                seen_keys.add(key)
                item["id"] = f"kr-{len(collected) + 1:02d}"
                item["badgeNum"] = f"{len(collected) + 1:02d}"
                collected.append(item)
                added += 1

    if len(collected) < limit:
        for feed_url, default_src, _ in feeds:
            if len(collected) >= limit:
                break
            feed = feedparser.parse(feed_url)
            parsed = parse_entries_to_items(
                feed.entries,
                region="domestic",
                default_source=default_src,
                start_idx=len(collected) + 1,
                limit=limit * 2,
                region_label="국내",
            )
            for item in parsed:
                key = normalize_title_key(item["title"])
                if key and key not in seen_keys and len(collected) < limit:
                    seen_keys.add(key)
                    item["id"] = f"kr-{len(collected) + 1:02d}"
                    item["badgeNum"] = f"{len(collected) + 1:02d}"
                    collected.append(item)

    with ThreadPoolExecutor(max_workers=5) as executor:
        collected = list(executor.map(enrich_article_details, collected))
    return deduplicate_shared_boilerplate(collected)


def fetch_global_news_with_images(limit=20):
    """해외 경제 뉴스 20건 (영문 원문 유지 · 주요 글로벌 경제매체 종합)"""
    feeds = [
        ("https://feeds.bbci.co.uk/news/business/rss.xml", "BBC Business", 4),
        ("https://www.theguardian.com/uk/business/rss", "The Guardian", 4),
        ("https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664", "CNBC Finance", 4),
        ("https://feeds.content.dowjones.io/public/rss/mw_topstories", "MarketWatch", 3),
        ("https://finance.yahoo.com/news/rssindex", "Yahoo Finance", 3),
        ("https://feeds.bloomberg.com/markets/news.rss", "Bloomberg Markets", 2),
    ]
    collected = []
    seen_keys = set()
    for feed_url, default_src, quota in feeds:
        if len(collected) >= limit:
            break
        feed = feedparser.parse(feed_url)
        parsed = parse_entries_to_items(
            feed.entries,
            region="global",
            default_source=default_src,
            start_idx=len(collected) + 1,
            limit=quota + 8,
            region_label="해외",
        )
        added = 0
        for item in parsed:
            key = normalize_title_key(item["title"])
            if key and key not in seen_keys and added < quota and len(collected) < limit:
                seen_keys.add(key)
                item["id"] = f"gl-{len(collected) + 1:02d}"
                item["badgeNum"] = f"{len(collected) + 1:02d}"
                collected.append(item)
                added += 1

    if len(collected) < limit:
        for feed_url, default_src, _ in feeds:
            if len(collected) >= limit:
                break
            feed = feedparser.parse(feed_url)
            parsed = parse_entries_to_items(
                feed.entries,
                region="global",
                default_source=default_src,
                start_idx=len(collected) + 1,
                limit=limit * 2,
                region_label="해외",
            )
            for item in parsed:
                key = normalize_title_key(item["title"])
                if key and key not in seen_keys and len(collected) < limit:
                    seen_keys.add(key)
                    item["id"] = f"gl-{len(collected) + 1:02d}"
                    item["badgeNum"] = f"{len(collected) + 1:02d}"
                    collected.append(item)

    with ThreadPoolExecutor(max_workers=5) as executor:
        collected = list(executor.map(enrich_article_details, collected))
    return deduplicate_shared_boilerplate(collected)


def fetch_priority_bigtech_news(limit=20):
    """빅테크 뉴스 20건 (MSFT/GOOGL/TSLA 우선 + TechCrunch, The Verge, Ars Technica, Wired, CNBC Tech, Yahoo Finance 종합)"""
    feeds = [
        ("https://feeds.finance.yahoo.com/rss/2.0/headline?s=MSFT,GOOGL,TSLA&region=US&lang=en-US", "Yahoo Finance", 4, "BigTech"),
        ("https://techcrunch.com/feed/", "TechCrunch", 4, "TechCrunch"),
        ("https://www.theverge.com/rss/index.xml", "The Verge", 3, "The Verge"),
        ("https://feeds.arstechnica.com/arstechnica/index", "Ars Technica", 3, "Ars Technica"),
        ("https://www.wired.com/feed/rss", "WIRED", 2, "WIRED"),
        ("https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=19854910", "CNBC Tech", 2, "CNBC Tech"),
        ("https://feeds.finance.yahoo.com/rss/2.0/headline?s=NVDA,AAPL,AMZN,META,AVGO,AMD&region=US&lang=en-US", "Yahoo Finance · Semi/AI", 2, "BigTech"),
    ]
    collected = []
    seen_keys = set()

    for feed_url, default_src, quota, tag in feeds:
        if len(collected) >= limit:
            break
        feed = feedparser.parse(feed_url)
        items = parse_entries_to_items(
            feed.entries,
            region="global",
            default_source=default_src,
            start_idx=len(collected) + 1,
            limit=quota + 8,
            tag_prefix=tag,
            region_label="빅테크",
        )
        added = 0
        for item in items:
            key = normalize_title_key(item["title"])
            if key and key not in seen_keys and added < quota and len(collected) < limit:
                seen_keys.add(key)
                collected.append(item)
                added += 1

    if len(collected) < limit:
        for feed_url, default_src, _, tag in feeds:
            if len(collected) >= limit:
                break
            feed = feedparser.parse(feed_url)
            items = parse_entries_to_items(
                feed.entries,
                region="global",
                default_source=default_src,
                start_idx=len(collected) + 1,
                limit=limit * 2,
                tag_prefix=tag,
                region_label="빅테크",
            )
            for item in items:
                key = normalize_title_key(item["title"])
                if key and key not in seen_keys and len(collected) < limit:
                    seen_keys.add(key)
                    collected.append(item)

    priority_regex = re.compile(r"(msft|microsoft|googl|goog|google|alphabet|tsla|tesla)", re.IGNORECASE)
    priority_items = [x for x in collected if priority_regex.search(f"{x['title']} {x['summary']}")]
    other_items = [x for x in collected if not priority_regex.search(f"{x['title']} {x['summary']}")]
    ordered = (priority_items + other_items)[:limit]

    for idx, item in enumerate(ordered, start=1):
        item["id"] = f"bt-{idx:02d}"
        item["badgeNum"] = f"{idx:02d}"

    with ThreadPoolExecutor(max_workers=5) as executor:
        ordered = list(executor.map(enrich_article_details, ordered))
    return deduplicate_shared_boilerplate(ordered)


def build_schedule():
    events_by_date = {}

    def add_event(date_str, category, text):
        events_by_date.setdefault(date_str, []).append({"category": category, "text": text})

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
                items.append({"date": fmt_date_ko(d), "category": ev["category"], "desc": ev["text"]})
        else:
            if wd in (5, 6):
                items.append({"date": fmt_date_ko(d), "category": "휴장", "desc": "주말 (미국·한국 증시 정규장 휴장)"})
            elif wd == 0:
                items.append({"date": fmt_date_ko(d), "category": "증시·수급", "desc": "미국 주간 증시 개장(23:30 KST) 및 주간 글로벌 수급·연준 인사 발언 점검"})
            elif wd == 3:
                items.append({"date": fmt_date_ko(d), "category": "고용지표", "desc": "미국 주간 신규 실업수당 청구건수 발표 (22:30 KST)"})
            elif wd == 4:
                items.append({"date": fmt_date_ko(d), "category": "주간마감", "desc": "미국 주간 증시 마감 및 다음 주 주요 경제지표 컨센서스 점검"})
            else:
                items.append({"date": fmt_date_ko(d), "category": "정규장", "desc": "미국 증시 정규장 개장(23:30 KST) 및 주요 섹터 수급 동향 점검"})
    return items


def main():
    os.makedirs("public/data", exist_ok=True)

    domestic_news = fetch_domestic_news(20)
    global_news = fetch_global_news_with_images(20)
    tech_news_raw = fetch_priority_bigtech_news(20)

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
        json.dump(payload, f, ensure_ascii=False, indent=2, allow_nan=False)

    print("Successfully generated public/data/briefing.json")


if __name__ == "__main__":
    main()
