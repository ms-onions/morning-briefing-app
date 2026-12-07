Daily Briefing (날씨/증시/뉴스) 웹앱 프로젝트 명세서
1. GitHub 저장소 파일(코드) 목록
웹앱 구동 및 자동 업데이트를 위해 GitHub 저장소에 작성·배치된 파일 목록입니다.
public/index.html — 프런트엔드 웹앱 메인 페이지 (HTML, Tailwind CSS, Vanilla JS 통합 단일 파일)
scripts/fetch_briefing.py — 데이터 수집·가공·한국어 번역 파이썬 스크립트
.github/workflows/briefing.yml — GitHub Actions 자동 실행 스케줄 워크플로우 설정 파일
public/data/briefing.json — fetch_briefing.py 실행 결과로 자동 생성·갱신되는 데이터 저장 파일
2. 프로젝트 개요 및 배포 아키텍처
서비스 목적: 한국 지역별 날씨, 미국 증시 4대 지수, 시장 심리 및 위험 지표, 미국 빅테크 10종목 주가·밸류에이션, 국내외 경제·빅테크 뉴스, 향후 14일 주요 일정을 한눈에 확인하는 정적 웹 대시보드
서버리스 정적 파이프라인:
데이터 수집 (scripts/fetch_briefing.py): GitHub Actions가 지정된 스케줄에 따라 파이썬 스크립트를 실행해 public/data/briefing.json을 생성·커밋
자동 배포 (Vercel): GitHub 저장소 main 브랜치에 새 JSON이 푸시되면 Vercel이 정적 사이트(public/)를 자동 재배포
프런트엔드 (public/index.html): 브라우저에서 briefing.json과 실시간 Open-Meteo 날씨 API를 조회해 렌더링 (LLM API 토큰 사용량 0)
3. 자동 실행 스케줄 (.github/workflows/briefing.yml)
실행 주기: 한국 시간(KST) 06:00 ~ 24:00(00시 포함) 매시간 정시 실행
UTC Cron 표현식: 0 21,22,23,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15 * * *
수동 실행: workflow_dispatch 활성화 (GitHub Actions 탭에서 즉시 실행 가능)
4. 섹션별 데이터 구성 및 핵심 규칙
A. 프런트엔드 (public/index.html)
상단 헤더 및 기준 시각 표기
briefing.json의 updatedAt을 정규화(formatOnTheHourText)하여 항상 **가장 최근 정시(%H:00 KST)**로 표시
우측 상단 새로고침(↻) 버튼 클릭 시 최신 briefing.json과 날씨를 재조회하고 정시 기준 시각 토스트 알림 표시
다크/라이트 모드 전환 지원
메인 3단 탭 구성
🌤️ 날씨·시장·일정:
한국 지역별 날씨: Open-Meteo API 실시간 연동, 기본값 경기도 화성시 동탄, 주요 도시 퀵 버튼 및 지역 검색 지원, 날짜 행 클릭 시 3시간 간격 상세 예보 모달 표시
미국 증시 (4대 지수): S&P 500, NASDAQ Composite, Dow Jones, Russell 2000 (타일 클릭 시 일별 1M / 주별 6M / 월별 2Y 변동이력 SVG 차트 모달)
시장 심리 및 위험 지표: CNN Fear & Greed Index, VIX, 미국 10년물 국채금리, WTI 원유, 금(Gold), 원/달러 환율 (차트 모달 지원)
미국 주요 빅테크 주가 (10종목): MSFT, GOOGL, TSLA, AAPL, NVDA, AMZN, META, AVGO, MU, AMD의 주가, 등락률, PER, PBR, ROE 표시 및 종목별 추이 차트 모달
주요 일정 (향후 14일, KST): FOMC 정례회의, CPI/PPI/PCE 거시지표, 선물·옵션 만기일, 빅테크 실적 발표일 자동 병합
🇰🇷 국내경제뉴스:
총 20건 카드 그리드 표시, 카테고리 필터(증시·금융, 거시·정책, 반도체·AI, 환율·채권, 글로벌·산업), 키워드 검색, 북마크(localStorage), 읽음 표시, 현재 탭 일괄 복사 지원
🌍 해외·빅테크:
상단 주요 빅테크 뉴스 (6건) (MSFT, GOOGL, TSLA 우선 정렬) + 하단 해외 경제 주요 뉴스 (10건) 구성
세부내용 모달 규칙
기사 클릭 시 4~5줄 핵심 본문 요약을 번호(1., 2. 등) 없이 문단 줄바꿈(<p>)으로만 깔끔하게 렌더링
하단 세부내용 복사 및 원문 보기 ↗ 링크 제공
B. 백엔드 수집 스크립트 (scripts/fetch_briefing.py)
국내 경제 뉴스 (총 20건, 정책브리핑 제외)
10개 주요 경제·증권 언론사 RSS에서 각 2건씩 균등 수집 (부족 시 타 피드에서 자동 보충):
한국경제 경제 (https://www.hankyung.com/feed/economy)
조선비즈 (https://biz.chosun.com/arc/outboundfeeds/rss/?outputType=xml)
SBS 경제 (https://news.sbs.co.kr/news/SectionRssFeed.do?sectionId=02&plink=RSSREADER)
연합뉴스 경제 (https://www.yna.co.kr/rss/economy.xml)
이데일리 (https://rss.edaily.co.kr/economy_news.xml)
매일경제 경제 (https://www.mk.co.kr/rss/30100041/)
연합뉴스 마켓+ (https://www.yna.co.kr/rss/market.xml)
한국경제 증권 (https://www.hankyung.com/feed/stock)
매일경제 증권 (https://www.mk.co.kr/rss/50200011/)
조세일보 (https://www.joseilbo.com/Contents/rss/rss_total.php)
해외 경제 뉴스 (10건) & 빅테크 뉴스 (6건)
해외 경제: BBC Business, The Guardian Business, Yahoo Finance, CNBC Finance
빅테크 뉴스: Yahoo Finance 종목별 헤드라인 (MSFT, GOOGL, TSLA 각 2건 우선 수집, 부족 시 NVDA, AAPL, AMZN, META, AVGO, AMD 보충)
4~5줄 문단 보강 및 한국어 일괄 번역:
RSS 요약 + 원문 페이지 본문 문단 추출(BeautifulSoup) 후 4~5줄 구성
Google Translate(gtx → clients5 → deep-translator → MyMemory) 4중 백업 및 배치 구분자(@@) 번역 + threading.Lock으로 속도 제한 차단 방지
5. 추후 수정·확장 시 활용 팁
언론사 RSS 추가/변경: scripts/fetch_briefing.py 내 fetch_domestic_news()의 feeds 리스트 수정
빅테크 추적 종목 변경: scripts/fetch_briefing.py 내 fetch_big_tech() 및 fetch_priority_bigtech_news()의 티커 목록 수정
실행 시간대 변경: .github/workflows/briefing.yml의 cron 값(UTC 기준, KST에서 9시간 차감) 수정
