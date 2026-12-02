#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
prize_telegram.py — 경품 사이트 고가 이벤트를 텔레그램으로 보내는 수집기

수집원: 이벤트하우스 (https://www.eventhouse.kr/site/index.php?view=4 — '오늘마감' 목록)
  - 해외·클라우드 IP에서도 403 없이 열리는 것을 확인한 사이트 (2026-12-02 확인)
  - 목록 HTML 안에 주최사·경품내역·응모기간·발표일이 모두 들어 있어 상세 페이지를
    따로 열지 않아도 된다.

보내는 기준 (사용자 지정)
  · 마감일이 오늘(KST)인 이벤트만
  · 그중 경품에 '네이버페이' 또는 '올리브영' 이 있으면 금액과 무관하게 전부
  · 또는 경품 금액이 5만 원 이상 (예: '신세계상품권 5만원권', '18만 원 상당')
  · 또는 5만 원 이상대 품목·브랜드 (갤럭시·아이패드·에어팟·다이슨·백화점상품권·숙박권 등)
  · 커피·아메리카노·5천원권 같은 소액은 제외

중복 방지: seen.json 에 보낸 이벤트 번호를 기록한다.

사용
  python3 prize_telegram.py --dry-run                  # 전송 없이 콘솔 출력
  python3 prize_telegram.py --dry-run --source a.html  # 저장한 목록 HTML 로 파싱 검증
  TELEGRAM_BOT_TOKEN=… TELEGRAM_CHAT_ID=… python3 prize_telegram.py

환경변수
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
  SUTO_PAGES 대신 PRIZE_PAGES   읽을 목록 페이지 수 (기본 2, 1페이지=40건)
  PRIZE_MIN_VALUE               고가 기준 금액 (기본 50000)
  PRIZE_MAX_ITEMS               한 번에 보낼 최대 건수 (기본 25)
  PRIZE_SEEN                    상태 파일 (기본 seen.json)
  PRIZE_FORCE                   '1' 이면 이미 보낸 것도 다시 보냄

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
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

PAGES = max(1, int(os.environ.get("PRIZE_PAGES", "2") or 2))
MIN_VALUE = int(os.environ.get("PRIZE_MIN_VALUE", "50000") or 50000)
MAX_ITEMS = max(1, int(os.environ.get("PRIZE_MAX_ITEMS", "25") or 25))
SEEN_PATH = os.environ.get("PRIZE_SEEN", "seen.json")
FORCE = (os.environ.get("PRIZE_FORCE") or "") == "1"


# --------------------------------------------------------------------- HTTP
def http_get(url, tries=3, timeout=25):
    last = None
    for i in range(tries):
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
            "Accept-Encoding": "gzip",
            "Cache-Control": "no-cache",
            "Referer": BASE + "/site/",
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
        dd = dday_label(it["end"], now)
        if dd:
            meta.append("⏰ " + dd + ("" if not it["end"] else " (" + it["end"].strftime("%m/%d") + " 마감)"))
        if it["host"]:
            meta.append(esc(it["host"][:20]))
        lines.append("\n" + " · ".join(meta))
        lines.append("\n🔗 " + it["url"])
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


# ------------------------------------------------------------------ 본체
def main():
    global MIN_VALUE
    ap = argparse.ArgumentParser(description="고가 경품 → 텔레그램")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--source", help="로컬 HTML 파일로 파싱만 검증")
    ap.add_argument("--pages", type=int, default=PAGES)
    ap.add_argument("--min-value", type=int, default=MIN_VALUE)
    ap.add_argument("--seen", default=SEEN_PATH)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--max-items", type=int, default=MAX_ITEMS)
    ap.add_argument("--any-day", action="store_true", help="마감일과 무관하게 (테스트용)")
    args = ap.parse_args()
    MIN_VALUE = args.min_value

    now = datetime.now(KST)
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    dry = args.dry_run or not (token and chat_id)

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
        if not args.force and str(row["id"]) in seen["sent"]:
            dup += 1
            continue
        row["value"] = value
        row["reason"] = why
        row["tags"] = tags
        row["end"] = end_date(row, now)
        # 마감일이 오늘(KST)인 것만 — 마감일을 못 읽은 이벤트는 보내지 않는다
        if not args.any_day and (not row["end"] or row["end"].date() != now.date()):
            continue
        row["deadline"] = row["end"].isoformat() if row["end"] else None
        picked.append(row)

    uniq, ids = [], set()
    for it in sorted(picked, key=lambda x: (x["deadline"] or "9999")):
        if it["id"] in ids:
            continue
        ids.add(it["id"])
        uniq.append(it)
    picked = uniq[: args.max_items]

    print("필터     스캔 %d · 오늘마감+조건충족 %d · 이미보냄 %d · 이번발송 %d"
          % (len(rows), len(picked) + dup, dup, len(picked)))

    sent_ids, send_failed = [], False
    if picked:
        for msg in build_messages(picked, now):
            try:
                tg_send(token, chat_id, msg["text"], dry_run=dry)
                sent_ids.extend(msg["ids"])
            except Exception as e:  # noqa: BLE001
                print("FAIL     텔레그램 전송: %s" % e)
                err, send_failed = str(e), True
                break
            if not dry:
                time.sleep(1.2)
    else:
        print("보낼 새 이벤트가 없습니다.")

    if not dry:
        for iid in sent_ids:
            seen["sent"][iid] = now.isoformat(timespec="seconds")
        seen["lastRunAtKst"] = now.isoformat(timespec="seconds")
        seen["lastStatus"] = "ok" if rows else "error"
        save_seen(args.seen, seen)

    print("RESULT scanned=%d picked=%d sent=%d dry=%s" % (len(rows), len(picked), len(sent_ids), dry))
    if err and not rows:
        return 1
    if send_failed and not sent_ids:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
