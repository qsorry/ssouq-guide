#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Xtream-Masters — إنشاء يوزرات M3U Lines (متعدد الحسابات)
--------------------------------------------------------
التشغيل:
  python xm_lines.py web      ← يشغّل الصفحة على http://127.0.0.1:8080
  python xm_lines.py          ← وضع سطر الأوامر
  python xm_lines.py debug    ← يطبع رد get_packages الخام

الصفحة الرئيسية / دليل تفعيل عام، والأداة على نطاقها: https://admin.ssouq.com/
أول مرة تفتحه تضع كلمة مرور المدير، ثم من /accounts تضيف الحسابات
(لكل حساب: اسم دخول، كلمة مرور، رابط API، مفتاح API، هوست).
ولا وجود لها على الموقع العام: guide.ssouq.com/admin لا يفتح شيئًا (404).
البيانات تُحفظ في data/accounts.json. لا يحتاج أي مكتبات خارجية (Python 3.8+).
"""
import json, os, re, sys, secrets, datetime, base64, hmac, hashlib, threading, time, random
import io, zipfile, gzip
from urllib.parse import quote, urlencode, urlparse, urlunparse
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor

import copy

import guide_pages
import store_sitemap
import league
import tournament
import watch
import predict_page
import contest
import content
import content_page
import reports
import store_sync
import seo_build
import seo_scan
import seo_release
import seo_sources
import seo_search
import seo_db
import seo_pages
import seo_admin
import seo_guide
import seo_reco
import xm_web
import falcon_api
import crypto_store
import salla_api
import wa_send
import renew
import renew_import
import panels
import xlsx_write
import users_export
import user_links
import salla_web
import split_subs
import complaints
import analytics
import google_api
import nuvio_accounts
import stremio_addon
import stremio_accounts
import stremio_categories
import stremio_extras
import stremio_sessions
import mail_inbox

# كلمة مرور الدخول تُخزَّن مُجزّأة (hash) لا مشفَّرة، فلا تُسترجع أبدًا.
# أسرار اللوحات تبقى مشفَّرة (نحتاجها للدخول للّوحة) لكنها لا تُرسَل للمتصفح.
_SENSITIVE_ACCT = ()
_SENSITIVE_GATE = ("panel_pass", "api_key")
_SENSITIVE_SVC = ("salla_secret", "salla_token")   # أسرار خدمة سلة المشفَّرة
_SENSITIVE_WA = ("token", "secret")                # أسرار قناة الواتساب المشفَّرة
_SENSITIVE_ALERT = ("password",)                   # كلمة مرور بريد تنبيه التجديد
_SENSITIVE_RENEW = ("panel_cookie",)               # كوكيز جلسة لوحة سلة


def _is_hash(v):
    return isinstance(v, dict) and "salt" in v and "hash" in v


def _crypt_store(st, fn):
    out = copy.deepcopy(st)
    for a in out.get("accounts", []):
        for k in _SENSITIVE_ACCT:
            if k in a:
                a[k] = fn(a[k], DATA_DIR)
        for g in a.get("gates", []) or []:
            for k in _SENSITIVE_GATE:
                if k in g:
                    g[k] = fn(g[k], DATA_DIR)
    svc = out.get("service")
    if isinstance(svc, dict):
        for k in _SENSITIVE_SVC:
            if svc.get(k):
                svc[k] = fn(svc[k], DATA_DIR)
        wa = svc.get("wa")
        if isinstance(wa, dict):
            for k in _SENSITIVE_WA:
                if wa.get(k):
                    wa[k] = fn(wa[k], DATA_DIR)
    rnw = out.get("renew")
    if isinstance(rnw, dict):
        for k in _SENSITIVE_RENEW:
            if rnw.get(k):
                rnw[k] = fn(rnw[k], DATA_DIR)
        if isinstance(rnw.get("alert"), dict):
            for k in _SENSITIVE_ALERT:
                if rnw["alert"].get(k):
                    rnw["alert"][k] = fn(rnw["alert"][k], DATA_DIR)
    return out

# ================= الإعدادات =================
BASE_DIR  = os.path.dirname(os.path.abspath(__file__))
BOOT_ID = secrets.token_hex(4)        # يتغيّر مع كل تشغيلٍ للعملية (نشرٌ أو إعادة تشغيل): لوحة الإدارة تنبّه «تم النشر» حين يتبدّل
BOOT_AT = int(time.time())

DATA_DIR  = os.environ.get("XM_DATA", os.path.join(BASE_DIR, "data"))
ACC_FILE  = os.path.join(DATA_DIR, "accounts.json")
TXT_FILE  = os.path.join(DATA_DIR, "lines.txt")
STATS_FILE = os.path.join(DATA_DIR, "stats.json")   # عدّاد أداة M3U العامة
# البطولات: دوري الأمم (tournament) وكأس الخليج (نسخةٌ من الوحدة نفسها بإعدادها). وصفحاتهما تقرأ
# مسابقاتها والقناة الناقلة لكل مباراة من مجلد البيانات هذا
CUPS = (tournament, tournament.instance("gulf_cup", **tournament.GULF))
HUB_CUPS = (CUPS[1], CUPS[0])                 # ودجت المتجر: كأس الخليج أولًا


def tv_map():
    """القنوات الناقلة: ما كتبه المدير لكل مباراة وبطولة، وقناة كل بطولةٍ من إعدادها ما لم يغيّرها."""
    tv = contest.channels(DATA_DIR)
    for t in CUPS:
        tv.setdefault("cup:" + t.PATH, t.CUP.get("tv", ""))
    return tv


for _cup in CUPS:
    _cup.contests = lambda: contest.summaries(DATA_DIR)
    _cup.channels = tv_map


def sitemap_extra():
    """صفحات الوحدات في خريطة الموقع ← [(المسار، changefreq، priority)] — بعد الرئيسية وصفحات الأجهزة. وصفحات الكيانات
    المعتمدة المستحقّة (seo_release، المرحلة 5) — فارغةٌ ما لم يُفعَّل sitemap_live بعد بوابتها."""
    return (league.SITEMAP + watch.SITEMAP + watch.sitemap() + [(predict_page.PATH, "daily", "0.7")]
            + [u for t in CUPS for u in t.sitemap()] + content.sitemap(DATA_DIR) + seo_release.public_sitemap_entries(DATA_DIR))


def site_pages():
    """صفحات الموقع العامة كما في خريطته ← [(المسار، changefreq)]: ما يُرسَل إلى IndexNow."""
    return ([("/", "weekly")] + [(p, "monthly") for p in guide_pages.PAGES]
            + [(p, f) for p, f, _ in sitemap_extra()])


def cup_matches():
    """مباريات البطولات كلها من كاش ESPN (والمتعذّرة تُتخطّى) ← (المباريات، أتاحت كلها؟)."""
    ms, ok = [], True
    for t in CUPS:
        data = t._feed.get()[0]
        ok = ok and bool(data)
        ms += (data or {}).get("matches", [])
    return ms, ok

def load_stats():
    try:
        with open(STATS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}

def bump_stat(key):
    os.makedirs(DATA_DIR, exist_ok=True)
    d = load_stats(); d[key] = int(d.get(key, 0)) + 1
    tmp = STATS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, STATS_FILE)
    return d[key]
# ----- النطاقان -----
# الأداة لها نطاقها الخاص وتُقدَّم عليه من الجذر (admin.ssouq.com/ = صفحة الأداة)،
# والموقع العام يبقى دليل التفعيل وحده: `guide.ssouq.com/admin` **لا يفتح شيئًا**
# (‏404 كأن المسار لم يوجد) — لا تحويل ولا صفحة دخول، فلا أثر للوحة على الموقع العام.
# `XM_ADMIN_HOST` فارغًا = لا نطاق للأداة، فتبقى تحت /admin كما كانت — وهو ما
# يحدث محليًا وفي الاختبارات أصلاً لأن الطلب يصل بـ Host = 127.0.0.1 لا بالنطاق.
# مضيف الموقع العام (يُشتقّ من XM_SITE_URL ما لم يُحدَّد). وحين تُنقل صفحات المحتوى إلى المتجر (guide_pages.CONTENT_MOVED)
# يبقى مضيف هذه الخدمة نفسها: عليه تصل طلبات وسيط المتجر، وعليه تبقى Stremio والمسابقة والواجهات، ولا أداة عليه.
SITE_HOST  = (os.environ.get("XM_SITE_HOST")
              or ("guide.ssouq.com" if guide_pages.CONTENT_MOVED else guide_pages.SITE_NETLOC)).strip().lower()
ADMIN_HOST = os.environ.get("XM_ADMIN_HOST", "admin.ssouq.com").strip().lower()
ADMIN_PATH = "/admin"                                 # مسار الأداة حين لا نطاق لها
# صفحات الأداة بمسارها الداخلي (تحت /admin على الموقع العام، ومن الجذر على نطاقها)
PAGES     = {"/": "xm_lines.html", "/accounts": "admin.html",
             "/setup": "setup.html", "/login": "login.html"}
STATIC_DIR = os.path.join(BASE_DIR, "static")
EXTENSION_DIR = os.path.join(BASE_DIR, "extension", "salla-cookie")


def extension_version():
    """إصدار الإضافة واسمها من manifest.json — يُعرضان في صفحة التجديد واسم ملف ZIP، فيعرف المشغّل
    أي نسخةٍ عنده وأيّها ينزّل. ← {version, name}."""
    try:
        with open(os.path.join(EXTENSION_DIR, "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
        return {"version": str(m.get("version") or ""), "name": str(m.get("name") or "")}
    except (OSError, ValueError):
        return {"version": "", "name": ""}


def build_extension_zip():
    """إضافة المتصفّح مضغوطةً في الذاكرة من مصدرها — فلا يُحفظ ملفٌّ ثنائيّ في
    المستودع يتقادم عن الكود. الملفات في **جذر** الحزمة (‏`manifest.json` أولها)
    لا داخل مجلّد فرعي: ويندوز يفكّ الضغط إلى مجلّد باسم الملف، فلو كان تحته
    مجلّدٌ ثانٍ لصار البيان على عمق طبقتين ورفضه كروم («البيان مفقود»)."""
    if not os.path.isdir(EXTENSION_DIR):
        return b""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _dirs, files in os.walk(EXTENSION_DIR):
            for fn in sorted(files):
                full = os.path.join(root, fn)
                z.write(full, os.path.relpath(full, EXTENSION_DIR))
    return buf.getvalue()
MIME      = {".css": "text/css", ".js": "application/javascript", ".png": "image/png", ".jpg": "image/jpeg",
             ".jpeg": "image/jpeg", ".webp": "image/webp", ".svg": "image/svg+xml", ".ico": "image/x-icon",
             ".webmanifest": "application/manifest+json", ".xml": "application/xml; charset=utf-8", ".txt": "text/plain; charset=utf-8",
             ".mp4": "video/mp4"}
# ملفات عامة تُقدَّم من جذر الموقع (للأيقونات والأرشفة)
ROOT_FILES = {"/favicon.ico": "icons/favicon.ico", "/apple-touch-icon.png": "icons/apple-touch-icon.png",
              "/site.webmanifest": "site.webmanifest"}
PUBLIC_HTML_CACHE = "public, max-age=1800"     # كاش صفحات الموقع العامة

# خرائط الموقع تُبنى من قاعدة SEO وملفات كثيرة (نحو 24 ألف رابط معتمد ← 37 ثانية للطلب الواحد)، فيتجاوز بناؤها مهلة
# جوجل ووسيط المتجر ويتكرّر مع كل زاحف. تُخزَّن هنا بالمسار: تُبنى مرةً واحدة (قفلٌ يمنع تزاحم الطلبات على البناء) وتُعاد
# حتى تتغيّر قاعدة SEO (اعتماد دفعة) أو تنقضي SITEMAP_TTL ثانية (ما سوى ذلك: المباريات والبطولات).
SITEMAP_TTL = int(os.environ.get("XM_SITEMAP_TTL", "600"))
_sitemap_cache = {}
_sitemap_lock = threading.Lock()


def _sitemap_version():
    """بصمة قاعدة SEO: وقت تعديل الملف وسجلّه (WAL) — تتبدّل بتبدّل ما اعتُمد."""
    base = seo_db.path(DATA_DIR)
    out = []
    for f in (base, base + "-wal"):
        try:
            out.append(os.stat(f).st_mtime_ns)
        except OSError:
            out.append(0)
    return tuple(out)


_sitemap_refreshing = set()


def _sitemap_store(path, build):
    xml = build()
    if xml is not None:
        _sitemap_cache[path] = (time.time(), _sitemap_version(), xml)
    return xml


def cached_sitemap(path, build):
    """بايتات الخريطة `path` من الكاش، أو من `build()`؛ None (غير موجودة) لا تُخزَّن. الأولى (بلا نسخةٍ سابقة) تنتظر البناء، وما بعدها:
    النسخة المنتهية (تبدّلت قاعدة SEO أو انقضت المهلة) تُعاد فورًا وتُجدَّد في الخلفية بطلبٍ واحد — فلا ينتظر زاحفٌ بناءً قد يدوم دقائق تحت الحمل."""
    ver = _sitemap_version()
    hit = _sitemap_cache.get(path)
    if hit and hit[1] == ver and time.time() - hit[0] < SITEMAP_TTL:
        return hit[2]
    if hit:
        with _sitemap_lock:
            start = path not in _sitemap_refreshing
            _sitemap_refreshing.add(path)

        def refresh():
            try:
                _sitemap_store(path, build)
            except Exception:  # noqa: BLE001 — يبقى ما عُرف
                pass
            finally:
                _sitemap_refreshing.discard(path)
        if start:
            threading.Thread(target=refresh, daemon=True, name="sitemap-refresh").start()
        return hit[2]
    with _sitemap_lock:
        hit = _sitemap_cache.get(path)
        if hit:
            return hit[2]
        return _sitemap_store(path, build)


def _json_gz(d):
    """JSON مضغوطٌ وغير مضغوط ← (plain، gzip) أو None."""
    if d is None:
        return None
    b = json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode()
    return b, gzip.compress(b, 6)


SESSION_TTL = 30 * 24 * 3600                          # مدة الجلسة (30 يوم)
PORT      = int(os.environ.get("XM_PORT", "8080"))
BIND      = os.environ.get("XM_BIND", "127.0.0.1")   # في الحاوية: 0.0.0.0
ADMIN_USER = "admin"                                  # اسم دخول المدير
# كلمة مرور المدير من متغيّر البيئة (يبقى عبر إعادات النشر) — يلغي صفحة الإعداد
ADMIN_ENV_PW = os.environ.get("XM_ADMIN_PASSWORD", "").strip()
DIGITS    = 12                                        # طول اليوزر والباسورد (أرقام)
# ============================================


def admin_configured(st):
    """المدير مُعدّ إمّا بكلمة مرور محفوظة أو بمتغيّر بيئة (لا صفحة إعداد حينها)."""
    return bool(st.get("admin")) or bool(ADMIN_ENV_PW)

_lock = threading.Lock()
# الجلسات تُحفَظ على القرص (نفس مجلّد البيانات الدائم) لا في الذاكرة فقط — وإلا
# فكل نشرٍ/إعادة تشغيلٍ للحاوية يمسحها فيُخرَج الجميع رغم صلاحية الكوكي (٣٠ يوم).
SESSIONS_FILE = os.path.join(DATA_DIR, "sessions.json")


def _load_sessions():
    try:
        with open(SESSIONS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        now = time.time()
        return {t: v for t, v in d.items()
                if isinstance(v, dict) and v.get("exp", 0) > now}
    except Exception:
        return {}


_sessions = _load_sessions()   # token -> {"role","user","exp"}


def _save_sessions():
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = SESSIONS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_sessions, f)
        os.replace(tmp, SESSIONS_FILE)
    except Exception:
        pass                    # الحفظ مساعدٌ لا يُفشل الطلب


def new_session(role, user):
    for t, v in list(_sessions.items()):
        if v["exp"] < time.time():
            _sessions.pop(t, None)
    tok = secrets.token_urlsafe(32)
    _sessions[tok] = {"role": role, "user": user, "exp": time.time() + SESSION_TTL}
    _save_sessions()
    return tok


# ---------------- التخزين ----------------
def load_store():
    try:
        with open(ACC_FILE, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    st.setdefault("admin", None)
    st.setdefault("accounts", [])
    st = _crypt_store(st, crypto_store.decrypt)     # فكّ التشفير في الذاكرة
    st["service"] = normalize_service(st.get("service"))
    st["renew"] = renew.normalize_config(st.get("renew"))
    # ترقية غير مدمّرة: كل حساب قديم → شخص ببوابة واحدة.
    migrated = False
    for i, a in enumerate(st["accounts"]):
        if "gates" not in a:                        # نسخة قديمة فقط (لا وجود للمفتاح)
            st["accounts"][i] = migrate_account(a)
            migrated = True
        # ترقية أمنية: كلمة مرور دخول مخزَّنة كنص → hash لا يُسترجع.
        elif isinstance(st["accounts"][i].get("password"), str):
            st["accounts"][i]["password"] = hash_pw(st["accounts"][i]["password"])
            migrated = True
    if migrated:
        try:
            save_store(st)
        except OSError:
            pass
    return st


def save_store(st):
    os.makedirs(DATA_DIR, exist_ok=True)
    enc = _crypt_store(st, crypto_store.encrypt)    # يُكتب مشفَّرًا على القرص
    tmp = ACC_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(enc, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ACC_FILE)


# ============================ مساحة عمل renew لكل حساب ============================
# الأدمن يبقى على المساحة العامة (data/) توافقًا مع بياناته الحالية وخدمة العميل.
# كل حساب يوزر له مجلده المعزول (data/renew_ws/<id>/) وإعداده الخاص (acct["renew"])
# فلا يرى غيره — «كل شيء مثل الأدمن لكن يقتصر على أعماله».
def renew_ws(role, acct):
    """(مجلّد البيانات، مالك الإعداد). الأدمن: (DATA_DIR, None) → الإعداد في st.
    الحساب: (مجلّده، acct) → الإعداد في acct["renew"]."""
    if role == "admin" or not acct:
        return DATA_DIR, None
    d = os.path.join(DATA_DIR, "renew_ws", str(acct.get("id") or "x"))
    os.makedirs(d, exist_ok=True)
    return d, acct


def renew_cfg(st, owner):
    """إعداد renew لهذه المساحة: من acct إن كان حسابًا، وإلا من st (الأدمن)."""
    return (owner or st).get("renew")


def _own_job(job, ws):
    """حالة المهمة إن كانت لهذه المساحة، وإلا «خاملة» — فلا يرى يوزرٌ تقدّم غيره."""
    return dict(job) if job.get("owner") == ws else {"running": False}


def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(8)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 100_000).hex()
    return {"salt": salt, "hash": h}


def check_pw(pw, rec):
    if not rec:
        return False
    return hmac.compare_digest(hash_pw(pw, rec["salt"])["hash"], rec["hash"])


def _hash_password(value, old_hash):
    """يرجّع hash لكلمة مرور الدخول. فارغ عند التعديل = يبقي القديمة."""
    if _is_hash(value):
        return value
    pw = str(value or "")
    if pw:
        if len(pw) < 4:
            raise ValueError("كلمة المرور قصيرة (4 أحرف على الأقل)")
        return hash_pw(pw)
    return old_hash if _is_hash(old_hash) else (hash_pw(old_hash) if isinstance(old_hash, str) and old_hash else None)


def _clean_digits(v):
    """طول اليوزر/الباسورد لبوابة: عدد صحيح بين 6 و20؛ الفراغ = الافتراضي العام."""
    if v in (None, ""):
        return DIGITS
    try:
        n = int(str(v).strip())
    except ValueError:
        raise ValueError("طول اليوزر والباسورد يجب أن يكون رقمًا (6 إلى 20)")
    if not 6 <= n <= 20:
        raise ValueError("طول اليوزر والباسورد يجب أن يكون بين 6 و20 رقمًا")
    return n


def gate_digits(gate):
    return int(gate.get("digits") or DIGITS)


def _clean_cost(v):
    """سعر النقطة بالريال. الفراغ يعني «غير محدَّد» لا صفرًا — فصفرٌ تكلفةٌ."""
    if v is None or str(v).strip() == "":
        return ""
    try:
        c = round(float(str(v).strip()), 3)
    except (TypeError, ValueError):
        return ""
    return "" if c < 0 or c > 10000 else c


def clean_gate(g, old=None):
    """بوابة توليد واحدة داخل حساب: لها اسمها وطريقة ربطها (api/web) وهوستها
    ورابط شرحها الخاص. لا تحذف بيانات قديمة عند التعديل."""
    old = old or {}
    mode = str(g.get("mode", "")).strip().lower() or old.get("mode", "api")
    if mode not in ("api", "web", "falcon"):
        mode = "api"
    out = {
        "id":         str(g.get("id") or old.get("id") or secrets.token_hex(4)),
        "name":       str(g.get("name", "")).strip() or old.get("name", ""),
        "mode":       mode,
        "host":       str(g.get("host", "")).strip().rstrip("/") or old.get("host", ""),
        "guide_url":  str(g.get("guide_url", old.get("guide_url", ""))).strip(),
        "panel_base": str(g.get("panel_base", "")).strip().rstrip("/") or old.get("panel_base", ""),
        "panel_user": str(g.get("panel_user", "")).strip() or old.get("panel_user", ""),
        "panel_pass": str(g.get("panel_pass", "")) or old.get("panel_pass", ""),
        # نكهة جلسة الويب: xtream (table_search الافتراضي) أو casper (لوحة كاسبر/c4k
        # بترقيم index.php/users/index). لا أثر لها على بوابات api/falcon.
        "web_flavor": (str(g.get("web_flavor", "")).strip().lower()
                       or old.get("web_flavor", "") or "xtream"),
        "api_url":    str(g.get("api_url", "")).strip().rstrip("/") or old.get("api_url", ""),
        "api_key":    str(g.get("api_key", "")).strip() or old.get("api_key", ""),
        # بوابة أرشيف فقط: البحث من اللقطة المحفوظة (users_export) دون دخولٍ للّوحة الحيّة —
        # لبوابةٍ قديمة تعذّر تسجيل الدخول لها لكن يوزراتها محفوظة ويُحتاج البحث فيها. لا
        # تُنشئ لايناتٍ ولا يُقرأ رصيدها. المفتاح غائب في الحمولة؟ أبقِ القديم.
        "archive_only": (bool(g.get("archive_only")) if "archive_only" in g
                         else bool(old.get("archive_only"))),
        # طول اليوزر والباسورد المولَّدين (أرقام) — لكل بوابة رقمها: كاسبر ١٠، وغيرها ١٢ افتراضًا.
        "digits":     _clean_digits(g.get("digits", old.get("digits"))),
        # سعر النقطة بالريال عند هذا المزوّد — يكتبه صاحب الحساب، فهو وحده يعرف
        # ما اشترى به نقاطه. منه تُحسب تكلفة التجديد.
        "point_cost": _clean_cost(g.get("point_cost", old.get("point_cost"))),
    }
    if not out["name"]:
        raise ValueError("اسم البوابة مطلوب")
    # الهوست اختياري لفالكون (يُقرأ من /me)؛ إلزامي لغيرها.
    if out["host"] and not out["host"].startswith(("http://", "https://")):
        raise ValueError("هوست البوابة \"%s\" يجب أن يبدأ بـ http:// أو https://" % out["name"])
    if not out["host"] and mode != "falcon":
        raise ValueError("هوست البوابة \"%s\" مطلوب" % out["name"])
    if out["guide_url"] and not out["guide_url"].startswith(("http://", "https://")):
        raise ValueError("رابط الشرح للبوابة \"%s\" يجب أن يبدأ بـ http:// أو https://" % out["name"])
    if mode == "web" and out["web_flavor"] not in ("xtream", "casper"):
        out["web_flavor"] = "xtream"
    if out["archive_only"]:
        pass                                  # لا دخول للّوحة، فلا تُطلب بيانات اتصالها
    elif mode == "web":
        if not out["panel_base"].startswith(("http://", "https://")):
            raise ValueError("رابط لوحة البوابة \"%s\" يجب أن يبدأ بـ http://" % out["name"])
        if not out["panel_user"] or not out["panel_pass"]:
            raise ValueError("اسم الدخول وكلمة المرور للوحة مطلوبان للبوابة \"%s\"" % out["name"])
    else:
        if not out["api_url"].startswith(("http://", "https://")):
            raise ValueError("رابط API للبوابة \"%s\" يجب أن يبدأ بـ http://" % out["name"])
        if not out["api_key"]:
            raise ValueError("مفتاح API مطلوب للبوابة \"%s\"" % out["name"])
    return out


# نص الشرح الافتراضي لخيار «نسخ نص الشرح» — يعدّله المدير لكل عميل. تملأ صفحة
# الإنشاء {guide} {host} {user} {pass} بقيم البوابة واليوزر لحظة النسخ، و{server}
# باسم اشتراك البوابة كما في الدليل (انظر guide_sub).
DEFAULT_GUIDE_TEXT = """📲 طريقة التثبيت والتفعيل

🔗 شرح التثبيت:
{guide}

يرجى اتباع الخطوات الموجودة في الشرح واختيار سيرفر {server} ✅

📌 بيانات الاشتراك:

Host: {host}
User: {user}
Pass: {pass}

⚠️ *مهم جداً، اقرأ قبل التشغيل*
❌ *احذف التطبيق القديم* من جهازك، فهو لن يعمل مع اشتراكك الجديد.
✅ *حمّل التطبيق الجديد* المحدد في الشرح.

🚫 عدم اتباع الشرح = الاشتراك لن يعمل معك."""
GUIDE_TEXT_MAX = 4000

# نصوص افتراضية سابقة: صفحة حسابات فُتحت قبل تغيير الافتراضي ترسله كما عرضته، فيُعامَل
# مثل الافتراضي (يُحفظ فارغًا ويتبع الحالي) ولا يُجمَّد نصًّا خاصًّا بالعميل.
_PREV_DEFAULT_GUIDE_TEXT = """📲 طريقة التثبيت والتفعيل

🔗 شرح التثبيت:
{guide}

يرجى اتباع الخطوات الموجودة في الشرح واختيار سيرفر {server} ✅

📌 بيانات الاشتراك:

Host: {host}
User: {user}
Pass: {pass}

⚠️ مهم جدًا:
يرجى استخدام التطبيق الموصى به في الشرح فقط، حيث إن الاشتراك لن يعمل عند استخدام تطبيق آخر.

يرجى حذف أي تطبيق سابق للخدمة، ثم تثبيت التطبيق الموصى به واتباع خطوات التفعيل الموجودة في الدليل."""
_DEFAULT_GUIDE_TEXTS = {v for t in (DEFAULT_GUIDE_TEXT, _PREV_DEFAULT_GUIDE_TEXT)
                        for v in (t, t.replace("{server}", "كاسبر"))}


def _clean_guide_text(v):
    """نص الشرح كما كتبه المدير، بأسطر \\n وبلا فراغ حوله. النص الافتراضي نفسه يُحفظ
    فارغًا فيتبع الافتراضي — والفراغ عند القراءة = الافتراضي (انظر guide_text_of)."""
    t = str(v or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(t) > GUIDE_TEXT_MAX:
        raise ValueError("نص الشرح طويل (الحد %d حرف)" % GUIDE_TEXT_MAX)
    # والافتراضي السابق، وما قبل {server} («كاسبر» للجميع) — من صفحة حسابات فُتحت قبل التحديث — مثله.
    return "" if t in _DEFAULT_GUIDE_TEXTS else t


def guide_text_of(acct):
    """ما تنسخه صفحة الإنشاء لهذا العميل بدل السطر: نصه أو الافتراضي، و"" إن لم يُفعَّل."""
    if not acct or not acct.get("copy_guide"):
        return ""
    return acct.get("guide_text") or DEFAULT_GUIDE_TEXT


# أسماء الاشتراكات كما يعرضها الدليل (SUBS في index.html) — فما يُطلب من العميل
# اختياره هو ما يراه في الشرح. «مرح» اسم سمارت القديم (legacySub هناك).
GUIDE_SUBS = {"smart": "سمارت", "falcon": "فالكون", "casper": "كاسبر"}
_SUB_WORDS = {"smart": ("smart", "marah", "mr7", "سمارت", "مرح"),
              "falcon": ("falcon", "فالكون"),
              "casper": ("casper", "كاسبر")}


def guide_sub_key(gate, guide_url=""):
    """مفتاح اشتراك البوابة في الدليل (smart · falcon · casper) أو "": من رابط شرحها
    (#activate/<الاشتراك>) لأنه ما سيفتحه العميل، وإلا من اسمها، وإلا من نوعها."""
    m = re.search(r"#activate/([a-z]+)", guide_url or gate.get("guide_url", ""))
    key = m.group(1) if m else ""
    key = "smart" if key == "marah" else key
    if key not in GUIDE_SUBS:
        name = str(gate.get("name", "")).lower()
        key = next((k for k, words in _SUB_WORDS.items() if any(w in name for w in words)), "")
    if not key and gate.get("mode") == "falcon":
        key = "falcon"
    if not key and gate.get("mode") == "web" and gate.get("web_flavor") == "casper":
        key = "casper"
    return key


def guide_sub(gate, guide_url=""):
    """اسم اشتراك البوابة في الدليل ({server} في نص الشرح) — انظر guide_sub_key —
    وآخرًا اسمها نفسه بلا «بوابة»."""
    key = guide_sub_key(gate, guide_url)
    if key:
        return GUIDE_SUBS[key]
    return re.sub(r"^\s*بوابة\s+", "", str(gate.get("name", ""))).strip()


def gate_guide(gate, acct_guide=""):
    """رابط الشرح الذي يُرسل مع يوزر هذه البوابة: رابطها الخاص إن كُتب، وإلا رابط الحساب
    العام — وإن كان الدليل نفسه (SITE_HOST) وُجِّه إلى صفحة تفعيل اشتراك البوابة
    (#activate/smart · falcon · casper) فيفتح العميل شرح بوابته مباشرة لا الصفحة الرئيسية،
    ولو كان العام موجّهًا لاشتراكٍ آخر. ويبقى كما كُتب: لبوابةٍ لا يُعرف اشتراكها، أو رابطٍ
    خارج الدليل، أو وجهةٍ أخرى فيه، أو ما يوجّه لاشتراكها نفسه (ولو بجهازٍ بعده)."""
    own = str(gate.get("guide_url") or "").strip()
    if own:
        return own
    base = str(acct_guide or "").strip()
    key = guide_sub_key(gate)
    if not base or not key:
        return base
    try:
        u = urlparse(base)
    except ValueError:
        return base
    if (u.hostname or "") != SITE_HOST:
        return base
    m = re.match(r"activate/([a-z]+)", u.fragment)
    if (u.fragment and not m) or (m and ("smart" if m.group(1) == "marah" else m.group(1)) == key):
        return base
    return urlunparse(u._replace(path=u.path or "/", fragment="activate/" + key))


def with_guide(acct, gate):
    """البوابة ورابط شرحها الفعلي (gate_guide) في guide_url — لكل ما يبني السطر أو نص الشرح."""
    return {**gate, "guide_url": gate_guide(gate, (acct or {}).get("guide_url", ""))}


def _report_servers(v):
    """سيرفرات الموظف في البلاغات: مفاتيحها بلا تكرار — والقائمة الفارغة كلها."""
    out = []
    for k in (v if isinstance(v, (list, tuple)) else []):
        k = content.key_ok(k)
        if k and k not in out:
            out.append(k)
    return out[:content.MAX_SERVERS]


def _report_wa(v):
    try:
        return reports.phone_of(v)
    except reports.Invalid as e:
        raise ValueError("رقم واتساب الموظف: " + str(e))


def clean_account(a, old=None):
    """حساب = شخص له اسم دخول وكلمة مرور للأداة، وبداخله بوابات توليد.
    كل بوابة لها ربطها الخاص (انظر clean_gate)."""
    old = old or {}
    out = {
        "id":        old.get("id") or secrets.token_hex(4),
        "name":      str(a.get("name", "")).strip() or old.get("name", ""),
        "user":      str(a.get("user", "")).strip() or old.get("user", ""),
        "password":  _hash_password(a.get("password", ""), old.get("password")),
        # رابط شرح واحد لكل بوابات الشخص (يُستعمل حين تُترك البوابة بلا رابط خاص).
        "guide_url": str(a.get("guide_url", old.get("guide_url", ""))).strip(),
        # نسخ نص الشرح: يفعّله المدير لهذا العميل، فينسخ البحث (نتائجه واليوزر البديل)
        # النص كاملًا بقيم اليوزر بدل السطر الواحد. الإنشاء يبقى سطرًا.
        "copy_guide": bool(a.get("copy_guide", old.get("copy_guide", False))),
        "guide_text": _clean_guide_text(a.get("guide_text", old.get("guide_text", ""))),
        # الاشتراكات المجزّأة (بيع ١٢ · ٦ · ٣ · شهر أو أي مدةٍ بالأشهر من باقة ١٥ شهرًا، وتغيير اسم المستخدم عند
        # انتهاء الجزء): يفتحها المدير لعميلٍ بعينه، ومغلقةٌ لغيره فلا يتغيّر عليه شيء.
        "split": bool(a.get("split", old.get("split", False))),
        # Stremio (روابط التثبيت، وحسابات Stremio الجاهزة وبريدها): يفتحه المدير لعميلٍ بعينه، ومغلقٌ لغيره.
        "stremio": bool(a.get("stremio", old.get("stremio", False))),
        # بلاغات المحتوى: موظف الدعم يرى ما يبلّغ عنه المشتركون من فيديو لا يعمل أو يقطع (‏/reports) ويعلّمه «تم الإصلاح».
        "reports": bool(a.get("reports", old.get("reports", False))),
        # ورقم واتسابه لتنبيهٍ بكل بلاغ (يغيّره هو من صفحة البلاغات، ويوقفه ‏reports_alert فيها).
        "reports_wa": _report_wa(a.get("reports_wa", old.get("reports_wa", ""))),
        # وسيرفراته: لا يرى إلا بلاغاتها ولا يصله إلا تنبيهها، وللسيرفر موظفٌ أو أكثر (الفارغة = كلها).
        "reports_servers": _report_servers(a.get("reports_servers", old.get("reports_servers", []))),
        # «صفحة البلاغات فقط»: لا يفتح من الأداة غيرها (لا إنشاء ولا تجديد ولا بوابات)، ولو كانت له بوابات.
        "reports_only": bool(a.get("reports_only", old.get("reports_only", False))),
        # مشرف: يضيف فريقه ويديره من صفحة البلاغات، على سيرفراته وحدها (وأعضاؤه «صفحة البلاغات فقط»، ‏lead_id).
        "reports_lead": bool(a.get("reports_lead", old.get("reports_lead", False))),
    }
    if not out["name"]:
        raise ValueError("الاسم مطلوب")
    if not out["user"] or ":" in out["user"] or out["user"] == ADMIN_USER:
        raise ValueError("اسم الدخول غير صالح أو محجوز")
    if not _is_hash(out["password"]):
        raise ValueError("كلمة المرور مطلوبة")
    if out["guide_url"] and not out["guide_url"].startswith(("http://", "https://")):
        raise ValueError("رابط الشرح يجب أن يبدأ بـ http:// أو https://")
    # نصٌّ بلا اليوزر أو الباسورد يُنسخ للعميل بلا بيانات اشتراكه — يُرفض ما دام مفعّلًا.
    missing = [k for k in ("{user}", "{pass}") if k not in guide_text_of(out)]
    if out["copy_guide"] and missing:
        raise ValueError("نص الشرح يجب أن يحتوي %s — وإلا نُسخ بلا بيانات الاشتراك" % " و".join(missing))

    old_gates = {g.get("id"): g for g in (old.get("gates") or [])}
    gates = []
    seen = set()
    for g in (a.get("gates") or []):
        cg = clean_gate(g, old_gates.get(str(g.get("id"))))
        if cg["id"] in seen:
            cg["id"] = secrets.token_hex(4)
        seen.add(cg["id"])
        gates.append(cg)
    # يجوز إنشاء دخول بلا بوابات — يضيفها الشخص بنفسه بعد الدخول.
    out["gates"] = gates
    # ما لا يديره هذا النموذج — كإعداد التجديد (renew) الذي يحفظه الحساب لنفسه — يبقى
    # كما هو، وإلا مسحه أي حفظٍ للحساب من صفحة الحسابات.
    for k, v in old.items():
        out.setdefault(k, v)
    return out


def migrate_account(a):
    """يحوّل حساب النسخة القديمة (لوحة واحدة على مستوى الحساب) إلى شخص ببوابة
    واحدة — دون فقد أي بيانات. وجود مفتاح gates (ولو فارغًا) = نسخة جديدة."""
    if "gates" in a:
        return a
    gate = {
        "id": secrets.token_hex(4),
        "name": a.get("name") or "البوابة",
        "mode": a.get("mode", "api"),
        "host": a.get("host", ""),
        "guide_url": "",
        "panel_base": a.get("panel_base", ""),
        "panel_user": a.get("user", ""),      # بيانات اللوحة القديمة = دخول الحساب
        "panel_pass": a.get("password", ""),
        "api_url": a.get("api_url", ""),
        "api_key": a.get("api_key", ""),
    }
    pw = a.get("password", "")
    return {
        "id": a.get("id") or secrets.token_hex(4),
        "name": a.get("name", ""),
        "user": a.get("user", ""),
        "password": pw if _is_hash(pw) else (hash_pw(str(pw)) if str(pw) else None),
        "gates": [gate],
    }


def _redact_gates(gates):
    out = copy.deepcopy(gates or [])
    for g in out:
        g["has_panel_pass"] = bool(g.get("panel_pass"))
        g["has_api_key"] = bool(g.get("api_key"))
        g["panel_pass"] = ""
        g["api_key"] = ""
    return out


def redact_account(a):
    """نسخة صالحة للإرسال للمتصفح: بلا كلمة مرور الدخول وبلا أسرار اللوحات."""
    out = copy.deepcopy(a)
    out.pop("password", None)
    out["has_password"] = bool(a.get("password"))
    out["gates"] = _redact_gates(a.get("gates", []))
    return out


def find_gate(acct, gate_id):
    if not acct:
        return None
    for g in acct.get("gates", []):
        if str(g.get("id")) == str(gate_id):
            return g
    return None


def format_line(gate, username, password):
    """السطر بالصيغة الجديدة: Host .. User .. Pass .. [Guide ..]."""
    host = str(gate.get("host", "")).strip()
    line = "Host {h} User {u} Pass {p}".format(h=host, u=username, p=password)
    guide = str(gate.get("guide_url", "")).strip()
    if guide:
        line += " Guide " + guide
    return line


# ================= إضافة Stremio (stremio_addon.py) =================
# كل يوزرٍ يُنشأ (مرح، كاسبر، فالكون، أي بوابة) له رابط صفحة تثبيتٍ على الموقع العام: زرٌّ يضيف محتوى اشتراكه
# كله إلى Stremio. الرابط من خادمنا والبيانات مختومةٌ فيه (لا تُقرأ منه). ‏STREMIO_PUBLIC_URL أصلُ الروابط
# المنسوخة من الأداة (الافتراضي الموقع العام)، و‏STREMIO_HOSTS سيرفراتٌ تقبلها الصفحة العامة غير هوستات البوابات.
STREMIO_PUBLIC = os.environ.get("STREMIO_PUBLIC_URL", "").strip().rstrip("/")
STREMIO_HOSTS = {stremio_addon.host_key(h) for h in os.environ.get("STREMIO_HOSTS", "").split(",") if h.strip()} - {""}


def stremio_on(acct):
    """هل فُتح Stremio لهذا العميل؟ (المدير يفتحه من نافذة الحساب — مغلقٌ افتراضًا)"""
    return bool(acct and acct.get("stremio"))


def stremio_servers(st=None, enabled_only=False):
    """سيرفرات بواباتنا: اسم كل هوست ← اسم اشتراكه في الدليل (سمارت · كاسبر · فالكون). و‏enabled_only: بوابات
    العملاء الذين فُتح لهم Stremio وحدهم (ما تقبله الصفحة العامة)."""
    st = st or load_store()
    out = {}
    for a in st.get("accounts", []):
        if enabled_only and not stremio_on(a):
            continue
        for g in a.get("gates") or []:
            k = stremio_addon.host_key(g.get("host"))
            if k and k not in out:
                out[k] = guide_sub(g, gate_guide(g, a.get("guide_url", "")))
    return out


def stremio_allowed(host):
    """الصفحة العامة تقبل سيرفرات العملاء الذين فُتح لهم Stremio (وما في STREMIO_HOSTS) وحدها."""
    k = stremio_addon.host_key(host)
    return bool(k) and (k in STREMIO_HOSTS or k in stremio_servers(enabled_only=True))


def gate_label(gate):
    """اسم البوابة قصيرًا («بوابة كاسبر» ← «كاسبر») — اسم سيرفرٍ لا يعرفه الدليل."""
    return re.sub(r"^\s*بوابة\s+", "", str((gate or {}).get("name") or "")).strip()


def stremio_label(host, gate=None):
    """اسم السيرفر في Stremio (‏«كاسبر (10,329) - المسلسلات»): من الدليل، وإلا اسم البوابة — فخطوط حسابٍ واحد تتميّز."""
    return stremio_servers().get(stremio_addon.host_key(host), "") or gate_label(gate)


def stremio_cfg_label(cfg):
    """اسم السيرفر لإضافةٍ يطلبها Stremio: كما ثُبّتت (بوابة حساب اليوزر إن لم يعرفه الدليل)."""
    lab = stremio_servers().get(stremio_addon.host_key(cfg.host), "")
    if lab:
        return lab
    rec = stremio_accounts.get(DATA_DIR, stremio_addon.host_key(cfg.host), cfg.user)
    acct = next((a for a in load_store().get("accounts", []) if rec and a.get("id") == rec.get("acct")), None)
    return gate_label(find_gate(acct, rec.get("gate"))) if acct else ""


def stremio_link(host, username, password):
    """رابط صفحة تثبيت Stremio ليوزرٍ على هوست — و"" لهوستٍ فارغ أو بياناتٍ لا تصلح (لا يُفشل شيئًا)."""
    try:
        tok = stremio_addon.make_token(DATA_DIR, host, username, password)
    except ValueError:
        return ""
    return stremio_addon.links(STREMIO_PUBLIC or f"https://{SITE_HOST}", tok)["page"]


def _row_host(gate, row):
    """هوست الصف: من سطره إن كان فيه — ما يصل العميل فعلًا، وفالكون يعرف هوسته من لوحته لحظة الإنشاء — وإلا
    من البوابة."""
    m = re.match(r"\s*Host\s+(\S+)", str((row or {}).get("line") or ""))
    return m.group(1) if m else gate.get("host", "")


def with_stremio(gate, rows):
    """يضيف لكل صفٍّ فيه يوزر وباسورد (الإنشاء والبحث) رابط تثبيت Stremio، وحساب Stremio الجاهز إن أُنشئ له."""
    full = [r for r in rows or [] if isinstance(r, dict) and r.get("username") and r.get("password")]
    for r in full:
        if not r.get("stremio"):
            link = stremio_link(_row_host(gate, r), r["username"], r["password"])
            if link:
                r["stremio"] = link
    by_host = {}
    for r in full:
        by_host.setdefault(stremio_addon.host_key(_row_host(gate, r)), []).append(r)
    for hk, rs in by_host.items():
        if not hk:
            continue
        accs = stremio_accounts.known(DATA_DIR, hk, [r["username"] for r in rs])
        for r in rs:
            a = accs.get(r["username"])
            if a:
                r["stremio_email"], r["stremio_pass"] = a["email"], a["password"]
                if a.get("addon_key"):             # إضافته مقفلةٌ على حسابه: رابط اليوزر العام لا يعمل
                    r.pop("stremio", None)
    return rows


# بريد حسابات Stremio على خادمنا (‏mail_inbox): المنفذ من XM_MAIL_PORT (‏25 في الحاوية؛ فارغ = لا استقبال)
MAIL_PORT = os.environ.get("XM_MAIL_PORT", "").strip()


def mail_domains():
    """دومينات الاستقبال: دومين Stremio + ما في XM_MAIL_DOMAINS (مفصولة بفاصلة)."""
    extra = [d.strip().lower() for d in os.environ.get("XM_MAIL_DOMAINS", "").split(",") if d.strip()]
    return [stremio_accounts.DOMAIN] + extra


def start_mail():
    """مستقبِل بريد عناوين حسابات Stremio (‏<اليوزر>@tv.ssouq.com) — يقبل عناوين حساباتنا وحدها. فشله (منفذٌ
    محجوز) لا يُسقط الموقع."""
    if not MAIL_PORT:
        return None
    try:
        srv = mail_inbox.start(DATA_DIR, int(MAIL_PORT), mail_domains(),
                               lambda addr: stremio_accounts.by_email(DATA_DIR, addr) is not None
                               or mail_inbox.is_registered(DATA_DIR, addr))
        print(f"بريد Stremio يستقبل على المنفذ {MAIL_PORT} لـ @{stremio_accounts.DOMAIN}", flush=True)
        return srv
    except (OSError, ValueError) as e:
        print(f"بريد Stremio لم يعمل (المنفذ {MAIL_PORT}): {e}", flush=True)
        return None


# تحويل الهوست: سيرفرٌ غيّر عنوانه ← حسابات Stremio عليه (لكل عميلٍ حساباته) تُخدَم من الجديد، دفعةً واحدة وبلا
# إعادة تثبيت: {حساب الأداة: {مفتاح الهوست القديم: الهوست الجديد}}
ROUTES_FILE = os.path.join(DATA_DIR, "stremio_routes.json")
_routes = {"mtime": None, "map": {}}
_routes_lock = threading.Lock()


def stremio_routes(acct_id=None):
    try:
        mtime = os.path.getmtime(ROUTES_FILE)
    except OSError:
        return {} if acct_id is not None else {}
    with _routes_lock:
        if _routes["mtime"] != mtime:
            try:
                with open(ROUTES_FILE, encoding="utf-8") as f:
                    d = json.load(f)
                _routes["map"] = d if isinstance(d, dict) else {}
            except (OSError, ValueError):
                _routes["map"] = {}
            _routes["mtime"] = mtime
        m = _routes["map"]
    return dict(m.get(acct_id) or {}) if acct_id is not None else m


def save_route(acct_id, old_hk, new_host):
    """يحفظ تحويل هوستٍ لحسابات عميل (‏new_host فارغ = يُلغى ويعود القديم)."""
    with _routes_lock:
        try:
            with open(ROUTES_FILE, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        mine = d.setdefault(acct_id, {})
        if new_host:
            mine[old_hk] = new_host
        else:
            mine.pop(old_hk, None)
        if not mine:
            d.pop(acct_id, None)
        tmp = ROUTES_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, ROUTES_FILE)
    stremio_addon.forget_lines()                 # خطوط المكتبات الموحدة بهوستها الجديد من أول طلب


def stremio_route(cfg):
    """الاشتراك على هوسته الحالي: حساب Stremio لعميلٍ حوّل هوست سيرفره ← الجديد (والمعرّفات كما كانت)."""
    hk = stremio_addon.host_key(cfg.host)
    acct_id = stremio_accounts.acct_of(DATA_DIR, hk, cfg.user)
    new = stremio_routes(acct_id).get(hk) if acct_id else None
    return stremio_addon.routed(cfg, new) if new else cfg


def stremio_cfg(tok):
    """رمز إضافة حسابٍ ← اشتراكه على هوسته الحالي (بعد التحويل)، أو None."""
    cfg = stremio_addon.read_token(DATA_DIR, tok) if tok else None
    return stremio_route(cfg) if cfg else None


STREMIO_ART = {k: f"/static/img/brands/{k}.webp" for k in ("smart", "falcon", "casper")}   # شعارات سيرفرات الدليل


def _stremio_gate(hk, rec=None):
    """(حساب الأداة، البوابة) لخطٍّ: بوابة حسابه المحفوظة، وإلا أول بوابةٍ على سيرفره، وإلا (None، None)."""
    accts = load_store().get("accounts", [])
    if rec and rec.get("acct"):
        a = next((a for a in accts if a.get("id") == rec["acct"]), None)
        g = find_gate(a, rec.get("gate")) if a else None
        if g:
            return a, g
    for a in accts:
        for g in a.get("gates") or []:
            if stremio_addon.host_key(g.get("host")) == hk:
                return a, g
    return None, None


def stremio_line(cfg, rec=None):
    """خطٌّ لصفّ «الحسابات» في Stremio: اشتراكه على هوسته الحالي، واسم سيرفره، وشعاره إن كان من سيرفرات الدليل."""
    a, g = _stremio_gate(stremio_addon.host_key(cfg.host), rec)
    art = STREMIO_ART.get(guide_sub_key(g, gate_guide(g, a.get("guide_url", "")))) if g else None
    return {"cfg": stremio_route(cfg), "label": stremio_cfg_label(cfg), "art": art or ""}


def stremio_lines(cfg, key=None):
    """خطوط «الحسابات» لإضافةٍ (برمزها قبل التحويل): صاحب حساب Stremio يعرضها كلها — هو ثم ما رُبط به بترتيب ربطه،
    كقائمة الحسابات في تطبيقات IPTV — والخط المرتبط ← None (صفّها عند صاحب حسابه، فلا يتكرّر)، ورابطٌ بلا حساب ← خطّه
    وحده. وإضافة حساب Nuvio (قفل رمزها قفله) ← خطوط حساب Nuvio (‏nuvio_lines)، ولو كان للخط حساب Stremio أيضًا."""
    hk = stremio_addon.host_key(cfg.host)
    if key and key == nuvio_accounts.addon_key(DATA_DIR, hk, cfg.user):
        return nuvio_lines(cfg)
    rec = stremio_accounts.get(DATA_DIR, hk, cfg.user)
    if not rec:
        return [stremio_line(cfg)]
    if rec.get("linked_to"):
        return None
    out = []
    for r in stremio_accounts.group(DATA_DIR, hk, cfg.user):
        c = stremio_addon.read_token(DATA_DIR, r["token"]) if r.get("token") else None
        if c:
            ln = stremio_line(c, r)
            if r.get("linked_to") and _ver(r.get("addon_v")) >= STREMIO_OWN_STREAMS:
                ln["own"] = True                # إضافته تعرض مصادره (زرٌّ باسمه فوق قائمة التشغيل)، فلا تتكرّر عند صاحبه
            out.append(ln)
    out = out or [stremio_line(cfg, rec)]
    out[0]["cats"] = stremio_categories.get(DATA_DIR, rec.get("acct"))   # تصنيفات سمارت سوق لحساب الأداة
    return out


STREMIO_OWN_STREAMS = (1, 5, 0)                 # من هذه النسخة تعرض إضافة الخط المرتبط مصادره في أعمال المكتبة الموحدة


def _ver(v):
    try:
        return tuple(int(x) for x in str(v or "").split("."))
    except ValueError:
        return ()


_warming = set()                                # حساباتٌ تُبنى مكتباتها الآن في الخلفية (لمعاينة التصنيفات)


def _warm_group(lines):
    sig = tuple((stremio_addon.line_hk(ln["cfg"]), ln["cfg"].user) for ln in lines)
    with _upd_lock:
        if sig in _warming:
            return
        _warming.add(sig)

    def run():
        try:
            stremio_addon.warm_library(lines)
        except Exception:
            pass
        finally:
            with _upd_lock:
                _warming.discard(sig)
    threading.Thread(target=run, daemon=True, name="stremio-cats-warm").start()


def stremio_categories_data(acct, cats=None):
    """صفحة «التصنيفات»: تصنيفات سمارت سوق للعميل، ومعاينتها على حساب Stremio من حساباته قوائمُه في الذاكرة — كم في كل
    تصنيف، وكم في «أخرى»، وأقسام اللوحات التي لم تدخل تصنيفًا (لتُضاف كلماتها). ‏cats: معاينةٌ قبل الحفظ."""
    saved = stremio_categories.get(DATA_DIR, acct["id"])
    cats = saved if cats is None else cats
    out = {"cats": cats, "edited": stremio_categories.edited(DATA_DIR, acct["id"]), "kinds": stremio_categories.KIND_AR,
           "others": stremio_categories.OTHERS, "preview": {}, "sample": "", "loading": False}
    for r in stremio_accounts.owned_all(DATA_DIR, acct["id"]):
        cfg = stremio_addon.read_token(DATA_DIR, r["token"]) if r.get("token") and not r.get("linked_to") else None
        lines = stremio_lines(cfg) if cfg else None
        lines = [{**lines[0], "cats": cats}] if lines else None   # معاينةٌ على سيرفر صاحب الحساب (لكل سيرفرٍ أقسامه وحده)
        if not lines or not any(all(stremio_addon.has_lists(ln["cfg"], k) for ln in lines) for k in stremio_addon.TYPES):
            continue
        out["sample"] = r.get("email") or r.get("username") or ""
        for kind in stremio_addon.TYPES:
            # مكتبةٌ في الذاكرة وحدها: الصفحة لا تنتظر بناءها (ثوانٍ ثقيلة) — تُبنى في الخلفية وتعيد الصفحة المعاينة بعد قليل
            lib = stremio_addon.cached_library(lines, kind)
            if lib is None:
                if all(stremio_addon.has_lists(ln["cfg"], kind) for ln in lines):
                    out["loading"] = True
                    _warm_group(lines)
                continue
            by = stremio_addon._cat_index(lines, lib, kind)["by"]
            loose = {}
            for w in by.get(stremio_categories.OTHERS_ID, []):
                for c in {x.cat for x in w.sources if x.cat}:
                    loose[c] = loose.get(c, 0) + 1
            out["preview"][kind] = {"total": len(lib.works), "counts": {k: len(v) for k, v in by.items()},
                                    "loose": sorted(loose.items(), key=lambda kv: -kv[1])[:20]}
        break
    return out


def stremio_group_of(cfg):
    """خطوط حساب Stremio لخطٍّ مرتبط (صاحبه أولًا) — تعرض بها إضافته مصادره في أعمال المكتبة؛ وغيره ← None."""
    hk = stremio_addon.host_key(cfg.host)
    rec = stremio_accounts.get(DATA_DIR, hk, cfg.user)
    if not rec or not rec.get("linked_to"):
        return None
    grp = stremio_accounts.group(DATA_DIR, hk, cfg.user)
    root = stremio_addon.read_token(DATA_DIR, grp[0]["token"]) if grp and grp[0].get("token") else None
    return stremio_lines(root) if root else None


def stremio_extras_data(acct):
    """«الإضافات الأخرى» للعميل، وحال آخر تثبيتٍ في السابقة، وعدد حسابات Stremio (الحساب مرةً مهما كثرت خطوطه)."""
    emails = {str(r.get("email", "")).lower() for r in stremio_accounts.owned_all(DATA_DIR, acct["id"]) if r.get("email")}
    return {"extras": stremio_extras.items(DATA_DIR, acct["id"]), "job": stremio_extras.job(acct["id"]), "accounts": len(emails)}


def stremio_hosts(acct):
    """هوستات حسابات Stremio للعميل: لكلٍّ عدد حساباته وهوسته كما في رموزها وتحويله إن وُجد."""
    routes, out = stremio_routes(acct["id"]), {}
    for r in stremio_accounts.owned_all(DATA_DIR, acct["id"]):
        cfg = stremio_addon.read_token(DATA_DIR, r.get("token")) if r.get("token") else None
        if not cfg:
            continue
        hk = stremio_addon.host_key(cfg.host)
        h = out.setdefault(hk, {"key": hk, "host": cfg.host, "count": 0, "to": routes.get(hk, ""), "gates": []})
        h["count"] += 1
        if r.get("gate") and r["gate"] not in h["gates"]:
            h["gates"].append(r["gate"])
    names = {g["id"]: g.get("name", "") for g in acct.get("gates") or []}
    for h in out.values():
        h["gates"] = [names.get(g, "") for g in h["gates"] if names.get(g)]
    return sorted(out.values(), key=lambda h: -h["count"])


def stremio_panels(acct):
    """روابط لوحات العميل لصفحة الإضافات: كل بوابةٍ بهوستها (ما يتصل به المشتركون) وعدد حسابات Stremio على سيرفرها
    (بعد التحويل)؛ وهوستاتٌ أخرى في الحسابات لا تطابق بوابة (خطوطٌ بهوستٍ من لوحتها)."""
    routes, hosts = stremio_routes(acct["id"]), stremio_hosts(acct)
    now = lambda h: stremio_addon.host_key(h["to"] or h["host"])     # سيرفر الحساب الآن
    gates, seen = [], set()
    for g in acct.get("gates") or []:
        hk = stremio_addon.host_key(g.get("host"))
        mine = [h for h in hosts if hk and now(h) == hk]
        seen.update(h["key"] for h in mine)
        gates.append({"id": g["id"], "name": g.get("name", ""), "host": stremio_addon.norm_host(g.get("host")) or "",
                      "count": sum(h["count"] for h in mine), "archive_only": bool(g.get("archive_only"))})
    others = [h for h in hosts if h["key"] not in seen]
    return {"gates": gates, "others": others, "routes": routes}


def _host_ok(cfgs, new):
    """هل يقبل الهوست الجديد يوزرًا من هذه (حتى 3)؟ ‏(True إن لم يكن ما يُجرَّب)."""
    if not cfgs:
        return True
    for cfg in cfgs[:3]:
        try:
            stremio_addon.account(stremio_addon.routed(cfg, new), fresh=True)
            return True
        except stremio_addon.XtreamError:
            continue
    return False


def stremio_panel_host(acct, gate_id, new_host, force=False):
    """«تغيير رابط اللوحة للجميع»: هوست بوابةٍ (ومثيلاتها على السيرفر نفسه) يصير الجديد — فاليوزرات الجديدة به — وكل
    حسابات Stremio للعميل على هذا السيرفر تعمل منه فورًا (تحويلٌ بلا إعادة تثبيت). يُجرَّب بيوزرٍ منها أولًا (إلا
    force). ← (عدد الحسابات، عدد البوابات، الهوست الجديد). ‏ValueError برسالةٍ للعرض."""
    gate = find_gate(acct, gate_id)
    if not gate:
        raise ValueError("البوابة غير موجودة")
    cur = stremio_addon.norm_host(gate.get("host"))
    if not cur:
        raise ValueError("البوابة بلا هوست — أضِفه من إعداد البوابة")
    new = stremio_addon.norm_host(new_host) if str(new_host or "").strip() else None
    if not new:
        raise ValueError("هوستٌ غير صالح — مثل http://new.example:80")
    cur_hk, new_hk = stremio_addon.host_key(cur), stremio_addon.host_key(new)
    routes = stremio_routes(acct["id"])
    origins, cfgs = set(), []                    # حسابات السيرفر الآن (بهوستها الأصلي أو محوَّلةً إليه)
    for r in stremio_accounts.owned_all(DATA_DIR, acct["id"]):
        cfg = stremio_addon.read_token(DATA_DIR, r.get("token")) if r.get("token") else None
        if not cfg:
            continue
        hk = stremio_addon.host_key(cfg.host)
        if stremio_addon.host_key(routes.get(hk) or cfg.host) == cur_hk:
            origins.add(hk)
            cfgs.append(cfg)
    if new != cur and not force and not _host_ok(cfgs, new):
        raise ValueError(f"الهوست الجديد لم يقبل يوزرات الحسابات (جُرّب {min(3, len(cfgs))}) — تأكّد منه")
    for hk in origins:                           # كلٌّ إلى الجديد (ومن عاد إلى هوسته الأصلي بلا تحويل)
        save_route(acct["id"], hk, "" if hk == new_hk and new == _origin_host(cfgs, hk) else new)
    with _lock:
        st = load_store()
        a = next((x for x in st.get("accounts", []) if x.get("id") == acct["id"]), None)
        n_gates = 0
        for g in (a or {}).get("gates") or []:
            if stremio_addon.host_key(g.get("host")) == cur_hk:
                g["host"] = new
                n_gates += 1
        if n_gates:
            save_store(st)
    return len(cfgs), n_gates, new


def _origin_host(cfgs, hk):
    return next((c.host for c in cfgs if stremio_addon.host_key(c.host) == hk), None)


def stremio_set_host(acct, old_hk, new_host, force=False):
    """«تغيير الهوست» لكل حسابات Stremio للعميل على سيرفرٍ دفعةً واحدة: تُخدَم من الهوست الجديد فورًا (بلا إعادة
    تثبيت، والمكتبة و«تابع المشاهدة» كما هي). يُجرَّب الجديد أولًا بيوزراتٍ منها — لا يُحفظ هوستٌ لا يقبلها (إلا
    force). فارغ أو الهوست الأصلي = يُلغى التحويل. ← (عدد الحسابات، الهوست المحفوظ). ‏ValueError برسالةٍ للعرض."""
    recs = []
    for r in stremio_accounts.owned_all(DATA_DIR, acct["id"]):
        cfg = stremio_addon.read_token(DATA_DIR, r.get("token")) if r.get("token") else None
        if cfg and stremio_addon.host_key(cfg.host) == old_hk:
            recs.append(cfg)
    if not recs:
        raise ValueError("لا حسابات Stremio على هذا الهوست")
    new = stremio_addon.norm_host(new_host) if str(new_host or "").strip() else ""
    if str(new_host or "").strip() and not new:
        raise ValueError("هوستٌ غير صالح — مثل http://new.example:80")
    if not new or new == recs[0].host:
        save_route(acct["id"], old_hk, "")
        return len(recs), ""
    if not force:
        tried, ok = recs[:3], 0
        for cfg in tried:
            try:
                stremio_addon.account(stremio_addon.routed(cfg, new), fresh=True)
                ok += 1
                break
            except stremio_addon.XtreamError:
                continue
        if not ok:
            raise ValueError(f"الهوست الجديد لم يقبل يوزرات الحسابات (جُرّب {len(tried)}) — تأكّد منه")
    save_route(acct["id"], old_hk, new)
    return len(recs), new


STREMIO_WARM_EVERY = int(os.environ.get("STREMIO_WARM_EVERY", "1200"))   # ثوانٍ؛ 0 = بلا تحميلٍ مسبق


def stremio_warm_cfgs():
    """اشتراكٌ لكل سيرفرٍ في حسابات Stremio (أحدث حسابٍ لم يرفضه السيرفر، على هوسته بعد التحويل) — تُحمَّل به
    قوائم باقته مسبقًا فيجدها البحث والتصفّح."""
    best = {}
    nuvio = [r for r in nuvio_accounts.all_records(DATA_DIR) if r.get("status") != "off"]
    for r in stremio_accounts.all_records(DATA_DIR) + nuvio:       # وحسابات Nuvio وخطوطها المرتبطة
        cfg = stremio_cfg(r.get("token")) if r.get("token") else None
        if not cfg:
            continue
        hk, score = stremio_addon.host_key(cfg.host), (r.get("status") != "رُفض", r.get("ts") or 0)
        if hk not in best or score > best[hk][0]:
            best[hk] = (score, cfg)
    return [cfg for _, cfg in best.values()]


def stremio_group_lines():
    """خطوط كل حساب Stremio (صاحبه أولًا) — تُبنى مكتباتها الموحدة مسبقًا (ما كانت قوائم خطوطه في الذاكرة)."""
    out, seen = [], set()
    for r in stremio_accounts.all_records(DATA_DIR):
        if r.get("linked_to") or not r.get("token"):
            continue
        cfg = stremio_addon.read_token(DATA_DIR, r["token"])
        lines = stremio_lines(cfg) if cfg else None
        sig = tuple((stremio_addon.host_key(ln["cfg"].host), ln["cfg"].user) for ln in lines or [])
        if lines and sig not in seen:
            seen.add(sig)
            out.append(lines)
    for r in nuvio_accounts.all_records(DATA_DIR):                # وحسابات Nuvio (صاحبها ثم خطوطه)
        if r.get("linked_to") or not r.get("token") or r.get("status") == "off":
            continue
        cfg = stremio_addon.read_token(DATA_DIR, r["token"])
        lines = nuvio_lines(cfg) if cfg else None
        sig = tuple((stremio_addon.host_key(ln["cfg"].host), ln["cfg"].user) for ln in lines or [])
        if lines and sig not in seen:
            seen.add(sig)
            out.append(lines)
    return out


def start_stremio_warm():
    """قوائم سيرفرات الحسابات في الذاكرة من التشغيل وتُجدَّد كل حين (‏STREMIO_WARM_EVERY) — البحث فوريٌّ من أول طلب."""
    stremio_addon.disk_dir(DATA_DIR)                     # نسخ القوائم على القرص: تُعرض فور إعادة التشغيل
    if STREMIO_WARM_EVERY <= 0:
        return

    def run():
        while True:
            try:
                for cfg in stremio_warm_cfgs():
                    stremio_addon.warm(cfg)
                for lines in stremio_group_lines():     # ومكتبات الحسابات الموحدة (المطابقة مسبقًا)
                    stremio_addon.warm_library(lines)
            except Exception as e:                      # لا يُسقط شيئًا
                print(f"تحميل قوائم Stremio مسبقًا: {e}", flush=True)
            time.sleep(STREMIO_WARM_EVERY)
    threading.Thread(target=run, daemon=True, name="stremio-warm").start()


def start_stremio_genres():
    """تصنيفات الأفلام من تفاصيلها في الخلفية (سيرفراتٌ لا تذكرها في القائمة، فيجد «جريمة» كل أفلامها): دفعةٌ لكل سيرفر
    بالتناوب، بتمهّل (‏STREMIO_GENRE_RPS، ‏0 = لا)، ومن قوائم الذاكرة وحدها؛ وما اكتمل ينتظر التحميل المسبق التالي."""
    if stremio_addon.GENRE_RPS <= 0 or STREMIO_WARM_EVERY <= 0:
        return

    def run():
        time.sleep(300)                                 # بعد أول تحميلٍ مسبق للقوائم (والخادم مستقر)
        while True:
            n = 0
            with _upd_lock:
                busy = any(j.get("running") for j in _upd_jobs.values())
            if busy:                                    # «تحديث الإضافة لكل الحسابات» يحمّل اللوحات: لا نزاحمه عليها
                time.sleep(30)
                continue
            try:
                for cfg in stremio_warm_cfgs():
                    n += stremio_addon.crawl_genres(cfg, DATA_DIR, stop=lambda: any(j.get("running") for j in _upd_jobs.values()))
            except Exception as e:                      # لا يُسقط شيئًا
                print(f"تصنيفات أفلام Stremio: {e}", flush=True)
            time.sleep(5 if n else max(STREMIO_WARM_EVERY, 600))
    threading.Thread(target=run, daemon=True, name="stremio-genres").start()


def stremio_token_ok(cfg, key):
    """رمز إضافةٍ ساري؟ يوزرٌ حسابه الجاهز مقفل: رمز قفله الحالي وحده (رابط اليوزر العام ونسخٌ نُقلت بقفلٍ قديم
    تتوقف)؛ وغير المقفل: رمزه العام كما كان. ورابط إضافته في Nuvio بقفله هو (يتوقف بإلغاء تفعيله أو إعادة ربطه)."""
    hk = stremio_addon.host_key(cfg.host)
    return key == stremio_accounts.addon_key(DATA_DIR, hk, cfg.user) or bool(key and key == nuvio_accounts.addon_key(DATA_DIR, hk, cfg.user))


# ---------- الأجهزة المتزامنة (نسخة «session» من الإضافة — stremio_sessions، وdocs/stremio-addon.md القسم 22) ----------
def stremio_session_lines(acct):
    """خطوط العميل (Stremio وNuvio، والمرتبطة) ← {مفتاح الجلسات «هوست|يوزر»: {username, gate, platforms, token}}."""
    out = {}

    def add(r, plat):
        if not r.get("host") or not r.get("username"):
            return
        k = stremio_sessions.account_key(r["host"], r["username"])
        e = out.setdefault(k, {"username": r["username"], "gate": "", "platforms": [], "token": r.get("token") or ""})
        g = find_gate(acct, r.get("gate")) if r.get("gate") else None
        e["gate"] = e["gate"] or ((g or {}).get("name") or "")
        e["token"] = e["token"] or r.get("token") or ""
        if plat not in e["platforms"]:
            e["platforms"].append(plat)
    for r in stremio_accounts.owned_all(DATA_DIR, acct["id"]):
        add(r, "Stremio")
    for r in nuvio_accounts.owned(DATA_DIR, acct["id"]):
        for x in nuvio_accounts.group(DATA_DIR, r.get("host", ""), r.get("username", "")) or [r]:
            add({**x, "gate": x.get("gate") or r.get("gate")}, "Nuvio")
    return out


def stremio_sessions_data(acct):
    """صفحة «الأجهزة»: المهلة، وخطوط العميل بنسختها وحدّها (وحدّ لوحتها إن عُرف)، وجلساتها."""
    lines = stremio_session_lines(acct)
    conf = stremio_sessions.accounts()
    rows = []
    for k, e in sorted(lines.items(), key=lambda kv: kv[1]["username"]):
        a = conf.get(k) or {}
        cfg = stremio_addon.read_token(DATA_DIR, e["token"]) if e["token"] else None
        pm = None
        if cfg:
            with stremio_addon._lock:
                hit = stremio_addon._accounts.get(cfg)
            pm = stremio_addon._int(hit[1].get("max_connections"), 0) or None if hit else None
        rows.append({"key": k, "username": e["username"], "gate": e["gate"], "platforms": e["platforms"],
                     "variant": a.get("variant") if a.get("variant") in stremio_sessions.VARIANTS else "standard",
                     "max_devices": a.get("max_devices"), "panel_max": pm or a.get("panel_max"), "version": a.get("version") or 1})
    users = {k: e["username"] for k, e in lines.items()}
    sess = [{**x, "username": users.get(x["account"], "")} for x in stremio_sessions.sessions(list(lines))]
    den = [{**x, "username": users.get(x["account"], ""), "at": int(x.get("at") or 0)} for x in stremio_sessions.denied(list(lines))[:100]]
    return {"settings": stremio_sessions.settings(acct["id"]), "accounts": rows, "sessions": sess, "denied": den,
            "variants": list(stremio_sessions.VARIANTS)}


def stremio_sessions_post(acct, req):
    """تعديلٌ من صفحة «الأجهزة» ← بياناتها. ‏ValueError برسالةٍ للعرض. لا يمسّ إلا خطوط هذا العميل وجلساتها."""
    lines = stremio_session_lines(acct)
    act = str(req.get("action") or "")
    if act == "settings":
        hrs = lambda v: None if v in (None, "") else round(float(v) * 3600)   # noqa: E731 — بالساعات من الصفحة
        try:
            mins = req.get("grace_min")
            stremio_sessions.set_settings(acct["id"], hrs(req.get("timeout_vod_h")), hrs(req.get("timeout_live_h")), req.get("default_max"),
                                          None if req.get("roaming") is None else bool(req.get("roaming")),
                                          req.get("on_limit") or None, None if mins in (None, "") else round(float(mins) * 60))
        except (TypeError, ValueError) as e:
            raise ValueError(str(e) or "قيمةٌ غير صالحة")
    elif act in ("account", "logout_all"):
        k = str(req.get("key") or "")
        if k not in lines:
            raise ValueError("الخط ليس من خطوطك")
        if act == "logout_all":
            stremio_sessions.set_account(k, owner=acct["id"])
            stremio_sessions.logout_all(k)
        else:
            mx = req.get("max_devices")
            stremio_sessions.set_account(k, owner=acct["id"], variant=req.get("variant") or None,
                                         max_devices=None if mx in (None, "") else mx)
    elif act == "revoke":
        sid = str(req.get("session_id") or "")
        if stremio_sessions.session_account(sid) not in lines:
            raise ValueError("الجلسة غير موجودة")
        stremio_sessions.revoke(sid)
    else:
        raise ValueError("طلبٌ غير معروف")
    return stremio_sessions_data(acct)


# ---------- حسابات Nuvio (مسارٌ مستقل عن Stremio — nuvio_accounts، وdocs/nuvio.md) ----------
NUVIO_NAME = "سمارت سوق"


def nuvio_lines(cfg):
    """خطوط حساب Nuvio لإضافته الواحدة: صاحبه ثم ما رُبط به بترتيب ربطه — لكلٍّ أقسامه وحده في الإضافة نفسها («أفلام (سمارت)» ·
    «أفلام (فالكون)»، لا دمج)، وبتصنيفات حساب الأداة الذي أنشأه."""
    out = []
    for r in nuvio_accounts.group(DATA_DIR, stremio_addon.host_key(cfg.host), cfg.user):
        c = stremio_addon.read_token(DATA_DIR, r["token"]) if r.get("token") else None
        if c:
            out.append(stremio_line(c, r))
    out = out or [stremio_line(cfg)]
    own = nuvio_accounts.owner(DATA_DIR, stremio_addon.host_key(cfg.host), cfg.user) or {}
    out[0]["nuvio"] = True                      # كتالوجاتها لكل سيرفر: «مسلسلات (سمارت)» · «أفلام (سمارت)» · «بث مباشر (سمارت)»
    out[0]["cats"] = stremio_categories.get(DATA_DIR, own.get("acct"))
    return out


# ---- واجهة Nuvio للعميل: تُضبط من الأداة بدوال مزامنة تطبيقاتهم (الجوال والتلفاز معًا) ----
# لكل سيرفرٍ أقسامه وحده (لا دمج): «مسلسلات (سمارت)» · «أفلام (سمارت)» · «بث مباشر (سمارت)» مجموعاتٌ مثبّتةٌ أعلى الرئيسية ثم سيرفرٌ
# بعده. في المسلسلات والأفلام مجلد «الكل» ثم أحدث سنة ثم مجلدٌ لكل تصنيفٍ رئيسي (صورةٌ مرسومة باسمه وعدده) تبويباته «الكل»
# وفرعيّاته؛ وفي البث المباشر بطاقةٌ عريضة لكل قسمٍ في اللوحة («MBC» · «MBC HD») بشعار شركته تفتح قنواته. وتحتها «أحدث
# المسلسلات (سمارت)» … و«حساباتي» آخرها. وما للعميل من مجموعاتٍ وترتيب يبقى، وصفوف Cinemeta تُطفأ أول مرة.
NUVIO_COLL = "ssouq_"
NUVIO_WORD = {"series": "مسلسلات", "movie": "أفلام", "tv": "قنوات"}
NUVIO_LATEST = {"series": "أحدث المسلسلات", "movie": "أحدث الأفلام"}
NUVIO_GROUPS_MAX = 150
NUVIO_HIDE = {"com.linvo.cinemeta": [(t, c) for c in ("top", "year", "imdbRating") for t in ("movie", "series")]}
# مسافةٌ عريضة بعد كل عنوانٍ عربي: Nuvio يقيس العنوان أضيق قليلًا من رسمه فينزل آخر حرفٍ سطرًا («الك» ثم «ل»)؛ والمسافة في آخر
# السطر لا تُرسم ولا تُلفّ، فيتّسع العنوان لحروفه
NUVIO_TAIL = "\u2003"


def _nt(title):
    t = str(title or "")
    return t if not t or t.endswith(NUVIO_TAIL) else t + NUVIO_TAIL


def nuvio_layout(acct_id, lines):
    """(المجموعات، صفوف الرئيسية بترتيبها) لإضافة حساب Nuvio (انظر أعلاه) — تصنيفات حساب الأداة، وأعدادها من مكتبة كل سيرفرٍ
    إن كانت جاهزة (وإلا المجلدات كلها بلا أعداد، وللقنوات مجلدٌ واحد)."""
    mid = stremio_addon.manifest_id(lines[0]["cfg"])
    poster = stremio_addon._poster_maker(DATA_DIR, STREMIO_PUBLIC or f"https://{SITE_HOST}")
    cats = stremio_categories.get(DATA_DIR, acct_id)
    item = lambda key, **kw: {"key": key, "addon_id": "", "type": "", "catalog_id": "", "enabled": True, "custom_title": "",   # noqa: E731
                              "is_collection": False, "collection_id": "", **kw}
    colls, latest = [], []
    for ln, sfx in stremio_addon._books([{**lines[0], "cats": cats}] + list(lines[1:])):
        lab, one = ln.get("label") or NUVIO_NAME, [ln]
        for kind in ("series", "movie", "tv"):
            cid, base, word = stremio_addon.CATALOG[kind] + sfx, f"{NUVIO_COLL}{kind}{sfx}", NUVIO_WORD[kind]
            lib = stremio_addon.cached_library(one, kind)

            def src(catalog, genre=None, kind=kind):
                return {"provider": "addon", "addonId": mid, "type": kind, "catalogId": catalog, **({"genre": genre} if genre else {})}

            def folder(fid, title, cover, sources, shape="square", base=base):
                return {"id": f"{base}_{fid}", "title": _nt(title), "coverImageUrl": cover, "tileShape": shape, "hideTitle": False,
                        "sources": sources}
            if kind == "tv":                             # بطاقةٌ بشعار كل قسمٍ في اللوحة، والقنوات داخلها
                folders = [folder("g" + hashlib.sha1(g.encode("utf-8")).hexdigest()[:10], g, stremio_addon.group_poster(g, ws, poster),
                                  [src(cid, g)], "landscape") for g, ws in (stremio_addon._groups(one, lib) if lib else [])[:NUVIO_GROUPS_MAX]]
                folders = folders or [folder("all", "الكل", poster("الكل", 0, "", word, True), [src(cid)], "landscape")]
            else:
                by = stremio_addon._cat_index(one, lib, kind)["by"] if lib else None
                folders = [folder("all", "الكل", poster("الكل", len(lib.latest) if lib else 0, "", word), [src(cid)])]
                if kind in stremio_addon.YEARS:          # وأحدث سنة («2026»): جديد السنة بضغطة — وكل السنوات في «اكتشف» ← «حسب السنة»
                    now_y = str(datetime.date.today().year)
                    yrs = [(y, n) for y, n in stremio_addon.years_of(lib) if y <= now_y] if lib else []
                    y, n = yrs[0] if yrs else (now_y, None)
                    folders.append(folder(f"y{y}", y, poster(y, n or 0, "", word), [src(cid, y)]))
                for c in stremio_categories.mains(cats, kind):   # التصنيف الرئيسي: تبويب «الكل» ثم فرعيّاته
                    n = len(by.get(c["id"]) or ()) if by is not None else None
                    if by is not None and not n:
                        continue
                    main = stremio_addon.MAIN_PREFIX + c["id"] + sfx
                    subs = stremio_addon.main_tabs([{**ln, "cats": cats}], lib, kind, c["id"], by) if by is not None else []
                    tabs = [src(main, stremio_addon.ALL)] + [src(main, x) for x, _ in subs] if subs else [src(cid, c["name"])]
                    folders.append(folder(c["id"], c["name"], poster(c["name"], n or 0, "", word), tabs))
                if by and by.get(stremio_categories.OTHERS_ID):
                    folders.append(folder("others", stremio_categories.OTHERS, poster(stremio_categories.OTHERS, len(by[stremio_categories.OTHERS_ID]),
                                                                                      "", word), [src(cid, stremio_categories.OTHERS)]))
                latest.append(item(f"{mid}:{kind}:{cid}", addon_id=mid, type=kind, catalog_id=cid,
                                   custom_title=_nt(f"{NUVIO_LATEST[kind]} ({lab})")))
            colls.append({"id": base, "title": _nt(f"{stremio_addon.SECTION_AR[kind]} ({lab})"), "pinToTop": True,
                          "viewMode": "TABBED_GRID", "showAllTab": False, "folders": folders})
    rows = [item(f"collection_{c['id']}", is_collection=True, collection_id=c["id"]) for c in colls] + latest
    rows.append(item(f"{mid}:{stremio_addon.ACCOUNTS}:{stremio_addon.ACCOUNTS_ID}", addon_id=mid, type=stremio_addon.ACCOUNTS,
                     catalog_id=stremio_addon.ACCOUNTS_ID, custom_title=_nt("حساباتي")))
    return colls, rows


def nuvio_home(rec, sess=None):
    """يضبط واجهة Nuvio لحساب (المجموعات وترتيب الرئيسية) ويحفظ وقتها — ‏NuvioError إن تعثّر خادمهم."""
    cfg = stremio_addon.read_token(DATA_DIR, rec.get("token")) if rec.get("token") else None
    lines = nuvio_lines(cfg) if cfg else None
    if not lines:
        raise ValueError("بيانات خطوط هذا الحساب غير محفوظة")
    colls, ours = nuvio_layout(rec.get("acct"), lines)
    sess = sess or nuvio_accounts.login(rec["email"], rec["password"])
    theirs = [c for c in nuvio_accounts.pull_collections(sess) if isinstance(c, dict) and not str(c.get("id", "")).startswith(NUVIO_COLL)]
    nuvio_accounts.push_collections(sess, colls + theirs)
    home = nuvio_accounts.pull_home(sess)
    mine = lambda i: str(i.get("collection_id") or "").startswith(NUVIO_COLL) or str(i.get("key") or "").startswith("com.ssouq.xtream.")   # noqa: E731
    keep = sorted((i for i in home.get("items") or [] if isinstance(i, dict) and not mine(i)), key=lambda i: i.get("order") or 0)
    known = {i.get("key") for i in keep}
    for aid, cats in NUVIO_HIDE.items():                 # صفوف Cinemeta: تُطفأ أول مرة، وما أعاده العميل يبقى كما اختار
        keep += [{"key": f"{aid}:{t}:{c}", "addon_id": aid, "type": t, "catalog_id": c, "enabled": False, "custom_title": "",
                  "is_collection": False, "collection_id": ""} for t, c in cats if f"{aid}:{t}:{c}" not in known]
    items = [{**i, "order": n} for n, i in enumerate(ours + keep)]
    nuvio_accounts.push_home(sess, {**home, "show_catalog_type": False,
                                    "hide_unreleased_content": bool(home.get("hide_unreleased_content")), "items": items})
    return nuvio_accounts.put(DATA_DIR, rec["host"], rec["username"], home_at=int(time.time()), home_err="")


def _nuvio_home_safe(rec, sess=None):
    """واجهة الحساب بلا أن يُسقط تعثّرها إنشاءه أو تحديث إضافته (يُحفظ السبب ويظهر في بطاقته)."""
    try:
        return nuvio_home(rec, sess)
    except (nuvio_accounts.NuvioError, ValueError, stremio_addon.XtreamError) as e:
        return nuvio_accounts.put(DATA_DIR, rec["host"], rec["username"], home_err=str(e)[:200])


def _nuvio_ours(url):
    """رابط إضافتنا في قائمة إضافات Nuvio (أي نسخةٍ سابقة منه) — يُستبدل ولا يتكرّر."""
    return "/stremio/" in url and url.endswith("/manifest.json") and any(
        url.startswith(b) for b in {STREMIO_PUBLIC or f"https://{SITE_HOST}", f"https://{SITE_HOST}"})


def _nuvio_install(rec, tok):
    """يسجّل الدخول بحساب العميل ويثبّت إضافتنا (برمزها) أول قائمة إضافاته — ← جلسته."""
    base = STREMIO_PUBLIC or f"https://{SITE_HOST}"
    sess = nuvio_accounts.login(rec["email"], rec["password"])
    nuvio_accounts.install(sess, stremio_addon.links(base, tok)["manifest"], NUVIO_NAME, _nuvio_ours)
    return sess


def nuvio_account(acct, gate, username, password, line="", email=None, nuvio_password=None):
    """حساب Nuvio جاهز ليوزر بوابة، كحساب Stremio الجاهز: الإيميل اليوزر على دومين المتجر وكلمة المرور باسورده (و«A» إن
    رفضها Nuvio) — أو إيميلٌ وكلمة مرور يختارهما الموظف (‏email · nuvio_password) — وإضافتنا مثبّتةٌ فيه برابطٍ مقفلٍ عليه.
    ← (الحساب، أُنشئ الآن؟). ‏ValueError · NuvioError · XtreamError برسالةٍ للعرض."""
    host = _row_host(gate, {"line": line})
    hk = stremio_addon.host_key(host)
    if not hk or not username or not password:
        raise ValueError("اختر يوزرًا من البحث")
    old = nuvio_accounts.get(DATA_DIR, hk, username)
    if old and old.get("linked_to"):
        raise ValueError(f"اليوزر {username} مرتبطٌ بحساب Nuvio آخر — افصله من بطاقته أولًا")
    if old and email:
        raise ValueError(f"لليوزر {username} حساب Nuvio من قبل ({old.get('email')}) — اربط خطوطًا أخرى به من بطاقته")
    if old and old.get("status") != "off":
        if not old.get("addon_at") and old.get("token"):     # حُفظ الحساب وتعثّر تثبيت إضافته: يُكمَل الآن
            sess = _nuvio_install(old, old["token"])
            old = nuvio_accounts.put(DATA_DIR, hk, username, addon_at=int(time.time()), addon_v=stremio_addon.VERSION)
            old = _nuvio_home_safe(old, sess)
        return old, False
    email = old["email"] if old else (email or nuvio_accounts.email_for(username))
    stremio_addon.account(stremio_addon.Cfg(host, username, password))   # اليوزر يعمل على سيرفره قبل أي حساب
    if old:
        sess, pw = nuvio_accounts.register(email, old["password"])
    else:
        sess, pw = nuvio_accounts.register(email, nuvio_password or password, exact=bool(nuvio_password))
    key = secrets.token_urlsafe(9)
    tok = stremio_addon.make_token(DATA_DIR, host, username, password, key=key)
    nuvio_accounts.put(DATA_DIR, hk, username, email=email, password=pw, user_id=sess["user_id"], token=tok,
                       addon_key=key, acct=acct.get("id"), gate=gate.get("id"), status="active")
    nuvio_accounts.install(sess, stremio_addon.links(STREMIO_PUBLIC or f"https://{SITE_HOST}", tok)["manifest"], NUVIO_NAME, _nuvio_ours)
    rec = nuvio_accounts.put(DATA_DIR, hk, username, addon_at=int(time.time()), addon_v=stremio_addon.VERSION)
    return _nuvio_home_safe(rec, sess), old is None


def nuvio_custom(acct, gate, email, password, line_username, line_password, line=""):
    """«حساب Nuvio بإيميلٍ تختاره»: إيميلٌ وكلمة مرور يختارهما الموظف، أول خطوطه يوزرٌ موجود في بوابة (وتُربط به بعده
    خطوط بواباتٍ أخرى بـ«ربط خط آخر»). ← الحساب. ‏ValueError · NuvioError · XtreamError برسالةٍ للعرض."""
    full = nuvio_accounts.custom_email(email)
    nuvio_accounts.custom_password(password)
    if nuvio_accounts.email_taken(DATA_DIR, full):
        raise ValueError(f"الإيميل {full} لحساب Nuvio آخر عندنا — اختر اسمًا آخر، أو اربط الخط بذلك الحساب")
    rec, _ = nuvio_account(acct, gate, line_username, line_password, line, email=full, nuvio_password=password)
    return rec


def nuvio_link_line(acct, gate_id, username, line_gate, line_username, line_password, line=""):
    """«ربط خط آخر»: خطٌّ من بوابةٍ أخرى في حساب Nuvio نفسه — إضافته الواحدة تعرض مكتبةً موحدة بمحتوى كل خطوطه، فلا
    يُثبَّت شيءٌ جديد في Nuvio. ← (الخط، رُبط الآن؟). ‏ValueError · XtreamError برسالةٍ للعرض."""
    main = _nuvio_main(acct, gate_id, username)              # من بطاقة أي خطٍّ في الحساب
    if not line_gate:
        raise ValueError("اختر بوابة الخط")
    host = _row_host(line_gate, {"line": line})
    hk = stremio_addon.host_key(host)
    if not hk or not line_username or not line_password:
        raise ValueError("اختر خطًّا من البحث")
    root = nuvio_accounts.root_key(main)
    old = nuvio_accounts.get(DATA_DIR, hk, line_username)
    if old:
        if old.get("linked_to") == root:
            return old, False
        if f"{hk}|{line_username}" == root:
            raise ValueError("هذا الخط صاحب الحساب نفسه")
        raise ValueError(f"لليوزر {line_username} حساب Nuvio من قبل" + (" (مرتبطٌ بحسابٍ آخر)" if old.get("linked_to") else f" ({old.get('email')})"))
    grp = nuvio_accounts.group(DATA_DIR, main["host"], main["username"])
    if len(grp) >= stremio_accounts.MAX_LINES:
        raise ValueError(f"بلغ الحساب حدّه ({stremio_accounts.MAX_LINES} خطوط)")
    stremio_addon.account(stremio_addon.Cfg(host, line_username, line_password))   # الخط يعمل على سيرفره
    rec = nuvio_accounts.put(DATA_DIR, hk, line_username, linked_to=root, acct=acct.get("id"), gate=line_gate.get("id"),
                             token=stremio_addon.make_token(DATA_DIR, host, line_username, line_password), status="linked")
    stremio_addon.forget_lines()                 # المكتبة الموحدة بالخط الجديد من أول طلب
    _nuvio_home_safe(nuvio_accounts.get(DATA_DIR, main["host"], main["username"]) or main)   # ومجلدات تصنيفاته بأعداده الجديدة
    return rec, True


def nuvio_unlink(acct, gate_id, username):
    """«فصل الخط»: يخرج خطٌّ مرتبط من حساب Nuvio (ويبقى اليوزر في البوابة). ← الحساب الذي كان فيه."""
    rec = _nuvio_owned(acct, gate_id, username)
    if not rec.get("linked_to"):
        raise ValueError("هذا صاحب الحساب — لا يُفصل (ألغِ تفعيله إن أردت)")
    nuvio_accounts.remove(DATA_DIR, rec["host"], username)
    stremio_addon.forget_lines()
    host, _, user = rec["linked_to"].partition("|")
    main = nuvio_accounts.get(DATA_DIR, host, user)
    return _nuvio_home_safe(main) if main and main.get("status") != "off" else (main or {})


def _nuvio_owned(acct, gate_id, username):
    rec = next((r for r in nuvio_accounts.owned(DATA_DIR, acct["id"], gate_id) if r.get("username") == username), None)
    if not rec:
        raise ValueError("لا حساب Nuvio لهذا اليوزر")
    return rec


def _nuvio_main(acct, gate_id, username):
    """صاحب حساب Nuvio الذي فيه هذا الخط (هو نفسه، أو صاحب الحساب لخطٍّ مرتبط)."""
    rec = _nuvio_owned(acct, gate_id, username)
    if not rec.get("linked_to"):
        return rec
    host, _, user = rec["linked_to"].partition("|")
    main = nuvio_accounts.get(DATA_DIR, host, user)
    if not main or main.get("acct") != acct["id"]:
        raise ValueError("لا حساب Nuvio لهذا اليوزر")
    return main


def nuvio_reinstall(acct, gate_id, username, relink=False):
    """«تحديث الإضافة» (رابطها نفسه أول القائمة)، و«إعادة الربط» (‏relink: رابطٌ جديد يُبطل القديم، ويعيد تفعيل ما أُلغي).
    لخطٍّ مرتبط: لحساب صاحبه."""
    rec = _nuvio_main(acct, gate_id, username)
    username = rec["username"]
    tok, key = rec.get("token"), rec.get("addon_key")
    if relink or rec.get("status") == "off" or not tok:
        cfg = stremio_addon.read_token(DATA_DIR, tok) if tok else None
        if not cfg:
            raise ValueError("بيانات خط هذا الحساب غير محفوظة — أنشئه من البحث من جديد")
        key = secrets.token_urlsafe(9)
        tok = stremio_addon.make_token(DATA_DIR, cfg.origin or cfg.host, cfg.user, cfg.pw, key=key)
        nuvio_accounts.put(DATA_DIR, rec["host"], username, token=tok, addon_key=key, status="active")
        rec = {**rec, "token": tok}
    sess = _nuvio_install(rec, tok)
    rec = nuvio_accounts.put(DATA_DIR, rec["host"], username, addon_at=int(time.time()), addon_v=stremio_addon.VERSION, status="active")
    return _nuvio_home_safe(rec, sess)                  # والواجهة بأحدث التصنيفات وأعدادها


def nuvio_disable(acct, gate_id, username):
    """«إلغاء التفعيل»: إضافتنا تُزال من حسابه في Nuvio ورابطها يتوقف (والحساب نفسه يبقى، و«إعادة الربط» تعيده).
    لخطٍّ مرتبط: لحساب صاحبه."""
    rec = _nuvio_main(acct, gate_id, username)
    username = rec["username"]
    try:
        nuvio_accounts.uninstall(nuvio_accounts.login(rec["email"], rec["password"]), _nuvio_ours)
    finally:
        nuvio_accounts.put(DATA_DIR, rec["host"], username, status="off", addon_key=secrets.token_urlsafe(9), off_at=int(time.time()))
    return nuvio_accounts.get(DATA_DIR, rec["host"], username)


def stremio_inspect(acct, gate_id, username, q, platform="stremio"):
    """«فحص عمل»: لماذا لم يظهر عملٌ (أو مصدرٌ له) في إضافة حسابٍ من حسابات هذا العميل — خطوط الحساب كله (لخطٍّ مرتبط: حساب
    صاحبه) وما في قائمة كلٍّ منها وفي الإضافة لكل سيرفرٍ وحده (‏stremio_addon.inspect_work). ‏ValueError لا حساب."""
    if platform == "nuvio":
        main = _nuvio_main(acct, gate_id, username)
        cfg = stremio_addon.read_token(DATA_DIR, main.get("token")) if main.get("token") else None
        lines = nuvio_lines(cfg) if cfg else None
    else:
        hit = stremio_accounts.owned(DATA_DIR, acct["id"], gate_id, username)
        if not hit:
            raise ValueError("لا حساب Stremio لهذا اليوزر")
        grp = stremio_accounts.group(DATA_DIR, hit[0], username)
        root = grp[0] if grp else hit[1]
        cfg = stremio_addon.read_token(DATA_DIR, root.get("token")) if root.get("token") else None
        lines = stremio_lines(cfg) if cfg else None
    if not lines:
        raise ValueError("بيانات خطوط هذا الحساب غير محفوظة")
    res = stremio_addon.inspect_work(lines, q)
    res["accounts"] = [{"label": ln.get("label") or "", "hk": stremio_addon.line_hk(ln["cfg"]),
                        "user": stremio_addon.mask_user(ln["cfg"].user)} for ln in lines]
    return res


def nuvio_page_data(acct, gate_id):
    """حسابات Nuvio لبوابة: الإيميل وكلمة المرور (للنسخ للعميل) وحالها وإضافتها، وخطوط كل حساب (الخط المرتبط يظهر في
    بوابته ببيانات حسابه)."""
    recs = nuvio_accounts.owned(DATA_DIR, acct["id"])
    names = {g["id"]: g.get("name", "") for g in acct.get("gates") or []}
    key = lambda r: f"{r.get('host', '')}|{r.get('username', '')}"
    mains = {key(r): r for r in recs if not r.get("linked_to")}
    groups = {}                                  # صاحب الحساب ← خطوطه (هو أولًا ثم المرتبطة بترتيب ربطها)
    for r in sorted(recs, key=lambda r: (bool(r.get("linked_to")), r.get("ts") or 0)):
        groups.setdefault(nuvio_accounts.root_key(r), []).append(r)
    rows, counts = [], {}
    for r in recs:
        m = mains.get(nuvio_accounts.root_key(r))
        if not m:
            continue
        counts[r.get("gate")] = counts.get(r.get("gate"), 0) + 1
        if gate_id and r.get("gate") != gate_id:
            continue
        grp = groups.get(nuvio_accounts.root_key(r), [])
        lines = [{"gate": x.get("gate", ""), "gate_name": names.get(x.get("gate"), ""), "username": x.get("username", ""),
                  "main": not x.get("linked_to"), "self": x is r} for x in grp] if len(grp) > 1 else []
        rows.append({"gate": r.get("gate"), "username": r.get("username"), "email": m.get("email"), "password": m.get("password"),
                     "status": m.get("status") or "active", "created": r.get("created"), "ts": r.get("ts") or 0,
                     "addon_at": m.get("addon_at") or 0, "addon_v": m.get("addon_v") or "",
                     "home_at": m.get("home_at") or 0, "home_err": m.get("home_err") or "",
                     "linked": bool(r.get("linked_to")), "main_user": m.get("username"), "lines": lines})
    return {"accounts": rows, "counts": counts, "version": stremio_addon.VERSION, "domain": nuvio_accounts.DOMAIN}


def stremio_account(acct, gate, username, password, line="", email=None, stremio_password=None):
    """حساب Stremio جاهز ليوزر (الإيميل = اليوزر على دومين المتجر، وكلمة المرور = الباسورد) وإضافة محتواه مثبّتةٌ
    فيه — المحفوظ إن سبق. ← (الحساب، أُنشئ الآن؟). ‏ValueError · stremio_accounts.StremioError برسالةٍ للعرض."""
    host = _row_host(gate, {"line": line})
    hk = stremio_addon.host_key(host)
    if not hk:
        raise ValueError("البوابة بلا هوست")
    key = secrets.token_urlsafe(9)              # مقفلةٌ على حسابها من أول تثبيت: رابطها لها وحدها
    tok = stremio_addon.make_token(DATA_DIR, host, username, password, key=key)
    descriptor, built = stremio_descriptor(tok, host, gate)
    rec, created = stremio_accounts.ensure(DATA_DIR, hk, str(username), str(stremio_password if email else password), descriptor,
                                           owner={"acct": acct.get("id"), "gate": gate.get("id"), "token": tok,
                                                  "addon_key": key, "locked_at": int(time.time())}, email=email,
                                           extras=stremio_extras.descriptors(DATA_DIR, acct.get("id")))
    if built:                                   # ثُبّتت الإضافة الآن: أكاملة؟ (وإلا تُعلَّم ليُحدَّث تثبيتها)
        stremio_accounts.note(DATA_DIR, hk, str(username), addon_full=built[-1], addon_at=int(time.time()), addon_v=stremio_addon.VERSION)
        rec = stremio_accounts.get(DATA_DIR, hk, str(username)) or rec
    if created or not rec.get("exp_checked"):
        stremio_check_exp(rec)                  # انتهاء اليوزر من السيرفر لحظة إنشاء حسابه
        rec = stremio_accounts.get(DATA_DIR, hk, str(username)) or rec
    return rec, created


# يوزرٌ أُنشئ للتوّ قد ترفضه اللوحة (أو تردّ قوائمه فارغة) ثوانيَ: انتظارٌ بين المحاولات قبل تثبيت إضافته
STREMIO_ACTIVATION_WAIT = tuple(float(x) for x in os.environ.get("STREMIO_ACTIVATION_WAIT", "2,3,4,6").split(",") if x.strip())


def stremio_descriptor(tok, host, gate=None, accounts=None, patient=True, cats=None):
    """(دالةٌ تبني وصف الإضافة للتثبيت، وقائمةٌ يُلحق بها «اكتملت؟» لكل ما بُني). يوزرٌ لم يُفعَّل بعد (يرفضه السيرفر
    أو تأتي قوائمه فارغة — كما حدث في مرح فثُبّتت إضافته بلا أقسام) يُنتظر له ويُعاد بناؤها؛ وسيرفرٌ لا يردّ أصلًا ←
    تُثبَّت كما هي بلا انتظار (وتُعلَّم ليُحدَّث تثبيتها). لكل سيرفرٍ أقسامه وحده: صاحب الحساب (أو يوزرٌ وحده) كتالوجات خطّه
    و«الحسابات»، والخط المرتبط كتالوجات خطّه بتصنيفات حسابه — يُعرف من ‏stremio_lines، و«ربط خط آخر» يمرّر accounts=False
    وتصنيفات الحساب (‏cats: حسابه لم يُحفظ بعد). ‏patient=False: بلا انتظار التفعيل (التحديث لكل الحسابات: يوزرٌ منتهٍ يُثبَّت كما
    هو فورًا)."""
    built = []

    def descriptor():
        cfg = stremio_cfg(tok)
        base, label = STREMIO_PUBLIC or f"https://{SITE_HOST}", stremio_label(host, gate)
        cfg0 = stremio_addon.read_token(DATA_DIR, tok)
        lines = None if accounts is False else (stremio_lines(cfg0) if cfg0 else [{"cfg": cfg, "label": label}])
        acc = lines is not None
        if lines:
            books = stremio_addon._books(lines if lines[0].get("nuvio") else lines[:1])
            multi = len({stremio_addon.line_hk(ln["cfg"]) for ln in lines}) > 1
        else:                                    # الخط المرتبط: كتالوجات خطّه وحده بتصنيفات حسابه
            group = stremio_group_of(cfg0) if cfg0 and cats is None else None
            books = stremio_addon._books([{"cfg": cfg, "label": label, "cats": cats if cats is not None else (group[0].get("cats") if group else None)}])
            multi = True
        man = state = None
        for wait in (0,) + (STREMIO_ACTIVATION_WAIT if patient else ()):
            if wait:
                time.sleep(wait)
                stremio_addon.forget_empty(cfg)
            try:
                stremio_addon.account(cfg, fresh=True)
            except stremio_addon.AuthError:
                continue                         # لم يُفعَّل بعد: ننتظر ونعيد
            except stremio_addon.XtreamError:
                break                            # السيرفر لا يردّ: لا فائدة من الانتظار
            man, state = stremio_addon.build_manifest(cfg, base, label, acc, lines, True, books, multi)
            if state != "pending":
                break
        if man is None:
            man, state = stremio_addon.build_manifest(cfg, base, label, acc, lines, True, books, multi)
        built.append(state == "ok")
        return {"manifest": man, "transportUrl": stremio_addon.links(base, tok)["manifest"],
                "flags": {"official": False, "protected": False}}
    return descriptor, built


def stremio_reinstall(acct, gate_id, username):
    """«تحديث الإضافة» في حسابٍ: يعيد تثبيتها بأحدث أقسامها وأعدادها (لحسابٍ ثُبّتت فيه بلا أقسام، أو بعد تغييرٍ في
    السيرفر). ← الحساب. ‏ValueError · StremioError برسالةٍ للعرض."""
    hit = stremio_accounts.owned(DATA_DIR, acct["id"], gate_id, username)
    if not hit or not hit[1].get("token"):
        raise ValueError("لا حساب Stremio لهذا اليوزر")
    hk, rec = hit
    gate = find_gate(acct, gate_id) or {}
    cfg = stremio_addon.read_token(DATA_DIR, rec["token"])
    descriptor, built = stremio_descriptor(rec["token"], cfg.host if cfg else gate.get("host", ""), gate)
    stremio_accounts.reinstall(DATA_DIR, hk, username, descriptor, stremio_extras.descriptors(DATA_DIR, acct["id"]))
    if built:
        stremio_accounts.note(DATA_DIR, hk, username, addon_full=built[-1], addon_at=int(time.time()), addon_v=stremio_addon.VERSION)
    stremio_check_exp(rec)                      # وحاله وانتهاؤه من السيرفر الآن (يوزرٌ فُعّل بعد إنشاء حسابه)
    return stremio_accounts.get(DATA_DIR, hk, username)


# «تحديث الإضافة لكل الحسابات»: أحدث نسخةٍ من إضافتنا في كل حسابات Stremio للعميل دفعةً واحدة، في الخلفية — المكتبة
# الموحدة وصفّ «الحسابات» والأعداد والأقسام و«مصدر: …». حساب Stremio يُدخل مرةً واحدة وتُحدَّث فيه إضافات خطوطه كلها
# (صاحبه بمكتبته، والخط المرتبط بلا كتالوجات)، كلٌّ في مكانه من الحساب؛ والإضافات الأخرى كما هي (وما نقص منها يُثبَّت).
STREMIO_UPDATE_WORKERS = 3                      # حساباتٌ معًا (لطفًا بـ Stremio)
# مهلة تجهيز إضافة خطٍّ في التحديث (ثوانٍ): لوحةٌ لا تردّ (قائمةٌ تتعثّر فتُحمَّل قسمًا قسمًا بمحاولات) لا توقف الحساب طويلًا —
# يُتخطّى خطّها ويُذكر في «ما تعذّر»، ويكمل تحميلها في الخلفية فتكون إعادة التحديث بعدها سريعة. خمس دقائق: أول تحميلٍ للوحةٍ
# كبيرة بعد إعادة النشر (مرح: عشرات آلاف العناصر) يتجاوز الدقيقتين وهو يعمل
STREMIO_UPDATE_LINE_SECS = float(os.environ.get("STREMIO_UPDATE_LINE_SECS", "300"))
_upd_jobs = {}                                  # حساب الأداة ← حال آخر عملية
_upd_lock = threading.Lock()


def stremio_update_groups(acct_id):
    """حسابات Stremio للعميل ← {الإيميل: [خطوطه، صاحب الحساب أولًا]} (ما له رمزٌ وكلمة مرور)."""
    groups = {}
    for r in stremio_accounts.owned_all(DATA_DIR, acct_id):
        if r.get("token") and r.get("email") and r.get("password"):
            groups.setdefault(r["email"].lower(), []).append(r)
    for rs in groups.values():
        rs.sort(key=lambda r: (bool(r.get("linked_to")), r.get("ts") or 0))
    return groups


def stremio_update_job(acct_id):
    with _upd_lock:
        j = _upd_jobs.get(acct_id)
        if not j:
            return None
        now = int(time.time())
        return {**j, "failed": list(j["failed"]), "now": now,
                "active": [{"email": k, "text": v["text"], "secs": now - v["at"]} for k, v in j.get("active", {}).items()]}


def _in_time(fn, secs):
    """‏fn() في خيطٍ بمهلة ← قيمتها، أو TimeoutError (ويكمل الخيط عمله في الخلفية: يملأ الذاكرة لإعادة التحديث)."""
    box = {}

    def run():
        try:
            box["v"] = fn()
        except BaseException as e:              # يُعاد رفعه في خيط الطلب
            box["e"] = e
    t = threading.Thread(target=run, daemon=True, name="stremio-update-line")
    t.start()
    t.join(secs)
    if t.is_alive():
        raise TimeoutError
    if "e" in box:
        raise box["e"]
    return box["v"]


def stremio_update_data(acct):
    return {"job": stremio_update_job(acct["id"]), "accounts": len(stremio_update_groups(acct["id"])) + len(nuvio_update_mains(acct["id"]))}


def nuvio_update_mains(acct_id):
    """حسابات Nuvio المفعّلة لحساب أداة (أصحابها، بلا الخطوط المرتبطة) — تُحدَّث إضافتها وواجهتها مع «تحديث الكل»."""
    return [r for r in nuvio_accounts.owned(DATA_DIR, acct_id) if not r.get("linked_to") and r.get("status") != "off" and r.get("token")]


def stremio_update_all(acct):
    """يبدأ «تحديث الإضافة لكل الحسابات» في الخلفية ← حاله. ‏ValueError: عمليةٌ جارية، أو لا حسابات."""
    groups = stremio_update_groups(acct["id"])
    nuvios = nuvio_update_mains(acct["id"])
    if not groups and not nuvios:
        raise ValueError("لا حسابات Stremio ولا Nuvio بعد")
    with _upd_lock:
        if (_upd_jobs.get(acct["id"]) or {}).get("running"):
            raise ValueError("تحديثٌ جارٍ — انتظر انتهاءه")
        j = _upd_jobs[acct["id"]] = {"total": len(groups) + len(nuvios), "done": 0, "changed": 0, "lines": 0, "failed": [], "running": True,
                                     "started": int(time.time()), "finished": 0, "active": {}}
    extras = stremio_extras.descriptors(DATA_DIR, acct["id"])

    def doing(email, text):                     # ما يجري الآن في كل حساب (تعرضه الصفحة: أين وصل ومنذ متى)
        with _upd_lock:
            j["active"][email] = {"text": text, "at": int(time.time())}

    retry = []                                  # حساباتٌ لوحتها بطيئة: تُعاد في آخر التحديث (وقد اكتمل تحميلها في الخلفية)

    def one(rs, last=False):
        email, n, errs, ready, slow = rs[0]["email"], 0, [], [], False
        # إضافات الخطوط تُجهَّز أولًا (منها تحميل محتوى لوحاتها)، كلٌّ بمهلة، ثم دخولٌ واحد إلى Stremio يثبّت ما تجهّز
        for r in rs:
            cfg = stremio_addon.read_token(DATA_DIR, r["token"])
            gate = find_gate(acct, r.get("gate")) or {}
            name = gate.get("name") or (stremio_cfg_label(cfg) if cfg else "") or r.get("username", "")
            doing(email, f"يجهّز إضافة «{name}» (يحمّل محتوى لوحتها)")
            descriptor, built = stremio_descriptor(r["token"], cfg.host if cfg else gate.get("host", ""), gate, patient=False)
            try:
                ready.append((r, _in_time(descriptor, STREMIO_UPDATE_LINE_SECS), built[-1] if built else None))
            except TimeoutError:
                slow = True
                errs.append(f"«{name}»: لوحتها بطيئة الآن — أعد التحديث بعد دقائق (يكمل تحميلها في الخلفية)")
            except Exception as e:              # خطٌّ يتعثّر لا يوقف باقي خطوط الحساب
                errs.append(f"«{name}»: تعذّر ({type(e).__name__})")
        if slow and not last:                   # لا يُثبَّت نصفه: يُعاد كله في آخر التحديث
            doing(email, "لوحته بطيئة الآن — يُعاد في آخر التحديث")
            retry.append(rs)
            return
        if ready:
            doing(email, "يثبّت في Stremio")
            try:
                auth = stremio_accounts.login(email, rs[0]["password"])
                try:
                    for r, desc, full in ready:
                        stremio_accounts.install(auth, desc, first=not r.get("linked_to"), extras=extras)
                        n += 1
                        if full is not None:
                            stremio_accounts.note(DATA_DIR, r.get("host", ""), r.get("username", ""),
                                                  addon_full=full, addon_at=int(time.time()), addon_v=stremio_addon.VERSION)
                finally:
                    stremio_accounts.logout(auth)
            except stremio_accounts.StremioError as e:
                errs.append(str(e))
            except Exception as e:              # حسابٌ يتعثّر لا يوقف الباقي
                errs.append(f"تعذّر: {type(e).__name__}")
        with _upd_lock:
            j["active"].pop(email, None)
            j["done"] += 1
            j["lines"] += n
            j["changed"] += 1 if n and not errs else 0
            if errs:
                j["failed"].append({"email": email, "error": " · ".join(errs)})

    def nuvio_one(rec):
        """حساب Nuvio: مكتبة كل خطٍّ من خطوطه أولًا (بمهلة — منها أعداد مجلدات التصنيفات وأقسام القنوات)، ثم إضافته وواجهته."""
        email, errs, n = rec.get("email", ""), [], 0
        cfg = stremio_addon.read_token(DATA_DIR, rec["token"])
        lines = nuvio_lines(cfg) if cfg else None
        if lines:
            doing(email, "يجهّز مكتبة Nuvio (يحمّل محتوى لوحاته)")
            try:
                _in_time(lambda: [stremio_addon.library([ln], k, full=True) for ln in lines for k in stremio_addon.ORDER], STREMIO_UPDATE_LINE_SECS)
            except TimeoutError:
                errs.append("لوحته بطيئة الآن — مجلدات التصنيفات بلا أعداد هذه المرة")
            except Exception as e:
                errs.append(f"المكتبة: تعذّر ({type(e).__name__})")
            doing(email, "يثبّت في Nuvio ويضبط واجهته")
            try:
                sess = _nuvio_install(rec, rec["token"])
                done = _nuvio_home_safe(nuvio_accounts.put(DATA_DIR, rec["host"], rec["username"], addon_at=int(time.time()),
                                                           addon_v=stremio_addon.VERSION), sess)
                n = 1
                if done.get("home_err"):
                    errs.append("الواجهة: " + done["home_err"])
            except nuvio_accounts.NuvioError as e:
                errs.append(f"Nuvio: {e}")
            except Exception as e:
                errs.append(f"تعذّر: {type(e).__name__}")
        else:
            errs.append("بيانات خطوطه غير محفوظة")
        with _upd_lock:
            j["active"].pop(email, None)
            j["done"] += 1
            j["lines"] += n
            j["changed"] += 1 if n and not errs else 0
            if errs:
                j["failed"].append({"email": email, "error": " · ".join(errs)})

    def run():
        try:
            with ThreadPoolExecutor(max_workers=STREMIO_UPDATE_WORKERS) as ex:
                list(ex.map(one, groups.values()))
                list(ex.map(nuvio_one, nuvios))
                list(ex.map(lambda rs: one(rs, last=True), list(retry)))   # المرة الثانية: قوائمها في الذاكرة الآن
        finally:
            stremio_addon.forget_lines()
            with _upd_lock:
                j["running"], j["finished"] = False, int(time.time())
    threading.Thread(target=run, daemon=True, name="stremio-update-all").start()
    return stremio_update_job(acct["id"])


def stremio_lock(acct, gate_id, username):
    """«قفل الإضافة» (أو تغيير قفلها): رمزٌ جديد لإضافة الحساب تُعاد به في Stremio، ثم يُحفظ قفله — فيتوقف كل رابطٍ
    قبله: رابط اليوزر العام وأي نسخةٍ نُقلت لحسابٍ آخر. يُحفظ بعد نجاح التثبيت، فتعثّر Stremio لا يوقف إضافة العميل.
    ← الحساب. ‏ValueError · StremioError برسالةٍ للعرض."""
    hit = stremio_accounts.owned(DATA_DIR, acct["id"], gate_id, username)
    cfg = stremio_addon.read_token(DATA_DIR, hit[1].get("token")) if hit else None
    if not cfg:
        raise ValueError("لا حساب Stremio لهذا اليوزر")
    hk = hit[0]
    key = secrets.token_urlsafe(9)
    tok = stremio_addon.make_token(DATA_DIR, cfg.host, cfg.user, cfg.pw, key=key)
    descriptor, built = stremio_descriptor(tok, cfg.host, find_gate(acct, hit[1].get("gate")))
    stremio_accounts.reinstall(DATA_DIR, hk, username, descriptor, stremio_extras.descriptors(DATA_DIR, acct["id"]))
    now = int(time.time())
    stremio_accounts.note(DATA_DIR, hk, username, token=tok, addon_key=key, locked_at=now,
                          **({"addon_full": built[-1], "addon_at": now, "addon_v": stremio_addon.VERSION} if built else {}))
    return stremio_accounts.get(DATA_DIR, hk, username)


def stremio_custom_check(gate, line_username, email, password, line=""):
    """قبل «حسابٍ بإيميلٍ تختاره»: الإيميل وكلمة المرور صالحان، والإيميل غير مستخدمٍ عندنا، واليوزر (إن عُرف) بلا
    حسابٍ قبله. ← الإيميل كاملًا. ‏ValueError برسالةٍ للعرض."""
    full = stremio_accounts.custom_email(email)
    stremio_accounts.custom_password(password)
    if stremio_accounts.email_taken(DATA_DIR, full):
        raise ValueError(f"الإيميل {full} لحسابٍ آخر عندنا — اختر اسمًا آخر، أو اربط الخط بذلك الحساب")
    hk = stremio_addon.host_key(_row_host(gate, {"line": line}))
    if line_username and stremio_accounts.get(DATA_DIR, hk, str(line_username)):
        raise ValueError(f"لليوزر {line_username} حساب Stremio من قبل — اربط خطوطًا أخرى به من بطاقته («ربط خط آخر»)")
    return full


def stremio_custom(acct, gate, email, password, line_username, line_password, line=""):
    """حساب Stremio بإيميلٍ وكلمة مرورٍ يختارهما الموظف، أول خطوطه يوزرٌ موجود في بوابة (وتُربط به بعده خطوط
    بواباتٍ أخرى بـ«ربط خط آخر»). ← الحساب. ‏ValueError · StremioError برسالةٍ للعرض."""
    full = stremio_custom_check(gate, line_username, email, password, line)
    rec, _ = stremio_account(acct, gate, line_username, line_password, line, email=full, stremio_password=password)
    return rec


def stremio_link_line(acct, gate_id, username, line_gate, line_username, line_password, line=""):
    """يربط خطًّا من بوابةٍ (مرح · كاسبر · فالكون…) بحساب Stremio ليوزرٍ آخر: إضافته تُثبَّت في الحساب نفسه بجانب
    إضافاته — فيدخل العميل بحسابٍ واحد ويتنقّل بين السيرفرات. ← (الخط، رُبط الآن؟). ‏ValueError · StremioError."""
    hit = stremio_accounts.owned(DATA_DIR, acct["id"], gate_id, username)
    if not hit:
        raise ValueError("لا حساب Stremio لهذا اليوزر")
    if not line_gate:
        raise ValueError("اختر بوابة الخط")
    host = _row_host(line_gate, {"line": line})
    hk = stremio_addon.host_key(host)
    if not hk:
        raise ValueError("البوابة بلا هوست")
    key = secrets.token_urlsafe(9)
    tok = stremio_addon.make_token(DATA_DIR, host, line_username, line_password, key=key)
    descriptor, built = stremio_descriptor(tok, host, line_gate, accounts=False, cats=stremio_categories.get(DATA_DIR, acct["id"]))
    rec, linked = stremio_accounts.link(DATA_DIR, hit[0], username, hk, str(line_username), descriptor,
                                        owner={"acct": acct["id"], "gate": line_gate.get("id"), "token": tok,
                                               "addon_key": key, "locked_at": int(time.time())},
                                        extras=stremio_extras.descriptors(DATA_DIR, acct["id"]))
    if built:
        stremio_accounts.note(DATA_DIR, hk, str(line_username), addon_full=built[-1], addon_at=int(time.time()), addon_v=stremio_addon.VERSION)
    if linked:
        stremio_check_exp(stremio_accounts.get(DATA_DIR, hk, str(line_username)) or rec)
        stremio_refresh_root(acct, hk, str(line_username))     # المكتبة الموحدة بالخط الجديد
    return stremio_accounts.get(DATA_DIR, hk, str(line_username)) or rec, linked


def stremio_refresh_root(acct, hk, username):
    """بعد ربط خطٍّ أو فصله: إضافة صاحب حساب Stremio تُعاد بمكتبته الموحدة الجديدة (أعدادها وأقسامها و«مصدر: …»).
    كتالوجاتها تعرض الخطوط كلها قبل ذلك (المكتبة تُقرأ من الخادم)، فتعثّرها لا يُفشل شيئًا ← أُعيدت؟"""
    stremio_addon.forget_lines()
    grp = stremio_accounts.group(DATA_DIR, hk, username)
    root = grp[0] if grp else None
    cfg = stremio_addon.read_token(DATA_DIR, root.get("token", "")) if root and root.get("token") else None
    if not cfg:
        return False
    gate = find_gate(acct, root.get("gate")) or {}
    descriptor, built = stremio_descriptor(root["token"], cfg.host, gate)
    try:
        stremio_accounts.reinstall(DATA_DIR, root["host"], root["username"], descriptor,
                                   stremio_extras.descriptors(DATA_DIR, acct["id"]))
    except (ValueError, stremio_accounts.StremioError):
        return False
    if built:
        stremio_accounts.note(DATA_DIR, root["host"], root["username"], addon_full=built[-1], addon_at=int(time.time()), addon_v=stremio_addon.VERSION)
    return True


def stremio_unlink(acct, gate_id, username):
    """يفصل خطًّا مرتبطًا عن حسابه في Stremio (تُسقط إضافته منه). ← الخط المفصول."""
    hit = stremio_accounts.owned(DATA_DIR, acct["id"], gate_id, username)
    cfg = stremio_addon.read_token(DATA_DIR, hit[1].get("token")) if hit else None
    if not cfg:
        raise ValueError("لا حساب Stremio لهذا اليوزر")
    grp = stremio_accounts.group(DATA_DIR, hit[0], username)
    rec = stremio_accounts.unlink(DATA_DIR, hit[0], username, [stremio_addon.prefix(cfg)])
    if grp and (grp[0].get("host"), grp[0].get("username")) != (hit[0], username):
        stremio_refresh_root(acct, grp[0]["host"], grp[0]["username"])   # المكتبة الموحدة بلا الخط المفصول
    return rec


STREMIO_EXP_STALE = 12 * 3600                   # تاريخ انتهاءٍ أقدم من هذا يُعاد فحصه عند فتح الصفحة


def stremio_check_exp(rec):
    """انتهاء يوزر حسابٍ وحاله من السيرفر نفسه (‏user_info) ويُحفظ معه: exp (‏0 = غير محدود)، وstatus، ووقت الفحص.
    يوزرٌ يرفضه السيرفر (منتهٍ أو موقوف) ← status «رُفض»؛ وتعذّر الوصول لا يغيّر المحفوظ."""
    cfg = stremio_cfg(rec.get("token", "")) if rec.get("token") else None
    if not cfg:
        return False
    try:
        ui, _ = stremio_addon.account(cfg, fresh=True)
        fields = {"exp": int(float(ui.get("exp_date") or 0)), "status": str(ui.get("status") or "")}
    except stremio_addon.AuthError:
        fields = {"status": "رُفض"}
    except stremio_addon.XtreamError:
        return False
    except (TypeError, ValueError):
        fields = {"exp": 0, "status": ""}
    return stremio_accounts.note(DATA_DIR, rec.get("host", ""), rec.get("username", ""), exp_checked=int(time.time()), **fields)


def stremio_refresh_exp(acct, gate_id, stale_only=False):
    """يعيد فحص انتهاء حسابات بوابةٍ من سيرفرها (بالتوازي) — كلها، أو ما قدُم فحصه وحده. ← عدد ما فُحص."""
    now = time.time()
    recs = [r for r in stremio_accounts.owned_all(DATA_DIR, acct["id"]) if r.get("gate") == gate_id
            and (not stale_only or now - (r.get("exp_checked") or 0) > STREMIO_EXP_STALE)]
    if not recs:
        return 0
    with ThreadPoolExecutor(max_workers=min(8, len(recs))) as ex:
        return sum(1 for ok in ex.map(stremio_check_exp, recs) if ok)


def stremio_create(acct, gate, package_id, username=None, password=None, link_to=None, custom=None):
    """«إنشاء يوزر Stremio» بضغطةٍ واحدة: يوزرٌ جديد في البوابة بالباقة، ثم حساب Stremio له (الإيميل = اليوزر
    @tv.ssouq.com وكلمة المرور = باسورده) وإضافة المحتوى مثبّتةٌ فيه. ← (رمز الحالة، الرد).
    اليوزر يُنشأ أولًا ويُخصم، فإن تعثّر Stremio بعده لا يضيع: يعود السطر ومعه stremio_error، ويُكمَل الحساب من
    البحث أو بزرّ «إعادة المحاولة». ‏CaptchaNeeded · LoginFailed تُرمى لمن ينادي (كما في الإنشاء)."""
    if gate.get("archive_only"):
        return 400, {"ok": False, "error": "بوابة أرشيف — الإنشاء غير متاح فيها"}
    if custom:                                  # حسابٌ بإيميلٍ تختاره: يُتحقَّق منه قبل إنشاء اليوزر (وخصمه)
        try:
            custom = (stremio_custom_check(gate, "", custom[0], custom[1]), custom[1])
        except ValueError as e:
            return 400, {"ok": False, "error": str(e)}
    if link_to:                                 # يُتحقَّق قبل إنشاء اليوزر (وخصمه): الحساب موجود ولا خطّ له من سيرفرها
        hit = stremio_accounts.owned(DATA_DIR, acct["id"], link_to[0], link_to[1])
        if not hit:
            return 400, {"ok": False, "error": "لا حساب Stremio لليوزر المختار للربط"}
        if stremio_addon.host_key(gate.get("host")) in {r.get("host") for r in stremio_accounts.group(DATA_DIR, hit[0], link_to[1])}:
            return 400, {"ok": False, "error": "في هذا الحساب خطٌّ من سيرفر هذه البوابة — اختر بوابةً أخرى"}
    gate = with_guide(acct, gate)
    pkg = next((p for p in get_packages(gate) if str(p["id"]) == str(package_id)), None)
    if not pkg:
        return 400, {"ok": False, "error": "اختر باقة"}
    out, err = create_lines(gate, pkg, 1, username or None, password or None)
    if not out:
        return 502, {"ok": False, "error": err or "تعذّر إنشاء اليوزر في البوابة"}
    try:                                        # تعبئة ملف الإكسل كأي إنشاء
        users_export.merge(DATA_DIR, acct["id"], gate["id"], gate.get("name"), out, gate.get("host", ""))
    except Exception:
        pass
    line = out[0]
    with_stremio(gate, [line])
    resp = {"ok": True, "line": {k: line.get(k) for k in ("line", "username", "password", "package", "stremio") if line.get(k)}}
    try:
        if link_to:                             # خطٌّ جديد يُربط بحساب Stremio قائم (سيرفرٌ آخر للعميل نفسه)
            rec, _ = stremio_link_line(acct, link_to[0], link_to[1], gate, line["username"], line["password"], line.get("line", ""))
        elif custom:
            rec, _ = stremio_account(acct, gate, line["username"], line["password"], line.get("line", ""),
                                     email=custom[0], stremio_password=custom[1])
        else:
            rec, _ = stremio_account(acct, gate, line["username"], line["password"], line.get("line", ""))
        resp["stremio_account"] = {"email": rec["email"], "password": rec["password"], "linked": bool(rec.get("linked_to"))}
        if rec.get("addon_key"):                # مقفلةٌ على حسابه: لا رابط تثبيتٍ عامّ يُعطى معه
            resp["line"].pop("stremio", None)
    except (ValueError, stremio_accounts.StremioError, stremio_addon.XtreamError) as e:
        resp["stremio_error"] = f"أُنشئ اليوزر، وتعذّر حساب Stremio: {e}"
    return 200, resp


def stremio_page_data(acct, gate_id):
    """صفحة Stremio للعميل: بواباته بعدد حساباتها، وحسابات البوابة المختارة (الأحدث أولًا) برابط تثبيتها
    وعدد ما وصل بريدها."""
    recs = stremio_accounts.owned_all(DATA_DIR, acct["id"])
    base = STREMIO_PUBLIC or f"https://{SITE_HOST}"
    now = time.time()

    def due(r):                                  # منتهٍ، أو مرفوض، أو ينتهي خلال ٧ أيام
        exp = r.get("exp") or 0
        return r.get("status") == "رُفض" or (exp > 0 and exp - now <= 7 * 86400)
    gates = [{"id": g["id"], "name": g.get("name", ""), "count": sum(1 for r in recs if r.get("gate") == g["id"]),
              "due": sum(1 for r in recs if r.get("gate") == g["id"] and due(r)),
              "mode": g.get("mode", ""), "archive_only": bool(g.get("archive_only"))}
             for g in acct.get("gates") or []]
    names = {g["id"]: g.get("name", "") for g in acct.get("gates") or []}
    key = lambda r: f"{r.get('host', '')}|{r.get('username', '')}"
    by_root = {}                                 # صاحب الحساب ← خطوطه (هو أولًا ثم المرتبطة بترتيب ربطها)
    for r in sorted(recs, key=lambda r: (bool(r.get("linked_to")), r.get("ts") or 0)):
        by_root.setdefault(r.get("linked_to") or key(r), []).append(r)
    rows = []
    for r in recs:
        if r.get("gate") != gate_id:
            continue
        grp = by_root.get(r.get("linked_to") or key(r), [])
        lines = [{"gate": m.get("gate", ""), "gate_name": names.get(m.get("gate"), ""), "username": m.get("username", ""),
                  "exp": m.get("exp"), "status": m.get("status", ""), "exp_checked": m.get("exp_checked") or 0,
                  "main": not m.get("linked_to"), "self": m is r} for m in grp] if len(grp) > 1 else []
        mail = mail_inbox.messages(DATA_DIR, r["email"])
        rows.append({"username": r.get("username", ""), "email": r["email"], "password": r["password"],
                     "created": r.get("created", ""), "ts": r.get("ts") or 0, "changed": r.get("changed", ""),
                     "exp": r.get("exp"), "status": r.get("status", ""), "exp_checked": r.get("exp_checked") or 0,
                     "addon_full": r.get("addon_full"), "addon_at": r.get("addon_at") or 0,
                     "locked": bool(r.get("addon_key")), "locked_at": r.get("locked_at") or 0,
                     "linked": bool(r.get("linked_to")), "lines": lines,
                     # المقفلة بلا رابط تثبيت: لا تُنقل لحسابٍ آخر
                     "link": stremio_addon.links(base, r["token"])["page"] if r.get("token") and not r.get("addon_key") else "",
                     "mail_count": len(mail), "last_mail": mail[0]["date"] if mail else ""})
    return {"gates": gates, "gate": gate_id, "accounts": rows, "domain": stremio_accounts.DOMAIN,
            "receiving": bool(MAIL_PORT), "now": int(now), "stale_after": STREMIO_EXP_STALE}


# ================= خدمة سلة → واتساب (تسليم تلقائي) =================
FULFILL_FILE = os.path.join(DATA_DIR, "fulfillments.json")
POLL_INTERVAL = int(os.environ.get("SALLA_POLL_INTERVAL", "300"))
_MAX_UNITS = 10                                       # حد أقصى للتوليد في الطلب الواحد


def _now_iso():
    tz = datetime.timezone(datetime.timedelta(hours=3))   # توقيت السعودية للعرض
    return datetime.datetime.now(tz).strftime("%Y-%m-%d %H:%M")


def default_service():
    return {"enabled": False, "dry_run": True, "poll": False,
            "salla_secret": "", "salla_token": "",
            "wa": {"type": "none", "url": "", "secret": "", "token": "", "phone_id": "", "version": "v21.0"},
            "template": "اشتراكك جاهز ✅\n{line}\n\nشكرًا لطلبك 🌟",
            "map": []}


def _clean_map_row(m):
    return {"product_id": str(m.get("product_id", "")).strip(),
            "account_id": str(m.get("account_id", "")).strip(),
            "gate_id": str(m.get("gate_id", "")).strip(),
            "package_id": str(m.get("package_id", "")).strip(),
            "package_name": str(m.get("package_name", "")).strip()}


def normalize_service(svc):
    d = default_service()
    if isinstance(svc, dict):
        for k in ("enabled", "dry_run", "poll"):
            d[k] = bool(svc.get(k, d[k]))
        for k in ("salla_secret", "salla_token", "template"):
            d[k] = str(svc.get(k, d[k]) or "")
        wa = svc.get("wa") if isinstance(svc.get("wa"), dict) else {}
        for k in d["wa"]:
            d["wa"][k] = str(wa.get(k, d["wa"][k]) or "")
        d["wa"]["type"] = (d["wa"]["type"] or "none").lower()
        d["map"] = [_clean_map_row(m) for m in (svc.get("map") or []) if isinstance(m, dict)]
    return d


def clean_service(cfg, old):
    """يبني إعداد الخدمة ويُبقي الأسرار عند تركها فارغة (كالبوابات)."""
    old = normalize_service(old)
    out = normalize_service(cfg)
    for k in _SENSITIVE_SVC:
        if not out[k]:
            out[k] = old[k]
    for k in _SENSITIVE_WA:
        if not out["wa"][k]:
            out["wa"][k] = old["wa"][k]
    return out


def redact_service(cfg):
    """نسخة صالحة للمتصفح: بلا أسرار، مع أعلام has_*."""
    c = normalize_service(cfg)
    return {"enabled": c["enabled"], "dry_run": c["dry_run"], "poll": c["poll"],
            "template": c["template"], "map": c["map"],
            "has_salla_secret": bool(c["salla_secret"]), "has_salla_token": bool(c["salla_token"]),
            "wa": {"type": c["wa"]["type"], "url": c["wa"]["url"], "phone_id": c["wa"]["phone_id"],
                   "version": c["wa"]["version"], "has_token": bool(c["wa"]["token"]),
                   "has_secret": bool(c["wa"]["secret"])}}


def load_fulfillments():
    try:
        with open(FULFILL_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_fulfillments(d):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = FULFILL_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, FULFILL_FILE)


def _find_account(st, account_id):
    return next((a for a in st["accounts"] if str(a.get("id")) == str(account_id)), None)


def _gen_for_map(st, m, simulate):
    """يولّد سطر اشتراك لصفّ ربط واحد. simulate=True: سطر تجريبي بلا لمس اللوحة."""
    acct = _find_account(st, m["account_id"])
    gate = find_gate(acct, m["gate_id"]) if acct else None
    if not gate:
        return {"ok": False, "error": "بوابة الربط غير موجودة (عدّل الربط)"}
    g = with_guide(acct, gate)
    if simulate:
        return {"ok": True, "line": format_line(g, "TEST-USER", "TEST-PASS"),
                "username": "TEST-USER", "password": "TEST-PASS", "simulated": True}
    pkg = {"id": m["package_id"], "name": m["package_name"] or ("باقة " + m["package_id"])}
    r = create_line(g, pkg)
    return {"ok": True, "line": r["line"], "username": r["username"],
            "password": r["password"], "verified": r.get("verified", True)}


def _wa_base(wa):
    """أصل خدمة واتساب من رابط الإرسال (يحذف /send الأخير)."""
    u = str((wa or {}).get("url", "")).strip()
    if u.endswith("/send"):
        u = u[:-5]
    return u.rstrip("/")


def build_message(template, line, name):
    t = template or default_service()["template"]
    return t.replace("{line}", line).replace("{lines}", line).replace("{name}", name or "")


def fulfill_order(st, order, source="webhook", force=False):
    """يولّد الاشتراك(ات) للطلب ويرسلها على واتساب، محترمًا enabled/dry_run والتكرار."""
    svc = st["service"]
    oid = order.get("order_id") or ""
    res = {"order_id": oid, "reference": order.get("reference", ""), "source": source,
           "at": _now_iso(), "phone": order.get("phone", ""),
           "name": order.get("customer_name", ""), "lines": [], "status": "ignored"}
    if not svc.get("enabled"):
        res["status"] = "disabled"; return res
    if not salla_api.is_paid(order):
        res["status"] = "unpaid"; return res
    fulfilled = load_fulfillments()
    prev = fulfilled.get(oid)
    if prev and prev.get("status") in ("sent", "dry") and not force:
        return {**prev, "skipped": "already"}
    matched = [(item, m) for item in order.get("items", [])
               for m in svc.get("map", []) if m["product_id"] and m["product_id"] == item["product_id"]]
    if not matched:
        res["status"] = "no_match"; fulfilled[oid] = res; save_fulfillments(fulfilled); return res
    if not order.get("phone"):
        res["status"] = "no_phone"; fulfilled[oid] = res; save_fulfillments(fulfilled); return res
    simulate = bool(svc.get("dry_run"))
    wa_cfg = {"type": "none"} if simulate else svc.get("wa", {})
    any_ok = any_fail = False
    for item, m in matched:
        for _ in range(min(int(item.get("quantity", 1) or 1), _MAX_UNITS)):
            try:
                g = _gen_for_map(st, m, simulate)
            except xm_web.CaptchaNeeded:
                g = {"ok": False, "error": "بوابة الويب تحتاج كود تحقّق — سجّل الدخول لها من صفحة الإنشاء أولًا"}
            except Exception as e:
                g = {"ok": False, "error": str(e)[:200]}
            row = {"product_id": m["product_id"], "product": item.get("name", "")}
            if not g.get("ok"):
                row["error"] = g.get("error"); any_fail = True; res["lines"].append(row); continue
            msg = build_message(svc.get("template"), g["line"], order.get("customer_name", ""))
            wr = wa_send.send(wa_cfg, order["phone"], msg)
            row.update({"line": g["line"], "wa": wr, "simulated": g.get("simulated", False)})
            any_ok = any_ok or bool(wr.get("ok")); any_fail = any_fail or not wr.get("ok")
            res["lines"].append(row)
    res["status"] = ("dry" if simulate else
                     ("sent" if any_ok and not any_fail else ("partial" if any_ok else "failed")))
    fulfilled[oid] = res; save_fulfillments(fulfilled)
    return res


def _poll_loop():
    while True:
        time.sleep(POLL_INTERVAL)
        try:
            with _lock:
                st = load_store()
                svc = st["service"]
                if not (svc.get("enabled") and svc.get("poll")):
                    continue
                orders = _poll_salla_orders(st, svc, per_page=25)
                if not orders:
                    continue
                fulfilled = load_fulfillments()
                for o in orders:
                    if o.get("order_id") and o["order_id"] not in fulfilled:
                        fulfill_order(st, o, source="poll")
        except Exception:
            pass


def start_poller():
    threading.Thread(target=_poll_loop, daemon=True).start()

# ================= تجديد الاشتراك على مرح =================
# `renew.py` يحمل القاعدة والطابور والتنبيه ولا يعرف شيئًا عن اللوحات؛ وهذا
# القسم هو الجسر: يسأل اللوحة ويُنشئ عليها، فيبقى الملفان قابلين للاختبار وحدهما.

def renew_exists(gate, username):
    """أهذا اليوزر موجود على اللوحة؟ هذا هو الحارس ضدّ الإنشاء مرتين: إنشاءٌ نجح
    وضاع ردّه يُكتشف هنا فلا يُعاد. الشكّ يُرفع استثناءً لا يُبتلع — أن نُبقي
    الطلب معلّقًا أهون من أن نُنشئ خطًّا ثانيًا بنفس اليوزر."""
    u = str(username or "").strip()
    if not u:
        return False
    mode = gate.get("mode")
    if mode == "web":
        rows = web_session(gate).search(u)
    elif mode == "falcon":
        rows = falcon_api.search(gate["api_url"], gate["api_key"], u)
    else:
        r = api(gate, "get_line", {"username": u})
        rows = _unwrap(r) if isinstance(r, (list, dict)) else []
    return any(str(x.get("username", "")).strip() == u for x in rows if isinstance(x, dict))


def renew_packages(cfg, accounts):
    """باقات بوابة مرح كما تسمّيها اللوحة، ومعها نقاطها ومدتها.

    النقاط مكتوبة في الاسم نفسه («اشتراك سنة + جهازين (6 نقاط)») فتُقرأ منه ولا
    تُخمَّن — وهي ليست حاصل ضرب: السنة بأربع نقاط، والسنة بجهازين بستٍّ لا بثمانٍ."""
    cfg = renew.normalize_config(cfg)
    acct = next((a for a in accounts
                 if str(a.get("id")) == str(cfg["target"]["account_id"])), None)
    gate = find_gate(acct, cfg["target"]["gate_id"]) if acct else None
    ok, why = renew.gate_allowed(gate)
    if not ok:
        raise RuntimeError(why if gate else "بوابة مرح غير مضبوطة في إعداد التجديد")
    out = []
    for p in get_packages(gate):
        info = parse_package_name(p.get("name", ""))
        credits = p.get("credits")
        if credits in (None, "") and info["credits"]:
            credits = info["credits"]
        out.append({"id": str(p.get("id")), "name": p.get("name", ""),
                    "months": info["months"], "devices": info["devices"],
                    "credits": credits, "virtual": bool(p.get("virtual"))})
    return out, (gate.get("point_cost") if gate else "")



# ---- السحب المباشر من سلة (خلفيّ، لأنه يطول) ----
_pull = {"running": False, "phase": "", "done": 0, "total": 0, "units": 0,
         "found": 0, "error": "", "at": "", "cancel": False, "applied": False,
         "gen": 0, "heartbeat": 0.0}
PULL_STALE = 120          # ثوانٍ بلا نبض يُعدّ بعدها السحب معلّقًا ويجوز استبداله


def renew_salla_token(st, cfg=None):
    """رمز سلة لهذه المساحة: رمز الإعداد الخاص إن وُجد (لكل حساب رمزه)، وإلا
    رمز الخدمة العام (يستعمله الأدمن)."""
    if cfg and (cfg.get("salla_token") or ""):
        return cfg["salla_token"]
    return (st.get("service") or {}).get("salla_token") or ""


def salla_service_cookie(st):
    """كوكيز جلسة لوحة سلة المشتركة (تُربط بضغطة واحدة عبر إضافة المتصفح، وتُخزَّن
    في إعداد تجديد الأدمن `panel_cookie`). يستعملها كلٌّ من التجديد والتسليم
    التلقائي — ربطٌ واحدٌ لسلة يكفي الاثنين."""
    return str((st.get("renew") or {}).get("panel_cookie") or "").strip()


def _poll_salla_orders(st, svc, per_page=25):
    """أحدث طلبات سلة للتسليم التلقائي: بجلسة اللوحة (الإضافة) أوّلًا — لا توكن —
    وإلا بتوكن الإدارة إن ضُبط. تُعاد مُحلَّلةً جاهزةً للتنفيذ."""
    cookie = salla_service_cookie(st)
    if cookie:
        try:
            rows = salla_web.Session(cookie).recent_orders(per_page)
            return [salla_api.parse_order(r) for r in rows]
        except salla_web.SessionExpired:
            renew.alert_session_expired(DATA_DIR, st.get("renew"))
            return []
        except Exception:
            return []
    if svc.get("salla_token"):
        return list(salla_api.fetch_orders(svc["salla_token"], per_page=per_page, page=1))
    return []


def _pull_worker(token, with_history, apply_index, ws, cfg, session=None, max_months=15,
                 gen=0, fresh=False):
    """خيط السحب. `gen` رقم جيله: سحبٌ أُطلق بعده (لأنه عُدّ معلّقًا) يلغيه بصمت —
    فلا يكتب في الحالة ولا يمحو «جارٍ» عن خلفه."""
    mine = lambda: _pull.get("gen") == gen

    def progress(d):
        if mine():
            d.setdefault("heartbeat", time.time())
            _pull.update(d)

    stop = lambda: _pull["cancel"] or not mine()
    try:
        st = load_store()
        progress({"phase": "connect"})           # قبل أوّل نداء: ليُعرف أين يقف
        known = set() if fresh else panels.known_orders(ws)
        units, meta = renew_import.pull_from_salla(
            token, progress=progress, with_history=with_history,
            stop=stop, session=session, max_months=max_months, known=known,
            credentials_for=lambda sid, url: renew_credentials_for(st, sid, url))
        if not mine():
            return
        if not units:
            if known and not meta.get("session_expired") and meta.get("skipped", {}).get("known"):
                _pull.update({"phase": "done", "units": 0, "found": 0, "nothing_new": True})
                return                               # لا جديد منذ آخر سحب: المحفوظ كما هو
            _pull["error"] = ("انتهت جلسة لوحة سلة — الصق كوكيز جديدة وأعِد السحب"
                              if meta.get("session_expired") else "لم يرجع أي طلب صالح من سلة")
            if meta.get("session_expired"):
                renew.alert_session_expired(ws, cfg)
            return
        _pull_finish(units, meta, ws, cfg, apply_index, merge=not fresh)
        if meta.get("session_expired"):
            # التحقّق الثنائي في سلة إلزاميّ، فلا تُجدَّد الجلسة إلا بيد المشغّل.
            renew.alert_session_expired(ws, cfg)
    except Exception as e:
        if mine():
            _pull["error"] = ("%s: %s" % (type(e).__name__, e))[:300]
    finally:
        if mine():
            _pull["running"] = False
            _pull["at"] = renew.now_iso()


def _pull_finish(units, meta, ws, cfg, apply_index, merge=True):
    """ختام السحب أيًّا كان مصدره: التحليل، وخطوط المتجر للمقارنة، والفهرس إن طُلب.
    فالكون في خطوط المتجر (للنقل والمقارنة) لا في التجديد: لوحته قائمة بذاتها.
    `merge`: الجديد يُضاف إلى المحفوظ (إكمالٌ لا بدءٌ من جديد)."""
    if merge:
        units = panels.merge_store_lines(ws, units)
    renewable = [u for u in units if not u.get("falcon")]
    agg = renew_import.analyze(renewable, meta)
    renew.save_analysis(ws, agg)
    panels.save_store_lines(ws, units)
    if apply_index:
        renew.save_index(ws, renew_import.build_index(renewable, meta))
        _pull["applied"] = True
    _pull.update({"units": len(units), "found": meta.get("with_credentials", 0),
                  "phase": "done", "session_expired": meta.get("session_expired", False)})


# ---- السحب من جهاز المشغّل (إضافة المتصفّح تُغذّي الخادم بصفحات اللوحة) ----
_feed = {"job": None, "ws": "", "gen": 0, "apply": True, "cfg": None}


def panel_feed(st, ws, cfg, req):
    """نقطة الإضافة: start → list → orders… → finish. الحالة تُعرض في `_pull` نفسه
    فتراها صفحة التجديد كالسحب المباشر (المصدر «extension»)."""
    op = str(req.get("op") or "")
    if op == "start":
        if _pull["running"] and not pull_is_stale():
            return {"ok": False, "error": pull_busy_error()}
        old = _feed.get("job")
        # انقطع المتصفّح في منتصف سحبٍ سابق (أُغلق مثلًا)؟ يُستأنف من صفحته التالية بما
        # جُمع، وإن طُلب البدء من جديد حُفظ ما جُمع أوّلًا فلا يضيع.
        if old and old.units and _feed.get("ws") == ws and _pull.get("source") == "extension":
            if req.get("resume", True) and old.cutoff == renew_import.panel_cutoff(
                    max(0, int(req.get("max_months", 15) or 0))):
                _pull.update({"running": True, "owner": ws, "error": "", "cancel": False,
                              "heartbeat": time.time(), "phase": "orders"})
                _feed["gen"] = _pull["gen"]
                return {"ok": True, "gen": _pull["gen"], "cutoff": old.cutoff,
                        "resume_page": old.pages + 1, **old.progress()}
            try:
                _pull_finish(old.units, old.meta(), _feed["ws"], _feed["cfg"], _feed["apply"],
                             merge=_feed.get("merge", True))
            except Exception:
                pass
        gen = int(_pull.get("gen") or 0) + 1
        fresh = bool(req.get("fresh"))
        job = renew_import.PanelFeed(max_months=max(0, int(req.get("max_months", 15) or 0)),
                                     known=None if fresh else panels.known_orders(ws))
        _feed.update({"job": job, "ws": ws, "gen": gen, "apply": bool(req.get("apply", True)),
                      "cfg": cfg, "merge": not fresh})
        _pull.update({"running": True, "owner": ws, "phase": "orders", "done": 0, "total": 0,
                      "units": 0, "found": 0, "error": "", "cancel": False, "page": 0,
                      "applied": False, "session_expired": False, "gen": gen,
                      "heartbeat": time.time(), "started": time.time(), "source": "extension"})
        return {"ok": True, "gen": gen, "cutoff": job.cutoff}
    job = _feed.get("job")
    if not job or _feed.get("gen") != _pull.get("gen") or not _pull["running"]:
        return {"ok": False, "error": "لا سحبَ مفتوحًا — ابدأ من جديد", "restart": True}
    if _pull["cancel"]:
        _pull["running"] = False
        return {"ok": False, "error": "أُوقف السحب من الصفحة", "cancelled": True}
    try:
        if op == "list":
            out = job.list(int(req.get("page") or 1), str(req.get("html") or ""))
        elif op == "orders":
            out = job.orders(req.get("orders") or {})
        elif op == "save":                      # حفظ ما جُمع حتى الآن دون إغلاق السحب (كل بضع صفحات)
            if job.units:
                _pull_finish(job.units, job.meta(), _feed["ws"], _feed["cfg"], _feed["apply"],
                             merge=_feed.get("merge", True))
                _pull.update({"running": True, "phase": "orders"})
            out = {"saved": len(job.units)}
        elif op == "finish":
            units, meta = job.units, job.meta()
            if not units:
                if job.known and meta["skipped"].get("known"):
                    _pull.update({"phase": "done", "units": 0, "found": 0, "nothing_new": True})
                else:
                    _pull["error"] = "لم يرجع أي طلب صالح من سلة"
            else:
                _pull_finish(units, meta, _feed["ws"], _feed["cfg"], _feed["apply"],
                             merge=_feed.get("merge", True))
            _pull["running"] = False
            _pull["at"] = renew.now_iso()
            _feed["job"] = None
            return {"ok": True, "units": len(units), "found": meta["with_credentials"],
                    "skipped": meta["skipped"], "pages": meta["pages"]}
        else:
            return {"ok": False, "error": "طلب غير معروف"}
    except Exception as e:
        _pull.update({"error": ("%s: %s" % (type(e).__name__, e))[:300], "running": False})
        return {"ok": False, "error": _pull["error"]}
    _pull.update({**job.progress(), "heartbeat": time.time()})
    return {"ok": True, **out, **job.progress()}


def pull_status_for(ws):
    """حالة السحب لصفحة التجديد. سحبُ مساحةٍ أخرى (الإضافة تدخل بالأدمن والصفحة
    بالحساب مثلًا) يُعرض تقدّمُه أيضًا معلَّمًا `foreign` — أرقامٌ لا أسرار — فلا تُرفض
    الضغطة بـ«سحبٌ جارٍ» بينما الصفحة لا تُري شيئًا."""
    if _pull.get("owner") == ws:
        return {**_pull, "stale": pull_is_stale()}
    if _pull["running"]:
        return {k: _pull.get(k) for k in ("running", "phase", "page", "done", "total", "units",
                                          "found", "source", "heartbeat", "started")} | {
            "foreign": True, "stale": pull_is_stale()}
    return {"running": False}


def pull_busy_error():
    """«سحبٌ جارٍ بالفعل» بتفاصيله: مصدره وصفحته وآخر نبضة — لا جملةً عارية."""
    src = {"panel": "بالكوكيز", "extension": "من جهازك عبر الإضافة"}.get(_pull.get("source"), "برمز سلة")
    ago = int(time.time() - float(_pull.get("heartbeat") or time.time()))
    bits = ["سحبٌ جارٍ بالفعل (%s" % src]
    if _pull.get("page"):
        bits.append("صفحة %s" % _pull["page"])
    if _pull.get("total"):
        bits.append("%s من %s" % (_pull.get("done", 0), _pull["total"]))
    bits.append("آخر نشاط قبل %d ث)" % ago)
    return " · ".join(bits) + " — يُستبدل تلقائيًا إن مرّت دقيقتان بلا نشاط، أو أوقفه ثم ابدأ."


def pull_is_stale():
    """سحبٌ «جارٍ» بلا نبضٍ منذ PULL_STALE ثانية: خيطه علق أو مات مع عمليةٍ سابقة."""
    return bool(_pull["running"]) and (time.time() - float(_pull.get("heartbeat") or 0)) > PULL_STALE


def start_renew_pull(st, ws, cfg, with_history=True, apply_index=True, max_months=15, fresh=False):
    if _pull["running"] and not pull_is_stale():
        return {"ok": False, "error": pull_busy_error()}
    token = renew_salla_token(st, cfg)
    session = None if token else renew_pull_session(st, cfg)   # بلا توكن: جلسة اللوحة
    if not token and session is None:
        return {"ok": False, "error": "لا رمز سلة ولا كوكيز لوحة سلة — اضبط أحدهما في إعداد المساحة"}
    replaced = bool(_pull["running"])                          # معلّقٌ يُستبدل
    gen = int(_pull.get("gen") or 0) + 1
    _pull.update({"running": True, "owner": ws, "phase": "orders", "done": 0, "total": 0,
                  "units": 0, "found": 0, "error": "", "cancel": False, "page": 0,
                  "applied": False, "session_expired": False, "gen": gen,
                  "heartbeat": time.time(), "started": time.time(),
                  "source": "api" if token else "panel"})
    threading.Thread(target=_pull_worker,
                     args=(token, with_history, apply_index, ws, cfg, session, max_months, gen, fresh),
                     daemon=True).start()
    return {"ok": True, "replaced_stale": replaced}


def renew_pull_cookie(st, cfg=None):
    """كوكيز لوحة سلة للسحب: كوكيز إعداد المساحة إن لُصقت فيه (لكل حساب كوكيزه)،
    وإلا كوكيز الأدمن العامة — كالرمز سواءً بسواء."""
    if cfg:
        own = str(renew.normalize_config(cfg).get("panel_cookie") or "").strip()
        if own:
            return own
    return salla_service_cookie(st)


def renew_pull_session(st, cfg=None):
    cookie = renew_pull_cookie(st, cfg)
    if not cookie:
        return None
    try:
        return salla_web.Session(cookie)
    except salla_web.WebError:
        return None


def renew_pull_ready(st, cfg):
    """أيمكن بدء السحب؟ بتوكن الواجهة أو بكوكيز لوحة سلة (المساحة أو الأدمن)."""
    return bool(renew_salla_token(st, cfg)) or bool(renew_pull_cookie(st, cfg))



# ---- تصدير خطوط اللوحة (خلفيّ) ----
_lines_job = {"running": False, "done": 0, "total": 0, "error": "", "at": "", "cancel": False}


def _lines_worker(gate, ws):
    try:
        def prog(seen, last=1, page=1):
            _lines_job.update({"done": seen, "total": max(seen, (last or 1) * 50)})

        rows = _all_web_lines(gate, prog)
        n = renew.save_lines(ws, rows, gate.get("name", ""), gate.get("host", ""))
        _lines_job.update({"done": n, "total": n})
    except xm_web.CaptchaNeeded:
        _lines_job["error"] = "اللوحة تطلب كود تحقّق — سجّل الدخول لها من صفحة الإنشاء"
    except Exception as e:
        _lines_job["error"] = str(e)[:300]
    finally:
        _lines_job["running"] = False
        _lines_job["at"] = renew.now_iso()


def start_lines_export(st, ws, cfg, accounts, side="source"):
    if _lines_job["running"]:
        return {"ok": False, "error": "تصديرٌ جارٍ بالفعل"}
    cfg = renew.normalize_config(cfg)
    acct = next((a for a in accounts
                 if str(a.get("id")) == str(cfg[side]["account_id"])), None)
    gate = find_gate(acct, cfg[side]["gate_id"]) if acct else None
    ok, why = renew.gate_allowed(gate)
    if not ok:
        return {"ok": False, "error": why if gate else "البوابة غير مضبوطة"}
    if gate.get("mode") != "web":
        return {"ok": False, "error": "التصدير الكامل متاح على بوابات جلسة الويب"}
    _lines_job.update({"running": True, "owner": ws, "done": 0, "total": 0,
                       "error": "", "cancel": False})
    threading.Thread(target=_lines_worker, args=(gate, ws), daemon=True).start()
    return {"ok": True}


# ---- سحب كل يوزرات البوابة إلى Excel (خلفيّ، بعدّاد حيّ) ----
# لكل (حساب، بوابة) مهمّةٌ مستقلّة، فيرى كلُّ شخصٍ عدّاد سحبه هو. الحالة تُقرأ
# من /api/users-export/progress كل ثانيةٍ تقريبًا لعرض «جاري السحب… N».
_export_jobs = {}
_export_lock = threading.Lock()


def _export_key(acct_id, gate_id):
    return "%s__%s" % (acct_id, gate_id)


def _all_gate_lines(gate, progress=None):
    """كل يوزرات البوابة للتصدير — بوابةُ ويب (كاسبر/Xtream) أو فالكون."""
    if gate.get("mode") == "falcon":
        return falcon_api.all_lines(gate["api_url"], gate["api_key"], progress)
    return _all_web_lines(gate, progress)


def _export_host(gate):
    """هوست البوابة للتصدير؛ يُحلّ من فالكون إن لم يكن مضبوطًا في البوابة."""
    h = (gate.get("host") or "").strip()
    if h or gate.get("mode") != "falcon":
        return h
    try:
        return falcon_api.host(gate["api_url"], gate["api_key"]) or ""
    except Exception:
        return ""


def _export_worker(acct_id, gate_id, gate, key):
    job = _export_jobs[key]
    try:
        def prog(seen, last=1, page=1):
            job.update({"done": seen, "total": max(seen, (last or 1) * 50)})

        rows = _all_gate_lines(gate, prog)
        n = users_export.replace_all(DATA_DIR, acct_id, gate_id, gate.get("name"),
                                     rows, _export_host(gate))
        job.update({"count": n, "done": n, "total": n})
    except xm_web.CaptchaNeeded:
        job["error"] = "اللوحة تطلب كود تحقّق — سجّل الدخول لها من الصفحة"
    except xm_web.LoginFailed as e:
        job["error"] = str(e)[:200]
    except falcon_api.FalconError as e:
        job["error"] = str(e)[:200]
    except Exception as e:
        job["error"] = str(e)[:200]
    finally:
        job["running"] = False
        job["at"] = time.strftime("%Y-%m-%d %H:%M")


def start_users_export(acct_id, gate_id, gate):
    key = _export_key(acct_id, gate_id)
    with _export_lock:
        j = _export_jobs.get(key)
        if j and j.get("running"):
            return {"ok": False, "running": True, "error": "سحبٌ جارٍ بالفعل"}
        _export_jobs[key] = {"running": True, "done": 0, "total": 0, "count": 0,
                             "error": "", "at": ""}
    threading.Thread(target=_export_worker, args=(acct_id, gate_id, gate, key),
                     daemon=True).start()
    return {"ok": True, "running": True}


def export_progress(acct_id, gate_id):
    j = _export_jobs.get(_export_key(acct_id, gate_id))
    if not j:
        return {"running": False, "idle": True, "done": 0, "total": 0}
    return {k: j.get(k) for k in ("running", "done", "total", "count", "error", "at")}


# ---- عدّاد الإنشاء الحيّ ----
# دفعةٌ من ٢٠ يوزرًا تأخذ دقيقةً أو أكثر في طلبٍ واحد، فيُسجَّل تقدّمها هنا وتقرؤه الصفحة
# من /api/create/progress كل ثانيةٍ تقريبًا: «جاري الإنشاء… ٧ من ٢٠». المفتاح (الحساب، رقمٌ
# تولّده الصفحة لكل ضغطة) فلا تتداخل دفعتان في تبويبين، ولا يرى حسابٌ دفعة غيره.
_create_jobs = {}
_create_lock = threading.Lock()
CREATE_JOB_TTL = 600                              # ثوانٍ يبقى فيها عدّاد دفعةٍ انتهت


def create_job_id(v):
    v = str(v or "").strip()
    return v if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", v) else ""


def create_job_start(acct_id, job, total):
    """يبدأ عدّاد دفعة ويرجّع دالة التقدّم (أو None بلا رقم دفعة)."""
    if not job:
        return None
    now = time.time()
    with _create_lock:
        for k, j in list(_create_jobs.items()):   # تنظيف ما انتهى منذ مدة
            if not j["running"] and now - j["t"] > CREATE_JOB_TTL:
                _create_jobs.pop(k, None)
        rec = _create_jobs[_export_key(acct_id, job)] = {
            "running": True, "done": 0, "total": total, "phase": "create", "t": now}

    def progress(done, phase="create"):
        rec.update({"done": min(int(done), total), "phase": phase, "t": time.time()})
    return progress


def create_job_end(acct_id, job, done):
    rec = _create_jobs.get(_export_key(acct_id, job)) if job else None
    if rec:
        rec.update({"running": False, "done": done, "phase": "done", "t": time.time()})


def create_progress(acct_id, job):
    rec = _create_jobs.get(_export_key(acct_id, job)) if job else None
    if not rec:
        return {"running": False, "idle": True, "done": 0, "total": 0}
    return {k: rec.get(k) for k in ("running", "done", "total", "phase")}


# ---- سحب يوزرات لوحات المقارنة (خلفيّ) ----
# لكل لوحةٍ بوابتُها (account_id/gate_id)؛ تُسحب يوزراتها كلها وتُخزَّن باسم
# اللوحة، ثم تُقارَن بخطوط سلة. يمرّ على كل اللوحات المضبوطة في طلبةٍ واحدة.
_panels_job = {"running": False, "phase": "", "panel": "", "done": 0, "total": 0,
               "error": "", "at": "", "cancel": False, "results": []}


def _panels_worker(entries, ws):
    results = []
    try:
        for (panel_id, name, gate, acct_id) in entries:
            if _panels_job["cancel"]:
                break
            _panels_job.update({"phase": "pull", "panel": name, "done": 0, "total": 0})

            def prog(seen, last, page, _n=name):
                _panels_job.update({"done": seen, "total": max(seen, (last or 1) * 50)})

            try:
                rows = _all_gate_lines(gate, prog)      # ويب (مرح/كاسبر) أو فالكون (API)
                n = panels.save_panel_lines(ws, panel_id, name, rows)
                # اللقطة نفسها تُكتب في ملف تصدير البوابة الذي تبحث فيه صفحة الإنشاء
                # أولًا — فلا تُسأل اللوحة الحيّة عمّا سُحب هنا للتوّ.
                if n and acct_id:
                    try:
                        users_export.replace_all(DATA_DIR, acct_id, gate.get("id"), gate.get("name"),
                                                 rows, _export_host(gate))
                    except Exception:
                        pass
                results.append({"panel": name, "count": n, "ok": True,
                                "error": "" if n else "رجعت اللوحة صفر يوزر — تحقّق من نوع البوابة (casper/Xtream) وبياناتها"})
            except xm_web.CaptchaNeeded:
                results.append({"panel": name, "ok": False,
                                "error": "اللوحة تطلب كود تحقّق"})
            except falcon_api.FalconError as e:
                results.append({"panel": name, "ok": False, "error": "فالكون: " + str(e)[:180]})
            except Exception as e:
                results.append({"panel": name, "ok": False, "error": str(e)[:200]})
            _panels_job["results"] = list(results)
    finally:
        _panels_job.update({"running": False, "phase": "done", "panel": "",
                            "at": renew.now_iso(), "results": results})


def start_panels_pull(st, ws, cfg, accounts):
    if _panels_job["running"]:
        return {"ok": False, "error": "سحبٌ جارٍ بالفعل"}
    cfg = renew.normalize_config(cfg)
    entries = []
    for p in cfg["panels"]:
        acct = next((a for a in accounts
                     if str(a.get("id")) == str(p.get("account_id"))), None)
        gate = find_gate(acct, p.get("gate_id")) if acct else None
        if not gate:
            return {"ok": False, "error": "اللوحة «%s» بلا بوابة مضبوطة" % p["name"]}
        if gate.get("mode") not in ("web", "falcon"):
            return {"ok": False,
                    "error": "سحب اليوزرات متاح على بوابات جلسة الويب وفالكون (اللوحة «%s»)" % p["name"]}
        entries.append((p["id"], p["name"], gate, str(acct.get("id") or "")))
    if not entries:
        return {"ok": False, "error": "لا لوحات مضبوطة — أضف لوحةً وهوستاتها أولًا"}
    _panels_job.update({"running": True, "owner": ws, "phase": "start", "panel": "",
                        "done": 0, "total": 0, "error": "", "cancel": False, "results": []})
    threading.Thread(target=_panels_worker, args=(entries, ws), daemon=True).start()
    return {"ok": True, "panels": len(entries)}


# ---- تصدير Excel: المقارنة ويوزرات اللوحات ----
_KIND_AR = {
    panels.DURATION_MISMATCH: "فرق مدّة",
    panels.MISSING: "مفقود على اللوحة",
    panels.WRONG_PANEL: "لوحة مختلفة",
    panels.HOST_UNMAPPED: "هوست غير مربوط",
    panels.OK: "مطابق",
}


def _days_arg(v):
    """معامل days من الرابط → عددٌ في [1,365] أو None (فيُستعمل المحفوظ)."""
    try:
        n = int(str(v or "").strip())
        return max(1, min(365, n))
    except (TypeError, ValueError):
        return None


def _compare_xlsx(ws, cfg, days=None):
    res = panels.compare(cfg, ws, days)
    headers = ["الحالة", "اليوزر", "رقم الطلب", "التاريخ", "الهوست", "اللوحة (بالهوست)",
               "وُجد على", "سلة (أشهر)", "اللوحة (أشهر)", "الفرق", "باقة اللوحة",
               "انتهاء اللوحة", "المنتج", "SKU"]
    rows = [[_KIND_AR.get(r["kind"], r["kind"]), r["username"], r["order"], r["date"],
             r["host"], r["panel_name"], r["found_panel_name"], r["store_months"],
             r["panel_months"], r.get("months_diff", ""), r["panel_package"],
             r["panel_exp"], r["product"], r["sku"]] for r in res["rows"]]
    s = res["summary"]
    summary = [["إجمالي خطوط سلة", s.get("store_lines", 0)],
               ["مطابق", s.get(panels.OK, 0)],
               ["فرق مدّة", s.get(panels.DURATION_MISMATCH, 0)],
               ["مفقود على اللوحة", s.get(panels.MISSING, 0)],
               ["لوحة مختلفة", s.get(panels.WRONG_PANEL, 0)],
               ["هوست غير مربوط", s.get(panels.HOST_UNMAPPED, 0)],
               ["بلا يوزر (لا يُطابَق)", s.get("no_username", 0)]]
    return xlsx_write.build_xlsx([("المقارنة", headers, rows),
                                  ("ملخّص", ["البند", "العدد"], summary)])


def _renewal_xlsx(ws, cfg, days=None):
    r = panels.renewal_list(cfg, ws, days)
    headers = ["الحالة", "أيام متبقّية", "اليوزر", "جوال العميل", "رقم الطلب",
               "اللوحة", "انتهاء اللوحة", "المدّة المباعة", "المنتج"]
    rows = [["منتهٍ" if x["expired"] else "قريب الانتهاء", x["days_left"],
             x["username"], x.get("phone", ""), x["order"],
             x["found_panel_name"] or x["panel_name"], x["panel_exp"],
             x["store_months"], x["product"]] for x in r["rows"]]
    return xlsx_write.build_xlsx([("للتجديد", headers, rows)])


def _store_lines_xlsx(ws):
    """الاشتراكات المسحوبة من سلة ملفَّ Excel يقبله «استيراد الطلبات» في متجر
    ssouq-store كما هو: أعمدته بأسمائها هناك (رقم الطلب، اسم العميل، اسم المنتج،
    الكود…)، صفٌّ لكل يوزر، فيُنشأ الطلب وعميله وتُسلَّم بياناته — والمكرَّر برقمه
    يُتخطّى هناك. ومعها أعمدةٌ للمقارنة (المدة، الانتهاء، الهوست…)."""
    d = panels.load_store_lines(ws)
    headers = ["رقم الطلب", "تاريخ الطلب", "حالة الطلب", "اسم العميل", "رقم الجوال",
               "اسم المنتج", "الكمية", "سعر المنتج", "الكود", "تاريخ الانتهاء",
               "المدة (أشهر)", "الأجهزة", "الهوست", "اليوزر", "كلمة المرور", "رابط الطلب",
               "مكرر"]
    # اليوزر الواحد في أكثر من طلب = اشتراكٌ بيع مرتين: يُعلَّم «مكرر» بأرقام الطلبات
    # الأخرى ليُنشأ للعميل يوزر جديد.
    orders_of = {}
    for r in d.get("lines", []):
        if r.get("username"):
            orders_of.setdefault(r["username"], set()).add(str(r.get("order", "")))
    rows = []
    # الأقدم أولًا: المتجر يسلّم اليوزر لأول طلبٍ يمرّ عليه، فيجب أن يكون صاحبه الأول (يحتفظ به) لا اللاحق.
    ordered = sorted(d.get("lines", []), key=lambda r: (str(r.get("date") or "9999"), str(r.get("order", ""))))
    for r in ordered:
        others = sorted(orders_of.get(r.get("username") or "", set()) - {str(r.get("order", ""))})
        code = " | ".join(x for x in (
            ("Host " + r["host"]) if r.get("host") else "",
            ("Username " + r["username"]) if r.get("username") else "",
            ("Password " + r["password"]) if r.get("password") else "") if x)
        rows.append([r.get("order", ""), r.get("date", ""), r.get("status", "") or "طلبك مؤكد",
                     r.get("customer", ""), r.get("phone", ""), r.get("product", ""), 1,
                     re.sub(r"[^\d.]", "", str(r.get("price", ""))), code, r.get("expiry", ""),
                     r.get("months", 0), r.get("devices", 1), r.get("host", ""),
                     r.get("username", ""), r.get("password", ""), r.get("admin_url", ""),
                     ("مكرر مع " + "، ".join(others)) if others else ""])
    return xlsx_write.build_xlsx([("اشتراكات سلة", headers, rows)])


def card_gates(accounts):
    """{(الحساب، البوابة): البوابة ورابط شرحها الفعلي} لسطر الكود في «غير المعروض»."""
    return {(str(a.get("id")), str(g.get("id"))): with_guide(a, g)
            for a in (accounts or []) for g in (a.get("gates") or [])}


def split_users(accounts):
    """{(الحساب، البوابة): {يوزر: أشهر الجزء}} المسجَّلة في «حسابات متبقية» — بأي حالة غير المحذوف."""
    out = {}
    for a in (accounts or []):
        try:
            db = split_subs.load(DATA_DIR, a["id"])
        except Exception:
            continue
        for rec in db.get("lines", {}).values():
            m = (rec.get("slice") or {}).get("months") or 0
            gk = out.setdefault((str(a["id"]), str(rec.get("gate_id", ""))), {})
            u = str(rec.get("username", "")).lower()
            gk[u] = max(int(gk.get(u, 0) or 0), int(m or 0))    # {يوزر: أشهر الجزء}
    return out


def replacement_users(accounts):
    """{(الحساب، البوابة): {يوزرات}} أُنشئت بديلًا عن رقمٍ قديم لعميل (user_links):
    مسلَّمة للعميل فليست «غير معروضة» وإن لم تظهر في طلبٍ ولا مخزون."""
    out = {}
    for a in (accounts or []):
        for g in (a.get("gates") or []):
            try:
                recs = user_links.load(user_links.path(DATA_DIR, a["id"], g["id"]))
            except Exception:
                continue
            if recs:
                out[(str(a["id"]), str(g["id"]))] = {str(r["new"]).lower() for r in recs}
    return out


def users_export_disposition(acct, gate, mtime=None):
    """اسم ملف يوزرات البوابة عند التنزيل: الحساب والبوابة وتاريخ السحب — بالعربية (filename*، RFC 5987) ومعه بديلٌ لاتيني بالمعرّفات،
    فلا يُنزَّل كل ملفٍ باسم «users-_.xlsx» (الاسم العربي كان يُحذف كله) ولا يختلط ملفا حسابين للمنصة نفسها."""
    from urllib.parse import quote
    day = time.strftime("%Y-%m-%d", time.localtime(mtime)) if mtime else ""
    parts = [str((acct or {}).get("name") or (acct or {}).get("username") or ""), str(gate.get("name") or gate.get("host") or "")]
    label = " - ".join(p.strip() for p in parts if p and p.strip()) or str(gate.get("id") or "gate")
    nice = re.sub(r'[\\/:*?"<>|\r\n]+', "_", "users - %s%s.xlsx" % (label, (" - " + day) if day else ""))
    plain = re.sub(r"[^A-Za-z0-9_.-]+", "_", "users-%s-%s%s.xlsx" % ((acct or {}).get("id", ""), gate.get("id", ""), ("-" + day) if day else ""))
    return "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (plain, quote(nice, safe=""))


def replacements_export(accounts, ws, cfg=None):
    """الحسابات البديلة كلها لنقلها إلى المتجر (panels.replacements_export) بروابط user_links من كل البوابات وهوست كلٍّ منها."""
    links = []
    for a in (accounts or []):
        for g in (a.get("gates") or []):
            try:
                recs = user_links.load(user_links.path(DATA_DIR, a["id"], g["id"]))
            except Exception:
                continue
            links += [dict(r, host=g.get("host", ""), gate=g.get("name") or g.get("host") or "") for r in recs]
    hosts = {}
    for p in renew.normalize_config(cfg or {})["panels"]:
        h = p.get("card_host") or ("http://" + p["hosts"][0] if p.get("hosts") else "")
        if h:
            hosts[p["id"]] = h
    return panels.replacements_export(ws, links, hosts)


DUP_MSG_NEW, DUP_MSG_OLD, wa_line = panels.DUP_MSG_NEW, panels.DUP_MSG_OLD, panels.wa_line   # القوالب في panels (تُرقّى بها الرسائل القديمة المحفوظة)


def _wa_phone(v):
    return salla_api.normalize_phone(v, "")


HOST_MSG = ("السلام عليكم ورحمة الله *{name}* 👋\n\n"
            "*📢 إشعار: تغيير الهوست*\n"
            "هوست اشتراككم الحالي:\n{host}\n\n"
            "*✅ الهوست الجديد:*\n{new_host}\n\n"
            "*📖 شرح التفعيل:*\n{guide}\n\n"
            "*📲 قناتنا على واتساب* (تصلكم فيها التحديثات أولًا بأول):\n{channel}\n\n"
            "نحن في خدمتكم دائمًا 🌹")
HOST_DAILY_CAP = 40         # سقف يومي حذر لرسائل الهوست من رقمٍ واحد (واتساب يقيّد الإرسال الجماعي غير الرسمي)


def host_guide(accounts, host):
    """رابط الشرح المذكور في بوابة هذا الهوست (الخاص بها، وإلا رابط حسابها)، أو ""."""
    nh = renew.norm_host(host)
    for a in (accounts or []):
        for g in a.get("gates", []):
            if nh and renew.norm_host(g.get("host")) == nh:
                u = gate_guide(g, a.get("guide_url", ""))
                if u:
                    return u
    return ""


def channel_link():
    """رابط قناة واتساب المربوطة في صفحة المحتوى، أو ""."""
    try:
        inv = content.channel(DATA_DIR).get("invite") or ""
    except Exception:
        inv = ""
    return ("https://whatsapp.com/channel/" + inv) if inv and not inv.startswith("http") else inv


def line_sub(ln, panel_name=""):
    """نوع اشتراك صفّ من المتجر: smart · falcon · casper أو "" — من علامة فالكون ثم اسم المنتج واللوحة."""
    if ln.get("falcon"):
        return "falcon"
    text = ("%s %s" % (ln.get("product", ""), panel_name)).lower()
    return next((k for k, words in _SUB_WORDS.items() if any(w in text for w in words)), "")


def host_audience(cfg, ws, host, include_expired=False, sub="", skip_sent=True, after=""):
    """مشتركو هوستٍ معيّن من اشتراكات المتجر المسحوبة: عميلٌ لكل جوال (بيوزراته)، ومن لا جوال له يُعدّ ولا يُرسَل إليه."""
    nh = renew.norm_host(host)
    if not nh:
        return {"error": "اكتب الهوست"}
    today = renew._today()
    by_phone, no_phone, expired_n, lines_n, subs = {}, [], 0, 0, {}
    pnames = {p.get("id"): p.get("name", "") for p in (renew.normalize_config(cfg or {}).get("panels") or [])}
    pidx = panels.host_index(renew.normalize_config(cfg or {}).get("panels") or [])
    sent = {m["phone"] for m in panels.load_dup_log(ws, 100000)
            if m.get("kind") == "host" and m.get("ok") and m.get("order") == "host:" + nh}
    sent_n = 0
    day = renew.now_iso()[:10]
    sent_today = sum(1 for m in panels.load_dup_log(ws, 100000)
                     if m.get("kind") == "host" and m.get("ok") and str(m.get("at", ""))[:10] == day)
    for ln in panels.load_store_lines(ws).get("lines", []):
        if renew.norm_host(ln.get("host")) != nh:
            continue
        k = line_sub(ln, pnames.get(pidx.get(nh), ""))
        subs[k] = subs.get(k, 0) + 1
        if sub and k != sub:
            continue
        lines_n += 1
        exp = renew.parse_date(ln.get("expiry"))
        expired = bool(exp and exp < today)
        if expired and not include_expired:
            expired_n += 1
            continue
        phone = _wa_phone(ln.get("phone"))
        if not phone:
            no_phone.append({"username": ln.get("username", ""), "customer": ln.get("customer", ""),
                             "order": ln.get("order", "")})
            continue
        r = by_phone.setdefault(phone, {"phone": phone, "name": ln.get("customer", ""), "usernames": [],
                                        "expiry": "", "expired": expired, "sent": phone in sent})
        r["usernames"].append(ln.get("username", ""))
        e = str(ln.get("expiry") or "")
        if e > r["expiry"]:
            r["expiry"] = e
        r["expired"] = r["expired"] and expired
    rec = sorted(by_phone.values(), key=lambda r: (r["name"] or "", r["phone"]))
    sent_n = sum(1 for r in rec if r["sent"])
    after_found, after_skipped = None, 0
    ap = _wa_phone(after)
    if ap:                                      # ابدأ بعد هذا الرقم: يُحذف ما قبله وهو نفسه بترتيب القائمة
        idx = next((i for i, r in enumerate(rec) if r["phone"] == ap), None)
        after_found = idx is not None
        if idx is not None:
            after_skipped, rec = idx + 1, rec[idx + 1:]
    if skip_sent:
        rec = [r for r in rec if not r["sent"]]
    return {"host": host, "recipients": rec, "no_phone": no_phone, "expired_skipped": expired_n,
            "lines": lines_n, "channel": channel_link(), "template": HOST_MSG, "sent_before": sent_n,
            "daily_cap": HOST_DAILY_CAP, "sent_today": sent_today, "after_found": after_found, "after_skipped": after_skipped,
            "subs": {k or "other": v for k, v in subs.items()}, "sub": sub}


# ---- إرسال رسالة الهوست كمهمة خلفية على الخادم: تستمر لو أُغلقت الصفحة، وتُستأنف بعد إعادة التشغيل ----
HOST_JOB_FILE = "renew_host_job.json"
_hj_lock = threading.Lock()
_hj_threads = {}


def _hj_path(ws):
    return os.path.join(ws, HOST_JOB_FILE)


def host_job_load(ws):
    try:
        with open(_hj_path(ws), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _hj_update(ws, fn):
    """يعدّل المهمة المحفوظة ذرّيًا (يقرؤها طازجةً فلا يُمحى إيقاف المدير) ويرجّعها."""
    with _hj_lock:
        job = host_job_load(ws)
        if job is None:
            return None
        fn(job)
        renew._write_json(_hj_path(ws), job)
        return job


def _hj_wait(job, n_done):
    plan = job.get("plan") or {}
    w = float(plan.get("gap", 8)) + random.random() * float(plan.get("jitter", 3))
    if plan.get("pause") and n_done % max(1, int(plan.get("batch", 20))) == 0:
        w += float(plan["pause"])
    return w


def _hj_run(ws):
    try:
        while True:
            job = host_job_load(ws)
            if not job or job.get("status") != "running" or job.get("idx", 0) >= len(job.get("queue", [])):
                break
            item = job["queue"][job["idx"]]
            try:
                r, how = dup_wa_send(load_store(), item["phone"], item["text"])
                ok = bool(r.get("ok")) and not r.get("dry")
                err = "" if ok else (r.get("error") or "لا رقم واتساب مربوط (وضع تجريبي)")
            except Exception as e:
                how, ok, err = "contest", False, str(e)[:160]
            comp = job.get("kind") == "comp" and item.get("order")      # رسالة تعويض: تُعلَّم في «الرسائل» أيضًا
            try:
                panels.log_dup_send(ws, {"order": item["order"] if comp else "host:" + job.get("host_norm", ""),
                                         "kind": "comp" if comp else "host",
                                         "name": item.get("name", ""), "phone": item["phone"], "text": item["text"]},
                                    how, ok, err)
                if comp:
                    panels.set_dupe_msg(ws, item["order"], item.get("idx"), text=item["text"],
                                        sent={"ok": ok, "how": how, "at": renew.now_iso(), "error": err})
            except OSError:
                pass

            down = (not ok) and how == "contest" and str(err).startswith(CONTEST_DOWN)

            def upd(j):
                if down:                         # رقم المسابقة منقطع: لا نحرق الأرقام — ننتظر دقيقة ونعيد الرقم نفسه
                    j["waits"] = j.get("waits", 0) + 1
                    j["error"] = err
                    if j["waits"] >= 15 and j.get("status") == "running":
                        j["status"] = "error"
                        j["error"] = "توقّف الإرسال بعد انتظار ١٥ دقيقة: " + err
                    elif j.get("status") == "running":
                        j["next_at"] = time.time() + 60
                    return
                j["waits"] = 0
                if j.get("error") and j.get("status") == "running":
                    j["error"] = None
                j["idx"] = j.get("idx", 0) + 1
                j["last_phone"] = item["phone"]
                if ok:
                    j["sent"] = j.get("sent", 0) + 1
                    j["streak"] = 0
                    j.setdefault("ok", []).append(item["phone"])
                else:
                    j["failed"] = j.get("failed", 0) + 1
                    j["streak"] = j.get("streak", 0) + 1
                    j.setdefault("errors", {})[item["phone"]] = err
                if j.get("streak", 0) >= 6 and j.get("status") == "running":   # ست متتالية: الرقم المربوط نفسه مقطوع غالبًا
                    j["status"] = "error"
                    j["error"] = "توقّف الإرسال: فشلت ٦ رسائل متتالية — آخر خطأ: %s" % err
                elif j["idx"] >= len(j["queue"]) and j.get("status") == "running":
                    j["status"] = "done"
                if j.get("status") == "running":
                    j["next_at"] = time.time() + _hj_wait(j, j["idx"])
            job = _hj_update(ws, upd)
            while job and job.get("status") == "running" and time.time() < job.get("next_at", 0):
                time.sleep(1)
                job = host_job_load(ws)
    finally:
        with _hj_lock:
            _hj_threads.pop(ws, None)
        _hj_update(ws, lambda j: j.update(finished_at=time.time()) if j.get("status") != "running" else None)


def _hj_spawn(ws):
    with _hj_lock:
        t = _hj_threads.get(ws)
        if t and t.is_alive():
            return
        t = threading.Thread(target=_hj_run, args=(ws,), daemon=True, name="host-job")
        _hj_threads[ws] = t
    t.start()


def host_job_start(ws, req):
    old = host_job_load(ws)
    if old and old.get("status") == "running":
        return 409, {"error": "يوجد إرسال جارٍ — أوقفه أولًا"}
    q, kind = [], "comp" if req.get("kind") == "comp" else "host"
    for it in (req.get("queue") or [])[:2000]:
        ph, tx = _wa_phone((it or {}).get("phone")), str((it or {}).get("text") or "").strip()
        if ph and tx:
            q.append({"phone": ph, "name": str(it.get("name") or "")[:60], "text": tx[:1500]})
            if kind == "comp":
                q[-1].update(order=str(it.get("order") or ""), idx=it.get("idx") if isinstance(it.get("idx"), int) else 0)
    if not q:
        return 400, {"error": "لا أحد للإرسال"}
    pl = req.get("plan") or {}
    plan = {"gap": max(3.0, float(pl.get("gap") or 8)), "jitter": min(30.0, max(0.0, float(pl.get("jitter") or 3))),
            "pause": min(900.0, max(0.0, float(pl.get("pause") or 0))), "batch": max(5, int(pl.get("batch") or 20))}
    job = {"id": secrets.token_hex(4), "host": str(req.get("host") or ""), "host_norm": renew.norm_host(req.get("host")),
           "status": "running", "queue": q, "idx": 0, "sent": 0, "failed": 0, "ok": [], "errors": {}, "plan": plan,
           "started_at": time.time(), "next_at": 0, "total": len(q), "test": bool(req.get("test")), "kind": kind}
    with _hj_lock:
        renew._write_json(_hj_path(ws), job)
    _hj_spawn(ws)
    return 200, host_job_view(job)


def host_job_stop(ws):
    job = _hj_update(ws, lambda j: j.update(status="stopped") if j.get("status") == "running" else None)
    return (200, host_job_view(job)) if job else (404, {"error": "لا مهمة"})


def host_job_view(job):
    """حال المهمة للصفحة بلا نصوص الطابور: التقدّم والمتبقي والمدة التقريبية."""
    if not job:
        return {"job": None}
    left = max(0, job.get("total", 0) - job.get("idx", 0))
    plan = job.get("plan") or {}
    mean = float(plan.get("gap", 8)) + float(plan.get("jitter", 3)) / 2
    eta = left * mean + (left // max(1, int(plan.get("batch", 20)))) * float(plan.get("pause", 0))
    return {"job": {k: job.get(k) for k in ("id", "host", "host_norm", "status", "total", "idx", "sent", "failed", "ok",
                                            "errors", "plan", "started_at", "next_at", "last_phone", "error",
                                            "finished_at", "test", "kind")} | {"eta": int(eta), "now": time.time()}}


def host_job_status(ws):
    job = host_job_load(ws)
    if job and job.get("status") == "running":
        _hj_spawn(ws)                          # استئناف إن توقّفت الخيط (إعادة تشغيل الخادم)
    return host_job_view(job)


def host_job_resume_all():
    roots = [DATA_DIR]
    base = os.path.join(DATA_DIR, "renew_ws")
    if os.path.isdir(base):
        roots += [os.path.join(base, d) for d in os.listdir(base)]
    for ws in roots:
        j = host_job_load(ws)
        if j and j.get("status") == "running":
            _hj_spawn(ws)


OLD_MISSING = "اليوزر القديم غير موجود على اللوحة"
NO_GATE_SEARCHED = "لم تُفحص أي لوحة: لا بوابة (ويب/فالكون) مربوطة بهوست الطلب ومن نوعه — اختر بوابة التغيير أو اربط اللوحة ببوابة في «اللوحات وهوستاتها»"
LAST_SEARCHED = {}      # يوزر ← اللوحات التي فُحصت فلم تجده (لذكرها في الرسالة فيُتحقّق منها)


def missing_note(username):
    """«غير موجود على اللوحة (فُحصت: مرح · كاسبر)» — ما فُحص فعلًا، فيعرف المشغّل أين يتحقّق."""
    t = LAST_SEARCHED.get(str(username or ""), [])
    return OLD_MISSING + (" (فُحصت: " + " · ".join(t) + ")" if t else "")


def gate_sub(acct, gate):
    """نوع اشتراك البوابة: smart (مرح) · casper · falcon — أو "" إن لم يُعرف. لا يُخلط بين نوعين: يوزر سمارت
    لا يُبحث عنه ولا يُغيَّر ولا يُنشأ بديله في بوابة كاسبر أو فالكون، وإن تشابهت الأرقام."""
    return guide_sub_key(with_guide(acct, gate or {})) if gate else ""


def _dup_candidates(accounts, cfg, acct, gate, row):
    """بوابات يُبحث فيها عن اليوزر القديم: بوابة لوحة الصف أولًا، ثم كل بوابة (ويب/فالكون) تشاركها الهوست
    — كلوحة مرح الأرشيف التي قد تُعرَّف بنفس هوست اللوحة الحيّة فيكسبه آخرها في الفهرس. وكلها **من نوع اشتراك
    بوابة الصف نفسه** (مرح مع مرح): بوابةٌ بهوستٍ آخر لا تُقبل إلا بنوعٍ معروفٍ مطابق."""
    out, seen = [], set()
    sub = gate_sub(acct, gate) or line_sub(row)

    def add(a, g, same=True):
        if not a or not g or g.get("mode") not in SPLIT_MODES:
            return
        gs = gate_sub(a, g)
        if sub and gs != sub and not (same and not gs):
            return
        k = (str(a.get("id")), str(g.get("id")))
        if k not in seen:
            seen.add(k)
            out.append((a, with_guide(a, g), same))
    add(acct, gate)
    nh = renew.norm_host(row.get("host"))
    ids = set()
    for p in (renew.normalize_config(cfg).get("panels") or []):
        if nh and nh in {renew.norm_host(h) for h in (p.get("hosts") or [])}:
            ids.add((str(p.get("account_id")), str(p.get("gate_id"))))
    for a in (accounts or []):
        for g in a.get("gates", []):
            if (str(a.get("id")), str(g.get("id"))) in ids or (nh and renew.norm_host(g.get("host")) == nh):
                add(a, g)
    for a in (accounts or []):                  # ثم بقية البوابات (أرشيف بهوستٍ مختلف)
        for g in a.get("gates", []):
            add(a, g, same=False)
    return out


def _dup_archived(accounts, cfg, acct, gate, row, live=False):
    """بوابات الأرشيف (بلا دخول للّوحة) المرشّحة لليوزر القديم — لعرض «اربط اللوحة» بدل الفشل الصامت.
    `live=True`: وبوابات الويب الحيّة أيضًا، لعرض الدخول وكتابة كود التحقّق متى تعذّر الدخول (كابتشا أو فشل)."""
    return [{"account_id": a.get("id"), "gate_id": g.get("id"), "name": g.get("name") or g.get("host"),
             "host": g.get("host", ""), "panel_base": g.get("panel_base", ""), "panel_user": g.get("panel_user", ""),
             "web": g.get("mode") == "web", "archive": bool(g.get("archive_only")),
             "has_creds": bool(g.get("panel_base") or g.get("host")) and bool(g.get("panel_user") and g.get("panel_pass"))}
            for a, g, same in _dup_candidates(accounts, cfg or {}, acct, gate, row)
            if g.get("archive_only") or (live and g.get("mode") == "web")]


ARCHIVE_ERR = "اليوزر القديم في بوابة أرشيف (لا دخول للّوحة): اربط اللوحة ثم أعد المحاولة"


def _dup_rename_old(acct, gate, row, accounts=None, cfg=None, only=None):
    """يغيّر اسم اليوزر القديم على لوحته (كلمة مروره ومدته كما هما). يرجّع (معلومات، "") أو (None، سبب).
    يبحث في كل لوحات هوست الصف (حيّة وأرشيف) ويغيّره حيث وُجد — وإن تعذّر التغيير في بوابةٍ (صفحة تعديلٍ لا تُقرأ
    بوكيهاتها مثلًا) جرّب البوابة التالية التي تراه (مرح الأخرى). `only` (حساب، بوابة) يقصره على بوابةٍ يختارها المشغّل."""
    tried, errs, fails = [], [], []
    for a, g, same in _dup_candidates(accounts, cfg or {}, acct, gate, row):
        if g.get("archive_only"):               # أرشيف: لا دخول للّوحة — يُعرض ربطها بدل البحث
            continue
        if only and (str(a.get("id")), str(g.get("id"))) != (str(only[0]), str(only[1])):
            continue
        label = g.get("name") or g.get("host") or str(g.get("id"))
        try:
            found = split_find_line(g, row["username"])
        except Exception as e:
            if same:
                errs.append("%s: %s" % (label, str(e)[:120]))
            continue
        tried.append(label)
        if not found:
            continue
        try:
            pkg_hint = found.get("package", "")
            if not pkg_hint:                    # عمود الباقة غائب في جدول اللوحة: من لقطة الأرشيف المحفوظة
                try:
                    hit = next((r for r in users_export.search(DATA_DIR, a["id"], g["id"], row["username"], 5)
                                if r["username"] == row["username"] and r.get("package")), None)
                    pkg_hint = (hit or {}).get("package", "")
                except Exception:
                    pass
            newname = rand_digits(gate_digits(g))
            split_change(g, {"username": row["username"], "line_id": found.get("line_id", ""),
                              "package": pkg_hint},
                         {"username": newname})
            line = format_line(g, newname, found.get("password") or row["password"])
            try:
                user_links.add(DATA_DIR, a["id"], g["id"], row["username"], newname, "تغيير اسم (مكرر)")
            except Exception:
                pass
            return {"from": row["username"], "to": newname, "line": line, "panel": label}, ""
        except Exception as e:                  # تعذّر هنا: تُجرَّب البوابة التالية التي تراه
            fails.append("%s: %s" % (label, str(e)[:200]))
            continue
    if fails:
        return None, " | ".join(fails)
    if only and not tried:
        return None, "البوابة المختارة غير متاحة (غير موجودة أو أرشيف بلا دخول)"
    if errs:                                    # تعذّر الاتصال ببعض اللوحات: لا نجزم بأنه محذوف
        return None, "تعذّر البحث في: " + " | ".join(errs)
    if not tried:                               # لم تُفحص لوحةٌ أصلًا (لا بوابة لهوست الطلب): لا يُقال «محذوف»
        return None, NO_GATE_SEARCHED
    LAST_SEARCHED[str(row.get("username") or "")] = tried
    return None, OLD_MISSING


def create_gates(accounts):
    """بوابات تصلح للإنشاء والتغيير (مرح وكاسبر وفالكون، غير الأرشيف) بنوع اشتراك كلٍّ — لقوائم الاختيار في الصفحة،
    وكل صفٍّ لا يُعرض له إلا بوابات نوعه."""
    return [{"account_id": a.get("id"), "gate_id": g.get("id"), "name": g.get("name") or g.get("host"),
             "account": a.get("name", ""), "host": g.get("host", ""), "mode": g.get("mode"),
             "sub": gate_sub(a, g), "sub_name": GUIDE_SUBS.get(gate_sub(a, g), "")}
            for a in (accounts or []) for g in (a.get("gates") or [])
            if g.get("mode") in SPLIT_MODES and not g.get("archive_only")]


def _picked_gate(accounts, req, sub=""):
    """(الحساب، البوابة) التي اختارها المشغّل للإنشاء (create_account_id/create_gate_id)، أو None، أو "bad" (غير صالحة)،
    أو "mismatch" (من نوع اشتراكٍ غير نوع الطلب `sub` — لا يُنشأ اشتراك سمارت على كاسبر)."""
    gid = str(req.get("create_gate_id") or "").strip()
    if not gid:
        return None
    a = next((x for x in (accounts or []) if str(x.get("id")) == str(req.get("create_account_id"))), None)
    g = find_gate(a, gid) if a else None
    if not (g and g.get("mode") in SPLIT_MODES and not g.get("archive_only")):
        return "bad"
    gs = gate_sub(a, g)
    return "mismatch" if sub and gs and gs != sub else (a, g)


PICK_ERR = {"bad": "بوابة الإنشاء المختارة غير صالحة",
            "mismatch": "بوابة الإنشاء المختارة من نوع اشتراكٍ آخر — لا يُخلط بين البوابات: اختر بوابةً من نوع هذا الطلب"}


def _dup_old_msg(row, info):
    return {"kind": "old", "name": row["first_customer"], "phone": _wa_phone(row["first_phone"]),
            "text": DUP_MSG_OLD.format(name=row["first_customer"] or "", line=wa_line(info["line"])), "sent": None}


def dup_rename(accounts, cfg, ws, req):
    """يغيّر اسم القديم لطلبٍ أُنشئ بديله ولم يُغيَّر قديمه (فشل أو لم يُطلب)، ويجهّز رسالة صاحبه الأول."""
    order, user = str(req.get("order") or "").strip(), str(req.get("username") or "").strip().lower()
    row = next((r for r in panels.duplicates(cfg, ws)["rows"]
                if r["order"] == order and r["username"].lower() == user), None)
    if not row or not row["done"]:
        return 404, {"error": "لا طلب منجَز بهذا الرقم"}
    if row["done"].get("renamed"):
        return 400, {"error": "غُيّر اسم القديم من قبل: %s" % row["done"]["renamed"].get("to", "")}
    sib = dup_sibling_renamed(panels.duplicates(cfg, ws)["rows"]).get(_dup_group_key(row))
    if sib:                                    # غُيّر اسم القديم لطلبٍ آخر على اليوزر نفسه: يكفي، ولا رسالة ثانية لصاحبه الأول
        panels.update_dupe(ws, order, {"renamed": sib, "rename_error": ""})
        return 200, {"ok": True, "renamed": sib, "via_order": sib.get("via", "")}
    acct = next((a for a in (accounts or []) if str(a.get("id")) == str(row["account_id"])), None)
    gate = find_gate(acct, row["gate_id"]) if acct else None
    if not gate:
        return 400, {"error": "اللوحة غير مربوطة ببوابة إنشاء"}
    gate = with_guide(acct, gate)
    only = (req.get("account_id"), req.get("gate_id")) if req.get("gate_id") else None
    if only:                                   # بوابة التغيير المختارة: من نوع الطلب وحده
        oa = next((x for x in (accounts or []) if str(x.get("id")) == str(only[0])), None)
        og = find_gate(oa, only[1]) if oa else None
        want, got = gate_sub(acct, gate) or line_sub(row), gate_sub(oa, og)
        if og and want and got and want != got:
            return 400, {"error": "البوابة المختارة من نوع اشتراكٍ آخر (%s) — اختر بوابة %s"
                                  % (GUIDE_SUBS.get(got, got), GUIDE_SUBS.get(want, want))}
    try:
        info, err = _dup_rename_old(acct, gate, row, accounts, cfg, only=only)
    except xm_web.CaptchaNeeded:               # اللوحة تطلب كودًا: يُعرض الدخول وكتابته بدل الفشل
        return 200, {"need_captcha": True, "error": "اللوحة تطلب كود التحقّق — اكتبه للدخول ثم يُكمل التغيير",
                     "need_connect": _dup_archived(accounts, cfg, acct, gate, row, live=True)}
    if not info and err == OLD_MISSING and _dup_archived(accounts, cfg, acct, gate, row):
        panels.update_dupe(ws, order, {"rename_error": ARCHIVE_ERR})
        return 409, {"error": ARCHIVE_ERR, "need_connect": _dup_archived(accounts, cfg, acct, gate, row)}
    if not info and err == OLD_MISSING:
        panels.update_dupe(ws, order, {"old_missing": True, "rename_error": "", "searched": LAST_SEARCHED.get(row["username"], []),
                                       "first_order": row.get("first_order", ""), "first_customer": row.get("first_customer", "")})
        return 200, {"ok": True, "old_missing": True, "searched": LAST_SEARCHED.get(row["username"], []),
                     "first_order": row.get("first_order", ""), "first_customer": row.get("first_customer", "")}
    if not info:
        panels.update_dupe(ws, order, {"rename_error": err})
        return 502, {"error": err, "connectables": _dup_archived(accounts, cfg, acct, gate, row, live=True)}
    panels.update_dupe(ws, order, {"renamed": info, "rename_error": ""}, add_msg=_dup_old_msg(row, info))
    return 200, {"ok": True, "renamed": info}


def line_edit(accounts, cfg, ws, req):
    """تعديل بيانات اشتراك (يوزر وكلمة مرور) **على لوحته نفسها** (مرح وكاسبر وفالكون) كما يُغيَّر اسم القديم في المكرر،
    ثم يُحفظ في النظام (order-link): فلا يختلف النظام عن اللوحة. `panel: false` يحفظ في النظام وحده (غُيّر على اللوحة يدويًا).
    ← (رمز HTTP، جسم): ok · panel_changed · panel · (need_captcha/connectables عند تعذّر الدخول)."""
    order, old = renew.norm_order(req.get("order")), str(req.get("username") or "").strip()
    new_user, new_pw = str(req.get("new_username") or old).strip(), str(req.get("password") or "").strip()
    host = str(req.get("host") or "").strip()
    pold = str(req.get("panel_username") or "").strip() or old        # اسمه الآن على اللوحة إن اختلف عمّا في النظام
    if not order or not old or not new_user:
        return 400, {"error": "رقم الطلب واليوزر مطلوبان"}
    if re.search(r"\s", new_user):
        return 400, {"error": "اسم المستخدم بلا مسافات"}
    out = {"panel_changed": False, "panel": ""}
    if req.get("panel", True) and (new_user != pold or new_pw):
        d = panels.order_search(cfg, ws, order, idx=renew_index(cfg, ws, accounts))
        row = next((r for r in d["rows"] if str(r.get("username", "")).strip().lower() == old.lower()), None)
        if not row:
            return 404, {"error": "لا خط بهذا الطلب واليوزر في اشتراكات المتجر"}
        acct = next((a for a in (accounts or []) if str(a.get("id")) == str(row.get("account_id"))), None)
        gate = find_gate(acct, row.get("gate_id")) if acct else None
        if gate:
            gate = with_guide(acct, gate)
        only = (req.get("account_id"), req.get("gate_id")) if req.get("gate_id") else None
        tried, errs = [], []
        try:
            for a, g, same in _dup_candidates(accounts, cfg or {}, acct, gate, row):
                if g.get("archive_only") or (only and (str(a.get("id")), str(g.get("id"))) != (str(only[0]), str(only[1]))):
                    continue
                label = g.get("name") or g.get("host") or str(g.get("id"))
                try:
                    found = split_find_line(g, pold)
                except xm_web.CaptchaNeeded:
                    raise
                except Exception as e:
                    errs.append("%s: %s" % (label, str(e)[:120]))
                    continue
                tried.append(label)
                if not found:
                    continue
                try:
                    split_change(g, {"username": pold, "line_id": found.get("line_id", ""), "package": found.get("package", "")},
                                 {"username": new_user, "new_password": new_pw})
                except (split_subs.Unsupported, split_subs.Transient) as e:
                    return 502, {"error": "%s: %s" % (label, e), "connectables": _dup_archived(accounts, cfg, acct, gate, row, live=True)}
                except Exception as e:                       # بعد الإرسال: قد يكون حُفظ — راجع اللوحة
                    return 502, {"error": "%s: %s" % (label, str(e)[:200])}
                try:
                    user_links.add(DATA_DIR, a["id"], g["id"], pold, new_user, "تعديل بيانات") if new_user != pold else None
                except Exception:
                    pass
                out.update(panel_changed=True, panel=label, host=g.get("host", ""))
                break
        except xm_web.CaptchaNeeded:
            return 200, {"need_captcha": True, "error": "اللوحة تطلب كود التحقّق — ادخلها من صفحة الإنشاء ثم أعد المحاولة، أو احفظ في النظام فقط",
                         "connectables": _dup_archived(accounts, cfg, acct, gate, row, live=True)}
        if not out["panel_changed"]:
            why = (" — " + " | ".join(errs)) if errs else (" (لم تُفحص لوحة)" if not tried else "")
            return 404, {"error": "اليوزر %s غير موجود على لوحته%s. إن كان اسمه على اللوحة غير ذلك فاكتبه في «اسمه الآن على اللوحة»، وإن غيّرته يدويًا فاحفظ في النظام فقط." % (pold, why)}
        host = host or out.get("host", "")
    try:
        ln = panels.link_order(ws, order, new_user, new_pw, host, replace=old,
                               base=renew.load_index(ws).get("orders", {}).get(order))
    except ValueError as e:
        return 400, dict(out, error=str(e))
    return 200, dict(out, ok=True, line=ln)


def dup_wa_ready(st):
    """أثمّة قناةٍ لإرسال رسائل المكرر؟ رقم المسابقة المربوط، وإلا قناة خدمة سلة."""
    try:
        if reader_status().get("status") == "connected":
            return True
    except Exception:
        pass
    return str(((st.get("service") or {}).get("wa") or {}).get("type") or "none").lower() not in ("none", "", "dry")


CONTEST_DOWN = "رقم المسابقة غير متصل"


def dup_wa_send(st, phone, text):
    """يرسل من رقم المسابقة المربوط (نفسه) إن كان متصلًا. وإن كانت جلسته مضبوطة لكنها غير متصلة الآن لا نلجأ
    لقناة خدمة سلة (قد تكون بشهادة خاطئة فيُضلّل خطؤها): نرجّع «رقم المسابقة غير متصل» ليُعاد لاحقًا.
    قناة الخدمة للحالة التي لا جلسة مسابقة فيها أصلًا. يرجّع (نتيجة، قناة)."""
    try:
        rs = reader_status()
        if rs.get("status") != "connected" and rs.get("configured"):
            rs = reader_status(fresh=True)          # قد يكون التخزين المؤقت قديمًا: تحقّق طازج قبل الجزم
        if rs.get("status") == "connected":
            return reader_send(phone, text), "contest"
        if rs.get("configured"):
            return {"ok": False, "error": "%s (الحالة: %s) — أعد ربطه من صفحة المسابقة"
                    % (CONTEST_DOWN, rs.get("status") or rs.get("error") or "؟")}, "contest"
    except Exception as e:
        return {"ok": False, "error": str(e)[:160]}, "contest"
    return wa_send.send(st["service"].get("wa", {}), phone, text), "wa"


def _make_line(acct, gate, row, months, tag, same_creds=False):
    """ينشئ خطًّا لصاحب طلبٍ بأشهرٍ من باقة ١٥ شهرًا: جزءٌ مبيعٌ يُسجَّل في «حسابات متبقية» (أو الباقة كاملةً إن
    كانت ١٥)، ويُربط بيوزره القديم (بديل) ويُضاف لملف البوابة. ← (200، الرد، الخط) أو (رمز، خطأ، None)."""
    months = split_subs.parse_months(months)
    if not isinstance(months, int) or months < 1 or months > 15:
        return 400, {"error": "المدة بالأشهر الكاملة من ١ إلى ١٥"}, None
    pkgs = get_packages(gate)
    pkg = next((p for p in pkgs if split_package_ok(p)), None)
    fallback12 = False
    if not pkg:                                      # لا ١٥ شهرًا على البوابة: باقة ١٢ شهرًا، يُعطى منها المختار والباقي «متبقي»
        pkg = next((p for p in pkgs if not virtual_base(p.get("id")) and split_base_months(p) == 12), None)
        fallback12 = bool(pkg)
    if not pkg:
        seen = "، ".join(str(p.get("name", ""))[:40] for p in pkgs[:8])
        return 400, {"error": "لا باقة ١٥ شهرًا ولا ١٢ شهرًا على هذه البوابة للتجزئة منها" + (" (الباقات: %s)" % seen if seen else " (لم تُقرأ باقات من البوابة)")}, None
    base = 12 if fallback12 else 15
    months = min(months, base)
    slice_m = months if months < base else 0
    if slice_m:
        why = split_create_error(acct, gate, pkg, slice_m, base_ok=fallback12)
        if why:
            return 400, {"error": why}, None
    # same_creds: الخط الجديد **بيوزر العميل وكلمة مروره القديمين** (اللذين في رسالته)، فلا يغيّر شيئًا في تطبيقه
    want_u = str(row.get("username") or "").strip() if same_creds else ""
    want_p = str(row.get("password") or "").strip() if same_creds else ""
    out, err = create_lines(gate, pkg, 1, want_u or None, want_p or None)
    if not out:
        return 502, {"error": err or "تعذّر الإنشاء"}, None
    r = out[0]
    try:
        users_export.merge(DATA_DIR, acct["id"], gate["id"], gate.get("name"), out, gate.get("host", ""))
    except Exception:
        pass
    r["package"] = "%s · %s%s" % (pkg.get("name", ""), tag,
                                  (" · جزء " + split_subs.months_ar(slice_m)) if slice_m else "")
    resp = {"ok": True, "line": r.get("line", ""), "username": r["username"], "password": r["password"],
            "months": months, "replaces": row["username"], "customer": row["customer"], "phone": row["phone"],
            "same_creds": bool(want_u and r["username"] == want_u and (not want_p or r["password"] == want_p))}
    if fallback12:
        resp["fallback_12"] = True                   # لا باقة ١٥ شهرًا على البوابة فحُوِّل إلى ١٢ شهرًا
    if r.get("rename_error"):
        resp["rename_error"] = r["rename_error"]
    if r.get("enable_error"):
        resp["enable_error"] = r["enable_error"]
    if r.get("password_changed"):
        resp["password_changed"] = r["password_changed"]
    try:
        user_links.add(DATA_DIR, acct["id"], gate["id"], row["username"], r["username"], r["package"])
    except Exception:
        pass
    if slice_m:
        try:
            resp["split"] = split_register_created(acct, gate, pkg, slice_m, out, customer=row["customer"])
        except Exception as e:
            resp["split_error"] = str(e)[:160]
    return 200, resp, r


def dup_create(accounts, cfg, ws, req):
    """ينشئ يوزرًا جديدًا لصاحب الطلب اللاحق في مبيعٍ مكرّر بما بقي من مدته: جزءٌ بالأشهر من
    باقة ١٥ شهرًا (أو الباقة كاملةً إن بقي ١٥)، ويربطه بالقديم (بديل) ويسجّله جزءًا ويعلّم الطلب
    منجَزًا. يرجّع (رمز HTTP، جسم)."""
    order, user = str(req.get("order") or "").strip(), str(req.get("username") or "").strip().lower()
    row = next((r for r in panels.duplicates(cfg, ws)["rows"]
                if r["order"] == order and r["username"].lower() == user), None)
    if not row:
        return 404, {"error": "لا مبيع مكرّر بهذا الطلب واليوزر"}
    if row["done"]:
        return 400, {"error": "أُنشئ له بديلٌ من قبل: %s" % row["done"].get("new", "")}
    if row["expired"]:
        return 400, {"error": "انتهت مدة هذا الطلب فلا يحتاج يوزرًا"}
    acct = next((a for a in (accounts or []) if str(a.get("id")) == str(row["account_id"])), None)
    gate = find_gate(acct, row["gate_id"]) if acct else None
    pick = _picked_gate(accounts, req, gate_sub(acct, gate) or line_sub(row))   # بوابةٌ يختارها المشغّل — من نوع الطلب
    if isinstance(pick, str):
        return 400, {"error": PICK_ERR[pick]}
    if pick:
        acct, gate = pick
    if not gate:
        return 400, {"error": "اللوحة غير مربوطة ببوابة إنشاء: اختر بوابة الإنشاء، أو اضبطها في «اللوحات وهوستاتها»"}
    gate = with_guide(acct, gate)
    code, resp, r = _make_line(acct, gate, row, req.get("months") or row["suggest"], "بديل المكرر %s" % row["order"])
    if code != 200:
        return code, resp
    msgs = [{"kind": "new", "name": row["customer"], "phone": _wa_phone(row["phone"]),
             "text": DUP_MSG_NEW.format(name=row["customer"] or "", line=wa_line(r.get("line", ""))), "sent": None}]
    extra = {"msgs": msgs, "src": "dup", "old": row["username"]}
    if req.get("rename_old"):                  # القديم: يتغيّر اسمه ويُرسل لصاحبه الأول (كلمة مروره ومدته كما هما)
        sib = dup_sibling_renamed(panels.duplicates(cfg, ws)["rows"]).get(_dup_group_key(row))
        info, err = (None, "") if sib else _dup_rename_old(acct, gate, row, accounts, cfg)
        if sib:                                # غُيّر اسم القديم لطلبٍ آخر على اليوزر نفسه: لا تغيير ثانٍ ولا رسالة ثانية
            resp["renamed"] = extra["renamed"] = sib
        elif info:
            resp["renamed"] = extra["renamed"] = info
            msgs.append(_dup_old_msg(row, info))
        elif err == OLD_MISSING and _dup_archived(accounts, cfg, acct, gate, row):
            resp["rename_error"] = extra["rename_error"] = ARCHIVE_ERR
            resp["need_connect"] = _dup_archived(accounts, cfg, acct, gate, row)
        elif err == OLD_MISSING:               # محذوف من اللوحة: لا شيء يُغيَّر ولا رسالة للأول — ويُذكر طلب الأول وما فُحص
            resp["old_missing"] = extra["old_missing"] = True
            resp["searched"] = extra["searched"] = LAST_SEARCHED.get(row["username"], [])
            resp["first_order"] = extra["first_order"] = row.get("first_order", "")
            resp["first_customer"] = extra["first_customer"] = row.get("first_customer", "")
        else:                                  # فشل تغيير القديم لا يُلغي البديل المُنشأ
            resp["rename_error"] = extra["rename_error"] = err
    resp["messages"] = msgs
    panels.mark_dupe_done(ws, row["order"], r["username"], resp["months"], row["customer"], extra=extra)
    return 200, resp


def export_users(accounts):
    """ملفات Excel البوابات المحفوظة في النظام (users_export) ← {"users": {يوزر: اسم البوابة}، "gates": {(حساب، بوابة)}}:
    يوزرٌ فيها موجودٌ على لوحته وإن لم تُسحب اللوحة في صفحة التجديد، وبوابةٌ لها ملفٌّ تُعدّ مسحوبة."""
    users, gates = {}, set()
    for a in (accounts or []):
        for g in (a.get("gates") or []):
            try:
                rows = users_export.load(users_export.paths(DATA_DIR, a["id"], g["id"])[0])
            except Exception:
                continue
            if not rows:
                continue
            gates.add((str(a["id"]), str(g["id"])))
            for r in rows:
                u = str(r.get("username") or "").strip().lower()
                if u:
                    users.setdefault(u, g.get("name") or "ملف البوابة")
    return {"users": users, "gates": gates}


def _renew_extra_sig(accounts):
    """توقيع مصادر الفهرس خارج مجلد الإعداد: ملف Excel كل بوابة وروابط استبدالها (تاريخ التعديل والحجم)."""
    out = []
    for a in (accounts or []):
        for g in (a.get("gates") or []):
            try:
                out.append(panels._file_sig(users_export.paths(DATA_DIR, a["id"], g["id"])[0]))
                out.append(panels._file_sig(user_links.path(DATA_DIR, a["id"], g["id"])))
            except Exception:
                continue
    return tuple(out)


def renew_index(cfg, ws, accounts, stale_ok=False):
    """فهرس البحث والمفقود الجاهز (panels.get_index): يُبنى عند تغيّر أي مصدر، ويُخدم من الذاكرة."""
    return panels.get_index(cfg, ws, sources=lambda: (replaced_old_users(accounts), export_users(accounts)),
                            extra_sig=_renew_extra_sig(accounts), stale_ok=stale_ok)


def renew_index_warm(cfg, ws, accounts):
    """يبني الفهرس في الخلفية إن تغيّرت مصادره ولم يكن يُبنى — فالبحث بعده من الذاكرة. ← حاله الآن."""
    sig = _renew_extra_sig(accounts)
    st_ = panels.index_ready(cfg, ws, sig)
    if not st_["ready"] and not st_["building"]:
        def run():
            try:
                renew_index(cfg, ws, accounts)
            except Exception as e:
                print("renew index:", e, file=sys.stderr)
        threading.Thread(target=run, daemon=True, name="renew-index").start()
        st_["building"] = True
    return st_


def replaced_old_users(accounts):
    """اليوزرات القديمة التي استُبدلت (user_links) في كل بوابات الحسابات — لا تُعدّ «مفقودة»."""
    out = set()
    for a in (accounts or []):
        for g in (a.get("gates") or []):
            try:
                out |= {str(r["old"]).strip().lower() for r in user_links.load(user_links.path(DATA_DIR, a["id"], g["id"]))}
            except Exception:
                continue
    return out


COMP_MSG = ("السلام عليكم ورحمة الله *{name}* 👋\n\n"
            "*✅ اشتراككم جاهز من جديد*\n"
            "بعد مراجعة طلبكم رقم {order} أنشأنا لكم اشتراكًا جديدًا بالمدة المتبقية من اشتراككم{comp}.\n\n"
            "{line}\n\n"
            "*📲 قناتنا على واتساب* (تصلكم فيها التحديثات أولًا بأول):\n{channel}\n\n"
            "نعتذر عن الإزعاج، ونحن في خدمتكم دائمًا 🌹")


_LINE_RE = re.compile(r"Host\s+(\S+)\s+User\s+(\S+)\s+Pass\s+(\S+)")


def guide_copy_text(acct, gate, user, pw, host=""):
    """نص الشرح الكامل كما ينسخه بحث صفحة الإنشاء: نصّ الحساب أو الافتراضي («📲 طريقة التثبيت والتفعيل»)
    برابط شرح البوابة واسم اشتراكها وبيانات اليوزر."""
    g = with_guide(acct, gate or {})
    url = g.get("guide_url") or "https://%s/" % SITE_HOST
    vals = {"host": host or (gate or {}).get("host", ""), "user": str(user or ""), "pass": str(pw or ""),
            "guide": url, "server": guide_sub(gate or {}, url)}
    text = (acct or {}).get("guide_text") or DEFAULT_GUIDE_TEXT
    return re.sub(r"\{(host|user|pass|guide|server)\}", lambda m: vals[m.group(1)], text)


def comp_copy(accounts, row):
    """نص الشرح لتعويضٍ أُنشئ (للنسخ): من البيانات المحفوظة معه، وإلا من سطره في رسالته. "" إن لم يُعرف."""
    rec = row["done"] = dict(row.get("done") or {})     # نسخة: السجل نفسه في الفهرس المشترك لا يُمسّ
    user, pw, host = rec.get("new", ""), rec.get("password", ""), rec.get("host", "")
    if not pw:
        for m in rec.get("msgs") or []:
            hit = _LINE_RE.search(m.get("text", "")) or re.search(
                r"Host:\s*(\S+)\s+User:\s*(\S+)\s+Pass:\s*(\S+)", m.get("text", ""))
            if hit:
                host, user, pw = hit.group(1), hit.group(2), hit.group(3)
                break
    if not (user and pw):
        return ""
    rec["password"] = rec.get("password") or pw   # للبطاقة: بيانات الجديد كاملةً ولو كان سجلُّه قديمًا
    rec["host"] = rec.get("host") or host
    # بوابة البديل نفسه (قد يكون على لوحةٍ غير لوحة الطلب: من كاسبر إلى مرح)، وإلا بوابة لوحة الطلب
    acct_id, gate_id = (row.get("done_account_id"), row.get("done_gate_id")) if row.get("done_panel_id") else (row.get("account_id"), row.get("gate_id"))
    acct = next((a for a in (accounts or []) if str(a.get("id")) == str(acct_id)), None)
    gate = find_gate(acct, gate_id) if acct else None
    return guide_copy_text(acct, gate or {"host": host}, user, pw, host)


def line_copy(accounts, row):
    """نص الشرح لبيانات الاشتراك الحالية في البطاقة (اليوزر وكلمة مروره وهوسته) برابط شرح بوابة لوحته،
    كنسخ بحث صفحة الإنشاء. "" إن نقصت كلمة المرور أو اليوزر."""
    user, pw, host = row.get("username", ""), row.get("password", ""), row.get("host", "")
    if not (user and pw):
        return ""
    host = current_host(accounts, row, fallback=False) or host          # الهوست القديم يُنسخ بجديد بوابته
    acct = next((a for a in (accounts or []) if str(a.get("id")) == str(row.get("account_id"))), None)
    gate = find_gate(acct, row.get("gate_id")) if acct else None
    return guide_copy_text(acct, gate or {"host": host}, user, pw, host)


def replaced_copy_line(accounts, row):
    """نص الشرح لبطاقة «له بديل»: بيانات البديل (يوزره وكلمة مروره وبوابته) لا بيانات الحساب القديم المفقود.
    "" إن لم تُعرف كلمة مرور البديل."""
    rp = row.get("replacement") or {}
    if not (rp.get("username") and rp.get("password")):
        return ""
    return line_copy(accounts, dict(row, username=rp["username"], password=rp["password"],
                                    host=rp.get("host") or row.get("host", ""),
                                    account_id=rp.get("account_id") or row.get("account_id"),
                                    gate_id=rp.get("gate_id") or row.get("gate_id")))


# رمز بوابة 0Player لكل اشتراك (الخانة Code في تطبيق 0Player بشاشات سامسونج و LG) — كما في الدليل وجدول الشكاوى
ZERO_CODES = {"smart": "92929480", "falcon": "75710072", "casper": "59820658"}


def zero_code(accounts, row):
    """رمز 0Player لاشتراك صفٍّ من البطاقة (من بوابته أو من منتجه/لوحته)، و"" إن لم يُعرف نوعه."""
    own = bool(row.get("done_panel_id"))               # البديل على لوحةٍ أخرى: رمز نوعها هي
    aid, gid = (row.get("done_account_id"), row.get("done_gate_id")) if own else (row.get("account_id"), row.get("gate_id"))
    acct = next((a for a in (accounts or []) if str(a.get("id")) == str(aid)), None)
    gate = find_gate(acct, gid) if acct else None
    sub = gate_sub(acct, gate) or line_sub(row, row.get("panel_name", ""))
    return ZERO_CODES.get(sub, "")


def current_host(accounts, row, fallback=True):
    """هوست اشتراك الصفّ **الحالي** (هوست بوابته) إن اختلف عن هوست الصفّ المحفوظ (قديمٌ غُيّر)، وإلا "".
    بلا بوابةٍ مربوطة بلوحة الصفّ يُؤخذ من أول بوابةٍ بنوع اشتراكه (`fallback`)."""
    acct = next((a for a in (accounts or []) if str(a.get("id")) == str(row.get("account_id"))), None)
    gate = find_gate(acct, row.get("gate_id")) if acct else None
    if not gate and fallback:
        sub = line_sub(row, row.get("panel_name", ""))
        gate = reply_gate_for(accounts, sub)[1] if sub else None
    h = str((gate or {}).get("host") or "").strip()
    return h if h and renew.norm_host(h) != renew.norm_host(row.get("host")) else ""


def upgrade_missing(accounts, ws, row):
    """صفٌّ «مفقود» له بديلٌ مسجَّل (user_links) ولم يدخل الفهرس بعد: يُعرض بديله بدل «مفقود»."""
    if row.get("state") != "missing" or row.get("done"):
        return
    if (row.get("dup") or {}).get("mine_first"):    # الأول في مكرر: بديل هذا اليوزر المسجَّل لعميلٍ لاحق لا له — يبقى «مفقود» ليُعطى حسابًا جديدًا
        return
    try:
        rp = reply_replacement(accounts, ws, row.get("username"))
    except Exception:
        rp = None
    if rp:
        row["state"], row["replacement"] = "replaced", rp


def dup_first_needs_account(row):
    """الأول في مكرر (يحتفظ باليوزر) وحسابه ليس على اللوحة، و«له بديل» لأن لاحقًا على اليوزر نفسه أُنشئ له بديل —
    وذاك البديل للاحق لا له: لم يُسلَّم الأول شيئًا، فيحتاج حسابًا جديدًا. بديلٌ بطلبه هو (done) أو بطلبٍ أحدث
    بجواله (replaced_by) أو يوزرٌ موجود (covered) يبقى كما هو."""
    if row.get("state") != "replaced" or row.get("done") or row.get("replaced_by") or row.get("found_panel"):
        return False
    if not (row.get("dup") or {}).get("mine_first"):
        return False
    return any(c.get("role") == "later" and (c.get("replacement") or c.get("old_missing")) for c in row.get("dup_chain") or [])


def comp_text(name, order, line, comp, channel=""):
    """رسالة التعويض: رأسٌ بالطلب والتعويض، ثم نص الشرح الكامل (line)، وفقرة القناة تسقط إن لم تُربط قناة."""
    c = "" if not comp else " مع تعويض شهر" if comp == 1 else " مع تعويض %s" % split_subs.months_ar(comp)
    t = COMP_MSG.format(name=name or "عميلنا العزيز", order=order, line=line, comp=c, channel=channel or "")
    return "\n\n".join(b for b in re.split(r"\n\s*\n", t) if channel or "قناتنا" not in b)


# ---- الردّ على الشكاوى: الطلب برقمه ← اشتراكه ← بياناته ← الردّ ----
def reply_gate_for(accounts, sub, host=""):
    """بوابة اشتراكٍ من بوابات الحسابات لنصّ الشرح: بهوست الاعتماد أولًا (هي بوابة العميل بعينها)، وإلا أول
    بوابةٍ اشتراكُها `sub` في الدليل. ← (الحساب، البوابة) أو (None, None)."""
    nh = renew.norm_host(host) if host else ""
    by_sub = None
    for a in (accounts or []):
        for g in (a.get("gates") or []):
            if nh and renew.norm_host(g.get("host")) == nh:
                return a, g
            if not by_sub and sub and guide_sub_key(g, gate_guide(g, a.get("guide_url", ""))) == sub:
                by_sub = (a, g)
    return by_sub or (None, None)


def _reply_salla_order(st, rcfg, order):
    """الطلب من سلة برقمه إن لم يكن مسحوبًا: معلوماته (العميل والجوال والمنتج ومدته) ومعرّفه الداخلي (sid)
    لسجلّه. {} بلا رمز سلة أو إن لم يوجد. لا يرمي: الشكوى تُجاب بما وُجد."""
    token = renew_salla_token(st, rcfg)
    if not token or not order:
        return {}
    try:
        raw = salla_api.order_by_reference(token, order)
    except Exception:
        return {}
    if not raw:
        return {}
    units, _why = renew_import.salla_order_units(raw, keep_unconfirmed=True, include_falcon=True)
    po = salla_api.parse_order({"data": raw})
    u = units[0] if units else {}
    item = (po.get("items") or [{}])[0]
    return {"order": order, "sid": str(raw.get("id") or ""), "customer": u.get("customer") or po.get("customer_name", ""),
            "phone": po.get("phone") or u.get("phone", ""), "date": u.get("date", ""), "months": int(u.get("months") or 0),
            "devices": int(u.get("devices") or 1), "product": u.get("product") or item.get("name", ""),
            "sku": u.get("sku") or item.get("sku", ""), "falcon": bool(u.get("falcon")), "status": po.get("status", ""),
            "qty": max(1, len(units)), "admin_url": u.get("admin_url", ""), "salla": True}


_PULL_WHY = {
    "unconfirmed": "حالة الطلب في سلة ليست من الحالات المؤكدة (%s)، والسحب يتخطّى غير المؤكد",
    "falcon": "الطلب من منتجات فالكون، وهي خارج التجديد وخطوط المتجر",
    "no_items": "لا منتجات في الطلب",
    "no_date": "لا تاريخ للطلب",
    "no_months": "لا مدّة تُستخرج من اسم المنتج ولا من رمزه (SKU)، أو هو تجربة يوم",
    "not_subscription": "المنتج لا يبدو اشتراكًا (اسمه لا يطابق أسماء الاشتراكات ولا كود فيه يوزر وباسورد)",
    "too_old": "الطلب أقدم من حدّ السحب (%s)",
}


def order_pull_diagnosis(st, rcfg, order, max_months=15):
    """طلبٌ لم يُعثر عليه في المسحوب: يُسأل عنه سلة برقمه، ويُقال هل هو فيها وما سبب استبعاده من السحب.
    {} بلا رمز سلة أو إن لم يوجد؛ لا يرمي: البحث يُجاب بما وُجد."""
    token = renew_salla_token(st, rcfg)
    order = renew.norm_order(order)
    if not token or not order:
        return {}
    try:
        raw = salla_api.order_by_reference(token, order)
    except Exception:
        return {}
    if not raw:
        return {}
    po = salla_api.parse_order({"data": raw})
    status = po.get("status", "")
    date = renew.parse_date(((raw.get("date") or {}).get("date")) or raw.get("date"))
    cutoff = renew_import.panel_cutoff(max_months)
    probe = dict(raw, items=[it for it in raw.get("items") or [] if isinstance(it, dict) and renew_import.is_subscription_item(it)])
    if not probe["items"]:
        why = "not_subscription"
    elif cutoff and date and date.isoformat() < cutoff:
        why = "too_old"
    else:
        _units, why = renew_import.salla_order_units(probe, include_falcon=False)
    msg = _PULL_WHY.get(why, "")
    if why in ("unconfirmed", "too_old"):
        msg = msg % (status if why == "unconfirmed" else cutoff)
    return {"order": order, "sid": str(raw.get("id") or ""), "status": status, "date": date.isoformat() if date else "",
            "phone": po.get("phone", ""), "customer": po.get("customer_name", ""),
            "product": ((po.get("items") or [{}])[0]).get("name", ""),
            "why": why, "why_text": msg or ("الطلب صالح للسحب — أعد سحب طلبات سلة" if not why else "")}


def reply_lookup(st, rcfg, rws, racs, q):
    """الردّ على شكوى طلبٍ برقمه. ثلاثة مصادر بالترتيب، وكلٌّ أرخص مما بعده: اشتراكات سلة المسحوبة (يوزره
    وباسورده معه)، ثم فهرس الطلبات وسجلّ الطلب في سلة (renew_credentials_for)، ثم الطلب نفسه من سلة إن لم
    يُسحب. ← {state: ready | no_user | not_found, …}: ready والردّ جاهز؛ no_user الطلب معروف بلا يوزر فيُنشأ
    له ويُلصق سطره؛ not_found لا طلب بهذا الرقم في أي مصدر."""
    order = complaints.norm_order(q)
    out = {"q": str(q or "").strip(), "order": order, "state": "not_found", "creds": [], "src": ""}
    if not order:
        return out
    d = panels.order_search(rcfg, rws, order, idx=renew_index(rcfg, rws, racs))
    rows = [r for r in d["rows"] if r.get("match") == "order"]
    ix = d.get("index") or {}
    info = {}
    panel = None
    if rows:
        r0 = rows[0]
        info = {k: r0.get(k, "") for k in ("customer", "phone", "date", "months", "product", "host", "expiry", "remaining")}
        info["qty"] = len(rows)
        # حال يوزره على اللوحات (من فهرس البحث): موجود · مفقود · لوحته لم تُسحب · هوست غير مربوط · مستبدل · زائد
        best = next((r for r in rows if r.get("state") == "found"), rows[0])
        panel = {"state": best.get("state", ""), "panel_name": best.get("panel_name", ""), "found_panel": best.get("found_panel", ""),
                 "found_src": best.get("found_src", ""), "account_id": str(best.get("account_id") or ""), "gate_id": str(best.get("gate_id") or ""),
                 "days_left": best.get("days_left"), "done": bool(best.get("done")), "expired": bool(best.get("expired"))}
        # يوزرات الطلب: الموجود على اللوحات أولًا؛ ويوزرٌ **غير موجود** على أي لوحة لا يُرسل للعميل (قديمٌ أو مكرّر
        # في سجلّ الطلب) إلا أن يكون الوحيد — فلا يُقال له «اليوزر الثاني» وهو لا يعمل
        found_rows = [r for r in rows if r.get("username") and r.get("state") == "found"]
        pool = found_rows or [r for r in rows if r.get("username")][:1]
        out["creds"] = [{"username": r["username"], "password": r.get("password", ""), "host": r.get("host", "")} for r in pool]
        out["skipped"] = [r["username"] for r in rows if r.get("username") and r not in pool]
        out["src"] = "store"
    elif ix:
        info = {k: ix.get(k, "") for k in ("phone", "date", "months", "host", "expiry")}
        if ix.get("username"):
            out["creds"] = [{"username": ix["username"], "password": ix.get("password", ""), "host": ix.get("host", "")}]
            out["src"] = "index"
    if not out["creds"]:
        sid = ix.get("sid") if ix else ""
        if not info:
            sal = _reply_salla_order(st, rcfg, order)
            if sal:
                info, sid = sal, sal.get("sid") or sid
        if sid:
            try:
                got, why = renew_credentials_for(st, sid)
            except Exception:
                got, why = {}, ""
            if got.get("username"):
                out["creds"] = [{"username": got["username"], "password": got.get("password", ""), "host": got.get("host", "")}]
                out["src"] = why or "salla"
    if not info and not out["creds"]:
        return out
    out.update({k: info.get(k, "") for k in ("customer", "phone", "date", "months", "product", "sku", "expiry", "remaining", "qty", "sid")})
    out["wa"] = _wa_phone(info.get("phone", ""))
    c0 = out["creds"][0] if out["creds"] else {}
    host = c0.get("host") or info.get("host", "")
    acct, gate = reply_gate_for(racs, "", host) if host else (None, None)
    gsub = guide_sub_key(gate, gate_guide(gate, (acct or {}).get("guide_url", ""))) if gate else ""
    sub = complaints.sub_of(info.get("product", ""), info.get("sku", ""), host, bool(info.get("falcon")), gsub)
    if not gate:
        acct, gate = reply_gate_for(racs, sub, "")
    out["sub"], out["sub_name"] = sub, complaints.SUB_NAMES.get(sub, "")
    out["guide"] = (gate_guide(gate, (acct or {}).get("guide_url", "")) if gate else "") or complaints.guide_link(sub)
    out["gate"] = {"account_id": str((acct or {}).get("id", "")), "gate_id": str((gate or {}).get("id", "")),
                   "name": (gate or {}).get("name", ""), "host": (gate or {}).get("host", "")} if gate else None
    out["gates"] = [{"account_id": str(a.get("id")), "gate_id": str(g.get("id")), "name": g.get("name", ""), "host": g.get("host", ""),
                     "sub": guide_sub_key(g, gate_guide(g, a.get("guide_url", "")))}
                    for a in (racs or []) for g in (a.get("gates") or []) if g.get("host")]
    out["panel"] = panel or {"state": "unknown"}
    # أله بديلٌ أُنشئ من قبل (في صفحة الإنشاء أو المفقود أو هنا)؟ يُعرض ويُستعمل في الردّ ولا يُنشأ له ثانيةً
    rep = reply_replacement(racs, rws, c0.get("username", ""), c0.get("password", "")) if c0.get("username") else None
    if rep and rep["username"].lower() != c0.get("username", "").lower():
        out["replacement"] = rep
        if not rep.get("password"):
            rep["warn"] = "باسورد البديل غير معروف (اسحب يوزرات لوحة %s) — الردّ أدناه بيوزره القديم" % (rep.get("gate_name") or "البديل")
        if rep.get("password"):
            host = rep.get("host") or host
            c0 = {"username": rep["username"], "password": rep["password"], "host": host}
            out["creds"] = [c0] + [c for c in out["creds"] if c.get("username", "").lower() != rep["username"].lower()][:0]
            out["src"] = "replacement"
    # حسابٌ مكرر؟ (يوزره بيع قبله لعميلٍ آخر — صاحب الطلب الأقدم يحتفظ به): يُنشأ لصاحب الشكوى يوزرٌ جديد ويُرسل له،
    # وإن أُنشئ له من قبل (سجلّ الإنجاز/user_links) ظهر بديله ولم يُنشأ ثانيةً
    out["dup"] = None
    try:
        dr = next((r for r in panels.duplicates(rcfg, rws)["rows"] if r["order"] == order), None)
    except Exception:
        dr = None
    if dr:
        out["dup"] = {"first_order": dr["first_order"], "first_date": dr["first_date"], "first_customer": dr["first_customer"], "first_phone": dr["first_phone"],
                      "done": bool(dr["done"]), "done_new": (dr["done"] or {}).get("new", ""), "expired": dr["expired"],
                      "suggest": dr["suggest"], "days_left": dr["days_left"], "username": dr["username"]}
        if dr["done"] and not out.get("replacement"):
            out["replacement"] = {"username": dr["done"].get("new", ""), "password": dr["done"].get("password", ""), "kind": "new",
                                  "gate_name": dr.get("panel_name", ""), "host": dr["done"].get("host") or dr.get("host", ""),
                                  "at": dr["done"].get("at", ""), "months": dr["done"].get("months"), "order": order}
    # بوابة الإنشاء إن احتاج يوزرًا: بوابة لوحته إن رُبطت بحساب، وإلا بوابة اشتراكه؛ وأشهر الجديد = المتبقي (أقرب شهر)
    ca, cg = _reply_create_gate(racs, panel, acct, gate)
    exp = renew.parse_date(info.get("expiry")) if info.get("expiry") else None
    left = (exp - renew._today()).days if exp else (panel or {}).get("days_left")
    if out.get("replacement"):
        cg = None                                     # له بديل: لا إنشاء ثانٍ
    left_m = panels.suggest_slice(left) if left is not None else 0
    out["create"] = {"can": bool(cg), "gate_name": (cg or {}).get("name", ""), "account_id": str((ca or {}).get("id", "")),
                     "gate_id": str((cg or {}).get("id", "")), "months": left_m, "left_months": left_m,
                     "comp": panels.COMP_DEFAULT, "suggest": panels.comp_months(left, panels.COMP_DEFAULT) if left is not None else 0,
                     "days_left": left, "old": c0.get("username", ""),
                     "why": "dup" if (dr and not dr["done"] and not out.get("replacement")) else ""}
    if out["creds"]:
        # الهوست الذي أُرسل للعميل (من طلبه) ≠ هوست بوابته الآن → البيانات بالجديد، وتنبيهٌ صريح بالتغيير في الردّ
        cur_host = str((gate or {}).get("host") or "").strip()
        sent_host = str(host or "").strip()
        host_change = None
        if cur_host and sent_host and renew.norm_host(cur_host) != renew.norm_host(sent_host):
            host_change = (sent_host, cur_host)
            host = cur_host
            out["creds"] = [dict(c, host=cur_host) for c in out["creds"]]
        out["host_change"] = {"old": host_change[0], "new": host_change[1]} if host_change else None
        g = dict(gate or {}, guide_url=out["guide"], host=cur_host or host)
        line = guide_copy_text(acct, g, c0["username"], c0.get("password", ""), host or g.get("host", ""))
        # أُنشئ له من جديد بعد فقد اشتراكه (من هنا أو من «المفقود»): الردّ «تمت معالجة الأمر، جرّب مرة أخرى»
        done_rec = panels.load_dupes_done(rws).get(order) if (panel or {}).get("done") else None
        fixed = bool(done_rec) or bool(out.get("replacement"))
        same = bool(done_rec and str(done_rec.get("old") or "").lower() == str(done_rec.get("new") or "").lower())
        out["fixed"], out["same_creds"] = fixed, same
        out["channel"] = channel_link()                 # رابط القناة في كل ردّ — "" إن لم تُربط قناة (يُنبَّه المشغّل)
        out["text"] = complaints.reply_text(info.get("customer", ""), order, line, sub, out["creds"][1:], fixed=fixed, same=same,
                                            host_change=host_change, channel=out["channel"])
        out["state"] = "ready"
    else:
        out["state"] = "no_user"
        out["text"] = ""
        out["hint"] = ("لم يُعثر على يوزر لهذا الطلب في اشتراكات سلة ولا في سجلّ الطلب. أنشئ له يوزرًا"
                       + (" على بوابة %s" % gate["name"] if gate and gate.get("name") else (" على بوابة " + out["sub_name"] if out["sub_name"] else ""))
                       + " من صفحة الإنشاء، ثم الصق سطره هنا فيُربط بالطلب ويُجهَّز الردّ.")
    return out


def reply_replacement(accounts, ws, username, old_password=""):
    """أله **بديلٌ** أُنشئ من قبل؟ (user_links: القديم → الجديد، من بديل البحث في صفحة الإنشاء أو تعويض المفقود أو
    هنا) — فلا يُنشأ له مرتين. ← {"username", "password", "gate_name", "account_id", "gate_id", "at"} أو None.
    كلمة مرور البديل من يوزرات اللوحة المسحوبة إن وُجدت، وإلا فارغة."""
    u = str(username or "").strip().lower()
    if not u:
        return None
    for a in (accounts or []):
        for g in (a.get("gates") or []):
            try:
                recs = user_links.load(user_links.path(DATA_DIR, a["id"], g["id"]))
            except Exception:
                continue
            hit = next((r for r in reversed(recs) if str(r.get("old", "")).strip().lower() == u and r.get("new")), None)
            if hit:
                new = str(hit["new"])
                pw, done = "", {}
                try:
                    for pd in panels.load_panel_lines(ws)["panels"].values():
                        rec = (pd.get("by_user") or {}).get(new.lower()) or (pd.get("by_user") or {}).get(new)
                        if rec and rec.get("password"):
                            pw = str(rec["password"])
                            break
                except Exception:
                    pw = ""
                # سجلّ الإنجاز (المفقود/الشكاوى) يحفظ باسورد البديل وأشهره وقت إنشائه — يُغني عن سحب اللوحة
                try:
                    done = next((dict(r, order=o) for o, r in panels.load_dupes_done(ws).items()
                                 if str(r.get("new", "")).lower() == new.lower()), {})
                except Exception:
                    done = {}
                if not pw and done.get("password"):
                    pw = str(done["password"])
                # «تغيير اسم (مكرر)»: نحن غيّرنا يوزره (أول مشترٍ في مبيعٍ مكرر) وكلمة مروره كما هي
                renamed = "تغيير اسم" in str(hit.get("package", ""))
                if not pw and renamed and old_password:
                    pw = str(old_password)
                return {"username": new, "password": pw, "kind": "renamed" if renamed else "new", "gate_name": g.get("name", ""), "account_id": str(a.get("id")),
                        "gate_id": str(g.get("id")), "host": done.get("host") or g.get("host", ""), "at": hit.get("at", "") or done.get("at", ""),
                        "package": hit.get("package", ""), "months": done.get("months"), "order": done.get("order", ""),
                        "same_creds": bool(done.get("old")) and str(done.get("old", "")).lower() == new.lower()}
    return None


def reply_live_exists(gate, username):
    """فحصٌ مباشر على اللوحة (طلبٌ واحد) قبل الإنشاء: أاليوزر موجودٌ الآن؟ None إن لم تُتح اللوحة للفحص."""
    u = str(username or "").strip()
    if not u or gate.get("mode") != "web":
        return None
    try:
        sess = web_session(gate)
        if hasattr(sess, "_find_user"):
            sess.ensure_login()
            return bool(sess._find_user(u))
    except Exception:
        return None
    return None


def _reply_create_gate(accounts, panel, acct, gate):
    """بوابة الإنشاء لصاحب شكوى بلا يوزرٍ على اللوحة: بوابة لوحته (إن رُبطت اللوحة بحساب وبوابة في «اللوحات
    وهوستاتها»)، وإلا بوابة اشتراكه التي اختارها الردّ — بشرط أن تكون بوابةَ إنشاءٍ لحسابٍ من الحسابات (لا فالكون)."""
    cands = []
    if panel and panel.get("account_id") and panel.get("gate_id"):
        a = next((x for x in (accounts or []) if str(x.get("id")) == panel["account_id"]), None)
        g = find_gate(a, panel["gate_id"]) if a else None
        if g:
            cands.append((a, g))
    if acct and gate and gate.get("id"):
        cands.append((acct, gate))
    for a, g in cands:
        if g.get("mode") != "falcon" and not g.get("archive_only"):
            return a, g
    return None, None


def reply_create(st, rcfg, rws, racs, req):
    """شكوى عميلٍ لا يوزر له على اللوحة: يُنشأ له خطٌّ من باقة ١٥ شهرًا بجزءٍ = المتبقي من اشتراكه (+ تعويضٌ اختياري)
    — جزءًا في «حسابات متبقية» (‏`_make_line`، كتعويض المفقود) — ويُربط بطلبه في اشتراكات سلة بدل يوزره المفقود،
    ويُعلَّم الطلب منجَزًا، ويعود الردّ جاهزًا ببياناته. يُرفض إن كان يوزره **موجودًا** على اللوحة. ← (رمز HTTP، جسم)."""
    order = complaints.norm_order(req.get("order"))
    d = reply_lookup(st, rcfg, rws, racs, order)
    if d["state"] == "not_found":
        return 404, {"error": "لا طلب بهذا الرقم في اشتراكات سلة ولا في سلة"}
    pst = (d.get("panel") or {}).get("state", "unknown")
    dup = d.get("dup") if (d.get("create") or {}).get("why") == "dup" else None
    if dup:
        pst = "dup"                                   # يوزره موجود لكنه لعميلٍ أقدم: يُنشأ له جديد
    if (d.get("panel") or {}).get("done"):
        rec = panels.load_dupes_done(rws).get(order) or {}
        return 400, {"error": "أُنشئ له اشتراكٌ من قبل: %s%s" % (rec.get("new") or (d.get("creds") or [{}])[0].get("username", ""), (" (" + rec["at"][:16] + ")") if rec.get("at") else "")}
    if pst == "found" and not req.get("force"):
        return 400, {"error": "اشتراكه موجود على اللوحة (%s) — لا حاجة لإنشاء يوزر" % ((d["panel"].get("found_panel") or d["panel"].get("panel_name") or ""))}
    if d.get("replacement"):
        rep = d["replacement"]
        return 400, {"error": "له بديلٌ أُنشئ من قبل: %s على %s%s — لا يُنشأ له مرتين؛ الردّ أعلاه ببيانات البديل"
                     % (rep["username"], rep.get("gate_name", ""), (" (" + rep["at"] + ")") if rep.get("at") else "")}
    if pst in ("covered", "replaced"):
        return 400, {"error": "للطلب يوزرٌ آخر موجود أو مستبدل — راجعه في «البحث والمفقود» قبل الإنشاء"}
    cr = d.get("create") or {}
    acct = next((a for a in (racs or []) if str(a.get("id")) == cr.get("account_id")), None)
    gate = find_gate(acct, cr.get("gate_id")) if acct else None
    if not gate:
        return 400, {"error": "لا بوابة إنشاءٍ لاشتراكه: اربط لوحته بحساب وبوابة في «اللوحات وهوستاتها»، أو اكتب رابط شرح البوابة (#activate/…)"}
    gate = with_guide(acct, gate)
    comp = max(0, min(14, int(split_subs.parse_months(req.get("comp")) or 0)))
    months = int(split_subs.parse_months(req.get("months")) or 0) or panels.comp_months(cr.get("days_left"), comp)
    if not months:
        return 400, {"error": "لا تُعرف مدته المتبقية (لا تاريخ شراء ولا مدة): اكتب أشهر الجديد"}
    old_user = cr.get("old", "")
    old_pw = (d.get("creds") or [{}])[0].get("password", "") if old_user else ""
    # فحصٌ مباشر على اللوحة قبل الخصم: اليوزر القديم موجودٌ فعلًا؟ (الفهرس قد يكون قديمًا) — فلا إنشاء مرتين
    live = reply_live_exists(gate, old_user) if old_user and not req.get("force") and not dup else None
    if live:
        return 400, {"error": "اليوزر %s موجودٌ على اللوحة الآن (فحصٌ مباشر) — اسحب يوزرات اللوحة ليتحدّث الفهرس، ولا حاجة للإنشاء" % old_user}
    row = {"username": old_user, "password": old_pw, "customer": d.get("customer", ""), "phone": d.get("phone", ""), "order": order}
    same = bool(req.get("same_creds")) and bool(old_user)
    if dup and same:
        return 400, {"error": "حسابه مكرر (اليوزر %s لصاحب الطلب الأقدم %s): لا يُنشأ بنفس اليوزر — ألغِ «بنفس اليوزر»" % (old_user, dup["first_order"])}
    code, resp, r = _make_line(acct, gate, row, months, ("بديل المكرر %s" if dup else "شكوى الطلب %s") % order, same_creds=same)
    if code != 200:
        return code, resp
    hit = _LINE_RE.search(r.get("line", ""))
    host = hit.group(1) if hit else gate.get("host", "")
    base = renew.load_index(rws).get("orders", {}).get(order)
    base = dict(base, order=order) if base else None
    if not base:
        base = {"order": order, "date": d.get("date", ""), "phone": d.get("phone", ""), "customer": d.get("customer", ""),
                "sid": d.get("sid", ""), "product": d.get("product", ""), "sku": d.get("sku", ""), "months": int(d.get("months") or 0)}
    try:
        panels.link_order(rws, order, r["username"], r["password"], host, replace=old_user, base=base)
    except ValueError as e:
        resp["link_error"] = str(e)
    extra = {"msgs": [], "src": "dup" if dup else "lost", "old": old_user, "comp": comp, "password": r["password"], "host": host, "via": "reply"}
    old_msg = None
    if dup and req.get("rename_old", True) and old_user:
        # المكرر: اليوزر المشترك يتغيّر اسمه (كلمة مروره ومدته كما هما) ويُبلَّغ **العميل الأول** أن يوزره تغيّر، فلا يبقى بيد الثاني
        drow = {"username": old_user, "password": old_pw, "first_customer": dup.get("first_customer", ""), "first_phone": dup.get("first_phone", "")}
        try:
            info, err = _dup_rename_old(acct, gate, drow, racs, rcfg)
        except Exception as e:
            info, err = None, str(e)[:160]
        if info:
            extra["renamed"] = info
            old_msg = _dup_old_msg(drow, info)
            extra["msgs"] = [old_msg]
            resp["renamed"] = info
        else:
            first = " — طلب العميل الأول %s%s" % (dup.get("first_order", ""), (" (" + dup["first_customer"] + ")") if dup.get("first_customer") else "")
            resp["rename_error"] = extra["rename_error"] = (ARCHIVE_ERR if err == OLD_MISSING and _dup_archived(racs, rcfg, acct, gate, drow)
                                                            else (missing_note(old_user) + first) if err == OLD_MISSING
                                                            else (err or "تعويض: تعذّر تغيير اسم اليوزر القديم"))
    panels.mark_dupe_done(rws, order, r["username"], resp["months"], d.get("customer", ""), extra=extra)
    out = reply_lookup(st, rcfg, rws, racs, order)
    if old_msg:                                       # رسالة العميل الأول: تُعرض وتُرسل من صفحة الشكوى (dup-send بالفهرس 0) أو من «المكرر»
        out["old_msg"] = dict(old_msg, idx=0, order=order, wa=old_msg.get("phone", ""), renamed=resp["renamed"])
    out["created"] = {"username": r["username"], "password": r["password"], "host": host, "months": resp["months"],
                      "split": bool(resp.get("split")), "split_error": resp.get("split_error", ""), "old": old_user,
                      "link_error": resp.get("link_error", ""), "same_creds": bool(resp.get("same_creds")),
                      "rename_error": resp.get("rename_error", ""), "password_changed": resp.get("password_changed", ""),
                      "enable_error": resp.get("enable_error", ""), "renamed": resp.get("renamed")}
    return 200, out


def reply_link(st, rcfg, rws, racs, req):
    """يوزرٌ أُنشئ لصاحب شكوى: من سطره الملصوق (Host … User … Pass …) أو حقوله، يُربط بالطلب في اشتراكات
    سلة (من فهرس الطلبات أو من الطلب في سلة إن لم يُسحب) ثم يُعاد بحث الردّ وهو جاهز. ← (رمز HTTP، جسم)."""
    order = complaints.norm_order(req.get("order"))
    raw = str(req.get("line") or "")
    cred = renew_import.parse_credentials(raw)
    if not cred.get("username"):                      # سطر صفحة الإنشاء بلا نقطتين: Host … User … Pass …
        hit = _LINE_RE.search(raw)
        cred = {"host": hit.group(1), "username": hit.group(2), "password": hit.group(3)} if hit else {}
    user = str(req.get("username") or cred.get("username") or "").strip()
    pw = str(req.get("password") or cred.get("password") or "").strip()
    host = str(req.get("host") or cred.get("host") or "").strip()
    if not order or not user:
        return 400, {"error": "رقم الطلب واليوزر مطلوبان: الصق سطر اليوزر كما نُسخ من صفحة الإنشاء"}
    base = renew.load_index(rws).get("orders", {}).get(order)
    base = dict(base, order=order) if base else None
    if not base:
        sal = _reply_salla_order(st, rcfg, order)
        if sal and sal.get("date"):
            base = {k: sal.get(k, "") for k in ("order", "date", "phone", "customer", "sid", "admin_url", "status",
                                                 "product", "sku", "months", "devices")} | {"falcon": sal.get("falcon", False)}
    try:
        panels.link_order(rws, order, user, pw, host, base=base)
    except ValueError as e:
        return 400, {"error": str(e)}
    return 200, reply_lookup(st, rcfg, rws, racs, order)


_cq_feed = {}        # مساحة → ما جمعته الإضافة من سجل الشكاوى في الجولة الجارية


def complaints_path(ws):
    return os.path.join(ws, "renew_complaints.json")


def complaints_feed(ws, req):
    """سحب سجل الشكاوى من جهاز المشغّل عبر الإضافة — كالطلبات سواءً بسواء، لأن Cloudflare يحجب الخادم عن
    اللوحة: `page` صفحةٌ خامًا (JSON أو HTML) تُحلَّل بمحلّلات salla_web وتُجمع، و`finish` يحفظها على القرص
    (`renew_complaints.json`) فتقرأها «مراجعة الشكاوى» بلا لوحة. ← {ok, found, total}."""
    op = str(req.get("op") or "page")
    cur = _cq_feed.setdefault(ws, {"rows": [], "seen": set(), "path": "", "sample": None})
    if op == "start" or req.get("reset"):
        cur.update(rows=[], seen=set(), path="", sample=None)
        if op == "start":
            return {"ok": True, "total": 0}
    if op == "page":
        body = str(req.get("body") or req.get("html") or "")
        rows = []
        try:
            raw = salla_web._find_complaints(json.loads(body))
            rows = [salla_web.normalize_complaint(x) for x in raw]
            if raw and cur["sample"] is None:              # صفٌّ خام للتشخيص: شكل اللوحة غير موثّق
                txt = json.dumps(raw[0], ensure_ascii=False)
                cur["sample"] = raw[0] if len(txt) <= 4000 else {"_truncated": txt[:4000]}
        except ValueError:
            rows = salla_web.parse_complaints_html(body)
        new = 0
        for r in rows:
            key = r.get("id") or (r.get("order"), r.get("customer"), r.get("status"))
            if key in cur["seen"]:
                continue
            cur["seen"].add(key)
            cur["rows"].append(r)
            new += 1
        if rows and not cur["path"]:
            cur["path"] = str(req.get("path") or "")
        return {"ok": True, "found": len(rows), "new": new, "total": len(cur["rows"])}
    if op == "finish":
        rows = cur["rows"]
        if rows or req.get("force"):
            # سحبٌ جديد يحدّث الحالة ويحمل الجديد، ولا يُسقط ما سُجّل على المحفوظ: «تم الردّ» ورقم الطلب المحوَّل
            prev = {r.get("id"): r for r in ((_complaints_stored(ws) or {}).get("rows") or []) if r.get("id")}
            for r in rows:
                old = prev.get(r.get("id"))
                if not old:
                    continue
                for k in ("replied_at", "replied_by"):
                    if old.get(k) and not r.get(k):
                        r[k] = old[k]
                if not r.get("order") and old.get("order"):
                    r["order"] = old["order"]
            renew._write_json(complaints_path(ws), {"rows": rows, "at": renew.now_iso(), "path": cur["path"], "sample": cur["sample"]})
        _cq_feed.pop(ws, None)
        # ما جاء بمعرّف طلبٍ داخلي بلا رقمه: تحوّله الإضافة برمز جلستها (api.salla.dev) ثم تعيده بـ resolve
        unresolved = sorted({r["order_sid"] for r in rows if r.get("order_sid") and not r.get("order")})
        return {"ok": True, "total": len(rows), "open": len(complaints.open_only(rows)), "saved": bool(rows or req.get("force")),
                "unresolved": unresolved}
    if op == "resolve":                                 # {sid: رقم الطلب} من الإضافة → يُكتب في الصفوف المحفوظة
        stored = _complaints_stored(ws) or {"rows": [], "at": renew.now_iso()}
        amap = {re.sub(r"\D", "", str(k)): re.sub(r"\D", "", str(v)) for k, v in (req.get("map") or {}).items() if v}
        n = 0
        for r in stored["rows"]:
            if not r.get("order") and r.get("order_sid") in amap:
                r["order"] = amap[r["order_sid"]]
                n += 1
        if n:
            renew._write_json(complaints_path(ws), stored)
        return {"ok": True, "resolved": n, "left": sum(1 for r in stored["rows"] if r.get("order_sid") and not r.get("order"))}
    return {"ok": False, "error": "op غير معروف"}


def complaints_mark(ws, req):
    """«تم الردّ» على شكوى (أو إلغاؤه): يُكتب في الصفّ المحفوظ (replied_at) ويبقى عبر السحب التالي. وبرقم الطلب تُعلَّم كل
    شكاوى ذلك الطلب — لأن الردّ يُرسل برقم الطلب. ← {ok, marked}."""
    stored = _complaints_stored(ws)
    if not stored:
        return {"ok": False, "error": "لا شكاوى محفوظة"}
    cid, order = str(req.get("id") or ""), complaints.norm_order(req.get("order"))
    on = req.get("replied", True)
    n = 0
    for r in stored["rows"]:
        if (cid and str(r.get("id")) == cid) or (order and not cid and r.get("order") == order):
            if on:
                r["replied_at"], r["replied_by"] = renew.now_iso(), str(req.get("how") or "manual")
            else:
                r.pop("replied_at", None)
                r.pop("replied_by", None)
            n += 1
    if n:
        renew._write_json(complaints_path(ws), stored)
    return {"ok": True, "marked": n}


def _complaints_stored(ws):
    try:
        with open(complaints_path(ws), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and isinstance(d.get("rows"), list) else None
    except (OSError, ValueError):
        return None


def _complaints_resolve(st, rcfg, rows):
    """شكوى جاءت بمعرّف الطلب الداخلي بلا رقمه: يُسأل رقمه (reference_id) برمز سلة مرةً ويُحفظ في الصفّ.
    ← أتغيّر شيء؟ (ليُكتب الملف)."""
    token = renew_salla_token(st, rcfg)
    changed = False
    for r in rows:
        if r.get("order") or not r.get("order_sid") or not token or r.get("sid_failed"):
            continue
        ref = salla_api.order_reference(token, r["order_sid"])
        if ref:
            r["order"] = ref
        else:
            r["sid_failed"] = True
        changed = True
    return changed


LOST_STATES = ("missing", "no_user")        # يوزر الطلب لا على لوحته ولا البديلة، أو طلبٌ بلا يوزر أصلًا


def complaints_panel_states(rows, rcfg, ws, racs):
    """حال يوزر كل شكوى على اللوحات من فهرس البحث (بلا نداء خارجي): found · missing · not_pulled · host_unmapped ·
    covered · replaced · no_user (طلبٌ في الفهرس بلا يوزر) · unknown (طلبٌ غير مسحوب). ويُكتب في الصفّ `panel_state`."""
    try:
        idx = renew_index(rcfg, ws, racs)
    except Exception:
        return
    for r in rows:
        o = renew.norm_order(r.get("order")) if r.get("order") else ""
        if not o:
            r["panel_state"] = "unknown"
            continue
        hits = [idx["rows"][i] for i in idx["by_order"].get(o, [])]
        if hits:
            r["panel_state"] = "found" if any(h["state"] == "found" for h in hits) else hits[0]["state"]
            r["panel_done"] = any(h.get("done") for h in hits)
        else:
            ix = idx["orders_index"].get(o)
            r["panel_state"] = ("no_user" if ix and not ix.get("username") else "unknown") if ix is not None else "unknown"


WORK_ORDER = {"complaint": 0, "lost": 1, "dup": 2, "mismatch": 3, "renew": 4, "claim": 5}


def users_status(rcfg, rws, racs, users, idx=None):
    """حال يوزراتٍ أنشأها المشغّل: «sold» بيع في طلبٍ من سلة (رقمه وعميله)، أو «replacement» أُنشئ بديلًا عن
    يوزرٍ قديم (سجلّ الإنجاز برقم طلبه، أو روابط الاستبدال)، وإلا «unsold». ← {يوزر: {state, order, customer}}."""
    users = [str(u or "").strip() for u in (users or []) if str(u or "").strip()][:500]
    if not users:
        return {}
    idx = idx or renew_index(rcfg, rws, racs)
    done_by_new = {}
    for order, rec in panels.load_dupes_done(rws).items():
        if rec.get("new"):
            done_by_new.setdefault(str(rec["new"]).lower(), (order, rec.get("customer", "")))
    rep = set()
    for us in replacement_users(racs).values():
        rep |= us
    out = {}
    for u in users:
        k = u.lower()
        hit = idx["by_user"].get(k)
        if hit:
            r = idx["rows"][hit[0]]
            out[u] = {"state": "sold", "order": r["order"], "customer": r["customer"]}
        elif k in done_by_new:
            out[u] = {"state": "replacement", "order": done_by_new[k][0], "customer": done_by_new[k][1]}
        elif k in rep:
            out[u] = {"state": "replacement", "order": "", "customer": ""}
        else:
            out[u] = {"state": "unsold", "order": "", "customer": ""}
    return out


def work_queue(rcfg, rws, racs, idx=None, days=None, is_admin=False):
    """قائمة المتابعة الواحدة: صفٌّ لكل طلبٍ يحتاج عملًا، بعلاماته (شكوى · مفقود · مكرر · فرق المدة · ينتهي قريبًا ·
    طلب تجديد)، مجموعةً من مصادرها الحالية (الفهرس، المقارنة، الشكاوى المحفوظة، طلبات صفحة التجديد) — لا تغيّر فيها.
    الأهمّ أولًا: ما عليه شكوى، ثم المفقود، ثم المكرر، ثم فرق المدة، ثم من ينتهي قريبًا (الأعجل أولًا).
    ← {rows, counts, total, built}."""
    idx = idx or renew_index(rcfg, rws, racs)
    rows = {}

    def row(order, **kw):
        o = renew.norm_order(order) or str(order or "")
        r = rows.get(o)
        if not r:
            r = rows[o] = {"order": str(order or ""), "customer": "", "phone": "", "panel": "", "username": "",
                           "days_left": None, "remaining": "", "flags": [], "detail": {}}
        for k, v in kw.items():
            if k == "flag":
                if v not in r["flags"]:
                    r["flags"].append(v)
            elif k == "detail":
                r["detail"].update(v)
            elif v not in (None, "") and not r.get(k):
                r[k] = v
        return r

    cq = complaints_for_orders(rws)
    for o, c in cq.items():
        if not c.get("replied"):
            row(o, flag="complaint", detail={"complaint": c})
    try:
        stored = _complaints_stored(rws) or {}
        for c in complaints.open_only(stored.get("rows") or []):
            o = renew.norm_order(c.get("order")) if c.get("order") else ""
            if o in rows and not c.get("replied_at"):
                row(o, customer=c.get("customer", ""))
    except Exception:
        pass
    for r in idx["rows"]:
        base = {"customer": r["customer"], "phone": r["phone"], "panel": r["panel_name"], "username": r["username"],
                "days_left": r["days_left"], "remaining": r["remaining"]}
        if r["state"] == "missing" and not r["done"] and not r["expired"]:
            row(r["order"], flag="lost", **base)
        d = r.get("dup")
        if d and not d["mine_first"] and not r["done"] and not r["expired"]:
            row(r["order"], flag="dup", detail={"first_order": d["first_order"]}, **base)
        if r["order_norm"] in rows:                       # طلبٌ عليه شكوى: بياناته من خطّه
            row(r["order"], **base)
    try:
        cmp_ = panels.compare(rcfg, rws, days)
    except Exception:
        cmp_ = {"rows": [], "renewal_days": 0}
    for r in cmp_["rows"]:
        if not r.get("order"):
            continue
        base = {"phone": r.get("phone", ""), "panel": r.get("found_panel_name") or r.get("panel_name", ""), "username": r.get("username", ""),
                "days_left": r.get("days_left"), "remaining": remaining_text_safe(r.get("panel_exp"))}
        if r.get("kind") == panels.DURATION_MISMATCH:
            row(r["order"], flag="mismatch", detail={"store_months": r.get("store_months"), "panel_months": r.get("panel_months")}, **base)
        if r.get("days_left") is not None and (r.get("expired") or r.get("expiring_soon")):
            row(r["order"], flag="renew", detail={"expired": bool(r.get("expired"))}, **base)
    for o, r in rows.items():                          # صفٌّ من المقارنة بلا عميل: اسمه وجواله من خطّه في الفهرس
        if not r["customer"]:
            for i in idx["by_order"].get(o) or []:
                ln = idx["rows"][i]
                row(o, customer=ln["customer"], phone=ln["phone"], panel=ln["panel_name"])
    if is_admin:
        try:
            db = renew.load_db(DATA_DIR)
            for c in db.get("claims", {}).values():
                if c.get("state") in ("queued", "stuck") and c.get("order"):
                    row(c["order"], flag="claim", customer=c.get("name", ""), phone=c.get("phone", ""), detail={"claim": c.get("state")})
        except Exception:
            pass
    out = list(rows.values())
    for r in out:
        r["flags"].sort(key=lambda f: WORK_ORDER.get(f, 9))
        r["kind"] = r["flags"][0] if r["flags"] else ""
    out.sort(key=lambda r: (WORK_ORDER.get(r["kind"], 9), r["days_left"] if r["days_left"] is not None else 10 ** 6, r["order"]))
    counts = {k: sum(1 for r in out if k in r["flags"]) for k in WORK_ORDER}
    return {"rows": out, "counts": counts, "total": len(out), "renewal_days": cmp_.get("renewal_days", 0), "built": renew.now_iso()}


def remaining_text_safe(exp):
    try:
        return panels.remaining_text(str(exp or ""), renew._today()) if exp else ""
    except Exception:
        return ""


def complaints_for_orders(ws):
    """{رقم الطلب: الشكوى المفتوحة (تنتظر التاجر)} من المحفوظ — لتُعلَّم بها طلبات «المفقود»."""
    stored = _complaints_stored(ws) or {}
    out = {}
    for r in complaints.open_only(stored.get("rows") or []):
        o = renew.norm_order(r.get("order")) if r.get("order") else ""
        if o and o not in out:
            out[o] = {"id": r.get("id", ""), "status": r.get("status", ""), "url": r.get("url", ""), "replied": bool(r.get("replied_at"))}
    return out


def complaints_open(st, rcfg=None, ws=None, raw=False, racs=None):
    """شكاوى العملاء **التي تنتظر التاجر وحدها** («بانتظار الحل من التاجر» · «بانتظار رد التاجر»). المصدر
    الأول **ما سحبته الإضافة من جهاز المشغّل** (‏`complaints_feed`، لأن Cloudflare يحجب الخادم عن اللوحة)، وإلا
    جلسة اللوحة من الخادم (‏`renew_pull_session`، الكوكيز نفسها التي تُسحب بها الطلبات) حيث لا يُحجب. ← {rows,
    total, at, source} أو {error, hint} فتبقى الصفحة صالحةً برقم الطلب يدويًا."""
    stored = _complaints_stored(ws) if ws else None
    if stored:
        if _complaints_resolve(st, rcfg, stored["rows"]):
            renew._write_json(complaints_path(ws), stored)
        rows = complaints.open_only(stored["rows"])
        if racs is not None:
            complaints_panel_states(rows, rcfg, ws, racs)
        # «مفقودٌ وعليه شكوى» أولًا (يُعالج أسرع)، ثم بقية ما لم يُردّ عليه، ثم المردود عليه
        rows.sort(key=lambda r: (bool(r.get("replied_at")), r.get("panel_state") not in LOST_STATES))
        out = {"rows": rows, "total": len(stored["rows"]), "at": stored.get("at", ""), "source": "extension",
               "replied": sum(1 for r in rows if r.get("replied_at")),
               "lost": sum(1 for r in rows if r.get("panel_state") in LOST_STATES and not r.get("replied_at")),
               "unresolved": sum(1 for r in stored["rows"] if r.get("order_sid") and not r.get("order"))}
        if raw:                                          # تشخيص: شكل الصفّ كما تعطيه اللوحة (مفاتيحه وقيمه)
            out["sample"], out["path"] = stored.get("sample"), stored.get("path", "")
        return out
    via_ext = "أو اسحبها من جهازك: إضافة المتصفّح ← «سحب الشكاوى من جهازي» (كالطلبات، لأن Cloudflare يحجب الخادم عن اللوحة)"
    sess = renew_pull_session(st, rcfg)
    if not sess:
        return {"rows": [], "total": 0, "error": "no_session",
                "hint": "لا شكاوى مسحوبة بعد. " + via_ext + "، أو اربط جلسة اللوحة إن كان الخادم غير محجوب"}
    try:
        rows = sess.complaints()
    except salla_web.SessionExpired as e:
        return {"rows": [], "total": 0, "error": "session_expired", "hint": str(e) + " — " + via_ext}
    except Exception as e:
        return {"rows": [], "total": 0, "error": "fetch", "hint": str(e)[:160] + " — " + via_ext}
    if not rows:
        return {"rows": [], "total": 0, "error": "no_path",
                "hint": "لم يُعثر على سجل الشكاوى في اللوحة من الخادم — " + via_ext}
    return {"rows": complaints.open_only(rows), "total": len(rows), "at": renew.now_iso(), "source": "session"}


def reply_send(st, rws, req):
    """يرسل ردّ الشكوى عبر الرقم المربوط (أو يسجّله مرسَلًا يدويًا من واتساب)، ويقيّده في سجل الرسائل
    بنوع «reply» ليُرى في «الرسائل». ← (رمز HTTP، جسم)."""
    text = str(req.get("text") or "").strip()
    phone = _wa_phone(req.get("phone"))
    msg = {"order": complaints.norm_order(req.get("order")), "kind": "reply", "name": str(req.get("name") or "")[:60],
           "phone": phone, "text": text}
    if not text:
        return 400, {"error": "نصّ الردّ فارغ"}
    if req.get("mode") == "manual":
        how = "salla" if str(req.get("how") or "") == "salla" else "manual"   # نُسخ وأُلصق في شكوى سلة، أو واتساب يدوي
        panels.log_dup_send(rws, msg, how, True)
        complaints_mark(rws, {"order": msg["order"], "how": how})
        return 200, {"ok": True, "how": how}
    if not phone:
        return 400, {"error": "لا رقم جوال لهذا العميل: انسخ الردّ وأرسله يدويًا"}
    r, how = dup_wa_send(st, phone, text)
    ok = bool(r.get("ok")) and not r.get("dry")
    err = "" if ok else (r.get("error") or "لا رقم واتساب مربوط (وضع تجريبي)")
    panels.log_dup_send(rws, msg, how, ok, err)
    if ok:
        complaints_mark(rws, {"order": msg["order"], "how": how})
    return (200 if ok else 502), {"ok": ok, "how": how, "error": err}


def comp_create(accounts, cfg, ws, req):
    """اشتراكٌ لصاحب طلبٍ مفقودٍ يوزرُه (لا على لوحته ولا البديلة): خطٌّ من باقة ١٥ شهرًا بجزءٍ = المتبقي +
    التعويض (والباقي يُباع من «حسابات متبقية»)، ورسالة واتساب جاهزة في «الرسائل». ← (رمز HTTP، جسم)."""
    order, user = str(req.get("order") or "").strip(), str(req.get("username") or "").strip().lower()
    comp = max(0, min(14, int(split_subs.parse_months(req.get("comp")) or 0))) if str(req.get("comp", "")).strip() \
        else panels.COMP_DEFAULT
    data = panels.lost(cfg, ws, comp=comp, include_expired=True, idx=renew_index(cfg, ws, accounts))
    row = next((r for r in data["rows"] if r["order"] == order and r["username"].lower() == user), None)
    if not row:
        return 404, {"error": "لا اشتراك مفقود بهذا الطلب واليوزر (قد يكون موجودًا على لوحة أو مستبدلًا)"}
    if row["done"]:
        return 400, {"error": "أُنشئ له اشتراكٌ من قبل: %s" % row["done"].get("new", "")}
    if row["expired"] and not req.get("force"):
        return 400, {"error": "انتهت مدة هذا الطلب"}
    acct = next((a for a in (accounts or []) if str(a.get("id")) == str(row["account_id"])), None)
    gate = find_gate(acct, row["gate_id"]) if acct else None
    pick = _picked_gate(accounts, req, gate_sub(acct, gate) or line_sub(row))   # بوابةٌ يختارها المشغّل — من نوع الطلب
    if isinstance(pick, str):
        return 400, {"error": PICK_ERR[pick]}
    if pick:
        acct, gate = pick
    if not gate:
        return 400, {"error": "اللوحة غير مربوطة ببوابة إنشاء: اختر بوابة الإنشاء، أو اضبطها في «اللوحات وهوستاتها»"}
    gate = with_guide(acct, gate)
    # لا إنشاء مرتين: بديلٌ سابق في user_links، أو اليوزر موجودٌ على اللوحة الآن (فحصٌ مباشر؛ الفهرس قد يكون قديمًا)
    # والأول في مكرر: بديل هذا اليوزر المسجَّل لعميلٍ لاحق لا له (بديله هو يُعرف بطلبه: row["done"] أعلاه) فلا يمنعه
    rep = None if (row.get("dup") or {}).get("mine_first") else reply_replacement(accounts, ws, row["username"])
    if rep and not req.get("force"):
        return 400, {"error": "له بديلٌ أُنشئ من قبل: %s على %s — لا يُنشأ له مرتين" % (rep["username"], rep.get("gate_name", ""))}
    if not req.get("force") and reply_live_exists(gate, row["username"]):
        return 400, {"error": "اليوزر %s موجودٌ على اللوحة الآن (فحصٌ مباشر) — اسحب يوزرات اللوحة ليتحدّث الفهرس" % row["username"]}
    months = req.get("months") or row["new_months"] or (comp if row["expired"] else 0)
    code, resp, r = _make_line(acct, gate, row, months, "تعويض الطلب %s" % row["order"], same_creds=bool(req.get("same_creds")))
    if code != 200:
        return code, resp
    hit = _LINE_RE.search(r.get("line", ""))
    host = hit.group(1) if hit else gate.get("host", "")
    copy = guide_copy_text(acct, gate, r["username"], r["password"], host)
    msgs = [{"kind": "comp", "name": row["customer"], "phone": _wa_phone(row["phone"]),
             "text": comp_text(row["customer"], row["order"], copy, comp, channel_link()), "sent": None}]
    resp["messages"], resp["copy"] = msgs, copy
    panels.mark_dupe_done(ws, row["order"], r["username"], resp["months"], row["customer"],
                          extra={"msgs": msgs, "src": "lost", "old": row["username"], "comp": comp,
                                 "password": r["password"], "host": host})
    return 200, resp


def _unlisted_xlsx(ws, cfg, accounts=None):
    d = panels.unlisted(cfg, ws, include_expired=False, gates=card_gates(accounts), split=split_users(accounts),
                        replaced=replacement_users(accounts))
    headers = ["اللوحة", "اليوزر", "كلمة المرور", "الهوست", "الباقة", "المدة (أشهر)",
               "الإنشاء", "الانتهاء", "المتبقي", "المتبقي (أشهر)", "سطر الكود لسلة", "سطر التجزئة"]
    rows = [[r["panel_name"], r["username"], r["password"], r["host"], r["package"], r["months"],
             r["created"], r["exp"], r.get("remaining", ""), r["months_left"], r.get("card", ""), r["line"]] for r in d["rows"]]
    return xlsx_write.build_xlsx([("لم تُعرض للبيع", headers, rows)])


_EXP_IN_LINE = re.compile(r"(?i)\bexp(?:iry|ires)?\s*[:=]?\s*(\d{4}-\d{2}-\d{2})")


def split_register_bulk(a, gate, months, text, data_dir):
    """تجزئة جماعية: كل سطرٍ فيه يوزر (Host … Username … Password … Exp …) يُسجَّل خطًّا
    أمًّا بباقة ١٥ شهرًا وجزءٍ مبيعٍ بالمدة المختارة — بلا لمس اللوحة (كلمة المرور
    والانتهاء من السطر نفسه). يرجّع ما سُجِّل وما كان مسجَّلًا وما تعذّر."""
    months = split_subs.parse_months(months or 0)
    if not split_subs.slice_ok(months):
        return {"ok": False, "error": "اختر الجزء المبيع أو اكتب مدته بالأشهر (%s)" % split_subs.slice_range_text()}
    now = split_subs.now_dt()
    batch = split_subs.new_batch_id(now)
    out = {"ok": True, "registered": [], "existing": [], "errors": []}
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        cred = renew_import.parse_credentials(line)
        if not cred.get("username"):
            out["errors"].append({"line": line[:80], "error": "لا يوزر في السطر"})
            continue
        m = _EXP_IN_LINE.search(line)
        expiry = split_subs.to_date(m.group(1)) if m else None
        if expiry and not (now.date() < expiry <= renew.add_months(now.date(), 16)):
            expiry = None
        try:
            rec, new = split_subs.register(
                data_dir, a["id"], gate, cred["username"], cred.get("password", ""), months,
                base_months=split_subs.BASE_MONTHS[0], start=now, expiry=expiry,
                host=cred.get("host", ""), source="manual", batch=batch)
            (out["registered"] if new else out["existing"]).append(
                {"username": rec["username"], "due": rec["slice"]["due"], "expiry": rec["expiry"]})
        except ValueError as e:
            out["errors"].append({"line": cred["username"], "error": str(e)})
    return out


def _panel_users_xlsx(ws):
    data = panels.load_panel_lines(ws)["panels"]
    headers = ["اليوزر", "كلمة المرور", "الباقة", "المدة (أشهر)", "الإنشاء",
               "الانتهاء", "الاتصالات", "الحالة"]
    sheets = []
    for pid, p in data.items():
        rows = [[r.get("username", ""), r.get("password", ""), r.get("package", ""),
                 r.get("months", 0), r.get("created", ""), r.get("exp", ""),
                 r.get("connections", ""), r.get("status", "")]
                for r in p.get("by_user", {}).values()]
        sheets.append((p.get("name", pid) or pid, headers, rows))
    if not sheets:
        sheets = [("اليوزرات", headers, [])]
    return xlsx_write.build_xlsx(sheets)


def renew_panel_session(st):
    """جلسة لوحة سلة من الكوكيز الملصوقة، أو None إن لم تُلصق."""
    cookie = renew.normalize_config(st.get("renew")).get("panel_cookie") or ""
    if not cookie:
        return None
    try:
        return salla_web.Session(cookie)
    except salla_web.WebError:
        return None


def renew_credentials_for(st, sid, admin_url=""):
    """اعتماد طلبٍ واحد من مصادره بالترتيب: سجلّ الطلب، ثم بطاقته من الواجهة،
    ثم لوحةُ سلة بجلسة المتصفّح — وهذه الأخيرة لا تُسأل إلا في الحصاد، لأن
    `admin_url` لا يُمرَّر إلا منه: جلستها تنتهي خلال ساعات، فلا يُعلَّق عليها
    عميلٌ ينتظر."""
    token = renew_salla_token(st)
    if token and sid:
        try:
            notes = salla_api.history_notes(token, sid)
            got = renew_import.parse_credentials(notes)
            if got:
                return got, "history"
            if salla_api.code_ids_from_notes(notes):
                got = renew_import.parse_credentials(salla_api.order_code_text(token, sid))
                if got:
                    return got, "card"
        except Exception:
            pass
    sess = renew_panel_session(st)
    tok = salla_web.admin_token(admin_url)
    if sess and tok:
        try:
            got = renew_import.parse_credentials(sess.order_text(tok))
            if got:
                return got, "panel"
        except salla_web.SessionExpired:
            return {}, "session_expired"
        except Exception:
            pass
    return {}, ""



# ---- الحصاد: نافذة الجلسة القصيرة تُستنفد جمعًا ----
_harvest = {"running": False, "done": 0, "total": 0, "found": 0, "error": "",
            "at": "", "cancel": False, "expired": False, "merged": 0,
            "counts": {}, "scope": {}}
HARVEST_WORKERS = int(os.environ.get("RENEW_HARVEST_WORKERS", "6"))
_HARVEST_BATCH = 25                      # كل كم سجلًّا يُكتب القرص


def _harvest_worker(st, sids):
    """يستنزف المعلّق بخيوط متوازية. أول انتهاءٍ للجلسة يوقف الجولة: البقية
    ستنتهي مثلها، والاستمرار يحرق المعلّق تعليمًا بلا فائدة."""
    import queue
    q = queue.Queue()
    for sid, url in sids:
        q.put((sid, url))
    buf, lock = [], threading.Lock()
    stop = threading.Event()

    def flush(force=False):
        with lock:
            if not buf or (len(buf) < _HARVEST_BATCH and not force):
                return
            rows, buf[:] = list(buf), []
        _harvest["found"] = renew.harvest_record(DATA_DIR, rows)

    def run():
        while not stop.is_set() and not _harvest["cancel"]:
            try:
                sid, url = q.get_nowait()
            except queue.Empty:
                return
            try:
                cred, why = renew_credentials_for(st, sid, url)
            except Exception:
                cred, why = {}, ""
            if why == "session_expired":
                _harvest["expired"] = True
                stop.set()
                return                      # لا يُعلَّم: تُعاد محاولته بجلسة جديدة
            with lock:
                buf.append((sid, cred))
            _harvest["done"] += 1
            flush()

    threads = [threading.Thread(target=run, daemon=True) for _ in range(HARVEST_WORKERS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    flush(force=True)


def _harvest_main(scope):
    try:
        st = load_store()
        rows, counts = renew.harvest_scope(DATA_DIR, **scope)
        todo = [(r["sid"], r["admin_url"]) for r in rows]
        _harvest.update({"total": len(todo), "done": 0, "counts": counts,
                         "scope": scope})
        if not todo:
            _harvest["merged"] = renew.harvest_into_index(DATA_DIR)
            return
        _harvest_worker(st, todo)
        _harvest["merged"] = renew.harvest_into_index(DATA_DIR)
        if _harvest["expired"]:
            renew.alert_session_expired(DATA_DIR, st.get("renew"))
    except Exception as e:
        _harvest["error"] = str(e)[:300]
    finally:
        _harvest["running"] = False
        _harvest["at"] = renew.now_iso()


def harvest_scope_args(req):
    """نطاق الحصاد كما يطلبه المدير: من تاريخ، إلى تاريخ، وأنُسقط المنتهي."""
    return {"from_date": str(req.get("from_date", "") or "").strip(),
            "to_date": str(req.get("to_date", "") or "").strip(),
            "active_only": bool(req.get("active_only", True))}


def start_harvest(st, scope=None):
    if _harvest["running"]:
        return {"ok": False, "error": "حصادٌ جارٍ بالفعل"}
    if not renew.load_index(DATA_DIR).get("orders"):
        return {"ok": False, "error": "لا فهرس بعد — اسحب من سلة أو ارفع الملفات أولًا"}
    scope = scope or {}
    _rows, counts = renew.harvest_scope(DATA_DIR, **scope)
    if not counts["pending"]:
        return {"ok": False, "error": "لا طلب في هذا النطاق يحتاج حصادًا", "counts": counts}
    _harvest.update({"running": True, "done": 0, "total": counts["pending"], "error": "",
                     "cancel": False, "expired": False, "merged": 0, "counts": counts})
    threading.Thread(target=_harvest_main, args=(scope,), daemon=True).start()
    return {"ok": True, "counts": counts}


def renew_prov():
    return renew.Provisioner(renew_exists, create_line, find_gate)


def renew_source_gate(st):
    cfg = st.get("renew") or {}
    acct = next((a for a in st["accounts"]
                 if str(a.get("id")) == str((cfg.get("source") or {}).get("account_id"))), None)
    return find_gate(acct, (cfg.get("source") or {}).get("gate_id")) if acct else None


def renew_lookup(st, order_no="", phone="", username="", password=""):
    """يتعرّف على العميل ويحسب ما يستحقّه، بلا إنشاء ولا تسجيل.

    مدخلان مقبولان (كما في المواصفة): رقم الطلب مع الجوال، أو يوزر الاشتراك.
      • **الطلب والجوال** يثبتان الاستحقاق: الفهرس يعطي تاريخ الشراء ومدة الباقة.
      • **اليوزر** يعطي الهوية التي نُبقيها كما هي على مرح.

    وتبقى كلمة المرور: ملفات سلة لا تحملها. تُقرأ من اللوحة القديمة إن كانت
    مضبوطة وحيّة، وإلا **يكتبها العميل** من رسالة اشتراكه — وهذا ليس حالة
    نادرة: اللوحة القديمة قد تكون هي سببَ النقل أصلًا."""
    cfg = renew.normalize_config(st.get("renew"))
    out = {"ok": False}
    order_no, phone = renew.norm_order(order_no), renew.norm_phone(phone)
    username, password = str(username or "").strip(), str(password or "").strip()

    plan = None
    if order_no:
        if not phone:
            return {"ok": False, "error": "اكتب رقم الجوال المسجَّل في الطلب"}
        rec = renew.find_order(DATA_DIR, order_no, phone)
        if not rec:
            return {"ok": False, "error": "لم نجد طلبًا بهذا الرقم والجوال معًا. "
                                          "تأكّد من رقم الطلب، والجوال كما كتبته وقت الشراء."}
        plan = renew.plan_from_order(rec)
        out["devices"] = int(rec.get("devices") or 1)
        # اعتمادٌ كُتب يدويًا في الطلب ونُقل إلى الفهرس: يُعفي العميل من كتابته.
        username = username or str(rec.get("username", "") or "")
        password = password or str(rec.get("password", "") or "")
        if not (username and password) and rec.get("sid"):
            # المحصود أولًا — قرصٌ لا شبكة، فلا يعتمد العميل على جلسةٍ قد ماتت.
            got = renew.load_harvest(DATA_DIR)["found"].get(str(rec["sid"])) or {}
            if not got and renew_salla_token(st):
                # لم يُحصد بعد: محاولةٌ واحدة الآن تُغني العميل عن الكتابة. ولا
                # تُسأل لوحةُ سلة هنا — جلستها قصيرة وبطيئة، وموضعها الحصاد.
                got, _why = renew_credentials_for(st, rec["sid"], "")
                if got:
                    renew.harvest_record(DATA_DIR, [(rec["sid"], got)])
            username = username or got.get("username", "")
            password = password or got.get("password", "")
            if got.get("host"):
                out["old_host"] = got["host"]
        if rec.get("host"):
            out["old_host"] = rec["host"]

    # اللوحة القديمة إن أمكن — لا تُوقف التدفّق إن غابت أو سقطت.
    found, panel_down = {}, False
    if username:
        # التصدير المحفوظ أولًا: يوزرٌ وباسوردٌ بلا شبكة ولا انتظار.
        saved = renew.find_line(DATA_DIR, username)
        if saved:
            found = {"username": saved["username"], "password": saved["password"],
                     "exp": saved.get("exp", ""), "connections": saved.get("connections", "")}
        gate = renew_source_gate(st)
        if not found and gate and renew.gate_allowed(gate)[0]:
            try:
                found = next((r for r in web_session(gate).search(username)
                              if str(r.get("username", "")).strip() == username), {})
            except Exception:
                panel_down = True
        if found.get("password"):
            password = password or found["password"]
        if not plan and found:
            plan = renew.plan_from_expiry(renew.parse_date(found.get("exp")))
            if str(found.get("connections", "")).isdigit():
                out["devices"] = max(1, int(found["connections"]))

    if not plan:
        if username and (panel_down or not renew_source_gate(st)):
            # لا فهرس ولا لوحة: لا سبيل لمعرفة ما يستحقّه
            return {"ok": False, "error": "اكتب رقم طلبك ورقم جوالك — بهما نعرف ما تبقّى لك."}
        if username:
            return {"ok": False, "error": "لم نجد يوزرًا بهذا الاسم. "
                                          "انسخه كما هو، أو استخدم رقم طلبك وجوالك."}
        return {"ok": False, "error": "اكتب رقم الطلب مع الجوال، أو يوزر اشتراكك"}
    if plan.get("expired"):
        return {"ok": False, "expired": True, "expiry": plan.get("expiry", ""),
                "error": "اشتراكك منتهٍ — التجديد هنا لمن بقيت له مدة. تفضّل بالشراء من المتجر."}

    key = renew.claim_key(order_no, username)
    prev = renew.load_db(DATA_DIR)["claims"].get(key) if key else None
    out.update({"ok": True, "plan": plan, "username": username, "password": password,
                "need_username": not username,
                "need_password": bool(username) and not password,
                "panel_down": panel_down,
                "claimed": renew.public_view(prev, cfg["promise_hours"]) if prev else None})
    return out


def _dup_group_key(d):
    return (d["panel_id"] or "", d["username"].lower())


def dup_sibling_renamed(dups):
    """(لوحة، يوزر) ← تغيير اسم القديم الذي تمّ لأحد طلبات اليوزر نفسه (مع `via` = رقم ذلك الطلب).
    القديم (صاحب اليوزر الأول) يُغيَّر اسمه **مرة واحدة** لكل يوزر: ما إن يتمّ من طلبٍ حتى تنتهي هذه الخطوة
    لبقية الطلبات المكررة عليه، فلا تبقى «أكمل المعالجة» لطلبٍ بُدِّل بديله والحلقة مغلقة."""
    out = {}
    for d in dups:
        r = (d.get("done") or {}).get("renamed")
        if isinstance(r, dict) and r.get("to"):
            out.setdefault(_dup_group_key(d), dict(r, via=d["order"]))
    return out


def renew_dup_item(d, accounts, msgs=(), sib=None):
    """مكررٌ من panels.duplicates بخطواته الباقية للمعالج: `need` ⊂ [create, rename, send_new, send_old]
    (فارغ = تمّت المعالجة). المنتهي بلا بديل لا يحتاج شيئًا. `msgs` رسائله (من dupe_messages) بفهارسها.
    `sib`: تغيير القديم الذي تمّ من طلبٍ آخر على اليوزر نفسه (dup_sibling_renamed) — يُغني عن خطوة التغيير هنا."""
    rec = d["done"]
    sib = sib if rec and not rec.get("renamed") else None
    ms = sorted((m for m in msgs if m["order"] == d["order"]), key=lambda m: m["idx"])
    new_m = next((m for m in ms if m.get("kind") == "new"), None)
    old_m = next((m for m in ms if m.get("kind") == "old"), None)
    unsent = lambda m: bool(m) and not (m.get("sent") or {}).get("ok")
    need = []
    if not rec:
        if not d["expired"]:
            need.append("create")
    else:
        if not rec.get("renamed") and not rec.get("old_missing") and not sib:
            need.append("rename")
        if unsent(new_m):
            need.append("send_new")
        if unsent(old_m):
            need.append("send_old")
    ac = next((a for a in (accounts or []) if str(a.get("id")) == str(d["account_id"])), None)
    keep = ("order", "username", "customer", "phone", "date", "remaining", "suggest",
            "first_order", "first_customer", "first_phone")
    return {k: d[k] for k in keep} | {
        "can_create": bool(ac and find_gate(ac, d["gate_id"])), "need": need,
        "done": {"new": rec.get("new", ""), "months": rec.get("months"), "renamed": rec.get("renamed") or sib,
                 "old_missing": bool(rec.get("old_missing")), "rename_error": rec.get("rename_error", "")} if rec else None,
        "msgs": [{k: m.get(k) for k in ("idx", "kind", "name", "phone", "text", "sent")} for m in ms]}


def renew_dup_chain(dups, row, msgs=()):
    """من لديه هذا اليوزر ومآل كلٍّ منهم: الأول (يحتفظ به) ثم كل لاحقٍ بحال بديله وتغيير القديم ورسائله —
    ليُقرأ المكرر وما تمّ فيه من نتيجة البحث وحدها. [] إن لم يكن مكررًا."""
    user, pid = str(row.get("username") or "").lower(), row.get("panel_id") or ""
    later = [d for d in dups if d["username"].lower() == user and (d["panel_id"] or "") == pid]
    if not later:
        return []
    sent = lambda ms, kind: next((("skipped" if (m.get("sent") or {}).get("how") == "skipped" else "sent") if (m.get("sent") or {}).get("ok")
                                  else ("unsent" if m.get("sent") is None else "failed") for m in ms if m.get("kind") == kind), "")
    sibs = dup_sibling_renamed(dups)
    f = later[0]
    chain = [{"role": "first", "order": f["first_order"], "date": f["first_date"], "customer": f["first_customer"],
              "phone": f["first_phone"]}]
    for d in sorted(later, key=lambda d: (d["date"], d["order"])):
        rec, ms = d["done"] or {}, [m for m in msgs if m["order"] == d["order"]]
        chain.append({"role": "later", "order": d["order"], "date": d["date"], "customer": d["customer"], "phone": d["phone"],
                      "expired": d["expired"], "replacement": rec.get("new", ""), "months": rec.get("months"),
                      "renamed": (rec.get("renamed") or (sibs.get(_dup_group_key(d)) if rec else None) or {}).get("to", ""), "old_missing": bool(rec.get("old_missing")),
                      "rename_error": rec.get("rename_error", ""), "msg_new": sent(ms, "new"), "msg_old": sent(ms, "old")})
    return chain


def renew_dup_todo(dups, row, accounts, ws=None):
    """المكررات على يوزر هذا الصف التي لم تتمّ معالجتها (لا بديل، أو بديلٌ بقي له تغيير القديم أو إرسالٌ)."""
    user, pid = str(row.get("username") or "").lower(), row.get("panel_id") or ""
    msgs = panels.dupe_messages(ws) if ws else []
    sibs = dup_sibling_renamed(dups)
    items = (renew_dup_item(d, accounts, msgs, sibs.get(_dup_group_key(d))) for d in dups
             if d["username"].lower() == user and (d["panel_id"] or "") == pid)
    return [i for i in items if i["need"]]


def renew_run_queue(st=None):
    st = st or load_store()
    return renew.run_queue(DATA_DIR, st, st.get("renew"), renew_prov())


def _renew_loop():
    """يعيد المحاولة دوريًا: ما إن يعود الوصل بمرح حتى تُنشأ المعلّقات تباعًا."""
    while True:
        try:
            st = load_store()
            cfg = renew.normalize_config(st.get("renew"))
            time.sleep(max(60, int(cfg["retry_minutes"]) * 60))
            if not cfg.get("enabled") or not renew.pending(DATA_DIR):
                continue
            with _lock:
                renew_run_queue(load_store())
        except Exception:
            time.sleep(300)


KEEPALIVE_SECS = 8 * 60
GATE_SESSIONS = {}      # (حساب، بوابة) ← {"ok": الجلسة حيّة، "at": آخر فحص} — للعرض والتشخيص


def renew_keepalive_once(st=None):
    """نبضٌ على جلسات بوابات الويب المحفوظة (كما يفعل تبويبٌ مفتوح): طلبٌ واحد بكوكيزها يمدّ عمرها،
    فلا ينقطع الدخول فيُطلب كود التحقّق. **لا يحاول الدخول أبدًا** (لا OCR ولا كابتشا ولا كلمات مرور):
    الجلسة الميتة تُسجَّل فقط، ويُعاد دخولها عند أول استعمالٍ فعلي كالمعتاد."""
    st = st or load_store()
    for a in (st.get("accounts") or []):
        for g in (a.get("gates") or []):
            if g.get("mode") != "web" or g.get("archive_only") or not (g.get("panel_base") and g.get("panel_user") and g.get("panel_pass")):
                continue
            key = (str(a.get("id")), str(g.get("id")))
            try:
                sess = web_session(g)
                if not os.path.exists(sess.jar_path):           # لم يدخل قطّ: لا شيء يُمدَّد
                    continue
                sess._reload_cookies()
                GATE_SESSIONS[key] = {"ok": bool(sess.is_authenticated()), "at": renew.now_iso()}
            except Exception as e:
                GATE_SESSIONS[key] = {"ok": False, "at": renew.now_iso(), "error": str(e)[:120]}


def _keepalive_loop():
    time.sleep(60)
    while True:
        try:
            renew_keepalive_once()
        except Exception:
            pass
        time.sleep(KEEPALIVE_SECS)


def start_renew_worker():
    threading.Thread(target=_renew_loop, daemon=True).start()
    threading.Thread(target=_keepalive_loop, daemon=True).start()




# ---------------- API الريسيلر ----------------
def api(acct, action, params=None, post=False):
    q = {"api_key": acct["api_key"], "action": action}
    body = None
    if post:
        body = urlencode(params or {}, doseq=True).encode()
    else:
        q.update(params or {})
    url = acct["api_url"] + "?" + urlencode(q, doseq=True)
    req = Request(url, data=body, headers={"User-Agent": "Mozilla/5.0",
              "Content-Type": "application/x-www-form-urlencoded"})
    with urlopen(req, timeout=30) as r:
        raw = r.read().decode("utf-8", "replace")
    try:
        return json.loads(raw)
    except ValueError:
        raise RuntimeError("رد غير JSON من السيرفر: " + raw[:300])


def _unwrap(r):
    if isinstance(r, dict):
        for k in ("data", "packages", "result", "items"):
            if k in r and isinstance(r[k], (list, dict)):
                r = r[k]
                break
    if isinstance(r, dict):
        r = list(r.values())
    return r if isinstance(r, list) else []


def _ids(v):
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            v = [x for x in v.replace("[", "").replace("]", "").split(",") if x.strip()]
    return [int(x) for x in (v or []) if str(x).strip().isdigit()]


def web_session(gate):
    """جلسة ويب لبوابة واحدة، بكوكيز مستقلة على القرص لكل بوابة.

    نكهة كاسبر (c4k وأخواتها) لها صنفها الخاص لأن دخولها وقائمة يوزراتها
    يختلفان عن Xtream؛ وما عداها يبقى على PanelWebSession كما كان."""
    acct = {
        "id": "gate_" + str(gate.get("id", "")),
        "user": gate.get("panel_user", ""),
        "password": gate.get("panel_pass", ""),
        "panel_base": gate.get("panel_base", ""),
        "host": gate.get("host", ""),
    }
    if str(gate.get("web_flavor", "")).lower() == "casper":
        return xm_web.CasperWebSession(acct, DATA_DIR)
    return xm_web.PanelWebSession(acct, DATA_DIR)


def _all_web_lines(gate, progress=None):
    """كل يوزرات بوابة ويب، أيًّا كان نوعها ومهما ضُبط:
      - كاسبر (بالنوع أو بالاكتشاف): صفحاتٌ بترقيم، نشطٌ ومنتهٍ معًا.
      - Xtream: استعلامُ الجدول الفارغ يرجّع الكل (search الفارغ لا يصلح).
    وإن ضُبطت لوحة كاسبر بنوع Xtream خطأً (لا جدول DataTables، فيرجع صفرًا)،
    تُعاد المحاولة كاسبر تلقائيًا على نفس البوابة — فيعمل السحب دون ضبطٍ دقيق."""
    sess = web_session(gate)
    if isinstance(sess, xm_web.CasperWebSession):
        return sess.all_users(views=("", "expired"), progress=progress)
    t = sess._table_query("", 100000, force=True)
    rows = [sess._row_out(r) for r in t["rows"]]
    if not rows:                       # لا جدول DataTables؟ غالبًا لوحة PHP كاسبر
        try:
            csess = web_session({**gate, "web_flavor": "casper"})
            rows = csess.all_users(views=("", "expired"), progress=progress)
        except Exception:
            rows = []
    if progress:
        progress(len(rows), 1, 1)
    return rows


# ================= باقات افتراضية: إنشاء + تمديد (مرح) =================
# باقة لا توجد في اللوحة تُصنع من باقة حقيقية: يُنشأ اليوزر بالباقة الأساسية ثم
# يُمدَّد بها نفسها (ExtendUser) فتتضاعف مدته — كما يفعل سكربت السيلينيوم المثبت.
# القاعدة الحالية: كل باقة مدتها ١٥ شهرًا (سنة + ٣ أشهر) تُولّد باقة «٣٠ شهر».
VIRTUAL_PREFIX = "x2:"                                # معرّف الباقة الافتراضية: x2:<معرّف الأساس>
DOUBLE_MONTHS = (15,)                                 # مدد الأساس التي تُضاعَف
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _first_int(part, default=None):
    m = re.search(r"\d+", part)
    return int(m.group()) if m else default


def parse_package_name(text):
    """يفهم اسم الباقة (عربيًا أو إنجليزيًا) → {months, devices, credits}.
    'اشتراك سنة + 3 اشهر + جهازين (6 نقاط)' → months=15 devices=2 credits=6
    '1 Year + 3 Months (6 credits)'          → months=15 devices=1 credits=6"""
    s = str(text or "").translate(_AR_DIGITS)
    main, _, paren = s.partition("(")
    months, devices = 0, 1
    for part in re.split(r"[+،,]", main):
        low = part.lower()
        if "جهازين" in part:
            devices = 2
        elif re.search(r"جهاز|اجهزة|أجهزة|device|connection", low):
            devices = _first_int(part, devices)
        elif "سنتين" in part:
            months += 24
        elif re.search(r"سن[ةه]|سنوات|year", low):
            months += 12 * (_first_int(part, 1) or 1)
        elif "شهرين" in part:
            months += 2
        elif re.search(r"شهر|اشهر|أشهر|شهور|month", low):
            months += _first_int(part, 1) or 1
    credits = None
    if paren:
        credits = 2 if "نقطتين" in paren else _first_int(paren, 1 if re.search(r"نقط[ةه]", paren) else None)
    return {"months": months, "devices": devices, "credits": credits}


def package_label(name="", months=None, devices=None):
    """تسمية قصيرة لنوع الباقة: 'اشتراك سنة + 3 اشهر + جهازين (12 نقطة)' → '15 شهر جهازين'."""
    if months is None or devices is None:
        info = parse_package_name(name)
        months = info["months"] if months is None else months
        devices = info["devices"] if devices is None else devices
    if not months:
        return re.sub(r"\s*\(.*?\)\s*", " ", str(name or "")).strip()
    m = {1: "شهر", 2: "شهرين", 12: "سنة", 24: "سنتين"}.get(months) or "%d شهر" % months
    d = "" if not devices or devices < 2 else ("جهازين" if devices == 2 else "%d أجهزة" % devices)
    return (m + " " + d).strip()


def _parse_date(s):
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y"):
        try:
            return datetime.datetime.strptime(str(s).strip(), fmt).date()
        except ValueError:
            continue
    return None


def _exp_date(exp):
    """تاريخ الانتهاء من أي صيغةٍ تُرجعها اللوحات: نصّ تاريخ (بوقتٍ أو بدونه) أو طابع يونكس."""
    v = str(exp or "").strip()
    if not v:
        return None
    if v.isdigit() and len(v) >= 9:                   # طابع يونكس (xtream / falcon)
        try:
            return datetime.datetime.fromtimestamp(int(v)).date()
        except (OverflowError, OSError, ValueError):
            return None
    return _parse_date(v[:10])


def expires_in_ar(exp, today=None):
    """«ينتهي بعد 5 شهور و 4 ايام» من تاريخ الانتهاء — أشهرٌ تقويمية ثم ما بقي أيامًا،
    كما يُطمئن العميلَ مندوبُ الدعم. منتهٍ: «منتهٍ منذ N يوم»، واليوم: «ينتهي اليوم».
    فارغ/غير مفهوم: نصٌّ فارغ، فلا يُعرض شيء."""
    end = _exp_date(exp)
    if not end:
        return ""
    today = today or datetime.date.today()
    if end < today:
        n = (today - end).days
        return "منتهٍ منذ " + ("يوم" if n == 1 else "يومين" if n == 2 else "%d ايام" % n if n <= 10 else "%d يوم" % n)
    if end == today:
        return "ينتهي اليوم"
    months = (end.year - today.year) * 12 + (end.month - today.month)
    if end.day < today.day:
        months -= 1
    anchor = today
    if months > 0:
        y, m = divmod((today.month - 1) + months, 12)
        y += today.year; m += 1
        last = (datetime.date(y + (m == 12), (m % 12) + 1, 1) - datetime.timedelta(days=1)).day
        anchor = datetime.date(y, m, min(today.day, last))
    days = (end - anchor).days
    def ar_m(n): return "شهر" if n == 1 else "شهرين" if n == 2 else "%d شهور" % n if n <= 10 else "%d شهر" % n
    def ar_d(n): return "يوم" if n == 1 else "يومين" if n == 2 else "%d ايام" % n if n <= 10 else "%d يوم" % n
    parts = ([ar_m(months)] if months else []) + ([ar_d(days)] if days else [])
    return "ينتهي بعد " + " و ".join(parts)


def annotate_exp_left(rows):
    """يضيف لكل نتيجة بحثٍ exp_left («ينتهي بعد …») من حقل exp؛ يُترك فارغًا إن غاب."""
    for r in rows or []:
        if isinstance(r, dict):
            r["exp_left"] = expires_in_ar(r.get("exp") or r.get("expires_at") or "")
    return rows


def _logged_package(gate, username):
    """اسم الباقة لليوزر كما سُجّل في lines.txt عند إنشائه من الأداة (أحدث سطر له)."""
    try:
        with open(TXT_FILE, encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return ""
    needle = " User %s " % username
    for ln in reversed(lines):
        if needle in ln and ("|  %s  |" % gate.get("name", "")) in ln:
            parts = [x.strip() for x in ln.split("|")]
            if len(parts) >= 4:
                return re.sub(r"\s*\[.*?\]\s*$", "", parts[3])
    return ""


def annotate_package_type(gate, rows, pkgs=None):
    """يضيف لكل صف من جدول اللوحة نوع باقته ('15 شهر جهازين'): من سجل الأداة إن أنشأناه
    نحن، وإلا من اسم الباقة إن ظهر في الصف، وإلا يُستنتج من الأجهزة ومدة الاشتراك
    (تاريخ الإنشاء ↔ الانتهاء)."""
    names = [p.get("name", "") for p in (pkgs or []) if p.get("name")]
    for r in rows:
        name = _logged_package(gate, r.get("username", "")) or r.get("package", "")
        if not name and names:
            text = r.get("text", "")
            name = next((n for n in sorted(names, key=len, reverse=True) if n and n in text), "")
        months, devices = None, None
        if name:
            info = parse_package_name(name)
            months, devices = info["months"], info["devices"]
        conns = str(r.get("connections") or "")
        if conns.isdigit() and int(conns) > 0:
            devices = int(conns)
        if not months:
            end = _parse_date(r.get("exp", ""))
            start = _parse_date(r.get("created", ""))
            if end and not start:
                ds = [d for d in (_parse_date(x) for x in r.get("dates", [])) if d and d < end]
                start = min(ds) if ds else None
            if end and start:
                months = int(round((end - start).days / 30.4375))
        r["package_name"] = name
        r["package_type"] = package_label(name, months, devices or 1) if (months or name) else ""
        for k in ("dates", "text"):
            r.pop(k, None)
    return rows


def _search_live(gate, q):
    """سؤال اللوحة الحيّة نفسها (فالكون بالـ API، والويب بجدولها). لا يرمي: ما يمنع البحث
    يُرجَع حالةً (need_login / login_error / error / unsupported) بجانب النتائج."""
    if gate.get("mode") == "falcon":
        try:
            return {"results": falcon_api.search(gate["api_url"], gate["api_key"], q)}
        except falcon_api.FalconError as e:
            return {"results": [], "error": str(e)}
        except Exception:
            return {"results": [], "error": "تعذّر البحث في اللوحة"}
    if gate.get("mode") == "web":         # بحث جدول اللوحة نفسه
        try:
            return {"results": annotate_package_type(gate, web_session(gate).search(q))}
        except xm_web.CaptchaNeeded:
            return {"results": [], "need_login": True}
        except xm_web.LoginFailed as e:
            return {"results": [], "login_error": str(e)}
        except Exception:
            return {"results": [], "error": "تعذّر البحث في اللوحة"}
    return {"results": [], "unsupported": True}


_LIVE_FAIL = ("need_login", "login_error", "error", "unsupported")
VERIFY_MAX = 100                       # يوزراتٌ في طلب تحقّقٍ واحد (الصفحة تقسّم ما زاد)


def verify_lines(acct, gate, items):
    """التحقّق من يوزراتٍ أُنشئت من الأداة: يُسأل جدول اللوحة الحيّ عن كلٍّ منها.
    items: [{username, password}]. لكلٍّ حالة: found (موجود باسمه) · renamed (لا يوجد
    باسمه وكلمةُ مروره عند يوزرٍ آخر — غُيّر اسمه، فلا يُعاد إنشاؤه) · missing (لا أثر
    له: يُعرض للإضافة). تُحدَّث علامة «غير مؤكَّد» في ملف التصدير بالنتيجة. أول تعذّرٍ في
    سؤال اللوحة (دخول/كود/شبكة) يوقف الفحص ويُرجَع حالةً مع ما فُحص قبله."""
    if gate.get("archive_only") or gate.get("mode") not in ("web", "falcon"):
        return {"results": [], "unsupported": True}
    out, marks, fail = [], [], {}
    for it in (items or [])[:VERIFY_MAX]:
        u = str((it or {}).get("username") or "").strip()
        p = str((it or {}).get("password") or "").strip()
        if not u:
            continue
        live = _search_live(gate, u)
        fail = {k: live[k] for k in _LIVE_FAIL if live.get(k)}
        if fail:
            break
        hit = next((r for r in live.get("results") or [] if str(r.get("username") or "") == u), None)
        if hit:
            out.append({"username": u, "state": "found", "status": hit.get("status", ""), "exp": hit.get("exp", "")})
            marks.append({"username": u, "password": p, "verified": True})
            continue
        moved = None
        if p:
            live = _search_live(gate, p)
            fail = {k: live[k] for k in _LIVE_FAIL if live.get(k)}
            if fail:
                break
            moved = next((r for r in live.get("results") or [] if str(r.get("password") or "") == p), None)
        if moved:
            out.append({"username": u, "state": "renamed", "now": str(moved.get("username") or ""),
                        "status": moved.get("status", ""), "exp": moved.get("exp", "")})
        else:
            out.append({"username": u, "state": "missing"})
            marks.append({"username": u, "password": p, "verified": False})
    if marks:
        try:
            users_export.merge(DATA_DIR, acct["id"], gate["id"], gate.get("name"), marks, gate.get("host", ""))
        except Exception:
            pass
    return {"results": out, **fail}


def _check_unverified(acct, gate, q, saved, links):
    """في اللقطة يوزرٌ أُنشئ ولم يؤكّده جدول اللوحة وقتها: وجوده في الملف لا يثبت وجوده
    في اللوحة، فتُسأل اللوحة الحيّة. ما وجدته يُعرض منها (وتُرفع علامته من الملف)، وما
    لم تجده وبحثُها سليم يُعرَض من الملف معلَّمًا missing_on_panel. وإن تعذّر سؤالها تُعرض
    اللقطة بعلاماتها مع حالة التعذّر."""
    live = _search_live(gate, q)
    found = live.get("results") or []
    failed = any(live.get(k) for k in _LIVE_FAIL)
    have = {str(r.get("username") or "") for r in found}
    confirmed = [{**r, "verified": True} for r in saved if r.get("unverified") and r["username"] in have]
    if confirmed:
        try:
            users_export.merge(DATA_DIR, acct["id"], gate["id"], gate.get("name"), confirmed,
                               gate.get("host", ""))
        except Exception:
            pass
    rest = []
    for r in saved:
        if r["username"] in have:
            continue
        if r.get("unverified") and not failed:
            r = {**r, "missing_on_panel": True}
        rest.append(r)
    out = {"results": list(found) + annotate_package_type(gate, rest), "links": links,
           "source": "panel" if found else "file"}
    for k in ("need_login", "login_error", "error"):
        if live.get(k):
            out[k] = live[k]
    return out


def _search_gate(acct, gate, q):
    """بحث بوابة واحدة بالـ username/password، ومعه روابط الاستبدال (قديم↔جديد) لهذا
    الرقم فيها — لتتبّع «استُبدل بـ / بديل عن». لا يرمي: ما يمنع البحث يُرجَع حالةً
    (need_login / login_error / error / unsupported) بجانب النتائج.

    اللقطة المحفوظة أولًا: يوزراتُ البوابة مخزَّنةٌ عندنا في ملف التصدير (تُحدَّث عند
    السحب الكامل وعند كل إنشاء)، فنبحث فيها أولًا — يوزرٌ وباسوردٌ بلا شبكة ولا انتظار
    جلسة اللوحة. وما لم يوجد في الملف (أو لم يُصدَّر بعد) تُسأل عنه اللوحة كما كان،
    فلا يضيع يوزرٌ أُنشئ على اللوحة مباشرةً أو قبل أول تصدير. وما في الملف بعلامة
    «غير مؤكَّد» تُسأل عنه اللوحة أيضًا (_check_unverified)."""
    links = user_links.find(DATA_DIR, acct["id"], gate["id"], q)
    saved = users_export.search(DATA_DIR, acct["id"], gate["id"], q)
    if saved and not gate.get("archive_only") and gate.get("mode") in ("web", "falcon") \
            and any(r.get("unverified") for r in saved):
        return _check_unverified(acct, gate, q, saved, links)
    if saved:
        return {"results": annotate_package_type(gate, saved), "links": links, "source": "file",
                **({"archive_only": True} if gate.get("archive_only") else {})}
    if gate.get("archive_only"):
        # بوابة أرشيف فقط: اللقطة المحفوظة هي المصدر الوحيد — لا تُسأل اللوحة الحيّة (ولا
        # تُرجَع رسالةُ فشل دخولٍ)، فغيابُ اليوزر هنا = غير موجودٍ في الأرشيف.
        return {"results": [], "links": links, "source": "file", "archive_only": True}
    return {**_search_live(gate, q), "links": links}


def search_gate(acct, gate, q):
    """بحث بوابةٍ واحدة (انظر _search_gate) مع «ينتهي بعد …» لكل نتيجة."""
    out = _search_gate(acct, gate, q)
    annotate_exp_left(out.get("results"))
    return out


def search_all_gates(acct, gates, q):
    """البحث في كل بوابات العميل معًا (بالتوازي، فالزمن زمن أبطئها لا مجموعها) — نتيجة
    كل بوابة باسمها ومعرّفها وبترتيب بواباته، وما تعذّر في بوابةٍ لا يُسقط البقية."""
    def one(g):
        try:
            out = search_gate(acct, g, q)
            if stremio_on(acct):
                with_stremio(g, out.get("results"))
        except Exception:
            out = {"results": [], "links": [], "error": "تعذّر البحث في اللوحة"}
        return {"id": g["id"], "name": g.get("name", ""), **out}
    with ThreadPoolExecutor(max_workers=min(8, len(gates))) as ex:
        return list(ex.map(one, gates))


def virtual_base(pkg_id):
    """معرّف الباقة الافتراضية 'x2:15' → ('15', عدد مرات التمديد)؛ وإلا None."""
    pid = str(pkg_id or "")
    if not pid.startswith(VIRTUAL_PREFIX):
        return None
    return pid[len(VIRTUAL_PREFIX):], 1


def virtual_packages(pkgs):
    """الباقات الافتراضية المشتقة من قائمة باقات اللوحة (بنفس شكل عناصرها)."""
    out = []
    for p in pkgs:
        info = parse_package_name(p.get("name", ""))
        if info["months"] not in DOUBLE_MONTHS:
            continue
        name = "اشتراك %d شهر" % (info["months"] * 2)
        if info["devices"] == 2:
            name += " + جهازين"
        elif info["devices"] > 2:
            name += " + %d أجهزة" % info["devices"]
        if info["credits"]:
            name += " (%d نقاط)" % (info["credits"] * 2)
        out.append({"id": VIRTUAL_PREFIX + str(p["id"]), "name": name, "credits": p.get("credits"),
                    "max_connections": p.get("max_connections", 1), "bouquets": [],
                    "virtual": True, "base_id": str(p["id"]), "base_name": p.get("name", ""),
                    "hint": "إنشاء بباقة %d شهر ثم تمديدها مرة" % info["months"]})
    return out


def get_packages(gate):
    if gate.get("archive_only"):                       # بوابة أرشيف: لا دخول ولا إنشاء
        return []
    if gate.get("mode") == "web":                      # جلسة ويب بدل الـ API
        sess = web_session(gate)
        pkgs = [{"id": p["value"], "name": p["text"], "credits": None,
                 "max_connections": 1, "bouquets": []}
                for p in sess.packages()]
        # الباقات الافتراضية (إنشاء + تمديد) فقط حين للوحة نافذة تمديد (مرح)، لا على
        # لوحة بلا تمديد (كاسبر) حيث سينتهي الأمر بيوزر بالمدة الأساسية فقط.
        virt = virtual_packages(pkgs)
        if virt and sess.supports_extend():
            pkgs += virt
        return pkgs
    if gate.get("mode") == "falcon":                   # لوحة فالكون (Bearer)
        return falcon_api.packages(gate["api_url"], gate["api_key"])
    pkgs = []
    for p in _unwrap(api(gate, "get_packages")):
        if not isinstance(p, dict):
            continue
        if str(p.get("is_line", "1")) == "0":      # نعرض باقات M3U Lines فقط
            continue
        pkgs.append({
            "id": p.get("id"),
            "name": p.get("package_name") or p.get("name") or f"باقة {p.get('id')}",
            "credits": p.get("official_credits", p.get("credits")),
            "max_connections": p.get("max_connections", 1),
            "bouquets": _ids(p.get("bouquets")),     # كل الـ Subscribed
        })
    return pkgs


def rand_digits(n=DIGITS):
    # بلا نمطٍ سهل التخمين (777 · 123 · 987): لوحة مرح ترفض اليوزر «الضعيف».
    return xm_web.rand_digits(n)


def _log_txt(gate, line, pkg_name):
    now = datetime.datetime.now()
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(TXT_FILE, "a", encoding="utf-8") as f:
            f.write(f"{now:%d-%m-%Y %H:%M}  |  {gate.get('name','')}  |  {line}  |  {pkg_name}\n")
    except OSError:
        pass
    return now


def create_line(gate, pkg, username=None, password=None):
    # اليوزر والباسورد يُولَّدان هنا — من جهتنا لا من اللوحة — بطول البوابة نفسها،
    # فلا يعتمد الطول على المزوّد (فالكون/جلسة ويب/API) ولا على ما تولّده لوحته.
    # وما ولّدناه (لا ما كتبه المشغّل) تستبدله جلسة الويب إن رفضته اللوحة لضعفه.
    regen = tuple(k for k, v in (("username", username), ("password", password)) if not v)
    username = username or rand_digits(gate_digits(gate))
    password = password or rand_digits(gate_digits(gate))
    vb = virtual_base(pkg["id"])
    if vb and gate.get("mode") == "web":              # باقة افتراضية: إنشاء بالأساس ثم تمديد
        return _create_extended(gate, pkg, vb[0], vb[1], username, password, regen)
    if vb:
        raise RuntimeError("الباقة «%s» (إنشاء + تمديد) متاحة على جلسة الويب فقط" % pkg["name"])
    if gate.get("mode") == "web":                      # الإنشاء عبر نموذج اللوحة
        sess = web_session(gate)
        password_changed = ""
        try:
            r = sess.create_line(pkg["id"], username, password, gate.get("host"), regen=regen)
        except xm_web.LoginFailed as e:
            # كلمة مرورٍ طُلبت بعينها (بيانات العميل القديمة) ورفضتها اللوحة أو لم تؤكّد بها (مثلًا: كلمة مرور مستعملة
            # لدى مستخدمٍ آخر أو منتهٍ لا يظهر في القائمة): تُعاد المحاولة مرةً بكلمةٍ عشوائية، ويبقى الاسم القديم بالتسمية،
            # ويُقال للمشغّل أن كلمة المرور تغيّرت. وإلا يُرفع الخطأ كما هو.
            if getattr(e, "code", "") != "create_failed" or "password" in regen:
                raise
            password_changed = str(e)[:200]
            r = sess.create_line(pkg["id"], username, None, gate.get("host"), regen=regen + ("password",))
        rename_error = ""
        # كاسبر لا يقبل يوزرًا مخترَعًا في نموذج الإضافة (يأتي مولَّدًا من اللوحة)، لكنه يقبل **تغيير الاسم** بعدها
        # (edit_line الذي يغيّر به التجزيء الاسم). فيوزرٌ طُلب بعينه (بديلٌ بنفس بيانات العميل) يُنشأ ثم يُعاد تسميته،
        # وكلمة المرور رقميةٌ أرسلناها نحن فهي كما طُلبت. وإن تعذّرت التسمية بقي الخط باسم اللوحة ويُقال السبب.
        if "username" not in regen and r.get("username") and r["username"] != username:
            try:
                e = sess.edit_line(r["username"], username, line_id=str(r.get("id") or ""), package=pkg.get("name", ""))
                r["username"] = username
                if e.get("exp"):
                    r["exp"] = e["exp"]
            except Exception as ex:
                rename_error = "أُنشئ باسم اللوحة %s ولم يُغيَّر إلى %s: %s" % (r["username"], username, str(ex)[:160])
        # كاسبر قد يُنشئ اليوزر (أو يُعطّله تعديلُ الاسم) معطَّلًا: نختار Enable له كما يفعل المشغّل يدويًّا
        enable_error = ""
        if hasattr(sess, "ensure_enabled"):
            try:
                sess.ensure_enabled(r["username"], line_id=str(r.get("id") or ""))
            except Exception as ex:
                enable_error = "أُنشئ اليوزر ولم يُفعَّل تلقائيًّا: %s" % str(ex)[:600]
        line = format_line(gate, r["username"], r["password"])
        _log_txt(gate, line, pkg["name"])
        out = {"line": line, "username": r["username"], "password": r["password"],
               "package": pkg["name"], "exp": r.get("exp", ""),
               "verified": r.get("verified", True), "time": r["time"],
               "timing": r.get("timing"), "weak_retries": r.get("weak_retries", 0)}
        if rename_error:
            out["rename_error"] = rename_error
        if enable_error:
            out["enable_error"] = enable_error
        if password_changed:
            out["password_changed"] = "لم تقبل اللوحة كلمة المرور القديمة (%s) فأُنشئ بكلمة مرورٍ جديدة" % password_changed
        return out
    if gate.get("mode") == "falcon":                   # الإنشاء عبر لوحة فالكون
        r = falcon_api.create_line(gate["api_url"], gate["api_key"], pkg["id"],
                                   username, password, pkg.get("max_connections"))
        g2 = dict(gate)
        if not g2.get("host"):
            g2["host"] = falcon_api.host(gate["api_url"], gate["api_key"])
        line = format_line(g2, r["username"], r["password"])
        _log_txt(g2, line, pkg["name"])
        return {"line": line, "username": r["username"], "password": r["password"],
                "package": pkg["name"], "verified": True,
                "time": datetime.datetime.now().isoformat(timespec="seconds")}
    # وضع الـ API
    params = {
        "username": username,
        "password": password,
        "package": pkg["id"],
        "max_connections": pkg.get("max_connections") or 1,
        "bouquets_selected[]": pkg["bouquets"],  # اختيار كل Subscribed
    }
    r = api(gate, "create_line", params, post=True)
    ok = isinstance(r, dict) and (
        r.get("status") in ("STATUS_SUCCESS", "success", True) or r.get("result") is True)
    if not ok:
        raise RuntimeError("فشل الإنشاء: " + json.dumps(r, ensure_ascii=False)[:400])
    data = r.get("data") if isinstance(r.get("data"), dict) else {}
    username = data.get("username", username)
    password = data.get("password", password)
    line = format_line(gate, username, password)
    now = _log_txt(gate, line, pkg["name"])
    return {"line": line, "username": username, "password": password,
            "package": pkg["name"], "verified": True, "time": now.isoformat(timespec="seconds")}


def _create_extended(gate, pkg, base_id, times, username, password, regen=()):
    """يوزر بباقة افتراضية: يُنشأ بالباقة الأساسية ثم يُمدَّد بها `times` مرة.
    فشل التمديد بعد الإنشاء لا يُخفي اليوزر: يُسجَّل في lines.txt بملاحظة واضحة
    ويُرفع خطأ يحمل بياناته (خُصم رصيده فلا يضيع)."""
    sess = web_session(gate)
    r = sess.create_line(base_id, username, password, gate.get("host"), regen=regen)
    u, p = r["username"], r["password"]
    confirmed = bool(r.get("line_id"))   # اللوحة أثبتت وجود اليوزر (id) — لا مجرّد افتراض نجاح
    ends = []
    try:
        for _ in range(times):
            ends.append(sess.extend_line(u, base_id, pkg.get("base_name", ""), line_id=r.get("line_id", "")))
    except (xm_web.CaptchaNeeded, xm_web.LoginFailed):
        raise
    except Exception as e:
        base_name = pkg.get("base_name") or ("باقة " + str(base_id))
        if confirmed:   # اليوزر موجود فعلًا على اللوحة (بالأساسية فقط) — التمديد وحده فشل
            _log_txt(gate, format_line(gate, u, p), base_name + "  [فشل التمديد — بالباقة الأساسية فقط]")
            raise RuntimeError("أُنشئ اليوزر %s / %s بالباقة الأساسية «%s» فقط وفشل تمديده: %s"
                               % (u, p, base_name, str(e)[:160]))
        # لم تؤكّد اللوحة وجود اليوزر (لا id ولا في أحدث الصفوف): قد لا يكون أُنشئ أصلًا.
        _log_txt(gate, format_line(gate, u, p), base_name + "  [غير مؤكَّد — راجع اللوحة]")
        raise RuntimeError("تعذّر تأكيد إنشاء اليوزر %s / %s على اللوحة (قد لا يكون أُنشئ). "
                           "راجع اللوحة وابحث عن الأحدث قبل إعادة المحاولة." % (u, p))
    line = format_line(gate, u, p)
    _log_txt(gate, line, pkg["name"])
    return {"line": line, "username": u, "password": p, "package": pkg["name"],
            "verified": r.get("verified", True), "time": r["time"], "timing": r.get("timing"),
            "weak_retries": r.get("weak_retries", 0),
            "extended": {"times": times, "from": ends[0]["before"] if ends else "",
                         "to": ends[-1]["after"] if ends else ""}}


def create_lines(gate, pkg, count, username=None, password=None, progress=None):
    """دفعة يوزرات: (النتائج، رسالة خطأ أو None). على جلسة الويب تحضير واحد للدفعة كلها
    (دخول + صفحة الإضافة مرة) ثم إرسال واحد لكل يوزر؛ وعلى API/فالكون نداء لكل يوزر
    كما كان. يوزر يفشل في المنتصف لا يُخفي ما نجح قبله. progress(done[, phase]) بعد
    كل يوزر — لعدّاد «جاري الإنشاء… ٧ من ٢٠» في الصفحة."""
    if gate.get("mode") == "web" and count > 1 and not virtual_base(pkg["id"]):
        pairs = [(rand_digits(gate_digits(gate)), rand_digits(gate_digits(gate))) for _ in range(count)]
        out = []
        for r in web_session(gate).create_many(pkg["id"], pairs, gate.get("host"), progress=progress):
            if r.get("error"):
                return out, r["error"]
            line = format_line(gate, r["username"], r["password"])
            _log_txt(gate, line, pkg["name"])
            out.append({"line": line, "username": r["username"], "password": r["password"],
                        "package": pkg["name"], "exp": r.get("exp", ""),
                        "verified": r.get("verified", True), "time": r["time"],
                        "timing": r.get("timing"), "weak_retries": r.get("weak_retries", 0)})
        return out, None
    out = []
    for i in range(count):
        try:
            out.append(create_line(gate, pkg, username if count == 1 else None, password if count == 1 else None))
            if progress:
                progress(len(out))
        except (xm_web.CaptchaNeeded, xm_web.LoginFailed):
            raise
        except Exception as e:
            if not out:
                raise
            return out, str(e)[:200]
    return out, None


# ============ الاشتراكات المجزّأة (١٢ · ٦ · ٣ · شهر أو أي مدةٍ بالأشهر من باقة ١٥ شهرًا) ============
# `split_subs.py` يحمل الأجزاء والمواعيد والإشعارات ولا يعرف شيئًا عن اللوحات؛ وهذا
# القسم هو الجسر: يغيّر اسم المستخدم على لوحة الخط (مرح/كاسبر بجلسة ويب، وفالكون)
# ويُرسل بريد الملخّص، ويشغّل الدورة. الميزة لكل عميلٍ على حدة (`split` في حسابه).
SPLIT_MODES = ("web", "falcon")              # مرح وكاسبر (جلسة ويب) وفالكون
SPLIT_TICK = max(1, int(os.environ.get("SPLIT_TICK_SECONDS", "300")))


def split_on(acct):
    """هل فُتحت الميزة لهذا العميل؟ (المدير يفتحها من نافذة الحساب)"""
    return bool(acct and acct.get("split"))


def reports_on(role, acct):
    """بلاغات المحتوى: للمدير، ولحسابٍ فتحها له المدير من نافذة الحساب (موظف الدعم)."""
    return role == "admin" or bool(role == "account" and acct and acct.get("reports"))


def reports_only(role, acct):
    """حساب «صفحة البلاغات فقط»: لا يفتح من الأداة غير صفحة البلاغات وواجهاتها."""
    return role == "account" and bool(acct and acct.get("reports") and acct.get("reports_only"))


def reports_lead(role, acct):
    """مشرف البلاغات: يضيف فريقه ويديره على سيرفراته."""
    return role == "account" and bool(acct and acct.get("reports") and acct.get("reports_lead"))


ONLY_REPORTS = "هذا الحساب لصفحة البلاغات فقط"


def split_gate_ok(gate):
    return bool(gate) and gate.get("mode") in SPLIT_MODES


def split_base_months(pkg):
    """مدة الباقة بالأشهر كما يقرؤها الاسم (وفالكون باسمها الإنجليزي أيضًا)."""
    months = parse_package_name(pkg.get("name", ""))["months"]
    if not months and pkg.get("name_en"):
        months = parse_package_name(pkg["name_en"])["months"]
    return months


def split_package_ok(pkg):
    """باقةٌ تُجزّأ: مدتها ١٥ شهرًا، وليست افتراضيةً (x2 = ٣٠ شهرًا)."""
    return bool(pkg) and not virtual_base(pkg.get("id")) and split_subs.eligible(split_base_months(pkg))


def split_create_error(acct, gate, pkg, slice_m, base_ok=False):
    """سبب رفض إنشاءٍ مجزّأ، أو "" إن صلح. base_ok: باقة ١٢ شهرًا بديلةٌ عن ١٥ (لا ١٥ على البوابة)."""
    if not split_on(acct):
        return "الاشتراكات المجزّأة غير مفعّلة لهذا الحساب"
    if not split_subs.slice_ok(slice_m, split_base_months(pkg) if base_ok else None):         # الخيارات السريعة أو «مدة أخرى» (١٠ أشهر مثلًا)
        return "مدة الجزء بالأشهر الكاملة %s" % split_subs.slice_range_text()
    if not split_gate_ok(gate):
        return "التجزئة متاحة لبوابات مرح وكاسبر وفالكون فقط"
    if not base_ok and not split_package_ok(pkg):
        return "التجزئة من باقات ١٥ شهرًا فقط"
    return ""


def split_register_created(acct, gate, pkg, slice_m, out, customer=""):
    """يسجّل الخطوط المُنشأة للتوّ كأجزاء مبيعة. التسجيل مساعدٌ لا يُفشل الإنشاء: ما
    أُنشئ خُصم وسُلِّم، فخطأ التسجيل يُعاد مع الخط ليُسجَّل من الصفحة."""
    months = split_base_months(pkg)
    days = split_subs.load(DATA_DIR, acct["id"])["cfg"].get("remind_days") or 0
    now = split_subs.now_dt()
    batch = split_subs.new_batch_id(now)          # جلسةٌ واحدة للدفعة كلها — تُعرف بها في «حسابات متبقية»
    res = []
    for r in out:
        host = (re.search(r"Host\s+(\S+)", r.get("line", "")) or [None, ""])[1] or gate.get("host", "")
        try:
            reckoned = renew.add_months(now.date(), months)
            rec, _new = split_subs.register(
                DATA_DIR, acct["id"], gate, r["username"], r["password"], slice_m,
                package=pkg.get("name", ""), base_months=months, host=host,
                expiry=split_subs.trust_expiry(r.get("exp"), reckoned),
                line_id=r.get("line_id", ""), customer=customer, source="create", now=now,
                batch=batch)
            v = split_subs.decorate(rec)
            due = split_subs.parse_dt(rec["slice"]["due"])
            res.append({"id": rec["id"], "username": rec["username"], "due": rec["slice"]["due"],
                        "months": slice_m, "remaining_after": v.get("remaining_after", 0),
                        "batch": rec.get("batch", ""),
                        # موعد بريد التذكير (قبل التغيير بأيام الإعداد)، "" = بلا تذكير
                        "remind": (due - datetime.timedelta(days=days)).date().isoformat() if days and due else ""})
        except Exception as e:
            res.append({"username": r.get("username", ""), "error": str(e)[:200]})
    return res


def split_change(gate, rec, pend):
    """الجسر: يغيّر اسم مستخدم خطٍّ مجزّأ على لوحته — كلمة المرور كما هي — ويتحقّق.
    يُترجم أعطال اللوحات إلى ما يفهمه split_subs: عابرٌ يُعاد لاحقًا (Transient)،
    ومرفوضٌ قبل أي إرسال يدويّ (Unsupported)، وما سواهما بعد الإرسال «راجع اللوحة»."""
    mode, name = gate.get("mode"), gate.get("name", "")
    try:
        if mode == "web":
            return web_session(gate).edit_line(rec["username"], pend["username"],
                                               line_id=rec.get("line_id", ""), package=rec.get("package", ""),
                                               new_password=pend.get("new_password", ""))
        if mode == "falcon":
            return falcon_api.rename_line(gate["api_url"], gate["api_key"], rec["username"],
                                          pend["username"], line_id=rec.get("line_id", ""),
                                          new_password=pend.get("new_password", ""))
        raise split_subs.Unsupported("بوابات Reseller API خارج هذا النظام — غيّر اسم المستخدم من اللوحة ثم أكّد")
    except xm_web.CaptchaNeeded:
        raise split_subs.Transient("اللوحة تطلب كود تحقّق — افتح صفحة الإنشاء وادخل بوابة «%s» ليُكمَل التغيير" % name)
    except xm_web.EditUnsupported as e:
        raise split_subs.Unsupported(str(e))
    except xm_web.LoginFailed as e:
        raise split_subs.Transient("تعذّر الدخول إلى لوحة «%s»: %s" % (name, e))
    except falcon_api.FalconUnsupported as e:
        raise split_subs.Unsupported(str(e))
    except falcon_api.FalconOffline as e:
        raise split_subs.Transient(str(e))
    except OSError as e:                       # URLError ومهلة الشبكة: اللوحة لم تردّ
        raise split_subs.Transient("تعذّر الوصول إلى لوحة «%s»: %s" % (name, getattr(e, "reason", e)))


def split_find_line(gate, username):
    """الخط كما تُظهره لوحته الآن: {password, exp, line_id} أو {} إن لم يوجد."""
    username = str(username or "").strip()
    if gate.get("mode") == "web":
        rows = web_session(gate).search(username)
    elif gate.get("mode") == "falcon":
        rows = falcon_api.search(gate["api_url"], gate["api_key"], username)
    else:
        rows = []
    r = next((x for x in rows if str(x.get("username", "")).strip() == username), None)
    return {"password": str(r.get("password") or ""), "exp": r.get("exp") or "",
            "line_id": str(r.get("id") or ""), "package": str(r.get("package") or "")} if r else {}


def split_texts(acct, gate, rec):
    """ما يُنسخ للعميل التالي ببيانات الخط الحالية: السطر، ونصّ الشرح إن فعّله المدير
    لهذا العميل (بنفس خانات صفحة الإنشاء: {host} {user} {pass} {guide} {server})."""
    g = with_guide(acct, gate)
    g["host"] = rec.get("host") or gate.get("host", "")
    out = {"line": format_line(g, rec.get("username", ""), rec.get("password", "")), "message": ""}
    text = guide_text_of(acct)
    if text:
        vals = {"host": g["host"], "user": rec.get("username", ""), "pass": rec.get("password", ""),
                "guide": g.get("guide_url", ""), "server": guide_sub(g, g.get("guide_url", ""))}
        out["message"] = re.sub(r"\{(host|user|pass|guide|server)\}", lambda m: vals[m.group(1)], text)
    return out


class _SplitBridge:
    change = staticmethod(split_change)


SPLIT_BRIDGE = _SplitBridge()


def _split_alert(st, acct):
    """(إعداد البريد، مصدره): بريد تنبيه الحساب (إعداد التجديد في مساحته)، وإلا بريد
    المدير — ومصدره "account" أو "admin" أو "" إن لم يُضبط أيّهما."""
    own = renew.normalize_config((acct or {}).get("renew"))["alert"]
    if own.get("host") and own.get("to"):
        return own, "account"
    adm = renew.normalize_config(st.get("renew"))["alert"]
    if adm.get("host") and adm.get("to"):
        return adm, "admin"
    return None, ""


def split_mailer(st, acct):
    """mailer لـ split_subs: (الموضوع، النص) → (نجح؟، الخطأ)؛ None = لا بريد مضبوط."""
    alert, _src = _split_alert(st, acct)
    if not alert:
        return lambda subject, body: (None, "بريد التذكير غير مضبوط — اضبط «بريد التنبيه» في صفحة التجديد")

    def send(subject, body):
        try:
            renew._smtp_send(alert, subject, body)   # خادم البريد نفسه الذي ينبّه بانقطاع مرح
            return True, ""
        except Exception as e:
            return False, str(e)[:200]
    return send


def split_mail_status(st, acct, role):
    alert, src = _split_alert(st, acct)
    if not alert:
        return {"configured": False}
    # بريد المدير لا يُكشف لحساب عميل — يكفيه أن يعرف أن التذكير يصل إلى المدير.
    return {"configured": True, "source": src,
            "to": alert["to"] if (role == "admin" or src == "account") else ""}


def split_page_url():
    return ("https://%s/remaining" % ADMIN_HOST) if ADMIN_HOST else \
        ("https://%s%s/remaining" % (SITE_HOST, ADMIN_PATH))


def split_flush_async(st, acct):
    """يرسل بريد ما جدّ لهذا العميل الآن — في خيطٍ مستقل فلا تنتظر الصفحةُ خادمَ البريد.
    لما يفعله المشغّل بيده («غيّر الآن»، بريدٌ تجريبي نجح)؛ والدورة تكفي ما عداه."""
    def run():
        try:
            split_subs.flush_mail(DATA_DIR, acct["id"], split_mailer(st, acct),
                                  page_url=split_page_url(), title=acct.get("name", ""))
        except Exception:
            pass                               # البريد مساعدٌ لا يُفشل شيئًا؛ والدورة تعيده
    threading.Thread(target=run, daemon=True).start()


def split_tick(now=None):
    """دورةٌ واحدة لكل عميلٍ فُتحت له الميزة: تذكير، ثم تغيير اسم ما حان جزؤه، ثم بريد."""
    st = load_store()
    out = {}
    for a in st["accounts"]:
        if not split_on(a) or not split_subs.has_data(DATA_DIR, a["id"]):
            continue
        gates = {str(g.get("id")): g for g in (a.get("gates") or [])}
        try:
            out[a["id"]] = split_subs.process(DATA_DIR, a["id"], gates, SPLIT_BRIDGE, now=now,
                                              mailer=split_mailer(st, a), page_url=split_page_url(),
                                              title=a.get("name", ""))
        except Exception as e:                  # حسابٌ متعثّر لا يوقف البقية
            out[a["id"]] = {"error": str(e)[:200]}
    return out


def _split_loop():
    while True:
        time.sleep(SPLIT_TICK)
        try:
            split_tick()
        except Exception:
            pass


def start_split_worker():
    threading.Thread(target=_split_loop, daemon=True).start()


# ============================ مسابقة التوقّعات ============================
# الفرز آليٌّ في دورة كل دقيقة: كل مسابقةٍ انتهت مباراتها تُفرز ويُبلَّغ فائزوها على
# واتساب بقناة خدمة سلة نفسها. وأول زائرٍ لصفحة المباراة بعد النهاية يسبق الدورة إن سبقها.
CONTEST_TICK = 60


def cup_match(eid):
    """مباراةٌ من البطولات بمعرّفها من كاش ESPN، أو None."""
    eid = contest.eid_of(eid)
    if not eid:
        return None
    for t in CUPS:
        m = next((m for m in (t._feed.get()[0] or {}).get("matches", []) if m["id"] == eid), None)
        if m:
            return m
    return None


def contest_link(rec):
    mt = rec.get("match") or {}
    return f"https://{SITE_HOST}{contest.cup_path(mt)}/{mt.get('slug') or rec['eid']}#predict"


# خدمة واتساب النظام اللوجستي (whatsapp-reader): جلسة المسابقة فيها، تُربط بـ QR من صفحة المدير.
CONTEST_INBOUND_URL = os.environ.get("CONTEST_INBOUND_URL", "").strip()   # للاختبار؛ وإلا من SITE_HOST
_reader_cache = {"at": 0.0, "d": None}
READER_DIR = os.path.join(BASE_DIR, "whatsapp-reader")
_embed = {"proc": None, "why": "", "started": 0.0}


def contest_inbound_url():
    """أين تمرّر الخدمة رسائل رقم المسابقة: المدمجة من داخل الحاوية، والخارجية بالرابط العام."""
    if CONTEST_INBOUND_URL:
        return CONTEST_INBOUND_URL
    if contest.reader_config(DATA_DIR)["embedded"]:
        return f"http://127.0.0.1:{PORT}/api/contest/wa-inbound"
    return f"https://{SITE_HOST}/api/contest/wa-inbound"


def start_embedded_reader():
    """نسخة whatsapp-reader (خدمة النظام اللوجستي) داخل الحاوية على 127.0.0.1، بسرٍّ مولَّد وجلساتٍ
    في مجلد البيانات الدائم — فربط رقم المسابقة رقمٌ ثم رمز QR، بلا إعداد. تُعاد إن توقّفت. ولا تعمل
    إن ضُبطت خدمةٌ خارجية (WHATSAPP_READER_URL) أو لم تُثبَّت (node ومكتباتها)."""
    import shutil
    import subprocess
    cfg = contest.reader_config(DATA_DIR)
    if not cfg["embedded"]:
        return
    node, server = shutil.which("node"), os.path.join(READER_DIR, "server.js")
    if not node or not os.path.isfile(server) or not os.path.isdir(os.path.join(READER_DIR, "node_modules")):
        _embed["why"] = "خدمة الواتساب غير مثبّتة على هذا الخادم (node ومكتباتها)"
        return
    data = os.path.join(DATA_DIR, "wa-reader")
    os.makedirs(data, exist_ok=True)
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": data, "NODE_ENV": "production",
           "PORT": str(contest.EMBED_PORT), "WHATSAPP_READER_SECRET": cfg["secret"],
           "READER_DATA_DIR": os.path.join(data, "sessions"), "LOG_LEVEL": "warn",
           "READER_DISK_FLOOR_BYTES": str(64 * 1024 * 1024)}

    def loop():
        wait = 5
        while True:
            logf = os.path.join(data, "reader.log")
            try:
                if os.path.getsize(logf) > 2 * 1024 * 1024:
                    os.replace(logf, logf + ".1")
            except OSError:
                pass
            t0 = time.time()
            try:
                with open(logf, "ab") as out:
                    p = subprocess.Popen([node, server], cwd=READER_DIR, env=env, stdout=out, stderr=out,
                                         stdin=subprocess.DEVNULL)
                    _embed.update(proc=p, why="", started=t0)
                    code = p.wait()
                _embed["why"] = f"توقّفت خدمة الواتساب (رمز {code}) — تُعاد تلقائيًّا"
            except Exception as e:                  # لا تُسقط الخادم أبدًا
                _embed["why"] = "تعذّر تشغيل خدمة الواتساب: " + str(e)[:160]
            _embed["proc"] = None
            _reader_cache["d"] = None
            wait = 5 if time.time() - t0 > 300 else min(wait * 2, 300)
            time.sleep(wait)

    threading.Thread(target=loop, daemon=True).start()


def reader_call(method, path, body=None, timeout=15):
    """نداءٌ لخدمة الواتساب بسرّها ← (رمز HTTP أو 0، الرد أو {}، الخطأ)."""
    cfg = contest.reader_config(DATA_DIR)
    if not cfg["url"] or not cfg["secret"]:
        return 0, {}, "not_configured"
    data = json.dumps(body).encode() if body is not None else None
    rq = Request(cfg["url"] + path, data=data, method=method,
                 headers={"X-Reader-Secret": cfg["secret"], "Content-Type": "application/json",
                          "Accept": "application/json"})
    try:
        with urlopen(rq, timeout=timeout) as r:
            return r.getcode(), json.loads(r.read().decode("utf-8", "replace") or "{}"), ""
    except HTTPError as e:
        raw = e.read().decode("utf-8", "replace") if e.fp else ""
        try:
            d = json.loads(raw or "{}")
        except ValueError:
            d = {}
        return e.code, d, f"HTTP {e.code}: {(d.get('error') if isinstance(d, dict) else '') or raw[:160]}"
    except Exception as e:                      # شبكة، شهادة، مهلة
        return 0, {}, str(getattr(e, "reason", e))[:300]


def reader_status(fresh=False):
    """حال جلسة المسابقة في الخدمة ← {configured, ok, status, number, qr, error} — دقيقة في
    الذاكرة لزوّار الموقع، وطازجةٌ لصفحة المدير."""
    now = time.time()
    c = _reader_cache
    if not fresh and c["d"] is not None and now - c["at"] < (60 if c["d"].get("ok") else 20):
        return dict(c["d"])
    code, d, err = reader_call("GET", "/sessions/" + contest.READER_TENANT, timeout=10)
    if err == "not_configured":
        out = {"configured": False, "ok": False, "status": "", "number": "", "qr": None,
               "error": "WHATSAPP_READER_SECRET غير مضبوط مع WHATSAPP_READER_URL"}
    elif code == 0 and contest.reader_config(DATA_DIR)["embedded"] and (
            not _embed["proc"] or time.time() - _embed["started"] < 20):
        out = {"configured": True, "ok": False, "status": "", "number": "", "qr": None,
               "error": _embed["why"] or "خدمة الواتساب تبدأ الآن… أعد المحاولة بعد لحظات"}
    elif code == 200:
        out = {"configured": True, "ok": True, "status": str(d.get("status") or ""),
               "number": re.sub(r"\D", "", str(d.get("number") or "")), "qr": d.get("qr"),
               "version": str(d.get("version") or ""), "error": ""}
    else:
        out = {"configured": True, "ok": False, "status": "", "number": "", "qr": None,
               "error": "الخدمة رفضت السر (403) — طابِق WHATSAPP_READER_SECRET" if code == 403 else err}
    c.update(at=now, d=out)
    return dict(out)


def contest_wa_number(st=None):
    """الرقم الذي تُرسل إليه رسائل التوقّع: رقم جلسة المسابقة وهي متصلة، وإلا لا تسجيل."""
    r = reader_status()
    return r["number"] if r.get("status") == "connected" else ""


def reader_send(to, text):
    """رسالةٌ من رقم المسابقة ← {ok, error}."""
    code, d, err = reader_call("POST", f"/sessions/{contest.READER_TENANT}/send", {"to": to, "body": text})
    if code == 200:
        return {"ok": True}
    return {"ok": False, "error": {"not_connected": "رقم المسابقة غير مربوط", "not_on_whatsapp": "الرقم ليس على واتساب",
                                   "no_session": "رقم المسابقة غير مربوط"}.get(d.get("error"), err or "تعذّر الإرسال")}


def contest_notify(rec):
    """رسائل الفرز: للفائزين (إن فُعّل التبليغ) ولرقم المدير — من رقم المسابقة، وتُسجَّل نتيجة كلٍّ منها.
    ثم هدية الفائز إن اختارها المدير: اشتراكه وطريقة تثبيته بعد رسالة التهنئة (انظر contest_deliver)."""
    try:
        out = []
        for msg in contest.messages(rec, contest.load_settings(DATA_DIR), contest_link(rec)):
            r = reader_send(msg["to"], msg["text"])
            out.append({"to": msg["to"], "kind": msg["kind"], "n": msg.get("n"), "ok": bool(r.get("ok")),
                        "dry": False, "error": str(r.get("error") or "")[:200]})
        if out:
            contest.mark_sent(DATA_DIR, rec["eid"], out)
    except Exception as e:                  # التبليغ لا يُسقط الفرز؛ ويُعاد من صفحة المدير
        out = [{"ok": False, "error": str(e)[:200]}]
    if contest.gift_of(rec):
        try:
            contest_deliver(rec["eid"])
        except Exception:
            pass                            # يُعاد من صفحة المدير («أرسل الهدية»)، ولا يُنشأ اشتراكٌ مرتين
    return out


# ---------- هدية الفائز: اشتراكٌ يُنشأ له بنظام الإنشاء نفسه ويُرسل على رقمه ----------
def gift_targets(st=None):
    """الحسابات وبواباتها لاختيار الهدية في صفحة المسابقة — بلا أسرار؛ وsplit: تُجزّأ باقاتها (١٥ شهرًا
    يُعطى منها ١٢ مثلًا) إن فُتحت الاشتراكات المجزّأة للحساب وكانت البوابة مرح أو كاسبر أو فالكون."""
    st = st or load_store()
    out = []
    for a in st["accounts"]:
        gates = [{"id": g["id"], "name": g.get("name", ""), "mode": g.get("mode", ""),
                  "split": split_on(a) and split_gate_ok(g)} for g in a.get("gates") or []]
        if gates:
            out.append({"id": a["id"], "name": a.get("name", ""), "split": split_on(a), "gates": gates})
    return out


def gift_gate(st, account_id, gate_id):
    """(الحساب، البوابة برابط شرحها أو رابط الحساب) — أو (…، None)."""
    acct = _find_account(st, account_id)
    gate = find_gate(acct, gate_id) if acct else None
    if gate:
        gate = with_guide(acct, gate)
    return acct, gate


def gift_packages(acct, gate):
    """باقات البوابة للهدية: {id, name, months, split} — split: يُعطى منها جزء (باقة ١٥ شهرًا)."""
    return [{"id": p["id"], "name": p.get("name", ""), "months": split_base_months(p) or 0,
             "split": bool(split_on(acct) and split_gate_ok(gate) and split_package_ok(p))}
            for p in get_packages(gate)]


def gift_error(e, acct, gate):
    """سبب فشل الإنشاء على اللوحة بالعربية."""
    name, who = (gate or {}).get("name", ""), (acct or {}).get("name", "")
    if isinstance(e, xm_web.CaptchaNeeded):
        return "اللوحة تطلب كود تحقّق — ادخل بوابة «%s» من صفحة الإنشاء بحساب «%s» ثم أعد الإرسال" % (name, who)
    if isinstance(e, xm_web.LoginFailed):
        return "تعذّر الدخول إلى لوحة «%s»: %s" % (name, e)
    return str(e)[:300] or "تعذّر الإنشاء"


def gift_create(acct, gate, spec, entry, cache):
    """ينشئ اشتراك الهدية لفائزٍ كما تنشئه صفحة الإنشاء: الباقة كاملة، أو جزءٌ منها بنظام الاشتراكات
    المجزّأة (يُتابَع حتى يتغيّر اسم المستخدم عند انتهائه) ← بيانات الاشتراك التي تُدوَّن للفائز."""
    if not acct or not gate:
        raise RuntimeError("حساب الهدية أو بوابتها لم يعد موجودًا — اختر الهدية من جديد")
    if not cache:
        cache.append(get_packages(gate))
    pkg = next((p for p in cache[0] if str(p["id"]) == str(spec.get("package_id"))), None)
    if not pkg:
        raise RuntimeError("باقة الهدية لم تعد في لوحة «%s» — اختر الهدية من جديد" % gate.get("name", ""))
    months = int(spec.get("months") or 0)
    if months:
        why = split_create_error(acct, gate, pkg, months)
        if why:
            raise RuntimeError(why)
    r = create_line(gate, pkg)
    host = (re.search(r"Host\s+(\S+)", r.get("line", "")) or [None, ""])[1] or gate.get("host", "")
    try:                                      # ملف الإكسل للبوابة، كالإنشاء من الصفحة
        users_export.merge(DATA_DIR, acct["id"], gate["id"], gate.get("name"), [r], gate.get("host", ""))
    except Exception:
        pass
    guide = gate.get("guide_url", "")
    info = {"username": r["username"], "password": r["password"], "host": host, "line": r.get("line", ""),
            "exp": r.get("exp", ""), "package": pkg.get("name", ""), "months": months,
            "label": spec.get("label") or pkg.get("name", ""), "account_id": acct["id"], "account": acct.get("name", ""),
            "gate_id": gate["id"], "gate": gate.get("name", ""), "guide": guide, "server": guide_sub(gate, guide)}
    if months:
        sp = split_register_created(acct, gate, pkg, months, [r],
                                    customer=f"فائز المسابقة: {entry.get('name', '')} {entry.get('phone', '')}".strip())
        info["split"] = sp[0] if sp else {}
    return info


def gift_message(acct, g, rec):
    """رسالة الهدية للفائز: رأسٌ بالمسابقة ومدة اشتراكه، ثم نصّ الشرح نفسه الذي يُنسخ للعملاء (نصّ الحساب أو
    الافتراضي «📲 طريقة التثبيت والتفعيل») ببيانات اشتراكه."""
    mt = rec.get("match") or {}
    head = f"🎁 هديتك في مسابقة سمارت سوق ({mt.get('home', '')} × {mt.get('away', '')})"
    dur = int(g.get("months") or 0)
    head += f"\nالاشتراك: {split_subs.months_ar(dur)}" if dur else f"\nالاشتراك: {g.get('label') or g.get('package', '')}"
    text = (acct or {}).get("guide_text") or DEFAULT_GUIDE_TEXT
    vals = {"host": g.get("host", ""), "user": g.get("username", ""), "pass": g.get("password", ""),
            "guide": g.get("guide") or f"https://{SITE_HOST}/", "server": g.get("server", "")}
    return head + "\n\n" + re.sub(r"\{(host|user|pass|guide|server)\}", lambda m: vals[m.group(1)], text)


def contest_deliver(eid, force=False, only=None, resend=False):
    """هدية المسابقة لفائزيها ← [نتيجة لكل فائز]. لكلٍّ منهم اشتراكٌ يُنشأ **مرةً واحدة** (يُحجز قبل لمس
    اللوحة: contest.gift_claim) ويُدوَّن له، ثم رسالةٌ ببياناته وطريقة التثبيت على رقمه من رقم المسابقة.
    ما أُنشئ لا يُنشأ ثانيةً: تُرسل رسالته إن لم تصل (أو resend). والفاشل لا يُعاد إلا بيد المدير (force).
    only: فائزٌ واحد برقم توقّعه."""
    rec = contest.load(DATA_DIR, eid)
    spec = contest.gift_of(rec)
    if not rec or not rec.get("draw") or not spec:
        return []
    acct, gate = gift_gate(load_store(), spec["account_id"], spec["gate_id"])
    by = {e["n"]: e for e in rec["entries"]}
    out, cache = [], []
    for n in contest.winners_n(rec):
        if only is not None and str(n) != str(only):
            continue
        e = by[n]
        state, g = contest.gift_claim(DATA_DIR, eid, n, force=force)
        row = {"n": n, "to": e["phone"], "name": e["name"]}
        if state in ("busy", "failed"):
            out.append(dict(row, ok=False, error="يُنشأ اشتراكه الآن" if state == "busy" else g.get("error", "")))
            continue
        if state == "go":
            try:
                info = gift_create(acct, gate, spec, e, cache)
            except Exception as ex:
                err = gift_error(ex, acct, gate)
                contest.gift_fail(DATA_DIR, eid, n, err)
                out.append(dict(row, ok=False, error=err))
                continue
            g = contest.gift_done(DATA_DIR, eid, n, info) or dict(info)
        elif (g.get("sent") or {}).get("ok") and not resend:
            out.append(dict(row, ok=True, already=True, username=g.get("username", "")))
            continue
        r = reader_send(e["phone"], gift_message(acct, g, rec))
        contest.gift_sent(DATA_DIR, eid, n, r.get("ok"), r.get("error", ""))
        out.append(dict(row, ok=bool(r.get("ok")), created=state == "go", username=g.get("username", ""),
                        error="" if r.get("ok") else "أُنشئ الاشتراك وتعذّرت رسالته: " + str(r.get("error") or "")))
    return out


def gift_spec(g):
    """هدية الفائز كما اختارها المدير ({account_id, gate_id, package_id, months}) بعد التحقّق منها على اللوحة:
    الباقة موجودة، والجزء صالح بقواعد التجزئة نفسها ← (الهدية، 200، "") أو (None، رمز HTTP، السبب)."""
    acct, gate = gift_gate(load_store(), g.get("account_id"), g.get("gate_id"))
    if not gate:
        return None, 400, "اختر الحساب والبوابة"
    try:
        pkgs = get_packages(gate)
    except Exception as e:
        return None, 502, gift_error(e, acct, gate)
    pkg = next((p for p in pkgs if str(p["id"]) == str(g.get("package_id"))), None)
    if not pkg:
        return None, 400, "اختر الباقة"
    months = split_subs.parse_months(g.get("months") or 0)
    if months is None:
        return None, 400, "مدة الهدية بالأشهر الكاملة"
    if months:
        why = split_create_error(acct, gate, pkg, months)
        if why:
            return None, 400, why
    label = ("%s من %s" % (split_subs.months_ar(months), pkg.get("name", ""))) if months else pkg.get("name", "")
    return ({"account_id": acct["id"], "account": acct.get("name", ""), "gate_id": gate["id"],
             "gate": gate.get("name", ""), "package_id": str(pkg["id"]), "package": pkg.get("name", ""),
             "months": months, "label": label}, 200, "")


CHANNEL_VIDEO_MAX = 30 * 1024 * 1024        # فيديو منشور القناة (تقبل الخدمة حتى 32 ميغابايت)


def contest_channel(rec, text, video="", mime=""):
    """تهنئة الفائزين في قناة واتساب المربوطة (صفحة المحتوى) من رقم المسابقة، مع فيديو الفرز إن أُرفق
    (base64) ← {ok, error, channel}. وتُحفظ نتيجته على المسابقة."""
    ch = content.channel(DATA_DIR)
    text = str(text or "").strip()[:4000]
    if not ch["jid"]:
        return {"ok": False, "error": "لا قناة واتساب مربوطة — اربطها من صفحة المحتوى («قناة واتساب») فإليها يُنشر"}
    if ch["role"] and ch["role"] not in ("OWNER", "ADMIN"):
        return {"ok": False, "error": "رقم المسابقة ليس مشرفًا في قناة «%s» — اجعله مشرفًا فيها ثم أعد" % ch["name"]}
    if not text:
        return {"ok": False, "error": "اكتب نصّ المنشور"}
    body = {"to": ch["jid"], "body": text}
    if video:
        mime = mime if re.fullmatch(r"video/(mp4|webm)", str(mime or "")) else "video/mp4"
        body.update(media_base64=video, media_mime=mime, media_filename="draw." + mime.split("/")[1])
    code, d, err = reader_call("POST", f"/sessions/{contest.READER_TENANT}/send", body, timeout=240)
    if code == 200:
        res = {"ok": True, "error": ""}
    else:
        e = str(d.get("error") or "") if isinstance(d, dict) else ""
        res = {"ok": False, "error": {"media_invalid": "الفيديو أكبر مما تقبله خدمة الواتساب",
                                      "not_connected": "رقم المسابقة غير مربوط",
                                      "no_session": "رقم المسابقة غير مربوط"}.get(e) or _reader_error({"error": err})}
    contest.log_post(DATA_DIR, rec["eid"], {"ok": res["ok"], "error": res["error"][:200], "video": bool(video),
                                            "channel": ch["name"]})
    return dict(res, channel=ch["name"])


def store_products(st, fresh=False):
    """منتجات المتجر لاختيار الجائزة: بالرمز الإداري إن وُجد، وإلا الواجهة العامة ومعها باقات الدليل."""
    ids = [p["id"] for b in tournament._catalog().values() for p in b.get("plans", [])]
    return store_sitemap.products(renew_salla_token(st), ids, fresh=fresh)


def contest_tick(now=None):
    """دورةٌ واحدة ← معرّفات ما فُرز فيها."""
    ids = contest.waiting(DATA_DIR)
    if not ids:
        return []                           # لا مسابقة تنتظر: لا نداء لـ ESPN
    ms = {m["id"]: m for m in cup_matches()[0]}
    done = []
    for eid in ids:
        rec, drawn = contest.settle(DATA_DIR, eid, ms.get(eid), now)
        if drawn:
            done.append(eid)
            contest_notify(rec)
    return done


def _contest_loop():
    while True:
        time.sleep(CONTEST_TICK)
        try:
            contest_tick()
        except Exception:
            pass


def start_contest_worker():
    threading.Thread(target=_contest_loop, daemon=True).start()


CONTENT_OFF = os.environ.get("XM_DISABLE_CONTENT") == "1"   # المتجر يخدم المحتوى بنفسه: لا فهارس في الذاكرة ولا صفحات محتوى عامة هنا
CONTENT_TICK = 600                  # كل عشر دقائق: أيّ سيرفرٍ له رابط M3U مرّ يومٌ على محتواه يُسحب


def reports_page_url():
    return ("https://%s/reports" % ADMIN_HOST) if ADMIN_HOST else \
        ("https://%s%s/reports" % (SITE_HOST, ADMIN_PATH))


def report_scope(role, acct):
    """سيرفرات من يرى البلاغات ← None للكل (المدير، وموظفٌ بلا سيرفراتٍ مختارة)، أو مجموعة مفاتيحها."""
    if role == "admin" or not acct or not acct.get("reports_servers"):
        return None
    return set(acct["reports_servers"])


def _covers(a, key):
    return not a.get("reports_servers") or key in a["reports_servers"]


def report_recipients(r=None, st=None):
    """من يصله تنبيه البلاغ ← [(الاسم، الرقم)]: كل موظفٍ فُتحت له البلاغات وسيرفرُ البلاغ من سيرفراته، وله رقمٌ لم يوقف
    تنبيهه — ورقم المدير إن حفظه (يصله كل سيرفر)."""
    if st is None:                  # من خيط التنبيه: القراءة تحت القفل كغيرها (load_store قد يكتب ترقيةً)
        with _lock:
            st = load_store()
    key = (r or {}).get("server", "")
    out = [(a.get("name", ""), a["reports_wa"], a.get("reports_lang") or "ar") for a in st["accounts"]
           if a.get("reports") and a.get("reports_wa") and a.get("reports_alert") is not False and (not key or _covers(a, key))]
    adm = reports.settings(DATA_DIR)
    if adm["wa"] and adm["on"]:
        out.append(("المدير", adm["wa"], adm.get("lang") or "ar"))
    return out


def server_names_en():
    """السيرفر ← اسمه بالإنجليزية (كصفحة المحتوى الإنجليزية) — لصفحة البلاغات بالإنجليزية."""
    return {x["key"]: content.en_name(x) for x in content.servers(DATA_DIR)}


def team_view(st, lead):
    """فريق المشرف لصفحته: أعضاؤه بأرقامهم وسيرفراتهم، وما يختار منه لهم (سيرفراته، أو كلها)."""
    names, en = {x["key"]: x["name"] for x in content.servers(DATA_DIR)}, server_names_en()
    scope = lead.get("reports_servers") or list(names)
    return {"members": [{"id": a["id"], "name": a.get("name", ""), "user": a.get("user", ""), "wa": a.get("reports_wa", ""),
                         "servers": a.get("reports_servers") or []}
                        for a in st["accounts"] if a.get("lead_id") == lead["id"]],
            "servers": [{"key": k, "name": names.get(k, k), "en": en.get(k, k)} for k in scope]}


def report_alert_state(role, acct, st):
    """بطاقة «تنبيه واتساب» في صفحة البلاغات: رقمي وحاله، ومن أين يُرسل — وللمدير من يصله."""
    mine = reports.settings(DATA_DIR) if role == "admin" else \
        {"wa": acct.get("reports_wa", ""), "on": acct.get("reports_alert") is not False, "lang": acct.get("reports_lang", "")}
    r = reader_status()
    on = r.get("status") == "connected"
    out = {"mine": mine, "from": r.get("number", "") if on else "",
           "from_error": "" if on else "رقم المسابقة غير مربوط — يُربط من صفحة المسابقة، ومنه تُرسل التنبيهات"}
    names, en = {x["key"]: x["name"] for x in content.servers(DATA_DIR)}, server_names_en()
    if role == "admin":
        staff = [a for a in st["accounts"] if a.get("reports")]
        leads = {a["id"]: a.get("name", "") for a in staff if a.get("reports_lead")}
        person = lambda a: {"name": a.get("name", ""), "wa": a.get("reports_wa", ""),  # noqa: E731
                            "on": a.get("reports_alert") is not False, "all": not a.get("reports_servers"),
                            "lead": bool(a.get("reports_lead")), "of": leads.get(a.get("lead_id"), "")}
        out["staff"] = [dict(person(a), servers=[names.get(k, k) for k in a.get("reports_servers") or []]) for a in staff]
        # لكل سيرفرٍ له محتوى (أو اختير لأحد) من يتابعه — وما لا أحد له تصل بلاغاته المدير وحده
        live = {x["key"] for x in content.brief(DATA_DIR, wait=False)["servers"]} \
            | {k for a in staff for k in a.get("reports_servers") or []}
        out["team"] = [{"key": k, "name": n, "en": en.get(k, k), "people": [person(a) for a in staff if _covers(a, k)]}
                       for k, n in names.items() if k in live]
    else:
        out["servers"] = [names.get(k, k) for k in acct.get("reports_servers") or []]   # الفارغة = كلها
        out["servers_en"] = [en.get(k, k) for k in acct.get("reports_servers") or []]
    return out


def start_reports():
    """تنبيه واتساب بكل بلاغ: من رقم المسابقة، إلى الموظفين ورقم المدير."""
    reports.sender = reader_send
    reports.recipients = report_recipients


def content_page_url():
    return ("https://%s/content" % ADMIN_HOST) if ADMIN_HOST else \
        ("https://%s%s/content" % (SITE_HOST, ADMIN_PATH))


def content_alert_to(st=None):
    """لمن يصل تنبيه الكبار ← (البريد، رقم واتساب، حفظه المدير؟): ما حفظه في صفحة المحتوى (والفارغ لا
    يُرسل إليه)، وإلا «يُرسَل إلى» من بريد التنبيه (صفحة التجديد) ورقمه في صفحة المسابقة."""
    own = content.alert_to(DATA_DIR)
    if own is not None:
        return own["mail"], own["wa"], True
    st = st or load_store()
    return st["renew"]["alert"].get("to", ""), contest.load_settings(DATA_DIR).get("admin_phone", ""), False


def content_alert_info():
    """لصفحة المحتوى: لمن يصل التنبيه، وهل يُرسل — خادم البريد مضبوط؟ ورقم المسابقة مربوط (ومنه يُرسل)؟"""
    st = load_store()
    mail, wa, saved = content_alert_to(st)
    r = reader_status()
    return {"mail": mail, "wa": wa, "saved": saved, "smtp": bool(st["renew"]["alert"].get("host")),
            "wa_from": r.get("number", "") if r.get("status") == "connected" else ""}


def content_send(subject, body):
    """تنبيه المدير من صفحة المحتوى ← {mail, wa} بنتيجة كلٍّ منهما: البريد من خادم «بريد التنبيه»
    (صفحة التجديد)، وواتساب من رقم المسابقة المربوط."""
    st = load_store()
    mail, wa, _saved = content_alert_to(st)
    body += "\n\nصفحة المحتوى: " + content_page_url()
    alert = st["renew"]["alert"]
    if not mail:
        out = {"mail": {"ok": False, "error": "لا بريد للتنبيه"}}
    elif not alert.get("host"):
        out = {"mail": {"ok": False, "to": mail, "error": "خادم البريد غير مضبوط — اضبط «بريد التنبيه» في صفحة التجديد"}}
    else:
        try:
            renew._smtp_send(dict(alert, to=mail), subject, body)
            out = {"mail": {"ok": True, "to": mail}}
        except Exception as e:
            out = {"mail": {"ok": False, "to": mail, "error": (split_subs.mail_hint(e) or str(e))[:300]}}
    if not wa:
        out["wa"] = {"ok": False, "error": "لا رقم واتساب للتنبيه"}
    else:
        r = reader_send(wa, f"*{subject}*\n\n{body}")
        err = "" if r.get("ok") else str(r.get("error") or "")
        rs = reader_status() if err else {}
        if err and not rs.get("ok") and rs.get("error"):   # الخدمة نفسها لا تُجيب: سببها بالعربية لا خطأ الشبكة
            err = rs["error"]
        out["wa"] = {"ok": bool(r.get("ok")), "to": wa, "error": err[:200]}
    return out


def seo_notify_mail(subject, body):
    """بريد نتيجة النشر الآلي للمدير (البريد فقط، من خادم «بريد التنبيه») ← {ok، to، error}."""
    st = load_store()
    mail, _wa, _saved = content_alert_to(st)
    alert = st["renew"]["alert"]
    if not mail:
        return {"ok": False, "error": "لا بريد للتنبيه — اضبطه في صفحة المحتوى أو «بريد التنبيه»"}
    if not alert.get("host"):
        return {"ok": False, "to": mail, "error": "خادم البريد غير مضبوط — اضبط «بريد التنبيه» في صفحة التجديد"}
    try:
        renew._smtp_send(dict(alert, to=mail), subject, body + "\n\nصفحة المحتوى: " + content_page_url())
        return {"ok": True, "to": mail}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "to": mail, "error": (split_subs.mail_hint(e) or str(e))[:300]}


def _reader_error(r):
    """سبب فشل إرسالٍ من رقم المسابقة بالعربية: وإن كانت الخدمة نفسها لا تُجيب فسببها لا خطأ الشبكة."""
    err = str(r.get("error") or "تعذّر الإرسال")
    rs = reader_status()
    return rs["error"] if not rs.get("ok") and rs.get("error") else err


def content_channel_send(jid, text):
    """منشور «أضيف مؤخرًا» في قناة واتساب من رقم المسابقة (مشرفٌ فيها) ← {ok, error}."""
    r = reader_send(jid, text)
    return {"ok": True} if r.get("ok") else {"ok": False, "error": _reader_error(r)[:200]}


def content_channel_lookup(ref):
    """قناة واتساب من رابطها أو معرّفها (‏content.channel_ref) يسأل عنها رقم المسابقة ← {ok, jid, name, role, subs,
    invite} أو {ok: False, error}. وخدمةٌ بلا البحث عن القنوات (أقدم من إضافته) تقبل المعرّف كما هو بلا تحقّق."""
    kind, val = ref
    code, d, err = reader_call("GET", f"/sessions/{contest.READER_TENANT}/newsletter?" + urlencode({kind: val}), timeout=25)
    e = str(d.get("error") or "") if isinstance(d, dict) else ""
    if code == 200 and isinstance(d, dict) and content._JID.fullmatch(str(d.get("id") or "")):
        return {"ok": True, "jid": d["id"], "name": str(d.get("name") or ""), "role": str(d.get("role") or "").upper(),
                "subs": d.get("subscribers") or 0, "invite": str(d.get("invite") or (val if kind == "invite" else ""))}
    if err == "not_configured" or e in ("no_session", "not_connected"):
        return {"ok": False, "error": "رقم المسابقة غير مربوط الآن — اربطه من صفحة المسابقة، فمنه يُنشر في القناة"}
    if e in ("channel_not_found", "invalid"):
        return {"ok": False, "error": "لم تُعرف القناة — انسخ رابطها من واتساب: القناة ← مشاركة ← نسخ الرابط"}
    if code == 404:                             # خدمةٌ أقدم من البحث عن القنوات
        if kind == "jid":
            return {"ok": True, "jid": val, "name": "", "role": "", "subs": 0, "invite": ""}
        return {"ok": False, "error": "خدمة الواتساب لا تعرف قنوات واتساب (نسخةٌ أقدم) — الصق معرّف القناة (…@newsletter) بدل رابطها"}
    detail = str(d.get("detail") or "") if isinstance(d, dict) and e == "lookup_failed" else err
    return {"ok": False, "error": ("تعذّر الوصول إلى القناة: " + detail if detail else "تعذّر الوصول إلى القناة")[:200]}


def content_channel_save(body):
    """قناة واتساب من صفحة المحتوى: رابطها (ويُسأل عنه رقم المسابقة إن تغيّر أو طُلب التحقّق)، والسيرفرات في منشورها،
    وساعته، وتفعيله ← رسالة الخطأ أو "". والرابط الفارغ يفصل القناة."""
    link = str(body.get("link") or "").strip()
    cur = content.channel(DATA_DIR)
    keys = {s["key"] for s in content.servers(DATA_DIR)}
    pick = body.get("servers")
    if pick is not None and (not isinstance(pick, list) or any(not isinstance(k, str) or k not in keys for k in pick)):
        return "اختر السيرفرات من القائمة"
    try:
        hour = int(body.get("hour", cur["hour"]))
    except (TypeError, ValueError):
        hour = -1
    if not 0 <= hour <= 23:
        return "اختر ساعة المنشور"
    servers = list(pick if pick is not None else cur["servers"])
    on = bool(body.get("on"))
    if not link:
        content.save_channel(DATA_DIR, jid="", name="", invite="", role="", subs=0, on=False, servers=servers, hour=hour)
        return ""
    ref = content.channel_ref(link)
    if not ref:
        return "الصق رابط القناة كما تنسخه من واتساب: https://whatsapp.com/channel/…"
    if on and not servers:
        return "اختر سيرفرًا واحدًا على الأقل لمنشور القناة"
    same = (ref[0] == "jid" and ref[1] == cur["jid"]) or (ref[0] == "invite" and ref[1] == cur["invite"] and cur["jid"])
    if not same or body.get("verify"):
        ch = content_channel_lookup(ref)
        if not ch["ok"]:
            return ch["error"]
        content.link_channel(DATA_DIR, ch["jid"], ch["name"], ch["invite"], ch["role"], ch["subs"])
    content.save_channel(DATA_DIR, on=on, servers=servers, hour=hour)
    return ""


def content_state():
    """صفحة المحتوى للمدير: السيرفرات وقناة واتساب وتنبيه الكبار، وبطاقة أعداد المحتوى في منتجات المتجر."""
    return dict(content.admin_state(DATA_DIR), store=store_sync.state(DATA_DIR))


def content_store_token():
    """توكن إدارة سلة من إعداد الخدمة (أو ‏SALLA_ADMIN_TOKEN) — لأعداد المحتوى في المتجر إن لم يُربط لها تطبيق."""
    return renew_salla_token(load_store()) or store_sitemap.TOKEN


def _content_loop():
    time.sleep(60)                  # بعد الإقلاع بدقيقة، لا معه
    while True:
        try:
            content.tick(DATA_DIR)
        except Exception:
            pass
        try:
            content.channel_tick(DATA_DIR)  # منشور «أضيف مؤخرًا» في قناة واتساب إن حانت ساعته — بعد السحب، فيضمّ ما جدّ فيه
        except Exception:
            pass
        try:
            store_sync.tick(DATA_DIR)       # أعداد المحتوى في وصف منتجات المتجر — بعد السحب، فتُكتب أعداده الجديدة
        except Exception:
            pass
        seo_build.tick(DATA_DIR)            # طبقة الكيانات (‏seo.sqlite): تُبنى إن تغيّر فهرسٌ — ولا ترفع شيئًا
        seo_sources.tick(DATA_DIR)          # الإثراء من Xtream وTMDB: دفعةٌ داخل النافذة الليلية وحدها
        time.sleep(CONTENT_TICK)


def start_content_worker():
    content.notifier = content_send         # ما جدّ للكبار في ملف سيرفر: بالبريد وواتساب
    content.alert_info = content_alert_info
    content.channel_sender = content_channel_send   # منشور القناة: من رقم المسابقة
    store_sync.notifier = content_send      # منتجٌ لم تُكتب أعداده وحده، أو رمز سلة لم يُجدَّد: بالبريد وواتساب
    store_sync.fallback_token = content_store_token
    content.warm(DATA_DIR)                  # عروض السيرفرات تُبنى الآن في الخلفية، فلا ينتظرها بعد النشر أول زائرٍ ولا صفحة المدير
    threading.Thread(target=_content_loop, daemon=True).start()


# ---------------- وضع سطر الأوامر ----------------
def pick_account():
    accts = load_store()["accounts"]
    if not accts:
        sys.exit("لا توجد حسابات. شغّل الصفحة وأضف الحسابات من صفحة الحسابات أولاً.")
    if len(accts) == 1:
        return accts[0]
    for i, a in enumerate(accts, 1):
        print(f"{i}) {a['name']}")
    return accts[int(input("\nرقم الحساب: ").strip()) - 1]


def cli():
    acct = pick_account()
    gates = acct.get("gates", [])
    if not gates:
        sys.exit("لا توجد بوابات في هذا الحساب.")
    if len(gates) == 1:
        gate = gates[0]
    else:
        for i, g in enumerate(gates, 1):
            print(f"{i}) {g['name']}  —  {g['host']}")
        gate = gates[int(input("\nرقم البوابة: ").strip()) - 1]
    pkgs = get_packages(gate)
    if not pkgs:
        print("لا توجد باقات. شغّل: python xm_lines.py debug")
        return
    for i, p in enumerate(pkgs, 1):
        print(f"{i}) {p['name']}  —  {len(p['bouquets'])} بوكيه")
    n = int(input("\nرقم الباقة: ").strip())
    count = int((input("عدد اليوزرات [1]: ").strip() or "1"))
    for _ in range(count):
        print(create_line(gate, pkgs[n - 1])["line"])
    print(f"\n✓ تم الحفظ في {TXT_FILE}")


# ---------------- وضع الصفحة ----------------
class Handler(BaseHTTPRequestHandler):
    # يُعاد ضبطها من `_bind_host()` مع كل طلب؛ وهذه قيمها قبله.
    P = ADMIN_PATH
    on_tool_host = False
    off_site = False
    _inject = False                 # صفحةٌ عامة: يُحقن فيها سكربت العدّاد وما رُبط (analytics.head)

    def _send(self, code, obj=None, ctype="application/json; charset=utf-8", raw=None, extra=None):
        body = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode()
        if self._inject and code == 200 and ctype.startswith("text/html"):
            body = analytics.inject(body, DATA_DIR)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        extra = extra or {}
        # الافتراضي no-store، ما لم يمرّر النداء Cache-Control خاصًّا به.
        # (كان يُرسل دائمًا فتخرج ترويستان متعارضتان على الملفات الثابتة.)
        if not any(k.lower() == "cache-control" for k in extra):
            self.send_header("Cache-Control", "no-store")
        for k, v in extra.items():
            self.send_header(k, v)
        for k, v in self._ext_cors().items():          # إضافة المتصفّح تنادي /api/renew من أصلها chrome-extension://
            if k not in extra:
                self.send_header(k, v)
        self.end_headers()
        if not getattr(self, "_head_only", False):
            self.wfile.write(body)

    def _page(self, name, cache=None):
        with open(os.path.join(BASE_DIR, name), "rb") as f:
            self._send(200, raw=f.read(), ctype="text/html; charset=utf-8",
                       extra={"Cache-Control": cache} if cache else None)

    def _redirect(self, to, code=302):
        self._send(code, raw=b"", ctype="text/plain", extra={"Location": to})

    def _body(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def _q(self, name):
        from urllib.parse import parse_qs, urlparse
        return (parse_qs(urlparse(self.path).query).get(name, [""]) or [""])[0]

    def log_message(self, *a):
        pass

    def _cookie(self, name):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return ""

    def _secure(self):
        return self.headers.get("X-Forwarded-Proto", "").lower() == "https"

    def _set_cookie(self, tok, clear=False):
        c = f"xm_session={tok}; Path={self.P or '/'}; HttpOnly; SameSite=Lax"
        c += "; Max-Age=0" if clear else f"; Max-Age={SESSION_TTL}"
        if self._secure():
            c += "; Secure"
        return {"Set-Cookie": c}

    def _who(self, st):
        """('admin', None) أو ('account', acct) أو (None, None) بدون إرسال رد."""
        tok = self._cookie("xm_session")
        ses = _sessions.get(tok)
        if ses and ses["exp"] > time.time():
            if ses["role"] == "admin":
                return "admin", None
            a = next((a for a in st["accounts"] if a["user"] == ses["user"]), None)
            if a:
                return "account", a
            _sessions.pop(tok, None)
        # دعم Basic Auth للأدوات مثل curl
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                u, _, p = base64.b64decode(h[6:]).decode("utf-8", "replace").partition(":")
                return self._login(st, u, p)
            except Exception:
                pass
        return None, None

    @staticmethod
    def _login(st, u, p):
        if u == ADMIN_USER and ((ADMIN_ENV_PW and hmac.compare_digest(p, ADMIN_ENV_PW)) or check_pw(p, st["admin"])):
            return "admin", None
        for a in st["accounts"]:
            if not hmac.compare_digest(u, a.get("user", "")):
                continue
            stored = a.get("password")
            ok = check_pw(p, stored) if _is_hash(stored) else hmac.compare_digest(p, str(stored or ""))
            if ok:
                return "account", a
        return None, None

    def _deny(self, path):
        """`path` داخلي (بلا بادئة) — فردّ الـ API 401 لا تحويلًا إلى صفحة."""
        if path.startswith("/api/"):
            self._send(401, {"error": "سجّل الدخول أولاً", "login": True})
        else:
            self._redirect(self._url("/login"))

    # ---------- النطاق الذي وصل عليه الطلب ----------
    @staticmethod
    def _bare_host(h):
        """اسم النطاق وحده: بلا منفذ ولا أقواس IPv6 ولا قائمة وكلاء."""
        h = (h or "").split(",")[0].strip().lower()
        if h.startswith("["):                        # IPv6: [::1]:8080
            return h.partition("]")[0][1:]
        return h.partition(":")[0]

    def _bind_host(self):
        """يحدّد من النطاق أين تُقدَّم الأداة: من الجذر، أم تحت /admin، أم لا تُقدَّم."""
        host = self._bare_host(self.headers.get("X-Forwarded-Host") or self.headers.get("Host"))
        self.on_tool_host = bool(ADMIN_HOST) and host == ADMIN_HOST
        self.off_site = bool(ADMIN_HOST) and host == SITE_HOST   # الموقع العام: لا أداة عليه
        self.P = "" if self.on_tool_host else ADMIN_PATH
        # الدليل العام أُوقف (guide_pages.retired_route): على نطاقه وأسمائه البديلة (guide.…)، لا على نطاق الأداة ولا محليًا.
        self.retired = (guide_pages.RETIRED and not self.on_tool_host
                        and (host == SITE_HOST or host.startswith("guide.")))

    def _retired(self, path, qs, method):
        """الدليل الموقوف: 301 إلى المتجر، أو 410، أو robots بلا خرائط ← True إن أُجيب الطلب (وإلا يكمل كما كان)."""
        if not self.retired or (not self.off_site and (path == ADMIN_PATH or path.startswith(ADMIN_PATH + "/"))):
            return False
        r = guide_pages.retired_route(path, method)
        if r is None:
            return False
        if r == "robots":
            self._send(200, raw=b"User-agent: *\nAllow: /\n", ctype="text/plain; charset=utf-8",
                       extra={"Cache-Control": "public, max-age=3600"})
        elif r[0] == 301:
            self._send(301, raw=b"", ctype="text/plain",
                       extra={"Location": guide_pages.RETIRED_STORE + r[1] + qs, "Cache-Control": "public, max-age=86400"})
        else:
            self._send(410, raw=b"Gone", ctype="text/plain; charset=utf-8",
                       extra={"Cache-Control": "public, max-age=3600", "X-Robots-Tag": "noindex"})
        return True

    def _url(self, sub="/"):
        """عنوان صفحة من الأداة كما يراه المتصفح على هذا النطاق."""
        return (self.P + sub) if sub != "/" else (self.P or "/")

    def _static(self, path):
        rel = os.path.normpath(path[len("/static/"):]).replace("\\", "/")
        full = os.path.join(STATIC_DIR, rel)
        if rel.startswith("..") or not os.path.isfile(full):
            return self._send(404, {"error": "not found"})
        ctype = MIME.get(os.path.splitext(rel)[1].lower(), "application/octet-stream")
        extra = {"Cache-Control": "public, max-age=2592000", "Accept-Ranges": "bytes"}
        # مقطعٌ واحد من الملف (Range) — سفاري الآيفون لا يشغّل فيديو MP4 إلا به (206)
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
        a, b = (m.group(1), m.group(2)) if m else ("", "")
        if (a or b) and not (a and b and int(b) < int(a)):  # «5-3» مقطعٌ غير صالح: يُتجاهل فيُرسل الملف كاملًا
            size = os.path.getsize(full)
            if a:
                start, end = int(a), min(int(b or size - 1), size - 1)
            else:                                           # bytes=-N: آخر N بايت
                start, end = size - min(int(b), size), size - 1
            if start >= size or end < start:
                return self._send(416, raw=b"", ctype=ctype, extra={**extra, "Content-Range": f"bytes */{size}"})
            with open(full, "rb") as f:
                f.seek(start)
                part = f.read(end - start + 1)
            return self._send(206, raw=part, ctype=ctype, extra={**extra, "Content-Range": f"bytes {start}-{end}/{size}"})
        with open(full, "rb") as f:
            self._send(200, raw=f.read(), ctype=ctype, extra=extra)

    # ---------- GET ----------
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        qs = self.path[len(path):]              # ما بعد "؟" — يُحمَل مع التحويل
        self._bind_host()
        self._inject = False
        if self._retired(path, qs, "GET"):     # guide.ssouq.com أُوقف: الشروحات في المتجر، والباقي 410
            return
        if CONTENT_OFF and not self.on_tool_host and (
                path.startswith(("/content", "/en/content", "/ar/content", "/api/content", "/api/report/", "/sitemap-content"))):
            # المحتوى العام (صفحات وواجهات وخرائط) توقّف: كل طلبٍ يبني الفهرس كله في الذاكرة (كان يحبس الخادم عند حدّ 4GB).
            return self._send(410, raw=b"Gone", ctype="text/plain; charset=utf-8", extra={"Cache-Control": "public, max-age=3600"})
        if self.on_tool_host:                   # نطاق الأداة: الجذر هو الأداة، بلا موقع عام
            if path == "/robots.txt":           # لوحة الإدارة لا تُفهرس
                return self._send(200, raw=b"User-agent: *\nDisallow: /\n",
                                  ctype="text/plain; charset=utf-8")
            if path in ROOT_FILES:
                return self._static("/static/" + ROOT_FILES[path])
            if path.startswith("/static/"):
                return self._static(path)
            if path == ADMIN_PATH or path.startswith(ADMIN_PATH + "/"):
                return self._redirect((path[len(ADMIN_PATH):] or "/") + qs, 301)  # العنوان القديم
            return self._tool_get(path)
        # ----- الجزء العام -----
        to = guide_pages.store_redirect(path, qs)   # الشروحات على نطاق المتجر حين يُضبط XM_STORE_URL
        if to and not self.headers.get(guide_pages.VIA_STORE):   # ما مرّره وسيط المتجر يُرسم هنا (وإلا دار التحويل بينهما)
            return self._redirect(to, 301)
        if path == "/api/mail/inbox":           # بريد حسابات المتجر (Real-Debrid): بمفتاح المتجر المشترك
            return self._store_mail_inbox()
        if path == stremio_addon.PATH or path.startswith(stremio_addon.PATH + "/"):
            return self._stremio_get(path)      # إضافة Stremio: بلا عدّاد ولا زواحف (في الرابط رمز الاشتراك)
        if not path.startswith(("/static/", "/api/", ADMIN_PATH + "/")) and "/img/" not in path:
            analytics.crawl(DATA_DIR, self.headers.get("User-Agent", ""), path)   # محركات البحث ومعاينات المشاركة
        self._inject = not path.endswith("/widget")     # والودجت في رئيسية المتجر لا يُعدّ زيارةً للدليل
        key = analytics.indexnow_key_file(DATA_DIR, path) if path.endswith(".txt") else None
        if key:                                         # مفتاح IndexNow: به يتحقّق Bing أن الإرسال منّا
            return self._send(200, raw=key.encode(), ctype="text/plain; charset=utf-8",
                              extra={"Cache-Control": "public, max-age=86400"})
        if path == "/robots.txt":
            # حين تكون الأداة على نطاقها لا يبقى هنا مسار يُمنع — ومنعُ مسارٍ غير
            # موجود إعلانٌ عنه.
            block = "" if self.off_site else f"Disallow: {ADMIN_PATH}\n"
            return self._send(200, raw=f"User-agent: *\n{block}Allow: /\n\n"
                              f"Sitemap: {guide_pages.SITE}/sitemap.xml\n"
                              f"Sitemap: {guide_pages.SITE}/store-sitemap.xml\n".encode(),
                              ctype="text/plain; charset=utf-8")
        if path == "/store-sitemap.xml":        # خريطة منتجات المتجر (إرسال متقاطع)
            return self._send(200, raw=store_sitemap.sitemap(),
                              ctype="application/xml; charset=utf-8",
                              extra={"Cache-Control": PUBLIC_HTML_CACHE})
        if path == "/store-sitemap.json":       # تشخيص: المصدر والعدد وحالة البتر
            return self._send(200, raw=store_sitemap.status(),
                              ctype="application/json; charset=utf-8",
                              extra={"Cache-Control": "no-store"})
        if path in ("/" + guide_pages.CONTENT_SITEMAP + ".xml", "/" + guide_pages.CONTENT_SITEMAP_EXTRAS + ".xml") or re.fullmatch(r"/sitemap-content(?:-extras)?-(?:static|series-ar|series-en|movies-ar|movies-en)(?:-\d+)?\.xml", path):
            # صفحات طبقة الكيانات وحدها: يضمّها فهرس خريطة المتجر (ssouq.com/sitemap.xml) عبر وسيطه حين تُنقل إليه. والنسخة «extras» بلا
            # المسلسلات والأفلام العربية (يخدمها المتجر من قاعدته ويعلنها هو).
            extras = path.startswith("/" + guide_pages.CONTENT_SITEMAP_EXTRAS)
            whole = path in ("/" + guide_pages.CONTENT_SITEMAP + ".xml", "/" + guide_pages.CONTENT_SITEMAP_EXTRAS + ".xml")
            xml = cached_sitemap(path, lambda: guide_pages.content_sitemap(seo_release.public_sitemap_entries(DATA_DIR), None if whole else path[1:], extras=extras))
            if xml is None:
                return self._send(404, {"error": "not found"})
            return self._send(200, raw=xml, ctype="application/xml; charset=utf-8",
                              extra={"Cache-Control": PUBLIC_HTML_CACHE})
        if path == "/sitemap.xml" or re.fullmatch(r"/sitemap-(?:static|series-ar|series-en|movies-ar|movies-en)(?:-\d+)?\.xml", path):
            xml = cached_sitemap(path, lambda: guide_pages.sitemap_public(sitemap_extra(), None if path == "/sitemap.xml" else path[1:]))
            if xml is None:
                return self._send(404, {"error": "not found"})
            return self._send(200, raw=xml, ctype="application/xml; charset=utf-8",
                              extra={"Cache-Control": PUBLIC_HTML_CACHE})
        if path in ROOT_FILES:
            return self._static("/static/" + ROOT_FILES[path])
        if path == "/api/stats":
            return self._send(200, {"m3u": int(load_stats().get("m3u", 0))})
        if path == "/api/league":               # بطاقة ترتيب الدوريات في الرئيسية
            t = league.api(self._q("l"))        # الفشل لا يُحفظ في المتصفح فيُعاد مع الزيارة التالية
            if t is None:
                return self._send(404, {"ok": False, "error": "unknown league"})
            return self._send(200, t, extra={"Cache-Control": "public, max-age=300" if t["ok"] else "no-store"})
        if path == predict_page.PATH:           # مسابقة التوقّعات: البطولتان، والفائزون، والشروط
            code, body, age = predict_page.render(HUB_CUPS, contest.summaries(DATA_DIR), tv_map())
            return self._send(code, raw=body, ctype="text/html; charset=utf-8",
                              extra={"Cache-Control": f"public, max-age={age}"})
        for t in CUPS:                          # البطولات: صفحتها وودجتها ومسابقتها ومبارياتها
            page = self._cup_page(t, path)
            if page is not None:
                return page
        if path == "/api/contest":              # حال مسابقة المباراة (للبطاقة في صفحتها)
            return self._contest_public()
        if path == "/api/contest/ticket":       # الصفحة تنتظر رسالة الواتساب برمزها
            return self._send(200, contest.ticket_status(DATA_DIR, self._q("m"), self._q("c")))
        if path in ("/standings", "/standings/"):
            return self._redirect(league.PATH + league.DEFAULT, 301)
        if path.startswith(league.PATH):        # صفحة ترتيب لكل دوري (للأرشفة)
            page = league.render(path[len(league.PATH):])
            if page:
                code, body = page
                return self._send(code, raw=body, ctype="text/html; charset=utf-8",
                                  extra={"Cache-Control": "public, max-age=300"} if code == 200
                                  else {"Retry-After": str(league.RETRY)})
        if path == watch.PATH + "/":
            return self._redirect(watch.PATH, 301)
        if path == watch.PATH + "/widget":      # ودجت رئيسية متجر سلة (iframe): مباريات الدوريات الخمسة المتاحة
            code, body, age = watch.render_widget(self._q("theme"))
            return self._send(code, raw=body, ctype="text/html; charset=utf-8",
                              extra={"Cache-Control": f"public, max-age={age}"} if code == 200
                              else {"Retry-After": str(league.RETRY)})
        if path == watch.PATH or path.startswith(watch.PATH + "/"):   # المشاهدة: المدخل وصفحة لكل دوري وبطولة
            page = (watch.render_hub(CUPS) if path == watch.PATH
                    else watch.render(path[len(watch.PATH) + 1:], CUPS))
            if page and page[0] == "redirect":
                return self._redirect(page[1], 301)
            if page:
                code, body, age = page
                return self._send(code, raw=body, ctype="text/html; charset=utf-8",
                                  extra={"Cache-Control": f"public, max-age={age}"} if code == 200
                                  else {"Retry-After": str(league.RETRY)})
        if path.startswith("/ar/content"):      # لا بادئة عربية: العربية على /content نفسه
            return self._redirect(path[3:] + qs, 301)
        root = content.PATH_EN if path == content.PATH_EN or path.startswith(content.PATH_EN + "/") else content.PATH
        lang = "en" if root == content.PATH_EN else "ar"     # الصفحة نفسها بالإنجليزية على ‏/en/content
        hit = seo_pages.handle(DATA_DIR, path, lang)        # طبقة الكيانات (معاينة، noindex): الأفلام والمسلسلات والأشخاص والهبّات
        if hit is not None:
            code, body, hdr = hit
            if code == 301:
                return self._redirect(hdr["Location"] + qs, 301)
            return self._send(code, raw=body, ctype="text/html; charset=utf-8", extra=hdr or {"Cache-Control": "no-store"})
        if path in (root, root + "/"):          # محتوى الاشتراكات: إلى أول سيرفرٍ له محتوى
            key = content.first_key(DATA_DIR)
            if key:
                return self._redirect(f"{root}/{key}{qs}")
            code, body = content_page.render_missing(DATA_DIR, lang=lang)
            return self._send(code, raw=body, ctype="text/html; charset=utf-8",
                              extra={"Cache-Control": "public, max-age=300"})
        if path.startswith(root + "/"):
            parts = path[len(root) + 1:].strip("/").split("/")
            if root == content.PATH and len(parts) == 3 and parts[1] == "img":    # ملصقٌ من خادمنا (لا يظهر سيرفر اللوحة)
                code, data, ctype = content.image(DATA_DIR, content.key_ok(parts[0]), parts[2])
                if code != 200:
                    return self._send(404, raw=b"", ctype="text/plain", extra={"Cache-Control": "public, max-age=3600"})
                return self._send(200, raw=data, ctype=ctype,
                                  extra={"Cache-Control": "public, max-age=2592000, immutable"})
            # صفحة سيرفر: الواجهة والأقسام والصفوف والتصفية و«أضيف مؤخرًا» والبحث
            code, body, age = content_page.render(DATA_DIR, content.key_ok(parts[0]) if len(parts) == 1 else "",
                                                  {k: self._q(k) for k in content_page.QUERY}, lang)
            return self._send(code, raw=body, ctype="text/html; charset=utf-8",
                              extra={"Cache-Control": f"public, max-age={age}"})
        if path == "/api/content":              # الرئيسية ومسار الشراء: السيرفرات التي لها محتوى وأعدادها
            b = content.brief(DATA_DIR)           # والفارغ لا يُحفظ في المتصفح: يظهر الرابط فور أول ملف
            return self._send(200, b, extra={"Cache-Control": "public, max-age=300" if b["servers"] else "no-store"})
        if path == "/api/content/recommend":    # «مقترحات لك»: من ما أعجب الزائر وشاهده (slugs من جهازه) — لا يُخزَّن شيءٌ عنه
            res = seo_reco.api(DATA_DIR, {"likes": self._q("likes"), "seen": self._q("seen"), "interests": self._q("interests"), "types": self._q("types"),
                                          "age": self._q("age"), "unrated": self._q("unrated") == "1",
                                          "n": max(1, min(30, int(self._q("n") or 12))) if str(self._q("n") or "").isdigit() else 12}, "en" if self._q("lang") == "en" else "ar")
            return self._send(200, res, extra={"Cache-Control": "no-store"})
        if path == "/api/content/find":         # بحثٌ ذكي بالاسم يقبل الأخطاء (لجولة «محتار ايش تشاهد؟»)
            return self._send(200, seo_reco.find(DATA_DIR, self._q("q"), "en" if self._q("lang") == "en" else "ar"), extra={"Cache-Control": "public, max-age=300"})
        if path == "/api/content/entity":       # صفحة العمل الكاملة لعنصرٍ من قائمة سيرفر (زرّ «عرض الصفحة كاملة» في نافذة التفاصيل)
            res = content_page.api_entity(DATA_DIR, content.key_ok(self._q("s")), self._q("k"), self._q("n"), self._q("y"), "en" if self._q("lang") == "en" else "ar")
            return self._send(200, res or {"ok": False}, extra={"Cache-Control": "public, max-age=300"})
        if path in ("/api/content/entities/index", "/api/content/entities"):
            # التصدير الدفعي لصفحات الأعمال المعتمدة: يحمّلها متجر ssouq.com ويخدمها محليًّا. الفهرس (ما يُخدم index وآخر تعديلٍ له)
            # ثم دفعاتٌ بالمفاتيح (النوع:slug). مغلقٌ (404) قبل المعاينة والمرحلة 4. الفهرس يُخزَّن حتى تتغيّر قاعدة SEO.
            lang = "en" if self._q("lang") == "en" else "ar"
            if path.endswith("/index"):
                got = cached_sitemap("entities-index:" + lang, lambda: _json_gz(seo_pages.entity_index(DATA_DIR, lang)))
            else:
                got = _json_gz(seo_pages.entity_batch(DATA_DIR, lang, [k for k in self._q("keys").split(",") if k]))
            if got is None:
                return self._send(404, {"ok": False, "error": "not found"})
            gz = "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
            extra = {"Cache-Control": "public, max-age=60", "Vary": "Accept-Encoding"}
            if gz:
                extra["Content-Encoding"] = "gzip"
            return self._send(200, raw=got[1] if gz else got[0], ctype="application/json; charset=utf-8", extra=extra)
        if path == "/api/content/titles":       # كل أفلام السيرفر ومسلسلاته دفعةً (فهرس بحث المتجر المحلي)، مضغوطةً لمن يقبل gzip
            res = content_page.api_titles(DATA_DIR, content.key_ok(self._q("s")))
            if res is None:
                return self._send(404, {"ok": False, "error": "not found"})
            gz = "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
            extra = {"Cache-Control": "public, max-age=600", "Vary": "Accept-Encoding"}
            if gz:
                extra["Content-Encoding"] = "gzip"
            return self._send(200, raw=res[1] if gz else res[0], extra=extra)
        if path == "/api/content/search":       # البحث بالاسم مع الكتابة (و‏lang=en للصفحة الإنجليزية)
            res = content_page.api_search(DATA_DIR, content.key_ok(self._q("s")), self._q("q"), self._q("lang"), self._q("plain") == "1")
            if res is None:
                return self._send(404, {"ok": False, "error": "not found"})
            return self._send(200, res, extra={"Cache-Control": "public, max-age=600"})
        if path in (reports.PATH, reports.PATH + "/"):   # بلاغ عن فيديو لا يعمل أو يقطع (عامة، بلا دخول)
            return self._page("report.html", cache=PUBLIC_HTML_CACHE)
        if path.startswith("/api/report/"):     # خطواتها: السيرفرات ← الأقسام ← العناصر، والبحث بالاسم
            return self._report_get(path)
        if path == "/renew":                    # صفحة التجديد (عامة، بلا تسجيل دخول)
            return self._page("renew.html", cache=PUBLIC_HTML_CACHE)
        if path == "/api/renew/ticket":         # متابعة طلب معلّق برقم تذكرته
            return self._renew_ticket()
        if path in ("/", "/index.html"):
            return self._page("index.html", cache=PUBLIC_HTML_CACHE)
        if path in guide_pages.PAGES:                 # صفحات الأجهزة الثابتة (للأرشفة)
            return self._send(200, raw=guide_pages.render(path), ctype="text/html; charset=utf-8",
                              extra={"Cache-Control": PUBLIC_HTML_CACHE})
        if path.startswith("/static/"):
            return self._static(path)
        if path == ADMIN_PATH + "/":
            path = ADMIN_PATH
        if self.off_site or (path != ADMIN_PATH and not path.startswith(ADMIN_PATH + "/")):
            # الأداة على نطاقها وحده — فـ /admin هنا مسار لا وجود له
            return self._send(404, raw="404".encode(), ctype="text/plain; charset=utf-8")
        self._inject = False
        return self._tool_get(path[len(ADMIN_PATH):] or "/")

    # ---------- الأداة ----------
    def _tool_get(self, path):
        """الأداة نفسها. `path` داخلي: "/" · "/login" · "/accounts" · "/api/…"."""
        st = load_store()
        if not admin_configured(st):               # الإعداد الأول: لا يوجد مدير بعد
            return self._page(PAGES["/setup"]) if path == "/setup" else self._redirect(self._url("/setup"))
        if path == "/setup":
            return self._redirect(self._url())
        if path == "/logout":
            _sessions.pop(self._cookie("xm_session"), None)
            _save_sessions()
            return self._send(302, raw=b"", ctype="text/plain",
                              extra={"Location": self._url("/login"), **self._set_cookie("", clear=True)})
        role, acct = self._who(st)
        if path == "/login":
            return self._redirect(self._url()) if role else self._page(PAGES["/login"])
        if not role:
            return self._deny(path)
        if reports_only(role, acct) and path not in ("/", "/reports", "/api/reports"):   # لا شيء غير البلاغات
            return self._send(403, {"error": ONLY_REPORTS}) if path.startswith("/api/") else self._redirect(self._url("/reports"))
        # مساحة renew لهذه الجلسة: الأدمن عامّة، والحساب معزولة (انظر renew_ws).
        rws, rown = renew_ws(role, acct)
        rcfg = renew_cfg(st, rown)
        racs = st["accounts"] if role == "admin" else ([acct] if acct else [])
        try:
            if path == "/":
                if role == "admin":
                    return self._redirect(self._url("/accounts"))
                if reports_on(role, acct) and (acct.get("reports_only") or not acct.get("gates")):   # البلاغات صفحته
                    return self._redirect(self._url("/reports"))
                return self._page(PAGES["/"])
            if path == "/accounts":
                return self._page(PAGES["/accounts"]) if role == "admin" else self._send(403, {"error": "للمدير فقط"})
            if path == "/api/me":
                gates = [{"id": g["id"], "name": g["name"], "mode": g["mode"],
                          "host": g["host"], "guide_url": g.get("guide_url", ""),
                          "guide": gate_guide(g, acct.get("guide_url", "")),
                          "digits": gate_digits(g), "point_cost": g.get("point_cost", ""),
                          "web_flavor": g.get("web_flavor", ""),
                          "archive_only": bool(g.get("archive_only")),
                          "guide_sub": guide_sub(g, gate_guide(g, acct.get("guide_url", "")))}
                         for g in (acct.get("gates", []) if acct else [])]
                return self._send(200, {"role": role, "account": acct["name"] if acct else None,
                                        "guide_url": acct.get("guide_url", "") if acct else "",
                                        "guide_text": guide_text_of(acct),
                                        "split": split_on(acct),
                                        "stremio": stremio_on(acct),
                                        "reports": reports_on(role, acct),
                                        "split_slices": list(split_subs.SLICES) if split_on(acct) else [],
                                        "split_max": split_subs.MAX_SLICE if split_on(acct) else 0,
                                        "gates": gates})
            if path == "/api/mygates":            # بوابات الشخص كاملةً (لتحريرها)
                if role != "account":
                    return self._send(403, {"error": "غير متاح"})
                return self._send(200, {"gates": _redact_gates(acct.get("gates", [])),
                                        "guide_url": acct.get("guide_url", "")})
            if path == "/api/gate-status":        # النقاط + آخر يوزر للبوابة
                gate = find_gate(acct, self._q("gate")) if acct else None
                if role != "account" or not gate:
                    return self._send(403, {"error": "غير متاح"})
                if gate.get("archive_only"):      # بوابة أرشيف: لا رصيد حيّ — البحث من المحفوظ فقط
                    return self._send(200, {"provider": "archive", "credits": None, "archive_only": True})
                if gate.get("mode") == "falcon":
                    return self._send(200, falcon_api.status(gate["api_url"], gate["api_key"]))
                if gate.get("mode") == "web":     # الرصيد من صفحة اللوحة نفسها
                    try:
                        stt = web_session(gate).status()
                        annotate_package_type(gate, stt.get("today_lines") or [])
                        annotate_package_type(gate, stt.get("recent_lines") or [])   # كاسبر: أحدث صفوف اللوحة
                        return self._send(200, stt)
                    except xm_web.CaptchaNeeded:
                        return self._send(200, {"provider": "web", "credits": None, "need_login": True})
                    except xm_web.LoginFailed as e:
                        return self._send(200, {"provider": "web", "credits": None, "login_error": str(e)})
                    except Exception:
                        return self._send(200, {"provider": "web", "credits": None,
                                                "error": "تعذّر قراءة الرصيد من اللوحة"})
                return self._send(200, {"provider": gate.get("mode"), "credits": None,
                                        "unsupported": True})
            if path in ("/stremio", "/stremio/addons", "/stremio/categories", "/stremio/devices"):   # صفحة Stremio: الحسابات، والإضافات واللوحات، والتصنيفات، والأجهزة
                if role != "account" or not stremio_on(acct):
                    return self._redirect(self._url())
                return self._page("stremio_tool.html")
            if path == "/api/stremio/accounts":   # حسابات Stremio لبوابةٍ من بوابات العميل
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"error": "Stremio غير مفعّل لهذا الحساب"})
                gid = self._q("gate") or ((acct.get("gates") or [{}])[0].get("id") or "")
                if gid and not find_gate(acct, gid):
                    return self._send(404, {"error": "البوابة غير موجودة"})
                return self._send(200, stremio_page_data(acct, gid))
            if path == "/api/stremio/extras":     # «الإضافات الأخرى» للعميل (مثل AIOMetadata) وحال تثبيتها في السابقة
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"error": "Stremio غير مفعّل لهذا الحساب"})
                return self._send(200, stremio_extras_data(acct))
            if path == "/api/stremio/inspect":    # «فحص عمل»: لماذا لم يظهر عملٌ أو مصدرٌ له (Stremio وNuvio)
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"error": "Stremio غير مفعّل لهذا الحساب"})
                q = self._q("q").strip()[:80]
                if not q:
                    return self._send(400, {"ok": False, "error": "اكتب اسم العمل"})
                try:
                    res = stremio_inspect(acct, self._q("gate"), self._q("username").strip(), q,
                                          "nuvio" if self._q("platform") == "nuvio" else "stremio")
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                return self._send(200, {"ok": True, **res})
            if path == "/api/nuvio/accounts":     # حسابات Nuvio لبوابة (إيميلٌ وكلمة مرور للعميل)
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"error": "Stremio غير مفعّل لهذا الحساب"})
                gid = self._q("gate")
                if gid and not find_gate(acct, gid):
                    return self._send(404, {"error": "البوابة غير موجودة"})
                return self._send(200, nuvio_page_data(acct, gid))
            if path == "/api/stremio/categories":   # «التصنيفات»: تصنيفات سمارت سوق ومعاينتها
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"error": "Stremio غير مفعّل لهذا الحساب"})
                return self._send(200, stremio_categories_data(acct))
            if path == "/api/stremio/sessions":   # «الأجهزة»: نسخة كل خطٍّ وحدّه، والمهلة، والجلسات النشطة
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"error": "Stremio غير مفعّل لهذا الحساب"})
                stremio_sessions.setup(DATA_DIR)
                return self._send(200, stremio_sessions_data(acct))
            if path == "/api/stremio/update-all":   # «تحديث الإضافة لكل الحسابات»: حال آخر عملية وعدد الحسابات
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"error": "Stremio غير مفعّل لهذا الحساب"})
                return self._send(200, stremio_update_data(acct))
            if path == "/api/stremio/extras/search":   # البحث بالاسم في دليل إضافات Stremio (الرسمي والمجتمع)
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"error": "Stremio غير مفعّل لهذا الحساب"})
                try:
                    return self._send(200, {"results": stremio_extras.search(self._q("q"))})
                except ValueError as e:
                    return self._send(502, {"error": str(e)})
            if path == "/api/stremio/panels":     # روابط لوحات العميل وحسابات كلٍّ (صفحة الإضافات)
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"error": "Stremio غير مفعّل لهذا الحساب"})
                return self._send(200, stremio_panels(acct))
            if path == "/api/stremio/hosts":      # هوستات حسابات Stremio للعميل وتحويلاتها («تغيير الهوست»)
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"error": "Stremio غير مفعّل لهذا الحساب"})
                return self._send(200, {"hosts": stremio_hosts(acct)})
            if path == "/api/stremio/mail":       # بريد حساب Stremio ليوزرٍ (رابط «نسيت كلمة المرور»)
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"error": "Stremio غير مفعّل لهذا الحساب"})
                hit = stremio_accounts.owned(DATA_DIR, acct["id"], self._q("gate"), self._q("username").strip())
                if not hit:
                    return self._send(404, {"error": "لا حساب Stremio لهذا اليوزر"})
                rec = hit[1]
                return self._send(200, {"email": rec["email"], "password": rec["password"], "receiving": bool(MAIL_PORT),
                                        "messages": mail_inbox.messages(DATA_DIR, rec["email"])})
            if path == "/api/search":             # بحث بالـ username/password
                q = self._q("q").strip()
                if self._q("gate") == "all":      # كل بوابات العميل معًا، نتيجةٌ لكل بوابة
                    gates = acct.get("gates", []) if acct else []
                    if role != "account" or not gates:
                        return self._send(403, {"error": "غير متاح"})
                    if not q:
                        return self._send(200, {"all": True, "gates": []})
                    return self._send(200, {"all": True, "gates": search_all_gates(acct, gates, q)})
                gate = find_gate(acct, self._q("gate")) if acct else None
                if role != "account" or not gate:
                    return self._send(403, {"error": "غير متاح"})
                if not q:
                    return self._send(200, {"results": []})
                out = search_gate(acct, gate, q)
                if stremio_on(acct):                  # رابط تثبيت Stremio لكل نتيجة (لمن فُتح له)
                    with_stremio(gate, out.get("results"))
                return self._send(200, out)
            if path == "/api/users-export/status":   # حالة ملف الإكسل لهذه البوابة
                gate = find_gate(acct, self._q("gate")) if acct else None
                if role != "account" or not gate:
                    return self._send(403, {"error": "غير متاح"})
                return self._send(200, users_export.status(DATA_DIR, acct["id"], gate["id"]))
            if path == "/api/create/progress":        # عدّاد الإنشاء الحيّ لدفعةٍ جارية
                if role != "account" or not acct:
                    return self._send(403, {"error": "غير متاح"})
                return self._send(200, create_progress(acct["id"], create_job_id(self._q("job"))))
            if path == "/api/users-export/progress":  # تقدّم السحب الحيّ (عدّاد)
                gate = find_gate(acct, self._q("gate")) if acct else None
                if role != "account" or not gate:
                    return self._send(403, {"error": "غير متاح"})
                return self._send(200, export_progress(acct["id"], gate["id"]))
            if path == "/api/users-export/download":  # تنزيل ملف الإكسل المحفوظ
                gate = find_gate(acct, self._q("gate")) if acct else None
                if role != "account" or not gate:
                    return self._send(403, {"error": "غير متاح"})
                _jsonl, xlsx_path = users_export.paths(DATA_DIR, acct["id"], gate["id"])
                if not os.path.exists(xlsx_path):
                    return self._send(404, {"error": "لا يوجد ملف بعد — اسحب اليوزرات أولًا"})
                with open(xlsx_path, "rb") as f:
                    return self._send(200, raw=f.read(),
                                      ctype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                      extra={"Content-Disposition": users_export_disposition(acct, gate, os.path.getmtime(xlsx_path)),
                                             "Cache-Control": "no-store"})
            if path == "/api/web/diag":           # تشخيص مؤقّت لاستخراج الرصيد
                gate = find_gate(acct, self._q("gate")) if acct else None
                want = (self._q("name") or "").strip().lower()      # ?name=كاسبر يختار بالاسم
                if not gate and acct and want:
                    gate = next((g for g in acct.get("gates", []) if g.get("mode") == "web"
                                 and want in str(g.get("name", "")).lower()), None)
                if not gate and acct:
                    gate = next((g for g in acct.get("gates", []) if g.get("mode") == "web"), None)
                if role != "account" or not gate or gate.get("mode") != "web":
                    return self._send(403, {"error": "غير متاح"})
                try:
                    return self._send(200, {"gate": gate.get("name"), **web_session(gate).diag_web()})
                except xm_web.CaptchaNeeded:
                    return self._send(200, {"need_login": True})
                except Exception as e:
                    return self._send(200, {"error": str(e)[:200]})
            if path == "/api/renew/dup-captcha":  # كابتشا بوابة مرتبطة من صفحة التجديد
                a_ = next((a for a in racs if str(a.get("id")) == str(self._q("account"))), None)
                g_ = find_gate(a_, self._q("gate")) if a_ else None
                if not g_ or g_.get("mode") != "web" or g_.get("archive_only"):
                    return self._send(403, {"error": "غير متاح"})
                try:
                    ct_, img_ = web_session(g_).human_captcha()
                except Exception as e:
                    return self._send(502, {"error": str(e)[:300]})
                return self._send(200, raw=img_, ctype=ct_ or "image/jpeg")
            if path == "/api/web/captcha":        # صورة كود التحقّق (وضع الويب)
                gate = find_gate(acct, self._q("gate")) if acct else None
                if role != "account" or not gate or gate.get("mode") != "web":
                    return self._send(403, {"error": "غير متاح"})
                # human_captcha يحجز الجلسة للمشغّل: طلب الرصيد الذي يُطلق مع الباقات لا
                # يفتح جلسة فوقها فيُبطل الكود الذي يكتبه.
                ct, img = web_session(gate).human_captcha()
                return self._send(200, raw=img, ctype=ct or "image/jpeg")
            if path == "/api/packages":
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                gate = find_gate(acct, self._q("gate"))
                if not gate:
                    return self._send(400, {"error": "اختر بوابة"})
                base = {"account": acct["name"], "gate": gate["id"], "host": gate["host"],
                        "guide_url": gate_guide(gate, acct.get("guide_url", ""))}
                try:
                    pkgs = get_packages(gate)
                except xm_web.CaptchaNeeded:
                    return self._send(200, {**base, "need_captcha": True})
                except xm_web.LoginFailed as e:
                    return self._send(200, {**base, "login_error": str(e)})
                if split_on(acct) and split_gate_ok(gate):   # باقات ١٥ شهرًا تُباع أجزاءً
                    for p in pkgs:
                        if split_package_ok(p):
                            p["split"] = True
                return self._send(200, {**base, "packages": pkgs})
            if path == "/content" or path.startswith("/api/content/"):   # محتوى السيرفرات من ملفات M3U (للمدير)
                if role != "admin":
                    return self._send(403, {"error": "للمدير فقط"})
                if path == "/content":
                    return self._page("content_admin.html")
                if path == "/api/content/admin":
                    return self._send(200, content_state())
                if path == "/api/content/seo":            # طبقة الكيانات: أعدادها وحال بنائها (لا تبني) — وبصمة الكود المنشور
                    return self._send(200, {**seo_build.stats(DATA_DIR), **seo_sources.code_version()})
                if path == "/api/content/seo/review":     # ما يحتاج مراجعة يدوية (الاسم وحده، أو تعارض)
                    return self._send(200, {"ok": True, "reviews": seo_build.reviews(
                        DATA_DIR, self._q("status") or "open", self._q("kind"), self._q("limit") or 100, self._q("offset") or 0)})
                if path == "/api/content/seo/enrich":     # الإثراء: الطابور والنافذة والمفتاح وآخر دفعة
                    return self._send(200, {"ok": True, **seo_sources.state(DATA_DIR)})
                if path == "/api/content/seo/scan":       # فحص السكّان كاملًا: الحال والعدّادات (قراءة)
                    return self._send(200, {"ok": True, **seo_scan.state(DATA_DIR)})
                if path == "/api/content/seo/bundle":     # ملفات المراجعة: حال إنتاجها وما كُتب منها
                    return self._send(200, {"ok": True, **seo_sources.bundle_state(DATA_DIR)})
                if path == "/api/content/seo/version":    # معرّف تشغيل الخادم: يتغيّر مع كل نشر/إعادة تشغيل (تنبيه «تم النشر» في الإدارة)
                    return self._send(200, {"ok": True, "boot": BOOT_ID, "since": BOOT_AT}, extra={"Cache-Control": "no-store"})
                if path == "/api/content/seo/visitors":   # زوّار موقع المحتوى: الأقسام واللغات وأكثر الأعمال وحلقة «محتار ايش تشاهد» والإعجاب والبلاغ
                    return self._send(200, seo_admin.label_visitors(DATA_DIR, analytics.content_report(DATA_DIR, self._days(30))))
                if path == "/api/content/seo/visibility":  # عدّاد الصفحات: المعتمد للفهرسة، وما في الخريطة وIndexNow، وعيّنة فهرسة قوقل
                    return self._send(200, {"ok": True, **seo_release.visibility(DATA_DIR)})
                if path == "/api/content/seo/release":    # النشر الإنتاجي (المراحل 4–9): حال المراحل والدفعات والأعلام (قراءة)
                    return self._send(200, {"ok": True, **seo_release.status(DATA_DIR)})
                if path.startswith("/api/content/seo/bundle/"):   # تنزيل ملفٍ منها (للمدير)
                    f = seo_sources.bundle_file(DATA_DIR, path.rsplit("/", 1)[1])
                    if not f:
                        return self._send(404, {"error": "not found"})
                    return self._send(200, raw=f[0], ctype=f[1], extra={"Content-Disposition": f'attachment; filename="{path.rsplit("/", 1)[1]}"',
                                                                          "Cache-Control": "no-store"})
                if path == "/api/content/seo/search":     # تجربة تصحيح البحث: ما يصير إليه الاسم (كيان · اقتراح · لا شيء)
                    con = seo_db.connect(DATA_DIR, create=False)
                    if con is None:
                        return self._send(200, {"ok": True, "result": "none", "q": self._q("q")})
                    try:
                        return self._send(200, {"ok": True, **seo_search.explain(con, seo_search.load(con), self._q("q")[:80], seo_db.settings(con))})
                    finally:
                        con.close()
                return self._send(404, {"error": "not found"})
            if path == "/reports" or path == "/api/reports":   # بلاغات المحتوى (للمدير وللموظف الذي فُتحت له)
                if not reports_on(role, acct):
                    return self._send(403, {"error": "غير متاح"})
                if path == "/reports":
                    return self._page("reports_admin.html")
                d = reports.listing(DATA_DIR, self._q("state") or "open", content.key_ok(self._q("s")),
                                    report_scope(role, acct), self._q("w") if self._q("w") in ("issue", "add") else "")
                return self._send(200, dict(d, role=role, name=acct["name"] if acct else "المدير",
                                            gates=0 if reports_only(role, acct) else len(acct.get("gates") or []) if acct else 0,
                                            alert=report_alert_state(role, acct, st),
                                            team=team_view(st, acct) if reports_lead(role, acct) else None,
                                            server_names=server_names_en(),
                                            lang=(reports.settings(DATA_DIR).get("lang") if role == "admin"
                                                  else acct.get("reports_lang", "")) or ""))
            if path == "/contest" or path.startswith("/api/contest/"):   # مسابقة التوقّعات (للمدير)
                if role != "admin":
                    return self._send(403, {"error": "للمدير فقط"})
                return self._page("contest_admin.html") if path == "/contest" else self._contest_admin_get(path)
            if path == "/stats" or path.startswith("/api/analytics/"):   # إحصائيات الدليل وربطه (للمدير)
                if role != "admin":
                    return self._send(403, {"error": "للمدير فقط"})
                return self._page("stats_admin.html") if path == "/stats" else self._analytics_get(path)
            if path == "/remaining":              # الحسابات المتبقية (الاشتراكات المجزّأة)
                if role == "account" and not split_on(acct):
                    return self._redirect(self._url())
                return self._page("remaining.html")
            if path == "/api/split/state":
                return self._send(200, self._split_state(st, role, acct))
            if path == "/api/split/notes":        # الجرس: عدد غير المقروء وأحدث الإشعارات
                return self._send(200, self._split_notes(st, role, acct))
            if path == "/api/accounts":
                if role != "admin":
                    return self._send(403, {"error": "للمدير فقط"})
                return self._send(200, {"accounts": [redact_account(a) for a in st["accounts"]],
                                        "default_guide_text": DEFAULT_GUIDE_TEXT,
                                        "report_servers": [{"key": x["key"], "name": x["name"]} for x in content.servers(DATA_DIR)]})
            if path == "/api/service":
                if role != "admin":
                    return self._send(403, {"error": "للمدير فقط"})
                return self._send(200, redact_service(st["service"]))
            if path == "/api/renew/config":       # إعداد المساحة (الأدمن أو الحساب لنفسه)
                return self._send(200, {"renew": renew.redact_config(rcfg),
                                        "index": renew.index_stats(rws),
                                        "tiers": list(renew.TIERS),
                                        "is_admin": role == "admin"})
            if path == "/renew":                  # صفحة الرفع والتحليل والإعداد
                return self._page("renew_admin.html")
            if path == "/api/renew/analysis":      # آخر تحليل محفوظ
                return self._send(200, {"analysis": renew.load_analysis(rws),
                                        "index": renew.index_stats(rws)})
            if path == "/api/renew/report":        # التحليل صفحةً تُحفَظ وتُرسَل
                agg = renew.load_analysis(rws)
                if not agg:
                    return self._send(404, {"error": "لا تحليل بعد — ارفع الملفات أولًا"})
                return self._send(200, raw=renew_import.report_html(agg).encode(),
                                  ctype="text/html; charset=utf-8",
                                  extra={"Content-Disposition":
                                         'attachment; filename="renew-analysis.html"'})
            if path == "/api/renew/userscript-install":   # صفحة تثبيت السكربت: زرٌّ للرابط، ونسخه للتثبيت من Utilities إن لم يُعرض التثبيت
                host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or ADMIN_HOST).split(",")[0].strip()
                url = "https://%s%s/api/renew/ssouq-salla.user.js" % (host, self.P)
                ver = extension_version()["version"]
                page = ("<!doctype html><html lang=ar dir=rtl><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                        "<title>تثبيت سكربت سمارت سوق</title><style>body{font:16px/1.7 Tahoma,sans-serif;margin:0;padding:20px;background:#eef2f8;color:#12213a}"
                        ".c{max-width:560px;margin:0 auto;background:#fff;border-radius:18px;padding:18px;box-shadow:0 10px 30px rgba(20,40,80,.12)}"
                        "a.b{display:block;text-align:center;background:#0f9c6e;color:#fff;text-decoration:none;font-weight:700;padding:14px;border-radius:14px;margin:12px 0}"
                        "code{display:block;direction:ltr;text-align:left;background:#f3f6fb;border:1px solid #d6dfeb;border-radius:12px;padding:10px;word-break:break-all;font-size:14px}"
                        "button{font:inherit;background:#2563eb;color:#fff;border:0;border-radius:12px;padding:12px;width:100%%;font-weight:700}ol{padding-inline-start:20px}small{color:#5f7290}</style>"
                        "<div class=c><h2>سكربت Tampermonkey للجوال <small>v%s</small></h2>"
                        "<p>يحتاج تثبيت <b>Tampermonkey</b> من قائمة إضافات Edge أولًا.</p>"
                        "<a class=b href='%s'>تثبيت السكربت</a>"
                        "<p>إن فُتح الرابط نصًّا ولم تظهر صفحة التثبيت:</p>"
                        "<ol><li>انسخ الرابط: <code id=u>%s</code><button onclick=\"navigator.clipboard.writeText(document.getElementById('u').textContent).then(()=>this.textContent='نُسخ ✓')\">نسخ الرابط</button></li>"
                        "<li>افتح أيقونة Tampermonkey ← <b>Dashboard</b> ← تبويب <b>Utilities</b>.</li>"
                        "<li>في <b>Install from URL</b> الصق الرابط واضغط <b>Install</b>.</li></ol>"
                        "<p><small>بعد التثبيت افتح s.salla.sa وسيظهر زرّ «🛍 سمارت سوق» أسفل الصفحة.</small></p></div>") % (ver, url, url)
                return self._send(200, raw=page.encode("utf-8"), ctype="text/html; charset=utf-8", extra={"Cache-Control": "no-store"})
            if path in ("/api/renew/userscript", "/api/renew/ssouq-salla.user.js"):   # سكربت Tampermonkey للجوال (Edge)
                # Tampermonkey لا يعرض التثبيت إلا لعنوانٍ ينتهي بـ.user.js — فالرابط الرسمي هو الثاني، والأول للتوافق
                try:
                    with open(os.path.join(EXTENSION_DIR, "userscript.js"), encoding="utf-8") as f:
                        js = f.read()
                except OSError:
                    return self._send(404, {"error": "السكربت غير متوفّر"})
                host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or ADMIN_HOST).split(",")[0].strip()
                js = js.replace("__TOOL_HOST__", host).replace("__TOOL_PATH__", self.P).replace("__VERSION__", extension_version()["version"] or "1.0")
                return self._send(200, raw=js.encode("utf-8"), ctype="text/javascript; charset=utf-8",
                                  extra={"Content-Disposition": 'inline; filename="ssouq-salla.user.js"', "Cache-Control": "no-store"})
            if path == "/api/renew/extension.zip":  # إضافة المتصفّح جاهزة للتحميل
                data = build_extension_zip()
                if not data:
                    return self._send(404, {"error": "ملف الإضافة غير متوفّر"})
                ver = extension_version()["version"]
                return self._send(200, raw=data, ctype="application/zip",
                                  extra={"Content-Disposition":
                                         'attachment; filename="salla-cookie-extension-%s.zip"' % (ver or "latest"),
                                         "Cache-Control": "no-store"})
            if path == "/api/renew/extension-version":  # إصدار الإضافة الحالي واسمها (لزرّ التحميل)
                return self._send(200, extension_version())
            if path == "/api/renew/packages":     # باقات مرح بنقاطها (للربط والتكلفة)
                try:
                    pkgs, cost = renew_packages(rcfg, racs)
                except xm_web.CaptchaNeeded:
                    return self._send(200, {"packages": [],
                                            "error": "اللوحة تطلب كود تحقّق — سجّل الدخول لها من صفحة الإنشاء"})
                except Exception as e:
                    return self._send(200, {"packages": [], "error": str(e)[:200]})
                return self._send(200, {"packages": pkgs, "point_cost": cost})
            if path == "/api/renew/lines-status":  # تقدّم تصدير خطوط اللوحة
                return self._send(200, {**_own_job(_lines_job, rws),
                                        "saved": renew.lines_stats(rws)})
            if path == "/api/renew/panels":       # لوحات المقارنة وهوستاتها + خيارات البوابات
                cfg = renew.normalize_config(rcfg)
                gates = [{"account_id": a["id"], "account": a.get("name", ""),
                          "gate_id": g["id"], "gate": g.get("name", ""),
                          "mode": g.get("mode"), "flavor": g.get("web_flavor", "")}
                         for a in racs for g in (a.get("gates") or [])
                         if g.get("mode") in ("web", "falcon")]   # فالكون (API) تُسحب يوزراتها أيضًا
                return self._send(200, {"panels": cfg["panels"], "gates": gates,
                                        "lines": panels.panel_lines_stats(rws),
                                        "store": {k: v for k, v in
                                                  panels.load_store_lines(rws).items()
                                                  if k != "lines"}})
            if path == "/api/renew/panels-status":  # تقدّم سحب يوزرات اللوحات
                return self._send(200, {**_own_job(_panels_job, rws),
                                        "saved": panels.panel_lines_stats(rws)})
            if path == "/api/renew/compare":       # نتيجة المطابقة (سلة ↔ اللوحات)
                return self._send(200, panels.compare(rcfg, rws, _days_arg(self._q("days"))))
            if path == "/api/renew/compare.xlsx":   # المطابقة ملفَّ Excel
                return self._send(200, raw=_compare_xlsx(rws, rcfg, _days_arg(self._q("days"))),
                                  ctype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                  extra={"Content-Disposition":
                                         'attachment; filename="salla-vs-panels.xlsx"'})
            if path == "/api/renew/salla-codes":    # ملخّص أكواد سلة المتاحة (من الإضافة)، وتفصيلها
                data = panels.load_salla_codes(rws)
                out = panels.salla_codes_stats(data)
                if self._q("detail") == "1":
                    out["rows"] = panels.salla_codes_rows(data)
                return self._send(200, out)
            if path == "/api/renew/salla-codes.xlsx":
                rows = panels.salla_codes_rows(panels.load_salla_codes(rws))
                headers = ["المنتج", "SKU", "الكود كما ورد", "الحالة", "اليوزر", "كلمة المرور", "الهوست", "مقروء؟"]
                raw = xlsx_write.build_xlsx([("أكواد سلة المتاحة", headers,
                                              [[r["product"], r["sku"], r["text"], r["status"], r["username"],
                                                r["password"], r["host"], "نعم" if r["readable"] else "لا"] for r in rows])])
                return self._send(200, raw=raw,
                                  ctype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                  extra={"Content-Disposition": 'attachment; filename="salla-available-codes.xlsx"'})
            if path == "/api/renew/listed":         # المعلَّم يدويًا «معروض في سلة»
                return self._send(200, {"listed": panels.load_listed(rws)})
            if path == "/api/renew/unlisted-why":   # لماذا لا يظهر يوزرٌ في «غير المعروض»؟
                return self._send(200, panels.explain_user(rcfg, rws, self._q("user"),
                                                           gates=card_gates(racs), split=split_users(racs),
                                                           replaced=replacement_users(racs)))
            if path == "/api/renew/index-status":   # حال فهرس البحث، ويبدأ بناءه في الخلفية إن تغيّرت مصادره
                d = renew_index_warm(rcfg, rws, racs)
                hit = panels._IDX.get(rws)
                d["info"] = panels.index_info(hit[1]) if hit else None
                return self._send(200, d)
            if path == "/api/renew/dup-state":      # حال معالجة مكررٍ واحد لمعالج البحث: خطواته الباقية ورسائله
                order, user = self._q("order").strip(), self._q("username").strip().lower()
                drows = panels.duplicates(rcfg, rws)["rows"]          # مرةً واحدة: كل استدعاءٍ يقرأ خطوط سلة كلها
                row = next((r for r in drows if r["order"] == order and r["username"].lower() == user), None)
                if not row:
                    return self._send(404, {"error": "لا مبيع مكرّر بهذا الطلب واليوزر"})
                return self._send(200, {"item": renew_dup_item(row, racs, panels.dupe_messages(rws),
                                                               dup_sibling_renamed(drows).get(_dup_group_key(row))),
                                        "wa_linked": dup_wa_ready(st),
                                        "ocr": xm_web.ocr_available()})
            if path == "/api/renew/order":          # بحثٌ برقم الطلب (أو اليوزر أو كلمة المرور) وحاله على اللوحات
                t0 = time.perf_counter()
                # بحث الصندوق (fast=1): يُجاب فورًا من الفهرس السابق ويُحدَّث في الخلفية؛ وما بعد الأفعال يطلب الطازج
                d = panels.order_search(rcfg, rws, self._q("q"), idx=renew_index(rcfg, rws, racs, stale_ok=self._q("fast") == "1"))
                idx = d.get("index") or {}
                if not d["rows"] and idx.get("sid") and not idx.get("username"):
                    try:                                # سجلّ الطلب في سلة: يوزره المكتوب ليُعبّأ به الربط
                        got, src = renew_credentials_for(st, idx["sid"])
                        d["salla"] = {k: got.get(k, "") for k in ("username", "password", "host")} if got else None
                        d["salla_src"] = src
                    except Exception:
                        d["salla"] = None
                if not d["rows"] and not idx and not d.get("panel_hits") and d.get("q", "").isdigit():
                    d["live"] = order_pull_diagnosis(st, rcfg, d["q"]) or None    # في سلة ولم يُسحب؟ ولماذا
                dups = panels.duplicates(rcfg, rws)["rows"] if any(r.get("dup") for r in d["rows"]) else []
                dmsgs = panels.dupe_messages(rws) if dups else []
                for r in d["rows"]:
                    r["new_months"] = panels.comp_months(r["days_left"], panels.COMP_DEFAULT)
                    upgrade_missing(racs, rws, r)
                    if r.get("dup"):                     # مكررٌ لم يُعالج: كل طلبٍ لاحق على اليوزر نفسه بلا بديل وغير منتهٍ
                        r["dup_todo"] = renew_dup_todo(dups, r, racs, rws)
                        r["dup_chain"] = renew_dup_chain(dups, r, dmsgs)
                        if dup_first_needs_account(r):   # بديل اللاحق ليس بديله: يبقى مفقودًا ليُنشأ له حساب جديد
                            r["state"], r["replacement"] = "missing", None
                    if r.get("done"):
                        r["copy"] = comp_copy(racs, r)
                    elif r.get("state") == "replaced":        # استُبدل من صفحة الإنشاء أو المكرر: البديل وعلى أي بوابة
                        rec = panels.load_dupes_done(rws).get(r["order"]) or {}
                        r["replacement"] = reply_replacement(racs, rws, r["username"]) or (rec.get("new") and {
                            "username": rec["new"], "password": rec.get("password", ""), "months": rec.get("months"),
                            "gate_name": next((p.get("name", "") for p in rcfg.get("panels", [])
                                               if renew.norm_host(rec.get("host")) in {renew.norm_host(h) for h in (p.get("hosts") or [])}), ""),
                            "at": str(rec.get("at", ""))[:16]}) or None
                    r["copy_line"] = line_copy(racs, r)
                    if r.get("state") == "replaced":          # يُنسخ شرح البديل لا اليوزر القديم
                        r["copy_line"] = replaced_copy_line(racs, r)
                    r["zero_code"] = zero_code(racs, r)
                    r["new_host"] = current_host(racs, r) if r.get("state") not in ("replaced", "covered") and not r.get("done") else ""
                d["ms"] = int((time.perf_counter() - t0) * 1000)
                return self._send(200, d)
            if path == "/api/renew/complaints":     # مراجعة الشكاوى: سجل شكاوى سلة بالجلسة، ما ينتظر التاجر وحده
                return self._send(200, complaints_open(st, rcfg, rws, raw=self._q("raw") == "1", racs=racs))
            if path == "/api/renew/reply":          # الردّ على شكوى: الطلب برقمه ← اشتراكه وبياناته ← نصّ الردّ جاهزًا
                t0 = time.perf_counter()
                d = reply_lookup(st, rcfg, rws, racs, self._q("q"))
                d["wa_linked"] = dup_wa_ready(st)
                d["ms"] = int((time.perf_counter() - t0) * 1000)
                return self._send(200, d)
            if path == "/api/renew/work":           # قائمة المتابعة الواحدة: كل طلبٍ يحتاج عملًا بعلاماته
                t0 = time.perf_counter()
                d = work_queue(rcfg, rws, racs, idx=renew_index(rcfg, rws, racs), days=_days_arg(self._q("days")), is_admin=(role == "admin"))
                d["ms"] = int((time.perf_counter() - t0) * 1000)
                return self._send(200, d)
            if path == "/api/renew/lost":           # المفقود: مباعٌ ولا يوزر له على أي لوحة ولم يُستبدل
                comp = split_subs.parse_months(self._q("comp"))
                t0 = time.perf_counter()
                d = panels.lost(rcfg, rws, idx=renew_index(rcfg, rws, racs),
                                comp=panels.COMP_DEFAULT if comp is None else max(0, min(14, comp)),
                                include_expired=self._q("expired") == "1")
                cq = complaints_for_orders(rws)           # طلبٌ مفقود وعليه شكوى: يُعلَّم ليُعالج أولًا
                for r in d["rows"]:
                    upgrade_missing(racs, rws, r)
                    r["complaint"] = cq.get(renew.norm_order(r.get("order")))
                    ac = next((a for a in racs if str(a.get("id")) == str(r["account_id"])), None)
                    r["can_create"] = bool(ac and find_gate(ac, r["gate_id"]))
                    r["sub"] = gate_sub(ac, find_gate(ac, r["gate_id"]) if ac else None) or line_sub(r, r.get("panel_name", ""))
                    if r.get("done"):
                        r["copy"] = comp_copy(racs, r)
                    if r.get("state") in ("replaced", "covered"):          # له بديلٌ معيَّن: يُعرض باسمه ولوحته
                        try:
                            r["replacement"] = reply_replacement(racs, rws, r["username"])
                        except Exception:
                            r["replacement"] = None
                    r["copy_line"] = line_copy(racs, r)
                    if r.get("state") in ("replaced", "covered"):   # يُنسخ شرح البديل لا المفقود
                        r["copy_line"] = replaced_copy_line(racs, r)
                    r["zero_code"] = zero_code(racs, r)
                    r["new_host"] = current_host(racs, r) if r.get("state") not in ("replaced", "covered") and not r.get("done") else ""
                d["pending"] = sum(1 for r in d["rows"] if not r["done"] and not r["expired"] and r["state"] == "missing")
                d["rows"].sort(key=lambda r: not (r.get("complaint") and not r["complaint"]["replied"]))   # ما عليه شكوى أولًا
                d["with_complaint"] = sum(1 for r in d["rows"] if r.get("complaint") and not r["complaint"]["replied"])
                d["wa_linked"] = dup_wa_ready(st)
                d["gates"] = create_gates(racs)
                d["sent_today"] = panels.sent_today(rws, renew.now_iso()[:10])
                d["daily_cap"] = HOST_DAILY_CAP
                d["ms"] = int((time.perf_counter() - t0) * 1000)
                return self._send(200, d)
            if path == "/api/renew/host-job":       # حال إرسال رسالة الهوست الجاري/الأخير
                return self._send(200, host_job_status(rws))
            if path == "/api/renew/host-audience":  # مشتركو هوست لرسالة جماعية محدّدة
                d = host_audience(rcfg, rws, self._q("host"), include_expired=self._q("expired") == "1",
                                  sub=self._q("sub") or "", skip_sent=self._q("skip_sent") != "0",
                                  after=self._q("after") or "")
                d["wa_linked"] = dup_wa_ready(st)
                d["guide"] = host_guide(racs, self._q("host"))
                try:
                    rs = reader_status()
                    d["wa_channel"] = ("contest" if rs.get("status") == "connected" else "wa" if d["wa_linked"] else "")
                    d["wa_number"] = (rs.get("number") or "") if d["wa_channel"] == "contest" else ""
                except Exception:
                    d["wa_channel"], d["wa_number"] = "", ""
                return self._send(400 if d.get("error") else 200, d)
            if path == "/api/renew/dup-log":        # سجل رسائل البدائل المرسلة
                return self._send(200, {"log": panels.load_dup_log(rws)})
            if path == "/api/renew/duplicates":     # يوزرات بيعت في أكثر من طلب
                d = panels.duplicates(rcfg, rws)
                d["messages"] = panels.dupe_messages(rws)
                d["wa_linked"] = dup_wa_ready(st)
                try:
                    rs = reader_status()
                    d["wa_channel"] = ("contest" if rs.get("status") == "connected" else "wa" if d["wa_linked"] else "")
                    d["wa_number"] = rs.get("number") or "" if d["wa_channel"] == "contest" else ""
                except Exception:
                    d["wa_channel"], d["wa_number"] = "", ""
                for r in d["rows"]:
                    ac = next((a for a in racs if str(a.get("id")) == str(r["account_id"])), None)
                    r["can_create"] = bool(ac and find_gate(ac, r["gate_id"]))
                    r["sub"] = gate_sub(ac, find_gate(ac, r["gate_id"]) if ac else None) or line_sub(r, r.get("panel_name", ""))
                d["gates"] = create_gates(racs)
                return self._send(200, d)
            if path == "/api/renew/unlisted":       # يوزرات اللوحات التي لم تُعرض للبيع
                return self._send(200, panels.unlisted(rcfg, rws, include_expired=self._q("expired") == "1",
                                                       gates=card_gates(racs), split=split_users(racs),
                                                       replaced=replacement_users(racs)))
            if path == "/api/renew/unlisted.xlsx":
                return self._send(200, raw=_unlisted_xlsx(rws, rcfg, racs),
                                  ctype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                  extra={"Content-Disposition":
                                         'attachment; filename="unlisted-subscriptions.xlsx"'})
            if path == "/api/renew/store-lines.xlsx":  # اشتراكات سلة المسحوبة Excel
                return self._send(200, raw=_store_lines_xlsx(rws),
                                  ctype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                  extra={"Content-Disposition":
                                         'attachment; filename="salla-subscriptions.xlsx"'})
            if path == "/api/renew/store-lines":   # الاشتراكات المسحوبة JSON (للنقل)
                return self._send(200, panels.load_store_lines(rws))
            if path == "/api/renew/replacements.json":  # الحسابات البديلة لطلبات سلة — يُرفع في ssouq.com (الطلبات ← طلبات سلة)
                return self._send(200, raw=json.dumps(replacements_export(racs, rws, rcfg), ensure_ascii=False).encode("utf-8"),
                                  ctype="application/json; charset=utf-8",
                                  extra={"Content-Disposition": 'attachment; filename="ssouq-replacements.json"'})
            if path == "/api/renew/users.xlsx":     # كل يوزرات اللوحات المسحوبة Excel
                return self._send(200, raw=_panel_users_xlsx(rws),
                                  ctype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                  extra={"Content-Disposition":
                                         'attachment; filename="panel-users.xlsx"'})
            if path == "/api/renew/renewal":       # العملاء المستحقّون للتجديد
                return self._send(200, panels.renewal_list(rcfg, rws, _days_arg(self._q("days"))))
            if path == "/api/renew/renewal.xlsx":   # قائمة التجديد Excel
                return self._send(200, raw=_renewal_xlsx(rws, rcfg, _days_arg(self._q("days"))),
                                  ctype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                  extra={"Content-Disposition":
                                         'attachment; filename="renewal-due.xlsx"'})
            if path == "/api/renew/harvest-status":
                if role != "admin":
                    return self._send(403, {"error": "للمدير فقط"})
                return self._send(200, {**_harvest,
                                        "saved": renew.harvest_stats(DATA_DIR)})
            if path == "/api/renew/pull-status":   # تقدّم السحب من سلة
                return self._send(200, {**pull_status_for(rws), "now": time.time(),
                                        "has_token": renew_pull_ready(st, rcfg)})
            if path == "/api/renew/queue":        # الطلبات: المعلّق والمنجز
                if role != "admin":
                    return self._send(403, {"error": "للمدير فقط"})
                db = renew.load_db(DATA_DIR)
                rows = sorted(db["claims"].values(), key=lambda r: r.get("at", ""), reverse=True)
                counts = {}
                for r in db["claims"].values():
                    counts[r.get("state", "?")] = counts.get(r.get("state", "?"), 0) + 1
                return self._send(200, {"rows": rows[:200], "counts": counts,
                                        "total": len(db["claims"]),
                                        "alert_at": db.get("alert_at", "")})
            if path == "/api/service/log":
                if role != "admin":
                    return self._send(403, {"error": "للمدير فقط"})
                rows = sorted(load_fulfillments().values(), key=lambda r: r.get("at", ""), reverse=True)[:100]
                return self._send(200, {"log": rows})
            if path == "/api/service/salla-status":   # حالة ربط سلة (الجلسة المشتركة)
                if role != "admin":
                    return self._send(403, {"error": "للمدير فقط"})
                cookie = salla_service_cookie(st)
                if not cookie:
                    return self._send(200, {"connected": False})
                out = {"connected": True, "cookies": len(salla_web.cookie_names(cookie))}
                try:
                    alive, why = salla_web.Session(cookie).alive()
                    out["alive"] = alive
                    if not alive:
                        out["alive_error"] = why
                    else:
                        try:
                            out["orders"] = len(salla_web.Session(cookie).recent_orders(25))
                        except Exception:
                            out["orders"] = None
                except Exception as e:
                    out["alive"] = False
                    out["alive_error"] = str(e)[:200]
                return self._send(200, out)
            if path == "/api/service/wa-status":
                if role != "admin":
                    return self._send(403, {"error": "للمدير فقط"})
                wa = st["service"].get("wa", {})
                if wa.get("type") != "http" or not wa.get("url"):
                    return self._send(200, {"applicable": False})
                base = _wa_base(wa)
                link = base + "/?" + urlencode({"key": wa.get("secret", "")})
                try:
                    rq = Request(base + "/status", headers={"Authorization": "Bearer " + wa.get("secret", "")})
                    with urlopen(rq, timeout=8) as r:
                        d = json.loads(r.read().decode("utf-8", "replace") or "{}")
                    return self._send(200, {"applicable": True, "connected": bool(d.get("connected")),
                                            "me": d.get("me", ""), "link": link})
                except Exception as e:
                    return self._send(200, {"applicable": True, "connected": False,
                                            "error": str(e)[:120], "link": link})
            self._send(404, {"error": "not found"})
        except Exception as e:
            self._send(500, {"error": str(e)})

    # ---------- HEAD ----------
    # ---------- إضافة Stremio ----------
    def _public_base(self):
        """أصل الموقع كما وصله الطلب (‏https خلف Traefik) — منه تُبنى روابط التثبيت في الصفحة والـmanifest."""
        host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or SITE_HOST).split(",")[0].strip()
        if not re.fullmatch(r"[A-Za-z0-9.\-]+(?::\d+)?|\[[0-9A-Fa-f:]+\](?::\d+)?", host):
            host = SITE_HOST
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        return ("https" if proto == "https" else "http") + "://" + host

    def _stremio_get(self, path):
        self._inject = False
        code, body, ctype, hdr = stremio_addon.handle(DATA_DIR, path, self._public_base(), stremio_cfg_label, stremio_token_ok,
                                                      stremio_route, stremio_lines, stremio_group_of,
                                                      client={"ip": self._client_ip(), "ua": self.headers.get("User-Agent", "")})
        return self._send(code, raw=body, ctype=ctype, extra=hdr)

    def _stremio_link(self):
        """الصفحة العامة: رسالة الاشتراك أو بياناته ← رابط التثبيت (بحدٍّ بالساعة لكل عنوان)."""
        if not stremio_addon.rate_ok(self._client_ip()):
            return self._send(429, {"ok": False, "error": "محاولات كثيرة من جهازك — انتظر ساعة ثم أعد المحاولة"})
        try:
            req = self._body()
        except ValueError:
            req = None
        if not isinstance(req, dict):
            return self._send(400, {"ok": False, "error": "طلب غير صالح"})
        code, res = stremio_addon.link(DATA_DIR, self._public_base(), req, stremio_allowed)
        return self._send(code, res)

    def _ext_cors(self):
        """ترويسات CORS لإضافة المتصفّح وحدها: أصلٌ chrome-extension:// (أو moz-extension://) على مسارات /api/renew/.
        الإضافة تملك صلاحية الأصل عادةً فلا تحتاجها، لكن حين لا تُمنح الصلاحية (أُغلقت نافذة الإذن) يمنع المتصفّح
        النداء بلا هذه الترويسات — والمصادقة Basic في كل نداءٍ على حالها، فلا يفتح هذا شيئًا لمن لا يملكها."""
        origin = str(self.headers.get("Origin") or "")
        path = self.path.split("?", 1)[0]
        if not origin.startswith(("chrome-extension://", "moz-extension://")) or "/api/renew/" not in path:
            return {}
        return {"Access-Control-Allow-Origin": origin, "Access-Control-Allow-Headers": "Authorization, Content-Type",
                "Access-Control-Allow-Methods": "GET, POST, OPTIONS", "Access-Control-Max-Age": "86400", "Vary": "Origin"}

    def do_OPTIONS(self):
        path = self.path.split("?", 1)[0]
        if self._ext_cors():                      # تمهيد (preflight) نداء الإضافة
            return self._send(204, raw=b"", ctype="text/plain")
        # Stremio Web يسأل الإضافة من نطاقٍ آخر: الإذن (CORS) لمساراتها وحدها
        if path.startswith(stremio_addon.PATH + "/"):
            return self._send(204, raw=b"", ctype="text/plain",
                              extra={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*",
                                     "Access-Control-Allow-Methods": "GET, OPTIONS", "Access-Control-Max-Age": "86400"})
        return self._send(404, raw=b"", ctype="text/plain")

    def do_HEAD(self):
        # BaseHTTPRequestHandler يرجع 501 لأي method غير معرّفة، وبعض الزواحف
        # والمراقبات تستعمل HEAD. نعيد ترويسات GET نفسها بلا جسم.
        self._head_only = True
        try:
            self.do_GET()
        finally:
            self._head_only = False




    def _renew_upload(self, st, ws, cfg=None):
        """يرفع المدير ملفات سلة (الطلبات والمنتجات معًا) فيُبنى الفهرس ويُعرض
        التحليل. الملفات لا تُحفظ على القرص — يُحفظ ما استُخلص منها فقط."""
        n = int(self.headers.get("Content-Length", 0) or 0)
        if n <= 0:
            return self._send(400, {"error": "لا ملفات"})
        if n > renew_import.MAX_UPLOAD:
            return self._send(413, {"error": "الحجم أكبر من %d ميغابايت"
                                             % (renew_import.MAX_UPLOAD // (1024 * 1024))})
        body = self.rfile.read(n)
        fields, files = renew_import.parse_multipart(self.headers.get("Content-Type", ""), body)
        files = [(fn, raw) for _, fn, raw in files if raw]
        if not files:
            return self._send(400, {"error": "لم يصل أي ملف"})
        yes = lambda k: str(fields.get(k, "")).lower() in ("1", "true", "on", "yes")
        ours = [(fn, raw) for fn, raw in files if renew_import.is_store_lines_file(raw)]
        if ours:                               # ملف «الاشتراكات المسحوبة» من الأداة: يُدمج مع المحفوظ
            units = []
            for _fn, raw in ours:
                units.extend(renew_import.read_store_lines(raw))
            if not units:
                return self._send(200, {"ok": False, "error": "لم يُقرأ أي اشتراك من الملف"})
            before = len(panels.load_store_lines(ws).get("lines", []))
            meta = {"source": "file", "with_credentials": sum(1 for u in units if u.get("username")),
                    "orders": len({u["order"] for u in units}), "skipped": {}}
            _pull_finish(units, meta, ws, cfg, yes("apply"), merge=True)
            total = len(panels.load_store_lines(ws).get("lines", []))
            return self._send(200, {"ok": True, "applied": yes("apply"), "merged": True,
                                    "read": len(units), "before": before, "total": total,
                                    "analysis": renew.load_analysis(ws), "index": renew.index_stats(ws)})
        try:
            units, meta, _prods, agg = renew_import.ingest(
                files, keep_unconfirmed=yes("keep_unconfirmed"),
                include_falcon=yes("include_falcon"))
        except Exception as e:
            return self._send(400, {"error": "تعذّرت قراءة الملفات: " + str(e)[:200]})
        if not units:
            return self._send(200, {"ok": False, "analysis": agg,
                                    "error": "لم يُقرأ أي طلب صالح من الملفات"})
        renew.save_analysis(ws, agg)
        panels.save_store_lines(ws, units)     # ليغذّي المقارنة من الملفات أيضًا
        applied = False
        if yes("apply"):                       # اعتماده فهرسًا تعمل عليه الصفحة العامة
            renew.save_index(ws, renew_import.build_index(units, meta))
            applied = True
        return self._send(200, {"ok": True, "applied": applied, "analysis": agg,
                                "index": renew.index_stats(ws)})

    # ---------- تجديد الاشتراك: عمليات المساحة (أدمن أو حساب لنفسه) ----------
    def _renew_admin(self, path, st, role, acct):
        req = self._body()
        rws, rown = renew_ws(role, acct)
        rcfg = renew_cfg(st, rown)
        racs = st["accounts"] if role == "admin" else ([acct] if acct else [])
        owner = rown or st                        # مالك الإعداد: acct للحساب، st للأدمن

        if path == "/api/renew/config":
            owner["renew"] = renew.clean_config(req.get("renew") or {}, rcfg)
            save_store(st)
            return self._send(200, {"ok": True, "renew": renew.redact_config(owner["renew"])})
        if path == "/api/renew/dup-connect":      # يربط بوابة أرشيف باللوحة (يُلغي «أرشيف فقط») ويجرّب الدخول
            a_ = next((a for a in racs if str(a.get("id")) == str(req.get("account_id"))), None)
            g_ = find_gate(a_, req.get("gate_id")) if a_ else None
            if not g_ or g_.get("mode") != "web":
                return self._send(400, {"error": "البوابة غير موجودة أو ليست بوابة ويب"})
            for k in ("panel_base", "panel_user", "panel_pass"):
                v = str(req.get(k) or "").strip() if k != "panel_pass" else str(req.get(k) or "")
                if v:
                    g_[k] = v.rstrip("/") if k == "panel_base" else v
            g_["archive_only"] = False
            if not str(g_.get("panel_base", "")).startswith(("http://", "https://")) or not g_.get("panel_user") or not g_.get("panel_pass"):
                return self._send(400, {"error": "رابط اللوحة واسم الدخول وكلمة المرور مطلوبة"})
            save_store(st)
            code_ = str(req.get("captcha") or "").strip()
            try:
                web_session(g_).login(captcha=code_ or None)
                return self._send(200, {"ok": True})
            except xm_web.CaptchaNeeded:
                return self._send(200, {"ok": False, "need_captcha": True,
                                        "error": "الكود غير صحيح" if code_ else ""})
            except xm_web.LoginFailed as e:
                return self._send(200, {"ok": False, "error": str(e)[:200]})
            except Exception as e:
                return self._send(502, {"error": str(e)[:300]})
        if path == "/api/renew/dup-rename":       # يغيّر اسم القديم لطلبٍ أُنشئ بديله ولم يُغيَّر قديمه
            try:
                code, body = dup_rename(racs, rcfg, rws, req)
            except xm_web.CaptchaNeeded:
                return self._send(200, {"need_captcha": True, "error": "اللوحة تطلب كابتشا: افتح صفحة الإنشاء ثم أعد المحاولة"})
            except Exception as e:
                return self._send(502, {"error": str(e)[:300]})
            return self._send(code, body)
        if path == "/api/renew/dup-send":         # يرسل رسالة بديلٍ عبر الرقم المربوط، أو يعلّمها مرسَلةً يدويًا
            order, idx = str(req.get("order") or ""), req.get("idx")
            msg = next((m for m in panels.dupe_messages(rws) if m["order"] == order and m["idx"] == idx), None)
            if not msg:
                return self._send(404, {"error": "لا رسالة بهذا الرقم"})
            text = str(req.get("text") or msg["text"])
            if req.get("mode") == "skip":       # تخطّيها المشغّل: تُغلق ولا تبقى «أكمل المعالجة» للأبد
                m = panels.set_dupe_msg(rws, order, idx, sent={"ok": True, "how": "skipped", "at": renew.now_iso()})
                return self._send(200, {"ok": True, "message": m})
            if req.get("mode") == "manual":     # فُتح واتساب يدويًا وأُرسلت من هناك
                m = panels.set_dupe_msg(rws, order, idx, text=text, sent={"ok": True, "how": "manual", "at": renew.now_iso()})
                panels.log_dup_send(rws, dict(msg, text=text), "manual", True)
                return self._send(200, {"ok": True, "message": m})
            if not msg.get("phone"):
                return self._send(400, {"error": "لا رقم جوال لهذا العميل — أرسلها يدويًا"})
            r, how = dup_wa_send(st, msg["phone"], text)
            ok = bool(r.get("ok")) and not r.get("dry")
            m = panels.set_dupe_msg(rws, order, idx, text=text,
                                    sent={"ok": ok, "how": how, "at": renew.now_iso(),
                                          "error": "" if ok else (r.get("error") or "لا رقم واتساب مربوط (وضع تجريبي)")})
            panels.log_dup_send(rws, dict(msg, text=text), how, ok, "" if ok else m["sent"]["error"])
            return self._send(200 if ok else 502, {"ok": ok, "message": m, "error": "" if ok else m["sent"]["error"]})
        if path == "/api/renew/host-job":         # يبدأ إرسال رسالة الهوست في الخلفية
            code, body = host_job_start(rws, req)
            return self._send(code, body)
        if path == "/api/renew/host-job-stop":
            code, body = host_job_stop(rws)
            return self._send(code, body)
        if path == "/api/renew/host-send":        # رسالة واحدة من الجماعية: عبر الرقم المربوط أو تعليمٌ يدوي
            phone, text = _wa_phone(req.get("phone")), str(req.get("text") or "").strip()
            if not phone or not text:
                return self._send(400, {"error": "الجوال والنص مطلوبان"})
            msg = {"order": "host:" + renew.norm_host(req.get("host")), "kind": "host",
                   "name": str(req.get("name") or ""), "phone": phone, "text": text}
            if req.get("mode") == "manual":
                panels.log_dup_send(rws, msg, "manual", True)
                return self._send(200, {"ok": True})
            r, how = dup_wa_send(st, phone, text)
            ok = bool(r.get("ok")) and not r.get("dry")
            err = "" if ok else (r.get("error") or "لا رقم واتساب مربوط (وضع تجريبي)")
            panels.log_dup_send(rws, msg, how, ok, err)
            return self._send(200 if ok else 502, {"ok": ok, "error": err, "how": how})
        if path == "/api/renew/users-status":     # حال يوزرات منشأة: بيع (في أي طلب) · بديل · لم يُبع
            return self._send(200, {"status": users_status(rcfg, rws, racs, req.get("users") or [], idx=renew_index(rcfg, rws, racs))})
        if path == "/api/renew/line-edit":        # يعدّل يوزر وباسورد اشتراكٍ على لوحته (مرح/كاسبر/فالكون) ثم في النظام
            try:
                code, body = line_edit(racs, rcfg, rws, req)
            except Exception as e:
                return self._send(502, {"error": str(e)[:300]})
            if body.get("ok"):
                d = panels.order_search(rcfg, rws, renew.norm_order(req.get("order")), idx=renew_index(rcfg, rws, racs))
                for r in d["rows"]:
                    r["new_months"] = panels.comp_months(r["days_left"], panels.COMP_DEFAULT)
                    upgrade_missing(racs, rws, r)
                    r["copy_line"] = line_copy(racs, r)
                    r["zero_code"] = zero_code(racs, r)
                body = dict(body, **d)
            return self._send(code, body)
        if path == "/api/renew/order-link":       # يربط طلبًا بيوزره (وكلمة مروره) في اشتراكات المتجر
            base = renew.load_index(rws).get("orders", {}).get(renew.norm_order(req.get("order")))
            if base:
                base = dict(base, order=renew.norm_order(req.get("order")))
            try:
                ln = panels.link_order(rws, req.get("order"), req.get("username"), req.get("password", ""),
                                       req.get("host", ""), replace=req.get("replace", ""), base=base)
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            d = panels.order_search(rcfg, rws, ln["order"], idx=renew_index(rcfg, rws, racs))
            row = next((r for r in d["rows"] if r["username"].lower() == ln["username"].lower()), None)
            for r in d["rows"]:
                r["new_months"] = panels.comp_months(r["days_left"], panels.COMP_DEFAULT)
                if r.get("done"):
                    r["copy"] = comp_copy(racs, r)
                upgrade_missing(racs, rws, r)
                r["copy_line"] = line_copy(racs, r)
                r["zero_code"] = zero_code(racs, r)
                r["new_host"] = current_host(racs, r) if r.get("state") not in ("replaced", "covered") and not r.get("done") else ""
            return self._send(200, {"ok": True, "row": row, **d})
        if path == "/api/renew/reply-link":       # يوزرٌ أُنشئ لصاحب شكوى: يُربط بالطلب ويُعاد الردّ جاهزًا
            code, body = reply_link(st, rcfg, rws, racs, req)
            return self._send(code, body)
        if path == "/api/renew/complaints-mark":  # «تم الردّ» على شكوى (يبقى عبر السحب التالي)
            return self._send(200, complaints_mark(rws, req))
        if path == "/api/renew/reply-create":     # شكوى بلا يوزر على اللوحة: يُنشأ له خطٌّ بالمتبقي (تجزئة) ويُربط بطلبه ويعود الردّ
            try:
                code, body = reply_create(st, rcfg, rws, racs, req)
            except xm_web.CaptchaNeeded:
                return self._send(200, {"need_captcha": True, "error": "اللوحة تطلب كابتشا: افتح صفحة الإنشاء ثم أعد المحاولة"})
            except xm_web.LoginFailed as e:
                return self._send(502, {"error": "فشل دخول اللوحة: %s" % str(e)[:120]})
            except Exception as e:
                return self._send(502, {"error": str(e)[:300]})
            return self._send(code, body)
        if path == "/api/renew/reply-send":       # يرسل ردّ الشكوى عبر الرقم المربوط أو يسجّله مرسَلًا يدويًا
            code, body = reply_send(st, rws, req)
            return self._send(code, body)
        if path == "/api/renew/comp-create":      # اشتراكٌ بالمتبقي + تعويض لصاحب طلبٍ مفقود يوزرُه
            try:
                code, body = comp_create(racs, rcfg, rws, req)
            except xm_web.CaptchaNeeded:
                return self._send(200, {"need_captcha": True, "error": "اللوحة تطلب كابتشا: افتح صفحة الإنشاء ثم أعد المحاولة"})
            except xm_web.LoginFailed as e:
                return self._send(502, {"error": "فشل دخول اللوحة: %s" % str(e)[:120]})
            except Exception as e:
                return self._send(502, {"error": str(e)[:300]})
            return self._send(code, body)
        if path == "/api/renew/dup-create":       # يوزر جديد لصاحب الطلب اللاحق في مبيعٍ مكرّر
            try:
                code, body = dup_create(racs, rcfg, rws, req)
            except xm_web.CaptchaNeeded:
                return self._send(200, {"need_captcha": True, "error": "اللوحة تطلب كابتشا: أنشئه من صفحة الحساب ثم أعد المحاولة"})
            except xm_web.LoginFailed as e:
                return self._send(502, {"error": "فشل دخول اللوحة: %s" % str(e)[:120]})
            except Exception as e:
                return self._send(502, {"error": str(e)[:300]})
            return self._send(code, body)
        if path == "/api/renew/listed":           # تعليم يوزرات «معروضة في سلة» يدويًا (أو إلغاؤه)
            n = panels.mark_listed(rws, req.get("usernames") or [], remove=bool(req.get("remove")),
                                   note=req.get("note", ""))
            return self._send(200, {"ok": True, "total": n})
        if path == "/api/renew/salla-codes":      # أكواد سلة المتاحة من الإضافة (دفعةً أو أكثر)
            prods = req.get("products") or []
            if not isinstance(prods, list):
                return self._send(400, {"error": "products مطلوبة"})
            return self._send(200, {"ok": True, **panels.save_salla_codes(rws, prods, reset=bool(req.get("reset")))})
        if path == "/api/renew/panel-feed":       # السحب من جهاز المشغّل عبر الإضافة
            return self._send(200, panel_feed(st, rws, rcfg, req))
        if path == "/api/renew/complaints-feed":  # سجل الشكاوى من جهاز المشغّل عبر الإضافة (صفحاتٌ خامًا ثم حفظ)
            return self._send(200, complaints_feed(rws, req))
        if path == "/api/renew/pull":             # سحب الطلبات من سلة مباشرة
            return self._send(200, start_renew_pull(
                st, rws, rcfg, with_history=req.get("with_history", True),
                apply_index=req.get("apply", True),
                max_months=max(0, int(req.get("max_months", 15) or 0)),
                fresh=bool(req.get("fresh"))))
        if path == "/api/renew/lines-export":
            return self._send(200, start_lines_export(st, rws, rcfg, racs, req.get("side", "source")))
        if path == "/api/renew/lines-cancel":
            _lines_job["cancel"] = True
            return self._send(200, {"ok": True})
        if path == "/api/renew/panels":           # حفظ لوحات المقارنة وهوستاتها
            cur = renew.normalize_config(rcfg)
            cur["panels"] = renew.normalize_panels(req.get("panels"))
            owner["renew"] = renew.clean_config(cur, rcfg)
            save_store(st)
            return self._send(200, {"ok": True,
                                    "panels": renew.normalize_config(owner["renew"])["panels"]})
        if path == "/api/renew/panel-cookie":     # ضبط كوكيز لوحة سلة وحدها — من إضافة المتصفح
            # طريق ثانٍ للصق «Copy as cURL»: الإضافة تقرأ كوكيز s.salla.sa من
            # المتصفّح وترسلها هنا (بترويسة Basic، فتمرّ بـ `_who` كأي أداة).
            # نضبط `panel_cookie` وحده ونُبقي بقية الإعداد كما هو عبر clean_config.
            raw = req.get("cookie") or req.get("curl") or ""
            cookie = salla_web.clean_cookie(raw)
            if not cookie:
                return self._send(400, {"error": "لا كوكيز في المُرسَل"})
            cur = renew.normalize_config(rcfg)
            cur["panel_cookie"] = cookie
            owner["renew"] = renew.clean_config(cur, rcfg)
            save_store(st)
            resp = {"ok": True, "cookies": len(salla_web.cookie_names(cookie))}
            if req.get("test"):                    # اختبار فوري اختياري للإضافة
                try:
                    alive, why = salla_web.Session(cookie).alive()
                    resp["alive"] = alive
                    if not alive:
                        resp["alive_error"] = why
                except Exception as e:
                    resp["alive"] = False
                    resp["alive_error"] = str(e)[:200]
            return self._send(200, resp)
        if path == "/api/renew/panels-pull":      # سحب يوزرات كل اللوحات المضبوطة
            return self._send(200, start_panels_pull(st, rws, rcfg, racs))
        if path == "/api/renew/panels-cancel":
            _panels_job["cancel"] = True
            return self._send(200, {"ok": True})
        if path == "/api/renew/pull-cancel":
            _pull["cancel"] = True
            return self._send(200, {"ok": True})

        # ---- خدمة العميل المشتركة: للأدمن فقط (طابور/حصاد/إنشاء على مرح) ----
        if role != "admin":
            return self._send(403, {"error": "هذه العملية للمدير فقط"})
        if path == "/api/renew/candidates":       # مرشّحو الخط لمن لا يعرف يوزره
            rec = renew.find_order(DATA_DIR, req.get("order", ""), req.get("phone", ""))
            if not rec:
                return self._send(404, {"error": "لا طلب بهذا الرقم والجوال"})
            return self._send(200, {"ok": True, "candidates": renew.match_candidates(
                DATA_DIR, rec.get("date"), rec.get("months"), rec.get("devices", 1))})
        if path == "/api/renew/harvest":
            return self._send(200, start_harvest(st, harvest_scope_args(req)))
        if path == "/api/renew/harvest-preview":   # كم سيُحصد قبل أن يبدأ
            _rows, counts = renew.harvest_scope(DATA_DIR, **harvest_scope_args(req))
            return self._send(200, {"ok": True, "counts": counts})
        if path == "/api/renew/harvest-cancel":
            _harvest["cancel"] = True
            return self._send(200, {"ok": True})
        if path == "/api/renew/harvest-retry":     # يُعاد على من لم يُعطِ شيئًا
            return self._send(200, {"ok": True, "kept": renew.harvest_reset(DATA_DIR)})
        if path == "/api/renew/run":              # تفريغ الطابور الآن
            return self._send(200, {"ok": True, "result": renew_run_queue(st)})
        if path == "/api/renew/retry":            # إعادة طلب متوقّف إلى الطابور
            key = str(req.get("key", ""))
            db = renew.load_db(DATA_DIR)
            rec = db["claims"].get(key)
            if not rec:
                return self._send(404, {"error": "لا طلب بهذا المفتاح"})
            if rec.get("state") == "done":
                return self._send(400, {"error": "منجز — لا يُعاد، وإلا أُنشئ يوزر ثانٍ"})
            rec["state"] = "queued"
            rec["attempts"] = 0
            db["claims"][key] = rec
            renew.save_db(DATA_DIR, db)
            return self._send(200, {"ok": True, "claim": rec})
        if path == "/api/renew/panel-test":       # أما زالت كوكيز اللوحة صالحة؟ (كوكيز المساحة ثم الأدمن)
            sess = renew_pull_session(st, rcfg)
            if not sess:
                return self._send(200, {"ok": False, "error": "لم تُلصق كوكيز اللوحة"})
            d = sess.diagnose()
            return self._send(200, {"ok": d["ok"], "error": "" if d["ok"] else d["verdict"],
                                    "detail": d, "cookies": len(salla_web.cookie_names(sess.cookie))})
        if path == "/api/renew/alert-test":       # اختبار بريد التنبيه
            ok, why = renew.alert_disconnect(DATA_DIR, {**renew.normalize_config(st.get("renew")),
                                                        "alert": {**renew.normalize_config(st.get("renew"))["alert"],
                                                                  "gap_minutes": 0}},
                                             "رسالة اختبار — لا انقطاع فعلي", len(renew.pending(DATA_DIR)))
            return self._send(200, {"ok": ok, "error": why})
        return self._send(404, {"error": "not found"})

    def _cup_page(self, t, path):
        """صفحات بطولة: صفحتها، وودجت المتجر، وصفحة مسابقتها، وصفحات مبارياتها — أو None."""
        if path == t.PATH:                      # صفحة البطولة: النتائج والمباريات وإعلان الاشتراكات
            code, body, age = t.render()
            return self._send(code, raw=body, ctype="text/html; charset=utf-8",
                              extra={"Cache-Control": f"public, max-age={age}"} if code == 200
                              else {"Retry-After": str(league.RETRY)})
        if path == t.PATH + "/widget":          # ودجت رئيسية متجر سلة (iframe): مباريات اليوم من البطولتين
            code, body, age = tournament.render_hub(HUB_CUPS, self._q("theme"))
            return self._send(code, raw=body, ctype="text/html; charset=utf-8",
                              extra={"Cache-Control": f"public, max-age={age}"} if code == 200
                              else {"Retry-After": str(league.RETRY)})
        if path == t.PREDICT:                   # صفحة المسابقة لكل بطولة صارت صفحةً واحدة للبطولتين
            return self._redirect(predict_page.PATH, 301)
        if path.startswith(t.PATH + "/"):       # صفحة مباراة من البطولة
            page = t.render_match(path[len(t.PATH) + 1:])
            if page and page[0] == "redirect":
                return self._redirect(page[1], 301)
            if page:
                code, body, age = page
                return self._send(code, raw=body, ctype="text/html; charset=utf-8",
                                  extra={"Cache-Control": f"public, max-age={age}"})
        return None

    # ---------- مسابقة التوقّعات ----------
    def _contest_public(self):
        m = cup_match(self._q("m"))
        rec = contest.load(DATA_DIR, self._q("m"))
        if rec and m and contest.due(rec, m):          # زائرٌ سبق الدورة بعد صافرة النهاية
            rec, drawn = contest.settle(DATA_DIR, m["id"], m)
            if drawn:
                threading.Thread(target=contest_notify, args=(rec,), daemon=True).start()
        d = contest.public(rec, m) if rec else {"ok": True, "state": "off"}
        if (d.get("match") or {}).get("ts"):
            d["when"] = tournament.when_label(d["match"]["ts"])
        if d.get("state") == "open":                 # التسجيل برسالة واتساب: أرقم المسابقة متصل؟
            d["reg"] = bool(contest_wa_number())
        return self._send(200, d)

    def _contest_start(self):
        if int(self.headers.get("Content-Length", 0) or 0) > 4096:
            return self._send(413, {"error": "طلب كبير"})
        try:
            form = self._body()
        except ValueError:
            return self._send(400, {"error": "طلب غير صالح"})
        if not isinstance(form, dict):
            return self._send(400, {"error": "طلب غير صالح"})
        wa = contest_wa_number()
        if not wa:
            return self._send(503, {"error": "التسجيل عبر واتساب متوقّفٌ الآن. حاول بعد قليل."})
        code, res = contest.start(DATA_DIR, cup_match(form.get("m")), form, self._client_ip())
        if code == 200:
            res["wa"] = wa
            res["url"] = f"https://wa.me/{wa}?text={quote(res['text'], safe='')}"
        return self._send(code, res)

    def _store_mail_ok(self):
        """مفتاح المتجر المشترك (‏STORE_MAIL_SECRET، ترويسة x-mail-secret) لواجهة بريد الحسابات. بلا مفتاح مضبوط = مغلقة."""
        sec = os.environ.get("STORE_MAIL_SECRET", "").encode()
        got = (self.headers.get("x-mail-secret") or "").encode()
        return bool(sec) and hmac.compare_digest(got, sec)

    def _store_mail_known(self):
        """المتجر يسجّل عنوان حساب (‏{address}) ليقبله المستقبِل."""
        if not self._store_mail_ok():
            return self._send(401, {"ok": False, "error": "unauthorized"})
        try:
            body = self._body()
            added = mail_inbox.register(DATA_DIR, (body or {}).get("address"), mail_domains())
        except (ValueError, AttributeError) as e:
            return self._send(400, {"ok": False, "error": str(e)})
        return self._send(200, {"ok": True, "added": added, "receiving": bool(MAIL_PORT)})

    def _store_mail_inbox(self):
        """رسائل عنوانٍ سجّله المتجر (الأحدث أولًا) بنصها وروابطها."""
        if not self._store_mail_ok():
            return self._send(401, {"ok": False, "error": "unauthorized"})
        addr = self._q("address").strip().lower()
        if not mail_inbox.is_registered(DATA_DIR, addr):
            return self._send(404, {"ok": False, "error": "unknown address"})
        return self._send(200, {"ok": True, "messages": mail_inbox.messages(DATA_DIR, addr)})

    def _contest_inbound(self):
        """من خدمة واتساب النظام اللوجستي: رسالةٌ خاصة وصلت رقم المسابقة ({sender_number, body,
        sent_at}، موقَّعة بـ X-Reader-Token). رسالة التوقّع تُسجَّل ويُردّ على مرسلها من رقم المسابقة،
        وما عداها يُجاب عنه بـ ignored فلا يُردّ على أحد."""
        tok = contest.reader_config(DATA_DIR)["token"].encode()
        got = (self.headers.get("X-Reader-Token") or "").encode()
        if not tok or not hmac.compare_digest(got, tok):
            return self._send(401, {"ok": False, "error": "unauthorized"})
        n = int(self.headers.get("Content-Length", 0) or 0)
        if n > 65536:                   # صورةٌ أو ملف (حتى 5MB): ليس توقّعًا — يُقرأ ويُهمل، فلا تعيده الخدمة
            if n > 16 * 1024 * 1024:
                self.close_connection = True
                return self._send(413, {"ok": False, "error": "too large"})
            while n > 0:
                chunk = self.rfile.read(min(n, 65536))
                if not chunk:
                    break
                n -= len(chunk)
            return self._send(200, {"ok": True, "status": "ignored"})
        try:
            body = self._body()
        except ValueError:
            return self._send(400, {"ok": False, "error": "bad json"})
        if not isinstance(body, dict) or body.get("type") == "ping":    # فحص الخدمة لرابطنا
            return self._send(200, {"ok": True, "status": "ok"})
        if body.get("type") == "ack":                   # إيصال تسليمٍ/قراءةٍ لرسالةٍ أرسلناها
            return self._send(200, {"ok": True, "status": "ignored"})
        ms = {m["id"]: m for m in cup_matches()[0]}
        res = contest.confirm(DATA_DIR, body.get("body"), body.get("sender_number"), body.get("sent_at"), ms,
                              contest_link)
        if res.get("reply"):                          # الردّ بعد إجابة الخدمة، لا قبلها
            threading.Thread(target=reader_send, args=(contest.norm_phone(body.get("sender_number")), res["reply"]),
                             daemon=True).start()
        return self._send(200, {"ok": True, "status": "ignored" if res["status"] == "ignored" else "ok",
                                "contest": res["status"]})

    # ---------- إحصائيات الدليل ----------
    def _days(self, default=30):
        try:
            return max(1, min(int(self._q("days") or default), 400))
        except ValueError:
            return default

    def _analytics_get(self, path):
        if path == "/api/analytics/report":             # أعداد المدة: الزوّار والصفحات والمصادر والأحداث…
            r = analytics.report(DATA_DIR, self._days())
            r["products"] = {k: v[0] for k, v in guide_pages.PRODUCTS.items()}
            r["site"] = "https://" + SITE_HOST
            return self._send(200, r)
        if path == "/api/analytics/summary":            # بطاقة رئيسية اللوحة: زوّار اليوم ومن في الموقع الآن
            return self._send(200, analytics.summary(DATA_DIR))
        if path == "/api/analytics/settings":           # المعرّفات، وحال ربط جوجل، وIndexNow، وصفحات الموقع
            s = analytics.public_settings(DATA_DIR)
            s.update(site=SITE_HOST, pages=[p for p, _ in site_pages()])
            return self._send(200, s)
        if path == "/api/analytics/google":             # Google Analytics وSearch Console (محفوظةً دقائق)
            creds = analytics.google_creds(DATA_DIR)
            if not creds:
                return self._send(200, {"ok": False, "connected": False})
            r = google_api.report(creds, self._days(28), SITE_HOST, fresh=self._q("fresh") == "1")
            r["connected"] = True
            return self._send(200, r)
        return self._send(404, {"error": "not found"})

    def _analytics_post(self, path):
        body = self._body()
        if path == "/api/analytics/tags":               # GA4 وGTM وClarity والبيكسلات ووسما التحقّق
            return self._send(200, {"ok": True, "tags": analytics.save_tags(DATA_DIR, body)})
        if path == "/api/analytics/google":             # مفتاح حساب الخدمة (يُشفَّر) ورقم الخاصية والموقع
            g = analytics.save_google(DATA_DIR, body, google_api.load_key)
            google_api.clear_cache()
            return self._send(200, {"ok": True, "google": g})
        creds = analytics.google_creds(DATA_DIR)
        if path == "/api/analytics/google-check":       # «اختبر الربط»: الخصائص والمواقع التي يراها الحساب
            if not creds:
                return self._send(400, {"error": "ألصق ملف مفتاح حساب الخدمة أولًا"})
            return self._send(200, google_api.check(creds))
        if path == "/api/analytics/sitemaps":           # إرسال خريطتي الموقع إلى Search Console
            if guide_pages.RETIRED:
                return self._send(400, {"error": "الدليل أُوقف (الشروحات في المتجر): لا خرائط تُرسل"})
            if not creds or not creds.get("site"):
                return self._send(400, {"error": "اربط Search Console أولًا (الحساب والموقع)"})
            try:
                res = google_api.send_sitemaps(creds, [f"https://{SITE_HOST}/sitemap.xml",
                                                       f"https://{SITE_HOST}/store-sitemap.xml"])
            except google_api.GoogleError as e:
                return self._send(200, {"ok": False, **e.as_dict()})
            return self._send(200, {"ok": all(r["ok"] for r in res), "results": res})
        if path == "/api/analytics/indexnow":           # IndexNow: الإرسال اليومي، و«أرسل كل الصفحات الآن»
            if "auto" in body:
                analytics.set_indexnow_auto(DATA_DIR, body.get("auto"))
            res = None
            if body.get("submit") and guide_pages.RETIRED:
                return self._send(400, {"error": "الدليل أُوقف (الشروحات في المتجر): لا صفحات تُرسل إلى IndexNow"})
            if body.get("submit"):
                res = analytics.submit(DATA_DIR, SITE_HOST, [f"https://{SITE_HOST}{p}" for p, _ in site_pages()])
            return self._send(200, {"ok": res["ok"] if res else True, "result": res,
                                    "indexnow": analytics.public_settings(DATA_DIR)["indexnow"]})
        return self._send(404, {"error": "not found"})

    def _client_ip(self):
        h = self.headers
        return (h.get("CF-Connecting-IP") or h.get("X-Real-IP") or (h.get("X-Forwarded-For") or "").split(",")[0]
                or self.client_address[0]).strip()

    def _hit(self):
        """سكربت الصفحة يرسل زيارةً أو حدثًا ← 204 دائمًا (ما لا يُحسب لا يُقال لمرسله)."""
        n = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(min(n, analytics.MAX_BODY + 1)) if n > 0 else b""
        own = {h for h in (SITE_HOST, ADMIN_HOST,
                           self._bare_host(self.headers.get("X-Forwarded-Host") or self.headers.get("Host"))) if h}
        analytics.hit(DATA_DIR, raw, self.headers, self._client_ip(), own)
        return self._send(204, raw=b"", ctype="text/plain")

    def _contest_admin_get(self, path):
        if path == "/api/contest/admin/summary":       # أرقام لوحة الإدارة: من الملخّصات وحدها، بلا ESPN ولا واتساب
            summ = contest.summaries(DATA_DIR).values()
            live = [s for s in summ if s["on"] and not s["draw"] and not s["void"]]
            return self._send(200, {"ok": True, "active": len(live), "predictions": sum(s["count"] for s in summ),
                                    "done": sum(1 for s in summ if s["draw"]),
                                    "winners": sum(len(s.get("won") or []) for s in summ)})
        ms, feed_ok = cup_matches()
        if path == "/api/contest/admin":
            rows = contest.admin_rows(DATA_DIR, ms)
            tv = tv_map()
            for r in rows:
                r["when"] = tournament.when_label(r["match"]["ts"]) if r["match"].get("ts") else ""
                r["tv"] = contest.channel_for(tv, r["eid"], contest.cup_path(r["match"]))   # للعرض والرسالة
                r["tv_own"] = tv.get(r["eid"], "")                                       # ما كُتب لها وحدها
            return self._send(200, {"ok": True, "rows": rows, "feed": feed_ok or bool(ms),
                                    "channels": sorted({v for v in tv.values() if v} | set(contest.TV_SUGGEST)),
                                    "cups": [{"path": t.PATH, "name": t.CUP["name"], "tv": tv["cup:" + t.PATH],
                                              "default": t.CUP.get("tv", "")} for t in HUB_CUPS],
                                    "settings": contest.load_settings(DATA_DIR), "reader": self._reader_view(),
                                    "announce": tournament.announcement(rows),
                                    "announce_by": {r["eid"]: tournament.announcement([r]) for r in rows
                                                    if r["state"] == "open"}})
        if path == "/api/contest/admin/wa":            # حال ربط رقم المسابقة (والـ QR ما دام ينتظر)
            return self._send(200, {"ok": True, **self._reader_view()})
        if path == "/api/contest/admin/products":      # منتجات المتجر لاختيار الجائزة
            items, source, error = store_products(load_store(), fresh=self._q("fresh") == "1")
            return self._send(200, {"ok": bool(items), "products": items, "source": source, "error": error})
        if path == "/api/contest/admin/match":
            eid = contest.eid_of(self._q("m"))
            d = contest.admin_detail(DATA_DIR, eid, next((x for x in ms if x["id"] == eid), None))
            if not d:
                return self._send(404, {"error": "لا مسابقة على هذه المباراة"})
            if d["match"].get("ts"):
                d["when"] = d["public"]["when"] = tournament.when_label(d["match"]["ts"])
            d["link"] = contest_link(d)
            rec = contest.load(DATA_DIR, eid)
            d["post_text"] = contest.winners_post(rec, d["link"], f"https://{SITE_HOST}/predict")
            ch = content.channel(DATA_DIR)
            d["channel"] = {"linked": bool(ch["jid"]), "name": ch["name"], "role": ch["role"]}
            return self._send(200, d)
        if path == "/api/contest/admin/gates":          # الحسابات وبواباتها لهدية الفائز
            return self._send(200, {"ok": True, "accounts": gift_targets(), "last": contest.last_gift(DATA_DIR)})
        if path == "/api/contest/admin/packages":       # باقات بوابةٍ لهدية الفائز (من اللوحة نفسها)
            acct, gate = gift_gate(load_store(), self._q("a"), self._q("g"))
            if not gate:
                return self._send(404, {"error": "اختر الحساب والبوابة"})
            try:
                return self._send(200, {"ok": True, "packages": gift_packages(acct, gate),
                                        "split": bool(split_on(acct) and split_gate_ok(gate)),
                                        "slices": list(split_subs.SLICES), "max_slice": split_subs.MAX_SLICE})
            except Exception as e:
                return self._send(502, {"error": gift_error(e, acct, gate)})
        if path == "/api/contest/admin/export.xlsx":      # التوقّعات Excel: مباراةٌ أو كلها
            eid = contest.eid_of(self._q("m"))
            raw = xlsx_write.build_xlsx(contest.export_sheets(DATA_DIR, eid))
            return self._send(200, raw=raw, ctype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              extra={"Content-Disposition": f'attachment; filename="contest-{eid or "all"}.xlsx"'})
        return self._send(404, {"error": "not found"})

    @staticmethod
    def _reader_view():
        r = reader_status(fresh=True)
        return {"configured": r["configured"], "embedded": contest.reader_config(DATA_DIR)["embedded"],
                "status": r.get("status", ""), "number": r.get("number", ""),
                "qr": r.get("qr") if r.get("status") == "qr" else None, "error": r.get("error", "")}

    def _content_upload(self):
        """ملف M3U في جسم الطلب كما هو (أو مضغوطًا gzip من صفحة المدير) — يُقرأ وهو يصل، فلا يُحفظ
        الملف ولا يُحمَّل كله في الذاكرة."""
        key = content.key_ok(self._q("s"))
        try:
            left = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            left = 0
        if not key or left <= 0:
            return self._send(400, {"error": "اختر ملف M3U"})
        box = [left]

        def read(n):
            if box[0] <= 0:
                return b""
            b = self.rfile.read(min(n, box[0]))
            if not b:                           # انقطع الرفع: لا يُحفظ نصف الملف على أنه كله
                raise ValueError("انقطع الرفع قبل أن يكتمل — أعد المحاولة")
            box[0] -= len(b)
            return b
        try:
            res = content.ingest(DATA_DIR, key, read, "file", self._q("name"))
        except content.Busy:
            self.close_connection = True
            return self._send(409, {"error": "يُقرأ ملف هذا السيرفر الآن، انتظر حتى ينتهي"})
        except ValueError as e:
            self.close_connection = True
            return self._send(400, {"error": str(e)})
        return self._send(200, {"ok": True, "result": res, **content_state()})

    def _content_admin_post(self, path):
        if path == "/api/content/admin/upload":
            return self._content_upload()
        body = self._body()
        key = content.key_ok(body.get("s"))
        try:
            if path == "/api/content/admin/url":            # رابط M3U: يُحفظ مشفَّرًا ويُسحب الآن ثم كل يوم
                if content.set_url(DATA_DIR, key, body.get("url")):
                    content.start_refresh(DATA_DIR, key)
            elif path == "/api/content/admin/refresh":      # «اسحب الآن»
                content.start_refresh(DATA_DIR, key)
            elif path == "/api/content/admin/hide":         # إخفاء قسمٍ من الصفحة العامة أو إظهاره
                content.set_hidden(DATA_DIR, key, body.get("g"), bool(body.get("hidden")))
            elif path == "/api/content/admin/allow":        # عرض ما أسقطه مرشّح الكبار خطأً (مسلسلٌ كله أو قسم)، أو إلغاؤه
                if content.set_allow(DATA_DIR, key, body.get("kind"), body.get("name"), bool(body.get("on", True))):
                    try:
                        content.start_refresh(DATA_DIR, key)   # يظهر الآن بسحبٍ جديد
                    except content.Busy:
                        pass                                    # سحبٌ جارٍ: يأخذ به التالي
            elif path == "/api/content/admin/server":       # إضافة سيرفر أو تعديل اسمه ورابط شرائه
                content.save_server(DATA_DIR, body)
            elif path == "/api/content/admin/move":         # ترتيب السيرفرات في الصفحة
                content.move_server(DATA_DIR, key, int(body.get("dir") or 0))
            elif path == "/api/content/admin/clear":        # مسح محتوى السيرفر (و«drop» يحذفه من القائمة)
                content.clear(DATA_DIR, key, drop=bool(body.get("drop")))
            elif path == "/api/content/admin/alert":        # من يصله تنبيه الكبار: بريدٌ ورقم واتساب
                mail, wa = str(body.get("mail") or "").strip(), contest.norm_phone(body.get("wa") or "")
                if mail and not re.fullmatch(r"[^@\s<>,;\"']+@[^@\s<>,;\"']+\.[^@\s<>,;\"'.]{2,}", mail):
                    raise ValueError("اكتب بريدًا صحيحًا")
                if wa and not contest.phone_ok(wa):
                    raise ValueError("رقم واتساب غير صحيح — مثل 05xxxxxxxx أو رقمٌ دوليٌّ بمفتاح دولته")
                content.save_alert_to(DATA_DIR, mail, wa)
            elif path == "/api/content/admin/alert-test":   # رسالةٌ تجريبية بالطريقين
                res = content_send("تجربة تنبيه محتوى الكبار",
                                   "رسالةٌ تجريبية من صفحة محتوى السيرفرات: إن وصلتك فتنبيه محتوى الكبار يصل إليك هنا.")
                return self._send(200, {"ok": True, "test": res, **content_state()})
            elif path == "/api/content/admin/channel":      # قناة واتساب: رابطها والسيرفرات وساعة المنشور وتفعيله
                err = content_channel_save(body)
                if err:
                    raise ValueError(err)
            elif path == "/api/content/admin/channel-preview":   # المنشور كما سيُنشر (أو ما جدّ في آخر أيام)، وإلى واتسابي
                try:
                    days = max(0, int(body.get("days") or 0))
                except (TypeError, ValueError):
                    days = 0
                pv = content.channel_preview(DATA_DIR, body.get("servers"), days)
                out = {"ok": True, "preview": pv}
                if body.get("me"):
                    wa = content_alert_to()[1]
                    if not wa:
                        out["me"] = {"ok": False, "error": "لا رقم واتساب لك — احفظه في «تنبيه محتوى الكبار» أسفل الصفحة"}
                    elif not pv["text"]:
                        out["me"] = {"ok": False, "to": wa, "error": "لا جديد في المعاينة يُرسل"}
                    else:                       # كما في القناة: رسالةٌ لكل سيرفر
                        for i, post in enumerate(pv["posts"]):
                            if i:
                                time.sleep(1)
                            r = reader_send(wa, post["text"])
                            if not r.get("ok"):
                                out["me"] = {"ok": False, "to": wa, "error": _reader_error(r)[:200]}
                                break
                        else:
                            out["me"] = {"ok": True, "to": wa}
                return self._send(200, out)
            elif path == "/api/content/admin/channel-post":  # «انشر الآن»: ما جدّ منذ آخر منشور، في القناة
                res = content.channel_run(DATA_DIR, manual=True)
                return self._send(200 if res.get("ok") else 400,
                                  {"ok": bool(res.get("ok")), "post": res, **content_state(),
                                   **({} if res.get("ok") else {"error": res.get("error") or "تعذّر النشر"})})
            elif path == "/api/content/admin/store":         # أعداد المحتوى في المتجر: المنتجات وسيرفراتها، والتحديث التلقائي
                store_sync.save(DATA_DIR, body)
            elif path == "/api/content/admin/store-auth":    # ربط سلة: تطبيقٌ يتجدّد رمزه، أو رمزٌ يُلصق — ثم يُجرَّب
                store_sync.save_auth(DATA_DIR, body)
                if not body.get("clear"):
                    return self._send(200, {"ok": True, "check": store_sync.check(DATA_DIR), **content_state()})
            elif path == "/api/content/admin/store-check":   # «جرّب الربط»: منتجٌ واحد من المتجر بالرمز
                return self._send(200, {"ok": True, "check": store_sync.check(DATA_DIR), **content_state()})
            elif path == "/api/content/admin/store-products":   # منتجات المتجر للربط: بحثٌ، أو ما يطابق أسماء السيرفرات
                return self._send(200, store_sync.catalog(DATA_DIR, body.get("q")))
            elif path == "/api/content/admin/store-preview":    # ما سيتغيّر في وصف كل منتج — بلا كتابة
                ids = body.get("ids") if isinstance(body.get("ids"), list) else None
                return self._send(200, store_sync.preview(DATA_DIR, ids))
            elif path == "/api/content/admin/seo-build":     # «ابنِ طبقة الكيانات الآن»: في الخلفية، وبناءٌ واحد في وقته
                started = seo_build.start_build(DATA_DIR, force=bool(body.get("force", True)))
                return self._send(200, {"ok": True, "started": started, **seo_build.stats(DATA_DIR, light=True)})   # ردٌّ فوري: لا انتظار للأعداد
            elif path == "/api/content/admin/seo-key":       # مفتاح TMDB: يُحفظ مشفَّرًا ولا يُعرض
                con = seo_db.connect(DATA_DIR)
                try:
                    seo_sources.set_tmdb_key(con, DATA_DIR, body.get("key") or "")
                finally:
                    con.close()
                return self._send(200, {"ok": True, **seo_sources.state(DATA_DIR)})
            elif path == "/api/content/admin/seo-run":       # دفعة إثراءٍ الآن خارج النافذة (في الخلفية)
                started = seo_sources.start_run(DATA_DIR, int(body.get("limit") or 0) or None)
                return self._send(200, {"ok": True, "started": started, **seo_sources.state(DATA_DIR)})
            elif path == "/api/content/admin/seo-probe":     # الفحص الأولي: ماذا تعطي كل لوحة (يتصل باللوحات الآن)
                return self._send(200, {"ok": True, "probe": seo_sources.probe(DATA_DIR, int(body.get("n") or 20))})
            elif path == "/api/content/admin/seo-normalize": # قرار المالك: تثبيت معرّف TMDB المُتحقَّق على صفّ كيانٍ واحد ونسخ حقوله (لا دمج/انقسام/رابط/تحويل)
                try:
                    res = seo_sources.normalize_identity(DATA_DIR, int(body.get("id")), int(body.get("tmdb_id")))
                except (TypeError, ValueError) as e:
                    return self._send(400, {"error": f"معرّفان رقميان مطلوبان: {e}"})
                return self._send(200 if res.get("ok") else 409, res)
            elif path == "/api/content/admin/seo-scan":      # فحص السكّان كاملًا (قراءةٌ صرفة): ابدأ/استأنف · أوقف مؤقتًا · ابدأ من جديد
                act = str(body.get("action") or "start")
                if act == "pause":
                    seo_scan.pause(DATA_DIR); started = False
                elif act == "reset":
                    seo_scan.pause(DATA_DIR)
                    try:
                        os.remove(seo_scan.path_(DATA_DIR))
                    except OSError:
                        pass
                    started = False
                else:
                    started = seo_scan.start(DATA_DIR, resume=True)
                return self._send(200, {"ok": True, "started": started, **seo_scan.state(DATA_DIR)})
            elif path == "/api/content/admin/seo-release":   # النشر الإنتاجي: go (4←5←6←7) · phase4…phase7 · batch · expand · final — في الخلفية، بوابةٌ فاشلة = STOP
                act = str(body.get("action") or "")
                if act not in ("go", "phase4", "phase5", "phase6", "phase7", "extras", "batch", "expand", "expand_start", "expand_stop", "pipeline_start", "auto_publish", "notify_test", "final"):
                    return self._send(400, {"error": "action غير معروف"})
                if act in ("go", "phase4") and not re.fullmatch(r"\d{8}T\d{6}Z", str(body.get("snapshot") or "")):
                    return self._send(400, {"error": "معرّف اللقطة (نقطة الاستئناف) مطلوب: مثل 20261003T004434Z"})
                if act == "expand_stop":                   # إيقاف مهمة التوسيع: فوري (تتوقف قبل الدفعة التالية)
                    seo_release.job_stop(DATA_DIR)
                    return self._send(200, {"ok": True, "started": False, **seo_release.status(DATA_DIR)})
                if act == "notify_test":                   # بريدٌ تجريبي: للتحقق من أن نتيجة النشر الآلي ستصل
                    r_ = seo_notify_mail("✔ SEO — بريدٌ تجريبي", "هذا اختبار: ستصلك نتيجة النشر الآلي اليومي (الواحدة صباحًا بتوقيت السعودية) على هذا البريد، اكتملت أو فشلت.")
                    return self._send(200 if r_.get("ok") else 400, {"ok": bool(r_.get("ok")), "to": r_.get("to"), "error": r_.get("error")})
                if act == "auto_publish":                  # نشرٌ آلي لما يُضاف من محتوى: يُفعَّل/يُوقف
                    con_ = seo_db.connect(DATA_DIR)
                    try:
                        seo_db.set_setting(con_, "auto_publish", bool(body.get("on")))
                    finally:
                        con_.close()
                    return self._send(200, {"ok": True, "started": False, **seo_release.status(DATA_DIR)})
                if act == "pipeline_start":                # زرٌّ واحد: الإطلاق (4←7) ثم التوسيع الآلي والقوائم والفحص حتى النفاد ثم الحزمة النهائية
                    if not (seo_release.bundle_meta(DATA_DIR) or {}).get("bundle_id") or seo_release.snapshot_urls(DATA_DIR) is None:
                        return self._send(400, {"ok": False, "error": "لا لقطة في مجلد المراجعة — أنتج «ملفات المراجعة» أولًا"})
                    con_ = seo_db.connect(DATA_DIR)
                    try:
                        seo_db.set_setting(con_, "auto_publish", True)         # وبعد الاكتمال يستمر النشر الآلي لكل ما يُضاف لاحقًا
                    finally:
                        con_.close()
                    seo_release.job_start(DATA_DIR, int(body.get("n") or 300), 500, True, True, int(body.get("every") or 5), True, notify=True, trigger="manual")
                    act = "expand_job"
                if act == "expand_start":                  # مهمةٌ محفوظة تكمل بنفسها بعد إعادة النشر إن طُلب
                    seo_release.job_start(DATA_DIR, int(body.get("n") or 100), int(body.get("max") or 5), bool(body.get("auto", True)), bool(body.get("autopilot")), int(body.get("every") or 5))
                    act = "expand_job"
                started = seo_release.start(DATA_DIR, act, snapshot=body.get("snapshot"), expected=int(body["expected"]) if body.get("expected") else None,
                                            http=bool(body.get("http")), n=int(body.get("n") or 100), max=int(body["max"]) if body.get("max") else None)
                return self._send(200, {"ok": True, "started": started, **seo_release.status(DATA_DIR)})
            elif path == "/api/content/admin/seo-bundle":    # «أنتج ملفات المراجعة»: probe · sample · report · search-report في الخلفية
                started = seo_sources.start_bundle(DATA_DIR, int(body.get("n") or 20))
                return self._send(200, {"ok": True, "started": started, **seo_sources.bundle_state(DATA_DIR)})
            elif path == "/api/content/admin/seo-sample":    # عيّنة 30 عملًا حقيقيًّا: تُثرى الآن (وحدها) وتقريرها الكامل — قبل الإثراء الجماعي
                return self._send(200, {"ok": True, "sample": seo_sources.sample(DATA_DIR, body.get("spec") if isinstance(body.get("spec"), dict) else None)})
            elif path == "/api/content/admin/seo-entity":    # لوحة التحكم (المرحلة 5): بحث · تجاوز · حقول يدوية · رابط · ربط TMDB · دمج
                act = str(body.get("action") or "")
                try:
                    if act == "search":
                        return self._send(200, {"ok": True, "results": seo_admin.search(DATA_DIR, body.get("q"))})
                    if act == "get":
                        return self._send(200, {"ok": True, "entity": seo_admin.get(DATA_DIR, body.get("id"))})
                    if act == "override":
                        seo_admin.set_override(DATA_DIR, body.get("id"), str(body.get("lang") or ""), body.get("fields") or {})
                    elif act == "fields":
                        seo_admin.set_fields(DATA_DIR, body.get("id"), body.get("fields") or {})
                    elif act == "slug":
                        seo_admin.set_slug(DATA_DIR, body.get("id"), body.get("slug"))
                    elif act == "tmdb":
                        seo_admin.link_tmdb(DATA_DIR, body.get("id"), body.get("tmdb_id"))
                    elif act == "merge":
                        seo_admin.merge(DATA_DIR, body.get("loser"), body.get("winner"))
                    else:
                        return self._send(400, {"ok": False, "error": "إجراء غير معروف"})
                except (ValueError, TypeError) as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                return self._send(200, {"ok": True, "entity": seo_admin.get(DATA_DIR, body.get("id") or body.get("winner"))})
            elif path == "/api/content/admin/seo-guide":     # دليل الأهل: دليل العمل · مشاهده · بلاغات الزوار · اعتماد/رفض · استيراد
                try:
                    return self._send(200, seo_guide.admin(DATA_DIR, body))
                except (ValueError, TypeError) as e:
                    return self._send(400, {"ok": False, "error": str(e)})
            elif path == "/api/content/admin/seo-visibility":  # عيّنة فحص فهرسة قوقل للصفحات المعتمدة (في الخلفية؛ حصة URL Inspection يومية)
                ok, why = seo_release.gsc_sample_start(DATA_DIR, body.get("n") or 40)
                return self._send(200 if ok else 400, {"ok": ok, "error": why} if not ok else {"ok": True, **seo_release.visibility(DATA_DIR)})
            elif path == "/api/content/admin/seo-audit":     # فحص عيّنة صفحات المعاينة (status · canonical · hreflang · schema · روابط…)
                return self._send(200, {"ok": True, "audit": seo_pages.audit(DATA_DIR, int(body.get("n") or 30))})
            elif path == "/api/content/admin/seo-settings":  # إعدادات الطبقة (عتبات، نافذة، شروط الفهرسة…)
                con = seo_db.connect(DATA_DIR)
                try:
                    for k, v in (body.get("settings") or {}).items():
                        if k in seo_db.SECRET_SETTINGS:
                            continue
                        seo_db.set_setting(con, k, v)
                finally:
                    con.close()
                return self._send(200, {"ok": True, **seo_build.stats(DATA_DIR)})
            elif path == "/api/content/admin/store-run":     # «حدّث الآن»: يكتب في المنتجات ويعتمدها، فتُحدَّث بعده وحدها
                ids = body.get("ids") if isinstance(body.get("ids"), list) else None
                res = store_sync.run(DATA_DIR, ids, manual=True, force=bool(body.get("force")))
                return self._send(200 if "results" in res else 409,
                                  {"ok": bool(res.get("ok")), "run": res, **content_state(),
                                   **({"error": res["error"]} if res.get("error") else {})})
            else:
                return self._send(404, {"error": "not found"})
        except content.Busy:
            return self._send(409, {"error": "يُقرأ ملف هذا السيرفر الآن، انتظر حتى ينتهي"})
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        return self._send(200, {"ok": True, **content_state()})

    def _contest_admin_post(self, path):
        if path == "/api/contest/admin/channel":         # تهنئة الفائزين في القناة مع فيديو الفرز
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n > CHANNEL_VIDEO_MAX * 4 // 3 + 64 * 1024:
                self.close_connection = True
                return self._send(413, {"error": "الفيديو أكبر من %d ميغابايت" % (CHANNEL_VIDEO_MAX // (1024 * 1024))})
            req = self._body()
            rec = contest.load(DATA_DIR, req.get("m"))
            if not rec or not rec.get("draw"):
                return self._send(409, {"error": "لم تُفرز بعد."})
            video = str(req.get("video") or "")
            if video and not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", video):
                return self._send(400, {"error": "ملف الفيديو تالف — سجّله من جديد"})
            res = contest_channel(rec, req.get("text"), video, str(req.get("mime") or ""))
            return self._send(200 if res["ok"] else 502, res)
        req = self._body()
        if path == "/api/contest/admin/settings":
            return self._send(200, {"ok": True, "settings": contest.save_settings(DATA_DIR, req)})
        if path == "/api/contest/admin/wa/connect":      # ربط رقم: الخدمة تبدأ الجلسة ويظهر QR
            number = contest.norm_phone(req.get("number"))
            if not contest.phone_ok(number):
                return self._send(400, {"error": "اكتب رقم الواتساب الذي تربطه، مثل 05xxxxxxxx"})
            cfg = contest.reader_config(DATA_DIR)
            code, d, err = reader_call("POST", "/sessions", {
                "tenant": contest.READER_TENANT, "number": number, "callbackUrl": contest_inbound_url(),
                "ingestToken": cfg["token"], "dmCallbackUrl": contest_inbound_url()}, timeout=30)
            _reader_cache["d"] = None
            if code != 200:
                return self._send(502, {"error": err or "تعذّر بدء الربط"})
            return self._send(200, {"ok": True, **self._reader_view()})
        if path == "/api/contest/admin/wa/disconnect":   # فصل الرقم (يُمسح ربطه من الخدمة)
            code, d, err = reader_call("DELETE", "/sessions/" + contest.READER_TENANT)
            _reader_cache["d"] = None
            return self._send(200 if code == 200 else 502, {"ok": code == 200, "error": err, **self._reader_view()})
        if path == "/api/contest/admin/tv":              # القناة الناقلة لمباراة، أو الافتراضية لبطولة
            if req.get("cup"):
                cup = str(req["cup"])
                if cup not in {t.PATH for t in CUPS}:
                    return self._send(404, {"error": "بطولةٌ غير معروفة"})
                return self._send(200, {"ok": True, "channel": contest.set_channel(DATA_DIR, "cup:" + cup, req.get("channel"))})
            if not cup_match(req.get("m")):
                return self._send(404, {"error": "المباراة ليست في جدول البطولات"})
            return self._send(200, {"ok": True, "channel": contest.set_channel(DATA_DIR, req.get("m"), req.get("channel"))})
        if path == "/api/contest/admin/wa/test":         # رسالة تجربة من رقم المسابقة
            to = contest.norm_phone(req.get("to"))
            if not contest.phone_ok(to):
                return self._send(400, {"error": "اكتب رقمًا صحيحًا"})
            r = reader_send(to, "رسالة تجربة من مسابقة سمارت سوق ✅")
            return self._send(200 if r["ok"] else 502, r)
        m = cup_match(req.get("m"))
        if path == "/api/contest/admin/set":
            if not m:
                return self._send(404, {"error": "المباراة ليست في جدول البطولة"})
            product = None
            pid = str(req.get("prize_id") or "").strip()
            if pid and req.get("on"):                 # الإيقاف لا يمسّ الجائزة
                saved = contest.saved_prize(DATA_DIR, m["id"])
                product = (next((x for x in store_products(load_store())[0] if x["id"] == pid), None)
                           or (saved if saved and saved["id"] == pid else None))
                if not product:
                    return self._send(400, {"error": "هذا الاشتراك غير موجود في المتجر الآن — حدّث القائمة"})
            # هدية الفائز مع فتح المسابقة: تُتحقّق على اللوحة قبل الفتح، فهديةٌ لا تصلح لا تفتح مسابقةً بلا هديتها.
            # وغيابها يُبقي ما كان، وnull يلغيها، والإيقاف لا يمسّها
            spec, clear = None, "gift" in req and not req["gift"]
            if req.get("on") and isinstance(req.get("gift"), dict) and req["gift"]:
                spec, gcode, gerr = gift_spec(req["gift"])
                if not spec:
                    return self._send(gcode, {"error": "هدية الفائز: " + gerr})
            code, res = contest.configure(DATA_DIR, m, bool(req.get("on")), req.get("prize"), req.get("winners"),
                                          product=product, extra=req.get("extra"), mode=req.get("mode"))
            if code == 200 and req.get("on") and (spec or clear):
                contest.set_gift(DATA_DIR, m["id"], spec)
                res["contest"] = contest.summaries(DATA_DIR).get(m["id"], res.get("contest"))
            return self._send(code, res)
        if path == "/api/contest/admin/settle":       # «افرز الآن»: ما تفعله الدورة كل دقيقة
            rec, drawn = contest.settle(DATA_DIR, contest.eid_of(req.get("m")), m)
            if not rec or not rec.get("draw"):
                why = "أُلغيت المباراة فلا فرز." if rec and rec.get("void") else "لم تنتهِ المباراة بعد."
                return self._send(409, {"error": why})
            return self._send(200, {"ok": True, "drawn": drawn, "sent": contest_notify(rec) if drawn else []})
        if path == "/api/contest/admin/redraw":       # إعادة فرزٍ بطريقة فوزٍ أخرى (بالمدخلات نفسها)
            rec = contest.redraw(DATA_DIR, contest.eid_of(req.get("m")), str(req.get("mode") or ""))
            if not rec:
                return self._send(409, {"error": "لم تُفرز بعد."})
            # لا رسائل تلقائية: من بقي فائزًا بُلّغ من قبل، و«أعد إرسال الرسائل» في يد المدير
            return self._send(200, {"ok": True, "picks": len(rec["draw"]["picks"])})
        if path == "/api/contest/admin/notify":       # إعادة رسائل الفرز
            rec = contest.load(DATA_DIR, req.get("m"))
            if not rec or not rec.get("draw"):
                return self._send(409, {"error": "لم تُفرز بعد."})
            return self._send(200, {"ok": True, "sent": contest_notify(rec)})
        if path == "/api/contest/admin/gift":         # هدية الفائز: الحساب والبوابة والباقة ومدتها
            return self._contest_gift(req)
        if path == "/api/contest/admin/gift/send":    # أرسل الهدية الآن: تُنشأ لمن لم تُنشأ له، وتُعاد رسالتها
            rec = contest.load(DATA_DIR, req.get("m"))
            if not rec or not rec.get("draw"):
                return self._send(409, {"error": "لم تُفرز بعد."})
            if not contest.gift_of(rec):
                return self._send(409, {"error": "اختر الهدية أولًا"})
            n = req.get("n")
            return self._send(200, {"ok": True, "gifts": contest_deliver(rec["eid"], force=True,
                                                                         only=None if n in (None, "") else n,
                                                                         resend=bool(req.get("resend")))})
        return self._send(404, {"error": "not found"})

    def _contest_gift(self, req):
        """يحفظ هدية المسابقة بعد التحقّق منها على اللوحة (gift_spec) — قبل الفرز فتُرسل وحدها بعده، أو بعده
        مع send فتُرسل للفائزين الآن. وclear يمسحها."""
        rec = contest.load(DATA_DIR, req.get("m"))
        if not rec:
            return self._send(404, {"error": "لا مسابقة على هذه المباراة"})
        if req.get("clear"):
            contest.set_gift(DATA_DIR, rec["eid"], None)
            return self._send(200, {"ok": True, "gift": None})
        spec, code, err = gift_spec(req)
        if not spec:
            return self._send(code, {"error": err})
        rec = contest.set_gift(DATA_DIR, rec["eid"], spec)
        res = {"ok": True, "gift": contest.gift_of(rec)}
        if req.get("send") and rec.get("draw"):
            res["gifts"] = contest_deliver(rec["eid"], force=True)
        return self._send(200, res)

    # ---------- بلاغات المحتوى ----------
    def _report_get(self, path):
        """خطوات صفحة البلاغ من ملفات M3U: السيرفرات ← أقسام السيرفر ← عناصر القسم، والبحث بالاسم في السيرفر كله."""
        s = self._q("s")
        if path == "/api/report/servers":
            res = reports.servers(DATA_DIR)
        elif path == "/api/report/groups":
            res = reports.groups(DATA_DIR, s)
        elif path == "/api/report/items":
            res = reports.items(DATA_DIR, s, self._q("t"), self._q("g"), self._q("q"), self._q("p"))
        elif path == "/api/report/search":
            res = reports.search(DATA_DIR, s, self._q("q"))
        elif path == "/api/report/recent":
            res = reports.recent(DATA_DIR, s)
        elif path == "/api/report/exists":      # طلب الإضافة: هل هو موجودٌ في السيرفر؟ (فيُبلَّغ عنه بدل طلبه)
            res = reports.exists(DATA_DIR, s, self._q("n"), self._q("t"), self._q("y"))
        elif path == "/api/report/lookup":      # رابط المسلسل أو الفيلم ← نوعه واسمه وسنته ولغته لطلب الإضافة
            if not reports.lookup_ok(self._client_ip()):
                return self._send(429, {"ok": False, "error": "روابط كثيرة من جهازك — انتظر ساعة، أو اكتب البيانات بنفسك",
                                        "en": "Too many links from your device — wait an hour, or fill in the details yourself"})
            return self._send(200, reports.lookup(self._q("url")))
        else:
            res = None
        if res is None:
            return self._send(404, {"ok": False, "error": "not found"})
        return self._send(200, res, extra={"Cache-Control": "public, max-age=300"})

    def _like_post(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= 512:
            return self._send(413, {"ok": False})
        try:
            req = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"ok": False})
        if not isinstance(req, dict) or not seo_reco.rate_ok(self._client_ip()):
            return self._send(429, {"ok": False})
        c = seo_reco.like(DATA_DIR, str(req.get("slug") or ""), bool(req.get("on")))
        if c is None:
            return self._send(404, {"ok": False})
        return self._send(200, {"ok": True, "count": c})

    def _guide_report_post(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= 2048:
            return self._send(413, {"ok": False})
        try:
            req = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"ok": False})
        if not isinstance(req, dict):
            return self._send(400, {"ok": False})
        if not seo_guide.rate_ok(self._client_ip()):
            return self._send(429, {"ok": False, "error": "كثرة بلاغات — حاول لاحقًا"})
        res = seo_guide.report(DATA_DIR, str(req.get("slug") or ""), req)
        if res == "ok":
            return self._send(200, {"ok": True})
        if res == "not_found":
            return self._send(404, {"ok": False, "error": "العمل غير موجود"})
        if res == "full":
            return self._send(429, {"ok": False, "error": "تعذّر الاستلام الآن"})
        return self._send(400, {"ok": False, "error": res.split(":", 1)[-1]})

    def _report_post(self):
        try:
            n = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= 8192:                  # عامٌّ بلا دخول: جسمٌ صغيرٌ معلومُ الطول وحده
            return self._send(413, {"ok": False, "error": "طلب كبير"})
        try:
            req = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"ok": False, "error": "طلب غير صالح"})
        en = isinstance(req, dict) and req.get("lang") == "en"     # صفحة البلاغ بالإنجليزية: رسائلها بالإنجليزية
        if not reports.rate_ok(self._client_ip()):
            return self._send(429, {"ok": False, "error": "Too many reports from your device — wait an hour and try again."
                                    if en else "بلاغاتٌ كثيرة من جهازك — انتظر ساعة ثم أعد المحاولة."})
        try:
            rec, new = reports.submit(DATA_DIR, req)
        except reports.Invalid as e:
            return self._send(400, {"ok": False, "error": e.en if en else str(e)})
        # تنبيه الموظفين على واتساب — في خيطٍ مستقل، فلا ينتظره المشترك
        threading.Thread(target=reports.alert, args=(DATA_DIR, rec, new), daemon=True).start()
        return self._send(200, {"ok": True, "new": new, "count": rec["count"], "label": reports.label(rec)})

    def _team_post(self, body, lead, st):
        """فريق المشرف: إضافةٌ وتعديلٌ وحذف لأعضائه وحدهم (‏lead_id)، وكلهم «صفحة البلاغات فقط» بلا بوابات، وسيرفراتهم
        من سيرفراته (وبلا اختيارٍ سيرفراته كلها)."""
        mine = [a for a in st["accounts"] if a.get("lead_id") == lead["id"]]
        mid = str(body.get("id") or "")
        old = next((a for a in mine if a["id"] == mid), None)
        if mid and not old:
            return self._send(404, {"error": "ليس من فريقك"})
        if body.get("action") == "delete":
            if not old:
                return self._send(404, {"error": "ليس من فريقك"})
            st["accounts"].remove(old)
            save_store(st)
            return self._send(200, {"ok": True, "team": team_view(st, lead)})
        scope = lead.get("reports_servers") or []
        srv = _report_servers(body.get("servers"))
        if scope:                                    # لا يعطي عضوًا سيرفرًا ليس له، وبلا اختيارٍ سيرفراته كلها
            srv = [k for k in srv if k in scope] or list(scope)
        new = clean_account({"id": mid, "name": body.get("name", ""), "user": body.get("user", ""),
                             "password": body.get("password", ""), "reports": True, "reports_wa": body.get("wa", ""),
                             "reports_servers": srv, "gates": []}, old)
        new.update(lead_id=lead["id"], reports=True, reports_only=True, reports_lead=False, gates=[])
        if any(a["user"] == new["user"] and a["id"] != new["id"] for a in st["accounts"]):
            return self._send(400, {"error": "اسم الدخول مستخدم لحسابٍ آخر"})
        if old:
            st["accounts"][st["accounts"].index(old)] = new
        else:
            st["accounts"].append(new)
        save_store(st)
        return self._send(200, {"ok": True, "team": team_view(st, lead)})

    def _reports_post(self, path, role, acct, st):
        """للموظف: «تم الإصلاح» وإعادة الفتح ورقمه للتنبيه، وللمدير الحذف."""
        body = self._body()
        if path == "/api/reports/alert":             # رقمي للتنبيه وتشغيله (المدير في إعداد البلاغات، والموظف في حسابه)
            if role == "admin":
                reports.save_settings(DATA_DIR, body.get("wa", ""), body.get("on", True) is not False)
            else:
                acct["reports_wa"] = reports.phone_of(body.get("wa", ""))
                acct["reports_alert"] = body.get("on", True) is not False
                save_store(st)
            return self._send(200, {"ok": True, "alert": report_alert_state(role, acct, st)})
        if path == "/api/reports/lang":              # لغة صفحته وتنبيهاته على واتساب
            lang = "en" if body.get("lang") == "en" else "ar"
            if role == "admin":
                reports.save_lang(DATA_DIR, lang)
            else:
                acct["reports_lang"] = lang
                save_store(st)
            return self._send(200, {"ok": True, "lang": lang})
        if path == "/api/reports/team":              # المشرف يضيف فريقه ويديره
            if not reports_lead(role, acct):
                return self._send(403, {"error": "للمشرف فقط"})
            return self._team_post(body, acct, st)
        rid = str(body.get("id", ""))
        scope = report_scope(role, acct)
        if scope is not None and (reports.get(DATA_DIR, rid) or {}).get("server") not in scope:
            return self._send(404, {"error": "لا بلاغ بهذا الرقم"})     # بلاغ سيرفرٍ ليس من سيرفراته
        if path == "/api/reports/state":
            r = reports.set_state(DATA_DIR, rid, bool(body.get("done")), acct["name"] if acct else "المدير",
                                  body.get("reply", ""))
            return self._send(200, {"ok": True, "item": dict(r, label=reports.label(r))}) if r \
                else self._send(404, {"error": "لا بلاغ بهذا الرقم"})
        if path == "/api/reports/delete":
            if role != "admin":
                return self._send(403, {"error": "للمدير فقط"})
            return self._send(200, {"ok": True}) if reports.remove(DATA_DIR, rid) \
                else self._send(404, {"error": "لا بلاغ بهذا الرقم"})
        return self._send(404, {"error": "not found"})

    # ---------- تجديد الاشتراك (عام) ----------
    def _client_ip(self):
        fwd = self.headers.get("X-Forwarded-For", "")
        return (fwd.split(",")[0].strip() if fwd else self.client_address[0])

    def _renew_ticket(self):
        rec = renew.by_ticket(DATA_DIR, self._q("t"))
        if not rec:
            return self._send(404, {"error": "لا طلب بهذا الرقم"})
        hours = renew.normalize_config(load_store().get("renew"))["promise_hours"]
        return self._send(200, {"ok": True, "claim": renew.public_view(rec, hours)})

    def _renew_public(self, path):
        """التعرّف والتقديم. لا تسجيل دخول — فالحارس هو مطابقة الطلب بالجوال
        وحدّ المحاولات بالساعة، وإلا صارت أرقام الطلبات قابلة للتخمين."""
        with _lock:
            st = load_store()
        cfg = renew.normalize_config(st.get("renew"))
        if not cfg.get("enabled"):
            return self._send(503, {"error": "صفحة التجديد غير مفعّلة حاليًا"})
        try:
            req = self._body()
        except ValueError:
            return self._send(400, {"error": "طلب غير صالح"})
        if not renew.rate_ok(DATA_DIR, self._client_ip(), cfg["rate_per_hour"]):
            return self._send(429, {"error": "محاولات كثيرة. انتظر ساعة ثم أعد المحاولة."})

        order = str(req.get("order", ""))
        phone = str(req.get("phone", ""))
        user = str(req.get("username", "")).strip()
        pw = str(req.get("password", ""))
        try:
            look = renew_lookup(st, order, phone, user, pw)
        except Exception:
            return self._send(200, {"ok": False, "offline": True,
                                    "error": "تعذّر الوصول للوحة الآن",
                                    "promise_hours": cfg["promise_hours"]})
        if path == "/api/renew/lookup" or not look.get("ok"):
            return self._send(200, look)

        # ----- التقديم -----
        if look.get("need_username"):
            return self._send(200, {**look, "error": "اكتب يوزر اشتراكك الحالي لنُبقيه كما هو"})
        if look.get("need_password"):
            return self._send(200, {**look, "error": "اكتب كلمة مرور اشتراكك — هي في رسالة اشتراكك بعد Pass"})
        plan = look["plan"]
        with _lock:
            st = load_store()
            rec, created = renew.submit(
                DATA_DIR, st, st.get("renew"), renew_prov(),
                order_no=order, phone=phone, username=look["username"],
                password=look.get("password", ""), months=plan["months"],
                tier=plan["tier"], expiry=plan["expiry"],
                devices=look.get("devices", 1), source="page")
        if not rec:
            return self._send(400, {"error": "تعذّر تسجيل الطلب"})
        if rec.get("state") == "queued":        # الوصل مقطوع: وعدٌ بالمدة وتنبيهٌ لنا
            renew.alert_disconnect(DATA_DIR, st.get("renew"),
                                   rec.get("last_error", ""), len(renew.pending(DATA_DIR)))
        return self._send(200, {"ok": True, "created": created,
                                "claim": renew.public_view(rec, cfg["promise_hours"])})

    # ---------- POST ----------
    def do_POST(self):
        path = self.path.split("?", 1)[0]
        self._bind_host()
        self._inject = False
        if self._retired(path, "", "POST"):    # الدليل الموقوف: يبقى الويبهوك وStremio والتجديد والبريد ورسائل المسابقة
            return
        if not self.on_tool_host:                   # مسارات الموقع العام وحده
            if path == analytics.HIT:               # عدّاد الزيارات من سكربت الصفحة (بلا كوكيز)
                return self._hit()
            if path == "/api/m3u-generated":        # عدّاد عام لأداة M3U (بدون تسجيل دخول)
                with _lock:
                    return self._send(200, {"m3u": bump_stat("m3u")})
            if path == "/salla/webhook":            # ويبهوك سلة (عام، موقَّع)
                return self._salla_webhook()
            if path in ("/api/renew/lookup", "/api/renew/claim"):
                return self._renew_public(path)
            if path == "/api/content/like":         # «أعجبني»: عدّادٌ مجهول لكل عمل، بحدٍّ بالساعة لكل عنوان
                return self._like_post()
            if path == "/api/content/guide-report":  # بلاغ زائرٍ عن مشهدٍ في «دليل الأهل» (pending حتى يراجعه المدير)
                return self._guide_report_post()
            if path == "/api/report":               # بلاغ المشترك (عام، بحدٍّ بالساعة)
                return self._report_post()
            if path == "/api/stremio/link":         # إضافة Stremio: رسالة الاشتراك ← رابط التثبيت
                return self._stremio_link()
            if path == "/api/contest/start":         # النتيجة والاسم من الصفحة ← رمزٌ ورسالةٌ جاهزة
                return self._contest_start()
            if path == "/api/mail/known":            # المتجر يسجّل عنوان بريد حساب (بمفتاحه المشترك)
                return self._store_mail_known()
            if path == "/api/contest/wa-inbound":    # رسالة توقّعٍ وصلت خدمة واتساب (موقَّعة بسرّها)
                return self._contest_inbound()
        if self.off_site or not path.startswith(self.P + "/api/"):
            return self._send(404, {"error": "not found"})
        path = path[len(self.P):]
        try:
            with _lock:
                st = load_store()
                if path == "/api/setup":
                    if admin_configured(st):
                        return self._send(400, {"error": "تم الإعداد مسبقاً"})
                    pw = str(self._body().get("password", ""))
                    if len(pw) < 6:
                        return self._send(400, {"error": "كلمة المرور قصيرة (6 أحرف على الأقل)"})
                    st["admin"] = hash_pw(pw)
                    save_store(st)
                    return self._send(200, {"ok": True}, extra=self._set_cookie(new_session("admin", ADMIN_USER)))
                if not admin_configured(st):
                    return self._send(400, {"error": "أكمل الإعداد أولاً"})
                if path == "/api/login":
                    req = self._body()
                    role, acct = self._login(st, str(req.get("user", "")).strip(), str(req.get("password", "")))
                    if not role:
                        return self._send(401, {"error": "اسم الدخول أو كلمة المرور غير صحيحة"})
                    tok = new_session(role, ADMIN_USER if role == "admin" else acct["user"])
                    return self._send(200, {"ok": True, "role": role}, extra=self._set_cookie(tok))
                role, acct = self._who(st)
                if not role:
                    return self._deny(path)
                if reports_only(role, acct) and not path.startswith("/api/reports/"):
                    return self._send(403, {"error": ONLY_REPORTS})
                if path.startswith("/api/accounts"):
                    if role != "admin":
                        return self._send(403, {"error": "للمدير فقط"})
                    return self._admin_post(path, st)
                if path == "/api/renew/upload":
                    ws, own = renew_ws(role, acct)
                    return self._renew_upload(st, ws, renew_cfg(st, own))
                if path.startswith("/api/renew/"):
                    return self._renew_admin(path, st, role, acct)
                if path.startswith("/api/service"):
                    if role != "admin":
                        return self._send(403, {"error": "للمدير فقط"})
                    return self._service_post(path, st)
                if path.startswith("/api/reports/") and path not in ("/api/reports/alert-test", "/api/reports/notify"):
                    if not reports_on(role, acct):
                        return self._send(403, {"error": "غير متاح"})
                    return self._reports_post(path, role, acct, st)
                if path.startswith("/api/mygates"):    # الشخص يدير بواباته بنفسه
                    if role != "account":
                        return self._send(403, {"error": "غير متاح"})
                    return self._mygates_post(path, st, acct)
                if path == "/api/myguide":              # رابط شرح واحد لكل البوابات
                    if role != "account":
                        return self._send(403, {"error": "غير متاح"})
                    gu = str(self._body().get("guide_url", "")).strip()
                    if gu and not gu.startswith(("http://", "https://")):
                        return self._send(400, {"error": "رابط الشرح يجب أن يبدأ بـ http://"})
                    acct["guide_url"] = gu
                    save_store(st)
                    return self._send(200, {"ok": True, "guide_url": gu})
            if path == "/api/reports/notify":         # خارج القفل: تحديثٌ لأصحاب البلاغ على واتساب (تم الإصلاح، أو نعمل عليه)
                if not reports_on(role, acct):
                    return self._send(403, {"error": "غير متاح"})
                body = self._body()
                rid = str(body.get("id", ""))
                scope = report_scope(role, acct)
                if not reports.get(DATA_DIR, rid) or (scope is not None and reports.get(DATA_DIR, rid)["server"] not in scope):
                    return self._send(404, {"error": "لا بلاغ بهذا الرقم"})
                up = reports.notify(DATA_DIR, rid, body.get("text", ""), acct["name"] if acct else "المدير")
                return self._send(200, {"ok": up["sent"] > 0, "update": up})
            if path == "/api/reports/alert-test":     # خارج القفل: رسالةٌ تجريبية تنتظر واتساب
                if not reports_on(role, acct):
                    return self._send(403, {"error": "غير متاح"})
                wa = reports.settings(DATA_DIR)["wa"] if role == "admin" else acct.get("reports_wa", "")
                if not wa:
                    return self._send(400, {"error": "احفظ رقمك أولًا"})
                r = reader_send(wa, "✅ *تنبيه بلاغات المحتوى يعمل*\n\nستصلك هنا البلاغات عن فيديو لا يعمل أو يقطع، "
                                    "بالاسم والحلقة والمشكلة.\n\nالبلاغات: " + reports_page_url())
                return self._send(200 if r.get("ok") else 502, {"ok": bool(r.get("ok")), "to": wa,
                                                                 "error": str(r.get("error") or "")})
            if path.startswith("/api/content/"):      # خارج القفل: رفع ملف M3U وقراءته يطولان
                if role != "admin":
                    return self._send(403, {"error": "للمدير فقط"})
                return self._content_admin_post(path)
            if path.startswith("/api/contest/"):      # خارج القفل: التبليغ ينتظر واتساب
                if role != "admin":
                    return self._send(403, {"error": "للمدير فقط"})
                return self._contest_admin_post(path)
            if path.startswith("/api/analytics/"):    # خارج القفل: ربط جوجل وIndexNow ينتظران الشبكة
                if role != "admin":
                    return self._send(403, {"error": "للمدير فقط"})
                return self._analytics_post(path)
            if path == "/api/web/login":              # إدخال كود التحقّق يدويًا (وضع الويب)
                body = self._body()
                gate = find_gate(acct, body.get("gate")) if acct else None
                if role != "account" or not gate or gate.get("mode") != "web":
                    return self._send(403, {"error": "غير متاح"})
                code = str(body.get("captcha", "")).strip()
                if not code:
                    return self._send(400, {"error": "اكتب الكود"})
                try:
                    web_session(gate).login(captcha=code)
                    return self._send(200, {"ok": True})
                except xm_web.LoginFailed as e:
                    return self._send(200, {"ok": False, "kind": "login", "error": str(e)})
                except xm_web.CaptchaNeeded:
                    return self._send(200, {"ok": False, "kind": "captcha", "error": "الكود غير صحيح"})
            if path == "/api/users-export/pull":      # سحب كل اليوزرات وحفظها Excel
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                gate = find_gate(acct, self._body().get("gate"))
                if not gate:
                    return self._send(400, {"error": "اختر بوابة"})
                if gate.get("mode") not in ("web", "falcon"):
                    return self._send(200, {"error": "السحب الكامل متاحٌ لبوابات الويب أو فالكون"})
                return self._send(200, start_users_export(acct["id"], gate["id"], gate))
            if path.startswith("/api/split/"):        # خارج القفل: تغيير الاسم يلمس اللوحة
                return self._split_post(path, st, role, acct)
            if path == "/api/stremio/reinstall":  # خارج القفل: «تحديث الإضافة» في حسابٍ (بأحدث أقسامها وأعدادها)
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                try:
                    rec = stremio_reinstall(acct, str(req.get("gate") or ""), str(req.get("username") or "").strip())
                except ValueError as e:
                    return self._send(404, {"ok": False, "error": str(e)})
                except stremio_accounts.StremioError as e:
                    return self._send(502, {"ok": False, "error": f"Stremio: {e}"})
                return self._send(200, {"ok": True, "addon_full": bool(rec.get("addon_full")), "email": rec["email"]})
            if path == "/api/stremio/categories":   # خارج القفل: حفظ التصنيفات، أو معاينتها قبل الحفظ، أو الافتراضي
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                if not isinstance(req, dict):
                    return self._send(400, {"ok": False, "error": "طلبٌ غير صالح"})
                try:
                    if req.get("reset"):
                        stremio_categories.reset(DATA_DIR, acct["id"])
                        cats = None
                    elif req.get("preview"):
                        cats = stremio_categories.clean(req.get("cats"))
                    else:
                        if req.get("cats") is not None:
                            stremio_categories.save(DATA_DIR, acct["id"], req.get("cats"))
                        cats = None
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                if cats is None:
                    stremio_addon.forget_lines()
                return self._send(200, {"ok": True, "saved": not req.get("preview"), **stremio_categories_data(acct, cats)})
            if path == "/api/stremio/sessions":   # خارج القفل: «الأجهزة» — نسخة خطٍّ وحدّه، أو إلغاء جلسة، أو الخروج من كل الأجهزة، أو المهلة
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                if not isinstance(req, dict):
                    return self._send(400, {"ok": False, "error": "طلبٌ غير صالح"})
                stremio_sessions.setup(DATA_DIR)
                try:
                    return self._send(200, {"ok": True, **stremio_sessions_post(acct, req)})
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
            if path == "/api/stremio/update-all":   # خارج القفل: «تحديث الإضافة لكل الحسابات» في الخلفية
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                try:
                    stremio_update_all(acct)
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e), **stremio_update_data(acct)})
                return self._send(200, {"ok": True, **stremio_update_data(acct)})
            if path == "/api/stremio/extras":     # خارج القفل: إضافةٌ أخرى للقائمة، أو حذفها، أو تثبيتها في السابقة كلها
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                act = str(req.get("action") or "")
                try:
                    if act == "add":                # ومع apply: «إضافة لجميع اليوزرات» — وتثبيتها في الحالية الآن
                        e = stremio_extras.add(DATA_DIR, acct["id"], req.get("url"))
                        if req.get("apply") and stremio_extras_data(acct)["accounts"]:
                            stremio_extras.start(DATA_DIR, acct["id"], e["id"])
                        return self._send(200, {"ok": True, "added": e["id"], **stremio_extras_data(acct)})
                    if act == "remove":
                        stremio_extras.remove(DATA_DIR, acct["id"], str(req.get("id") or ""))
                        return self._send(200, {"ok": True, **stremio_extras_data(acct)})
                    if act == "apply":
                        stremio_extras.start(DATA_DIR, acct["id"], str(req.get("id") or ""), bool(req.get("remove")))
                        return self._send(200, {"ok": True, **stremio_extras_data(acct)})
                except ValueError as e:              # وإضافةٌ تحتاج إعدادًا: ومعها رابط صفحة إعدادها
                    return self._send(400, {"ok": False, "error": str(e), "configure": getattr(e, "configure", "")})
                return self._send(400, {"ok": False, "error": "طلبٌ غير معروف"})
            if path == "/api/stremio/custom":     # خارج القفل: حسابٌ بإيميلٍ وكلمة مرورٍ تختارهما، وأول خطوطه يوزرٌ موجود
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                line_gate = find_gate(acct, req.get("line_gate"))
                if not line_gate:
                    return self._send(400, {"ok": False, "error": "اختر بوابة الخط"})
                lu, lp = str(req.get("line_username") or "").strip(), str(req.get("line_password") or "").strip()
                if not lu or not lp:
                    return self._send(400, {"ok": False, "error": "اختر خطًّا من البحث"})
                try:
                    rec = stremio_custom(acct, line_gate, str(req.get("email") or ""), str(req.get("password") or ""),
                                         lu, lp, str(req.get("line") or ""))
                except ValueError as e:
                    return self._send(429 if "حدّها" in str(e) else 400, {"ok": False, "error": str(e)})
                except stremio_accounts.StremioError as e:
                    return self._send(502, {"ok": False, "error": f"Stremio: {e}"})
                except stremio_addon.XtreamError as e:
                    return self._send(502, {"ok": False, "error": str(e)})
                return self._send(200, {"ok": True, "email": rec["email"], "password": rec["password"],
                                        "gate": line_gate["id"], "username": lu})
            if path == "/api/stremio/panel-host":  # خارج القفل: «تغيير رابط اللوحة للجميع» — البوابة وكل حسابات سيرفرها
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                try:
                    n, g, to = stremio_panel_host(acct, str(req.get("gate") or ""), str(req.get("host") or ""), bool(req.get("force")))
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                fresh = next((a for a in load_store().get("accounts", []) if a.get("id") == acct["id"]), acct)
                return self._send(200, {"ok": True, "count": n, "gates_changed": g, "to": to, **stremio_panels(fresh)})
            if path == "/api/stremio/host":       # خارج القفل: «تغيير الهوست» لحسابات سيرفرٍ دفعةً واحدة (يُجرَّب أولًا)
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                try:
                    n, to = stremio_set_host(acct, str(req.get("from") or ""), str(req.get("to") or ""), bool(req.get("force")))
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                return self._send(200, {"ok": True, "count": n, "to": to, "hosts": stremio_hosts(acct)})
            if path in ("/api/stremio/link", "/api/stremio/unlink"):   # خارج القفل: ربط خطٍّ بحسابٍ قائم أو فصله
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                gid, user = str(req.get("gate") or ""), str(req.get("username") or "").strip()
                try:
                    if path.endswith("/unlink"):
                        rec = stremio_unlink(acct, gid, user)
                        return self._send(200, {"ok": True, "email": rec["email"]})
                    line_gate = find_gate(acct, req.get("line_gate"))
                    if not line_gate:
                        return self._send(400, {"ok": False, "error": "اختر بوابة الخط"})
                    lu, lp = str(req.get("line_username") or "").strip(), str(req.get("line_password") or "").strip()
                    if not lu or not lp:
                        return self._send(400, {"ok": False, "error": "يوزر الخط وباسورده مطلوبان"})
                    rec, linked = stremio_link_line(acct, gid, user, line_gate, lu, lp, str(req.get("line") or ""))
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                except stremio_accounts.StremioError as e:
                    return self._send(502, {"ok": False, "error": f"Stremio: {e}"})
                return self._send(200, {"ok": True, "linked": linked, "email": rec["email"], "password": rec["password"],
                                        "addon_full": bool(rec.get("addon_full"))})
            if path == "/api/stremio/lock":       # خارج القفل: «قفل الإضافة» — رمزٌ جديد ويتوقف كل ما قبله
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                try:
                    rec = stremio_lock(acct, str(req.get("gate") or ""), str(req.get("username") or "").strip())
                except ValueError as e:
                    return self._send(404, {"ok": False, "error": str(e)})
                except stremio_accounts.StremioError as e:
                    return self._send(502, {"ok": False, "error": f"Stremio: {e}"})
                return self._send(200, {"ok": True, "locked": True, "addon_full": bool(rec.get("addon_full"))})
            if path == "/api/stremio/refresh":    # خارج القفل: انتهاء حسابات بوابةٍ من سيرفرها (stale = ما قدُم وحده)
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                if not find_gate(acct, req.get("gate")):
                    return self._send(400, {"ok": False, "error": "اختر بوابة"})
                n = stremio_refresh_exp(acct, req["gate"], stale_only=bool(req.get("stale")))
                return self._send(200, {"ok": True, "checked": n, **stremio_page_data(acct, req["gate"])})
            if path == "/api/stremio/create":     # خارج القفل: «إنشاء يوزر Stremio» — يوزرٌ في البوابة ثم حسابه
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                gate = find_gate(acct, req.get("gate"))
                if not gate:
                    return self._send(400, {"ok": False, "error": "اختر بوابة"})
                link_to = (str(req.get("link_gate") or ""), str(req.get("link_username") or "").strip()) \
                    if req.get("link_username") else None
                custom = (str(req.get("custom_email") or ""), str(req.get("custom_password") or "")) \
                    if req.get("custom_email") else None
                try:
                    code, res = stremio_create(acct, gate, req.get("package_id"),
                                               str(req.get("username") or "").strip(), str(req.get("password") or "").strip(),
                                               link_to, custom)
                except xm_web.CaptchaNeeded:
                    return self._send(200, {"ok": False, "need_captcha": True})
                except xm_web.LoginFailed as e:
                    return self._send(200, {"ok": False, "login_error": str(e)})
                return self._send(code, res)
            if path in ("/api/nuvio/account", "/api/nuvio/custom", "/api/nuvio/link", "/api/nuvio/unlink",
                        "/api/nuvio/reinstall", "/api/nuvio/disable"):   # خارج القفل: Nuvio
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                if not isinstance(req, dict):
                    return self._send(400, {"ok": False, "error": "طلبٌ غير صالح"})
                gid, user = str(req.get("gate") or ""), str(req.get("username") or "").strip()
                try:
                    if path == "/api/nuvio/account":     # حسابٌ جديد ليوزرٍ من البحث، أو المحفوظ
                        gate = find_gate(acct, gid)
                        if not gate:
                            return self._send(400, {"ok": False, "error": "اختر بوابة"})
                        rec, created = nuvio_account(acct, gate, user, str(req.get("password") or "").strip(), str(req.get("line") or ""))
                    elif path in ("/api/nuvio/custom", "/api/nuvio/link"):   # بإيميلٍ تختاره · «ربط خط آخر»: خطٌّ من بحث بوابته
                        line_gate = find_gate(acct, req.get("line_gate"))
                        lu, lp = str(req.get("line_username") or "").strip(), str(req.get("line_password") or "").strip()
                        if not line_gate:
                            return self._send(400, {"ok": False, "error": "اختر بوابة الخط"})
                        if not lu or not lp:
                            return self._send(400, {"ok": False, "error": "اختر خطًّا من البحث"})
                        if path == "/api/nuvio/custom":
                            rec, created = nuvio_custom(acct, line_gate, str(req.get("email") or ""), str(req.get("password") or ""),
                                                        lu, lp, str(req.get("line") or "")), True
                        else:
                            line_rec, created = nuvio_link_line(acct, gid, user, line_gate, lu, lp, str(req.get("line") or ""))
                            rec = _nuvio_main(acct, gid, user)
                    elif path == "/api/nuvio/unlink":    # «فصل الخط»
                        rec, created = nuvio_unlink(acct, gid, user), False
                    elif path == "/api/nuvio/reinstall":   # «تحديث الإضافة» · «إعادة الربط»
                        rec, created = nuvio_reinstall(acct, gid, user, bool(req.get("relink"))), False
                    else:                                # «إلغاء التفعيل»
                        rec, created = nuvio_disable(acct, gid, user), False
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                except nuvio_accounts.NuvioError as e:
                    return self._send(502, {"ok": False, "error": f"Nuvio: {e}"})
                except stremio_addon.XtreamError as e:
                    return self._send(502, {"ok": False, "error": str(e)})
                return self._send(200, {"ok": True, "created": created, "email": rec.get("email", ""), "password": rec.get("password", ""),
                                        "status": rec.get("status") or "active"})
            if path == "/api/stremio/account":    # خارج القفل: حساب Stremio جاهز ليوزر (ينتظر Stremio)
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                gate = find_gate(acct, req.get("gate"))
                if not gate:
                    return self._send(400, {"error": "اختر بوابة"})
                try:
                    rec, created = stremio_account(acct, gate, str(req.get("username") or "").strip(),
                                                   str(req.get("password") or "").strip(), str(req.get("line") or ""))
                except ValueError as e:
                    return self._send(429 if "حدّها" in str(e) else 400, {"ok": False, "error": str(e)})
                except stremio_accounts.StremioError as e:
                    return self._send(502, {"ok": False, "error": f"Stremio: {e}"})
                except stremio_addon.XtreamError as e:
                    return self._send(502, {"ok": False, "error": str(e)})
                return self._send(200, {"ok": True, "email": rec["email"], "password": rec["password"], "created": created,
                                        "locked": bool(rec.get("addon_key"))})
            if path == "/api/stremio/password":   # كلمة مرورٍ جديدة غُيّرت في Stremio: تُجرَّب ثم تُحفظ
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                if not stremio_on(acct):
                    return self._send(403, {"ok": False, "error": "Stremio غير مفعّل لهذا الحساب"})
                req = self._body()
                hit = stremio_accounts.owned(DATA_DIR, acct["id"], str(req.get("gate") or ""), str(req.get("username") or "").strip())
                if not hit:
                    return self._send(404, {"ok": False, "error": "لا حساب Stremio لهذا اليوزر"})
                try:
                    rec = stremio_accounts.set_password(DATA_DIR, hit[0], hit[1]["username"], req.get("password"))
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                except stremio_accounts.StremioError as e:
                    return self._send(400 if "كلمة المرور" in str(e) else 502, {"ok": False, "error": f"Stremio: {e}"})
                return self._send(200, {"ok": True, "email": rec["email"], "password": rec["password"]})
            if path == "/api/verify-lines":    # خارج القفل: هل يوزرات السجل موجودةٌ في اللوحة؟
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                req = self._body()
                gate = find_gate(acct, req.get("gate"))
                if not gate:
                    return self._send(400, {"error": "اختر بوابة"})
                items = req.get("users") if isinstance(req.get("users"), list) else []
                out = verify_lines(acct, gate, items)
                if out.get("need_login"):        # الجلسة منتهية: الصفحة تطلب الكود ثم تعيد
                    out["need_captcha"] = True
                return self._send(200, out)
            if path == "/api/create":
                if role != "account":
                    return self._send(403, {"error": "ادخل بحساب مستخدم وليس المدير"})
                try:
                    return self._create(acct)
                except xm_web.CaptchaNeeded:
                    return self._send(200, {"need_captcha": True})
                except xm_web.LoginFailed as e:
                    return self._send(200, {"login_error": str(e)})
            self._send(404, {"error": "not found"})
        except ValueError as e:
            self._send(400, {"error": str(e)})
        except Exception as e:
            self._send(500, {"error": str(e)})

    def _admin_post(self, path, st):
        req = self._body()
        accts = st["accounts"]
        if path == "/api/accounts":                      # إضافة أو تعديل
            old = next((a for a in accts if a["id"] == req.get("id")), None)
            new = clean_account(req, old)
            if any(a["user"] == new["user"] and a["id"] != new["id"] for a in accts):
                return self._send(400, {"error": "اسم الدخول مستخدم لحساب آخر"})
            if old:
                accts[accts.index(old)] = new
            else:
                accts.append(new)
        elif path == "/api/accounts/delete":
            st["accounts"] = [a for a in accts if a["id"] != req.get("id")]
        elif path == "/api/accounts/import":
            imported = [clean_account(a) for a in req.get("accounts", [])]
            seen = set()
            for a in imported:
                if a["user"] in seen:
                    return self._send(400, {"error": f"اسم الدخول مكرر: {a['user']}"})
                seen.add(a["user"])
            st["accounts"] = imported
        elif path == "/api/accounts/admin-password":
            pw = str(req.get("password", ""))
            if len(pw) < 6:
                return self._send(400, {"error": "كلمة المرور قصيرة (6 أحرف على الأقل)"})
            st["admin"] = hash_pw(pw)
            mine = self._cookie("xm_session")
            for t, v in list(_sessions.items()):
                if v["role"] == "admin" and t != mine:
                    _sessions.pop(t, None)
            _save_sessions()
        else:
            return self._send(404, {"error": "not found"})
        save_store(st)
        self._send(200, {"ok": True, "accounts": [redact_account(a) for a in st["accounts"]]})

    def _mygates_post(self, path, st, acct):
        req = self._body()
        gates = acct.setdefault("gates", [])
        if path == "/api/mygates":                     # إضافة/تعديل بوابة
            old = next((g for g in gates if g["id"] == req.get("id")), None)
            ng = clean_gate(req, old)
            if old:
                gates[gates.index(old)] = ng
            else:
                gates.append(ng)
        elif path == "/api/mygates/delete":
            acct["gates"] = [g for g in gates if g["id"] != req.get("id")]
        else:
            return self._send(404, {"error": "not found"})
        save_store(st)
        self._send(200, {"ok": True, "gates": _redact_gates(acct["gates"])})

    # ---------- الاشتراكات المجزّأة ----------
    @staticmethod
    def _split_scope(st, role, acct):
        """حسابات هذه الجلسة: العميل نفسه إن فُتحت له الميزة؛ والمدير كلُّ عميلٍ فُتحت
        له أو بقيت له خطوطٌ مسجَّلة (فلا تختفي خطوطُ عميلٍ أُغلقت عنه الميزة)."""
        if role == "admin":
            return [a for a in st["accounts"] if split_on(a) or split_subs.has_data(DATA_DIR, a["id"])]
        return [acct] if split_on(acct) else []

    def _split_state(self, st, role, acct):
        now = split_subs.now_dt()
        accounts, lines, notes, batches, unread = [], [], [], [], 0
        for a in self._split_scope(st, role, acct):
            v = split_subs.view(DATA_DIR, a["id"], now)
            gates = {str(g.get("id")): g for g in (a.get("gates") or [])}
            mstat = split_mail_status(st, a, role)
            merr = v["mail"].get("last_error", "")
            if mstat.get("configured") and "غير مضبوط" in merr:
                merr = ""                            # خطأٌ قديمٌ من قبل ضبط البريد — لم يعد صحيحًا
            accounts.append({
                "id": a["id"], "name": a.get("name", ""), "enabled": split_on(a),
                "cfg": v["cfg"], "unread": v["unread"],
                "mail": {**mstat, "last_sent": v["mail"].get("last_sent", ""),
                         "last_error": merr, "hint": split_subs.mail_hint(merr)},
                "gates": [{"id": g.get("id"), "name": g.get("name", ""), "mode": g.get("mode"),
                           "flavor": g.get("web_flavor", ""), "supported": split_gate_ok(g),
                           "edit": v["gates"].get(str(g.get("id")), {})}
                          for g in (a.get("gates") or [])]})
            for rec in v["lines"]:
                g = gates.get(rec.get("gate_id")) or {"host": rec.get("host", ""), "name": rec.get("gate_name", "")}
                rec.update(split_texts(a, g, rec))
                rec["account_name"] = a.get("name", "")
                lines.append(rec)
            notes += [{**n, "account_id": a["id"], "account_name": a.get("name", "")} for n in v["notes"]]
            batches += [{**b, "account_id": a["id"], "account_name": a.get("name", "")} for b in v["batches"]]
            unread += v["unread"]
        notes.sort(key=lambda n: n.get("at", ""), reverse=True)
        batches.sort(key=lambda b: b.get("at", ""), reverse=True)
        return {"role": role, "accounts": accounts, "lines": lines, "notes": notes[:150], "batches": batches,
                "unread": unread, "slices": list(split_subs.SLICES),
                "default_slice": split_subs.DEFAULT_SLICE, "max_slice": split_subs.MAX_SLICE,
                "base_months": list(split_subs.BASE_MONTHS), "now": split_subs.fmt(now)}

    def _split_notes(self, st, role, acct):
        scope = self._split_scope(st, role, acct)
        notes, unread = [], 0
        for a in scope:
            db = split_subs.load(DATA_DIR, a["id"])
            unread += split_subs.unread(db)
            notes += [{**n, "account_name": a.get("name", "")} for n in db["notes"][:20]]
        notes.sort(key=lambda n: n.get("at", ""), reverse=True)
        return {"enabled": bool(scope), "unread": unread, "notes": notes[:20]}

    def _split_post(self, path, st, role, acct):
        req = self._body()
        scope = self._split_scope(st, role, acct)
        if not scope:
            return self._send(403, {"error": "الاشتراكات المجزّأة غير مفعّلة لهذا الحساب"})
        if path == "/api/split/read":             # تعليم الإشعارات مقروءة (كلها أو بعضها)
            ids = [str(x) for x in (req.get("ids") or [])]
            for a in scope:
                split_subs.mark_read(DATA_DIR, a["id"], ids or None)
            return self._send(200, {"ok": True})
        if path == "/api/split/register-bulk":    # تجزئة جماعية من سطور ملصوقة
            want = str(req.get("account_id") or "")
            a = next((x for x in scope if str(x["id"]) == want), None) if want else \
                (scope[0] if len(scope) == 1 else None)
            if not a:
                return self._send(400, {"error": "اختر الحساب"})
            gate = find_gate(a, req.get("gate"))
            if not split_gate_ok(gate):
                return self._send(400, {"error": "اختر بوابة مرح أو كاسبر أو فالكون"})
            return self._send(200, split_register_bulk(a, gate, req.get("months"), req.get("text", ""), DATA_DIR))
        if path in ("/api/split/cfg", "/api/split/test-email", "/api/split/register", "/api/split/test-rename"):
            want = str(req.get("account_id") or "")
            a = next((x for x in scope if str(x["id"]) == want), None) if want else \
                (scope[0] if len(scope) == 1 else None)
            if not a:
                return self._send(400, {"error": "اختر الحساب"})
            if path == "/api/split/cfg":
                cfg = split_subs.set_cfg(DATA_DIR, a["id"],
                                         {k: req[k] for k in ("auto", "remind_days") if k in req})
                return self._send(200, {"ok": True, "cfg": cfg})
            if path == "/api/split/test-email":
                ok, err = split_mailer(st, a)(
                    "حسابات متبقية — بريد تجريبي",
                    "هذا بريدٌ تجريبي من صفحة «حسابات متبقية» (%s).\n"
                    "هنا تصلك تذكيرات انتهاء الأجزاء المبيعة وتغيير أسماء المستخدمين.\n\n%s\n"
                    % (a.get("name", ""), split_page_url()))
                if ok:                              # البريد يعمل: تُمحى أخطاؤه ويُرسَل المنتظر الآن
                    split_subs.mail_verified(DATA_DIR, a["id"])
                    split_flush_async(st, a)
                return self._send(200, {"ok": bool(ok), "error": "" if ok else err,
                                        "hint": "" if ok else split_subs.mail_hint(err)})
            if path == "/api/split/test-rename":
                return self._split_test_rename(a, req)
            return self._split_register(a, req)
        rid = str(req.get("id") or "")
        a = next((x for x in scope if rid and rid in split_subs.load(DATA_DIR, x["id"])["lines"]), None)
        if not a:
            return self._send(404, {"error": "لا خط بهذا المعرّف"})
        try:
            if path == "/api/split/sell":
                rec = split_subs.sell(DATA_DIR, a["id"], rid, req.get("months", 0), req.get("customer", ""))
            elif path == "/api/split/customer":
                rec = split_subs.set_customer(DATA_DIR, a["id"], rid, req.get("customer", ""))
            elif path == "/api/split/confirm":
                rec = split_subs.confirm_manual(DATA_DIR, a["id"], rid, req.get("username", ""),
                                                req.get("password", ""))
            elif path == "/api/split/delete":
                split_subs.delete(DATA_DIR, a["id"], rid)
                return self._send(200, {"ok": True})
            elif path == "/api/split/rotate":         # «غيّر الآن»: قبل موعده أو بعد تعذّره
                if not split_on(a):
                    return self._send(403, {"error": "الميزة مغلقة لهذا العميل — لا تغيير"})
                cur = split_subs.load(DATA_DIR, a["id"])["lines"][rid]
                gate = find_gate(a, cur.get("gate_id"))
                if not gate:
                    return self._send(400, {"error": "بوابة هذا الخط لم تعد موجودة في الحساب"})
                rec, res = split_subs.rotate(DATA_DIR, a["id"], rid, gate, SPLIT_BRIDGE, how="now")
                if res not in ("busy", "skip"):
                    split_flush_async(st, a)             # بريد التغيير (أو تعذّره) الآن لا بعد الدورة
                if res == "busy":
                    return self._send(409, {"error": "جارٍ تغيير هذا الخط الآن — انتظر لحظة"})
                if res == "skip":
                    return self._send(400, {"error": "لا جزء مبيعًا ينتظر التغيير في هذا الخط"})
                if res != "ok":
                    return self._send(200, {"ok": False, "result": res,
                                            "error": (rec or {}).get("last_error", "") or "تعذّر التغيير",
                                            "line": split_subs.decorate(rec) if rec else None})
            elif path == "/api/split/undo":           # «تراجع»: يعيد الاسم القديم على اللوحة والجزء كما كان
                if not split_on(a):
                    return self._send(403, {"error": "الميزة مغلقة لهذا العميل — لا تغيير"})
                cur = split_subs.load(DATA_DIR, a["id"])["lines"][rid]
                gate = find_gate(a, cur.get("gate_id"))
                if not gate:
                    return self._send(400, {"error": "بوابة هذا الخط لم تعد موجودة في الحساب"})
                rec, res = split_subs.undo(DATA_DIR, a["id"], rid, gate, SPLIT_BRIDGE)
                if res == "busy":
                    return self._send(409, {"error": "جارٍ تغيير هذا الخط الآن — انتظر لحظة"})
                if res == "skip":
                    return self._send(400, {"error": "لا تغيير اسمٍ يُتراجع عنه — التراجع لخطٍّ متاحٍ لم يُبَع بعد تغييره"})
                if res != "ok":
                    return self._send(200, {"ok": False, "result": res,
                                            "error": (rec or {}).get("last_error", "") or "تعذّر التراجع",
                                            "line": split_subs.decorate(rec) if rec else None})
            else:
                return self._send(404, {"error": "not found"})
        except KeyError as e:
            return self._send(404, {"error": str(e.args[0] if e.args else e)})
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        return self._send(200, {"ok": True, "line": split_subs.decorate(rec)})

    def _split_test_rename(self, a, req):
        """«تجربة على خطٍّ تجريبي»: يغيّر اسم خطٍّ تجريبي على لوحته الحقيقية كما سيحدث
        عند انتهاء الأجزاء (كلمة المرور كما هي، وبالحرّاس أنفسهم)، ويسجّل للبوابة أنها
        جُرِّبت. لا يُمسّ خطٌّ متابَع — فالتجربة لا تقطع عميلًا."""
        if not split_on(a):
            return self._send(403, {"error": "الميزة مغلقة لهذا العميل"})
        gate = find_gate(a, req.get("gate"))
        if not split_gate_ok(gate):
            return self._send(400, {"error": "اختر بوابة مرح أو كاسبر أو فالكون"})
        user = str(req.get("username", "")).strip()
        if not user:
            return self._send(400, {"error": "اكتب اسم مستخدم الخط التجريبي"})
        if split_subs.find(split_subs.load(DATA_DIR, a["id"]), gate["id"], user):
            return self._send(400, {"error": "هذا خطٌّ متابَع لعميل — جرّب على خطٍّ تجريبي لا على خطّ عميل"})
        try:
            found = split_find_line(gate, user)
        except xm_web.CaptchaNeeded:
            return self._send(200, {"ok": False, "kind": "transient",
                                    "error": "اللوحة تطلب كود تحقّق — افتح صفحة الإنشاء وادخل بوابة «%s» ثم أعد التجربة"
                                             % gate.get("name", "")})
        except Exception as e:
            return self._send(200, {"ok": False, "kind": "transient", "error": "تعذّر البحث في اللوحة: %s" % str(e)[:160]})
        if not found:
            return self._send(400, {"error": "لم أجد «%s» في اللوحة — انسخ اسم الخط التجريبي كما هو" % user})
        new = split_subs.new_username(gate, user)
        rec = {"username": user, "password": found.get("password", ""), "line_id": found.get("line_id", "")}
        name = gate.get("name", "")
        try:
            res = split_change(gate, rec, {"username": new, "password": rec["password"]}) or {}
        except split_subs.Transient as e:
            return self._send(200, {"ok": False, "kind": "transient", "error": str(e)})
        except split_subs.Unsupported as e:
            split_subs.record_test(DATA_DIR, a["id"], gate, False,
                                   "🧪 تجربة على «%s»: اللوحة لم تتح تغيير الاسم — لم يُرسَل إليها شيء (%s)." % (name, e),
                                   error=str(e))
            return self._send(200, {"ok": False, "kind": "unsupported", "error": str(e)})
        except Exception as e:                  # أُرسل التعديل ولم يتأكّد: راجع اللوحة
            split_subs.record_test(DATA_DIR, a["id"], gate, None,
                                   "🧪 تجربة على «%s»: أُرسل تغيير الخط %s ← %s ولم يتأكّد: %s — راجع اللوحة."
                                   % (name, user, new, str(e)[:200]))
            return self._send(200, {"ok": False, "kind": "failed", "old": user, "new": new, "error": str(e)[:300]})
        split_subs.record_test(DATA_DIR, a["id"], gate, True,
                               "🧪 نجحت التجربة على «%s»: تغيّر اسم الخط التجريبي %s ← %s، وكلمة المرور كما هي."
                               % (name, user, new))
        return self._send(200, {"ok": True, "old": user, "new": new,
                                "password": res.get("password") or rec["password"],
                                "same_password": (res.get("password") or rec["password"]) == rec["password"],
                                "exp": str(res.get("exp") or "")})

    def _split_register(self, a, req):
        """يُدخل خطًّا قائمًا (بِيع جزؤه الأول قبل تفعيل الميزة) في المتابعة. كلمة المرور
        وتاريخ الانتهاء من اللوحة إن أمكن، وإلا مما كتبه المشغّل."""
        gate = find_gate(a, req.get("gate"))
        if not split_gate_ok(gate):
            return self._send(400, {"error": "اختر بوابة مرح أو كاسبر أو فالكون"})
        user = str(req.get("username", "")).strip()
        pw = str(req.get("password", "")).strip()
        if not user:
            return self._send(400, {"error": "اكتب اسم المستخدم"})
        months = split_subs.parse_months(req.get("months") or 0)
        if not split_subs.slice_ok(months):
            return self._send(400, {"error": "اختر الجزء المبيع أو اكتب مدته بالأشهر (%s)"
                                             % split_subs.slice_range_text()})
        now = split_subs.now_dt()
        day = split_subs.to_date(req.get("start")) if req.get("start") else now.date()
        if not day:
            return self._send(400, {"error": "تاريخ البيع غير مفهوم (سنة-شهر-يوم)"})
        if day > now.date():
            return self._send(400, {"error": "تاريخ البيع في المستقبل"})
        start = datetime.datetime.combine(day, now.time())
        found, why = {}, ""
        try:
            found = split_find_line(gate, user)
        except xm_web.CaptchaNeeded:
            why = "اللوحة تطلب كود تحقّق — ادخل البوابة من صفحة الإنشاء أو اكتب كلمة المرور"
        except Exception as e:
            why = "تعذّر البحث في اللوحة: %s" % str(e)[:120]
        if not found and not pw:
            return self._send(400, {"error": why or "لم أجد اليوزر في اللوحة — تأكّد منه أو اكتب كلمة المرور"})
        reckoned = renew.add_months(start.date(), split_subs.BASE_MONTHS[0])
        expiry = split_subs.to_date(req.get("expiry")) or split_subs.to_date(found.get("exp"))
        if not expiry or not (start.date() < expiry <= renew.add_months(start.date(), 16)):
            expiry = reckoned                      # تاريخٌ لا يُصدَّق (صيغة مقلوبة) = المحسوب
        try:
            rec, new = split_subs.register(
                DATA_DIR, a["id"], gate, user, pw or found.get("password", ""), months,
                base_months=split_subs.BASE_MONTHS[0], start=start, expiry=expiry,
                customer=req.get("customer", ""), line_id=found.get("line_id", ""), source="manual",
                batch=split_subs.new_batch_id(now))
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        return self._send(200, {"ok": True, "created": new, "line": split_subs.decorate(rec)})

    def _create(self, acct):
        req = self._body()
        gate = find_gate(acct, req.get("gate"))
        if not gate:
            return self._send(400, {"error": "اختر بوابة"})
        # رابط الشرح: خاص بالبوابة، وإلا رابط الشخص العام موجّهًا لاشتراك البوابة (gate_guide).
        gate = with_guide(acct, gate)
        pkg = next((p for p in get_packages(gate) if str(p["id"]) == str(req.get("package_id"))), None)
        if not pkg:
            return self._send(400, {"error": "الباقة غير موجودة"})
        count = max(1, min(int(req.get("count", 1)), 50))
        # بيعٌ مجزّأ (١٢ · ٦ · ٣ · شهر، أو «مدة أخرى» بالأشهر: ١٠ مثلًا، من باقة ١٥ شهرًا): يُفحص
        # قبل أي إنشاء، فالرفض لا يخصم. ومنه «مدة البديل»: بديلٌ يُعطى ١٢ شهرًا من باقة ١٥ جزءٌ كغيره.
        slice_m = split_subs.parse_months(req.get("slice_months") or 0)
        if slice_m is None:
            slice_m = -1                           # مكتوبٌ لا يُفهم: يُرفض بسببه لا يُتجاهَل
        if slice_m:
            why = split_create_error(acct, gate, pkg, slice_m)
            if why:
                return self._send(400, {"error": why})
        t_start = time.time()
        job = create_job_id(req.get("job"))
        out = []
        try:
            out, err = create_lines(gate, pkg, count,
                                    req.get("username") if count == 1 else None,
                                    req.get("password") if count == 1 else None,
                                    progress=create_job_start(acct["id"], job, count))
        finally:
            create_job_end(acct["id"], job, len(out))
        if stremio_on(acct):                       # رابط تثبيت Stremio لكل يوزر (‏{stremio} في نص الشرح)
            with_stremio(gate, out)
        resp = {"lines": out, "total_ms": int((time.time() - t_start) * 1000)}
        if err:
            # ما أُنشئ قبل الخطأ أُنشئ فعلًا (وخُصم)، فيُعاد مع الخطأ لا بدلًا منه.
            resp["error"] = err if not out else "أُنشئ %d من %d ثم توقفت اللوحة: %s" % (len(out), count, err)
        if out:                                    # تعبئة ملف الإكسل تلقائيًا باليوزرات المُنشأة
            try:
                users_export.merge(DATA_DIR, acct["id"], gate["id"], gate.get("name"),
                                   out, gate.get("host", ""))
            except Exception:
                pass                               # التصدير مساعدٌ لا يُفشل الإنشاء
        if slice_m and out:                        # السجل في المتصفح يفصل المجزّأ عن الكامل
            label = "%s · جزء %s" % (pkg.get("name", ""), split_subs.months_ar(slice_m))
            for r in out:
                r["package"] = label
        # ربط القديم بالجديد (بديل) — بعد تسمية الجزء، فيحمل الرابط المدة التي أُعطيها
        # البديل («… · جزء 12 شهرًا») لا مدة الباقة كاملةً.
        replaces = str(req.get("replaces") or "").strip()
        if replaces and out:
            try:
                linked = [user_links.add(DATA_DIR, acct["id"], gate["id"],
                                         replaces, r["username"], r.get("package", ""))
                          for r in out]
                resp["linked"] = [x for x in linked if x]
            except Exception:
                pass                               # الربط مساعدٌ لا يُفشل الإنشاء
        if slice_m and out:                        # يُتابَع الجزء المبيع حتى يتغيّر اسمه
            resp["split"] = split_register_created(acct, gate, pkg, slice_m, out)
            resp["split_mail"] = split_mail_status(load_store(), acct, "account")   # أيصل التذكير بالبريد؟
        self._send(200, resp)


    def _salla_webhook(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(n) if n > 0 else b""
        if store_sync.app_event(raw):             # تطبيق سلة (أعداد المحتوى في المتجر): رمزه يصل هنا عند تثبيته وتحديثه
            with _lock:
                svc = load_store()["service"]
            if not (store_sync.verify(DATA_DIR, raw, self.headers)
                    or salla_api.verify(svc.get("salla_secret", ""), "", raw, self.headers)):
                return self._send(401, {"error": "توقيع غير صالح"})
            try:
                ev = store_sync.on_app_event(DATA_DIR, json.loads(raw.decode("utf-8", "replace")))
            except (ValueError, AttributeError):
                return self._send(400, {"error": "جسم غير صالح"})
            return self._send(200, {"ok": True, "event": ev})
        with _lock:
            st = load_store()
            svc = st["service"]
            if not svc.get("enabled"):
                return self._send(200, {"ok": True, "ignored": "disabled"})
            if not salla_api.verify(svc.get("salla_secret", ""), svc.get("salla_token", ""), raw, self.headers):
                return self._send(401, {"error": "توقيع غير صالح"})
            try:
                payload = json.loads(raw.decode("utf-8", "replace") or "{}")
            except ValueError:
                return self._send(400, {"error": "جسم غير صالح"})
            order = salla_api.parse_order(payload)
            if not order.get("order_id"):
                return self._send(200, {"ok": True, "ignored": "no_order"})
            res = fulfill_order(st, order, source="webhook")
            return self._send(200, {"ok": True, "status": res.get("status")})

    def _service_post(self, path, st):
        req = self._body()
        if path == "/api/service":
            st["service"] = clean_service(req, st.get("service"))
            save_store(st)
            return self._send(200, {"ok": True, "service": redact_service(st["service"])})
        if path == "/api/service/test":
            to = salla_api.normalize_phone(req.get("phone", ""), req.get("code", ""))
            if not to:
                return self._send(400, {"error": "اكتب رقم واتساب صحيح"})
            text = str(req.get("text") or "رسالة اختبار من خدمة سلة ← واتساب ✅")
            r = wa_send.send(st["service"].get("wa", {}), to, text)
            return self._send(200, {"ok": bool(r.get("ok")), "result": r, "to": to})
        if path == "/api/service/fulfill":       # تنفيذ يدوي (اختبار الربط/إعادة إرسال)
            order = {"order_id": str(req.get("order_id") or ("manual-" + secrets.token_hex(3))),
                     "reference": str(req.get("order_id") or ""),
                     "phone": salla_api.normalize_phone(req.get("phone", ""), req.get("code", "")),
                     "customer_name": str(req.get("name", "")), "status": "paid",
                     "items": [{"product_id": str(req.get("product_id", "")), "name": "",
                                "sku": "", "quantity": max(1, min(int(req.get("count", 1) or 1), 10))}]}
            res = fulfill_order(st, order, source="manual", force=bool(req.get("force")))
            return self._send(200, {"ok": res.get("status") in ("sent", "dry", "partial"), "result": res})
        return self._send(404, {"error": "not found"})


def start_analytics():
    """عامل الإحصائيات (الكتابة الدورية وIndexNow اليومي)، وأعداد اليوم تُكتب قبل أن يُطفأ الخادم."""
    # الدليل الموقوف لا يرسل صفحاته إلى IndexNow (كلها 410 أو تحويل): العامل يبقى لأعداد الإحصائيات وحدها.
    analytics.start(DATA_DIR, "" if guide_pages.RETIRED else SITE_HOST, site_pages)
    import signal

    def on_term(signum, frame):
        try:
            analytics.flush(DATA_DIR, force=True)
        finally:                                 # ثم ما كان يحدث قبله كما هو (وPID 1 في الحاوية يتجاهلها)
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            os.kill(os.getpid(), signal.SIGTERM)
    try:
        signal.signal(signal.SIGTERM, on_term)
    except (ValueError, OSError):
        pass


def web():
    print(f"الصفحة تعمل: http://{BIND}:{PORT}   (Ctrl+C للإيقاف)", flush=True)
    start_analytics()
    start_poller()
    try:
        host_job_resume_all()
    except Exception:
        pass
    start_renew_worker()
    start_split_worker()
    start_contest_worker()
    # المالك 2026-11-13: المتجر صار مستقلاً عن الدليل (فهرس المحتوى والبحث والـSEO فيه)، والدليل يُبقى للوحة الإدارة
    # (توليد الاشتراكات والتجديد والبدائل). XM_DISABLE_CONTENT=1 يوقف سحب ملفات M3U اليومي وبناء الفهارس وطبقة الكيانات
    # وإثراءها وقناة «أضيف مؤخرًا» وأعداد منتجات سلة؛ XM_DISABLE_SEO=1 يوقف حراس فحص السكّان ومهمة التوسيع. الافتراضي: يعمل كل شيء.
    if not CONTENT_OFF:
        start_content_worker()
    start_reports()
    start_embedded_reader()
    start_mail()
    start_stremio_warm()
    start_stremio_genres()
    seo_release.set_notifier(seo_notify_mail)   # نتيجة النشر الآلي بالبريد (اكتمل/فشل)
    if os.environ.get("XM_DISABLE_SEO") != "1":
        seo_release.start_job_watchdog(DATA_DIR)    # مهمة التوسيع تكمل بنفسها بعد إعادة النشر
        seo_scan.start_watchdog(DATA_DIR)           # فحص السكّان كاملًا: يُستأنف وحده بعد إعادة التشغيل (نشرٌ أو سقوط)
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "cli"
    if mode == "web":
        web()
    elif mode == "debug":
        print(json.dumps(api(pick_account()["gates"][0], "get_packages"), ensure_ascii=False, indent=2)[:4000])
    else:
        cli()
