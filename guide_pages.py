# -*- coding: utf-8 -*-
"""صفحات الأجهزة الثابتة — نسخة يقرأها محرك البحث.

المعالج في index.html يبني خطواته بالجافاسكربت، فلا يرى جوجل منها شيئًا.
هذه الوحدة تُصيّر الخطوات نفسها HTML كاملًا على السيرفر، صفحةً لكل جهاز،
من المصدر ذاته (static/guide-data.json) فلا يقع انحراف بين الاثنين.

بعد أي تعديل على خطوات المعالج في index.html شغّل:
    node tools/sync_guide_data.js
"""
import html as _html
import json
import os
import re

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# عنوان الموقع العام الذي تُبنى عليه كل canonical وhreflang والخريطة وIndexNow: يُضبط بـ XM_SITE_URL عند الانتقال (دومين، أو دومين + مجلد
# مثل https://ssouq.com/guide) — بلا شرطةٍ أخيرة. الافتراضي هو الحالي فلا يتغيّر شيء ما لم يُضبط. التفصيل في docs/site-migration.md.
SITE = (os.environ.get("XM_SITE_URL") or "https://guide.ssouq.com").strip().rstrip("/")
SITE_NETLOC = SITE.split("//", 1)[-1].split("/", 1)[0]       # المضيف وحده (بلا مجلد): لـ IndexNow والعرض
STORE = "https://ssouq.com"
UTM = "?utm_source=guide.ssouq.com&utm_medium=referral&utm_campaign=guide"

# روابط المتجر القانونية — مُتحقَّق منها على المتجر الحيّ (رأس canonical).
# لا تكتب رابطًا هنا دون التأكد من أنه هو الرابط القانوني للمنتج.
PRODUCTS = {
    "p1112367445": ("اشتراك IPTV لمدة 30 شهر", "اشتراك-iptv-30-شهر"),
    "p159938107":  ("اشتراك IPTV لمدة 15 شهر لجهازين", "اشتراك-iptv-smarters-15-شهر"),
    "p1859503976": ("اشتراك IPTV لسامسونج و LG لمدة 12 شهر", "اشتراك-iptv-سامسونج-ال-جي-webos-12-شهر"),
    "p2067729417": ("اشتراك IPTV لسامسونج و LG لمدة 6 أشهر", "اشتراك-iptv-لشاشات-سامسونج-و-lg-لمدة-6-أشهر"),
    "p1205321184": ("اشتراك IPTV لمدة 6 أشهر لأندرويد والآيفون", "اشتراك-iptv-لمدة-6-أشهر-جميع-الأجهزة"),
    "p971439862":  ("اشتراك سمارت لمدة سنة", "اشتراك-سمارت-سنه"),
    "p153695876":  ("اشتراك فالكون IPTV لمدة 3 أشهر", "اشتراك-فالكون-iptv-لمدة-3-أشهر-falcon-tv-pro"),
    "p254278482":  ("اشتراك IPTV Smarters Pro لمدة سنة", "اشتراك-iptv-smarters-pro-لمدة-سنة"),
    "p479880741":  ("اشتراك فالكون IPTV لمدة 15 شهر", "اشتراك-فالكون-iptv-لمدة-15-شهر-falcon-tv-pro"),
    "p1255598475": ("اشتراك IPTV لمدة 12 شهر للمسلسلات والأفلام", "اشتراك-iptv-12-شهر-مسلسلات-وافلام"),
    "p1437186781": ("اشتراك IPTV للمباريات والرياضة لمدة سنة", "اشتراك-iptv-للمباريات-والرياضة-لمدة-سنة"),
}

# مقال المقارنة على المتجر — هو المرجع في الأسعار والتفصيل، وهذه الصفحة تحيل إليه
# بدل أن تعيد نصّه: نسختان من محتوى واحد تتنافسان في الفهرسة بدل أن تتعاضدا.
BLOG_COMPARE = STORE + "/blog/best-iptv-subscription-saudi-2026/a-1690707696"

# صفحة لكل جهاز: العنوان والوصف مكتوبان لاستعلام بحث واحد واضح.
#
# و"/compare" ليست صفحة جهاز: تدخل PAGES لأن sitemap() وxm_lines.py يقرآن
# منها، فتُخدم وتدخل المخطط بلا سطر واحد يتغيّر عندهما — وتُميَّز بأن لا مفتاح
# device لها، فيفرّقها render().
PAGES = {
    "/compare": dict(
        compare=True,
        title="أي اشتراك IPTV يناسب جهازك؟ | مقارنة الباقات | سمارت سوق",
        desc="جدول يختار لك باقة IPTV حسب جهازك: سامسونج و LG بنظام WebOS لها باقة خاصة، والأندرويد والآيفون لهما باقات أخرى. ومعه رابط التفعيل خطوة بخطوة لكل جهاز.",
        h1="أي اشتراك IPTV يناسب جهازك؟",
        intro="جهازك يحسم الاختيار قبل السعر. اختر صفّك من الجدول لتعرف باقتك، ثم افتح دليل التفعيل الخاص بجهازك. ولمقارنة الأسعار والمدد بالتفصيل، المقال الكامل على المتجر.",
    ),
    "/samsung-lg": dict(
        device="webos",
        title="طريقة تثبيت IPTV على شاشات سامسونج و LG و WebOS | سمارت سوق",
        desc="شرح تفعيل اشتراك IPTV على شاشات سامسونج و LG وكل شاشة تعمل بنظام WebOS، خطوة بخطوة عبر تطبيق 0Player أو Duplecast (دبل كاست)، بلا رسيفر ولا جهاز إضافي.",
        h1="طريقة تثبيت اشتراك IPTV على شاشات سامسونج و LG وشاشات WebOS",
        intro="شاشات سامسونج و LG لا تقبل تطبيقات أندرويد، فلها تطبيق 0Player المجاني من متجر الشاشة. وبديله: Duplecast (دبل كاست) من متجر الشاشة أيضًا، مجاني 15 يومًا ثم 3 دولارات للسنة، أو كود تفعيله من متجرنا بـ 16 ريال. والخطوات نفسها تصلح لأي شاشة تعمل بنظام WebOS من علامة أخرى. اختر أحد التطبيقين واتبع خطواته بالترتيب، ولا تحتاج رسيفر ولا أي جهاز إضافي.",
        products=["p2067729417", "p1859503976"],
    ),
    "/vidaa": dict(
        device="vidaa",
        title="طريقة تشغيل IPTV على شاشات هايسنس و VIDAA OS بتطبيق Duplecast | سمارت سوق",
        desc="شرح تشغيل اشتراك IPTV على شاشات هايسنس وكل شاشة بنظام VIDAA OS خطوة بخطوة عبر تطبيق Duplecast (دبل كاست) ببيانات اشتراكك.",
        h1="طريقة تشغيل اشتراك IPTV على شاشات هايسنس و VIDAA OS",
        intro="شاشات VIDAA لا تقبل تطبيقات أندرويد، وفي متجرها تطبيق Duplecast (دبل كاست)، تُدخل فيه بياناتك من الجوال، مجاني 15 يومًا ثم 3 دولارات للسنة أو كود تفعيله من متجرنا بـ 16 ريال. ويعمل لاشتراكات سمارت وفالكون وكاسبر. تحتاج الشاشة وجوالك معًا، واتبع الخطوات بالترتيب.",
        # باقات سامسونج و LG نفسها: هي ما يرشّحه المتجر لشاشات Vidaa في صفحات منتجاته
        products=["p2067729417", "p1859503976"],
    ),
    "/iphone": dict(
        device="ios",
        title="طريقة تشغيل اشتراك IPTV على الآيفون والآيباد | سمارت سوق",
        desc="شرح تفعيل اشتراك IPTV على الآيفون والآيباد خطوة بخطوة عبر تطبيق VAR Player من متجر آبل، مع إدخال بيانات الاشتراك وتشغيل القنوات.",
        h1="طريقة تشغيل اشتراك IPTV على الآيفون والآيباد",
        intro="التشغيل على أجهزة آبل لا يحتاج أكثر من تطبيق واحد من المتجر الرسمي وبيانات اشتراكك. اتبع الخطوات بالترتيب.",
        products=["p1205321184", "p1112367445"],
    ),
    "/android": dict(
        device="android",
        title="طريقة تثبيت IPTV على جوال أندرويد | NEXT+ و Smarters | سمارت سوق",
        desc="شرح تفعيل اشتراك IPTV على جوالات أندرويد خطوة بخطوة، عبر تطبيق NEXT+ من جوجل بلاي أو IPTV Smarters Pro بالتحميل المباشر.",
        h1="طريقة تثبيت اشتراك IPTV على جوال أندرويد",
        intro="أمامك طريقان على الأندرويد: تطبيق NEXT+ من جوجل بلاي وهو الأسهل، أو IPTV Smarters Pro بتحميل مباشر. اختر واحدًا واتبع خطواته.",
        products=["p1205321184", "p1112367445"],
    ),
    "/android-tv": dict(
        device="tv",
        title="طريقة تثبيت IPTV على شاشات وبوكسات أندرويد | سمارت سوق",
        desc="شرح تثبيت اشتراك IPTV على شاشات وبوكسات أندرويد مثل TCL و Dansat خطوة بخطوة: أداة Downloader وموافقة الشاشة على تثبيت التطبيقات، ثم تطبيق MR7 TV أو IPTV Smarters Pro.",
        h1="طريقة تثبيت اشتراك IPTV على شاشات وبوكسات أندرويد",
        intro="شاشات أندرويد مثل TCL و Dansat وأي بوكس أندرويد تقبل التطبيقين، وكلاهما يُثبَّت بأداة Downloader بكوده. وأول مرة تطلب الشاشة موافقتك على Downloader: رسالة أمان تضغط فيها «الإعدادات» ثم تفعّله، مرة واحدة فقط. تطبيق MR7 TV أسهل لأن دخوله مباشر، و IPTV Smarters Pro تُدخل فيه رابط الهوست مع اسم المستخدم وكلمة المرور.",
        products=["p1112367445", "p159938107"],
    ),
    "/windows": dict(
        device="windows",
        title="طريقة تشغيل اشتراك IPTV على كمبيوتر ويندوز | سمارت سوق",
        desc="شرح تشغيل اشتراك IPTV على كمبيوتر ويندوز خطوة بخطوة عبر برنامج IPTV Smarters Pro أو برنامج IPTVnator المجاني، من التحميل حتى إدخال بيانات الاشتراك.",
        h1="طريقة تشغيل اشتراك IPTV على كمبيوتر ويندوز",
        intro="أمامك برنامجان على ويندوز: IPTV Smarters Pro بنسخته المكتبية، أو IPTVnator المجاني مفتوح المصدر بملف تثبيت واحد. اختر واحدًا واتبع خطواته.",
        products=["p1112367445", "p971439862"],
    ),
    "/mac": dict(
        device="mac",
        title="طريقة تشغيل اشتراك IPTV على ماك MacBook و iMac | سمارت سوق",
        desc="شرح تشغيل اشتراك IPTV على أجهزة ماك خطوة بخطوة عبر IPTV Smarters Pro، مع تجاوز رسالة حماية macOS وإدخال بيانات الاشتراك.",
        h1="طريقة تشغيل اشتراك IPTV على أجهزة ماك",
        intro="على الماك تحتاج خطوة إضافية لتجاوز حماية macOS عند أول تشغيل. الخطوات كاملة بالترتيب.",
        products=["p1112367445", "p971439862"],
    ),
    "/carplay": dict(
        device="carplay",
        title="طريقة تشغيل IPTV على شاشة السيارة CarPlay | تطبيق rPlay TV | سمارت سوق",
        desc="شرح تشغيل اشتراك IPTV على شاشة السيارة عبر Apple CarPlay خطوة بخطوة بتطبيق rPlay TV المجاني من متجر آبل: تحميله على الآيفون، إدخال بيانات Xtream Codes، ثم فتحه من شاشة السيارة.",
        h1="طريقة تشغيل اشتراك IPTV على شاشة السيارة (CarPlay)",
        intro="لا تحتاج جهازًا إضافيًا في السيارة: التطبيق على الآيفون، والبيانات تُدخل مرة واحدة، ثم يظهر rPlay TV على شاشة السيارة كلما وصلت جوالك بها. وشاشة السيارة تشغّل قنوات البث المباشر فقط، أما الأفلام والمسلسلات فتشاهدها على الجوال أو على الشاشة بالاشتراك نفسه. اتبع الخطوات بالترتيب.",
        products=["p1205321184", "p1112367445"],
    ),
}


def _data():
    with open(os.path.join(BASE_DIR, "static", "guide-data.json"), encoding="utf-8") as f:
        return json.load(f)


def _style():
    """نأخذ أنماط المعالج نفسها فيخرج الشكل واحدًا بلا نسخ ثانٍ من الـ CSS."""
    with open(os.path.join(BASE_DIR, "index.html"), encoding="utf-8") as f:
        m = re.search(r"<style[^>]*>(.*?)</style>", f.read(), re.S)
    return m.group(1) if m else ""


def _esc(s):
    return _html.escape(s or "", quote=True)


def _product_link(pid):
    name, slug = PRODUCTS[pid]
    return f'<a class="link" href="{STORE}/{slug}/{pid}{UTM}">{_esc(name)}</a>'


def _steps_html(dev):
    """يبني الخطوات: قسم لكل تطبيق، وعنوان h2 لكل خطوة، وصورة بنصّ بديل."""
    out, n = [], 0
    groups = ([(None, dev["steps"])] if "steps" in dev
              else [(o, dev["variants"][o["key"]]) for o in dev["choose"]["options"]
                    if o["key"] in dev["variants"]])
    for opt, steps in groups:
        if opt:
            out.append(f'<h2 class="app">تطبيق {_esc(opt["label"])}'
                       f'<small> — {_esc(opt["sub"])}</small></h2>')
        for s in steps:
            n += 1
            out.append('<section class="card step">')
            # خطوتا الطريقتين بعد التفرّع تحملان رقمًا واحدًا (num) كما في المعالج
            out.append(f'<h3>الخطوة {s.get("num", n)} — {_esc(s["title"])}</h3>')
            if s.get("img"):
                out.append(f'<img src="{_esc(s["img"])}" alt="{_esc(s["title"])}" loading="lazy">')
            out.append(s.get("html", ""))
            out.append("</section>")
        n = 0
    return "\n".join(out)


def render(path):
    """يُرجع الصفحة كاملة بايتات، أو None إن لم يكن المسار من PAGES."""
    meta = PAGES.get(path)
    if not meta:
        return None
    if meta.get("compare"):
        return _render_compare(path, meta)
    dev = _data()[meta["device"]]
    url = SITE + path

    crumbs = {
        "@context": "https://schema.org", "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "دليل التفعيل", "item": SITE + "/"},
            {"@type": "ListItem", "position": 2, "name": meta["h1"], "item": url},
        ],
    }
    plans = " · ".join(_product_link(p) for p in meta["products"])
    others = "".join(
        f'<li><a class="link" href="{p}">{_esc(m["h1"])}</a></li>'
        for p, m in PAGES.items() if p != path)

    doc = f"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(meta["title"])}</title>
<meta name="description" content="{_esc(meta["desc"])}">
<meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1">
<link rel="canonical" href="{url}">
<link rel="alternate" hreflang="ar" href="{url}">
<link rel="alternate" hreflang="x-default" href="{url}">
<meta property="og:type" content="article">
<meta property="og:locale" content="ar_SA">
<meta property="og:site_name" content="سمارت سوق">
<meta property="og:title" content="{_esc(meta["title"])}">
<meta property="og:description" content="{_esc(meta["desc"])}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{SITE}/static/og-image.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<link rel="icon" href="/favicon.ico">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<script type="application/ld+json">{json.dumps(crumbs, ensure_ascii=False)}</script>
<style>{_style()}
.app{{margin:28px 0 12px;font-size:20px}}.app small{{font-weight:400;opacity:.7}}
.step h3{{margin:0 0 10px;font-size:18px}}
nav.crumb{{font-size:14px;opacity:.75;margin:0 0 14px}}
ul.more{{margin:8px 0 0;padding-inline-start:20px;line-height:2}}
</style>
</head>
<body>
<main id="view">
<nav class="crumb"><a class="link" href="/">دليل التفعيل</a> ← {_esc(dev["name"])}</nav>
<h1>{_esc(meta["h1"])}</h1>
<p class="sub">{_esc(meta["intro"])}</p>
{_steps_html(dev)}
<section class="card">
<h2>الباقة المناسبة لهذا الجهاز</h2>
<p>{plans}</p>
<p class="sub">أو تصفّح <a class="link" href="{STORE}/الاشتراكات-الرقمية/c993357185{UTM}">كل اشتراكات IPTV</a> في متجر سمارت سوق.</p>
</section>
<section class="card">
<h2>أجهزة أخرى</h2>
<ul class="more">{others}</ul>
<p class="sub"><a class="link" href="/">أو افتح المعالج التفاعلي</a> واختر جهازك خطوة بخطوة.</p>
</section>
</main>
<script>
/* أزرار النسخ في هذه الصفحات الثابتة — الوسم نفسه الذي يبنيه COPY في المعالج،
   فلو بقيت بلا سكربت لكان الزر يَعِد بنسخ لا يحدث. */
document.addEventListener("click", function (e) {{
  var b = e.target.closest("[data-copy]"); if (!b) return;
  if (navigator.clipboard) navigator.clipboard.writeText(b.dataset.copy).catch(function () {{}});
  var em = b.querySelector("em"); b.classList.add("done");
  if (em) {{ em.textContent = "تم النسخ"; setTimeout(function () {{ em.textContent = "نسخ"; b.classList.remove("done"); }}, 1800); }}
}});
</script>
</body>
</html>"""
    return doc.encode("utf-8")


# صفوف جدول المقارنة: الجهاز، وسببه، والباقات، وصفحة التفعيل التي تليه.
# مرتّبة بما يقع فيه الخطأ أكثر أولًا — WebOS هو أكثر سبب لطلبات الاسترجاع.
COMPARE_ROWS = [
    ("سامسونج أو LG", "نظام WebOS / Tizen لا يشغّل IPTV Smarters Pro",
     ["p1859503976", "p2067729417"], "/samsung-lg"),
    ("هايسنس أو VIDAA", "باقات سامسونج و LG نفسها، بتطبيق Duplecast من متجر VIDAA",
     ["p1859503976", "p2067729417"], "/vidaa"),
    ("شاشة أو بوكس أندرويد", "TCL و Dansat وأي بوكس أندرويد",
     ["p971439862", "p1112367445"], "/android-tv"),
    ("آيفون أو آيباد", "عبر تطبيق VAR Player من متجر آبل",
     ["p254278482", "p1205321184"], "/iphone"),
    ("جوال أندرويد", "عبر NEXT+ أو IPTV Smarters Pro",
     ["p254278482", "p1205321184"], "/android"),
    ("سيارة بنظام CarPlay", "عبر تطبيق rPlay TV على الآيفون",
     ["p254278482", "p1205321184"], "/carplay"),
    ("أكثر من جهاز في البيت", "الباقة العادية لجهاز واحد في الوقت نفسه",
     ["p159938107"], "/android-tv"),
]

# ما يُشاهَد أكثر — بُعد ثانٍ بعد الجهاز، ولا يُغني عنه.
COMPARE_CONTENT = [
    ("مباريات ورياضة", ["p479880741", "p153695876"]),
    ("مسلسلات وأفلام مترجمة", ["p1255598475", "p1437186781"]),
    ("كل شيء بأوفر سعر", ["p1112367445"]),
]

# الأسئلة التي تُسأل قبل الشراء. تخرج مرتين من هذا المصدر الواحد: نصًّا يقرؤه
# الزائر، وFAQPage يقرؤه محرك البحث — فلا ينحرف أحدهما عن الآخر.
COMPARE_FAQ = [
    ("هل الاشتراك يصلني فورًا؟",
     "نعم. جميع اشتراكات سمارت سوق رقمية وتصل بياناتها مباشرة بعد إتمام الدفع، "
     "بلا شحن ولا انتظار. والدفع متاح بمدى وفيزا وApple Pay وSTC Pay."),
    ("شاشتي سامسونج — أي باقة أشتري؟",
     "باقة شاشات سامسونج و LG حصرًا. الباقات الأخرى مبنية على تطبيق IPTV Smarters Pro "
     "وهو لا يعمل على نظام WebOS / Tizen، وتُفعَّل الباقة المخصصة على الشاشة مباشرة "
     "بلا رسيفر ولا جهاز إضافي."),
    ("هل أستطيع تشغيله على أكثر من جهاز؟",
     "الباقات العادية تعمل على جهاز واحد في الوقت نفسه. ولتشغيل جهازين اختر باقة "
     "الجهازين، وهي أوفر من شراء اشتراكين منفصلين."),
    ("ما الفرق بين فالكون و IPTV Smarters Pro؟",
     "فالكون مخصص للبث المباشر والمباريات واستقراره في أوقات الذروة أعلى، ولهذا سعره أعلى. "
     "وسمارترز برو يعطي مكتبة أفلام ومسلسلات مترجمة أكبر بسعر أقل."),
    ("اشتريتُ الباقة — كيف أفعّلها؟",
     "افتح صفحة جهازك في دليل التفعيل واتبع الخطوات بالصور. ولكل جهاز صفحته: "
     "سامسونج و LG، وهايسنس و VIDAA، وشاشات وبوكسات أندرويد، والآيفون، وجوال أندرويد، "
     "وويندوز، وماك، وشاشة السيارة CarPlay."),
]


def _render_compare(path, meta):
    """صفحة المقارنة: تختار الباقة بالجهاز، ثم تُسلّم الزائر إلى دليل تفعيله.

    لا تعيد نصّ مقال المتجر — تحيل إليه. الغرض ألا تتنافس صفحتان على استعلام
    واحد: المقال يقارن الأسعار، وهذه تربط الجهاز بباقته وبخطوات تفعيله.
    """
    url = SITE + path

    crumbs = {
        "@context": "https://schema.org", "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "دليل التفعيل", "item": SITE + "/"},
            {"@type": "ListItem", "position": 2, "name": meta["h1"], "item": url},
        ],
    }
    faq = {
        "@context": "https://schema.org", "@type": "FAQPage",
        "mainEntity": [
            {"@type": "Question", "name": q,
             "acceptedAnswer": {"@type": "Answer", "text": a}}
            for q, a in COMPARE_FAQ
        ],
    }

    rows = "".join(
        f'<tr><td><strong>{_esc(dev)}</strong><br><small>{_esc(why)}</small></td>'
        f'<td>{" · ".join(_product_link(p) for p in prods)}</td>'
        f'<td class="go"><a class="link" href="{guide}">خطوات التفعيل</a></td></tr>'
        for dev, why, prods, guide in COMPARE_ROWS)

    content = "".join(
        f'<tr><td><strong>{_esc(kind)}</strong></td>'
        f'<td>{" · ".join(_product_link(p) for p in prods)}</td></tr>'
        for kind, prods in COMPARE_CONTENT)

    faq_html = "".join(
        f'<h3>{_esc(q)}</h3><p>{_esc(a)}</p>' for q, a in COMPARE_FAQ)

    doc = f"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(meta["title"])}</title>
<meta name="description" content="{_esc(meta["desc"])}">
<meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1">
<link rel="canonical" href="{url}">
<link rel="alternate" hreflang="ar" href="{url}">
<link rel="alternate" hreflang="x-default" href="{url}">
<meta property="og:type" content="article">
<meta property="og:locale" content="ar_SA">
<meta property="og:site_name" content="سمارت سوق">
<meta property="og:title" content="{_esc(meta["title"])}">
<meta property="og:description" content="{_esc(meta["desc"])}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{SITE}/static/og-image.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<link rel="icon" href="/favicon.ico">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<script type="application/ld+json">{json.dumps(crumbs, ensure_ascii=False)}</script>
<script type="application/ld+json">{json.dumps(faq, ensure_ascii=False)}</script>
<style>{_style()}
nav.crumb{{font-size:14px;opacity:.75;margin:0 0 14px}}
table.cmp{{width:100%;border-collapse:collapse;margin:6px 0 2px}}
table.cmp th,table.cmp td{{padding:10px;border:1px solid rgba(128,128,128,.35);text-align:start;vertical-align:top}}
table.cmp small{{opacity:.7}}
table.cmp td.go{{white-space:nowrap}}
.wrap{{overflow-x:auto}}
.faq h3{{margin:18px 0 6px;font-size:17px}}
.faq p{{margin:0}}
</style>
</head>
<body>
<main id="view">
<nav class="crumb"><a class="link" href="/">دليل التفعيل</a> ← مقارنة الباقات</nav>
<h1>{_esc(meta["h1"])}</h1>
<p class="sub">{_esc(meta["intro"])}</p>

<section class="card">
<h2>ابدأ من جهازك</h2>
<div class="wrap"><table class="cmp">
<thead><tr><th>جهازك</th><th>الباقة المناسبة</th><th>بعد الشراء</th></tr></thead>
<tbody>{rows}</tbody>
</table></div>
</section>

<section class="card">
<h2>ثم: ماذا تشاهد أكثر؟</h2>
<div class="wrap"><table class="cmp">
<thead><tr><th>ما تشاهده</th><th>الباقة</th></tr></thead>
<tbody>{content}</tbody>
</table></div>
</section>

<section class="card">
<h2>مقارنة الأسعار والمدد بالتفصيل</h2>
<p>هذه الصفحة تربط الجهاز بباقته. ولمقارنة الأسعار والمدد والفرق بين فالكون
وسمارترز برو بالتفصيل، المقال الكامل على المتجر:</p>
<p><a class="link" href="{BLOG_COMPARE}{UTM}">أفضل اشتراك IPTV في السعودية — دليل المقارنة</a></p>
<p class="sub">أو تصفّح <a class="link" href="{STORE}/الاشتراكات-الرقمية/c993357185{UTM}">كل اشتراكات IPTV</a> في متجر سمارت سوق.</p>
</section>

<section class="card faq">
<h2>أسئلة قبل الشراء</h2>
{faq_html}
</section>

<section class="card">
<h2>أدلة التفعيل لكل جهاز</h2>
<ul class="more">{"".join(f'<li><a class="link" href="{p}">{_esc(m["h1"])}</a></li>' for p, m in PAGES.items() if not m.get("compare"))}</ul>
<p class="sub"><a class="link" href="/">أو افتح المعالج التفاعلي</a> واختر جهازك خطوة بخطوة.</p>
</section>
</main>
</body>
</html>"""
    return doc.encode("utf-8")


_URLSET_OPEN = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
                'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n')
SITEMAP_SINGLE_MAX = int(os.environ.get("XM_SITEMAP_SINGLE_MAX", "40000"))   # حتى هذا العدد تبقى خريطةً واحدة؛ فوقه تصير فهرسًا (حدّ Google 50 ألف رابط أو 50 ميجابايت للملف)
SITEMAP_PART_MAX = 40000                                                      # أقصى روابط في الخريطة الفرعية الواحدة


def _sitemap_rows(extra=()):
    """صفوف الخريطة ← [(المسار، XML السطر)]: الرئيسية ثم PAGES ثم `extra` (المسار، changefreq، priority)."""
    import datetime
    today = datetime.date.today().isoformat()
    rows = [("/", '  <url>\n    <loc>%s/</loc>\n    <lastmod>%s</lastmod>'
             '\n    <changefreq>weekly</changefreq>\n    <priority>1.0</priority>'
             '\n    <image:image><image:loc>%s/static/og-image.png</image:loc>'
             '<image:title>تفعيل الاشتراك خطوة بخطوة | سمارت سوق</image:title></image:image>'
             '\n  </url>' % (SITE, today, SITE))]
    for path in PAGES:
        rows.append((path, '  <url>\n    <loc>%s%s</loc>\n    <lastmod>%s</lastmod>'
                     '\n    <changefreq>monthly</changefreq>\n    <priority>0.8</priority>\n  </url>' % (SITE, path, today)))
    for path, freq, prio in extra:
        # صفحات المحتوى (كيانات/قوائم/مواسم) لا تملك تاريخ تعديلٍ حقيقي للمحتوى (updated_at يتحرّك مع كل إثراء): لا lastmod بدل تاريخٍ مضلِّل
        lm = "" if "/content/" in path else "\n    <lastmod>%s</lastmod>" % today
        rows.append((path, '  <url>\n    <loc>%s%s</loc>%s'
                     '\n    <changefreq>%s</changefreq>\n    <priority>%s</priority>\n  </url>' % (SITE, path, lm, freq, prio)))
    return rows


def _urlset(rows):
    return (_URLSET_OPEN + "\n".join(r for _, r in rows) + "\n</urlset>\n").encode("utf-8")


def sitemap(extra=()):
    """خريطة الموقع مبنيّة من PAGES نفسها، فلا تتخلّف عنها عند إضافة صفحة.
    و`extra` صفحاتٌ من وحدات أخرى: (المسار، changefreq، priority) — كصفحات
    ترتيب الدوريات في league.SITEMAP. كلّها في ملفٍّ واحد (تستعمله بوابات النشر)؛ العرض العام يمرّ بـ sitemap_public."""
    return _urlset(_sitemap_rows(extra))


def _sitemap_group(path):
    """القسم واللغة لمسارٍ: series/movies بلغتهما، وغيرها static."""
    lang = "en" if path.startswith("/en/") else "ar"
    for kind in ("series", "movies"):
        if f"/content/{kind}/" in path:
            return f"{kind}-{lang}"
    return "static"


def sitemap_parts(extra=()):
    """None ما دام العدد ≤ SITEMAP_SINGLE_MAX (خريطةٌ واحدة كما كانت)، وإلا {اسم الخريطة الفرعية: XML} مقسَّمةً بالقسم واللغة وبحدّ SITEMAP_PART_MAX للملف."""
    rows = _sitemap_rows(extra)
    if len(rows) <= SITEMAP_SINGLE_MAX:
        return None
    groups = {}
    for r in rows:
        groups.setdefault(_sitemap_group(r[0]), []).append(r)
    out = {}
    for g, rs in sorted(groups.items()):
        for n in range(0, len(rs), SITEMAP_PART_MAX):
            k = n // SITEMAP_PART_MAX + 1
            out[f"sitemap-{g}{'' if k == 1 else '-%d' % k}.xml"] = _urlset(rs[n:n + SITEMAP_PART_MAX])
    return out


def sitemap_index(names):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(f"  <sitemap><loc>{SITE}/{n}</loc></sitemap>" for n in names) + "\n</sitemapindex>\n").encode("utf-8")


CONTENT_SITEMAP = "sitemap-content"


CONTENT_SITEMAP_EXTRAS = "sitemap-content-extras"
_AR_ENTITY_PAGE = re.compile(r"^/content/(?:series|movies)/[a-z0-9-]+/$")


def content_sitemap(entries, part=None, extras=False):
    """خريطة صفحات طبقة الكيانات وحدها (/sitemap-content.xml) لفهرس خريطة المتجر حين تُنقل إليه: بلا الرئيسية
    وصفحات الأجهزة (للمتجر صفحاته). خريطةٌ واحدة حتى SITEMAP_SINGLE_MAX رابط، وفوقها فهرسٌ بخرائط
    sitemap-content-<قسم>-<لغة>.xml ← bytes أو None (خريطةٌ فرعية غير موجودة).
    ‏extras=True (/sitemap-content-extras.xml): الخريطة نفسها **بلا صفحات المسلسلات والأفلام العربية** (يرسمها المتجر من قاعدته ويعلنها هو)،
    ويبقى ما سواها: الإنجليزية والمواسم والحلقات والأشخاص والقوائم والهبّات؛ وأسماء أجزائها sitemap-content-extras-<قسم>-<لغة>.xml."""
    rows = _sitemap_rows(entries)[1 + len(PAGES):]
    prefix = CONTENT_SITEMAP_EXTRAS if extras else CONTENT_SITEMAP
    if extras:
        rows = [r for r in rows if not _AR_ENTITY_PAGE.match(r[0])]
    if len(rows) <= SITEMAP_SINGLE_MAX:
        return _urlset(rows) if part is None else None
    groups, parts = {}, {}
    for r in rows:
        groups.setdefault(_sitemap_group(r[0]), []).append(r)
    for g, rs in sorted(groups.items()):
        for n in range(0, len(rs), SITEMAP_PART_MAX):
            k = n // SITEMAP_PART_MAX + 1
            parts[f"{prefix}-{g}{'' if k == 1 else '-%d' % k}.xml"] = _urlset(rs[n:n + SITEMAP_PART_MAX])
    return sitemap_index(parts) if part is None else parts.get(part)


def sitemap_public(extra=(), part=None):
    """ما يخدمه /sitemap.xml و/sitemap-<قسم>-<لغة>.xml ← bytes أو None (خريطةٌ فرعية غير موجودة).
    خريطةٌ واحدة حتى SITEMAP_SINGLE_MAX رابط، وفوقها فهرسٌ بخرائط فرعية — قبل بلوغ حدّ Google لا بعده."""
    parts = sitemap_parts(extra)
    if part is None:
        return sitemap(extra) if parts is None else sitemap_index(parts)
    return (parts or {}).get(part)


# ----- الشروحات على نطاق المتجر -----
# الدليل كله نُقل إلى المتجر (ssouq.com/guide …). حين يُضبط `XM_STORE_URL` (عنوان المتجر،
# مثل https://ssouq.com) تتحوّل صفحات الشروحات هنا إليه بـ 301، ويبقى على هذا النطاق
# ما ليس له مقابل هناك: مسابقة التوقّعات والبطولات، التجديد، إضافة Stremio، الواجهات
# (/api/…) التي يقرأ منها المتجر، الصور (/static و/content/…/img)، والخرائط.
# فارغًا (الافتراضي) لا يتغيّر شيء — يُضبط بعد أن يصير ssouq.com هو المتجر الجديد.
STORE_URL = os.environ.get("XM_STORE_URL", "").strip().rstrip("/")
# صفحات طبقة الكيانات (seo_pages: الأفلام والمسلسلات ومواسمها وحلقاتها، الأشخاص، التصنيفات، الأحدث، التركي والأنمي…)
# ترسمها هذه الخدمة وحدها، والمتجر يعرضها بوسيطٍ يمرّر مساراتها إلى هنا بالترويسة VIA_STORE فتُرسم كما هي.
# وتُنقل إليه حين يصير العنوان العام هو المتجر (XM_SITE_URL = XM_STORE_URL): عندها تتحوّل على هذا النطاق بـ 301
# إلى المسار نفسه في المتجر، وقبله تبقى هنا (لا تُحوَّل إلى صفحةٍ لا يرسمها المتجر).
CONTENT_MOVED = bool(STORE_URL) and SITE == STORE_URL
VIA_STORE = "X-Ssouq-Proxy"                      # يضعها وسيط المتجر (ssouq-store: src/lib/guide-proxy.ts) على كل طلبٍ يمرّره
_SEO_LAYER = re.compile(r"^(?:/en)?/content/(?:movies|series|people|companies|genres|countries|languages|year|latest|for-you|turkish|anime)(?:/|$)")
_ONE_SEGMENT = re.compile(r"^/(?:en/)?content(?:/[A-Za-z0-9_-]+)?$|^/watch(?:/[A-Za-z0-9_-]+)?$|^/standings(?:/[A-Za-z0-9_-]+)?$")


def store_path(path):
    """مسار صفحة الشروحات في المتجر، أو None إن بقيت هنا.
    الجزء بعد # (‏#activate/smart/webos) لا يصل الخادم؛ المتصفح يحمله مع التحويل وصفحة /guide في المتجر تفتحه."""
    p = path.rstrip("/") or "/"
    if p in ("/", "/index.html"):
        return "/guide"
    if p == "/compare":
        return "/choose"
    if p in PAGES:                                  # صفحات الأجهزة: /samsung-lg ← /guide/samsung-lg
        return "/guide" + p
    if p == "/report":
        return "/report"
    if _SEO_LAYER.match(path):                      # طبقة الكيانات: بمسارها كاملًا (الشرطة الأخيرة جزءٌ منه) حين تُنقل
        return path if CONTENT_MOVED else None
    if _ONE_SEGMENT.match(p):                       # المحتوى والمشاهدة والترتيب: بالمسار نفسه
        return p
    return None


def store_redirect(path, qs=""):
    """العنوان الكامل في المتجر لهذا الطلب، أو None (لا متجر مضبوط، أو الصفحة تبقى هنا)."""
    if not STORE_URL:
        return None
    to = store_path(path)
    return STORE_URL + to + qs if to else None


# ================= إيقاف guide.ssouq.com (قرار المالك 2026-12-26: «اي الغه كامل وحوّل الشروحات للمتجر عطله») =================
# على نطاق الدليل العام وحده (لا على admin.ssouq.com): الشروحات ← مقابلها في المتجر بـ 301 مباشر (قفزة واحدة)،
# وكل ما سواها 410 Gone (لا تحويل إلى الرئيسية)، ويبقى ما يعتمد عليه المشتركون والخدمات: إضافة Stremio المثبّتة وصورها،
# ويبهوك سلة، ورسائل واتساب المسابقة، وواجهات التجديد والبريد. يعمل افتراضيًا؛ XM_GUIDE_RETIRED=0 يعيد الدليل القديم
# (للاختبارات القديمة وللرجوع الطارئ مع إعادة تشغيل). كل هدف تحقّقنا أنه يرد 200 على المتجر الحيّ (لا تحويل).
RETIRED = os.environ.get("XM_GUIDE_RETIRED", "1").strip() != "0"
RETIRED_STORE = "https://ssouq.com"
# صور /static/<المسار> الموجودة في المتجر على /guide-media/<المسار> نفسه (فُحص كلٌّ منها 200 في 2026-12-26)؛ غيرها 410.
try:
    with open(os.path.join(BASE_DIR, "static", "store-media.json"), encoding="utf-8") as _f:
        RETIRED_MEDIA = frozenset(json.load(_f))
except (OSError, ValueError):
    RETIRED_MEDIA = frozenset()
# ما يبقى يعمل كما هو (أي طريقة طلب): Stremio وصوره (شعار الإضافة وخلفيتها وفيديو التنبيه)، والويبهوك وواجهات الخدمات.
RETIRED_KEEP = ("/stremio", "/api/stremio/", "/salla/webhook", "/api/contest/wa-inbound", "/api/renew/", "/api/mail/",
                "/static/icons/", "/static/stremio/", "/static/og-image.png")
_RETIRED_SAME = {"/report": "/report", "/renew": "/renew", "/compare": "/choose",
                 "/predict": "/predict", "/gulf-cup/predict": "/predict", "/nations-league/predict": "/predict",
                 "/favicon.ico": "/favicon.ico", "/apple-touch-icon.png": "/apple-touch-icon.png"}


def retired_kept(path):
    """مسارٌ يبقى يعمل على نطاق الدليل بعد إيقافه؟"""
    return any(path.startswith(k) if k.endswith("/") else (path == k or path.startswith(k + "/"))
               for k in RETIRED_KEEP)


def retired_route(path, method="GET"):
    """ما يُفعل بطلبٍ على نطاق الدليل بعد إيقافه ← None (يبقى كما كان)، أو "robots"، أو (301، المسار في المتجر)، أو (410، None)."""
    if retired_kept(path):
        return None
    if method not in ("GET", "HEAD"):
        return (410, None)
    if path == "/robots.txt":
        return "robots"
    p = path.rstrip("/") or "/"
    if p in ("/", "/index.html"):
        return (301, "/guide")
    if p in PAGES and not PAGES[p].get("compare"):    # صفحات الأجهزة: /samsung-lg ← /guide/samsung-lg
        return (301, "/guide" + p)
    if p in _RETIRED_SAME:
        return (301, _RETIRED_SAME[p])
    if path.startswith("/static/") and path[len("/static/"):] in RETIRED_MEDIA:
        return (301, "/guide-media/" + path[len("/static/"):])
    return (410, None)
