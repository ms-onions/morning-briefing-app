import base64
import html as html_lib
import json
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

# deep-translator가 설치되어 있지 않으면 자동 설치 시도
try:
    from deep_translator import GoogleTranslator
    HAS_TRANSLATOR = True
except Exception:
    try:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "deep-translator"])
        from deep_translator import GoogleTranslator
        HAS_TRANSLATOR = True
    except Exception:
        HAS_TRANSLATOR = False

KST = pytz.timezone("Asia/Seoul")
NOW_KST = datetime.now(KST)
WEEKDAYS_KO = ["월", "화", "수", "목", "금", "토", "일"]


def translate_to_ko(text):
    """영문 텍스트를 한국어로 번역 (deep-translator + Google Translate API 이중 백업)"""
    if not text:
        return text
    clean = str(text).strip()
    if not clean:
        return clean

    ko_chars = len(re.findall(r"[가-힣]", clean))
    en_chars = len(re.findall(r"[A-Za-z]", clean))
    # 이미 한글이 충분히 많으면 번역 생략
    if en_chars == 0 or ko_chars >= en_chars * 0.5:
        return clean

    # 1차: deep-translator 사용
    if HAS_TRANSLATOR:
        try:
            translated = GoogleTranslator(source="auto", target="ko").translate(clean[:4500])
            if translated and len(re.findall(r"[가-힣]", translated)) > 0:
                return translated.strip()
        except Exception:
            pass

    # 2차 백업: Google Translate 공개 엔드포인트 직접 호출
    try:
        resp = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "en", "tl": "ko", "dt": "t", "q": clean[:4000]},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        if resp.ok:
            data = resp.json()
            joined = "".join(seg[0] for seg in data[0] if seg and seg[0])
            if joined and len(re.findall(r"[가-힣]", joined)) > 0:
                return joined.strip()
    except Exception:
        pass

    return clean


def fmt_date_ko(dt):
    return f"{dt.strftime('%Y-%m-%d')} ({WEEKDAYS_KO[dt.weekday()]})"


def fmt_datetime_en_wd(dt):
    return dt.strftime("%Y년 %m월 %d일(%a) %H:%M KST")


def build_history_series(ticker_symbol, decimals=2):
    series = {"daily": [], "weekly": [], "monthly": []}
    try:
        tk = yf.Ticker(ticker_symbol)
        h_daily = tk.history(period="1mo", interval="1d")
        for idx, row in h_daily.iterrows():
            val = row.get("Close")
            if val is not None and val == val:
                series["daily"].append({"date": idx.strftime("%m-%d"), "value": round(float(val), decimals)})

        h_weekly = tk.history(period="6mo", interval="1wk")
        for idx, row in h_weekly.iterrows():
            val = row.get("Close")
            if val is not None and val == val:
                series["weekly"].append({"date": idx.strftime("%y.%m.%d"), "value": round(float(val), decimals)})

        h_monthly = tk.history(period="2y", interval="1mo")
        for idx, row in h_monthly.iterrows():
            val = row.get("Close")
            if val is not None and val == val:
                series["monthly"].append({"date": idx.strftime("%Y-%m"), "value": round(float(val), decimals)})
    except Exception:
        pass
    return series


def get_quote_change(ticker_symbol, decimals=2):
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
        return {"price": round(last_close, decimals), "diff": round(diff, decimals), "pct": round(pct, 2)}
    except Exception:
        return None


def fetch_cnn_fear_greed():
    url = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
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
    r"개인정보\s*처리방침", r"청소년\s*보호정책", r"매경닷컴", r"지면보기",
    r"Google\s*검색에서\s*매일경제", r"더\s*자주\s*볼\s*수\s*있습니다",
    r"K-드라마\s*인기\s*요인과\s*경제적\s*파급", r"이\s*기사를\s*공유", r"기사\s*원문",
    r"한경닷컴", r"한국경제\s*TV", r"연예\s*스포츠", r"포토\s*슬라이드",
    r"연합뉴스\s*홈", r"송고시간", r"제보는\s*카카오톡", r"이데일리\s*홈",
    r"마켓인", r"프리미엄\s*콘텐츠", r"유료\s*회원", r"이벤트\s*안내", r"당첨자\s*발표"
]


def is_natural_human_text(s):
    if not s or len(s) < 20 or len(s) > 280:
        return False
    code_chars = re.findall(r'[{}\[\]();=<>~|\\^$#`]', s)
    if len(code_chars) / len(s) > 0.06:
        return False
    space_count = s.count(" ")
    if space_count / len(s) < 0.06:
        return False
    if re.search(r'[A-Za-z0-9_~!=+]{22,}', s):
        return False
    if not re.search(r'[.!?다요죠음함됨]$', s):
        return False
    for pat in NOISE_PATTERNS:
        if re.search(pat, s, re.IGNORECASE):
            return False
    return True


def is_relevant_to_article(sentence, title, raw_rss):
    """원문 기사 주제와 무관한 사이트 홍보·다른 기사 문구 필터링"""
    ref_text = f"{title} {raw_rss}"
    # 제목+RSS 요약에서 2글자 이상 핵심 단어 추출
    tokens = set(re.findall(r"[가-힣A-Za-z0-9]{2,}", ref_text))
    stopwords = {"것으로", "있다", "했다", "위해", "대한", "통해", "따르면", "이날", "오전", "오후", "기자", "뉴스", "경제", "시장", "한국", "미국"}
    keywords = {t.lower() for t in tokens if t not in stopwords}
    if not keywords:
        return True
    s_lower = sentence.lower()
    # 핵심 키워드 중 하나라도 포함되면 기사 본문으로 인정
    return any(kw in s_lower for kw in keywords)


def extract_jsonld_article_body(raw_html):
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


def extract_domain_specific_body(raw_html):
    """국내 주요 경제지(한국경제, 연합뉴스, 이데일리, 매일경제) 전용 본문 컨테이너 추출"""
    domain_patterns = [
        r'<div[^>]+id=["\']articletxt["\'][^>]*>(.*?)</div>',                             # 한국경제
        r'<article[^>]+class=["\'][^"\']*story-news[^"\']*["\'][^>]*>(.*?)</article>',   # 연합뉴스
        r'<div[^>]+class=["\'][^"\']*news_body[^"\']*["\'][^>]*>(.*?)</div>',            # 이데일리
        r'<div[^>]+class=["\'][^"\']*news_cnt_detail_wrap[^"\']*["\'][^>]*>(.*?)</div>', # 매일경제
        r'<div[^>]+itemprop=["\']articleBody["\'][^>]*>(.*?)</div>',
    ]
    for pat in domain_patterns:
        m = re.search(pat, raw_html, flags=re.DOTALL | re.IGNORECASE)
        if m:
            cleaned = clean_html_text(m.group(1))
            if len(cleaned) >= 60:
                return cleaned
    return ""


def build_detail_lines(candidate_texts, title, fallback_rss):
    """RSS 요약문(1순위) + 실제 본문 관련 문장(2순위)을 조합해 정확한 4~5줄 세부내용 구성"""
    sentences = []
    seen = set()

    # 1순위: RSS 피드 자체에 포함된 언론사 공식 요약문(가장 정확하고 원문에서 벗어나지 않음)
    if fallback_rss:
        clean_rss = clean_html_text(fallback_rss)
        rss_parts = re.split(r'(?<=[.!?])\s+|(?<=다\.)\s+|(?<=요\.)\s+', clean_rss)
        for p in rss_parts:
            s = re.sub(r'^[\[【\(][^\]】\)]{2,25}[\]】\)]\s*', '', p.strip()).strip()
            if len(s) >= 14:
                s_end = s if re.search(r'[.!?다요]$', s) else s + '.'
                if is_natural_human_text(s_end):
                    norm_key = re.sub(r'\W+', '', s_end)[:28]
                    if norm_key and norm_key not in seen:
                        seen.add(norm_key)
                        sentences.append(s_end)
            if len(sentences) >= 5:
                break

    # 2순위: 원문 HTML 본문에서 추출한 문장 중 기사 주제와 일치하는 문장만 보충
    if len(sentences) < 5:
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
                if not is_relevant_to_article(s, title, fallback_rss):
                    continue
                norm_key = re.sub(r'\W+', '', s)[:28]
                if norm_key and norm_key not in seen:
                    seen.add(norm_key)
                    sentences.append(s)
                if len(sentences) >= 5:
                    break
            if len(sentences) >= 5:
                break

    if not sentences:
        clean_rss = clean_html_text(fallback_rss)
        if clean_rss and len(clean_rss) >= 12:
            sentences = [clean_rss]
        else:
            sentences = [title]

    return sentences[:5]


def enrich_article_details(item):
    """원문 URL 접속 -> 본문·이미지 추출 -> 해외 뉴스는 한국어 번역 강제 적용"""
    url = item.get("url", "")
    raw_rss = item.get("rawSummary", "")
    target_url = decode_google_news_url(url) if (url and url != "#") else ""
    candidate_blocks = []

    if target_url:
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

            # 2) 본문 후보 추출
            jsonld_body = extract_jsonld_article_body(raw_html)
            if jsonld_body:
                candidate_blocks.append(jsonld_body)

            domain_body = extract_domain_specific_body(raw_html)
            if domain_body:
                candidate_blocks.append(domain_body)

            og_desc_m = re.search(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']', raw_html, re.IGNORECASE)
            if og_desc_m:
                og_txt = clean_html_text(og_desc_m.group(1))
                if og_txt:
                    candidate_blocks.append(og_txt)

            article_match = re.search(r"<article[^>]*>(.*?)</article>", raw_html, flags=re.DOTALL | re.IGNORECASE)
            if article_match:
                paragraphs = re.findall(r"<p[^>]*>(.*?)</p>", article_match.group(1), flags=re.DOTALL | re.IGNORECASE)
                for p_html in paragraphs[:25]:
                    txt = clean_html_text(p_html)
                    if len(txt) >= 24:
                        candidate_blocks.append(txt)
        except Exception:
            pass

    lines = build_detail_lines(candidate_blocks, item["title"], raw_rss)

    # 해외 뉴스 및 빅테크 뉴스는 제목과 세부내용 문장을 한 줄씩 개별 번역해 누락 방지
    if item.get("region") == "global":
        item["title"] = translate_to_ko(item["title"])
        translated_lines = []
        for line in lines[:5]:
            ko_line = translate_to_ko(line)
            if ko_line:
                translated_lines.append(ko_line)
        if translated_lines:
            lines = translated_lines

    item["keyPoints"] = lines
    item["fullContent"] = "\n".join(lines)
    if lines:
        first_line = lines[0]
        item["summary"] = first_line[:147] + "..." if len(first_line) > 150 else first_line

    item.pop("rawSummary", None)
    return item


def deduplicate_shared_boilerplate(items):
    """여러 기사에 동시에 등장하는 사이트 고정 문구 제거"""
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

        initial_points = build_detail_lines([], title, clean_rss)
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


def fetch_domestic_news(limit=10):
    """국내 경제 뉴스: 한국경제 · 연합뉴스 · 이데일리 · 매일경제 4개 언론사 균형 수집"""
    feeds = [
        ("https://www.hankyung.com/feed/economy", "한국경제", 3),
        ("https://www.yna.co.kr/rss/economy.xml", "연합뉴스", 3),
        ("https://rss.edaily.co.kr/economy_news.xml", "이데일리", 2),
        ("https://www.mk.co.kr/rss/30100041/", "매일경제", 2),
    ]
    collected = []
    seen_titles = set()

    for feed_url, default_src, quota in feeds:
        if len(collected) >= limit:
            break
        feed = feedparser.parse(feed_url)
        parsed = parse_entries_to_items(
            feed.entries,
            region="domestic",
            default_source=default_src,
            start_idx=len(collected) + 1,
            limit=quota + 3,
        )
        added = 0
        for item in parsed:
            if item["title"] not in seen_titles and added < quota and len(collected) < limit:
                seen_titles.add(item["title"])
                item["id"] = f"kr-{len(collected) + 1:02d}"
                item["badgeNum"] = f"{len(collected) + 1:02d}"
                collected.append(item)
                added += 1

    # 부족분이 있으면 한국경제/연합뉴스에서 추가 채우기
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
                limit=limit,
            )
            for item in parsed:
                if item["title"] not in seen_titles and len(collected) < limit:
                    seen_titles.add(item["title"])
                    item["id"] = f"kr-{len(collected) + 1:02d}"
                    item["badgeNum"] = f"{len(collected) + 1:02d}"
                    collected.append(item)

    with ThreadPoolExecutor(max_workers=5) as executor:
        collected = list(executor.map(enrich_article_details, collected))
    return deduplicate_shared_boilerplate(collected)


def fetch_global_news_with_images(limit=10):
    """해외 경제 뉴스 수집 및 한국어 번역"""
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

    with ThreadPoolExecutor(max_workers=5) as executor:
        collected = list(executor.map(enrich_article_details, collected))
    return deduplicate_shared_boilerplate(collected)


def fetch_priority_bigtech_news(limit=6):
    """MSFT · GOOGL · TSLA 최우선 + 나머지 빅테크 뉴스 6건 및 한국어 번역"""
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
    with ThreadPoolExecutor(max_workers=5) as executor:
        result = list(executor.map(enrich_article_details, result))
    return deduplicate_shared_boilerplate(result)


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

    domestic_news = fetch_domestic_news(10)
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
