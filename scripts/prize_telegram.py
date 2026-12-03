#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
prize_telegram.py — 경품 사이트 고가 이벤트 수집기
                     (① GitHub Pages 웹페이지용 events.json  ② 텔레그램 알림)

수집원: 이벤트하우스 (https://www.eventhouse.kr)
  - 목록:  /site/index.php?view=4  ('오늘마감') — 주최사·경품내역·응모기간·발표일이
           목록 HTML 안에 모두 들어 있어 상세 페이지를 열지 않아도 된다.
  - 링크:  /sites/?view=4 (신형 프론트) — 카드마다 '응모하기'(fgo.php … go=2) 링크와
           '폼주소'(… go=4) 버튼이 있다. 응모하기 링크에 붙는 bkey 는 비회원도 쓸 수
           있는 토큰이라, 그 링크의 302 목적지(인스타 게시물·블로그·폼)를 그대로
           '바로 응모' 링크로 쓴다.
           ※ 폼주소(go=4)·상세(go=2)는 이벤트하우스 회원/비회원 인증 뒤에 열린다.
             (3개 그림 캡차 1회, 1시간 유지) 그래서 그 링크는 '인증 후 열림'으로 표시한다.

보내는 기준 (사용자 지정)
  · 마감일이 오늘(KST)인 이벤트만
  · 그중 경품에 '네이버페이' 또는 '올리브영' 이 있으면 금액과 무관하게 전부
  · 또는 경품 금액이 5만 원 이상 (예: '신세계상품권 5만원권', '18만 원 상당')
  · 또는 5만 원 이상대 품목·브랜드 (갤럭시·아이패드·에어팟·다이슨·백화점상품권·숙박권 등)
  · 커피·아메리카노·5천원권 같은 소액은 제외

공모전 수집 (2026-12 추가)
  · 위비티(wevity.com) — 분야 '네이밍/슬로건' 과 제목에 행시·슬로건·네이밍·명칭 등이 든
    공모전을 '마감임박' 목록 + '행시' 검색으로 모아, 마감 D-0 ~ D-7 건만 담는다.
  · 항목은 events.json 의 contests 배열로 나가고(경품 목록과 분리), 마감 빠른 순으로 정렬한다.

출력
  · events.json   — 웹페이지(events.html)가 읽는 오늘 마감 목록 + 공모전 + 항목별 링크
  · 텔레그램      — TELEGRAM_SEND=1 (또는 --send) 일 때만 보낸다. 기본은 꺼짐(OFF).

중복 방지: 텔레그램으로 보낸 이벤트 번호를 seen.json 에 기록한다.
           (웹페이지용 events.json 은 '오늘 마감' 목록 자체라 중복 개념이 없다.)

사용
  python3 prize_telegram.py                      # events.json 생성 (텔레그램 OFF)
  python3 prize_telegram.py --dry-run            # 전송 없이 콘솔 출력
  python3 prize_telegram.py --dry-run --source a.html   # 저장한 목록 HTML 로 파싱 검증
  python3 prize_telegram.py --send               # events.json + 텔레그램 발송
  python3 prize_telegram.py --enrich             # 네이버 검색으로 폼 링크 보강(선택)

환경변수
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
  TELEGRAM_SEND                 '1' 이면 텔레그램 발송 (기본 '0' = 끔)
  PRIZE_PAGES                   읽을 목록 페이지 수 (기본 2, 1페이지=40건)
  PRIZE_MIN_VALUE               고가 기준 금액 (기본 50000)
  PRIZE_MAX_ITEMS               한 번에 담을 최대 건수 (기본 60)
  PRIZE_SEEN                    상태 파일 (기본 seen.json)
  PRIZE_EVENTS_JSON             웹페이지 데이터 파일 (기본 events.json)
  PRIZE_FORCE                   '1' 이면 이미 보낸 것도 다시 보냄
  PRIZE_CONTEST_DAYS            공모전 수집 마감 범위 (기본 7 = D-0~D-7)

종료 코드: 0 정상(새 이벤트 없음 포함) · 1 수집/전송 오류
"""

from __future__ import annotations

import argparse
import gzip
import html as html_lib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
BASE = "https://www.eventhouse.kr"
LIST_PATH = "/site/index.php"
LIST_VIEW = "4"      # 4 = 오늘마감
SITES_LIST = "/sites/"          # 신형 프론트 (응모하기 bkey 링크가 실려 있다)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

PAGES = max(1, int(os.environ.get("PRIZE_PAGES", "2") or 2))
MIN_VALUE = int(os.environ.get("PRIZE_MIN_VALUE", "50000") or 50000)
MAX_ITEMS = max(1, int(os.environ.get("PRIZE_MAX_ITEMS", "60") or 60))
SEEN_PATH = os.environ.get("PRIZE_SEEN", "seen.json")
EVENTS_JSON = os.environ.get("PRIZE_EVENTS_JSON", "events.json")
FORCE = (os.environ.get("PRIZE_FORCE") or "") == "1"
TG_DEFAULT_SEND = (os.environ.get("TELEGRAM_SEND") or "0") == "1"


# --------------------------------------------------------------------- HTTP
def http_get(url, tries=3, timeout=25, referer=None):
    last = None
    for i in range(tries):
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
            "Accept-Encoding": "gzip",
            "Cache-Control": "no-cache",
            "Referer": referer or (BASE + "/site/"),
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                raw = res.read()
                if (res.headers.get("Content-Encoding") or "").lower().find("gzip") >= 0 and raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                return decode(raw)
        except Exception as e:  # noqa: BLE001
            last = e
            if i + 1 < tries:
                time.sleep(1.5 * (i + 1))
    raise RuntimeError(str(last))


def decode(raw):
    """이벤트하우스는 UTF-8 이지만 헤더가 euc_kr 로 와서 직접 판별한다."""
    for enc in ("utf-8", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def resolve_url(url, max_hops=8, timeout=20):
    """리다이렉트를 따라가 최종 URL 을 돌려준다.

    반환: (최종 URL, 상태) — 상태 'ok' / 'login' (이벤트하우스 인증 필요) / 'http400' / 'error'
    """
    opener = urllib.request.build_opener(_NoRedirect())
    cur = url
    for _ in range(max_hops):
        try:
            req = urllib.request.Request(cur, headers={
                "User-Agent": UA,
                "Referer": BASE + "/sites/",
                "Accept-Language": "ko-KR,ko;q=0.9",
            })
            with opener.open(req, timeout=timeout) as res:
                return cur, "ok"
        except urllib.error.HTTPError as e:  # noqa: PERF203
            if e.code in (301, 302, 303, 307, 308):
                loc = e.headers.get("Location") or ""
                if not loc:
                    return cur, "error"
                cur = urllib.parse.urljoin(cur, loc)
                if "/login/" in cur:
                    return cur, "login"
                continue
            return cur, "http%s" % e.code
        except Exception:  # noqa: BLE001
            return cur, "error"
    return cur, "loop"


# -------------------------------------------------------------------- 파싱
def strip_tags(s):
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s or "")
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html_lib.unescape(s)).strip()


def first(pat, s, flags=re.S):
    m = re.search(pat, s, flags)
    return m.group(1).strip() if m else ""


def parse_list(page_html):
    """목록 HTML → 이벤트 dict 리스트.

    실제 마크업(2026-12 확인):
      <div class='list_row' data-eh-fgo-token='321178-df87146b' data-eh-fgo-no='321178' …>
        <div class='list_no'>78</div>
        <div class='list_cates'>퀴즈/퍼즐 </div>
        <div class='list_subject'> … [<strong>주최사</strong>] 제목 <sup>1000</sup></div>
        <div class='list_entry'><a href='./fgo.php?fnum=321178-df87146b&go=2'>
        <div class='list_day'>12/14</div>
        <div class='list_gift'>상품권</div>
      </div>
      <div class='list_detail' id='d3'>
        … ㆍ경품내역 <div class='td_r td_g'>네이버페이 포인트 5000원권-1000명</div>
        … ㆍ응모기간 <div class='td_rd'> 2026-11-23 ~ 2026-12-14 24 :00</div>
        … ㆍ발표일정 <div class='td_rd'>2026-12-17</div>
      </div>
    """
    out = []
    for chunk in page_html.split("class='list_row'")[1:]:
        tok = first(r"data-eh-fgo-token='([^']+)'", chunk)
        no = first(r"data-eh-fgo-no='(\d+)'", chunk)
        if not tok or not no:
            continue

        subj_raw = first(r"class='list_subject'[^>]*>(.*?)</div>", chunk)
        # 제목 뒤에 붙는 당첨자수 <sup> 와 'N' 표식을 먼저 들어낸다
        subj_raw = re.sub(r"(?is)<sup[^>]*>.*?</sup>", " ", subj_raw)
        subject = strip_tags(subj_raw)
        subject = re.sub(r"\s*N\s+[\d,]+\s*$", "", subject).strip()

        host = strip_tags(first(r"td_name_r'>\s*<a[^>]*>(.*?)</a>", chunk))

        prize = strip_tags(first(
            r"경품내역</div>\s*<div class='td_r[^']*'[^>]*>(.*?)</div>", chunk))
        period = strip_tags(first(r"응모기간</div>\s*<div class='[^']*'[^>]*>(.*?)</div>", chunk))
        announce = strip_tags(first(r"발표일정</div>\s*<div class='[^']*'[^>]*>(.*?)</div>", chunk))
        howto = strip_tags(first(r"응모방법</div>\s*<div class='[^']*'[^>]*>(.*?)</div>", chunk))
        # 폼주소 아이콘(formurls.png) 이 붙은 이벤트는 폼 제출 이벤트
        has_form = ("go=4" in chunk) or ("formurls.png" in chunk)

        out.append({
            "id": no,
            "token": tok,
            "title": subject,
            "host": host,
            "category": strip_tags(first(r"class='list_cates'>(.*?)</div>", chunk)),
            "giftCate": strip_tags(first(r"class='list_gift'>(.*?)</div>", chunk)),
            "prize": prize,
            "period": period,
            "announce": announce,
            "howto": howto,
            "hasForm": has_form,
            "day": strip_tags(first(r"class='list_day(?:_t)?'>(.*?)</div>", chunk)),
            "url": "%s/site/fgo.php?fnum=%s&go=2" % (BASE, urllib.parse.quote(tok)),
        })
    return out


# ------------------------------------------------------------- 금액/키워드
RE_MAN = re.compile(r"(\d+(?:\.\d+)?)\s*만\s*(?:(\d+(?:\.\d+)?)\s*천\s*)?(원|원권|P|포인트|캐시)?")
RE_CHEON = re.compile(r"(\d+(?:\.\d+)?)\s*천\s*(원|원권|P|포인트|캐시)")
RE_WON = re.compile(r"(\d[\d,]{2,})\s*(원|원권|P|포인트|캐시)")


def money_values(text):
    vals = []
    s = (text or "").replace("\u00a0", " ")
    for m in RE_MAN.finditer(s):
        man = float(m.group(1))
        cheon = float(m.group(2)) if m.group(2) else 0.0
        vals.append(int(man * 10000 + cheon * 1000))
    for m in RE_CHEON.finditer(s):
        vals.append(int(float(m.group(1)) * 1000))
    for m in RE_WON.finditer(s):
        try:
            vals.append(int(m.group(1).replace(",", "")))
        except ValueError:
            pass
    return [v for v in vals if 0 < v <= 100_000_000]


PREMIUM = ("갤럭시", "아이패드", "아이폰", "맥북", "그램", "노트북", "에어팟", "버즈",
           "애플워치", "갤럭시워치", "다이슨", "로봇청소기", "닌텐도", "플레이스테이션", "ps5",
           "스위치", "드론", "캐논", "니콘", "소니", "보스", "젠하이저", "빔프로젝터",
           "냉장고", "세탁기", "건조기", "에어컨", "정수기", "안마의자", "전동킥보드",
           "항공권", "숙박권", "호텔", "리조트", "크루즈", "골드바", "명품", "샤넬",
           "루이비통", "구찌", "백화점상품권", "신세계상품권", "롯데상품권", "현대상품권")

# 사용자가 지정한 '금액 무관' 키워드
ALWAYS = ("네이버페이", "올리브영")


def judge(item):
    """(포함 여부, 금액, 사유, 태그) 를 돌려준다."""
    prize = item["prize"] or ""
    title = item["title"] or ""
    text = prize + " " + title
    low = text.lower()

    for kw in ALWAYS:
        if kw in text:
            vals = money_values(prize) or money_values(title)
            return True, (max(vals) if vals else None), kw, [kw]

    vals = money_values(prize) or money_values(title)
    value = max(vals) if vals else None

    hits = [k for k in PREMIUM if k.lower() in low]
    if value and value >= MIN_VALUE:
        return True, value, "5만 원 이상", hits[:4]
    if hits and (value is None or value >= MIN_VALUE * 0.6):
        # 금액 표기가 없거나, 금액은 크지 않아도 프리미엄 품목이 걸린 경우
        return True, value, "프리미엄 경품", hits[:4]
    return False, value, "", hits[:4]


# ------------------------------------------------------------------ 링크
def build_link_index(pages):
    """신형 /sites/ 페이지들에서 이벤트 번호별 링크를 모은다.

    · apply  : '응모하기' — bkey 가 붙은 링크는 비회원도 302 목적지까지 갈 수 있다.
    · form   : '폼주소'   — fgo.php?fnum=…&go=4 (인증 후 열림)
    반환: {이벤트번호: {'apply': url|None, 'form': url, 'token': …}}
    """
    idx = {}
    pat = re.compile(r"""href=['"]([^'"]*fgo\.php\?fnum=(\d+)-[^'"]*)['"]""")
    for page_url, html in pages:
        for m in pat.finditer(html):
            href, no = m.group(1).replace("&amp;", "&"), m.group(2)
            full = urllib.parse.urljoin(page_url, href)
            if "go=2" not in full and "go=4" not in full:
                continue
            rec = idx.setdefault(no, {})
            if "go=4" in full:
                rec.setdefault("form", full)
            elif "bkey=" in full:
                # bkey 가 붙은 응모하기 링크를 가장 좋은 후보로 둔다
                if "apply" not in rec:
                    rec["apply"] = full
            else:
                rec.setdefault("apply_noauth", full)
    return idx


def sites_pages(n_pages):
    """링크 인덱스를 만들 페이지들 (오늘마감 목록 + 홈)."""
    urls = ["%s%s?view=%s&p=%d&page=%d" % (BASE, SITES_LIST, LIST_VIEW, p, p)
            for p in range(1, max(1, n_pages) + 1)]
    urls.append(BASE + SITES_LIST)
    out = []
    for u in urls:
        try:
            out.append((u, http_get(u, tries=2, referer=BASE + "/")))
        except Exception as e:  # noqa: BLE001
            print("WARN     링크 페이지 실패 %s (%s)" % (u, e))
        time.sleep(0.4)
    return out


# ------------------------------------------------- 폼/안내 링크 보강(네이버 검색)
FORM_HOSTS = ("forms.gle", "docs.google.com/forms", "form.naver.com", "naver.me",
              "forms.office.com", "moaform.com", "tally.so", "typeform.com",
              "surveymonkey.com", "mfrm.kr", "mform.co.kr")
SKIP_HOSTS = ("eventhouse.kr", "naver.com", "naver.net", "pstatic.net", "naver.me/search",
              "nid.naver.com", "search.naver.com", "cr.naver.com", "google.com",
              "gstatic.com", "youtube.com", "instagram.com", "facebook.com")
STOPWORDS = {"이벤트", "받자", "하고", "에서", "으로", "네이버페이", "상품권", "포인트",
             "응모", "참여", "노리자", "여러분", "우리", "지금", "그리고", "합니다",
             "진행", "안내", "공지", "당첨", "추첨", "선물", "경품", "쿠폰", "기프티콘"}


def title_tokens(item):
    raw = (item.get("title") or "") + " " + (item.get("host") or "")
    raw = re.sub(r"[\[\]()<>「」『』!~,·…\"'🎁🎉]+", " ", raw)
    toks = [t for t in re.split(r"\s+", raw) if len(t) >= 2]
    return [t for t in toks if t not in STOPWORDS][:8]


def naver_candidates(item, limit=8):
    q = " ".join(title_tokens(item)[:5])
    url = "https://search.naver.com/search.naver?query=" + urllib.parse.quote(q)
    try:
        page = http_get(url, tries=2, timeout=20, referer="https://www.naver.com/")
    except Exception:  # noqa: BLE001
        return [], q
    urls = [u.replace("&amp;", "&").rstrip("\\")
            for u in re.findall(r"https?://[^\"'<>\s\\]+", page)]
    out = []
    for u in urls:
        host = urllib.parse.urlparse(u).netloc.lower()
        if any(h in host for h in SKIP_HOSTS):
            continue
        if re.search(r"\.(css|js|png|jpe?g|gif|svg|ico)(\?|$)", u):
            continue
        if u not in out:
            out.append(u)

    def rank(u):
        host = urllib.parse.urlparse(u).netloc.lower()
        if any(h in host for h in FORM_HOSTS):
            return 0
        if "blog.naver.com" in host:
            return 2
        return 1

    out.sort(key=rank)
    return out[:limit], q


def page_meta(url, timeout=15):
    """페이지의 제목/본문 앞부분을 읽어 (최종 URL, 텍스트) 로 돌려준다."""
    opener = urllib.request.build_opener()
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept-Language": "ko-KR,ko;q=0.9",
        "Accept-Encoding": "gzip",
    })
    with opener.open(req, timeout=timeout) as res:
        raw = res.read(400_000)
        if (res.headers.get("Content-Encoding") or "").lower().find("gzip") >= 0 and raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        final = res.geturl()
    text = decode(raw)
    head = " ".join(re.findall(r"<title[^>]*>(.*?)</title>", text, re.S)[:1])
    head += " " + " ".join(re.findall(r'og:title"\s+content="([^"]*)"', text)[:1])
    body = strip_tags(text)[:4000]
    return final, strip_tags(head) + " " + body


def verify_candidate(url, item):
    """후보 페이지가 이 이벤트의 것인지 확인한다 (주최사 이름 또는 제목 낱말 2개 이상)."""
    if "blog.naver.com" in urllib.parse.urlparse(url).netloc and "PostView" not in url:
        # 블로그는 본문이 iframe 이라 그대로는 검증이 어렵다 — 건너뛴다
        return None
    try:
        final, text = page_meta(url)
    except Exception:  # noqa: BLE001
        return None
    norm = re.sub(r"\s+", "", text).lower()
    host = re.sub(r"\s+", "", item.get("host") or "").lower()
    toks = [t.lower() for t in title_tokens(item)]
    hit_tokens = [t for t in toks if re.sub(r"\s+", "", t) in norm]
    if host and host in norm:
        return final
    if len(hit_tokens) >= 2:
        return final
    return None


def enrich_links(item, tries=4):
    """이벤트 하나의 '설문/폼' 링크를 찾아 (url, 종류) 로 돌려준다.

    네이버 검색 결과에서 후보를 고르되, ① 폼 호스팅(form.naver.com·forms.gle 등)만
    ② 페이지 내용이 이 이벤트와 일치할 때만 인정한다. (기본은 꺼져 있고 --enrich 로 켠다)
    """
    cands, _q = naver_candidates(item, limit=12)
    for u in cands[:tries]:
        host = urllib.parse.urlparse(u).netloc.lower()
        if not any(h in host for h in FORM_HOSTS):
            continue
        found = verify_candidate(u, item)
        if found:
            return found, "form"
        time.sleep(0.3)
    return None, None


def eh_form_via_cookie(form_url):
    """EVENTHOUSE_COOKIE(로그인 세션)가 있으면 폼주소 페이지에서 실제 폼 URL 을 꺼낸다.

    이벤트하우스는 폼주소를 회원/비회원 인증 뒤에만 열어 준다. 사용자가 자기 계정의
    세션 쿠키를 Secret 으로 넣어 준 경우에만 이 경로가 동작한다.
    """
    cookie = (os.environ.get("EVENTHOUSE_COOKIE") or "").strip()
    if not cookie or not form_url:
        return None
    try:
        req = urllib.request.Request(form_url, headers={
            "User-Agent": UA,
            "Referer": BASE + "/sites/",
            "Cookie": cookie,
            "Accept-Language": "ko-KR,ko;q=0.9",
        })
        with urllib.request.urlopen(req, timeout=20) as res:
            raw = res.read()
            final = res.geturl()
            if (res.headers.get("Content-Encoding") or "").lower().find("gzip") >= 0 and raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
    except Exception:  # noqa: BLE001
        return None
    if "/login/" in final:
        return None
    text = decode(raw)
    urls = re.findall(r"https?://[^\"'<>\s\\]+", text)
    for u in urls:
        host = urllib.parse.urlparse(u).netloc.lower()
        if any(h in host for h in FORM_HOSTS):
            return u.replace("&amp;", "&")
    if final and "eventhouse.kr" not in urllib.parse.urlparse(final).netloc:
        return final
    return None


def host_label(url):
    host = urllib.parse.urlparse(url or "").netloc.lower()
    if not host:
        return ""
    h = host[4:] if host.startswith("www.") else host
    m = {
        "instagram.com": "인스타그램", "blog.naver.com": "네이버 블로그",
        "m.blog.naver.com": "네이버 블로그", "youtube.com": "유튜브",
        "forms.gle": "구글폼", "docs.google.com": "구글폼", "form.naver.com": "네이버폼",
        "naver.me": "네이버 링크", "facebook.com": "페이스북", "x.com": "X",
        "twitter.com": "X", "band.us": "밴드", "kakao.com": "카카오",
    }
    for k, v in m.items():
        if h == k or h.endswith("." + k):
            return v
    return h


# ------------------------------------------------------------------ 메시지
def fmt_won(v):
    if not v:
        return ""
    if v >= 10000:
        return ("%g" % (v / 10000.0)) + "만 원"
    return "{:,}원".format(v)


def end_date(item, now):
    """응모기간 문자열에서 마감일(YYYY-MM-DD)을 뽑는다."""
    m = re.search(r"~\s*(\d{4})-(\d{2})-(\d{2})", item.get("period") or "")
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=KST)
        except ValueError:
            pass
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", item.get("period") or "")
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=KST)
        except ValueError:
            pass
    md = re.match(r"(\d{1,2})/(\d{1,2})", item.get("day") or "")
    if md:
        month, day = int(md.group(1)), int(md.group(2))
        year = now.year
        dt = datetime(year, month, day, tzinfo=KST)
        if dt < now - timedelta(days=180):
            dt = dt.replace(year=year + 1)
        return dt
    return None


def dday_label(dt, now):
    if not dt:
        return ""
    days = (dt.date() - now.date()).days
    if days < 0:
        return "마감"
    if days == 0:
        return "D-DAY"
    return "D-%d" % days


def esc(s):
    return html_lib.escape(str(s or ""), quote=False)


def build_messages(items, now):
    items = sorted(items, key=lambda x: (x["deadline"] or "9999"))
    head = "🎁 <b>오늘 마감 고가 경품 " + str(len(items)) + "건</b>  (" + now.strftime("%m-%d %H:%M") + ")\n"
    head += now.strftime("%m/%d") + " 24:00 마감 · 네이버페이·올리브영은 금액 무관, 그 외 5만 원 이상\n"

    blocks, ids = [], []
    for i, it in enumerate(items, 1):
        lines = ["\n<b>%d.</b> %s" % (i, esc(it["title"]))]
        meta = []
        if it["prize"]:
            meta.append("🎯 " + esc(it["prize"][:80]))
        money = fmt_won(it["value"])
        if money:
            meta.append("<b>" + money + "</b>")
        end = it.get("end")
        if not end and it.get("deadline"):
            try:
                end = datetime.strptime(it["deadline"], "%Y-%m-%d").replace(tzinfo=KST)
            except ValueError:
                end = None
        dd = dday_label(end, now)
        if dd:
            meta.append("⏰ " + dd + ("" if not end else " (" + end.strftime("%m/%d") + " 마감)"))
        if it["host"]:
            meta.append(esc(it["host"][:20]))
        lines.append("\n" + " · ".join(meta))
        links = it.get("links") or {}
        if links.get("form"):
            lines.append("\n📝 " + links["form"])
        if links.get("apply"):
            lines.append("\n🔗 " + links["apply"])
        blocks.append(("".join(lines), it["id"]))

    msgs, cur, cur_ids = [], head, []
    for text, iid in blocks:
        if len(cur) + len(text) > 3800:
            msgs.append({"text": cur, "ids": cur_ids})
            cur, cur_ids = head, []
        cur += text + "\n"
        cur_ids.append(iid)
    if cur_ids:
        msgs.append({"text": cur, "ids": cur_ids})
    return msgs


# ------------------------------------------------------------------ 텔레그램
def tg_send(token, chat_id, text, dry_run=False):
    if dry_run:
        print("-" * 72)
        print(re.sub(r"</?b>", "", text))
        print("-" * 72)
        return
    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode()
    req = urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % token,
                                 data=data, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=25) as res:
            j = json.loads(res.read().decode("utf-8", "replace"))
        if not j.get("ok"):
            raise RuntimeError("telegram: %s" % (j.get("description") or j))
    except urllib.error.HTTPError as e:
        raise RuntimeError("telegram HTTP %s · %s" % (e.code, e.read().decode("utf-8", "replace")[:200]))


# ------------------------------------------------------------- 공모전(위비티)
# 이행시·N행시·슬로건·네이밍 공모전을 마감 D-0 ~ D-7 범위로 모은다.
# 위비티 목록 HTML 은 정적이라 GitHub Actions 에서도 그대로 읽힌다.
WEVITY = "https://www.wevity.com"
CONTEST_DAYS = max(0, int(os.environ.get("PRIZE_CONTEST_DAYS", "7") or 7))
CONTEST_MAX_PAGES = 5          # '마감임박' 목록 페이지 수 (한 페이지 15건)
CONTEST_KEYWORDS = ("행시", "슬로건", "네이밍", "명칭", "작명", "카피",
                    "표어", "캐치프레이즈", "브랜드명", "새 이름", "이름 공모", "명명")
RE_HANGSI = re.compile(r"(?:N|n|이|삼|사|오|육|칠|팔|구|십)?행시")


def wevity_list_url(page=1):
    """전체 분야 '마감임박' 목록 — 마감이 가까운 순으로 채워진다."""
    return "%s/?c=find&s=1&gub=1&gbn=list&mode=soon&gp=%d" % (WEVITY, page)


def parse_wevity_list(page_html):
    """위비티 목록 HTML → 공모전 후보 dict 리스트.

    <li ><!--class="bg" -->
      <div class="tit"><a href="?c=find&s=1&gub=1&cidx=25&gbn=view&gp=1&ix=112648">제목</a>
        <div class="sub-tit">분야 : 네이밍/슬로건</div></div>
      <div class="organ">주최사</div>
      <div class="day">D-9 <span class="dday ing">접수중</span></div>
    </li>
    """
    out = []
    for chunk in re.findall(r"<li[^>]*>(.*?)</li>", page_html or "", re.S):
        if 'class="organ"' not in chunk:
            continue
        href = first(r'<a href="([^"]+)"', chunk)
        ix = first(r"[?&](?:amp;)?ix=(\d+)", href)
        if not ix:
            continue
        title = strip_tags(first(r'<a href="[^"]+"[^>]*>(.*?)</a>', chunk))
        if not title or title.startswith("[삭제]"):
            continue
        genre = re.sub(r"^\s*분야\s*:\s*", "", strip_tags(first(r'<div class="sub-tit">(.*?)</div>', chunk)))
        organ = strip_tags(first(r'<div class="organ">(.*?)</div>', chunk))
        day = strip_tags(first(r'<div class="day">(.*?)</div>', chunk))
        state = strip_tags(first(r'<span class="dday[^"]*"[^>]*>(.*?)</span>', chunk))
        # D-9 / D-DAY / D+3 …
        m = re.search(r"D\s*-\s*(\d+)", day)
        if m:
            dday = int(m.group(1))
        elif re.search(r"D\s*-\s*DAY", day, re.I):
            dday = 0
        else:
            dday = None
        if state and ("마감" in state or "종료" in state) and "임박" not in state:
            if dday is None or dday < 0:
                continue
        out.append({
            "ix": ix,
            "url": "%s/?c=find&s=1&gub=1&gbn=view&ix=%s" % (WEVITY, ix),
            "title": re.sub(r"\s+", " ", title).strip(),
            "genre": genre,
            "organ": organ,
            "dday": dday,
            "state": state,
        })
    return out


def contest_type_of(title, genre=""):
    """제목/분야로 공모전 종류를 나눈다 (표시용)."""
    t = title or ""
    if RE_HANGSI.search(t):
        return "N행시"
    if "슬로건" in t or "표어" in t:
        return "슬로건"
    if any(k in t for k in ("네이밍", "명칭", "작명", "브랜드명", "새 이름", "이름 공모")) or "브랜드" in t:
        return "네이밍"
    if "카피" in t or "캐치프레이즈" in t:
        return "카피"
    if "슬로건" in (genre or ""):
        return "슬로건"
    if "네이밍" in (genre or ""):
        return "네이밍"
    return "공모전"


def is_contest_relevant(c):
    """이행시·N행시·슬로건·네이밍 공모전만 남긴다."""
    genre = c.get("genre") or ""
    t = c.get("title") or ""
    if "네이밍" in genre or "슬로건" in genre:
        return True
    if any(k in t for k in CONTEST_KEYWORDS) or RE_HANGSI.search(t):
        return True
    # '브랜드 (명칭) 공모' 정도는 인정하되, 영상·디자인·사진 공모나 서포터즈·모집은 건진다
    if "브랜드" in t and "공모" in t:
        if any(x in genre for x in ("영상", "디자인", "사진", "예체능")):
            return False
        if any(x in t for x in ("서포터즈", "모집", "기자단", "평가단")):
            return False
        return True
    return False


def wevity_detail(url):
    """상세 페이지에서 접수기간·상금·홈페이지를 꺼낸다."""
    h = http_get(url, tries=2, timeout=25, referer=WEVITY + "/")
    period = ""
    m = re.search(r'<span class="tit">접수기간</span>\s*(\d{4}-\d{2}-\d{2})\s*~\s*(\d{4}-\d{2}-\d{2})', h)
    if m:
        period = "%s ~ %s" % (m.group(1), m.group(2))
    total = strip_tags(first(r'<span class="tit">총 상금</span>(.*?)</li>', h))
    top = strip_tags(first(r'<span class="tit">1등 상금</span>(.*?)</li>', h))
    home = first(r'<span class="tit">홈페이지</span>\s*<a href="([^"]+)"', h).replace("&amp;", "&")
    genre = strip_tags(first(r'<span class="tit">분야</span>(.*?)</li>', h))
    host = strip_tags(first(r'<span class="tit">주최/주관</span>(.*?)</li>', h))
    desc = html_lib.unescape(first(r'<meta property="og:description" content="([^"]*)"', h))
    dm = re.search(r"시상[^■]{0,120}", desc)
    prize_desc = re.sub(r"\s+", " ", dm.group(0)).strip() if dm else ""
    prize_desc = re.sub(r"^시상\s*(규모|내역)?\s*[-–:·]?\s*", "", prize_desc)
    prize_desc = re.sub(r"\s*-\s*", " · ", prize_desc).strip(" ·")
    return {"period": period, "prize": total, "prize1": top, "prizeDesc": prize_desc,
            "home": home if home.startswith("http") else "",
            "genre": genre or "", "host": host}


def collect_contests(now, days=None, max_pages=CONTEST_MAX_PAGES, detail_limit=18):
    """공모전 후보 수집 → D-0~D-7 필터 → 마감 빠른 순 정렬 → 상세(상금) 채우기."""
    days = CONTEST_DAYS if days is None else days
    cands, seen = [], set()

    def add(rows, where):
        n = 0
        for c in rows:
            if c["ix"] in seen:
                continue
            seen.add(c["ix"])
            c["_where"] = where
            cands.append(c)
            n += 1
        return n

    for p in range(1, max_pages + 1):
        try:
            page = http_get(wevity_list_url(p), tries=2, timeout=25, referer=WEVITY + "/")
        except Exception as e:  # noqa: BLE001
            print("WARN     공모전 목록 실패 (p%d): %s" % (p, e))
            break
        got = add(parse_wevity_list(page), "soon")
        print("OK       공모전 마감임박 p%d → %d건" % (p, got))
        if not got and p > 1:
            break
        time.sleep(0.6)

    # '행시' 검색 — 마감임박 목록 밖에 있는 N행시·이행시를 보완
    try:
        page = http_get(WEVITY + "/?c=find&s=1&sp=contents&sw=" + urllib.parse.quote("행시"),
                        tries=2, timeout=25, referer=WEVITY + "/")
        print("OK       공모전 행시 검색 → %d건" % add(parse_wevity_list(page), "search"))
    except Exception as e:  # noqa: BLE001
        print("WARN     공모전 행시 검색 실패: %s" % e)

    picked = [c for c in cands
              if c.get("dday") is not None and 0 <= c["dday"] <= days + 1 and is_contest_relevant(c)]
    picked.sort(key=lambda c: (c["dday"], c.get("title") or ""))
    print("공모전   후보 %d · D-0~D-%d 해당 %d" % (len(cands), days, len(picked)))

    out = []
    for i, c in enumerate(picked):
        if i < detail_limit:
            try:
                c.update(wevity_detail(c["url"]))
            except Exception as e:  # noqa: BLE001
                print("WARN     공모전 상세 실패 %s (%s)" % (c["ix"], e))
            time.sleep(0.6)
        it = contest_item(c, now)
        if it["dday"] is None or not (0 <= it["dday"] <= days):
            continue
        out.append(it)
    out.sort(key=lambda x: (x["dday"], x["title"]))
    return out


def contest_item(c, now):
    """공모전 후보 → events.json 항목."""
    # 마감일: 상세의 접수기간 끝 날짜를 우선 쓰고, 없으면 목록 D-day 로 계산한다
    # (위비티 D-day 는 마감일까지의 날을 하루 더 세서 표시하므로 1을 뺐다: D-4 = 실제 D-3)
    deadline = None
    m = re.search(r"~\s*(\d{4})-(\d{2})-(\d{2})", c.get("period") or "")
    if m:
        try:
            deadline = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=KST).date()
        except ValueError:
            deadline = None
    if deadline is None and c.get("dday") is not None:
        deadline = (now + timedelta(days=int(c["dday"]) - 1)).date()
    dday = (deadline - now.date()).days if deadline else None

    prize = (c.get("prize") or "").strip()
    if prize in ("-", "—", "없음", "다양한 혜택"):
        prize = ""
    parts = []
    if prize:
        parts.append(prize if prize.startswith("총") else "총 상금 " + prize)
    if (c.get("prize1") or "").strip():
        parts.append("1등 " + c["prize1"].strip())
    if not parts and c.get("prizeDesc"):
        desc = c["prizeDesc"]
        if len(desc) > 90:
            cut = desc[:90]
            desc = (cut[:cut.rfind(" ")] if " " in cut else cut).rstrip(" ·,") + "…"
        parts.append(desc)
    prize_text = " · ".join(parts)
    vals = money_values(prize_text)
    value = max(vals) if vals else None
    ctype = contest_type_of(c.get("title") or "", c.get("genre") or "")
    links = {"detail": c.get("url") or ""}
    if c.get("home"):
        links["homepage"] = c["home"]
        links["homepageLabel"] = host_label(c["home"]) or "주최사 페이지"
    return {
        "id": "contest-%s" % c["ix"],
        "kind": "contest",
        "title": c.get("title") or "(제목 없음)",
        "host": c.get("host") or c.get("organ") or "",
        "category": "공모전",
        "contestType": ctype,
        "genre": c.get("genre") or "",
        "prize": prize_text,
        "value": value,
        "valueLabel": fmt_won(value),
        "period": c.get("period") or "",
        "deadline": deadline.isoformat() if deadline else "",
        "dday": dday,
        "ddayLabel": ("D-0 (오늘 마감)" if dday == 0 else "D-%d" % dday) if dday is not None else "",
        "source": "위비티 wevity.com",
        "links": links,
    }


# ------------------------------------------------------------------ 상태
def load_seen(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("sent"), dict):
            return d
    except Exception:  # noqa: BLE001
        pass
    return {"version": 1, "source": "eventhouse.kr", "sent": {}, "lastRunAtKst": None}


def save_seen(path, doc):
    doc["sent"] = dict(sorted(doc["sent"].items(), key=lambda kv: str(kv[1]))[-5000:])
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
        f.write("\n")


# -------------------------------------------------------------- 웹 데이터
WEEKDAYS = ("월", "화", "수", "목", "금", "토", "일")


def write_events_json(path, items, now, scanned, contests=None):
    contests = contests or []
    payload = {
        "version": 2,
        "source": "eventhouse.kr",
        "sources": ["eventhouse.kr", "wevity.com"],
        "generatedAt": now.isoformat(timespec="seconds"),
        "date": now.strftime("%Y-%m-%d"),
        "dateLabel": "%d월 %d일 (%s)" % (now.month, now.day, WEEKDAYS[now.weekday()]),
        "criteria": "오늘 마감 · 네이버페이·올리브영은 금액 무관, 그 외 5만 원 이상",
        "contestCriteria": "마감 D-0~D-7 · 이행시·N행시·슬로건·네이밍 공모전",
        "stats": {"scanned": scanned, "picked": len(items), "contests": len(contests)},
        "items": items,
        "contests": contests,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
        f.write("\n")
    return payload


def to_item(row, now):
    """수집 row → 웹/텔레그램 공통 항목."""
    links = {
        "detail": row["url"],
        "search": "https://search.naver.com/search.naver?query=" + urllib.parse.quote(
            " ".join(title_tokens(row)[:5]) or row["title"]),
    }
    idx = row.get("_links") or {}
    if row.get("_found"):
        links["form"] = row["_found"]
        links["formLabel"] = host_label(row["_found"]) or "설문/폼"
        links["formGated"] = False
    elif idx.get("form"):
        # 이벤트하우스 폼주소 — 회원/비회원 인증(캐차 1회) 뒤에 폼이 열린다
        links["form"] = idx["form"]
        links["formLabel"] = "이벤트하우스 폼주소"
        links["formGated"] = True
    if idx.get("apply"):
        apply_url, state = resolve_url(idx["apply"])
        if state == "ok" and "/login/" not in apply_url:
            links["apply"] = apply_url
            links["applyLabel"] = host_label(apply_url) or "응모 페이지"
        else:
            links["apply"] = idx["apply"]
            links["applyLabel"] = "이벤트하우스 응모"
    if row.get("_found"):
        links["foundSource"] = row.get("_foundKind") or "enrich"

    end = row.get("end")
    announce = (row.get("announce") or "").strip()
    return {
        "id": row["id"],
        "title": row["title"],
        "host": row["host"],
        "category": row["category"],
        "giftCate": row.get("giftCate") or "",
        "prize": row["prize"],
        "value": row.get("value"),
        "valueLabel": fmt_won(row.get("value")),
        "reason": row.get("reason") or "",
        "tags": row.get("tags") or [],
        "period": row.get("period") or "",
        "deadline": end.strftime("%Y-%m-%d") if end else "",
        "announce": announce,
        "howto": row.get("howto") or "",
        "hasForm": bool(row.get("hasForm")),
        "alreadySent": bool(row.get("alreadySent")),
        "links": links,
    }


def git_commit_events(path, now):
    """GitHub Actions 안에서는 events.json 을 스스로 커밋·푸시한다.

    워크플로는 seen.json 만 커밋하도록 만들어져 있어도, 데이터 파일이 매일
    저장소에 남도록 스크립트가 직접 올린다. (로컬 실행에는 영향 없음)
    """
    if (os.environ.get("GITHUB_ACTIONS") or "") != "true":
        return
    if (os.environ.get("PRIZE_NO_COMMIT") or "") == "1":
        return
    import subprocess

    def run(*a):
        return subprocess.run(a, capture_output=True, text=True)

    branch = os.environ.get("GITHUB_REF_NAME") or "main"
    if run("git", "add", path).returncode != 0:
        print("WARN     git add %s 실패" % path)
        return
    if not (run("git", "status", "--porcelain", "--", path).stdout or "").strip():
        print("GIT      %s 변경 없음" % path)
        return
    c = run("git", "-c", "user.name=github-actions[bot]",
            "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "commit", "-m", "chore(prize): 오늘 마감 경품 갱신 %s" % now.strftime("%Y-%m-%d %H:%M KST"))
    if c.returncode != 0:
        print("WARN     events.json 커밋 실패: %s" % (c.stderr or c.stdout)[:200])
        return
    for i in range(3):
        p = run("git", "push", "origin", "HEAD:%s" % branch)
        if p.returncode == 0:
            print("GIT      %s 푸시 완료" % path)
            return
        print("WARN     push 재시도 %d: %s" % (i + 1, (p.stderr or "")[:160]))
        run("git", "pull", "--rebase", "--autostash", "origin", branch)
        time.sleep(3)
    print("WARN     %s 푸시 실패" % path)


# ------------------------------------------------------------------ 본체
def main():
    global MIN_VALUE
    ap = argparse.ArgumentParser(description="오늘 마감 고가 경품 → events.json / 텔레그램")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--source", help="로컬 HTML 파일로 파싱만 검증")
    ap.add_argument("--pages", type=int, default=PAGES)
    ap.add_argument("--min-value", type=int, default=MIN_VALUE)
    ap.add_argument("--seen", default=SEEN_PATH)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--max-items", type=int, default=MAX_ITEMS)
    ap.add_argument("--any-day", action="store_true", help="마감일과 무관하게 (테스트용)")
    ap.add_argument("--send", action="store_true", help="텔레그램 발송 (기본 꺼짐)")
    ap.add_argument("--json", dest="json_path", default=EVENTS_JSON, help="웹 데이터 출력 경로")
    ap.add_argument("--no-json", action="store_true", help="웹 데이터 파일을 쓰지 않는다")
    ap.add_argument("--enrich", action="store_true",
                    help="네이버 검색으로 폼 링크 보강 (기본 꺼짐, 폼 호스팅만 인정)")
    ap.add_argument("--no-contests", action="store_true", help="공모전 수집을 건너뛴다")
    ap.add_argument("--contest-days", type=int, default=CONTEST_DAYS,
                    help="공모전 수집 마감 범위 (기본 %d = D-0~D-%d)" % (CONTEST_DAYS, CONTEST_DAYS))
    args = ap.parse_args()
    MIN_VALUE = args.min_value

    now = datetime.now(KST)
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    send_on = (args.send or TG_DEFAULT_SEND) and bool(token and chat_id) and not args.dry_run

    rows, err = [], None
    if args.source:
        rows = parse_list(open(args.source, encoding="utf-8", errors="replace").read())
        print("로컬 파일 파싱: %s → %d건" % (args.source, len(rows)))
    else:
        for p in range(1, max(1, args.pages) + 1):
            url = "%s%s?view=%s&p=%d&page=%d" % (BASE, LIST_PATH, LIST_VIEW, p, p)
            try:
                page = http_get(url)
            except Exception as e:  # noqa: BLE001
                err = str(e)
                print("FAIL     %s" % e)
                break
            got = parse_list(page)
            print("OK       page %d → %d건" % (p, len(got)))
            if not got:
                err = "목록에서 이벤트를 찾지 못했습니다 (마크업 변경 가능)"
                try:
                    open("prize_debug.html", "w", encoding="utf-8").write(page[:500000])
                    print("DEBUG    받은 HTML을 prize_debug.html 에 저장")
                except Exception:  # noqa: BLE001
                    pass
                break
            rows.extend(got)
            time.sleep(1.0)

    seen = load_seen(args.seen)
    picked, dup = [], 0
    for row in rows:
        ok, value, why, tags = judge(row)
        if not ok:
            continue
        row["value"] = value
        row["reason"] = why
        row["tags"] = tags
        row["end"] = end_date(row, now)
        # 마감일이 오늘(KST)인 것만 — 마감일을 못 읽은 이벤트는 담지 않는다
        if not args.any_day and (not row["end"] or row["end"].date() != now.date()):
            continue
        row["deadline"] = row["end"].isoformat() if row["end"] else None
        # seen.json 은 텔레그램 중복 발송만 막는다 (웹 목록은 오늘 마감 전체)
        row["alreadySent"] = str(row["id"]) in seen["sent"]
        if row["alreadySent"] and not (args.force or args.any_day):
            dup += 1
        picked.append(row)

    uniq, ids = [], set()
    for it in sorted(picked, key=lambda x: (x["deadline"] or "9999")):
        if it["id"] in ids:
            continue
        ids.add(it["id"])
        uniq.append(it)
    picked = uniq[: args.max_items]

    print("필터     스캔 %d · 오늘마감+조건충족 %d · 그중 이미 텔레그램 발송 %d"
          % (len(rows), len(picked), dup))

    # ---- 항목별 링크 (응모하기 bkey → 실제 목적지 / 폼주소)
    if picked and not args.source:
        idx = build_link_index(sites_pages(args.pages))
        for it in picked:
            it["_links"] = idx.get(it["id"], {})
        hit = sum(1 for it in picked if it["_links"].get("apply") or it["_links"].get("form"))
        print("링크     이벤트하우스 링크 확보 %d/%d" % (hit, len(picked)))

        # ---- 이벤트하우스 폼주소(로그인 세션 Secret 이 있을 때만 실제 폼 URL 까지)
        for it in picked:
            form_eh = (it.get("_links") or {}).get("form")
            if form_eh:
                real = eh_form_via_cookie(form_eh)
                if real:
                    it["_found"], it["_foundKind"] = real, "form"
                    print("FORM     %s %s" % (it["id"], real))

        # ---- 폼 링크 보강 (선택)
        if args.enrich:
            found_n = sum(1 for it in picked if it.get("_found"))
            for i, it in enumerate(picked, 1):
                if it.get("_found"):
                    continue
                try:
                    url, kind = enrich_links(it)
                except Exception as e:  # noqa: BLE001
                    url, kind = None, None
                    print("WARN     보강 실패 %s (%s)" % (it["id"], e))
                if url:
                    it["_found"], it["_foundKind"] = url, kind
                    found_n += 1
                    print("FOUND    %s %s (%s)" % (it["id"], url, kind))
                if i % 5 == 0:
                    time.sleep(0.5)
                time.sleep(1.1)
            print("보강     폼 링크 확인 %d/%d" % (found_n, len(picked)))

    # ---- 공통 항목 (링크 정리)
    items = [to_item(it, now) for it in picked]

    # ---- 공모전 (이행시·N행시·슬로건·네이밍, D-0 ~ D-7)
    contests = []
    if not args.no_contests and not args.source:
        try:
            contests = collect_contests(now, days=max(0, args.contest_days))
        except Exception as e:  # noqa: BLE001
            print("WARN     공모전 수집 실패: %s" % e)

    # ---- 웹 데이터
    if not args.no_json:
        payload = write_events_json(args.json_path, items, now, len(rows), contests)
        print("JSON     %s → 경품 %d건 · 공모전 %d건 (%s)"
              % (args.json_path, len(items), len(contests), payload["generatedAt"]))
        if not (args.dry_run or args.source or args.any_day):
            git_commit_events(args.json_path, now)

    # ---- 텔레그램 (기본 OFF)
    sent_ids, send_failed = [], False
    tg_items = [] if (args.force or args.any_day) else [i for i in items if not i.get("alreadySent")]
    if items and send_on:
        for msg in build_messages(tg_items, now):
            try:
                tg_send(token, chat_id, msg["text"], dry_run=False)
                sent_ids.extend(msg["ids"])
            except Exception as e:  # noqa: BLE001
                print("FAIL     텔레그램 전송: %s" % e)
                err, send_failed = str(e), True
                break
            time.sleep(1.2)
    elif items and args.dry_run:
        for msg in build_messages(items, now):
            tg_send("", "", msg["text"], dry_run=True)
    elif items:
        print("텔레그램 OFF (TELEGRAM_SEND=1 또는 --send 로 켜기)")

    if sent_ids:
        for iid in sent_ids:
            seen["sent"][iid] = now.isoformat(timespec="seconds")
    if send_on or args.dry_run:
        if not args.dry_run:
            seen["lastRunAtKst"] = now.isoformat(timespec="seconds")
            seen["lastStatus"] = "ok" if rows else "error"
            save_seen(args.seen, seen)

    print("RESULT scanned=%d picked=%d contests=%d sent=%d dry=%s"
          % (len(rows), len(picked), len(contests), len(sent_ids), args.dry_run))
    if err and not rows:
        return 1
    if send_failed and not sent_ids:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
