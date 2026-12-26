import os
import re
import io
import json
import time
import base64
import calendar
import datetime
from pathlib import Path
from typing import Optional

import pytz
import requests
import feedparser
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright
from google import genai
from google.genai import types

# =========================================================
# ۱. خواندن و اعتبارسنجی متغیرهای محیطی (GitHub Secrets)
# =========================================================
REQUIRED_SECRETS = ["GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]
missing = [k for k in REQUIRED_SECRETS if not os.environ.get(k, "").strip()]
if missing:
    raise RuntimeError(f"متغیرهای محیطی الزامی تنظیم نشده‌اند: {', '.join(missing)}")

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"].strip()
TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"].strip()
TELEGRAM_CHAT = os.environ["TELEGRAM_CHAT_ID"].strip()
BALE_TOKEN = os.environ.get("BALE_BOT_TOKEN", "").strip()
BALE_CHAT = os.environ.get("BALE_CHAT_ID", "").strip()

MODE = os.environ.get("BOT_MODE", "edu").strip().lower()  # edu | news
DRY_RUN = os.environ.get("DRY_RUN", "false").strip().lower() == "true"

BRAND_NAME = "EyvaziCoach"
CHANNEL_HANDLE = "@EyvaziCoach"
TOPICS_FILE = Path("topics.json")
STATE_FILE = Path("state.json")
TEMPLATE_FILE = Path("card.html")
LOGO_FILE = Path("logo.png")

# مدل اصلی روی Helium + fallback سبک برای پایداری و کاهش مصرف توکن
MODELS_PRIORITY = [
    "gemini-helium",
    "gemini-3.5-flash-lite"
]
MAX_AI_CALLS_PER_RUN = 2

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
}

client = genai.Client(api_key=GEMINI_API_KEY)

# آیکون‌های SVG مینیمال متناسب با موضوع
SVG_ICONS = {
    "calculator": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="2" width="16" height="20" rx="2"/><line x1="8" y1="6" x2="16" y2="6"/><line x1="8" y1="10" x2="8.01" y2="10"/><line x1="12" y1="10" x2="12.01" y2="10"/><line x1="16" y1="10" x2="16.01" y2="10"/><line x1="8" y1="14" x2="8.01" y2="14"/><line x1="12" y1="14" x2="12.01" y2="14"/><line x1="16" y1="14" x2="16.01" y2="14"/><line x1="8" y1="18" x2="12" y2="18"/><line x1="16" y1="18" x2="16.01" y2="18"/></svg>',
    "invoice": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="13" y2="17"/></svg>',
    "calendar": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/><path d="m9 16 2 2 4-4"/></svg>',
    "shield": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/></svg>',
    "chart": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/><line x1="3" y1="20" x2="21" y2="20"/></svg>'
}

# کاماپرس به دلیل رپورتاژهای غیرمرتبط حذف شد
NEWS_FEEDS = [
    ("https://www.intamedia.ir/rss", "https://www.intamedia.ir", "رسانه مالیاتی ایران (اینتمدیا)"),
    ("https://www.tejaratnews.com/feed", "https://www.tejaratnews.com", "تجارت‌نیوز"),
    ("https://www.eghtesadonline.com/fa/rss/allnews", "https://www.eghtesadonline.com", "اقتصادآنلاین")
]

# فیلترهای رایگان پایتونی قبل از مصرف حتی ۱ توکن از API
REJECT_PATTERNS = [
    "احتمال تعطیلی", "آیا فردا تعطیل است", "شایعه", "گمانه‌زنی", "گمانه زنی",
    "شنیده می‌شود", "شنیده می شود", "ممکن است", "پژوهش", "تحقیق", "یادداشت",
    "تحلیلگر", "کارشناس", "مقاله", "بررسی داده‌های", "نظرسنجی", "نظر سنجی",
    "ثبت نام دوره", "ثبت‌نام دوره", "کارگاه آموزشی", "وبینار", "کد تخفیف",
    "آگهی استخدام", "ارسال رزومه", "قرعه‌کشی", "فوتبال", "پرسپولیس", "استقلال",
    "بازیگر", "سینما", "کنسرت"
]

CORE_TAX_BUSINESS_WORDS = [
    "مالیات", "مالیاتی", "مودیان", "مؤدیان", "سامانه مودیان", "اظهارنامه",
    "بخشنامه", "معافیت مالیاتی", "ارزش افزوده", "بیمه", "تامین اجتماعی",
    "حداقل دستمزد", "حقوق و دستمزد", "کارفرما", "دیوان عدالت", "ساتنا", "پایا",
    "بانک مرکزی", "حساب تجاری", "چک صیادی", "تعهدات ارزی"
]

CONCRETE_FACT_REGEX = re.compile(
    r'([0-9۰-۹]+\s*(درصد|%|میلیون|میلیارد|تومان|ریال|روز|ماه))|'
    r'(ماده\s*[0-9۰-۹]+)|(تبصره\s*[0-9۰-۹]*)|(بخشنامه)|(مهلت\s*ارسال)|(تا\s*پایان)'
)


# =========================================================
# ۲. مدیریت تاریخ شمسی و state.json
# =========================================================
def gregorian_to_jalali(dt_iran: datetime.datetime) -> tuple[str, int]:
    gy, gm, gd = dt_iran.year, dt_iran.month, dt_iran.day
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    jy, gy = (979, gy - 1600) if gy > 1600 else (0, gy - 621)
    gy2 = gy + 1 if gm > 2 else gy
    days = (365 * gy) + ((gy2 + 3) // 4) - ((gy2 + 99) // 100) + ((gy2 + 399) // 400) - 80 + gd + g_d_m[gm - 1]
    jy += 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm, jd = 1 + (days // 31), 1 + (days % 31)
    else:
        jm, jd = 7 + ((days - 186) // 30), 1 + ((days - 186) % 30)
    months = ["", "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
              "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
    return f"{jd} {months[jm]} {jy}", jy


def load_state() -> dict:
    default = {"used_topic_ids": [], "sent_news_links": []}
    if not STATE_FILE.exists():
        return default
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return {
            "used_topic_ids": list(data.get("used_topic_ids", [])),
            "sent_news_links": list(data.get("sent_news_links", []))
        }
    except Exception:
        return default


def save_state(state: dict) -> None:
    state["sent_news_links"] = state["sent_news_links"][-500:]
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


# =========================================================
# ۳. فیلتر پیش‌تصفیه پایتونی (صفر توکن)
# =========================================================
def python_prefilter_news(title: str, body: str, require_fact: bool = True) -> tuple[bool, int, str]:
    full_text = f"{title}\n{body}".strip()
    if len(full_text) < 40:
        return False, 0, "متن کوتاه/ناقص"

    if any(bad in full_text for bad in REJECT_PATTERNS):
        return False, 0, "گمانه‌زنی/تبلیغ/پژوهش/نامرتبط"

    matched_topics = sum(1 for kw in CORE_TAX_BUSINESS_WORDS if kw in full_text)
    if matched_topics == 0:
        return False, 0, "خارج از حوزه تخصصی"

    fact_matches = len(CONCRETE_FACT_REGEX.findall(full_text))
    if require_fact and fact_matches == 0:
        return False, 0, "فاقد عدد/بخشنامه/مهلت واقعی"

    score = (matched_topics * 10) + (fact_matches * 15)
    return True, score, "ok"


# =========================================================
# ۴. فراخوانی Gemini با قفل JSON، Retry و ممیزی دومرحله‌ای
# =========================================================
def call_gemini_json(prompt: str, temperature: float = 0.25) -> Optional[dict]:
    for model_name in MODELS_PRIORITY:
        for attempt in range(2):
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=temperature
                    )
                )
                if resp and resp.text:
                    print(f"مدل استفاده‌شده: {model_name}")
                    return json.loads(resp.text.strip())
            except Exception as e:
                err_str = str(e)
                print(f"خطای مدل {model_name} (تلاش {attempt + 1}): {err_str}")
                if "503" in err_str or "UNAVAILABLE" in err_str:
                    time.sleep(3)
                    continue
                break
    return None


def audit_draft(draft_json: dict, source_context: str, is_news: bool) -> dict:
    rule_extra = (
        "چون این یک پست خبری/بخشنامه‌ای است، هر عدد، درصد، مبلغ، تاریخ یا شماره بخشنامه باید عیناً در متن منبع وجود داشته باشد."
        if is_news
        else "چون این یک پست آموزشی عمومی است، نباید هیچ نرخ، درصد، مبلغ جریمه، شماره بخشنامه یا تاریخ مهلت قانونی خاصی را از خود اختراع کرده باشد."
    )
    audit_prompt = f"""
تو ممیز کیفی ارشد حوزه مالیات، بیمه و حسابداری ایران هستی.
این پیش‌نویس را فقط از نظر صحت فنی و قانونی بررسی کن:

متن منبع / موضوع مجاز:
---
{source_context[:2600]}
---

پیش‌نویس تولیدشده (JSON):
---
{json.dumps(draft_json, ensure_ascii=False)}
---

معیارهای رد فوری (فقط در این موارد approved را false کن؛ به سلیقه نگارشی و جزئیات ویراستاری گیر نده):
1. {rule_extra}
2. اگر متن حاوی حکم حسابداری/مالیاتی کاملاً غلط یا گمراه‌کننده است.
3. اگر لینک خارجی (http/t.me/@) یا علامت ستاره (*) داخل متن وجود دارد.

فقط یک شیء JSON با این ساختار برگردان:
{{
  "approved": true یا false,
  "issues": ["لیست ایرادهای دقیق اگر approved برابر false است"]
}}
"""
    res = call_gemini_json(audit_prompt, temperature=0.1)
    if not res:
        return {"approved": False, "issues": ["عدم پاسخ سرور ممیزی"]}
    return {
        "approved": bool(res.get("approved", False)),
        "issues": res.get("issues", [])
    }


def generate_with_quality_gate(base_prompt: str, source_context: str, is_news: bool) -> Optional[dict]:
    draft = call_gemini_json(base_prompt, temperature=0.3)
    if not draft:
        print("تولید پیش‌نویس اولیه ناموفق بود.")
        return None

    audit = audit_draft(draft, source_context, is_news=is_news)
    if audit["approved"]:
        print("ممیزی دور اول تایید شد.")
        return draft

    print(f"رد در ممیزی دور اول: {audit['issues']} | در حال بازنویسی...")
    rewrite_prompt = (
        base_prompt
        + "\n\nپیش‌نویس قبلی به دلیل این ایرادها رد شد. آن‌ها را دقیقاً اصلاح کن و نسخه نهایی JSON را برگردان:\n"
        + json.dumps(audit["issues"], ensure_ascii=False)
    )
    rewritten = call_gemini_json(rewrite_prompt, temperature=0.2)
    if not rewritten:
        print("بازنویسی ناموفق بود؛ انتشار لغو شد.")
        return None

    audit2 = audit_draft(rewritten, source_context, is_news=is_news)
    if audit2["approved"]:
        print("ممیزی دور دوم (پس از بازنویسی) تایید شد.")
        return rewritten

    print(f"رد نهایی پس از بازنویسی: {audit2['issues']} | هیچ پستی منتشر نمی‌شود.")
    return None


# =========================================================
# ۵. رندر کارت PNG (۱۰۸۰×۱۰۸۰) با Playwright
# =========================================================
def load_logo_data_uri() -> Optional[str]:
    if not LOGO_FILE.exists():
        return None
    raw = LOGO_FILE.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:image/png;base64,{b64}"


def render_card_png(
    mode: str,
    badge: str,
    badge_color: str,
    headline: str,
    takeaway: str = "",
    icon_name: str = "calculator",
    news_image_bytes: Optional[bytes] = None,
    source_name: str = "",
    jalali_date: str = ""
) -> bytes:
    # پاک‌سازی قطعی هرگونه تگ HTML قبل از درج در کارت (textContent)
    clean_headline = re.sub(r'<[^>]+>', '', str(headline)).strip()
    clean_takeaway = re.sub(r'<[^>]+>', '', str(takeaway)).strip()

    template_url = TEMPLATE_FILE.resolve().as_uri()
    logo_uri = load_logo_data_uri()
    icon_svg = SVG_ICONS.get(icon_name, SVG_ICONS["calculator"])
    news_img_uri = None
    if news_image_bytes:
        news_img_uri = f"data:image/jpeg;base64,{base64.b64encode(news_image_bytes).decode('ascii')}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1080}, device_scale_factor=1)
        page.goto(template_url, wait_until="networkidle")

        page.evaluate(
            """(cfg) => {
                document.documentElement.style.setProperty('--accent-color', cfg.badgeColor);
                const eduCard = document.getElementById('edu-card');
                const newsCard = document.getElementById('news-card');

                if (cfg.mode === 'news' && cfg.newsImgUri) {
                    eduCard.classList.add('hidden');
                    newsCard.classList.remove('hidden');
                    document.getElementById('news-bg').src = cfg.newsImgUri;
                    document.getElementById('news-badge').textContent = cfg.badge;
                    document.getElementById('news-brand-handle').textContent = cfg.handle;
                    document.getElementById('news-headline').textContent = cfg.headline;
                    document.getElementById('news-source').textContent = cfg.sourceName ? ('منبع: ' + cfg.sourceName) : '';
                    document.getElementById('news-date').textContent = cfg.jalaliDate;
                } else {
                    newsCard.classList.add('hidden');
                    eduCard.classList.remove('hidden');
                    document.getElementById('edu-badge').textContent = cfg.badge;
                    document.getElementById('edu-headline').textContent = cfg.headline;
                    document.getElementById('edu-takeaway').textContent = cfg.takeaway;
                    document.getElementById('edu-icon').innerHTML = cfg.iconSvg;
                    document.getElementById('edu-brand-name').textContent = cfg.brandName;
                    document.getElementById('edu-handle').textContent = cfg.handle;
                    if (cfg.sourceName) {
                        document.getElementById('edu-takeaway-label').textContent = 'خلاصه بخشنامه / خبر';
                        document.getElementById('edu-footer-meta').textContent = 'منبع: ' + cfg.sourceName;
                    }
                    if (cfg.logoUri) {
                        const logoImg = document.getElementById('edu-logo');
                        logoImg.src = cfg.logoUri;
                        logoImg.classList.remove('hidden');
                        document.getElementById('edu-fallback').classList.add('hidden');
                    }
                }
            }""",
            {
                "mode": mode,
                "badge": badge,
                "badgeColor": badge_color,
                "headline": clean_headline,
                "takeaway": clean_takeaway,
                "iconSvg": icon_svg,
                "brandName": BRAND_NAME,
                "handle": CHANNEL_HANDLE,
                "logoUri": logo_uri,
                "newsImgUri": news_img_uri,
                "sourceName": source_name,
                "jalaliDate": jalali_date
            }
        )

        page.wait_for_timeout(300)
        png_bytes = page.screenshot(type="png")
        browser.close()
    return png_bytes


# =========================================================
# ۶. برش امن کپشن قبل از افزودن آیدی کانال + آپلود مستقیم
# =========================================================
def build_safe_caption(body_text: str, source_name: str = "", hashtag: str = "#مالیات", max_len: int = 980) -> str:
    clean_body = re.sub(r'https?://\S+', '', body_text)
    clean_body = clean_body.replace("*", "").strip()

    footer_parts = []
    if source_name:
        footer_parts.append(f"منبع: {source_name}")
    footer_parts.append(f"🌐 {CHANNEL_HANDLE} | {hashtag}")
    footer = "\n\n" + "\n".join(footer_parts)

    allowed_body_len = max_len - len(footer) - 4
    if len(clean_body) > allowed_body_len:
        cut = clean_body.rfind("\n", 0, allowed_body_len)
        if cut == -1:
            cut = clean_body.rfind(" ", 0, allowed_body_len)
        if cut == -1:
            cut = allowed_body_len
        clean_body = clean_body[:cut].strip()
        clean_body = re.sub(r'<[^>]*$', '', clean_body)
        open_b = len(re.findall(r'<b>', clean_body))
        close_b = len(re.findall(r'</b>', clean_body))
        if open_b > close_b:
            clean_body += "</b>" * (open_b - close_b)
        clean_body += "..."

    return clean_body + footer


def send_photo_bytes(caption_html: str, png_bytes: bytes) -> bool:
    any_success = False

    # تلگرام
    try:
        tg_url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
        res_tg = requests.post(
            tg_url,
            data={"chat_id": TELEGRAM_CHAT, "caption": caption_html, "parse_mode": "HTML"},
            files={"photo": ("card.png", io.BytesIO(png_bytes), "image/png")},
            timeout=35
        )
        print(f"Telegram status: {res_tg.status_code}")
        if res_tg.status_code == 200:
            any_success = True
        else:
            print(f"Telegram error: {res_tg.text}")
    except Exception as e:
        print(f"Telegram exception: {e}")

    # پیام‌رسان بله
    if BALE_TOKEN and BALE_CHAT:
        try:
            bale_caption = caption_html.replace("<b>", "").replace("</b>", "")
            bale_url = f"https://tapi.bale.ai/bot{BALE_TOKEN}/sendPhoto"
            res_bale = requests.post(
                bale_url,
                data={"chat_id": BALE_CHAT, "caption": bale_caption},
                files={"photo": ("card.png", io.BytesIO(png_bytes), "image/png")},
                timeout=35
            )
            print(f"Bale status: {res_bale.status_code}")
            if res_bale.status_code == 200:
                any_success = True
            else:
                print(f"Bale error: {res_bale.text}")
        except Exception as e:
            print(f"Bale exception: {e}")

    return any_success


# =========================================================
# ۷. جریان پست آموزشی (از topics.json)
# =========================================================
def run_educational_mode(state: dict, jalali_today: str) -> None:
    topics = json.loads(TOPICS_FILE.read_text(encoding="utf-8"))
    used_ids = set(state["used_topic_ids"])
    available = [t for t in topics if t["id"] not in used_ids]

    if not available:
        print("تمام موضوعات topics.json استفاده شده‌اند. لیست ریست نمی‌شود تا تکراری نرود.")
        return

    topic = available[0]
    print(f"موضوع منتخب آموزشی: {topic['id']} | {topic['title']}")

    edu_prompt = f"""
تو نویسنده ارشد محتوای آموزشی حوزه مالیات، بیمه و حسابداری ایران برای برند «{BRAND_NAME}» هستی.
تاریخ امروز: {jalali_today}
موضوع مشخص‌شده: {topic['title']}
زاویه بررسی: {topic['angle']}
ستون محتوایی: {topic['pillar']}

قوانین حیاتی:
1. هیچ نرخ، درصد، مبلغ جریمه، شماره بخشنامه یا تاریخ مهلت قانونی خاصی را از خودت اختراع نکن؛ فقط روی اصول و ساختار درست توضیح بده.
2. لحن حرفه‌ای، دقیق، کاربردی و روان باشد؛ بدون داستان‌سازی، بدون اغراق و بدون کلی‌گویی.
3. از علامت ستاره (*) استفاده نکن؛ برای بولد فقط از <b> و </b> در کپشن استفاده کن.
4. هیچ تگ HTML داخل فیلدهای card_headline و card_takeaway و caption_title نگذار.
5. هیچ لینک یا آیدی در متن نگذار.

فقط یک شیء JSON با این ساختار دقیق برگردان:
{{
  "card_headline": "تیتر کوتاه و دقیق روی کارت بدون تگ HTML (حداکثر ۱۰ کلمه)",
  "card_takeaway": "یک نکته کلیدی و کاربردی برای باکس داخل کارت بدون تگ HTML (حداکثر ۲۸ کلمه)",
  "caption_title": "تیتر ابتدای کپشن بدون تگ HTML",
  "caption_bullets": ["بولت کوتاه و کاربردی ۱", "بولت ۲", "بولت ۳"],
  "hashtag": "#مالیات یا #بیمه یا #حسابدار یا #کسب_و_کار"
}}
"""
    source_ctx = f"{topic['pillar']} | {topic['title']} | {topic['angle']}"
    approved_data = generate_with_quality_gate(edu_prompt, source_ctx, is_news=False)
    if not approved_data:
        return

    clean_title = re.sub(r'</?b>', '', str(approved_data["caption_title"])).strip()
    bullets_text = "\n".join(f"• {b.lstrip('•- ').strip()}" for b in approved_data.get("caption_bullets", [])[:4])
    body = f"📌 <b>{clean_title}</b>\n\n{bullets_text}"
    caption = build_safe_caption(body, hashtag=approved_data.get("hashtag", "#مالیات"))

    png_bytes = render_card_png(
        mode="edu",
        badge=topic["pillar"],
        badge_color=topic["badge_color"],
        headline=approved_data["card_headline"],
        takeaway=approved_data["card_takeaway"],
        icon_name=topic["icon"]
    )

    if DRY_RUN:
        print("=== [DRY_RUN] پیش‌نمایش پست آموزشی ===")
        print(caption)
        return

    if send_photo_bytes(caption, png_bytes):
        state["used_topic_ids"].append(topic["id"])
        save_state(state)
        print(f"پست آموزشی {topic['id']} با موفقیت ثبت و منتشر شد.")


# =========================================================
# ۸. جریان پست خبری / بخشنامه (با فیلتر دومرحله‌ای پایتون)
# =========================================================
def fetch_rss_article_media_and_body(url: str, base_domain: str) -> tuple[Optional[bytes], str]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        if resp.status_code != 200:
            return None, ""
        soup = BeautifulSoup(resp.text, "html.parser")

        img_bytes = None
        og_img = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "twitter:image"})
        if og_img and og_img.get("content"):
            raw_url = og_img["content"].strip()
            if raw_url.startswith("//"):
                raw_url = "https:" + raw_url
            elif raw_url.startswith("/"):
                raw_url = base_domain.rstrip("/") + raw_url
            if raw_url.startswith("http"):
                img_res = requests.get(raw_url, headers=HEADERS, timeout=12)
                if img_res.status_code == 200 and len(img_res.content) > 5000:
                    img_bytes = img_res.content

        paras = []
        for p in soup.find_all("p"):
            txt = p.get_text(" ", strip=True)
            if len(txt) > 45 and not any(x in txt for x in ["کلیه حقوق", "انتهای پیام", "اخبار مرتبط"]):
                paras.append(txt)
        return img_bytes, "\n".join(paras[:6])
    except Exception:
        return None, ""


def run_news_mode(state: dict, jalali_today: str) -> None:
    sent_links = set(state["sent_news_links"])
    now_ts = time.time()
    candidates = []

    # فاز ۱: جمع‌آوری و فیلتر سبک روی تیتر/خلاصه RSS (بدون اجبار به عدد در خلاصه کوتاه)
    for feed_url, domain, source_name in NEWS_FEEDS:
        try:
            feed = feedparser.parse(feed_url)
        except Exception as e:
            print(f"[خطای فید] {source_name}: {e}")
            continue

        if not feed.entries:
            print(f"[هشدار فید] {source_name}: هیچ آیتمی دریافت نشد.")
            continue

        for entry in feed.entries[:10]:
            link = getattr(entry, "link", "").strip()
            if not link or link in sent_links:
                continue

            if hasattr(entry, "published_parsed") and entry.published_parsed:
                pub_ts = calendar.timegm(entry.published_parsed)
                if (now_ts - pub_ts) > 24 * 3600:
                    continue

            title = BeautifulSoup(getattr(entry, "title", ""), "html.parser").get_text(" ", strip=True)
            summary = BeautifulSoup(getattr(entry, "summary", ""), "html.parser").get_text(" ", strip=True)
            ok, score, reason = python_prefilter_news(title, summary, require_fact=False)
            if not ok:
                print(f"[حذف پایتون - {source_name}] {reason}: {title[:55]}")
                continue

            candidates.append({
                "link": link,
                "domain": domain,
                "source_name": source_name,
                "title": title,
                "summary": summary,
                "score": score
            })

    if not candidates:
        print("هیچ خبری از فیلتر پایتون عبور نکرد (۰ توکن مصرف شد).")
        return

    candidates.sort(key=lambda x: x["score"], reverse=True)
    ai_calls = 0

    for item in candidates:
        if ai_calls >= MAX_AI_CALLS_PER_RUN:
            print(f"سقف {MAX_AI_CALLS_PER_RUN} فراخوانی هوش مصنوعی در این اجرا رعایت شد.")
            break

        img_bytes, body_text = fetch_rss_article_media_and_body(item["link"], item["domain"])
        final_body = body_text if body_text else item["summary"]
        full_text = f"{item['title']}\n{final_body}".strip()

        # فاز ۲: بررسی سخت‌گیرانه روی متن کامل صفحه اصلی خبر
        ok_full, _, reason_full = python_prefilter_news(item["title"], final_body, require_fact=True)
        if not ok_full:
            print(f"[حذف متن کامل - {item['source_name']}] {reason_full}: {item['title'][:55]}")
            continue

        ai_calls += 1
        news_prompt = f"""
تو سردبیر خبری حوزه مالیات، بیمه و کسب‌وکار برای برند «{BRAND_NAME}» هستی.
تاریخ امروز: {jalali_today}
منبع اصلی: {item['source_name']}

متن خام خبر:
---
{full_text[:2200]}
---

قوانین حیاتی:
1. تمام اعداد، درصدها، مبالغ، تاریخ‌ها و شماره بخشنامه‌ها باید عیناً از متن بالا بیایند؛ هیچ چیزی اختراع یا حدس نزن.
2. هیچ لینک یا آدرس سایتی در خروجی قرار نده.
3. از علامت ستاره (*) استفاده نکن؛ برای بولد فقط از <b> و </b> در کپشن استفاده کن.
4. هیچ تگ HTML داخل فیلدهای card_headline و card_takeaway و caption_title نگذار.
5. لحن خبری دقیق، خنثی و حرفه‌ای باشد.

فقط یک شیء JSON با این ساختار دقیق برگردان:
{{
  "card_headline": "تیتر کوتاه فارسی برای روی تصویر بدون تگ HTML (حداکثر ۱۰ کلمه)",
  "card_takeaway": "خلاصه یک‌جمله‌ای دقیق خبر برای کارت بدون تگ HTML (اگر عکس RSS موجود نبود)",
  "caption_title": "تیتر ابتدای کپشن بدون تگ HTML",
  "caption_bullets": ["نکته دقیق ۱", "نکته دقیق ۲", "نکته دقیق ۳"],
  "hashtag": "#مالیات یا #بیمه یا #حسابدار یا #کسب_و_کار"
}}
"""
        approved_data = generate_with_quality_gate(news_prompt, full_text, is_news=True)
        if not approved_data:
            continue

        clean_title = re.sub(r'</?b>', '', str(approved_data["caption_title"])).strip()
        bullets_text = "\n".join(f"• {b.lstrip('•- ').strip()}" for b in approved_data.get("caption_bullets", [])[:4])
        body = f"📰 <b>{clean_title}</b>\n\n{bullets_text}"
        caption = build_safe_caption(body, source_name=item["source_name"], hashtag=approved_data.get("hashtag", "#کسب_و_کار"))

        png_bytes = render_card_png(
            mode="news" if img_bytes else "edu",
            badge="خبر و بخشنامه",
            badge_color="#0F766E",
            headline=approved_data["card_headline"],
            takeaway=approved_data.get("card_takeaway", ""),
            icon_name="invoice",
            news_image_bytes=img_bytes,
            source_name=item["source_name"],
            jalali_date=jalali_today
        )

        if DRY_RUN:
            print("=== [DRY_RUN] پیش‌نمایش پست خبری ===")
            print(caption)
            return

        if send_photo_bytes(caption, png_bytes):
            state["sent_news_links"].append(item["link"])
            save_state(state)
            print(f"خبر از {item['source_name']} با موفقیت منتشر و در state.json ثبت شد.")
            return

    print("هیچ خبر واجد شرایط جدیدی برای انتشار یافت نشد.")


if __name__ == "__main__":
    iran_tz = pytz.timezone("Asia/Tehran")
    now_iran = datetime.datetime.now(iran_tz)
    jalali_today, _ = gregorian_to_jalali(now_iran)
    print(f"اجرا در {jalali_today} ساعت {now_iran.strftime('%H:%M:%S')} | MODE={MODE} | DRY_RUN={DRY_RUN}")

    state = load_state()
    if MODE == "news":
        run_news_mode(state, jalali_today)
    else:
        run_educational_mode(state, jalali_today)
