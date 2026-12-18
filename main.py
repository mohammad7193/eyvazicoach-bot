import os
import re
import io
import json
import time
import calendar
import hashlib
import datetime
import pytz
import requests
import feedparser
from bs4 import BeautifulSoup
from google import genai

# متغیرهای محیطی
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT = os.environ.get("TELEGRAM_CHAT_ID")
BALE_TOKEN = os.environ.get("BALE_BOT_TOKEN")
BALE_CHAT = os.environ.get("BALE_CHAT_ID")

client = genai.Client(api_key=GEMINI_API_KEY)
MODELS_PRIORITY = ["gemini-3.6-flash", "gemini-2.5-flash", "gemini-2.5-flash-lite"]

STATE_FILE = "state.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
}

SPECIALIZED_SOURCES = {"intamedia.ir", "taxpress", "rahbarhesab", "taxinformation", "@taxpress", "@rahbarhesab", "@taxinformation"}
SEMI_SPECIALIZED_SOURCES = {"ecoiran_com", "tejaratnews.com", "kamapress.com", "eghtesadonline.com", "@ecoiran_com", "@eghtesadonline"}

URGENT_KEYWORDS = [
    "تعطیلی ادارات", "تعطیلی بانک", "ادارات تعطیل", "بانک ها تعطیل", "بانک‌ها تعطیل",
    "تغییر ساعت کاری", "ساعت کاری ادارات", "ساعت کاری بانک", "دورکاری ادارات",
    "تمدید مهلت اظهارنامه", "آخرین مهلت اظهارنامه", "مهلت ارسال اظهارنامه",
    "سقف جدید ساتنا", "سقف جدید پایا", "محدودیت تراکنش", "بخشنامه فوری"
]

SPECIALIZED_TOPICS = [
    "مالیات", "مالیاتی", "مودیان", "مؤدیان", "سامانه مودیان", "اظهارنامه",
    "بخشنامه", "تبصره ماده", "معافیت مالیاتی", "پایانه فروشگاهی", "جرایم مالیاتی",
    "صورتحساب الکترونیکی", "ارزش افزوده", "بیمه تامین اجتماعی", "حق بیمه",
    "لیست بیمه", "کارفرما", "حداقل دستمزد", "حقوق و دستمزد", "عیدی کارگران",
    "سنوات", "بازنشستگان", "مستمری", "دیوان عدالت", "دادنامه"
]

GENERAL_TOPICS = [
    "ساتنا", "پایا", "سامانه پل", "بانک مرکزی", "حساب تجاری", "چک صیادی",
    "تسهیلات بانکی", "سود بانکی", "بودجه", "رشد اقتصادی", "تورم",
    "یارانه", "کالابرگ", "سهام عدالت", "ثبت نام خودرو", "قیمت خودرو",
    "تعطیلی ادارات", "تعطیلی بانک", "ساعت کاری ادارات", "اصناف", "گمرک",
    "تعرفه اینترنت", "قبض برق", "قبض گاز"
]


def gregorian_to_jalali(gy, gm, gd):
    """تبدیل دقیق تاریخ میلادی به شمسی بدون نیاز به کتابخانه جانبی"""
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    if gy > 1600:
        jy = 979
        gy -= 1600
    else:
        jy = 0
        gy -= 621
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
        jm = 1 + (days // 31)
        jd = 1 + (days % 31)
    else:
        jm = 7 + ((days - 186) // 30)
        jd = 1 + ((days - 186) % 30)
    months = ["", "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
              "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
    return f"{jd} {months[jm]} {jy}", jy


def load_state():
    default = {
        "hashes": [],
        "recent_texts": [],
        "last_regular_post_ts": 0,
        "last_urgent_post_ts": 0,
        "last_category": "general"
    }
    if not os.path.exists(STATE_FILE):
        return default
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            for k, v in default.items():
                data.setdefault(k, v)
            return data
    except Exception:
        return default


def save_state(state):
    state["hashes"] = state["hashes"][-500:]
    state["recent_texts"] = state["recent_texts"][-40:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def get_content_fingerprint(text):
    normalized = re.sub(r'[^\w\u0600-\u06FF]', '', text)
    core = normalized[:160]
    return hashlib.md5(core.encode("utf-8")).hexdigest()


def is_similar_to_recent(text, recent_texts):
    """تشخیص تکرار معنایی/واژگانی بین دو کانال مختلف حتی با تیتر متفاوت"""
    words_a = set(w for w in re.findall(r'[\u0600-\u06FF0-9]+', text) if len(w) > 3)
    if len(words_a) < 8:
        return False
    for prev in recent_texts:
        words_b = set(prev.split())
        if not words_b:
            continue
        overlap = len(words_a & words_b) / min(len(words_a), len(words_b))
        if overlap >= 0.65:
            return True
    return False


def to_word_bag(text):
    return " ".join(set(w for w in re.findall(r'[\u0600-\u06FF0-9]+', text) if len(w) > 3))


def clean_text(raw_text):
    text = re.sub(r'@[A-Za-z0-9_]+', '', raw_text)
    text = re.sub(r'https?://\S+', '', text)
    text = re.sub(r't\.me/\S+', '', text)
    text = re.sub(r'09\d{9}', '', text)
    text = re.sub(r'۰۹[۰-۹]{9}', '', text)
    text = re.sub(r'\s*/\s*(ایسنا|تسنیم|مهر|فارس|ایرنا|ایلنا|زومان|اکوایران|تجارت‌نیوز|کاماپرس|خبرآنلاین)\s*$', '', text, flags=re.MULTILINE)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def is_urgent_news(text):
    return any(k in text for k in URGENT_KEYWORDS)


def detect_category(text):
    if any(k in text for k in SPECIALIZED_TOPICS):
        return "specialized"
    return "general"


def is_relevant_and_clean(text, current_jy):
    urgent = is_urgent_news(text)
    min_len = 80 if urgent else 120
    if len(text) < min_len:
        return False

    # مسدودسازی اخبار سال‌های گذشته (به جز مقایسه با سال جاری یا سال آینده)
    old_years = [str(current_jy - 3), str(current_jy - 2), str(current_jy - 1)]
    persian_digits = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
    old_years_fa = [y.translate(persian_digits) for y in old_years]
    curr_markers = [str(current_jy), str(current_jy + 1),
                    str(current_jy).translate(persian_digits), str(current_jy + 1).translate(persian_digits)]
    if any(y in text for y in old_years + old_years_fa) and not any(c in text for c in curr_markers):
        return False

    # مسدودسازی تبلیغات صریح دوره‌ها و آگهی‌های استخدامی
    strict_ads = [
        "ثبت نام دوره", "ثبت‌نام دوره", "کارگاه آموزشی", "وبینار آموزشی", "کد تخفیف",
        "ظرفیت محدود", "شهریه دوره", "پکیج آموزشی", "آگهی استخدام", "ارسال رزومه",
        "قرعه‌کشی", "قرعه کشی", "اسپانسر", "معرفی کتاب", "کد معرف", "رزرو مشاوره"
    ]
    if any(ad in text for ad in strict_ads):
        return False

    # فیلتر ترکیبی برای جلوگیری از عبور اخبار ورزشی/حوادث/سیاسی بی‌ربط
    noise_words = ["فوتبال", "پرسپولیس", "استقلال", "لیگ برتر", "مربی تیم", "سرمربی", "بازیگر", "سینما", "کنسرت"]
    if any(nw in text for nw in noise_words):
        return False

    if any(topic in text for topic in SPECIALIZED_TOPICS):
        return True
    if any(topic in text for topic in GENERAL_TOPICS):
        return True

    # الگوهای ترکیبی برای کلمات حساس
    if "وام" in text and any(w in text for w in ["ازدواج", "فرزندآوری", "مسکن", "بانکی", "تولید", "خودرو", "بازپرداخت"]):
        return True
    if "حقوق" in text and any(w in text for w in ["کارگر", "کارمند", "دولت", "مالیات", "دستمزد", "افزایش", "پرداخت"]):
        return True
    if "ارز" in text and any(w in text for w in ["نیما", "مرکز مبادله", "صادرکننده", "واردکننده", "مالیات", "گمرک", "بانک مرکزی"]):
        return True

    return False


def score_candidate(item, state):
    """امتیازدهی برای انتخاب ارزشمندترین خبر به جای انتخاب تصادفی"""
    score = 0
    src = item["source"]
    txt = item["text"]

    # ۱. اعتبار و تخصص منبع
    if src in SPECIALIZED_SOURCES:
        score += 35
    elif src in SEMI_SPECIALIZED_SOURCES:
        score += 20
    else:
        score += 5

    # ۲. وجود عدد، درصد، مبلغ یا شماره بخشنامه واقعی
    numbers_found = len(re.findall(r'[0-9۰-۹]+', txt))
    if numbers_found >= 3:
        score += 20
    elif numbers_found >= 1:
        score += 10
    if any(k in txt for k in ["درصد", "میلیارد", "میلیون", "تومان", "ریال", "بخشنامه", "ماده", "تبصره"]):
        score += 15

    # ۳. غنای متن خام
    if len(txt) >= 300:
        score += 15
    elif len(txt) >= 180:
        score += 8

    # ۴. تعادل موضوعی (حدود ۷۰٪ تخصصی / ۳۰٪ عمومی)
    if item["category"] == "specialized":
        score += 25
        if state.get("last_category") == "general":
            score += 20
    else:
        if state.get("last_category") == "specialized":
            score += 10

    # ۵. اولویت خبر فوری و ویدیو
    if item["urgent"]:
        score += 30
    if item["media_type"] == "video":
        score += 10

    return score


def fetch_article_details(url, base_domain=""):
    try:
        resp = requests.get(url, headers=HEADERS, timeout=10)
        if resp.status_code != 200:
            return None, ""
        soup = BeautifulSoup(resp.text, "html.parser")

        img_url = None
        og_img = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "twitter:image"})
        if og_img and og_img.get("content"):
            raw_img = og_img["content"].strip()
            if raw_img.startswith("//"):
                img_url = "https:" + raw_img
            elif raw_img.startswith("/") and base_domain:
                img_url = base_domain.rstrip("/") + raw_img
            elif raw_img.startswith("http"):
                img_url = raw_img

        paragraphs = []
        for p in soup.find_all("p"):
            txt = clean_text(p.get_text(" ", strip=True))
            if len(txt) > 40 and not any(x in txt for x in ["کلیه حقوق", "انتهای پیام", "اخبار مرتبط", "عضویت در کانال"]):
                paragraphs.append(txt)

        return img_url, "\n\n".join(paragraphs[:5])
    except Exception:
        return None, ""


def collect_rss_candidates(state, current_jy):
    candidates = []
    now_ts = time.time()
    feeds = [
        ("https://www.intamedia.ir/rss", "https://www.intamedia.ir", "intamedia.ir"),
        ("https://www.tejaratnews.com/feed", "https://www.tejaratnews.com", "tejaratnews.com"),
        ("https://kamapress.com/feed", "https://kamapress.com", "kamapress.com"),
        ("https://www.eghtesadonline.com/fa/rss/allnews", "https://www.eghtesadonline.com", "eghtesadonline.com")
    ]

    for feed_url, domain, source_name in feeds:
        try:
            feed = feedparser.parse(feed_url)
            for entry in feed.entries[:8]:
                if hasattr(entry, "published_parsed") and entry.published_parsed:
                    # استفاده از UTC دقیق به جای time.mktime
                    pub_ts = calendar.timegm(entry.published_parsed)
                    if (now_ts - pub_ts) > 20 * 3600:
                        continue

                title = clean_text(entry.title)
                summary = clean_text(BeautifulSoup(getattr(entry, "summary", ""), "html.parser").get_text(" "))
                preliminary_text = f"{title}\n{summary}"

                if not is_relevant_and_clean(preliminary_text, current_jy):
                    continue

                fp = get_content_fingerprint(preliminary_text)
                if fp in state["hashes"] or is_similar_to_recent(preliminary_text, state["recent_texts"]):
                    continue

                img_url, body_text = fetch_article_details(entry.link, domain)
                if not img_url:
                    continue

                full_text = f"{title}\n{body_text if body_text else summary}".strip()
                item = {
                    "text": full_text,
                    "media_type": "photo",
                    "media_url": img_url,
                    "fingerprint": fp,
                    "source": source_name,
                    "urgent": is_urgent_news(full_text),
                    "category": detect_category(full_text)
                }
                item["score"] = score_candidate(item, state)
                candidates.append(item)
        except Exception as e:
            print(f"RSS skipped ({source_name}): {e}")
    return candidates


def collect_telegram_candidates(state, current_jy):
    channels = [
        "taxpress", "rahbarhesab", "taxinformation",
        "ecoiran_com", "Econ_Fouri", "eskannews_com", "eghtesadonline",
        "akharinkhabar", "tasnimnews", "isna94", "khabarfouri"
    ]
    candidates = []
    now_utc = datetime.datetime.now(datetime.timezone.utc)

    for ch in channels:
        try:
            resp = requests.get(f"https://t.me/s/{ch}", headers=HEADERS, timeout=10)
            if resp.status_code != 200:
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            wraps = soup.select("div.tgme_widget_message_wrap")

            for wrap in reversed(wraps[-12:]):
                time_tag = wrap.select_one("time[datetime]")
                if time_tag and time_tag.get("datetime"):
                    try:
                        msg_dt = datetime.datetime.fromisoformat(time_tag["datetime"].replace("Z", "+00:00"))
                        if (now_utc - msg_dt).total_seconds() > 20 * 3600:
                            continue
                    except Exception:
                        pass

                media_type = None
                media_url = None
                video_tag = wrap.select_one("video.tgme_widget_message_video") or wrap.select_one("div.tgme_widget_message_video_wrap video")
                if video_tag and video_tag.get("src"):
                    v_src = video_tag["src"].strip()
                    media_url = ("https:" + v_src) if v_src.startswith("//") else v_src
                    media_type = "video"

                if not media_url:
                    photo_tag = wrap.select_one("a.tgme_widget_message_photo_wrap")
                    if photo_tag and photo_tag.get("style"):
                        style_match = re.search(r"background-image:url\(['\"]([^'\"]+)['\"]\)", photo_tag["style"])
                        if style_match:
                            p_src = style_match.group(1).strip()
                            if "emoji" not in p_src and not p_src.endswith(".svg"):
                                media_url = ("https:" + p_src) if p_src.startswith("//") else p_src
                                media_type = "photo"

                if not media_url or not media_type:
                    continue

                text_div = wrap.select_one("div.tgme_widget_message_text")
                if not text_div:
                    continue

                for br in text_div.find_all("br"):
                    br.replace_with("\n")
                raw_text = clean_text(text_div.get_text())

                if not is_relevant_and_clean(raw_text, current_jy):
                    continue

                fp = get_content_fingerprint(raw_text)
                if fp in state["hashes"] or is_similar_to_recent(raw_text, state["recent_texts"]):
                    continue

                item = {
                    "text": raw_text,
                    "media_type": media_type,
                    "media_url": media_url,
                    "fingerprint": fp,
                    "source": f"@{ch}",
                    "urgent": is_urgent_news(raw_text),
                    "category": detect_category(raw_text)
                }
                item["score"] = score_candidate(item, state)
                candidates.append(item)
        except Exception as e:
            print(f"Telegram skipped (@{ch}): {e}")
    return candidates


def download_media(url, max_mb=20):
    if not url:
        return None
    try:
        res = requests.get(url, headers=HEADERS, timeout=20)
        if res.status_code == 200 and 5000 < len(res.content) < (max_mb * 1024 * 1024):
            return res.content
    except Exception:
        pass
    return None


def call_gemini_editor(raw_text, is_urgent, category, jalali_today):
    cat_label = "تخصصی مالیات/بیمه/کسب‌وکار" if category == "specialized" else "اقتصادی/بانکی/روزمره"
    urgency_label = "فوری" if is_urgent else "عادی"
    prompt = f"""
تو سردبیر ارشد رسانه «EyvaziCoach» هستی (مرجع آموزش مالیات، بیمه پرسنل، مسائل مالی کسب‌وکارها و اخبار مهم اقتصادی/بانکی مردم).
تاریخ دقیق امروز: {jalali_today}
دسته‌بندی این خبر: {cat_label} ({urgency_label})

متن خام ورودی:
---
{raw_text[:2800]}
---

مرحله ۱ - فیلتر کیفی سخت‌گیرانه:
اگر هر یک از شرایط زیر برقرار بود، فقط بنویس: REJECT_AD
- تبلیغ دوره، کارگاه، نرم‌افزار، خدمات یا آگهی استخدام است.
- خبر مربوط به مهلت‌های منقضی‌شده قبل از تاریخ {jalali_today} است.
- متن صرفاً یک تیتر ناقص و کلی بدون هیچ داده، عدد، حکم یا فایده عملی است.
- خبر نامرتبط (ورزشی، حوادث، سیاسیِ صرف، سلبریتی‌ها) است.

مرحله ۲ - نگارش خروجی با ارزش افزوده (فقط در صورت تایید):
ساختار را دقیقاً با این ۴ بخش کوتاه و خوانا بنویس (کل متن زیر ۸۰۰ کاراکتر و بدون زیاده‌گویی):
1. خط اول: ایموجی مناسب (🚨 برای خبر فوری، 📌 برای سایر اخبار) + تیتر شفاف و جذاب با تگ <b>تیتر</b> (بدون اغراق زرد)
2. بدنه: ۳ تا ۴ بولت‌پوینت کوتاه (•) شامل دقیق‌ترین اعداد، درصدها، مبالغ، تاریخ‌ها، شماره بخشنامه‌ها و مشمولان. هیچ عدد یا مبلغی را حذف یا تحریف نکن.
3. یک خط «نکته اجرایی برای شما:» با تگ <b>نکته اجرایی برای شما:</b> که خیلی کوتاه و کاربردی بگوید کارفرما، حسابدار یا مخاطب معمولی دقیقاً چه تصمیمی باید بگیرد یا چه چیزی را چک کند (بدون نصیحت کلیشه‌ای).
4. خط آخر: 🌐 @Eyvazicoach

قوانین فرمت‌بندی:
- نام خبرگزاری مبدا (ایسنا، تسنیم، زومان و...) و لینک‌های خارجی را حذف کن.
- اکیداً از علامت ستاره (*) استفاده نکن؛ برای بولد فقط از <b> و </b> استفاده کن.
"""
    for model_name in MODELS_PRIORITY:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt
            )
            if response and response.text:
                print(f"متن با مدل {model_name} تولید شد.")
                return response.text.strip()
        except Exception as e:
            print(f"Model {model_name} failed: {e}")
            continue
    return None


def enforce_telegram_limit(caption, max_len=960):
    """برش ایمن بدون باقی گذاشتن تگ HTML باز"""
    if len(caption) <= max_len:
        return caption

    footer = "\n\n🌐 @Eyvazicoach"
    body = caption.replace("🌐 @Eyvazicoach", "").strip()
    allowed = max_len - len(footer) - 5

    cut_pos = body.rfind("\n", 0, allowed)
    if cut_pos == -1:
        cut_pos = body.rfind(" ", 0, allowed)
    if cut_pos == -1:
        cut_pos = allowed

    truncated = body[:cut_pos].strip()
    # اگر در میانه یک تگ HTML بریده شد، آن را کامل پاک کن
    truncated = re.sub(r'<[^>]*$', '', truncated)
    # بستن تگ‌های <b> باز مانده
    open_b = len(re.findall(r'<b>', truncated))
    close_b = len(re.findall(r'</b>', truncated))
    if open_b > close_b:
        truncated += "</b>" * (open_b - close_b)

    return truncated + "..." + footer


def publish_post(caption, media_type, media_bytes):
    clean_caption = enforce_telegram_limit(caption)

    # ۱. ارسال یکپارچه به تلگرام
    try:
        if media_type == "video":
            url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendVideo"
            files = {"video": ("news.mp4", io.BytesIO(media_bytes), "video/mp4")}
            data = {"chat_id": TELEGRAM_CHAT, "caption": clean_caption, "parse_mode": "HTML"}
            res = requests.post(url, data=data, files=files, timeout=45)
        else:
            url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
            files = {"photo": ("news.jpg", io.BytesIO(media_bytes), "image/jpeg")}
            data = {"chat_id": TELEGRAM_CHAT, "caption": clean_caption, "parse_mode": "HTML"}
            res = requests.post(url, data=data, files=files, timeout=30)

        print(f"Telegram status: {res.status_code}")
        if res.status_code != 200:
            print(f"Telegram error details: {res.text}")
            return False
    except Exception as e:
        print(f"Telegram exception: {e}")
        return False

    # ۲. ارسال هم‌زمان به پیام‌رسان بله
    try:
        bale_caption = re.sub(r'</?b>', '', clean_caption)
        if media_type == "video":
            bale_url = f"https://tapi.bale.ai/bot{BALE_TOKEN}/sendVideo"
            files = {"video": ("news.mp4", io.BytesIO(media_bytes), "video/mp4")}
            res_bale = requests.post(bale_url, data={"chat_id": BALE_CHAT, "caption": bale_caption}, files=files, timeout=45)
        else:
            bale_url = f"https://tapi.bale.ai/bot{BALE_TOKEN}/sendPhoto"
            files = {"photo": ("news.jpg", io.BytesIO(media_bytes), "image/jpeg")}
            res_bale = requests.post(bale_url, data={"chat_id": BALE_CHAT, "caption": bale_caption}, files=files, timeout=30)
        print(f"Bale status: {res_bale.status_code}")
    except Exception as e:
        print(f"Bale exception: {e}")

    return True


if __name__ == "__main__":
    iran_tz = pytz.timezone("Asia/Tehran")
    now_iran = datetime.datetime.now(iran_tz)
    now_ts = time.time()
    jalali_today, current_jy = gregorian_to_jalali(now_iran.year, now_iran.month, now_iran.day)
    print(f"اجرا در تاریخ: {jalali_today} ساعت {now_iran.strftime('%H:%M:%S')}")

    state = load_state()
    rss_items = collect_rss_candidates(state, current_jy)
    tg_items = collect_telegram_candidates(state, current_jy)
    print(f"گزارش جستجو -> سایت‌ها: {len(rss_items)} خبر | کانال‌های تلگرام: {len(tg_items)} خبر")

    all_candidates = tg_items + rss_items
    # مرتب‌سازی بر اساس امتیاز ارزشی (نه شانس و تصادف)
    all_candidates.sort(key=lambda x: x["score"], reverse=True)

    if not all_candidates:
        print("هیچ خبر جدیدی مطابق فیلترها یافت نشد.")
        exit(0)

    is_active_hours = (7 <= now_iran.hour <= 22)
    hours_since_last_regular = (now_ts - state["last_regular_post_ts"]) / 3600.0
    mins_since_last_urgent = (now_ts - state["last_urgent_post_ts"]) / 60.0
    can_post_regular = is_active_hours and (hours_since_last_regular >= 2.0)
    can_post_urgent = (mins_since_last_urgent >= 45.0)

    for item in all_candidates[:15]:
        if item["urgent"]:
            if not can_post_urgent:
                print(f"خبر فوری در صف انتظار ضداسپام ({mins_since_last_urgent:.0f} دقیقه از آخرین خبر فوری).")
                continue
        else:
            if not can_post_regular:
                print(f"خبر عادی در صف انتظار است (فاصله از پست قبلی: {hours_since_last_regular:.1f} ساعت).")
                continue

        media_bytes = download_media(item["media_url"])
        if not media_bytes:
            continue

        caption = call_gemini_editor(item["text"], item["urgent"], item["category"], jalali_today)
        if not caption:
            continue

        if "REJECT_AD" in caption or len(caption) < 60:
            state["hashes"].append(item["fingerprint"])
            save_state(state)
            print(f"خبر از {item['source']} (امتیاز {item['score']}) توسط سردبیر رد شد.")
            continue

        if publish_post(caption, item["media_type"], media_bytes):
            state["hashes"].append(item["fingerprint"])
            state["recent_texts"].append(to_word_bag(item["text"]))
            state["last_category"] = item["category"]
            if item["urgent"]:
                state["last_urgent_post_ts"] = now_ts
            else:
                state["last_regular_post_ts"] = now_ts
            save_state(state)
            print(f"انتشار موفق | دسته: {item['category']} | نوع: {'فوری' if item['urgent'] else 'عادی'} | امتیاز: {item['score']} | منبع: {item['source']}")
            break
