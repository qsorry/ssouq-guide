#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""إيقاف guide.ssouq.com (قرار المالك 2026-12-26: «اي الغه كامل وحوّل الشروحات للمتجر عطله»).

على نطاق الدليل العام وحده: الشروحات ← مقابلها في ssouq.com بـ 301 (قفزة واحدة)، وكل ما سواها 410،
ويبقى ما يعتمد عليه المشتركون والخدمات (Stremio، ويبهوك سلة، رسائل المسابقة، التجديد، البريد).
ونطاق الأداة admin.ssouq.com والتشغيل المحلي كما كانا.

تشغيل:  python tests/test_guide_retire.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.environ.pop("XM_GUIDE_RETIRED", None)

import guide_pages as G  # noqa: E402

STORE = "https://ssouq.com"
GUIDE, TOOL = "guide.ssouq.com", "admin.ssouq.com"
ADMIN_PW = "envpass123"
_p = _f = 0


def check(l, c, x=""):
    global _p, _f
    print((f"  \033[32mPASS\033[0m  {l}" if c else f"  \033[31mFAIL\033[0m  {l}") + (f"  ({x})" if x else ""))
    _p += 1 if c else 0
    _f += 0 if c else 1


REDIRECTS = {"/": "/guide", "/index.html": "/guide", "/samsung-lg": "/guide/samsung-lg", "/vidaa": "/guide/vidaa",
             "/iphone": "/guide/iphone", "/android": "/guide/android", "/android-tv": "/guide/android-tv",
             "/windows": "/guide/windows", "/mac": "/guide/mac", "/carplay": "/guide/carplay", "/compare": "/choose",
             "/report": "/report", "/renew": "/renew", "/predict": "/predict", "/gulf-cup/predict": "/predict",
             "/nations-league/predict": "/predict", "/favicon.ico": "/favicon.ico",
             "/apple-touch-icon.png": "/apple-touch-icon.png", "/iphone/": "/guide/iphone",
             "/static/img/apps/falcon-app.webp": "/guide-media/img/apps/falcon-app.webp"}
GONE = ("/content", "/content/casper", "/content/smart/img/a.webp", "/en/content", "/en/content/movies/x",
        "/en/content/series/x/season-1/", "/ar/content/x", "/content/series/the-boys/", "/en/samsung-lg", "/en/",
        "/watch", "/watch/saudi-pro-league", "/watch/widget", "/standings", "/standings/la-liga", "/nations-league",
        "/nations-league/widget", "/gulf-cup", "/gulf-cup/widget", "/gulf-cup/x-vs-y", "/sitemap.xml",
        "/sitemap-static.xml", "/sitemap-content.xml", "/store-sitemap.xml", "/store-sitemap.json",
        "/0123456789abcdef0123456789abcdef.txt", "/api/content", "/api/content/search?s=smart&q=x", "/api/report/servers",
        "/api/stats", "/api/league?l=la-liga", "/api/contest", "/api/contest/ticket?m=1&c=2", "/api/hit",
        "/static/sq.js", "/static/guide-data.json", "/static/video/duplecast-ar.mp4", "/site.webmanifest",
        "/admin", "/admin/login", "/no-such-page", "/stremiox", "/llms.txt")
KEPT = ("/stremio", "/stremio/abc/manifest.json", "/api/stremio/link", "/salla/webhook", "/api/contest/wa-inbound",
        "/api/renew/ticket", "/api/renew/lookup", "/api/mail/inbox", "/api/mail/known",
        "/static/icons/icon-512.png", "/static/og-image.png", "/static/stremio/alert-limit.mp4")


def unit():
    print("القواعد")
    check("الإيقاف يعمل افتراضيًا (بلا متغيّر بيئة)", G.RETIRED is True)
    for path, to in REDIRECTS.items():
        check(f"{path} ← 301 {to}", G.retired_route(path) == (301, to), G.retired_route(path))
    for path in GONE:
        p = path.split("?", 1)[0]
        check(f"{p} ← 410", G.retired_route(p) == (410, None), G.retired_route(p))
    for path in KEPT:
        check(f"{path} يبقى كما كان (GET وPOST)", G.retired_route(path) is None and G.retired_route(path, "POST") is None)
    check("robots خاصّ", G.retired_route("/robots.txt") == "robots")
    for path in ("/api/hit", "/api/m3u-generated", "/api/report", "/api/content/like", "/api/contest/start", "/", "/x"):
        check(f"POST {path} ← 410", G.retired_route(path, "POST") == (410, None))
    check("قائمة صور المتجر محمّلة", len(G.RETIRED_MEDIA) > 100, len(G.RETIRED_MEDIA))
    missing = [m for m in G.RETIRED_MEDIA if not os.path.isfile(os.path.join(ROOT, "static", m))]
    check("وكل صورة فيها موجودة هنا أيضًا (المسار نفسه)", not missing, missing[:3])


class _NoFollow(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def req(base, path, host=GUIDE, method="GET", obj=None, cookie=None, ua=None):
    h = {"Host": host} if host else {}
    if cookie:
        h["Cookie"] = cookie
    if ua:
        h["User-Agent"] = ua
    data = None
    if obj is not None:
        data = json.dumps(obj).encode()
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(base + path, data=data, headers=h, method=method)
    try:
        with urllib.request.build_opener(_NoFollow).open(r, timeout=30) as x:
            return x.status, dict(x.headers), x.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def _up(url):
    for _ in range(300):
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except urllib.error.HTTPError:
            return
        except Exception:
            time.sleep(0.1)


def live():
    print("\nعلى الخادم")
    dirs, procs, bases = [], [], {}
    for name, port, retired in (("on", 9671, None), ("off", 9672, "0")):
        d = tempfile.mkdtemp(prefix="retire_")
        dirs.append(d)
        env = {k: v for k, v in os.environ.items() if k not in ("XM_GUIDE_RETIRED", "XM_STORE_URL", "XM_SITE_URL", "XM_SITE_HOST")}
        env.update(XM_DATA=d, XM_BIND="127.0.0.1", XM_PORT=str(port), XM_ADMIN_PASSWORD=ADMIN_PW)
        if retired is not None:
            env["XM_GUIDE_RETIRED"] = retired
        procs.append(subprocess.Popen([sys.executable, os.path.join(ROOT, "xm_lines.py"), "web"], env=env,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        bases[name] = f"http://127.0.0.1:{port}"
    try:
        for b in bases.values():
            _up(b + "/robots.txt")
        on, off = bases["on"], bases["off"]
        bot = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
        for path, to in REDIRECTS.items():
            for ua in (None, bot):
                c, h, _ = req(on, path, ua=ua)
                check(f"{path} ← 301 {STORE}{to}" + (" (Googlebot)" if ua else ""),
                      c == 301 and h.get("Location") == STORE + to, (c, h.get("Location")))
        c, h, _ = req(on, "/samsung-lg?utm_source=x")
        check("الاستعلام يُحمل مع التحويل", c == 301 and h.get("Location") == STORE + "/guide/samsung-lg?utm_source=x", h.get("Location"))
        c, h, _ = req(on, "/", method="HEAD")
        check("HEAD على / ← 301 كذلك", c == 301 and h.get("Location") == STORE + "/guide", (c, h.get("Location")))
        c, h, _ = req(on, "/", host="guide.145.223.98.127.sslip.io")
        check("والاسم البديل guide.… كذلك", c == 301 and h.get("Location") == STORE + "/guide", (c, h.get("Location")))
        for path in GONE:
            c, h, _ = req(on, path)
            check(f"{path} ← 410 بلا تحويل", c == 410 and not h.get("Location"), (c, h.get("Location")))
        for path in ("/api/hit", "/api/m3u-generated", "/api/report", "/api/contest/start", "/api/content/like"):
            c, _, _ = req(on, path, method="POST", obj={})
            check(f"POST {path} ← 410", c == 410, c)
        c, h, b = req(on, "/robots.txt")
        check("robots: السماح وحده بلا خرائط ولا منع", c == 200 and b == b"User-agent: *\nAllow: /\n", b)

        print("\nما يبقى كما كان")
        c, _, b = req(on, "/stremio")
        check("‏/stremio ← 200 صفحة الإضافة", c == 200 and b"<html" in b.lower(), c)
        for path in ("/stremio/abc/manifest.json", "/stremio/abc/catalog/movie/x.json", "/api/renew/ticket?t=x", "/api/mail/inbox",
                     "/static/icons/icon-512.png", "/static/og-image.png", "/static/stremio/alert-limit.mp4"):
            a, b_ = req(on, path)[0], req(off, path)[0]
            check(f"GET {path} كما كان ({a})", a == b_ and a != 410, (a, b_))
        for path in ("/api/stremio/link", "/salla/webhook", "/api/contest/wa-inbound", "/api/renew/lookup", "/api/mail/known"):
            a, b_ = req(on, path, method="POST", obj={})[0], req(off, path, method="POST", obj={})[0]
            check(f"POST {path} كما كان ({a})", a == b_ and a != 410, (a, b_))
        c, h, _ = req(on, "/stremio/abc/manifest.json", method="OPTIONS")
        check("وإذن CORS لإضافة Stremio", c == 204 and h.get("Access-Control-Allow-Origin") == "*", c)

        print("\nنطاق الأداة والتشغيل المحلي كما كانا")
        for path in ("/", "/login", "/robots.txt", "/samsung-lg", "/static/logo.jpg", "/favicon.ico", "/api/split/state", "/admin/accounts"):
            a, b_ = req(on, path, host=TOOL), req(off, path, host=TOOL)
            check(f"admin.ssouq.com{path} كما كان ({a[0]})", (a[0], a[1].get("Location")) == (b_[0], b_[1].get("Location")),
                  (a[0], b_[0]))
        c, h, b = req(on, "/robots.txt", host=TOOL)
        check("robots الأداة يمنع الفهرسة", b"Disallow: /" in b)
        c, h, b = req(on, "/api/login", host=TOOL, method="POST", obj={"user": "admin", "password": ADMIN_PW})
        tok = (h.get("Set-Cookie") or "").split(";")[0]
        check("دخول المدير على نطاق الأداة", c == 200 and tok, c)
        c, _, b = req(on, "/accounts", host=TOOL, cookie=tok)
        check("صفحة الحسابات تعمل", c == 200, c)
        c, _, b = req(on, "/api/analytics/indexnow", host=TOOL, method="POST", obj={"submit": True}, cookie=tok)
        check("«أرسل كل الصفحات» إلى IndexNow متوقّف", c == 400, (c, b[:120]))
        c, _, b = req(on, "/api/analytics/indexnow", host=TOOL, method="POST", obj={}, cookie=tok)
        check("وقراءة إعداد IndexNow ما زالت تعمل", c == 200, c)
        c, _, b = req(on, "/api/analytics/sitemaps", host=TOOL, method="POST", obj={}, cookie=tok)
        check("إرسال الخرائط إلى Search Console متوقّف", c == 400, (c, b[:120]))
        c, h, _ = req(on, "/admin", host=None)
        check("محليًا (127.0.0.1): /admin كما كان", c == 302 and h.get("Location") == "/admin/login", (c, h.get("Location")))
        c, _, _ = req(on, "/", host=None)
        check("محليًا: الرئيسية كما كانت", c == 200, c)
        c, _, _ = req(off, "/", host=GUIDE)
        check("XM_GUIDE_RETIRED=0 (الرجوع الطارئ): الدليل القديم يعود", c == 200, c)
    finally:
        for p in procs:
            p.terminate()
            try:
                p.wait(timeout=5)
            except Exception:
                p.kill()
        for d in dirs:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unit()
    live()
    print(f"\n{_p} PASS · {_f} FAIL")
    sys.exit(1 if _f else 0)
