import os
import re
import io
import json
import time
import random
import hashlib
import datetime
import urllib.request
import pytz
import requests
import feedparser
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont
import arabic_reshaper
from bidi.algorithm import get_display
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

# کلمات کلیدی اخبار فوری که باید بدون معطلی منتشر شوند
URGENT_KEYWORDS = [
    "تعطیلی ادارات", "تعطیلی بانک", "تعطیلی مدارس", "ادارات تعطیل", "بانک ها تعطیل",
    "بانک‌ها تعطیل", "تغییر ساعت کاری", "ساعت کاری ادارات", "دورکاری ادارات",
    "فوری", "اطلاعیه مهم", "تمدید مهلت", "آخرین مهلت", "مهلت ارسال اظهارنامه",
    "قطعی سراسری", "محدودیت تراکنش", "سقف جدید ساتنا", "سقف جدید پایا"
]


def load_state():
    if not os.path.exists(STATE_FILE):
        return {"hashes": [], "last_regular_post_ts": 0}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if "hashes" not in data:
                data["hashes"] = []
            if "last_regular_post_ts" not in data:
                data["last_regular_post_ts"] = 0
            return data
    except Exception:
        return {"hashes": [], "last_regular_post_ts": 0}


def save_state(state):
    state["hashes"] = state["hashes"][-400:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def get_content_fingerprint(text):
    """ساخت اثر انگشت مقاوم در برابر تغییر ایموجی و تیترهای مشابه در کانال‌های مختلف"""
    normalized = re.sub(r'[^\w\u0600-\u06FF]', '', text)
    # استفاده از میانه متن تا تفاوت تیتر کانال‌های مختلف باعث تکرار نشود
    core = normalized[20:140] if len(normalized) > 60 else normalized
    return hashlib.md5(core.encode("utf-8")).hexdigest()


def clean_text(raw_text):
    text = re.sub(r'@[A-Za-z0-9_]+', '', raw_text)
    text = re.sub(r'https?://\S+', '', text)
    text = re.sub(r't\.me/\S+', '', text)
    text = re.sub(r'09\d{9}', '', text)
    text = re.sub(r'۰۹[۰-۹]{9}', '', text)
    # حذف امضاهای انتهایی خبرگزاری‌ها مثل /ایسنا یا /تسنیم
    text = re.sub(r'\s*/\s*(ایسنا|تسنیم|مهر|فارس|ایرنا|ایلنا|زومان|اکوایران|تجارت‌نیوز|کاماپرس)\s*$', '', text, flags=re.MULTILINE)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def is_urgent_news(text):
    return any(k in text for k in URGENT_KEYWORDS)


def is_relevant_and_clean(text):
    if len(text) < 55:
        return False

    # مسدودسازی اخبار سال‌های گذشته
    if any(y in text for y in ["۱۴۰۲", "1402", "۱۴۰۳", "1403", "۱۴۰۴", "1404"]) and "۱۴۰۵" not in text:
        return False

    # مسدودسازی تبلیغات دوره‌ها، همایش‌ها و آگهی‌های استخدامی
    strict_ads = [
        "ثبت نام دوره", "ثبت‌نام دوره", "کارگاه آموزشی", "وبینار آموزشی", "کد تخفیف",
        "ظرفیت محدود", "شهریه دوره", "پکیج آموزشی", "آگهی استخدام", "ارسال رزومه",
        "قرعه‌کشی", "قرعه کشی", "اسپانسر", "معرفی کتاب", "کد معرف", "رزرو مشاوره"
    ]
    if any(ad in text for ad in strict_ads):
        return False

    # سبد موضوعی جامع: مالیات + بیمه و قانون کار + بانک + اقتصاد و امور روزمره مردم
    valid_topics = [
        # تخصصی مالیات و بیمه
        "مالیات", "ارزش افزوده", "مودیان", "مؤدیان", "سامانه مودیان", "اظهارنامه",
        "بخشنامه", "تبصره ماده", "معافیت مالیاتی", "پایانه فروشگاهی", "جرایم مالیاتی",
        "صورتحساب الکترونیکی", "کارفرما", "کارگر", "حداقل دستمزد", "حقوق و دستمزد",
        "بیمه تامین اجتماعی", "حق بیمه", "دیوان عدالت", "دادنامه",
        # بانکی و مالی کسب‌وکارها
        "ساتنا", "پایا", "سامانه پل", "بانک مرکزی", "سقف تراکنش", "کف مبلغ",
        "حساب تجاری", "چک صیادی", "تسهیلات بانکی", "وام ازدواج", "وام فرزندآوری", "وام مسکن",
        # اقتصاد کلان و امور روزمره مردم
        "رشد اقتصادی", "تورم", "یارانه", "کالابرگ", "سهام عدالت", "قیمت خودرو",
        "ثبت نام خودرو", "تعطیلی ادارات", "تعطیلی بانک", "تعطیلی مدارس", "تغییر ساعت کاری",
        "اصناف", "اتاق اصناف", "تعرفه اینترنت", "قبض برق", "قبض گاز"
    ]
    return any(topic in text for topic in valid_topics)


def fetch_article_details(url, base_domain=""):
    """استخراج تصویر شاخص (og:image) و پاراگراف‌های کامل خبر از سایت"""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=14)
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
            if len(txt) > 45 and not any(x in txt for x in ["کلیه حقوق", "انتهای پیام", "اخبار مرتبط", "عضویت در کانال"]):
                paragraphs.append(txt)

        return img_url, "\n\n".join(paragraphs[:7])
    except Exception as e:
        print(f"Article fetch error ({url}): {e}")
        return None, ""


def collect_rss_candidates(state):
    candidates = []
    now_ts = time.time()
    feeds = [
        ("https://www.intamedia.ir/rss", "https://www.intamedia.ir", "intamedia.ir"),
        ("https://www.tejaratnews.com/feed", "https://www.tejaratnews.com", "tejaratnews.com"),
        ("https://kamapress.com/feed", "https://kamapress.com", "kamapress.com"),
        ("https://www.eghtesadonline.com/fa/rss/allnews", "https://www.eghtesadonline.com", "eghtesadonline.com")
    ]
    random.shuffle(feeds)

    for feed_url, domain, source_name in feeds:
        try:
            feed = feedparser.parse(feed_url)
            for entry in feed.entries[:10]:
                # بررسی تازگی خبر (حداکثر ۱۸ ساعت گذشته)
                if hasattr(entry, "published_parsed") and entry.published_parsed:
                    pub_ts = time.mktime(entry.published_parsed)
                    if (now_ts - pub_ts) > 18 * 3600:
                        continue

                title = clean_text(entry.title)
                summary = clean_text(BeautifulSoup(getattr(entry, "summary", ""), "html.parser").get_text(" "))
                preliminary_text = f"{title}\n{summary}"

                if not is_relevant_and_clean(preliminary_text):
                    continue

                fp = get_content_fingerprint(preliminary_text)
                if fp in state["hashes"]:
                    continue

                img_url, body_text = fetch_article_details(entry.link, domain)
                full_text = f"{title}\n{body_text if body_text else summary}".strip()

                candidates.append({
                    "text": full_text,
                    "media_type": "photo" if img_url else "card",
                    "media_url": img_url,
                    "fingerprint": fp,
                    "source": source_name,
                    "urgent": is_urgent_news(full_text)
                })
        except Exception as e:
            print(f"RSS error ({source_name}): {e}")
    return candidates


def collect_telegram_candidates(state):
    """استخراج دقیق متن، عکس و ویدیو از کانال‌های مرجع با BeautifulSoup"""
    channels = [
        "khabarfouri", "Econ_Fouri", "ecoiran_com", "eskannews_com",
        "taxpress", "rahbarhesab", "taxinformation"
    ]
    random.shuffle(channels)
    candidates = []
    now_utc = datetime.datetime.now(datetime.timezone.utc)

    for ch in channels:
        try:
            resp = requests.get(f"https://t.me/s/{ch}", headers=HEADERS, timeout=12)
            if resp.status_code != 200:
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            wraps = soup.select("div.tgme_widget_message_wrap")

            for wrap in reversed(wraps[-8:]):
                # بررسی تاریخ انتشار پیام (حداکثر ۱۸ ساعت اخیر)
                time_tag = wrap.select_one("time[datetime]")
                if time_tag and time_tag.get("datetime"):
                    try:
                        msg_dt = datetime.datetime.fromisoformat(time_tag["datetime"].replace("Z", "+00:00"))
                        if (now_utc - msg_dt).total_seconds() > 18 * 3600:
                            continue
                    except Exception:
                        pass

                text_div = wrap.select_one("div.tgme_widget_message_text")
                if not text_div:
                    continue

                # تبدیل <br> به خط جدید
                for br in text_div.find_all("br"):
                    br.replace_with("\n")
                raw_text = clean_text(text_div.get_text())

                if not is_relevant_and_clean(raw_text):
                    continue

                fp = get_content_fingerprint(raw_text)
                if fp in state["hashes"]:
                    continue

                # ۱. بررسی وجود ویدیو در پست
                media_type = "card"
                media_url = None
                video_tag = wrap.select_one("video.tgme_widget_message_video") or wrap.select_one("div.tgme_widget_message_video_wrap video")
                if video_tag and video_tag.get("src"):
                    v_src = video_tag["src"].strip()
                    media_url = ("https:" + v_src) if v_src.startswith("//") else v_src
                    media_type = "video"

                # ۲. بررسی وجود عکس در پست (در صورت نبود ویدیو)
                if not media_url:
                    photo_tag = wrap.select_one("a.tgme_widget_message_photo_wrap")
                    if photo_tag and photo_tag.get("style"):
                        style_match = re.search(r"background-image:url\(['\"]([^'\"]+)['\"]\)", photo_tag["style"])
                        if style_match:
                            p_src = style_match.group(1).strip()
                            if "emoji" not in p_src and not p_src.endswith(".svg"):
                                media_url = ("https:" + p_src) if p_src.startswith("//") else p_src
                                media_type = "photo"

                candidates.append({
                    "text": raw_text,
                    "media_type": media_type,
                    "media_url": media_url,
                    "fingerprint": fp,
                    "source": f"@{ch}",
                    "urgent": is_urgent_news(raw_text)
                })
        except Exception as e:
            print(f"Telegram scrape error (@{ch}): {e}")
    return candidates


def get_vazirmatn_font(size):
    font_path = "Vazirmatn-Bold.ttf"
    if not os.path.exists(font_path):
        url = "https://github.com/rastikerdar/vazirmatn/raw/master/fonts/ttf/Vazirmatn-Bold.ttf"
        urllib.request.urlretrieve(url, font_path)
    return ImageFont.truetype(font_path, size)


def create_news_cover_card(headline, is_urgent=False):
    """ساخت کارت گرافیکی مدرن و خلوت (فقط تیتر + نشان خبر) برای پست‌های فاقد عکس/ویدیو"""
    try:
        width, height = 1080, 1350
        # پس‌زمینه سرمه‌ای تیره سازمانی
        img = Image.new("RGB", (width, height), color=(15, 23, 42))
        draw = ImageDraw.Draw(img)

        # نوار گرافیکی کناری و بالایی با رنگ هویت بصری (#009999)
        accent_color = (220, 38, 38) if is_urgent else (0, 153, 153)
        draw.rectangle([(0, 0), (width, 28)], fill=accent_color)
        draw.rectangle([(width - 28, 0), (width, height)], fill=accent_color)

        # کادر داخلی ظریف
        draw.rounded_rectangle([(70, 90), (width - 90, height - 90)], radius=32, outline=(51, 65, 85), width=3)

        font_badge = get_vazirmatn_font(36)
        font_title = get_vazirmatn_font(62)
        font_footer = get_vazirmatn_font(34)

        # نشان بالای کارت
        badge_text = "🚨 خبر فوری و مهم" if is_urgent else "📌 اطلاعیه و خبر روز"
        badge_clean = re.sub(r'[^\w\s\u0600-\u06FF]', '', badge_text).strip()
        bidi_badge = get_display(arabic_reshaper.reshape(badge_clean))
        b_box = font_badge.getbbox(bidi_badge)
        b_w = b_box[2] - b_box[0]

        badge_bg = (253, 210, 0) if is_urgent else (0, 153, 153)
        badge_fg = (15, 23, 42) if is_urgent else (255, 255, 255)
        draw.rounded_rectangle([(width - 140 - b_w - 50, 150), (width - 140, 225)], radius=16, fill=badge_bg)
        draw.text((width - 140 - b_w - 25, 162), bidi_badge, font=font_badge, fill=badge_fg)

        # شکستن تیتر در مرکز کارت (حداکثر ۴ خط)
        words = headline.replace('\u200c', ' ').split()
        lines, curr = [], []
        max_w = width - 260
        for w in words:
            test = " ".join(curr + [w])
            bidi_test = get_display(arabic_reshaper.reshape(test))
            if font_title.getbbox(bidi_test)[2] <= max_w:
                curr.append(w)
            else:
                if curr:
                    lines.append(" ".join(curr))
                curr = [w]
        if curr:
            lines.append(" ".join(curr))

        lines = lines[:4]
        total_h = len(lines) * 105
        y_start = (height - total_h) // 2

        for line in lines:
            bidi_line = get_display(arabic_reshaper.reshape(line))
            lw = font_title.getbbox(bidi_line)[2]
            draw.text((width - 140 - lw, y_start), bidi_line, font=font_title, fill=(248, 250, 252))
            y_start += 105

        # خط جداکننده و آیدی برند در پایین کارت
        draw.line([(140, height - 210), (width - 140, height - 210)], fill=(51, 65, 85), width=2)
        footer_text = get_display(arabic_reshaper.reshape("مشاوره مالیاتی، بیمه و کسب‌وکار  |  @Eyvazicoach"))
        fw = font_footer.getbbox(footer_text)[2]
        draw.text(((width - fw) // 2, height - 175), footer_text, font=font_footer, fill=(148, 163, 184))

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        return buf.getvalue()
    except Exception as e:
        print(f"Card creation error: {e}")
        return None


def download_media(url, max_mb=20):
    if not url:
        return None
    try:
        res = requests.get(url, headers=HEADERS, timeout=25)
        if res.status_code == 200 and 4000 < len(res.content) < (max_mb * 1024 * 1024):
            return res.content
    except Exception as e:
        print(f"Media download error ({url}): {e}")
    return None


def call_gemini_editor(raw_text, is_urgent):
    urgency_note = "این خبر یک اطلاعیه فوری/روزمره است." if is_urgent else "این خبر تخصصی/اقتصادی است."
    prompt = f"""
تو سردبیر ارشد رسانه «EyvaziCoach» هستی (حوزه: آموزش مالیات، بیمه پرسنل، مسائل مالی کسب‌وکارها و اخبار مهم و روزمره مردم).
امروز در سال ۱۴۰۵ خورشیدی هستیم. {urgency_note}

متن خام ورودی:
---
{raw_text[:2800]}
---

مرحله ۱ - فیلتر کیفی:
اگر این متن تبلیغ دوره آموزشی، کارگاه، نرم‌افزار، آگهی استخدام، خبر بیات‌شده سال‌های قبل (۱۴۰۳ یا ۱۴۰۴) یا گزارش تشریفاتی بی‌فایده است، فقط بنویس: REJECT_AD

مرحله ۲ - نگارش خروجی (در صورت تایید):
خروجی باید دقیقاً دو بخش زیر را با جداکننده ---CAPTION--- داشته باشد:

---HEADLINE---
(یک تیتر کوتاه، کوبنده و خبری حداکثر ۸ کلمه‌ای بدون ایموجی و بدون سال‌های قدیمی برای چاپ روی کارت گرافیکی)

---CAPTION---
- **تمام جزئیات، مبالغ، درصدها، شماره بخشنامه‌ها و تاریخ‌های متن اصلی را حفظ کن و خبر را خلاصه نکن.**
- لحن را رسمی، روان و حرفه‌ای کن و نام خبرگزاری‌های مبدا (ایسنا، زومان، تسنیم و...) یا لینک‌های خارجی را حذف کن.
- برای خوانایی بالا، مبالغ یا بندهای کلیدی را با بولت‌پوینت (•) مرتب کن.
- خط اول کپشن: ایموجی مرتبط (🚨 برای خبر فوری و 📌 برای سایر اخبار) + تیتر بولد با تگ <b>تیتر</b>
- خط آخر کپشن: 🌐 @Eyvazicoach
- اکیداً از ستاره (*) استفاده نکن؛ برای بولد فقط از <b> و </b> استفاده کن.
"""
    for model_name in MODELS_PRIORITY:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt
            )
            if response and response.text:
                return response.text.strip()
        except Exception as e:
            print(f"Model {model_name} failed: {e}")
            continue
    return None


def split_caption_safely(caption, limit=980):
    """جلوگیری قطعی از خطای 400 تلگرام برای کپشن‌های بالای ۱۰۲۴ کاراکتر"""
    if len(caption) <= limit:
        return caption, None

    cut_pos = caption.rfind("\n", 0, limit)
    if cut_pos == -1:
        cut_pos = caption.rfind(" ", 0, limit)
    if cut_pos == -1:
        cut_pos = limit

    first_part = caption[:cut_pos].strip() + "\n\n⬇️ ادامه متن در پیام بعدی..."
    second_part = "📑 <b>ادامه خبر:</b>\n\n" + caption[cut_pos:].strip()
    return first_part, second_part


def publish_post(caption, media_type, media_bytes):
    first_caption, overflow_text = split_caption_safely(caption)
    tg_message_id = None

    # ۱. ارسال به تلگرام
    try:
        if media_type == "video" and media_bytes:
            url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendVideo"
            files = {"video": ("news.mp4", io.BytesIO(media_bytes), "video/mp4")}
            data = {"chat_id": TELEGRAM_CHAT, "caption": first_caption, "parse_mode": "HTML"}
            res = requests.post(url, data=data, files=files, timeout=45)
        else:
            url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
            files = {"photo": ("news.jpg", io.BytesIO(media_bytes), "image/jpeg")}
            data = {"chat_id": TELEGRAM_CHAT, "caption": first_caption, "parse_mode": "HTML"}
            res = requests.post(url, data=data, files=files, timeout=30)

        print(f"Telegram status: {res.status_code}")
        if res.status_code == 200:
            tg_message_id = res.json().get("result", {}).get("message_id")
            if overflow_text and tg_message_id:
                requests.post(
                    f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                    data={
                        "chat_id": TELEGRAM_CHAT,
                        "text": overflow_text,
                        "parse_mode": "HTML",
                        "reply_to_message_id": tg_message_id
                    },
                    timeout=15
                )
        else:
            print(f"Telegram error details: {res.text}")
            return False
    except Exception as e:
        print(f"Telegram exception: {e}")
        return False

    # ۲. ارسال هم‌زمان به پیام‌رسان بله
    try:
        bale_caption = re.sub(r'</?b>', '', caption)
        if media_type == "video" and media_bytes:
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
    print(f"اجرا در ساعت: {now_iran.strftime('%Y-%m-%d %H:%M:%S')}")

    state = load_state()

    # جمع‌آوری اخبار از سایت‌ها و کانال‌های تلگرامی
    all_candidates = collect_rss_candidates(state) + collect_telegram_candidates(state)

    # اولویت‌بندی: اخبار فوری (مثل تعطیلی ادارات) همیشه در صدر صف قرار می‌گیرند
    all_candidates.sort(key=lambda x: x["urgent"], reverse=True)

    if not all_candidates:
        print("هیچ خبر جدیدی یافت نشد.")
        exit(0)

    # بررسی پنجره زمانی انتشار عادی (ساعت ۸:۳۰ تا ۲۱:۳۰ و حداقل ۲.۵ ساعت فاصله بین پست‌های غیراضطراری)
    is_active_hours = (8 <= now_iran.hour <= 21)
    hours_since_last_regular = (now_ts - state["last_regular_post_ts"]) / 3600.0
    can_post_regular = is_active_hours and (hours_since_last_regular >= 2.5)

    for item in all_candidates[:6]:
        # اگر خبر فوری نیست و هنوز نوبت پست عادی نرسیده، صبر کن
        if not item["urgent"] and not can_post_regular:
            print(f"خبر عادی در صف انتظار است (فاصله از پست قبلی: {hours_since_last_regular:.1f} ساعت).")
            break

        ai_output = call_gemini_editor(item["text"], item["urgent"])
        if not ai_output:
            continue

        if "REJECT_AD" in ai_output or "---CAPTION---" not in ai_output:
            state["hashes"].append(item["fingerprint"])
            save_state(state)
            print(f"خبر از {item['source']} توسط سردبیر رد شد.")
            continue

        parts = ai_output.split("---CAPTION---")
        headline = parts[0].replace("---HEADLINE---", "").strip()
        caption = parts[1].strip()

        # آماده‌سازی رسانه (ویدیو، عکس اورجینال، یا کارت گرافیکی خبری)
        media_type = item["media_type"]
        media_bytes = None

        if media_type in ["video", "photo"] and item["media_url"]:
            media_bytes = download_media(item["media_url"])

        if not media_bytes:
            media_type = "photo"
            media_bytes = create_news_cover_card(headline, is_urgent=item["urgent"])

        if not media_bytes:
            continue

        if publish_post(caption, media_type, media_bytes):
            state["hashes"].append(item["fingerprint"])
            if not item["urgent"]:
                state["last_regular_post_ts"] = now_ts
            save_state(state)
            print(f"انتشار موفق ({'فوری' if item['urgent'] else 'عادی'} - {media_type}) از منبع {item['source']}")
            break
