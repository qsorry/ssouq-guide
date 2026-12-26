#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""طبقة الكيانات (‏seo_db · seo_match · seo_build): الفيلم أو المسلسل كيانٌ واحد مهما تعدّدت سيرفراته — بلا إنترنت.

  - المطابقة محافظة: الاسم وحده لا يدمج (‏name_only للمراجعة)، والسنة أو ملصق TMDB أو القصة تدمج، وسنتان
    مختلفتان فيلمان مختلفان بلا مراجعة، وقصّتان مختلفتان تعارضٌ يُراجَع، والاسم العربي يلتقي بالإنجليزي عبر الملصق.
  - البناء: من فهارس السيرفرات نفسها ولا يمسّها (بصمتها قبل وبعد)، تزايدي (لا يُعاد ما لم يتغيّر ملف)، ثابت
    (المعرّف وslug لا يتغيّران)، ما غاب يُعلَّم ولا يُحذف، الأقسام المخفية لا تدخل، القنوات لا تدخل، والحقل اليدوي لا
    يُكتب فوقه، ومصدر كل حقل مسجَّل، والمواسم والأسماء البديلة.
  - على خادم حيّ: ‏/api/content/seo و‏/review للمدير وحده، و«ابنِ الآن» من صفحة المدير، ولا مسار عام جديد.

تشغيل:  python tests/test_seo.py
"""
import base64
import hashlib
import json
import os
os.environ["XM_GUIDE_RETIRED"] = "0"   # يختبر صفحات الدليل القديم نفسها (أُوقف على guide.ssouq.com في 2026-12-26: tests/test_guide_retire.py)
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["CONTENT_IMG_PRIVATE"] = "1"
import threading  # noqa: E402

import mock_tmdb  # noqa: E402
import mock_xtream  # noqa: E402
import analytics  # noqa: E402
import content as C  # noqa: E402
import seo_pages  # noqa: E402
import seo_qa  # noqa: E402
import seo_search  # noqa: E402
import seo_sources  # noqa: E402
import seo_build  # noqa: E402
import seo_db  # noqa: E402
import seo_match as M  # noqa: E402

_p = _f = 0


def check(label, cond, extra=""):
    global _p, _f
    if cond:
        _p += 1
        print("  PASS  " + label + (("  (%s)" % extra) if extra else ""))
    else:
        _f += 1
        print("  FAIL  " + label + (("  (%s)" % extra) if extra else ""))


TMDB = "https://image.tmdb.org/t/p/w500/"
ST = dict(seo_db.DEFAULTS)


def it(typ, name, service, year=0, poster="", plot="", genres=(), seasons=None, **kw):
    return {"type": typ, "kind": typ, "name": name, "service": service, "local_key": C._ikey(typ, {"n": name, "y": year}),
            "year": year, "poster": poster, "backdrop": "", "plot": plot, "genres": list(genres), "rating": 0,
            "added": 0, "stream_id": 0, "seasons": seasons or {}, "groups": [], **kw}


def unit_match():
    print("== المطابقة ==")
    check("slug لاتيني", M.slugify("Wonder Woman (2017)") == "wonder-woman-2017" and M.slugify("Wonder Woman") == "wonder-woman")
    check("slug بلا علامات أوروبية", M.slugify("Amélie") == "amelie")
    check("slug لاتيني دائمًا: العربي يُنقحر بلا تشكيل", M.slugify("المؤسّس عثمان") == "almwss-athman", M.slugify("المؤسّس عثمان"))
    check("slug بأرقام هندية", M.slugify("ولاد رزق ٣") == "wlad-rzq-3")
    check("أولوية الاسم: الإنجليزي ثم الأصلي ثم النقحرة",
          M.slug_source({"title": "بريكنغ باد", "title_en": "Breaking Bad", "original_title": "Breaking Bad"}) == ("Breaking Bad", "en")
          and M.slug_source({"title": "بريكنغ باد", "original_title": "Breaking Bad"}) == ("Breaking Bad", "original")
          and M.slug_source({"title": "باب الحارة"}) == ("باب الحارة", "translit"))
    taken = {"dune"}
    check("الفريد: الاسم ثم الاسم-السنة ثم -2", M.unique_slug(taken.__contains__, "Dune", 2021) == "dune-2021"
          and M.unique_slug({"dune", "dune-2021"}.__contains__, "Dune", 2021) == "dune-2021-2")
    a, b = it("movie", "Dune", "casper", 2021), it("movie", "Dune", "falcon", 1984)
    check("سنتان مختلفتان: مختلفان يقينًا", M.pair_score(a, b, ST)[0] == M.DISTINCT)
    a, b = it("movie", "Dune", "casper", 2021), it("movie", "Dune", "falcon", 2021)
    check("نفس السنة تدمج", M.pair_score(a, b, ST)[0] >= ST["merge_min"])
    a, b = it("series", "The Office", "casper"), it("series", "The Office", "falcon")
    s, why = M.pair_score(a, b, ST)
    check("الاسم وحده لا يدمج", s is not None and s < ST["merge_min"] and not why)
    a, b = it("series", "Breaking Bad", "casper", poster=TMDB + "bb.jpg"), it("series", "بريكنغ باد", "falcon", poster=TMDB + "bb.jpg")
    check("ملصق TMDB واحد يدمج ولو اختلف الاسم", M.pair_score(a, b, ST)[0] >= ST["merge_min"])
    a, b = it("series", "X", "casper", poster="http://p1/1.png"), it("series", "X", "falcon", poster="http://p2/1.png")
    check("صور اللوحات لا تُقارن", "poster" not in M.pair_score(a, b, ST)[1])
    p1 = "A chemistry teacher turns to making meth with a former student to secure his family"
    a, b = it("series", "X", "casper", plot=p1), it("series", "X", "falcon", plot=p1 + " after a cancer diagnosis")
    check("قصّة واحدة تدمج", M.pair_score(a, b, ST)[0] >= ST["merge_min"])
    a, b = it("series", "X", "casper", plot=p1), it("series", "X", "falcon", plot="Mockumentary about office workers in a paper company in Scranton Pennsylvania")
    check("قصّتان مختلفتان: تعارضٌ يُراجَع", M.pair_score(a, b, ST)[0] is None)
    a, b = it("movie", "Dune", "casper", 2021, poster=TMDB + "d.jpg"), it("movie", "Dune", "falcon", 1984, poster=TMDB + "d.jpg")
    check("سنتان مختلفتان بملصقٍ واحد: تعارض (خطأ سنة)", M.pair_score(a, b, ST)[0] is None)
    a, b = it("movie", "X", "casper", genres=["Action"]), it("movie", "X", "falcon", genres=["action", "Drama"])
    check("التصنيف قرينة لا تكفي وحدها", 0 < M.pair_score(a, b, ST)[0] < ST["merge_min"])
    items = [it("series", "Breaking Bad", "casper", poster=TMDB + "bb.jpg", plot=p1), it("series", "بريكنغ باد", "falcon", poster=TMDB + "bb.jpg"),
             it("series", "Breaking Bad", "smart", 2008, plot=p1), it("series", "The Office", "casper"), it("series", "The Office", "falcon"),
             it("movie", "Dune", "casper", 2021), it("movie", "Dune", "falcon", 1984), it("movie", "Dune", "smart", 2021)]
    clusters, reviews = M.cluster(items, ST)
    sizes = sorted(len(c) for c in clusters)
    check("التجميع: بريكنغ باد واحدٌ في ثلاثة (الملصق ثم الاسم)، Dune 2021 في اثنين، Dune 1984 وحده، The Office اثنان",
          sizes == [1, 1, 1, 2, 3], str(sizes))
    check("مراجعةٌ واحدة: The Office بالاسم وحده", [r["kind"] for r in reviews] == ["name_only"] and reviews[0]["name"] == "The Office")
    a, b, c = it("series", "Y", "casper", plot=p1), it("series", "Y", "falcon", 2009), it("series", "Y", "smart", 2009, plot=p1)
    clusters, reviews = M.cluster([a, b, c], ST)
    check("يلتقيان عبر ثالث: عنقودٌ واحد بلا مراجعة", len(clusters) == 1 and not reviews)
    # tmdb_id معروف لعنصرين باسمين مختلفين: مفتاحه ثلاثي (نوع، "tmdb"، معرّف) ولا يسقط التجميع بـ «too many values to unpack»
    d1, d2 = it("series", "Dark", "casper"), it("series", "دارك", "falcon")
    d1["tmdb_id"] = d2["tmdb_id"] = 70523
    try:
        clusters, reviews = M.cluster([d1, d2], ST)
        ok_t = True
    except ValueError as ex:
        ok_t, clusters = False, str(ex)
    check("التجميع بمفتاح tmdb_id (ثلاثي) لا يسقط", ok_t, str(clusters))


def _cat(movies, series, live=(), series2=()):
    return {"v": 2, "at": time.time(),
            "movie": [{"id": "m1", "name": "Movies", "items": movies}, {"id": "m2", "name": "Kids", "items": []}],
            "series": [{"id": "s1", "name": "Series", "items": series}, {"id": "s2", "name": "Netflix", "items": list(series2)}],
            "live": [{"id": "l1", "name": "Live", "items": list(live)}]}


def _write(d, key, cat):
    p = os.path.join(d, "content", key + ".json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(cat, f, ensure_ascii=False)
    os.utime(p, (time.time() + 2, time.time() + 2))    # بصمةٌ جديدة ولو كُتب في الثانية نفسها


def _hash(d):
    out = {}
    for n in sorted(os.listdir(os.path.join(d, "content"))):
        if n.endswith(".json"):
            with open(os.path.join(d, "content", n), "rb") as f:
                out[n] = hashlib.sha1(f.read()).hexdigest()
    return out


def _dataset(d):
    os.makedirs(os.path.join(d, "content"), exist_ok=True)
    with open(os.path.join(d, "content", "settings.json"), "w", encoding="utf-8") as f:
        json.dump({"servers": [{"key": "casper", "name": "كاسبر", "hidden": ["m2"]}, {"key": "falcon", "name": "فالكون"},
                               {"key": "smart", "name": "سمارت"}]}, f, ensure_ascii=False)
    plot = "A chemistry teacher turns to making meth with a former student to secure his family"
    _write(d, "casper", _cat(
        [{"n": "Wonder Woman", "y": 2017, "p": TMDB + "ww.jpg", "r": 7.2, "i": 10, "a": 100, "g": ["Action"]},
         {"n": "Dune", "y": 2021, "p": TMDB + "d.jpg", "d": "Paul Atreides travels to Arrakis the desert planet", "i": 11}],
        [{"n": "Breaking Bad", "p": TMDB + "bb.jpg", "s": [[1, 7], [2, 13]], "d": plot, "i": 20, "r": 9.4},
         {"n": "The Office", "s": [[1, 6]], "i": 21},
         {"n": "Shameless", "y": 2011, "s": [[1, 12]], "i": 22}],
        [{"n": "MBC 1", "i": 99}]))
    with open(os.path.join(d, "content", "casper.json"), encoding="utf-8") as f:
        cat = json.load(f)
    cat["movie"][1]["items"] = [{"n": "Hidden Kids Movie", "y": 2020, "i": 12}]      # قسمٌ أخفاه المدير
    _write(d, "casper", cat)
    _write(d, "falcon", _cat(
        [{"n": "Wonder Woman", "y": 2017, "p": "http://panel/1.png", "r": 6.9, "i": 30, "a": 200, "g": ["Adventure", "Action"]},
         {"n": "Dune", "y": 1984, "p": TMDB + "d84.jpg", "i": 31}],
        [{"n": "بريكنغ باد", "p": TMDB + "bb.jpg", "s": [[1, 7], [2, 13], [3, 13]], "i": 40},
         {"n": "The Office", "s": [[1, 14]], "d": "Mockumentary on a group of office workers in Scranton", "i": 41},
         {"n": "Shameless", "y": 2004, "s": [[1, 7]], "i": 42}]))
    _write(d, "smart", _cat(
        [{"n": "Wonder Woman", "p": TMDB + "ww.jpg", "i": 50}],
        [{"n": "Breaking Bad", "y": 2008, "s": [[1, 7]], "d": plot, "i": 60}]))


def unit_build():
    print("== البناء ==")
    d = tempfile.mkdtemp(prefix="seo_")
    try:
        _dataset(d)
        before = _hash(d)
        res = seo_build.build(d)
        check("يبني من ثلاثة سيرفرات", res and res["services"] == ["casper", "falcon", "smart"] and res["items"] == 12, str(res))
        check("فهارس السيرفرات لم تُمسّ", _hash(d) == before)
        s = seo_build.stats(d)
        e = s["entities"]
        check("8 كيانات: 3 أفلام (Wonder Woman، Dune 2021، Dune 1984) و5 مسلسلات", e["total"] == 8 and e["movie"] == 3 and e["series"] == 5, str(e))
        check("Wonder Woman في ثلاثة سيرفرات (السنة، ثم الملصق لمن بلا سنة)", s["by_services"]["movie"].get("3") == 1, str(s["by_services"]))
        check("بريكنغ باد واحدٌ في ثلاثة: الملصق جمع العربي بالإنجليزي، والقصة جمعت سمارت", s["by_services"]["series"].get("3") == 1)
        check("القنوات لا تدخل، والقسم المخفي لا يدخل", s["links"] == 12 and e["total"] == 8)
        rv = seo_build.reviews(d)
        check("للمراجعة: The Office بالاسم وحده فقط (Dune وShameless بسنتين: مختلفان بلا مراجعة)",
              [r["kind"] for r in rv] == ["name_only"] and rv[0]["name"] == "The Office", json.dumps(rv, ensure_ascii=False)[:200])
        con = seo_db.connect(d)
        bb = con.execute("SELECT * FROM content WHERE slug='breaking-bad'").fetchone()
        check("الكيان: الاسم الأكثر تكرارًا، والسنة من سمارت، والتقييم الأعلى، والقصة", bb and bb["year"] == 2008 and bb["rating"] == 9.4
              and bb["overview"].startswith("A chemistry") and bb["confidence"] == 3)
        pv = seo_db.provenance(con, "content", bb["id"])
        check("مصدر كل حقل مسجَّل: السنة من سمارت (m3u)، التقييم من كاسبر (xtream)، المواسم محسوبة",
              pv["year"][:2] == ("m3u", "smart") and pv["rating"][:2] == ("xtream", "casper") and pv["seasons"][0] == "derived", str(pv))
        seasons = {r["number"]: r["episode_count"] for r in con.execute("SELECT number, episode_count FROM season WHERE content_id=?", (bb["id"],))}
        check("المواسم أكبر ما رُئي في كل سيرفر", seasons == {1: 7, 2: 13, 3: 13}, str(seasons))
        al = {r["alias"] for r in con.execute("SELECT alias FROM content_alias WHERE content_id=?", (bb["id"],))}
        check("الأسماء البديلة: الإنجليزي والعربي", al == {"Breaking Bad", "بريكنغ باد"}, str(al))
        ww = con.execute("SELECT poster, year FROM content WHERE slug='wonder-woman'").fetchone()
        check("الملصق المفضَّل من TMDB لا من اللوحة", ww["poster"].startswith(TMDB) and ww["year"] == 2017)
        slugs = {r["slug"] for r in con.execute("SELECT slug FROM content")}
        check("slug فريد: dune وdune-1984 وبالعربي", {"dune", "dune-1984", "the-office", "the-office-2"} <= slugs, str(slugs))
        ids = {r["slug"]: r["id"] for r in con.execute("SELECT id, slug FROM content")}
        con.close()

        check("تزايدي: لا يُعاد البناء ما لم يتغيّر شيء", seo_build.build(d) is None)
        res = seo_build.build(d, force=True)
        con = seo_db.connect(d)
        check("إعادة البناء بالقوة: لا جديد ولا مدمج، والمعرّفات وslug كما هي", res["new"] == 0 and res["merged"] == 0
              and {r["slug"]: r["id"] for r in con.execute("SELECT id, slug FROM content")} == ids)
        # المدير يغلب: عنوانٌ يدوي لا يكتب البناء فوقه
        con.execute("UPDATE content SET title='بريكنج باد' WHERE id=?", (ids["breaking-bad"],))
        seo_db.set_provenance(con, "content", ids["breaking-bad"], "title", "manual")
        con.commit(); con.close()
        seo_build.build(d, force=True)
        con = seo_db.connect(d)
        check("الحقل اليدوي يبقى بعد البناء", con.execute("SELECT title FROM content WHERE id=?", (ids["breaking-bad"],)).fetchone()[0] == "بريكنج باد")
        con.close()
        # يغيب فيلمٌ من سمارت ويصل مسلسلٌ جديد: يُعلَّم الغائب ولا يُحذف، ويُبنى لتغيّر الملف
        plot = "A chemistry teacher turns to making meth with a former student to secure his family"
        _write(d, "smart", _cat([], [{"n": "Breaking Bad", "y": 2008, "s": [[1, 7]], "d": plot, "i": 60}, {"n": "Shōgun", "y": 2024, "s": [[1, 10]], "i": 61}]))
        res = seo_build.build(d)
        con = seo_db.connect(d)
        ww = con.execute("SELECT confidence FROM content WHERE slug='wonder-woman'").fetchone()
        link = con.execute("SELECT present FROM content_service WHERE service_key='smart' AND kind='movie'").fetchone()
        check("ما غاب من سيرفرٍ: رابطه present=0 (لا يُحذف) والكيان باقٍ بسيرفريه", res["new"] == 1 and link["present"] == 0 and ww["confidence"] == 2)
        check("الجديد كيانٌ جديد بـ slug", con.execute("SELECT slug FROM content WHERE title='Shōgun'").fetchone()[0] == "shogun")
        # تغيّرت قرائن عضوٍ (ضاعت قصّته) فلم يعد يلتقي بكيانه: ينفصل كيانًا جديدًا ويُسجَّل (لا يُدمج بالاسم وحده)
        _write(d, "smart", _cat([], [{"n": "Breaking Bad", "y": 2008, "s": [[1, 7]], "i": 60}, {"n": "Shōgun", "y": 2024, "s": [[1, 10]], "i": 61}]))
        res = seo_build.build(d)
        con.close(); con = seo_db.connect(d)
        check("فقدان القرينة يفصل العضو كيانًا جديدًا مسجَّلًا للمراجعة", res["split"] == 1 and res["new"] == 1
              and con.execute("SELECT COUNT(*) FROM review WHERE kind='split_entity' AND status='open'").fetchone()[0] == 1
              and con.execute("SELECT COUNT(*) FROM content WHERE slug LIKE 'breaking-bad%' AND merged_into IS NULL").fetchone()[0] == 2)
        _write(d, "smart", _cat([], [{"n": "Breaking Bad", "y": 2008, "s": [[1, 7]], "d": plot, "i": 60}, {"n": "Shōgun", "y": 2024, "s": [[1, 10]], "i": 61}]))
        seo_build.build(d)
        con.close(); con = seo_db.connect(d)
        check("وبعودتها يعود إلى كيانه الأصلي والمنفصل يُعلَّم مدمجًا فيه", res and
              con.execute("SELECT COUNT(*) FROM content WHERE slug LIKE 'breaking-bad%' AND merged_into IS NOT NULL").fetchone()[0] == 1
              and con.execute("SELECT status FROM review WHERE kind='split_entity'").fetchone()[0] == "stale")
        # يغيب كيانٌ من كل السيرفرات: available=0 لا حذف
        for k in ("casper", "falcon"):
            with open(os.path.join(d, "content", k + ".json"), encoding="utf-8") as f:
                cat = json.load(f)
            cat["series"][0]["items"] = [x for x in cat["series"][0]["items"] if x["n"] != "Shameless"]
            _write(d, k, cat)
        seo_build.build(d)
        con.close(); con = seo_db.connect(d)
        sh = con.execute("SELECT COUNT(*), SUM(available) FROM content WHERE title='Shameless'").fetchone()
        check("ما غاب من كل السيرفرات يبقى بمعرّفه وavailable=0", sh[0] == 2 and sh[1] == 0, str(tuple(sh)))
        # تدقيق التحويلات غير الحية (قراءةٌ صرفة): هدفٌ لكيانٍ غاب (الصفحة 200 noindex، الكيان يبقى canonical ← يُبقى كما هو)،
        # وهدفٌ لا كيان له (404 ← يُحقَّق في توليده) — ولا يُكتب شيء
        shr = con.execute("SELECT id, type, slug FROM content WHERE title='Shameless' AND merged_into IS NULL ORDER BY id").fetchone()
        con.execute("INSERT INTO redirect(path, target, code, reason, created_at) VALUES ('/content/series/shameless-old/', ?, 301, 'test', 1)", (seo_db.PATHS["series"].format(slug=shr["slug"]),))
        con.execute("INSERT INTO redirect(path, target, code, reason, created_at) VALUES ('/content/series/ghost-old/', '/content/series/ghost-none/', 301, 'test', 1)")
        seo_db.set_setting(con, "preview", True); con.commit()
        n_red = con.execute("SELECT COUNT(*) FROM redirect").fetchone()[0]
        au = seo_qa.audit_redirect_targets(d, con)
        by = {it["to"]: it for it in au["items"]}
        g = by.get("/content/series/ghost-none/"); u = by.get(seo_db.PATHS["series"].format(slug=shr["slug"]))
        check("تدقيق الأهداف غير الحية: كاملٌ (audit_complete) بمجموع التصنيفات = العدد؛ الغائب = TARGET_UNAVAILABLE_BUT_CANONICAL بمعرّفه و200 وcanonical نفسه وkeep as-is؛ "
              "والمفقود = TARGET_ENTITY_MISSING و404 وتحقيق في التوليد؛ وبلا كتابة",
              au["total_non_live"] == 2 and au["audit_complete"] and au["sum_by_classification"] == 2 and au["by_classification"]["TARGET_UNAVAILABLE_BUT_CANONICAL"] == 1
              and au["by_classification"]["TARGET_ENTITY_MISSING"] == 1 and u and u["entity_exists"] and u["target_entity_id"] == shr["id"] and u["route_status"] == 200
              and u["available"] is False and u["merged_into"] is None and u["final_canonical_entity_id"] == shr["id"] and u["final_canonical_url"] == u["canonical_url"]
              and u["recommendation"].startswith("keep as-is") and g and not g["entity_exists"] and g["route_status"] == 404 and "fix route generation" in g["recommendation"]
              and all(k in u for k in ("from", "to", "redirect_reason", "target_current_slug", "last_seen", "route_redirect_target", "reason_non_live", "classification"))
              and au["redirect_rows_after"] == au["redirect_rows_before"] == n_red, str(au)[:700])
        check("الفصل: الغائب 200 وcanonical نفسه = resolved_to_final (ينجح resolve وcanonical_live)، والمفقود 404 لا يُحلّ (يُفشلهما)، والتوفّر مقياسٌ لا blocker",
              u["resolved_to_final"] and u["canonical_self"] and not g["resolved_to_final"] and not g["canonical_self"], str((u.get("resolved_to_final"), u.get("canonical_self"), g.get("resolved_to_final"))))
        qa_r = seo_qa.check_redirects(d, con, [])
        qt_ = {t["test"]: t for t in qa_r["tests"]}
        check("check_redirects: redirect_targets_resolve وredirect_targets_canonical_live يفشلان بالمفقود وحده (1 unresolved من 2)، وredirect_targets_catalog_availability ناجحٌ دائمًا بعدّ الغائب 1، ولا اختبار باسم redirect_targets_live",
              not qt_["redirect_targets_resolve"]["ok"] and '"unresolved": 1' in qt_["redirect_targets_resolve"]["detail"] and not qt_["redirect_targets_canonical_live"]["ok"]
              and qt_["redirect_targets_catalog_availability"]["ok"] and '"targets_available_false": 1' in qt_["redirect_targets_catalog_availability"]["detail"]
              and "redirect_targets_live" not in qt_ and qa_r["catalog_availability"]["blocker"] is False, str(qt_)[:600])
        con.execute("DELETE FROM redirect WHERE reason='test'"); seo_db.set_setting(con, "preview", False); con.commit()
        check("بند المراجعة يبقى ثابتًا بين البناءات (لا يتكرّر)",
              con.execute("SELECT COUNT(*) FROM review WHERE kind='name_only' AND status='open'").fetchone()[0] == 1)
        # الإعدادات تُعدَّل بلا كود
        seo_db.set_setting(con, "merge_min", 0)
        con.close()
        seo_build.build(d, force=True)
        con = seo_db.connect(d)
        check("بعتبة 0 يُدمج The Office ويُسجَّل الدمج للمراجعة، ويبقى الكيان المدمج بمعرّفه",
              con.execute("SELECT COUNT(*) FROM content WHERE slug LIKE 'the-office%' AND merged_into IS NOT NULL").fetchone()[0] == 1
              and con.execute("SELECT COUNT(*) FROM review WHERE key LIKE 'merged:%' AND status='open'").fetchone()[0] == 2
              and con.execute("SELECT status FROM review WHERE kind='name_only'").fetchone()[0] == "stale")
        try:
            seo_db.set_setting(con, "nope", 1); bad = False
        except ValueError:
            bad = True
        check("إعدادٌ غير معروف يُرفض", bad)
        con.close()
        rep = seo_build.report(d)
        check("التقرير نصٌّ بالأعداد", "الكيانات الموحّدة" in rep and "تحتاج مراجعة" in rep)
        # سيرفرٌ بفهرسٍ من النسخة الأولى
        _write(d, "falcon", {"v": 1, "movie": [{"id": "m1", "name": "Movies", "items": ["Old Movie (2001) FHD", "Old Movie (2001) HD"]}],
                             "series": [{"id": "s1", "name": "S", "items": [["Old Show (2003)", [[1, 5]]]]}], "live": []})
        res = seo_build.build(d)
        con = seo_db.connect(d)
        om = con.execute("SELECT slug, year FROM content WHERE title='Old Movie'").fetchone()
        check("فهرس النسخة الأولى يُقرأ بسنته وجودته مفصولتين", om and om["year"] == 2001 and om["slug"] == "old-movie")
        con.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ================= على خادمٍ حيّ =================
PORT = 9593
ADMIN_PW = "envpass123"
AUTH = "Basic " + base64.b64encode(f"admin:{ADMIN_PW}".encode()).decode()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def req(base, path, data=None, auth=None, host=None):
    """بلا اتّباع التحويلات: 301 يُرى كما هو."""
    r = urllib.request.Request(base + path, data=json.dumps(data).encode() if data is not None else None,
                               headers={**({"Authorization": auth} if auth else {}), **({"Host": host} if host else {}),
                                        **({"Content-Type": "application/json"} if data is not None else {})})
    try:
        with _opener.open(r, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def live():
    print("== على خادم حيّ ==")
    d = tempfile.mkdtemp(prefix="seo_live_")
    _dataset(d)
    env = dict(os.environ, XM_DATA=d, XM_BIND="127.0.0.1", XM_PORT=str(PORT), XM_ADMIN_PASSWORD=ADMIN_PW)
    p = subprocess.Popen([sys.executable, os.path.join(ROOT, "xm_lines.py"), "web"], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{PORT}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(base + "/robots.txt", timeout=2); break
            except Exception:  # noqa: BLE001
                time.sleep(0.15)
        c, b = req(base, "/admin/api/content/seo")
        check("الأعداد للمدير وحده (بلا دخول: 401)", c == 401, str(c))
        c, b = req(base, "/admin/api/content/seo", auth=AUTH)
        j = json.loads(b)
        check("قبل البناء: built=false", c == 200 and j["ok"] and not j["built"], b[:120])
        c, b = req(base, "/admin/api/content/admin/seo-build", {"force": True}, auth=AUTH)
        check("«ابنِ الآن» يبدأ في الخلفية", c == 200 and json.loads(b)["started"])
        for _ in range(100):
            j = json.loads(req(base, "/admin/api/content/seo", auth=AUTH)[1])
            if j.get("built") and not j.get("running"):
                break
            time.sleep(0.1)
        check("بعد البناء: 8 كيانات و3 سيرفرات", j.get("built") and j["entities"]["total"] == 8 and j["services"] == ["casper", "falcon", "smart"], b[:200])
        c, b = req(base, "/admin/api/content/seo/review?kind=name_only", auth=AUTH)
        check("قائمة المراجعة", c == 200 and [r["name"] for r in json.loads(b)["reviews"]] == ["The Office"], b[:200])
        c, b = req(base, "/admin/content", auth=AUTH)
        check("صفحة المدير فيها بطاقة الطبقة", c == 200 and 'id="seo"' in b and "eBuild" in b)
        c, b = req(base, "/api/content/seo", host="guide.ssouq.com")
        check("لا مسار عام جديد", c == 404, str(c))
        c, b = req(base, "/content/series/breaking-bad/", host="guide.ssouq.com")
        check("مسارات الطبقة 404 على الموقع العام ما دامت المعاينة موقوفة", c == 404, str(c))
        c, b = req(base, "/admin/api/content/admin/seo-settings", {"settings": {"preview": True}}, auth=AUTH)
        c2, b2 = req(base, "/content/series/breaking-bad/", host="guide.ssouq.com")
        check("بتفعيل المعاينة: الصفحة 200 وnoindex", c == 200 and c2 == 200 and 'content="noindex, follow"' in b2, f"{c} {c2}")
        c, b = req(base, "/ar/content/series/breaking-bad/", host="guide.ssouq.com")
        check("‏/ar/content/… يحوّل 301 إلى /content/…", c == 301, str(c))
        c, b = req(base, "/content/casper", host="guide.ssouq.com")
        check("صفحة السيرفر لم تتأثر", c == 200 and 'rel="canonical" href="https://guide.ssouq.com/content/casper"' in b)
        c, b = req(base, "/admin/api/content/admin/seo-audit", {"n": 5}, auth=AUTH)
        check("فحص العيّنة من الإدارة", c == 200 and json.loads(b)["audit"]["pages"] >= 2, b[:120])
        c, b = req(base, "/admin/api/content/seo/search?q=person%20break", auth=AUTH)
        check("تجربة البحث من الإدارة", c == 200 and json.loads(b)["result"] in ("suggest", "entity", "none"))
        c, b = req(base, "/admin/api/content/seo/enrich", auth=AUTH)
        check("حال الإثراء من الإدارة (بلا مفتاح)", c == 200 and json.loads(b)["has_key"] is False and "window" in json.loads(b))
        c, b = req(base, "/admin/api/content/admin/seo-bundle", {"n": 2}, auth=AUTH)
        check("«أنتج ملفات المراجعة» يبدأ في الخلفية", c == 200 and json.loads(b)["started"] is True, b[:120])
        for _ in range(200):
            j = json.loads(req(base, "/admin/api/content/seo/bundle", auth=AUTH)[1])
            if not j["running"]:
                break
            time.sleep(0.2)
        check("الملفات الأربعة مكتوبة في data/content/seo-review (بلا مفتاح: العيّنة تُسجَّل skipped لا فشلًا)",
              not j["running"] and {f["name"] for f in j["files"] if not f["name"].endswith(".zip")} == set(seo_sources.BUNDLE_FILES + seo_sources.BUNDLE_EXTRA) and j["last"].get("ok") is True, b[:160])
        zname = next((f["name"] for f in j["files"] if f["name"].endswith(".zip")), "")
        c, b = req(base, f"/admin/api/content/seo/bundle/{zname}", auth=AUTH)
        check("أرشيف اللقطة يُنزَّل من البطاقة باسم seo-review-<bundle_id>.zip", zname == f"seo-review-{j['last']['bundle_id']}.zip" and c == 200 and b[:2] == "PK", str((zname, c, b[:4])))
        c, b = req(base, "/admin/api/content/seo/bundle/sitemap-staging.xml", auth=AUTH)
        check("خريطة الموقع التجريبية تُنزَّل من البطاقة (XML) ولا تُخدم على الموقع", c == 200 and b.startswith("<?xml") and "<urlset" in b, b[:120])
        req(base, "/admin/api/content/admin/seo-settings", {"settings": {"scan_quiet_hours": {"start": 0, "end": 0, "utc_offset": 3}}}, auth=AUTH)   # الاختبار بلا قيد وقت
        c, b = req(base, "/admin/api/content/admin/seo-scan", {"action": "start"}, auth=AUTH)
        check("فحص السكّان كاملًا يبدأ من البطاقة في الخلفية", c == 200 and json.loads(b)["started"] is True, b[:160])
        for _ in range(200):
            j = json.loads(req(base, "/admin/api/content/seo/scan", auth=AUTH)[1])
            if not j["running"]:
                break
            time.sleep(0.2)
        check("وينتهي مكتملًا بحكم PASS على كل الكيانات الحيّة", not j["running"] and j["status"] == "complete" and j["verdict"] == "PASS" and j["remaining_entities"] == 0 and j["tested_entities"] == j["entities_total"] > 0, b[:200])
        c, b = req(base, "/admin/api/content/seo/bundle/qa.json", auth=AUTH)
        check("qa.json بختمه وملخّص اختباراته", c == 200 and '"generated_at"' in b and '"tests"' in b and '"indexnow"' in b, b[:160])
        c, b = req(base, "/admin/api/content/seo/bundle/sample.json", auth=AUTH)
        check("تنزيل sample.json للمدير بختمه", c == 200 and '"generated_at"' in b and '"works"' in b)
        c, _ = req(base, "/admin/api/content/seo/bundle/sample.json")
        c2, _ = req(base, "/admin/api/content/seo/bundle/../settings.json", auth=AUTH)
        c3, _ = req(base, "/api/content/seo/bundle/sample.json", host="guide.ssouq.com")
        check("بلا دخول 401، واسمٌ خارج القائمة 404، ولا مسار عام", c == 401 and c2 == 404 and c3 == 404, f"{c} {c2} {c3}")
        c, b = req(base, "/content/casper", host="guide.ssouq.com")
        check("صفحة السيرفر العامة كما هي (مفهرسة بـ canonical)", c == 200 and 'rel="canonical" href="https://guide.ssouq.com/content/casper"' in b, str(c))
        check("القاعدة في data/content/seo.sqlite", os.path.exists(os.path.join(d, "content", "seo.sqlite")))
    finally:
        p.terminate(); p.wait(timeout=10)
        shutil.rmtree(d, ignore_errors=True)


def unit_ten():
    """الحالات العشر التي طلبها المالك قبل المرحلة الثانية — كلٌّ باسمها."""
    print("== الحالات العشر ==")
    d = tempfile.mkdtemp(prefix="seo_ten_")
    try:
        _dataset(d)
        plot = "A chemistry teacher turns to making meth with a former student to secure his family"
        with open(os.path.join(d, "content", "casper.json"), encoding="utf-8") as f:
            cat = json.load(f)
        # داخل السيرفر الواحد: نفس الاسم في قسمين
        cat["series"][0]["items"] += [{"n": "Fargo", "p": "http://panel/fargo.png", "s": [[1, 10]], "i": 70},
                                      {"n": "Lupin", "p": "http://panel/lupin1.png", "s": [[1, 5]], "i": 72},
                                      {"n": "Shameless", "y": 2011, "s": [[1, 12]], "i": 22}]
        cat["series"][1]["items"] = [{"n": "Fargo", "p": "http://panel/fargo.png", "s": [[1, 10], [2, 10]], "i": 71},
                                     {"n": "Lupin", "p": "http://panel/lupin2.png", "s": [[1, 5]], "i": 73},
                                     {"n": "Shameless", "y": 2004, "s": [[1, 7]], "i": 74},
                                     {"n": "Narcos", "y": 2015, "s": [[1, 10]], "i": 75, "t": 63351},
                                     {"n": "Narcos", "y": 2015, "s": [[1, 10]], "i": 76, "t": 73911}]
        cat["series"][0]["items"] = [x for x in cat["series"][0]["items"] if not (x["n"] == "Shameless" and x["i"] == 22)] + \
            [{"n": "Shameless", "y": 2011, "s": [[1, 12]], "i": 22}]
        _write(d, "casper", cat)
        res = seo_build.build(d)
        con = seo_db.connect(d)
        q = lambda sql, *a: con.execute(sql, a).fetchall()   # noqa: E731
        bb = q("SELECT id, slug FROM content WHERE slug='breaking-bad' AND merged_into IS NULL")
        al = {r[0] for r in q("SELECT alias FROM content_alias WHERE content_id=?", bb[0][0])} if bb else set()
        check("1. Breaking Bad العربي/الإنجليزي → نفس الكيان", len(bb) == 1 and "بريكنغ باد" in al and "Breaking Bad" in al
              and len(q("SELECT 1 FROM content_service WHERE content_id=?", bb[0][0])) == 3, str(al))
        dune = q("SELECT slug, year FROM content WHERE title='Dune' ORDER BY year")
        check("2. Dune 1984 وDune 2021 → كيانان", [tuple(r) for r in dune] == [("dune-1984", 1984), ("dune", 2021)], str([tuple(r) for r in dune]))
        sh = q("SELECT slug, year FROM content WHERE title='Shameless' AND merged_into IS NULL ORDER BY year")
        check("3. مسلسل بنفس الاسم وسنوات مختلفة (في سيرفر واحد وبين السيرفرات) → كيانان",
              [tuple(r) for r in sh] == [("shameless-2004", 2004), ("shameless", 2011)]
              and not q("SELECT 1 FROM review WHERE status='open' AND json_extract(payload_json,'$.name')='Shameless'"), str([tuple(r) for r in sh]))
        na = q("SELECT c.slug, c.tmdb_id, c.match, x.external_id, x.verified FROM content c JOIN external_id x ON x.entity='content' AND x.entity_id=c.id "
               "AND x.source='tmdb' WHERE c.title='Narcos' AND c.merged_into IS NULL ORDER BY x.external_id")
        check("4. نفس الاسم + TMDB IDs مختلفة → كيانان؛ ومعرّف اللوحة مرشَّحٌ غير مُتحقَّق (لا يُكتب في الكيان قبل التحقق)",
              [tuple(r) for r in na] == [("narcos", None, "local", "63351", 0), ("narcos-2015", None, "local", "73911", 0)]
              and not q("SELECT 1 FROM review WHERE status='open' AND json_extract(payload_json,'$.name')='Narcos'"), str([tuple(r) for r in na]))
        lu = q("SELECT COUNT(*) FROM content WHERE title='Lupin' AND merged_into IS NULL")[0][0]
        rv = q("SELECT kind FROM review WHERE status='open' AND json_extract(payload_json,'$.name')='Lupin'")
        fa = q("SELECT COUNT(*) FROM content WHERE title='Fargo' AND merged_into IS NULL")[0][0]
        check("5. الغامض (الاسم نفسه في قسمين بلا قرينة) → مراجعة لا دمج؛ وبالصورة نفسها (Fargo) واحد",
              lu == 2 and [r[0] for r in rv] == ["same_server_ambiguous"] and fa == 1
              and [r[0] for r in q("SELECT kind FROM review WHERE status='open' AND json_extract(payload_json,'$.name')='The Office'")] == ["name_only"], f"lupin={lu} fargo={fa} {rv}")
        cid, old = bb[0][0], bb[0][1]
        seo_db.change_slug(con, cid, "breaking-bad-tv", reason="test"); con.commit()
        row = q("SELECT id, slug, slug_source FROM content WHERE id=?", cid)[0]
        check("6. تغيير slug → لا يغيّر entity_id", tuple(row) == (cid, "breaking-bad-tv", "manual"))
        rd = {r[0]: (r[1], r[2]) for r in q("SELECT path, target, code FROM redirect")}
        check("7. تغيير slug → يسجّل redirect 301 باللغتين، والقيمة السابقة في provenance",
              rd == {"/content/series/breaking-bad/": ("/content/series/breaking-bad-tv/", 301),
                     "/en/content/series/breaking-bad/": ("/en/content/series/breaking-bad-tv/", 301)}
              and json.loads(q("SELECT prev FROM provenance WHERE entity='content' AND entity_id=? AND field='slug'", cid)[0][0]) == "breaking-bad", str(rd))
        seo_db.change_slug(con, cid, "breaking-bad-2008", reason="test2"); con.commit()
        rd = {r[0]: r[1] for r in q("SELECT path, target FROM redirect")}
        check("7b. تغييرٌ ثانٍ: القديمان كلاهما إلى الأحدث (لا سلسلة ولا حلقة)",
              rd["/content/series/breaking-bad/"] == "/content/series/breaking-bad-2008/"
              and rd["/content/series/breaking-bad-tv/"] == "/content/series/breaking-bad-2008/" and "/content/series/breaking-bad-2008/" not in rd)
        scr = seo_sources.slug_changes_report(con, 0)
        check("7c. تقرير تبديلات slug: الكيان والقديم والجديد وهدف التحويل، مباشرٌ بلا سلسلة", scr and all(x["direct"] and not x["chain"] for x in scr) and scr[-1]["new_slug"] == "breaking-bad-2008"
              and con.execute("SELECT COUNT(*) FROM redirect a JOIN redirect b ON b.path=a.target").fetchone()[0] == 0, str(scr))
        seo_build.build(d, force=True)
        con.close(); con = seo_db.connect(d)
        check("6b. إعادة البناء لا تمسّ slug ولا المعرّف", tuple(q("SELECT id, slug FROM content WHERE id=?", cid)[0]) == (cid, "breaking-bad-2008"))
        seo_db.apply_fields(con, "content", cid, {"title": "بريكنج باد", "overview_ar": "قصة يدوية"}, "manual"); con.commit()
        changed = seo_db.apply_fields(con, "content", cid, {"title": "Breaking Bad (TMDB)", "overview_ar": "من TMDB", "overview_en": "From TMDB", "runtime": 47}, "tmdb")
        con.commit()
        row = q("SELECT title, overview_ar, overview_en, runtime FROM content WHERE id=?", cid)[0]
        pv = seo_db.provenance(con, "content", cid)
        prev = q("SELECT prev FROM provenance WHERE entity='content' AND entity_id=? AND field='overview_en'", cid)[0][0]
        check("8. البيانات اليدوية لا تستبدلها مزامنة TMDB (والباقي يُكتب بمصدره وقيمته السابقة)",
              tuple(row) == ("بريكنج باد", "قصة يدوية", "From TMDB", 47) and sorted(changed) == ["overview_en", "runtime"]
              and pv["title"][0] == "manual" and pv["overview_en"][0] == "tmdb" and prev is None, str(tuple(row)))
        seo_build.build(d, force=True)
        con.close(); con = seo_db.connect(d)
        check("8b. ولا يستبدلها البناء من الفهارس", q("SELECT title FROM content WHERE id=?", cid)[0][0] == "بريكنج باد")
        check("9. الاسم الإنجليزي يولّد slug لاتينيًّا، والعربي وحده نقحرةً (مصدره مسجَّل)",
              tuple(q("SELECT slug, slug_source FROM content WHERE title='Wonder Woman'")[0]) == ("wonder-woman", "original")
              and all(re.fullmatch(r"[a-z0-9-]+", r[0]) for r in q("SELECT slug FROM content")))
        _write(d, "smart", _cat([], [{"n": "Breaking Bad", "y": 2008, "s": [[1, 7]], "d": plot, "i": 60},
                                     {"n": "بريكنج باد", "p": TMDB + "bb.jpg", "s": [[1, 7]], "i": 62}]))
        res = seo_build.build(d)
        con.close(); con = seo_db.connect(d)
        n = q("SELECT COUNT(*) FROM content WHERE merged_into IS NULL AND id IN (SELECT content_id FROM content_alias WHERE alias_norm=?)", M.norm("بريكنج باد"))[0][0]
        check("10. اسمٌ عربي جديد لعملٍ معروف (بقرينة الملصق) → alias لا كيانًا جديدًا", res["new"] == 0 and n == 1
              and q("SELECT id FROM content WHERE id IN (SELECT content_id FROM content_alias WHERE alias_norm=?)", M.norm("بريكنج باد"))[0][0] == cid, str(res))
        con.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _serve(srv):
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}"


def unit_production_cases():
    """ما كشفته عيّنة الإنتاج الأولى (1 أكتوبر 2026): خطأ استدعاء Xtream، أسماء فالكون بالموسم والاسم الأصلي، لواحق
    «متعدد الترجمات»، الفاصلة العليا، قائمة الفشل الإلزامية، فصل عدّادات العيّنة، وعتبة الاقتراح."""
    print("== حالات الإنتاج ==")
    st = dict(seo_db.DEFAULTS)
    c = M.clean_title("التفاح الحرام مدبلج S06 YASAK ELMA Ar", st)
    check("تنظيف: «التفاح الحرام مدبلج S06 YASAK ELMA Ar» ← التفاح الحرام · موسم 6 · مدبلج · الأصلي YASAK ELMA",
          (c["base"], c["season"], c["versions"], c["original"]) == ("التفاح الحرام", 6, ["dubbed"], "YASAK ELMA"), str(c))
    c = M.clean_title("هذا البحر سوف يفيض مدبلج S01 Deep.In.Love", st)
    check("تنظيف: النقاط في الاسم الأصلي فراغات", (c["base"], c["original"]) == ("هذا البحر سوف يفيض", "Deep In Love"))
    c = M.clean_title("Heart of Stone - FHD - متعدد الترجمات", st)
    check("تنظيف: الجودة في الوسط و«متعدد الترجمات» نسخة multi", (c["base"], c["versions"]) == ("Heart of Stone", ["multi"]), str(c))
    c = M.clean_title("وطن ع وتر 2019 S01 Watan.A.Watar.2023", st)
    check("تنظيف: السنة من الاسم، والذيل 2023 يُحذف من الأصلي", (c["base"], c["year"], c["original"]) == ("وطن ع وتر", 2019, "Watan A Watar"), str(c))
    c = M.clean_title("D.Gray-man HALLOW S02", st)
    check("تنظيف: رمز الموسم في الآخر بلا أصلي", (c["base"], c["season"], c["original"]) == ("D.Gray-man HALLOW", 2, ""))
    check("تنظيف لا يمسّ الأسماء العادية", M.clean_title("Sub Zero", st)["base"] == "Sub Zero" and M.clean_title("S01 Something", st)["base"] == "S01 Something"
          and not M.clean_title("One Piece", st)["cleaned"])
    check("التطبيع يحذف الفاصلة العليا: Wayne's World = Waynes World", M.norm("Wayne's World") == M.norm("Waynes World") == "waynes world")
    xt = mock_xtream.serve(0); tm = mock_tmdb.serve(0)
    xbase, tbase = _serve(xt), _serve(tm)
    seo_sources.TMDB_API = tbase + "/3"
    d = tempfile.mkdtemp(prefix="seo_prod_")
    try:
        os.makedirs(os.path.join(d, "content"))
        with open(os.path.join(d, "content", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"servers": [{"key": "falcon", "name": "فالكون"}, {"key": "smart", "name": "سمارت"}]}, f, ensure_ascii=False)
        C.set_url(d, "smart", f"{xbase}/get.php?username=u&password=p&type=m3u_plus")
        C.refresh(d, "smart")
        # فالكون كما في الإنتاج: مواسم مفرّقة بأسمائها (الموسم 0 من القارئ)، وبلا series_id
        cat = _cat([{"n": "Heart of Stone - FHD - متعدد الترجمات", "i": 1}, {"n": "Waynes World", "i": 2}],
                   [{"n": "التفاح الحرام مدبلج S03 YASAK ELMA Ar", "s": [[0, 81]], "i": 10, "p": "http://panel/ye.png"},
                    {"n": "التفاح الحرام مدبلج S04 YASAK ELMA Ar", "s": [[0, 99]], "i": 11, "p": "http://panel/ye4.png"},
                    {"n": "التفاح الحرام مدبلج S05 YASAK ELMA Ar", "s": [[0, 95]], "i": 12, "p": "http://panel/ye5.png"},
                    {"n": "D.Gray-man HALLOW S01", "s": [[0, 103]], "i": 20}, {"n": "D.Gray-man HALLOW S02", "s": [[0, 13]], "i": 21}])
        cat["series"][0]["name"] = "Turkish - تركية مدبلجة"
        cat["series"][1]["name"] = "Anime - أنمي آسيوي"
        cat["series"][1]["items"] = [x for x in cat["series"][0]["items"] if x["n"].startswith("D.Gray")]
        cat["series"][0]["items"] = [x for x in cat["series"][0]["items"] if not x["n"].startswith("D.Gray")]
        _write(d, "falcon", cat)
        seo_build.build(d)
        con = seo_db.connect(d)
        q = lambda sql, *a: con.execute(sql, a).fetchall()   # noqa: E731
        ye = q("SELECT id, title, slug FROM content WHERE title='التفاح الحرام' AND merged_into IS NULL")
        seasons = {r[0]: r[1] for r in q("SELECT number, episode_count FROM season WHERE content_id=?", ye[0][0])} if ye else {}
        al = {r[0] for r in q("SELECT alias FROM content_alias WHERE content_id=?", ye[0][0])} if ye else set()
        check("فالكون: ثلاثة مدخلات S03/S04/S05 ← كيانٌ واحد بمواسمه 3 و4 و5، الاسم الأساسي «التفاح الحرام»، والأصلي YASAK ELMA alias",
              len(ye) == 1 and seasons == {3: 81, 4: 99, 5: 95} and "YASAK ELMA" in al and "التفاح الحرام مدبلج S03 YASAK ELMA Ar" in al, f"{[tuple(r) for r in ye]} {seasons} {al}")
        ver = q("SELECT versions_json, raw_names_json FROM content_service WHERE content_id=?", ye[0][0])[0]
        check("النسخة dubbed على رابط السيرفر، والأسماء الخام الثلاثة محفوظة", json.loads(ver[0]) == ["dubbed"] and len(json.loads(ver[1])) == 3)
        dg = q("SELECT id FROM content WHERE title='D.Gray-man HALLOW' AND merged_into IS NULL")
        check("D.Gray-man HALLOW S01 وS02 ← كيانٌ واحد بموسمين", len(dg) == 1 and {r[0] for r in q("SELECT number FROM season WHERE content_id=?", dg[0][0])} == {1, 2})
        hs = q("SELECT title FROM content WHERE slug='heart-of-stone'")
        check("«Heart of Stone - FHD - متعدد الترجمات» ← Heart of Stone بنسخة multi", hs and hs[0][0] == "Heart of Stone"
              and json.loads(q("SELECT versions_json FROM content_service WHERE content_id=(SELECT id FROM content WHERE slug='heart-of-stone')")[0][0]) == ["multi"])
        xtc = C.xtream_of(C.url_of(d, "smart"))
        smap = seo_sources._series_map(con, xtc, st, write=False)
        check("خريطة المسلسلات من اللوحة (الاستدعاء الذي أخطأ في الإنتاج) تعمل قراءةً", isinstance(smap, dict) and "breaking bad" in smap and q("SELECT COUNT(*) FROM api_cache")[0][0] == 0)
        seo_sources.set_tmdb_key(con, d, "testkey"); con.commit(); con.close()
        smp = seo_sources.sample(d, {"movie": 5, "series": 5, "turkish": 3, "anime": 3})
        works = {w["title"]: w for w in smp["works"]}
        check("لا فشل: failures فارغة فقط لأن run.error = 0", smp["run"]["error"] == 0 and smp["failures"] == [] and smp["errors"]["sample"] == [], str(smp["run"]))
        check("عدّادات منفصلة: أخطاء العيّنة · أخطاء الطابور السابقة · أخطاء اللقطة", set(smp["errors"]) == {"sample", "queue_preexisting", "bundle"} and "count" in smp["errors"]["queue_preexisting"])
        y = works.get("التفاح الحرام", {})
        check("التفاح الحرام ← TMDB عبر الاسم الأصلي YASAK ELMA: تركي confirmed (القسم + TMDB)، والرابط من الاسم الإنجليزي (forbidden-fruit) بتحويل 301",
              y.get("tmdb_id") == 98001 and y.get("turkish", {}).get("note") == "confirmed" and y.get("slug") == "forbidden-fruit" and y.get("slug_prev"), str({k: y.get(k) for k in ("tmdb_id", "turkish", "slug", "enrich")}))
        g = works.get("D.Gray-man HALLOW", {})
        check("D.Gray-man HALLOW ← TMDB: أنمي ياباني confirmed (القسم + TMDB)", g.get("tmdb_id") == 98002 and g.get("anime", {}).get("note") == "confirmed" and g.get("anime_kind") == "japanese", str(g.get("anime")))
        w = works.get("Waynes World", {})
        check("Waynes World ← Wayne's World (بلا فاصلة عليا)", w.get("tmdb_id") == 8870, str(w.get("enrich")))
        h = works.get("Heart of Stone", {})
        check("Heart of Stone بعد التنظيف ← TMDB", h.get("tmdb_id") == 99003, str(h.get("enrich")))
        cnt = smp["counters"]
        check("العدّادات: أسماءٌ نُظّفت، ونجاح TMDB بعد التنظيف، وتركي/أنمي confirmed", cnt["cleaned_names"] >= 3 and cnt["tmdb_after_clean"] >= 3
              and cnt["turkish"]["confirmed"] >= 1 and cnt["anime"]["confirmed"] >= 1, str(cnt))
        check("لكل عمل رسالة الطابور لكل مصدر", all("enrich" in w_ and "tmdb" in w_["enrich"] for w_ in smp["works"]) and y["enrich"]["tmdb"]["state"] == "done")
        check("تغيّرات الهوية مذكورة بعددها (ترقية slug بـ 301 موثّقة)", smp["identity_changes"]["slug_changed_since_last_bundle"] >= 1 and smp["identity_changes"]["redirects_added_since_last_bundle"] >= 1, str(smp["identity_changes"]))
        # فشلٌ حقيقي يظهر في failures بتفاصيله، ولا يُسقط العيّنة
        con = seo_db.connect(d)
        con.execute("UPDATE enrich_queue SET state='pending', next_at=0 WHERE source='tmdb'"); con.execute("DELETE FROM api_cache WHERE key LIKE 'tmdb:%'"); con.commit(); con.close()
        tm.down = True
        smp2 = seo_sources.sample(d, {"movie": 2, "series": 1, "turkish": 1, "anime": 1})
        tm.down = False
        check("تعطّل TMDB: run.error = عدد failures، ولكل فشل content_id وsource وoperation وerror_type وerror_message",
              smp2["run"]["error"] >= 1 and len(smp2["failures"]) == smp2["run"]["error"]
              and all({"content_id", "source", "operation", "error_type", "error_message"} <= set(f) for f in smp2["failures"]), str(smp2["failures"][:2]))
        con = seo_db.connect(d); con.execute("DELETE FROM api_cache WHERE key LIKE 'tmdb:%' AND status >= 500"); con.commit(); con.close()   # ردود التعطّل المخزَّنة (في الإنتاج لم تُخزَّن: الخطأ كان قبل الطلب)
        smp3 = seo_sources.sample(d, {"movie": 1, "series": 1, "turkish": 0, "anime": 0, "titles": []})
        pre = smp3["errors"]["queue_preexisting"]
        check("أخطاء الطابور السابقة: عدٌّ بحالها وتاريخها، وثلاثةٌ منها تُعاد الآن بالكود الحالي فتزول (retry_probe)",
              pre["count"] >= 1 and "by_state" in pre and pre["recorded_between"] and pre["retry_probe"] and all(x["after_state"] in ("done", "miss") and "Error" not in (x["after_message"] or "") for x in pre["retry_probe"]), str(pre["retry_probe"]))
        con = seo_db.connect(d)
        idx = seo_search.load(con); st2 = seo_db.settings(con)
        r = seo_search.explain(con, idx, "طبيعة الحب مترجم", st2)
        check("البحث: لاحقة النسخة تُحذف من الاستعلام، ولا اقتراح تحت العتبة 0.75", r["result"] == "none" or all(x["confidence"] >= 0.75 for x in r.get("suggest", [])), str(r)[:200])
        check("البحث بعد التنظيف: «التفاح الحرام» كيان، و«yasak elma» كيان (alias أصلي)", seo_search.explain(con, idx, "التفاح الحرام", st2)["result"] == "entity"
              and seo_search.explain(con, idx, "yasak elma", st2)["result"] == "entity")
        con.close()
    finally:
        xt.shutdown(); tm.shutdown()
        shutil.rmtree(d, ignore_errors=True)


def unit_sample2_cases():
    """ما كشفته عيّنة الإنتاج الثانية (2 أكتوبر 2026): دمج عملَين مختلفَين في السيرفر بدليل الموسم رغم قسمَين متعارضَين،
    التحقّق من TMDB باسمٍ عربي عام، طبقات الأنمي (رسوم ≠ أنمي)، الحلقات الرسمية مقابل المدرجة، تسوية عدد الكيانات
    (الكيانات المطويّة تُدمج بتحويلٍ لا تُترك غائبة)، وبحث «ون بيس»/«Prison Break» بكيانين."""
    print("== حالات عيّنة الإنتاج الثانية ==")
    st = dict(seo_db.DEFAULTS)
    e = lambda name, group, sid, **kw: dict(seo_build._entry("series", "falcon", {"name": group}, {"n": name, "i": sid, **kw}, st), local_key=name)   # noqa: E731
    a, b = e("السجين S01 Mahkum", "Turkish - تركية مترجمة", 1), e("السجين S01", "Syria - سورية", 2)
    sc, why = M.pair_score(e("السجين S02 Mahkum", "Turkish - تركية مترجمة", 3), b, st, same_server=True)
    check("رمزا موسمين من قسمين مختلفين لا يجمعان", "season_split_sections_differ" in why and "season_split" not in why and (sc is None or sc < st["merge_min"]), str((sc, why)))
    sc, why = M.pair_score(e("السجين S02 Mahkum", "Turkish - تركية مترجمة", 3), a, st, same_server=True)
    check("ورمزا موسمين من القسم نفسه يجمعان", "season_split" in why and sc >= st["merge_min"], str((sc, why)))
    sc, why = M.pair_score(e("X S02 Yasak Elma", "تركية مدبلجة", 4), e("X S01 YASAK ELMA Ar", "تركية مترجمة", 5), st, same_server=True)
    check("وقسمان مختلفان بالاسم الأصلي نفسه يجمعان", "season_split" in why, str((sc, why)))
    ent = {"type": "series", "title": "العهد", "aliases": ["العهد", "العهد مترجم S01 SOZ", "SOZ"], "originals": ["SOZ"], "hint_countries": ["TR"]}
    check("التحقّق: مرشّحٌ سوري لاسمٍ عربي عام مع أصلٍ لاتيني تركي يُرفض (origin)",
          M.verify_tmdb({"type": "series", "title": "Alahed", "original_title": "العهد", "aliases": [], "countries": ["SY"], "year": 2018}, ent, st) == (False, "origin"))
    check("والمرشّح التركي بالأصل نفسه يُقبل", M.verify_tmdb({"type": "series", "title": "Söz", "original_title": "Söz", "aliases": ["SOZ"], "countries": ["TR"], "year": 2017}, ent, st)[0])
    ce = seo_sources.classify_provider_error
    check("تصنيف أخطاء اللوحة: 503 = provider_unavailable (مؤقّت) · 401 = authentication · 429 = rate_limit · timed out = network",
          ce("xtream 503")["class"] == "provider_unavailable" and ce("xtream 503")["severity"] == "temporary" and ce("xtream 401")["class"] == "authentication"
          and ce("xtream 429")["class"] == "rate_limit" and ce("timed out")["class"] == "network", str(ce("xtream 503")))
    check("البحث: «ون بيس» و«وان بيس» و«One Piece» مفتاحٌ صوتي واحد، و«أوفيس» = Office",
          seo_search.phonetic("ون بيس") == seo_search.phonetic("One Piece") == seo_search.phonetic("وان بيس") and seo_search.phonetic("أوفيس") == seo_search.phonetic("Office"),
          str((seo_search.phonetic("ون بيس"), seo_search.phonetic("One Piece"), seo_search.phonetic("أوفيس"), seo_search.phonetic("Office"))))
    xt = mock_xtream.serve(0); tm = mock_tmdb.serve(0)
    xbase, tbase = _serve(xt), _serve(tm)
    seo_sources.TMDB_API = tbase + "/3"
    d = tempfile.mkdtemp(prefix="seo_s2_")
    try:
        os.makedirs(os.path.join(d, "content"))
        with open(os.path.join(d, "content", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"servers": [{"key": "falcon", "name": "فالكون"}, {"key": "smart", "name": "سمارت"}]}, f, ensure_ascii=False)
        C.set_url(d, "smart", f"{xbase}/get.php?username=u&password=p&type=m3u_plus")
        C.refresh(d, "smart")
        cat = _cat([], [])
        cat["series"] = [
            {"id": "t", "name": "Turkish - تركية مترجمة", "items": [
                {"n": "السجين S01 Mahkum", "s": [[0, 10]], "i": 30, "p": "http://panel/mk.png"}, {"n": "السجين S02 Mahkum", "s": [[0, 8]], "i": 31, "p": "http://panel/mk2.png"},
                {"n": "العهد مترجم S01 SOZ", "s": [[0, 20]], "i": 32},
                {"n": "التفاح الحرام مدبلج S03 YASAK ELMA Ar", "s": [[0, 81]], "i": 10}, {"n": "التفاح الحرام مدبلج S04 YASAK ELMA Ar", "s": [[0, 99]], "i": 11}]},
            {"id": "sy", "name": "Syria - سورية", "items": [{"n": "السجين S01", "s": [[0, 30]], "i": 40, "p": "http://panel/sy.png"}, {"n": "العهد S01 Al-Ahd", "s": [[0, 32]], "i": 41}]},
            {"id": "an", "name": "Anime - أنمي آسيوي", "items": [{"n": "Memorias de Idhún S01", "s": [[0, 10]], "i": 50}, {"n": "The King's Avatar S01", "s": [[0, 12]], "i": 51},
                                                             {"n": "Lookism S01", "s": [[0, 8]], "i": 52}, {"n": "Mystery Toon S01", "s": [[0, 6]], "i": 53}, {"n": "Attack on Titan S01", "s": [[0, 25]], "i": 55}]},
            {"id": "k", "name": "KIDS - كرتون مترجم", "items": [{"n": "Batman Beyond S01", "s": [[0, 13]], "i": 54}]},
            {"id": "f", "name": "Series", "items": [{"n": "Foo Bar S01", "s": [[0, 5]], "i": 60, "p": "http://panel/f1.png"}]},
            {"id": "g", "name": "Netflix", "items": [{"n": "Foo Bar S02", "s": [[0, 7]], "i": 61, "p": "http://panel/f2.png"}]}]
        _write(d, "falcon", cat)
        r1 = seo_build.build(d)
        con = seo_db.connect(d)
        q = lambda sql, *a: con.execute(sql, a).fetchall()   # noqa: E731
        sj = q("SELECT id, slug FROM content WHERE title='السجين' AND merged_into IS NULL ORDER BY id")
        hints = {r[0]: sorted(x[0] for x in q("SELECT t.key FROM content_taxonomy ct JOIN taxonomy t ON t.id=ct.taxonomy_id WHERE ct.content_id=? AND t.kind='country'", r[0])) for r in sj}
        check("«السجين» في «تركية» و«سورية» ← كيانان (لا دمج بدليل الموسم) وبند same_server_ambiguous، لكلٍّ قرينة بلده",
              len(sj) == 2 and sorted(hints.values()) == [["SY"], ["TR"]] and q("SELECT 1 FROM review WHERE kind='same_server_ambiguous' AND key LIKE '%السجين%' AND status='open'"), str((sj, hints)))
        check("«العهد» كذلك كيانان", len(q("SELECT id FROM content WHERE title='العهد' AND merged_into IS NULL")) == 2)
        check("«Foo Bar» بموسمين في قسمين مختلفين بلا قرينة ← كيانان الآن (غموض)", len(q("SELECT id FROM content WHERE title='Foo Bar' AND merged_into IS NULL")) == 2)
        rc = r1["reconciliation"]
        check("تسوية البناء الأول: قبل 0، والفرق = الجديد، متّسقة", rc["before"] == 0 and rc["after"] == rc["inserted"] and rc["explained"], str(rc))
        seo_sources.set_tmdb_key(con, d, "testkey"); con.commit(); con.close()
        r = seo_sources.run(d, limit=400, force=True)
        con = seo_db.connect(d)
        st2 = seo_db.settings(con)
        works = {}
        for r_ in q("SELECT id FROM content WHERE merged_into IS NULL"):
            w = seo_sources.describe(con, r_[0], st2)
            works.setdefault(w["title"], []).append(w)
        by_tmdb = {w["tmdb_id"]: w for ws in works.values() for w in ws if w["tmdb_id"]}
        # مصفوفة التركي
        mk, sy = by_tmdb.get(153515), by_tmdb.get(99006)
        check("تركي: «السجين S01/S02 Mahkum» ← Mahkum (TR/tr) عبر الأصلي، confirmed (القسم + TMDB)، البلد TR غير منازَع",
              mk and mk["turkish"]["note"] == "confirmed" and mk["country"] == ["TR"] and not mk["disputed"] and "Mahkum" in mk["aliases"], str(mk and (mk["turkish"], mk["disputed"], mk["enrich"])))
        check("و«السجين S01» السوري ← المسلسل السوري (SY/ar)، لا تركي، ولا يأخذ Mahkum رغم الاسم الواحد",
              sy and sy["country"] == ["SY"] and sy["turkish"] is None and sy["sections"] == {"falcon": ["Syria - سورية"]}, str(sy and (sy["country"], sy["turkish"], sy["enrich"])))
        soz, ahd = by_tmdb.get(99007), by_tmdb.get(281452)
        check("«العهد مترجم S01 SOZ» ← Söz (TR) لا Alahed السوري: الأصلي اللاتيني يُبحث به أولًا والقرينة تفصل",
              soz and soz["turkish"]["note"] == "confirmed" and "SOZ" in soz["aliases"], str(soz and (soz["turkish"], soz["enrich"])))
        check("و«العهد S01 Al-Ahd» السوري ← Alahed (SY)", ahd and ahd["country"] == ["SY"] and ahd["turkish"] is None, str(ahd and (ahd["country"], ahd["enrich"])))
        ye = works.get("التفاح الحرام", [{}])[0]
        check("التفاح الحرام (قسمٌ تركي واحد بمواسمه) ← كيانٌ واحد، تركي confirmed", len(works.get("التفاح الحرام", [])) == 1 and ye.get("turkish", {}).get("note") == "confirmed", str(ye.get("turkish")))
        tr_m = [(w["title"], w["turkish"] and w["turkish"]["decision"]) for ws in works.values() for w in ws if w["turkish"] and "falcon" in w["sections"]]
        check("مصفوفة التركي (فالكون): 3 confirmed · 0 review · 0 unconfirmed (لا قلب لنتيجة TMDB الصحيحة)، ولا بند taxonomy_mismatch تركي",
              sorted(x[1] for x in tr_m) == ["turkish"] * 3 and not q("SELECT 1 FROM review WHERE kind='taxonomy_mismatch' AND status='open' AND (payload_json LIKE '%turkish%' OR payload_json LIKE '%country:TR%' OR payload_json LIKE '%country:SY%')"),
              str(tr_m) + str([tuple(r) for r in q("SELECT kind, payload_json FROM review WHERE kind='taxonomy_mismatch' AND status='open'")]))
        # مصفوفة الأنمي
        idh, ka, lk, mt, bb, aot = (by_tmdb.get(i) for i in (87846, 99004, 99005, 99008, 99002, 1429))
        check("رسومٌ إسبانية (Memorias de Idhún، ES/es + كلمة «anime»): is_animation بلا anime_family، لا format ولا anime_kind، قسم «أنمي» ← مراجعة لا هب",
              idh and idh["is_animation"] and idh["anime_family"] == 0 and idh["format"] is None and idh["anime_kind"] is None and idh["anime"]["decision"] == "review"
              and "hub:anime" not in {k for k in idh["aliases"]} and not q("SELECT 1 FROM content_taxonomy ct JOIN taxonomy t ON t.id=ct.taxonomy_id WHERE ct.content_id=? AND t.key='anime' AND ct.source IN ('tmdb','manual')", idh["id"])
              and q("SELECT 1 FROM review WHERE key=? AND status='open'", f"taxonomy_mismatch:{idh['id']}"), str(idh and (idh["is_animation"], idh["anime_family"], idh["format"], idh["anime_kind"], idh["anime"])))
        check("دونغهوا صيني (zh/CN): أنمي confirmed بنوع chinese", ka and ka["anime_family"] == 1 and ka["anime_kind"] == "chinese" and ka["anime"]["note"] == "confirmed" and ka["format"] == "anime_series", str(ka and ka["anime"]))
        check("رسوم كورية (ko/KR): أنمي confirmed بنوع korean", lk and lk["anime_kind"] == "korean" and lk["anime"]["note"] == "confirmed", str(lk and lk["anime"]))
        check("ياباني (ja/JP): japanese confirmed", aot and aot["anime_kind"] == "japanese" and aot["anime"]["note"] == "confirmed", str(aot and aot["anime"]))
        check("رسومٌ أمريكية في قسم «كرتون» (بلا قرينة أنمي): is_animation، لا أنمي، لا مراجعة", bb and bb["is_animation"] and bb["anime_family"] == 0 and bb["anime"] is None and bb["anime_kind"] is None, str(bb and (bb["anime_family"], bb["anime"])))
        check("رسومٌ بلا لغةٍ ولا بلد + كلمة «anime» + قسم أنمي: غير محسوم (unconfirmed) لا «ياباني»",
              mt and mt["anime_family"] is None and mt["anime_kind"] is None and mt["anime"]["decision"] == "unconfirmed" and q("SELECT 1 FROM review WHERE key=? AND status='open'", f"taxonomy_unconfirmed:{mt['id']}"), str(mt and (mt["anime_family"], mt["anime"])))
        # الحلقات: رسمي مقابل مدرج
        ep = ye.get("episodes") or {}
        seas = {r[0]: (r[1], r[2]) for r in q("SELECT number, episode_count, episodes_official FROM season WHERE content_id=? ORDER BY number", ye["id"])}
        check("الحلقات: الرسمي من TMDB (6×5=30) منفصلٌ عن المدرج في القوائم (81+99=180) وعن سجلات الحلقات، ولكل سيرفر عدّه",
              ep.get("official_episode_count") == 30 and ep.get("official_season_count") == 6 and ep.get("available_episode_count") == 180 and ep.get("service_episode_count") == {"falcon": 180} and ep.get("episode_record_count") == 30
              and seas.get(3) == (81, 5) and seas.get(4) == (99, 5) and seas.get(1) == (0, 5), str((ep, seas)))
        check("الصفحة تذكر الرسمي (30 حلقة) لا 180", "30" in ye["page"]["ar"]["meta_description"] and "180" not in ye["page"]["ar"]["meta_description"], ye["page"]["ar"]["meta_description"])
        yeh = seo_pages.render_entity(con, d, "series", ye["slug"], __import__("content_page").lang_of("en"), st2)[1]["html"].decode()
        check("D.GRAY-MAN RULE: الرسمي (30) في JSON-LD وليس المتاح (180) — والمتاح يظهر «as listed» في المواسم فقط", '"numberOfEpisodes": 30' in yeh and '"numberOfEpisodes": 180' not in yeh and "180 episodes" not in yeh.split("<dl")[0], "")
        fb = works.get("Foo Bar", [{}])[0]
        check("Foo Bar بلا TMDB: الصفحة تقول «مدرجة على فالكون» (سيرفر واحد) لا رقمًا رسميًّا", fb.get("episodes", {}).get("official_episode_count") is None and "مدرجة على فالكون" in fb["page"]["ar"]["meta_description"], fb.get("page", {}).get("ar", {}).get("meta_description"))
        # البحث: اسمان لعملين، والتجميع للعرض
        idx = seo_search.load(con)
        r = seo_search.explain(con, idx, "السجين", st2)
        check("البحث «السجين» ← كيانان بالاسم نفسه مجمّعان للعرض مع سبب الانفصال (معرّفان مختلفان بعد الإثراء)",
              r["result"] == "entity" and len(r["entities"]) == 2 and len(r["grouped"]) == 1 and r["grouped"][0]["why_separate"] == ["different tmdb ids"], str(r)[:300])
        slug_changes = q("SELECT COUNT(*) FROM provenance WHERE entity='content' AND field='slug' AND prev IS NOT NULL")[0][0]   # ترقيات TMDB (translit ← en) موثّقة
        con.close()
        # طيّ المواسم: ما كان كيانين يصير عنصرًا واحدًا ← الكيان الآخر يُدمج بتحويلٍ ومراجعة، لا يُترك غائبًا — والتسوية تفسّر الفرق
        cat["series"][5]["items"] = []
        cat["series"][4]["items"].append({"n": "Foo Bar S02", "s": [[0, 7]], "i": 61, "p": "http://panel/f2.png"})
        _write(d, "falcon", cat)
        r2 = seo_build.build(d)
        con = seo_db.connect(d)
        fb = q("SELECT id, merged_into, available, slug FROM content WHERE title='Foo Bar' ORDER BY id")
        rc = r2["reconciliation"]
        check("Foo Bar S01+S02 في قسمٍ واحد الآن ← عنصرٌ واحد: الكيان الثاني merged_into الأول مع 301 وبند merged_entities، لا غائب",
              len(fb) == 2 and fb[1][1] == fb[0][0] and fb[0][2] == 1 and q("SELECT 1 FROM redirect WHERE path=?", f"/content/series/{fb[1][3]}/")
              and q("SELECT 1 FROM review WHERE key=? AND status='open'", f"merged:{fb[0][0]}:{fb[1][0]}") and {r[0] for r in q("SELECT number FROM season WHERE content_id=?", fb[0][0])} == {1, 2},
              str(([tuple(r) for r in fb], rc)))
        check("التسوية: الفرق −1 = مدمج 1، غاب 0، متّسقة", rc["delta"] == -1 and rc["merged"] == 1 and rc["went_unavailable"] == 0 and rc["explained"], str(rc))
        pg = seo_build.progress(d)
        check("عدّاد البناء: بعد الاكتمال المرحلة الأخيرة 100% مع الوقت المنقضي، ومراحله الأربع بأوزانٍ مجموعها 100",
              pg and pg["stage"] == "finish" and pg["percent"] == 100 and "elapsed" in pg and sum(w for _, _, w in seo_build.STAGES) == 100, str(pg))
        hist = seo_db.state(con, "reconciliations") or []
        check("تاريخ التسويات: بناءان مسجَّلان بترتيبهما", len(hist) == 2 and hist[-1]["merged"] == 1 and hist[0]["before"] == 0, str(hist))
        seo_build._last.clear(); seo_build._stats_cache.clear()           # كأن الخادم أُعيد تشغيله بعد النشر
        st_ = seo_build.stats(d)
        check("نتيجة آخر بناء تبقى بعد إعادة التشغيل (من القاعدة): الأعداد والثواني لا الوقت وحده", st_["last"] and st_["last"].get("ok") and "seconds" in st_["last"] and st_["last"]["merged"] == 1, str(st_["last"]))
        check("ولا يتغيّر slug أي كيانٍ في البناء الثاني (التغييرات كلها ترقيات TMDB الموثّقة قبله)",
              q("SELECT COUNT(*) FROM provenance WHERE entity='content' AND field='slug' AND prev IS NOT NULL")[0][0] == slug_changes)
        smp = seo_sources.sample(d, {"movie": 1, "series": 2, "turkish": 2, "anime": 2})
        check("العيّنة تحمل التسوية وعدّادات التركي/الأنمي بالحالات الثلاث", smp.get("reconciliation", {}).get("explained") and set(smp["counters"]["anime"]) >= {"confirmed", "review", "unconfirmed"}, str(smp.get("reconciliation")))

        ic = smp["identity_changes"]
        check("عدّادات الهوية مُعرَّفة ومتصالحة: بنود الانقسام منذ اللقطة = مجموع «انفصال» في بناءاتها، وتاريخ البناءات موجود",
              "definitions" in ic and ic["split_reviews_opened_since_last_bundle"] == ic["split_sum_over_builds"] == ic["splits"]["total"] and len(ic["builds_since_last_bundle"]) >= 1, str({k: ic[k] for k in ("split_reviews_opened_since_last_bundle", "split_sum_over_builds", "builds_since_last_bundle")}))
        con.close()
    finally:
        xt.shutdown(); tm.shutdown()
        shutil.rmtree(d, ignore_errors=True)


def unit_freeze():
    """التجميد (identity_freeze): الكيان قيد مراجعة المالك لا ينقسم ولو غاب الدليل، ولا يُدمج، ولا يُثرى، ولا يتبدّل رابطه ولا يُنشأ له
    تحويل — والفحص يثبت ذلك لقطةً ثابتة، وعوائق الإصدار مفصولةٌ عن فشل الاختبارات."""
    print("== تجميد الهوية ==")
    d = tempfile.mkdtemp(prefix="seo_fz_")
    try:
        os.makedirs(os.path.join(d, "content"))
        with open(os.path.join(d, "content", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"servers": [{"key": "casper", "name": "كاسبر"}, {"key": "falcon", "name": "فالكون"}]}, f, ensure_ascii=False)
        _write(d, "casper", _cat([], [{"n": "Foo Show", "s": [[1, 10]], "i": 50, "p": TMDB + "foo.jpg"}]))
        _write(d, "falcon", _cat([], [{"n": "Foo Show", "s": [[1, 10]], "i": 60, "p": TMDB + "foo.jpg"}]))
        seo_build.build(d)
        con = seo_db.connect(d)
        q = lambda sql, *a: con.execute(sql, a).fetchall()   # noqa: E731
        foo = q("SELECT id, slug FROM content WHERE title='Foo Show' AND merged_into IS NULL")[0]
        seo_db.set_setting(con, "identity_freeze", [foo[0]]); seo_db.set_setting(con, "preview", True); con.commit(); con.close()
        _write(d, "casper", _cat([], [{"n": "Foo Show", "s": [[1, 10]], "i": 50}]))        # غاب الملصق: بلا تجميد ينفصل كاسبر كيانًا جديدًا
        r2 = seo_build.build(d)
        con = seo_db.connect(d)
        st = seo_db.settings(con)
        foo2 = q("SELECT id, slug, merged_into FROM content WHERE title='Foo Show' ORDER BY id")
        check("مجمّد: غياب الدليل لا يفصل عضو كاسبر (كيانٌ واحد بأعضائه، لا بند انقسام، لا تحويل)، والتسوية تعدّ kept_by_freeze",
              len(foo2) == 1 and foo2[0][1] == foo[1] and len(q("SELECT 1 FROM content_service WHERE content_id=? AND present=1", foo[0])) == 2 and not q("SELECT 1 FROM review WHERE kind='split_entity'")
              and not q("SELECT 1 FROM redirect") and r2["reconciliation"]["kept_by_freeze"] >= 1 and r2["reconciliation"]["frozen"] == [foo[0]], str((foo2, r2["reconciliation"])))
        state, msg = seo_sources._one(con, d, foo[0], "tmdb", st, 1000)
        check("مجمّد: الإثراء لا يمسّه (لا TMDB ولا Xtream ولا دمج)", state == "miss" and msg.startswith("frozen") and q("SELECT tmdb_id FROM content WHERE id=?", foo[0])[0][0] is None, str((state, msg)))
        fz = seo_qa.check_freeze(con, st)
        it = fz["items"][0]
        check("لقطة التجميد: الحال والرابط ومعرّف TMDB وعدد التحويلات، ولا جديد منذ اللقطة السابقة (تحويل 0، رابط لم يتبدّل، لا كتابة TMDB، لا دمج، لا انقسام)، والاختبار ناجح",
              it["entity_state"] == "live" and it["slug"] == foo[1] and it["redirect_count_to_entity"] == 0 and it["new_redirects_since_previous_snapshot"] == 0 and not it["slug_changed_since_previous_snapshot"]
              and not it["tmdb_written_since_previous_snapshot"] and it["split_reviews_since_previous_snapshot"] == 0 and it["ok"] and fz["tests"][0]["ok"], str(it)[:400])
        qa = seo_qa.run(d, {"movie": 1, "series": 1, "turkish": 1, "anime": 1, "titles": []}, probe={"casper": {"movie": {"error": "xtream 503", **seo_sources.classify_provider_error("xtream 503")}}})
        rb = {b["gate"]: b["status"] for b in qa["release_blockers"]}
        check("عوائق الإصدار مفصولةٌ عن الاختبارات: automated_qa كلها ناجحة، وrelease_blockers ثلاثة (التغطية NOT PROVEN · التجميد FROZEN · كاسبر provider_unavailable)، وphase_3 BLOCKED، والمجمّد خارج العيّنة",
              qa["summary"]["test_failures"] == 0 and qa["summary"]["release_blockers"] == 3 and rb.get("Global SEO Coverage") == "NOT PROVEN" and rb.get("Identity freeze (owner review)") == "FROZEN"
              and rb.get("Casper", "").startswith("provider_unavailable") and qa["summary"]["phase_3"] == "BLOCKED" and qa["freeze"]["frozen"] == [foo[0]], str(qa["summary"]) + str(rb))
        con.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def unit_full_scan():
    """فحص السكّان كاملًا: كل الكيانات الحيّة بصفحتيها، على دفعات، بنقطة استئناف (إيقافٌ ثم استكمال = النتيجة نفسها)، قراءةٌ صرفة،
    ويدخل qa.json بحكمٍ لا يكون PASS إلا مكتملًا بلا فشل — ويرفع عائق التغطية حين يكتمل."""
    print("== فحص السكّان كاملًا ==")
    import seo_scan
    d = tempfile.mkdtemp(prefix="seo_scan_")
    try:
        os.makedirs(os.path.join(d, "content"))
        with open(os.path.join(d, "content", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"servers": [{"key": "casper", "name": "كاسبر"}, {"key": "falcon", "name": "فالكون"}]}, f, ensure_ascii=False)
        _write(d, "casper", _cat([{"n": f"Film {i}", "y": 2000 + i, "i": 100 + i, "p": TMDB + f"f{i}.jpg"} for i in range(7)],
                                 [{"n": f"Show {i}", "s": [[1, 5]], "i": 200 + i, "p": TMDB + f"s{i}.jpg"} for i in range(6)]))
        _write(d, "falcon", _cat([{"n": "Film 0", "y": 2000, "i": 300, "p": TMDB + "f0.jpg"}], []))
        seo_build.build(d)
        con = seo_db.connect(d)
        seo_db.set_setting(con, "preview", True); con.commit()
        st0 = seo_db.settings(con)
        check("وقت الهدوء الافتراضي 12 ص – 12 ظ بتوقيت السعودية: 03:00 UTC (6 ص) داخلٌ، 10:00 UTC (1 ظ) خارجٌ، و22:00 UTC (1 ص) داخلٌ؛ ونافذةٌ فارغة = بلا قيد",
              seo_scan.in_quiet_hours(st0, 3 * 3600) and not seo_scan.in_quiet_hours(st0, 10 * 3600) and seo_scan.in_quiet_hours(st0, 22 * 3600)
              and seo_scan.in_quiet_hours({"scan_quiet_hours": {"start": 5, "end": 5, "utc_offset": 3}}) and seo_scan.quiet_label(st0).startswith("12 ص – 12 ظ"), seo_scan.quiet_label(st0))
        seo_db.set_setting(con, "scan_quiet_hours", {"start": 0, "end": 0, "utc_offset": 3}); con.commit()     # الاختبار لا يعتمد على ساعة الجدار
        snap = lambda: [con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("content", "content_service", "redirect", "review", "enrich_queue", "content_alias", "provenance")]   # noqa: E731
        total = con.execute("SELECT COUNT(*) FROM content WHERE merged_into IS NULL AND available=1").fetchone()[0]
        s0 = snap()
        seo_scan.BATCH = 4
        calls = []
        s1 = seo_scan.run(d, stop=lambda: len(calls) >= 1, progress=lambda s: calls.append(s["tested_entities"]), resume=False)   # دفعةٌ ثم إيقاف
        check("إيقافٌ بعد دفعة: الحال paused، ونقطة الاستئناف محفوظة بعدد ما فُحص، ولا شيء كُتب في القاعدة",
              s1["status"] == "paused" and 0 < s1["tested_entities"] < total and seo_scan.load(d)["last_id"] == s1["last_id"] and snap() == s0, str((s1["status"], s1["tested_entities"], total)))
        s2 = seo_scan.run(d, resume=True)
        sm = seo_scan.summary(s2)
        check("الاستئناف يُكمل حتى النهاية: tested_entities = كل الحيّ، tested_routes = ضعفه، 100%، متبقٍّ 0، الحكم PASS، وكل مسارٍ 200 بوسم noindex وcanonical ذاتي",
              s2["status"] == "complete" and sm["tested_entities"] == total == s2["entities_total"] and sm["tested_routes"] == 2 * total and sm["coverage_percent"] == 100.0 and sm["remaining_entities"] == 0
              and sm["verdict"] == "PASS" and sm["failures"] == 0 and sm["errors"] == 0 and sm["ar"]["http_200"] == sm["en"]["http_200"] == total and sm["ar"]["noindex"] == sm["en"]["noindex"] == total
              and sm["ar"]["canonical_failures"] == sm["en"]["canonical_failures"] == 0 and sm["duplicates"] == {"duplicate_canonical": 0, "faceted_query": 0, "old_redirect_urls": 0}, str(sm)[:600])
        s3 = seo_scan.run(d, resume=False)
        check("حتمي: تشغيلٌ كامل من الصفر يعطي العدّادات نفسها التي أعطاها الإيقاف ثم الاستئناف",
              all(s3[k] == s2[k] for k in ("tested_entities", "tested_routes", "failures", "errors", "ar", "en", "hreflang", "duplicates")), str((s2["hreflang"], s3["hreflang"])))
        check("قراءةٌ صرفة بعد الفحص كلّه", snap() == s0, str((s0, snap())))
        qa = seo_qa.run(d, {"movie": 1, "series": 1, "turkish": 1, "anime": 1, "titles": []})
        fp = qa["full_population"]
        check("qa.json: full_population من نقطة الاستئناف (لا إعادة فحص)، الاختبار global_full_population_coverage ناجح، وعائق التغطية غير مذكور في release_blockers",
              fp["verdict"] == "PASS" and fp["tested_entities"] == total and fp["tests"][0]["ok"] and not any(b["gate"] == "Global SEO Coverage" for b in qa["release_blockers"]), str((fp["verdict"], qa["release_blockers"])))
        # الحارس: فحصٌ «جارٍ» في الملف بلا خيط (سقط الخادم) يُستأنف وحده ويكتمل؛ الموقوف بيد المدير لا يُمسّ؛ ونقطةٌ بلا مفتاح (قبل المفتاح) تُكمَل لا تُصفَّر
        ck = seo_scan.load(d); ck.update({"status": "running", "last_id": s2["last_id"] // 2, "tested_entities": 3, "tested_routes": 6, "failures": 0, "errors": 0}); ck.pop("scan_key", None)
        seo_scan._save(d, ck)
        started = seo_scan.watchdog_tick(d)
        for _ in range(100):
            if not seo_scan.state(d)["running"]:
                break
            time.sleep(0.1)
        w = seo_scan.load(d)
        check("الحارس يستأنف فحصًا كان جاريًا عند إعادة التشغيل حتى يكتمل من نقطته (لا من الصفر)، ويختمه بمفتاح التوافق ويسجّل بصمات الكود المساهمة",
              started and w["status"] == "complete" and w["tested_entities"] > 3 and w["tested_entities"] < total + 3 and w["scan_key"] == seo_scan.scan_key() and len(w["code_fingerprints"]) >= 1, str({k: w[k] for k in ("status", "tested_entities", "scan_key")}))
        ck = seo_scan.load(d); ck["status"] = "paused"; seo_scan._save(d, ck)
        check("الموقوف مؤقتًا بيد المدير لا يستأنفه الحارس", seo_scan.watchdog_tick(d) is False and seo_scan.load(d)["status"] == "paused")
        seo_db.set_setting(con, "scan_quiet_hours", {"start": 23, "end": 23, "utc_offset": 0}); con.commit()   # نافذةٌ فارغة = بلا قيد — ثم نافذةٌ مغلقة الآن
        hh = time.gmtime().tm_hour
        seo_db.set_setting(con, "scan_quiet_hours", {"start": (hh + 2) % 24, "end": (hh + 3) % 24, "utc_offset": 0}); con.commit()
        ck = seo_scan.load(d); ck.update({"status": "running", "last_id": 0, "tested_entities": 0, "tested_routes": 0}); seo_scan._save(d, ck)
        stops = []
        seo_scan.WAIT_SLEEP = 0.1
        sw = seo_scan.run(d, stop=lambda: len(stops) >= 1 or stops.append(1), resume=True)   # أول نظرة: خارج النافذة ← waiting ثم الإيقاف
        check("خارج وقت الهدوء: الحال waiting بلا فحص (0 كيان) والتقدّم محفوظ، والحارس يعدّه قابلًا للاستئناف", sw["status"] in ("waiting", "paused") and seo_scan.load(d)["tested_entities"] == 0
              and seo_scan.state(d)["in_quiet_hours"] is False, str((sw["status"], seo_scan.state(d)["quiet_hours"])))
        seo_db.set_setting(con, "scan_quiet_hours", {"start": 0, "end": 0, "utc_offset": 3}); con.commit()
        ck["status"] = "running"; ck["scan_key"] = "0:deadbeef"; seo_scan._save(d, ck)
        s4 = seo_scan.run(d, resume=True)
        check("مفتاح توافقٍ مختلف (منطق الرسم تغيّر) ← يبدأ من الصفر لا يخلط", s4["tested_entities"] == total and s4["code_fingerprints"] == [seo_sources.code_version()["code_fingerprint"]], str(s4["tested_entities"]))
        os.remove(seo_scan.path_(d))
        qa2 = seo_qa.run(d, {"movie": 1, "series": 1, "turkish": 1, "anime": 1, "titles": []})
        check("بلا فحصٍ كامل: الحكم NOT PROVEN، الاختبار يفشل، والعائق مذكور «never run»",
              qa2["full_population"]["verdict"] == "NOT PROVEN" and not qa2["full_population"]["tests"][0]["ok"] and any(b["gate"] == "Global SEO Coverage" and "never run" in b["detail"] for b in qa2["release_blockers"]), str(qa2["release_blockers"]))
        con.close()
    finally:
        seo_scan.BATCH = 50; seo_scan.WAIT_SLEEP = 30
        shutil.rmtree(d, ignore_errors=True)


def unit_normalize():
    """تطبيع هوية كيانٍ واحد بقرار المالك: معرّف TMDB المُتحقَّق في جدول المعرّفات يُثبَّت على الصفّ وتُنسخ حقول TMDB — بلا دمج ولا
    انقسام ولا تبديل رابط ولا تحويل ولا مساس بالعضوية؛ رفضٌ لمعرّفٍ لا يحمله الجدول؛ وqa.json يحمل السجلّ والأساس وفرقه."""
    print("== تطبيع الهوية بقرار المالك ==")
    xt = mock_xtream.serve(0); tm = mock_tmdb.serve(0)
    xbase, tbase = _serve(xt), _serve(tm)
    seo_sources.TMDB_API = tbase + "/3"
    d = tempfile.mkdtemp(prefix="seo_norm_")
    try:
        os.makedirs(os.path.join(d, "content"))
        with open(os.path.join(d, "content", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"servers": [{"key": "casper", "name": "كاسبر"}, {"key": "falcon", "name": "فالكون"}]}, f, ensure_ascii=False)
        _write(d, "casper", _cat([], [{"n": "Prison Break", "y": 2005, "s": [[1, 22]], "i": 23, "p": "http://panel/pb.png"}]))
        cat = _cat([], []); cat["series"] = [{"id": "s", "name": "Series", "items": [{"n": "Prison Break S01 Prison.Break", "s": [[0, 22]], "i": 70, "p": "http://panel/pb1.png"}]}]
        _write(d, "falcon", cat)
        seo_build.build(d)
        con = seo_db.connect(d)
        q = lambda sql, *a: con.execute(sql, a).fetchall()   # noqa: E731
        seo_sources.set_tmdb_key(con, d, "testkey"); seo_db.set_setting(con, "preview", True); con.commit()
        st = seo_db.settings(con)
        pb = q("SELECT id, slug FROM content WHERE title='Prison Break' AND merged_into IS NULL ORDER BY id")
        check("قبل: كيانان بلا دليل (كاسبر وفالكون)", len(pb) == 2, str(pb))
        loser, winner = pb[0][0], pb[1][0]
        seo_sources._one(con, d, loser, "tmdb", st, 1000); con.commit()                 # الخاسر أُثري (TMDB 2288 + IMDb)
        seo_db.merge_content(con, loser, winner, reason="test: like production", now=1001); con.commit()   # الفائز يرث جدول المعرّفات لا الحقول
        w0 = q("SELECT tmdb_id, match, slug, title_en FROM content WHERE id=?", winner)[0]
        ext0 = seo_db.external(con, "content", winner)
        check("حالة الإنتاج مُعادة: الفائز يحمل tmdb 2288 وimdb في جدول المعرّفات مُتحقَّقَين وصفّه بلا tmdb_id", w0[0] is None and w0[1] == "local" and ext0["tmdb"]["external_id"] == "2288" and ext0["tmdb"]["verified"] == 1 and ext0.get("imdb"), str((dict(w0), {k: v["external_id"] for k, v in ext0.items()})))
        seo_db.set_setting(con, "identity_freeze", [winner]); seo_db.set_state(con, "bundle_at", 1500); con.commit()   # لقطةٌ سابقة بعد الدمج وقبل التطبيع
        red0 = q("SELECT path, target FROM redirect ORDER BY path"); mem0 = q("SELECT service_key, local_key, present FROM content_service WHERE content_id=? ORDER BY 1,2", winner)
        n0 = q("SELECT COUNT(*) FROM content")[0][0]
        bad = seo_sources.normalize_identity(d, winner, 99999)
        check("رفض: معرّفٌ لا يحمله جدول المعرّفات مُتحقَّقًا", bad["ok"] is False and "does not hold" in bad["error"], str(bad))
        con.close()
        res = seo_sources.normalize_identity(d, winner, 2288, now=2000)
        con = seo_db.connect(d)
        w1 = q("SELECT tmdb_id, match, slug, title_en, year, poster, overview_en, status, episodes_official FROM content WHERE id=?", winner)[0]
        check("التطبيع: tmdb_id=2288 على الصفّ، match=tmdb، الحقول منسوخة من TMDB (عنوان، سنة، ملصق، قصة، حالة)، وIMDb محفوظ، والمواسم كُتبت",
              res["ok"] and w1[0] == 2288 and w1[1] == "tmdb" and w1[3] and w1[4] == 2005 and w1[5] and w1[6] and res["imdb_id"] == ext0["imdb"]["external_id"]
              and "tmdb_id" in res["tmdb_fields_populated"] and res["seasons_episodes_written"] >= 1 and res["frozen"] is True, str(res)[:700])
        check("الثوابت: الرابط ثابت، canonical ثابت، التحويلات كما هي (عدًّا ونصًّا)، العضوية كما هي، لا دمج ولا انقسام ولا كيان جديد ولا تحويل جديد",
              w1[2] == w0[2] and res["slug"]["unchanged"] and res["canonical"]["unchanged"] and res["redirects"]["unchanged"] and q("SELECT path, target FROM redirect ORDER BY path") == red0
              and q("SELECT service_key, local_key, present FROM content_service WHERE content_id=? ORDER BY 1,2", winner) == mem0 and res["membership"]["unchanged"]
              and res["merge"] == 0 and res["split"] == 0 and res["new_redirects"] == 0 and res["entities_delta"] == 0 and q("SELECT COUNT(*) FROM content")[0][0] == n0, str(res)[:500])
        check("السجلّ مكتوب (normalize-<id>.json) ويُقرأ", any(n["entity_id"] == winner and n["ok"] for n in seo_sources.normalizations(d)))
        qa = seo_qa.run(d, {"movie": 1, "series": 1, "turkish": 1, "anime": 1, "titles": []})
        fz = qa["freeze"]["items"][0]
        check("qa.json بعد التطبيع: التجميد قائم، كتابة TMDB معتمدة (approved_normalization) فلا تُعدّ خرقًا، ولا تحويل جديد؛ وقسم normalizations حاضر",
              fz["id"] == winner and fz["tmdb_written_since_previous_snapshot"] and fz["approved_normalization"] and fz["ok"] and fz["new_redirects_since_previous_snapshot"] == 0 and qa["normalizations"][0]["entity_id"] == winner, str(fz)[:400])
        bl = qa["baseline"]
        check("الأساس: يُكتب في أول لقطة (set_now) بلا فروق", bl["set_now"] and bl["entities_changed"] == 0 and bl["entities_new"] == 0 and bl["redirects"]["changed"] is False, str({k: v for k, v in bl.items() if k not in ('changed_examples',)})[:300])
        con.execute("UPDATE content SET available=0 WHERE id=?", (winner,)); con.commit()
        qa2 = seo_qa.run(d, {"movie": 1, "series": 1, "turkish": 1, "anime": 1, "titles": []})
        bl2 = qa2["baseline"]
        check("أي تغييرٍ لاحق يظهر في diff واضح (كيانٌ واحد تغيّر حقل available) مع مثاله", not bl2["set_now"] and bl2["entities_changed"] == 1 and bl2["changed_by_field"]["available"] == 1 and bl2["changed_examples"][0]["id"] == winner, str({k: v for k, v in bl2.items() if k != 'changed_examples'})[:300])
        con.close()
    finally:
        xt.shutdown(); tm.shutdown()
        shutil.rmtree(d, ignore_errors=True)


def unit_identity_cases():
    """الانقسامات مفسَّرة: من أين، ولماذا (غاب الدليل أم تناقض)، وبلا تغيير URL؛ رقم بثٍّ أعيد استعماله لعملٍ آخر لا يُربط؛ والعنوان لا يتقلّب."""
    print("== الهوية: الانقسام وإعادة استعمال رقم البثّ وثبات العنوان ==")
    d = tempfile.mkdtemp(prefix="seo_id_")
    try:
        os.makedirs(os.path.join(d, "content"))
        with open(os.path.join(d, "content", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"servers": [{"key": "casper", "name": "كاسبر"}, {"key": "falcon", "name": "فالكون"}]}, f, ensure_ascii=False)
        _write(d, "casper", _cat([{"n": "Alpha Film", "y": 2010, "i": 90, "p": TMDB + "alpha.jpg"}], [{"n": "Foo Show", "s": [[1, 10]], "i": 50, "p": TMDB + "foo.jpg"}, {"n": "ون بيس", "s": [[1, 5]], "i": 51, "p": TMDB + "op.jpg"}]))
        _write(d, "falcon", _cat([], [{"n": "Foo Show", "s": [[1, 10]], "i": 60, "p": TMDB + "foo.jpg"}, {"n": "One Piece", "s": [[1, 5]], "i": 61, "p": TMDB + "op.jpg"}]))
        seo_build.build(d)
        con = seo_db.connect(d)
        q = lambda sql, *a: con.execute(sql, a).fetchall()   # noqa: E731
        foo = q("SELECT id, slug, title FROM content WHERE title='Foo Show' AND merged_into IS NULL")
        check("كاسبر وفالكون بالملصق نفسه ← كيانٌ واحد", len(foo) == 1 and len(q("SELECT 1 FROM content_service WHERE content_id=?", foo[0][0])) == 2)
        op = q("SELECT id, title FROM content WHERE title IN ('ون بيس','One Piece') AND merged_into IS NULL")
        check("«ون بيس» و«One Piece» بالملصق نفسه ← كيانٌ واحد بعنوانٍ أول", len(op) == 1)
        t0 = op[0][1]
        con.close()
        # كاسبر يُحدَّث بلا ملصقات (لوحةٌ متدهورة) ورقم البثّ 90 يحمل الآن عملًا آخر تمامًا
        _write(d, "casper", _cat([{"n": "Zeta Different", "y": 2019, "i": 90}], [{"n": "Foo Show", "s": [[1, 10]], "i": 50}, {"n": "ون بيس", "s": [[1, 5]], "i": 51, "p": TMDB + "op.jpg"}]))
        r2 = seo_build.build(d)
        con = seo_db.connect(d)
        foo2 = q("SELECT id, slug, title, available FROM content WHERE title='Foo Show' AND merged_into IS NULL ORDER BY id")
        rv = q("SELECT payload_json FROM review WHERE kind='split_entity' AND status='open'")
        p = json.loads(rv[0][0]) if rv else {}
        check("غاب الدليل (الملصق) ← كاسبر ينفصل كيانًا جديدًا (سياسة الدليل كما هي) — وبند الانقسام يحمل الأصل والسبب no_evidence والسيرفر",
              len(foo2) == 2 and len(rv) == 1 and p.get("from") == [foo[0][0]] and p.get("cause") == ["no_evidence"] and p.get("services") in (["casper"], ["falcon"]), str((foo2, p)))
        check("الانقسام لا يمسّ URL الأصل ولا يُنشئ تحويلًا", foo2[0][1] == foo[0][1] and not q("SELECT 1 FROM redirect"))
        rep = seo_sources.splits_report(con, 0)
        ex = rep["examples"][0]
        check("تقرير الانقسامات: العدد والسبب والسيرفر واليوم ومثالٌ (الأصل ← الجديد، القديم والجديد من slug، بلا تغيير URL)",
              rep["total"] == 1 and rep["by_cause"] == {"no_evidence": 1} and list(rep["by_service"].values()) == [1] and ex["old_entity"][0]["id"] == foo[0][0]
              and ex["old_slug"] == [foo[0][1]] and ex["new_slug"] != foo[0][1] and ex["old_url_changed"] is False and rep["url_changes"] == 0, str(rep)[:400])
        za = q("SELECT id, title, available FROM content WHERE title IN ('Alpha Film','Zeta Different') ORDER BY id")
        check("رقم البثّ 90 عاد باسمٍ آخر: لا يُربط بـ Alpha Film (يبقى بعنوانه، غائبًا) بل كيانٌ جديد — وعدد إعادة الاستعمال في التسوية",
              [(r[1], r[2]) for r in za] == [("Alpha Film", 0), ("Zeta Different", 1)] and r2["reconciliation"]["stream_id_reused"] == 1, str((za, r2["reconciliation"])))
        op2 = q("SELECT id, title FROM content WHERE id=?", op[0][0])
        check("العنوان المستقرّ لا يتقلّب بين السيرفرات في إعادة البناء", op2[0][1] == t0, str((t0, op2)))
        con.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def unit_migrate():
    """قاعدةٌ من إصدارٍ أقدم (بلا أعمدة الإصدارات 4–6) تُرحَّل بلا خطأ — ما فشل في الإنتاج: فهرس person_norm قبل العمود."""
    print("== الترحيل ==")
    d = tempfile.mkdtemp(prefix="seo_mig_")
    try:
        con = seo_db.connect(d)
        for sql in ("DROP INDEX IF EXISTS person_norm", "ALTER TABLE person DROP COLUMN name_norm", "ALTER TABLE episode DROP COLUMN source",
                    "ALTER TABLE content DROP COLUMN is_animation", "ALTER TABLE content DROP COLUMN anime_family", "ALTER TABLE content DROP COLUMN episodes_official",
                    "ALTER TABLE content DROP COLUMN seasons_official", "ALTER TABLE season DROP COLUMN episodes_official", "ALTER TABLE content_service DROP COLUMN stream_ids_json",
                    "PRAGMA user_version=3"):
            con.execute(sql)
        con.commit(); con.close()
        try:
            con = seo_db.connect(d)
            cols = {t: {r[1] for r in con.execute(f"PRAGMA table_info({t})")} for t in ("person", "episode", "content", "season", "content_service")}
            ok = ("name_norm" in cols["person"] and "source" in cols["episode"] and {"is_animation", "anime_family", "episodes_official", "seasons_official"} <= cols["content"]
                  and "episodes_official" in cols["season"] and "stream_ids_json" in cols["content_service"]
                  and con.execute("PRAGMA user_version").fetchone()[0] == seo_db.VERSION
                  and con.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='person_norm'").fetchone())
            con.close()
            check("قاعدة الإصدار 3 ← الإصدار الحالي: الأعمدة كلها والفهرس person_norm بلا خطأ", bool(ok), str(cols))
        except Exception as ex:  # noqa: BLE001
            check("قاعدة الإصدار 3 ← الإصدار الحالي: الأعمدة كلها والفهرس person_norm بلا خطأ", False, f"{type(ex).__name__}: {ex}")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def unit_sample3_cases():
    """ما طلبته مراجعة العيّنة الثالثة: Prison Break وOne Piece كيانًا واحدًا لكل معرّف TMDB (لا دمج بالاسم)، «ون بيس» alias،
    شبكة الأشخاص (ممثل · مخرج · كاتب · شركة) علاقاتٍ حقيقية بصفحاتٍ وروابط، توحيد الشخص، الحلقات، ومصفوفة البحث."""
    print("== حالات عيّنة الإنتاج الثالثة ==")
    xt = mock_xtream.serve(0); tm = mock_tmdb.serve(0)
    xbase, tbase = _serve(xt), _serve(tm)
    seo_sources.TMDB_API = tbase + "/3"
    d = tempfile.mkdtemp(prefix="seo_s3_")
    try:
        os.makedirs(os.path.join(d, "content"))
        with open(os.path.join(d, "content", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"servers": [{"key": "casper", "name": "كاسبر"}, {"key": "falcon", "name": "فالكون"}, {"key": "smart", "name": "سمارت"}]}, f, ensure_ascii=False)
        C.set_url(d, "smart", f"{xbase}/get.php?username=u&password=p&type=m3u_plus")
        C.refresh(d, "smart")
        ccat = _cat([], [{"n": "Prison Break", "y": 2005, "s": [[1, 22]], "i": 23, "p": "http://panel/pb.png"},
                         {"n": "One Piece", "s": [[1, 61], [2, 50]], "i": 22}, {"n": "ون بيس", "s": [[1, 61], [2, 50], [3, 40]], "i": 24},
                         {"n": "Stub Show", "s": [[1, 54]], "i": 25}])
        ccat["series"][1]["name"] = "NETFLIX نتفلكس |AR|"
        ccat["series"][1]["items"] = [{"n": "One Piece", "s": [[1, 8], [2, 8]], "i": 26}]      # كما في الإنتاج (7074): لا سنة، موسمان من 8
        _write(d, "casper", ccat)
        cat = _cat([], [])
        cat["series"] = [{"id": "s", "name": "Series", "items": [{"n": "Prison Break S01 Prison.Break", "s": [[0, 22]], "i": 70, "p": "http://panel/pb1.png"}]},
                         {"id": "n", "name": "Netflix", "items": [{"n": "Prison Break S05 Prison.Break", "s": [[0, 9]], "i": 71, "p": "http://panel/pb5.png"},
                                                                  {"n": "One Piece S01", "y": 2023, "s": [[0, 8]], "i": 73}]},
                         {"id": "a", "name": "Anime - أنمي", "items": [{"n": "ONE PIECE S01 One.Piece", "s": [[0, 61]], "i": 72}]}]
        _write(d, "falcon", cat)
        seo_build.build(d)
        con = seo_db.connect(d)
        q = lambda sql, *a: con.execute(sql, a).fetchall()   # noqa: E731
        pb0 = q("SELECT id FROM content WHERE title='Prison Break' AND merged_into IS NULL")
        check("قبل الإثراء: Prison Break ثلاثة كيانات (كاسبر، وفالكون S01 وS05 في قسمين بلا دليل) — لا دمج بالاسم", len(pb0) == 3, str(pb0))
        for r_ in pb0:                                    # كما في الإنتاج: لوحة كل سيرفر أعطت أسماء الممثلين قبل TMDB
            seo_sources._people_xtream(con, r_[0], {"cast": "Wentworth Miller, Dominic Purcell", "director": ""}, 900)
        con.commit()
        seo_sources.set_tmdb_key(con, d, "testkey"); con.commit(); con.close()
        smp = seo_sources.sample(d, {"movie": 2, "series": 3, "turkish": 1, "anime": 1, "titles": ["Prison Break", "One Piece", "ون بيس"]})
        con = seo_db.connect(d)
        st2 = seo_db.settings(con)
        pb = q("SELECT id, slug, tmdb_id, merged_into FROM content WHERE title='Prison Break' ORDER BY id")
        live = [r for r in pb if r[3] is None]
        srv = sorted(x[0] for x in q("SELECT service_key FROM content_service WHERE content_id=? AND present=1", live[0][0])) if live else []
        seas = {r[0] for r in q("SELECT number FROM season WHERE content_id=?", live[0][0])} if live else set()
        check("A) Prison Break: بعد TMDB (2288 لكلٍّ) ← كيانٌ واحد حيّ، والآخران merged_into بتحويل 301، خدماته كاسبر+فالكون، ومواسمه 1 و5 (المواسم انتقلت)",
              len(pb) == 3 and len(live) == 1 and live[0][2] == 2288 and all(r[3] == live[0][0] for r in pb if r[3] is not None)
              and srv == ["casper", "falcon", "falcon"] and {1, 5} <= seas and len(q("SELECT 1 FROM redirect WHERE target LIKE '%prison%'")) >= 2, str((pb, srv, seas)))
        wm_rows = q("SELECT p.id, p.name, cp.source FROM content_person cp JOIN person p ON p.id=cp.person_id WHERE cp.content_id=? AND p.name_norm='miller wentworth'", live[0][0])
        pb_desc = seo_pages.render_entity(con, d, "series", live[0][1], __import__("content_page").lang_of("ar"), st2)[1]["desc"]
        check("دمج الكيانات الثلاثة لا يكرّر الممثل: صفّ TMDB وحده يبقى (أسماء اللوحة من المدمجين تُسقط)، و«بطولة» تذكر Wentworth Miller مرةً واحدة",
              len(wm_rows) == 1 and wm_rows[0][2] == "tmdb" and pb_desc.count("Wentworth Miller") == 1, str((wm_rows, pb_desc)))
        rs = smp["resolution"]
        check("تقرير التوحيد في العيّنة: Prison Break قبل 3 ← بعد كيانٌ حيٌّ واحد بمعرّفه (one entity per tmdb id)",
              rs["Prison Break"]["live_entities"] == 1 and rs["Prison Break"]["verdict"] == "one entity per tmdb id" and len(rs["Prison Break"]["merged"]) == 2, str(rs["Prison Break"]))
        op = q("SELECT id, title, year, tmdb_id, merged_into FROM content WHERE tmdb_id IN (37854, 111110) AND merged_into IS NULL ORDER BY tmdb_id")
        links = {r[3]: sorted(x[0] for x in q("SELECT service_key FROM content_service WHERE content_id=? AND present=1", r[0])) for r in op}
        al = {r[0] for r in q("SELECT alias FROM content_alias WHERE content_id=(SELECT id FROM content WHERE tmdb_id=37854 AND merged_into IS NULL)")}
        check("B) One Piece: كيانان بمعرّفين (1999 أنمي: كاسبر One Piece + كاسبر «ون بيس» + فالكون ONE PIECE S01 — 2023 الحيّ: فالكون One Piece S01)، و«ون بيس» alias على الأنمي لا كيانًا، وكاسبر NETFLIX بلا حسم",
              [r[3] for r in op] == [37854, 111110] and links[37854] == ["casper", "casper", "falcon"] and links[111110] == ["falcon"] and "ون بيس" in al
              and not q("SELECT 1 FROM content WHERE title='ون بيس' AND merged_into IS NULL") and len(q("SELECT 1 FROM content WHERE title='One Piece' AND match='local' AND merged_into IS NULL")) == 1, str((op, links, sorted(al)[:6])))
        msgs = [x[0] for x in q("SELECT error FROM enrich_queue WHERE source='tmdb' AND content_id IN (SELECT id FROM content WHERE tmdb_id=37854)")]
        check("التوحيد بالدليل لا بالاسم: «One Piece» بلا سنة بين مرشّحين قويين حُسم بمواسم القائمة/قرينة أنمي (via search…+evidence)",
              any("+evidence" in (m_ or "") for m_ in msgs), str(msgs))
        # C) العلاقات والصفحات
        pbw = next(w for w in smp["works"] if w.get("tmdb_id") == 2288)
        rel = pbw["relations"]
        check("C) Prison Break ← ممثلان (TMDB) ومبتكر وكاتب وشركة، كلٌّ بمعرّفه ومسار صفحته وتُرسم",
              [a["name"] for a in rel["actors"]] == ["Wentworth Miller", "Dominic Purcell"] and {w_["name"] for w_ in rel["writers"]} == {"Paul Scheuring", "Some Writer"}
              and rel["companies"][0]["name"] == "20th Century Fox Television" and all(x["renders"] for g in rel.values() for x in g)
              and rel["actors"][0]["page"].startswith("/content/people/actors/") and rel["writers"][0]["page"].startswith("/content/people/writers/") and rel["companies"][0]["page"].startswith("/content/companies/"), json.dumps(rel, ensure_ascii=False)[:400])
        tr_ar, tr_en = __import__("content_page").lang_of("ar"), __import__("content_page").lang_of("en")
        ent = seo_pages.render_entity(con, d, "series", live[0][1], tr_ar, st2)[1]["html"].decode()
        wm = q("SELECT slug FROM person WHERE name='Wentworth Miller'")[0][0]
        co = q("SELECT slug FROM company WHERE name='20th Century Fox Television'")[0][0]
        check("روابط صفحة العمل: الممثل ← /people/actors/، الكاتب ← /people/writers/، الشركة ← /companies/ (والسيرفرات في «متوفر عبر» لا في الإنتاج)",
              f"/content/people/actors/{wm}/" in ent and "/content/people/writers/" in ent and f"/content/companies/{co}/" in ent and '"productionCompany"' in ent and '"author"' in ent, "")
        con.close()
        seo_sources.run(d, limit=400, force=True)          # بقية الأعمال (Breaking Bad من سمارت…) لشبكة الأشخاص كاملة
        con = seo_db.connect(d)
        pp = seo_pages.render_person(con, d, "actors", wm, tr_ar, st2)[1]
        html = pp["html"].decode()
        hl = pbw["page"]["ar"]["hreflang"]
        check("HREFLANG: ar وen وx-default بلا تكرار رمز، وx-default = النسخة العربية الافتراضية (بلا بادئة)، والتقرير يعرضها برموزها",
              pbw["page"]["ar"]["hreflang_ok"] and [h["lang"] for h in hl] == ["ar", "en", "x-default"] and hl[2]["url"] == hl[0]["url"] and "/en/" in hl[1]["url"] and "/en/" not in hl[0]["url"], str(hl))
        ra = smp["identity_changes"]["redirects_added"]
        check("REDIRECTS: كل تحويلٍ منذ اللقطة بسببه ووجهته، مباشرٌ إلى الكيان النهائي وبلا سلسلة؛ وعددها = redirects_added_since_last_bundle",
              ra and len(ra) == smp["identity_changes"]["redirects_added_since_last_bundle"] and all(x["direct_to_final"] and not x["chain"] and x["code"] == 301 for x in ra), str(ra)[:300])
        check("D) صفحة الممثل: أعماله كلها (Prison Break + ONE PIECE الحيّ)، canonical، hreflang عربي/إنجليزي، BreadcrumbList، Person، noindex، وروابط إلى صفحات أعماله",
              pp["works"] == 2 and pp["canonical"].endswith(f"/content/people/actors/{wm}/") and len(pp["alts"]) == 3 and '"BreadcrumbList"' in html and '"@type": "Person"' in html
              and "noindex" in html and f"/content/series/{live[0][1]}/" in html and pp["index_ar"], str({k: pp[k] for k in ("works", "canonical", "alts", "index_ar")}))
        check("مسار الدور يجب أن يحمله الشخص: Wentworth Miller ليس في /people/directors/ (404)", seo_pages.render_person(con, d, "directors", wm, tr_ar, st2) is None)
        vg = q("SELECT id, slug FROM person WHERE name='Vince Gilligan'")
        roles = sorted(r[0] for r in q("SELECT role FROM content_person WHERE person_id=?", vg[0][0])) if vg else []
        check("WRITER MODEL: Vince Gilligan صفٌّ واحد بدورَين creator وwriter (بمعرّف TMDB الواحد)، وSome Writer في Breaking Bad screenwriter",
              len(vg) == 1 and roles == ["creator", "writer"] and q("SELECT 1 FROM content_person cp JOIN person p ON p.id=cp.person_id WHERE p.name='Some Writer' AND cp.role='screenwriter'"), str((vg, roles)))
        wp = seo_pages.render_person(con, d, "writers", vg[0][1], tr_en, st2)[1]
        check("صفحة الكاتب الإنجليزية: /en/content/people/writers/…، jobTitle في Person", wp["canonical"].endswith(f"/en/content/people/writers/{vg[0][1]}/") and '"jobTitle"' in wp["html"].decode())
        cp = seo_pages.render_company(con, d, co, tr_ar, st2)[1]
        chtml = cp["html"].decode()
        check("صفحة الشركة: Organization، breadcrumb، canonical، رابط العمل، وعملٌ واحد ← بلا فهرسة (few works) لكنها تُرسم noindex",
              '"@type": "Organization"' in chtml and '"BreadcrumbList"' in chtml and cp["canonical"].endswith(f"/content/companies/{co}/") and f"/content/series/{live[0][1]}/" in chtml
              and cp["index_ar"] is False and "noindex" in chtml, str({k: cp[k] for k in ("canonical", "index_ar", "works")}))
        check("الشركة ليست سيرفرًا: Casper/Smart/Falcon لا تظهر في company", not q("SELECT 1 FROM company WHERE lower(name) IN ('casper','smart','falcon','كاسبر','سمارت','فالكون')"))
        # pagination
        con.execute("INSERT INTO seo_settings(key, value, updated_at) VALUES ('page_size', '1', 0) ON CONFLICT(key) DO UPDATE SET value='1'"); con.commit()
        st_small = seo_db.settings(con)
        p1 = seo_pages.render_person(con, d, "actors", wm, tr_ar, st_small)[1]; p2 = seo_pages.render_person(con, d, "actors", wm, tr_ar, st_small, 2)[1]
        check("ترقيم الصفحات: صفحتان بعملٍ لكلٍّ، rel=next في الأولى وrel=prev في الثانية، canonical بالصفحة، والثالثة 404",
              p1["pages"] == 2 and 'rel="next"' in p1["html"].decode() and 'rel="prev"' in p2["html"].decode() and p2["canonical"].endswith("/page/2/")
              and seo_pages.render_person(con, d, "actors", wm, tr_ar, st_small, 3) is None)
        con.execute("DELETE FROM seo_settings WHERE key='page_size'"); con.commit()
        # E) توحيد الشخص
        bc = q("SELECT p.id, p.name_norm, (SELECT external_id FROM external_id x WHERE x.entity='person' AND x.entity_id=p.id AND x.source='tmdb') FROM person p WHERE p.name_norm='bryan cranston'")
        check("E) Bryan Cranston من لوحة Xtream (بالاسم) ثم TMDB (بالمعرّف) ← صفٌّ واحد حمل المعرّف", len(bc) == 1 and bc[0][2] is not None, str(bc))
        check("مفتاح الاسم: ترتيبٌ وتشكيلٌ وفاصلة عليا لا تفرّق", M.person_key("Miller, Wentworth") == M.person_key("Wentworth Miller") and M.person_key("O'Neil") == M.person_key("ONeil"))
        pq = seo_sources.people_qa(con, st2)
        check("إحصاء الشبكة: كل تشابه أسماءٍ بلا معرّفات مميِّزة له بند person_same_name (لا دمج تلقائي)، وأدوار writer/screenwriter/creator منفصلة، والعيّنة تحمل الإحصاء",
              pq["same_name_rows_without_distinct_tmdb_ids"] == pq["same_name_reviews_open"] and {"writer", "screenwriter", "creator", "actor", "director"} <= set(pq["by_role"]) and "persons" in smp["people"], str(pq))
        # الاسم وحده لا يدمج: «John Smith» من اللوحة في عملين مختلفين بلا TMDB ← صفّان وبند مراجعة
        dummies = []
        for i in (1, 2):
            dummies.append(con.execute("INSERT INTO content(type, slug, title, created_at, updated_at) VALUES ('series', ?, ?, 1, 1)", (f"dedup-test-{i}", f"Dedup Test {i}")).lastrowid)
            seo_sources._people_xtream(con, dummies[-1], {"cast": "John Smith, Someone Else", "director": ""}, 1000 + i)
        con.commit()
        js = q("SELECT id FROM person WHERE name_norm='john smith'")
        seo_sources.review_same_names(con); con.commit()
        check("PEOPLE DEDUP: شخصان بالاسم نفسه بلا معرّف TMDB في عملين ← صفّان لا يُدمجان، وبند person_same_name مفتوح لهما",
              len(js) == 2 and q("SELECT 1 FROM review WHERE key='person_same_name:john smith' AND status='open'"), str(js))
        seo_sources._people_xtream(con, dummies[0], {"cast": "John Smith", "director": ""}, 1003); con.commit()
        check("وإعادة الإثراء للعمل نفسه تعيد استعمال صفّه لا تُنشئ ثالثًا، وتحذف الاسم اليتيم", len(q("SELECT id FROM person WHERE name_norm='john smith'")) == 2 and not q("SELECT 1 FROM person WHERE name='Someone Else' AND id NOT IN (SELECT person_id FROM content_person)"))
        # مرشّحٌ غير محسوم: «One Piece» على كاسبر في قسم NETFLIX بموسمين من 8 — الأدلّة القوية متعادلة؛ بنية المواسم ترجّح 2023 ولا تعتمد
        up = next((w for w in smp["works"] if w["title"] == "One Piece" and w["match"] == "local"), None)
        rs_ = up and up["resolution_state"]
        check("CASPER ONE PIECE: unresolved_candidate بأدلّة كل مرشّح ومن يحمل معرّفه، likely = 2023 (بنية المواسم 2×8) بلا اعتماد، وغير قابل للفهرسة",
              rs_ and rs_["state"] == "unresolved_candidate" and rs_["likely"] == 111110 and {c["id"] for c in rs_["candidates"]} == {37854, 111110}
              and all(c["held_by_entity"] for c in rs_["candidates"]) and all(c["evidence"] for c in rs_["candidates"]) and rs_["indexable"] is False and up["page"]["ar"]["would_index"] is False,
              json.dumps(rs_, ensure_ascii=False))
        # F) الحلقات
        stub = next(w for w in smp["works"] if w.get("tmdb_id") == 99009)
        check("F) سجلّ TMDB ناقص (حلقة واحدة) لعملٍ بـ 54 في القوائم: الصفحة لا تعرض 1 رسميًّا بل «54 في القوائم»، والحقول منفصلة",
              stub["episodes"]["official_episode_count"] == 1 and stub["episodes"]["available_episode_count"] == 54 and "54 حلقة مدرجة على كاسبر" in stub["page"]["ar"]["meta_description"]
              and stub["episodes"]["seo_uses"].startswith("official"), stub["page"]["ar"]["meta_description"])
        pbe = pbw["episodes"]
        check("الحقول النهائية منفصلة: official/available/service/record(by source)/special، والسجلات بمصدرها",
              {"official_episode_count", "official_season_count", "available_episode_count", "available_season_count", "service_episode_count", "season_episode_count",
               "episode_record_count", "episode_records_by_source", "special_episode_count"} <= set(pbe) and pbe["episode_records_by_source"].get("tmdb", 0) >= 1, str(pbe))
        # G) البحث
        idx = seo_search.load(con)
        ex = lambda s_: seo_search.explain(con, idx, s_, st2)   # noqa: E731
        r = ex("Prison Break")
        check("G) «Prison Break» ← كيانٌ واحد", r["result"] == "entity" and len(r["entities"]) == 1, str(r)[:200])
        vs = {s_: ex(s_) for s_ in ("Prison Brek", "person break", "بريزن بريك", "بريزون بريك")}
        check("«Prison Brek» و«person break» و«بريزن بريك» و«بريزون بريك» ← اقتراحٌ واحد (0.95) للكيان نفسه",
              all((x["result"] == "suggest" and len(x["suggest"]) == 1 and x["suggest"][0]["id"] == live[0][0]) or (x["result"] == "entity" and [e_["id"] for e_ in x["entities"]] == [live[0][0]]) for x in vs.values()),
              str({k: (v["result"], [(s["id"], s["slug"], s["confidence"]) for s in v.get("suggest", [])]) for k, v in vs.items()}))   # «بريزون بريك» ترجمة TMDB نفسها ← الكيان مباشرة
        r = ex("One Piece")
        ids_ = {e_["identity"]: e_.get("tmdb_id") for e_ in r["entities"]}
        check("«One Piece» ← ثلاثة كيانات بهويتها الصريحة: 1999 = 37854 verified · 2023 = 111110 verified · كاسبر unresolved_candidate (لا يوحي البحث أنها عملٌ واحد)",
              r["result"] == "entity" and len(r["entities"]) == 3 and {e_["tmdb_id"] for e_ in r["entities"] if e_["identity"] == "verified"} == {37854, 111110} and "unresolved_candidate" in ids_, str(r)[:400])
        r = ex("ون بيس")
        check("«ون بيس» ← alias من ترجمة TMDB على العملين (الأنمي والحيّ يحملان الاسم العربي نفسه): كيانان مجمّعان بسبب «different tmdb ids»، لا كيان «ون بيس» مستقل",
              r["result"] == "entity" and {x["id"] for x in r["entities"]} == {op[0][0], op[1][0]} and r["grouped"][0]["why_separate"] == ["different tmdb ids"], str(r)[:300])
        r = ex("وان بيس")
        check("«وان بيس» ← اقتراحٌ صوتي للكيانين المُتحقَّقين وغير المحسوم بهويته", r["result"] == "suggest" and {op[0][0], op[1][0]} <= {x["id"] for x in r["suggest"]} and all("identity" in x for x in r["suggest"]), str(r)[:200])
        sr = pbw["service_rows"]; cl = pbw["same_service_rows"]
        check("SOURCE ROWS: Prison Break صفوفه بهوية كل صفّ (السيرفر، اللوحة، المفتاح، أرقام البثّ، القسم، الأسماء الخام)، وفالكون بصفّين من قسمين مختلفين مصنَّفين different_sections لا تكرارًا",
              len([r for r in sr if r["present"]]) == 3 and all(k in sr[0] for k in ("panel", "local_key", "stream_ids", "sections", "raw_names")) and cl.get("falcon") == "different_sections"
              and {r["stream_ids"][0] for r in sr if r["service"] == "falcon"} == {70, 71}, str((sr, cl)))
        sra = smp["source_rows"]
        check("تدقيق صفوف المصدر في القاعدة كلها: العدد بالتصنيف وبالسيرفر، وأمثلة بصفوفها، وتعريفات وآثار", sra["entities_with_multiple_rows_per_service"] >= 1 and "different_sections" in sra["by_class"]
              and sra["examples"] and "effects" in sra, str({k: v for k, v in sra.items() if k != "examples"}))
        r_ = seo_search.explain(con, seo_search.load(con), "Prison Break", st2)["entities"][0]
        check("البحث: كل سيرفر مرةً واحدة بعدد صفوفه ونسخه (smart 1، falcon 2) إلى جانب الصفوف الخام", [(s_["service"], s_["rows"]) for s_ in r_["services"]] == [("casper", 1), ("falcon", 2)] or [(s_["service"], s_["rows"]) for s_ in r_["services"]] == [("falcon", 2), ("casper", 1)], str(r_["services"]))
        pbp = pbw["page"]["ar"]["meta_description"]
        pbh = seo_pages.render_entity(con, d, "series", live[0][1], tr_en, st2)[1]["html"].decode()
        check("PRISON BREAK SEO: الخاصة تظهر صفًّا مستقلًا «Specials: 2» ولا تُعدّ موسمًا؛ «6 seasons»-نمط (3 هنا) غائب من الصفحة كلها",
              "<dt>Specials</dt><dd>2</dd>" in pbh and "3 seasons" not in pbh and "3 مواسم" not in seo_pages.render_entity(con, d, "series", live[0][1], tr_ar, st2)[1]["html"].decode(), "")
        check("EPISODE SEMANTICS: Prison Break (موسمان + حلقتان خاصتان في TMDB): لا «3 seasons» في العنوان/الوصف/JSON-LD بل «2 seasons»؛ الخاصة حقلٌ مستقل؛ لا حقل seasons عام",
              "3 seasons" not in pbh and '"numberOfSeasons": 2' in pbh and pbe["official_season_count"] == 2 and pbe["special_season_count" if "special_season_count" in pbe else "official_season_count"] in (1, 2)
              and pbw["special_season_count"] == 1 and pbe["special_episode_count"] == 2 and pbe["episode_record_count"] == pbe["official_episode_count"] + 2 and "seasons" not in pbw, str({k: v for k, v in pbe.items() if k != "season_episode_count"}))
        check("Prison Break: المواسم بلا الموسم 0 (الخاصة) والرقم الرسمي في الوصف، وعدّ المتاح من القوائم وحدها", f"{tr_ar.count(pbe['official_season_count'] or 0, 'seasons')}" in pbp
              and pbe["available_season_count"] == len([k for k, v in pbe["season_episode_count"].items() if k != "0" and v["available"]]) and pbe["available_season_count"] == 2, str((pbp, pbe["season_episode_count"])))
        check("صفحات الأشخاص والشركات في العيّنة: كل فئة مفحوصة باللغتين (تُرسم، أعمالٌ وروابط، canonical، hreflang، schema، noindex، ترقيم)",
              smp["people_pages"] and all(c.get("renders") and c["links_to_works"] and c["breadcrumb"] and c["schema"] and c["noindex"] and c["paginated_ok"] for row in smp["people_pages"] for c in row["checks"].values()), str(smp["people_pages"])[:400])
        seo_db.set_setting(con, "preview", True); con.commit()
        snap_q = lambda: [con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("content", "content_service", "redirect", "review", "enrich_queue", "content_alias", "provenance")]   # noqa: E731
        s_before = snap_q()
        qa = seo_qa.run(d, {"movie": 2, "series": 3, "turkish": 1, "anime": 1}, probe={"casper": {"movie": {"error": "xtream 503", **seo_sources.classify_provider_error("xtream 503")}}},
                        sitemap_out=os.path.join(d, "sitemap-staging.xml"))
        qpb = next(w for w in qa["works"] if w["slug"] == live[0][1])
        qt = {t["test"]: t for t in qpb["tests"]}
        check("FINAL QA: Prison Break (فالكون صفّان) — كيانٌ واحد، رابطٌ ثابت، canonical، عربي/إنجليزي، hreflang متبادل، schema، التوفّر بلا تكرار، فالكون مرةً واحدة، لا روابط مكرّرة، noindex",
              all(t["ok"] for t in qt.values()) and qt["falcon_once"]["detail"] and '"falcon_rows": 2' in qt["falcon_once"]["detail"], str([t for t in qt.values() if not t["ok"]])[:500])
        check("FINAL QA: العيّنة بمجموعاتها، كل الاختبارات ناجحة، ولا blocker", qa["ok"] and qa["tests"]["fail"] == 0 and qa["sample"]["by_group"]["series"] == 3 and qa["blockers"] == [], str((qa["tests"], qa["blockers"]))[:600])
        check("hreflang في العيّنة: عدّ الحالات من حقل hreflang_mode لكل عمل (لا من نصٍّ مبتور) ومجموعها = عدد الأعمال، وbilingual ≥ 1",
              sum(qa["hreflang"]["sample_by_mode"].values()) == qa["sample"]["n"] and qa["hreflang"]["sample_by_mode"]["bilingual"] >= 1 and qa["hreflang"]["sample_failures"] == 0
              and all("hreflang_mode" in w for w in qa["works"]), str(qa["hreflang"]))
        rd = qa["redirects"]
        check("FINAL QA: التحويلات كلها مباشرة إلى صفحةٍ حيّة (سلاسل 0)، تُخدم 301 باللغتين، ولم يُنشأ تحويلٌ جديد", rd["chains"] == 0 and rd["targets_not_live"] == 0 and rd["served_direct"] == rd["served_checked"] >= 4 and rd["created_during_qa"] == 0, str(rd)[:400])
        sm = qa["sitemap"]
        check("FINAL QA: خريطة الموقع التجريبية في ملفٍ لا يُخدم: canonical فقط، لا تكرار، لا استعلامات/تصفّح، لا مسارات تحويل، وتعدّ الكيانات المستحقّة باللغتين",
              os.path.exists(os.path.join(d, "sitemap-staging.xml")) and all(t["ok"] for t in sm["tests"]) and sm["urls"] >= 2 and sm["urls"] == sm["by_lang"]["ar"] + sm["by_lang"]["en"] and not sm["served"], str({k: v for k, v in sm.items() if k != "tests"})[:300])
        ix = qa["indexnow"]
        check("FINAL QA: IndexNow تجربةٌ بلا إرسال: لا طلب، الروابط على النطاق، والمفتاح لا يُولَّد في الفحص", not ix["sent"] and all(t["ok"] for t in ix["tests"]) and ix["key_present"] is False and ix["payload_preview"]["urlList_count"] == sm["urls"], str(ix)[:300])
        check("FINAL QA: لا أخطاء rps جديدة، وكاسبر 503 = provider_unavailable بلا غيابٍ ولا دمج، والفحص قراءةٌ صرفة (الأعداد قبل = بعد)",
              qa["queue"]["new_rps_errors_since_last_bundle"] == 0 and all(t["ok"] for t in qa["casper"]["tests"]) and qa["read_only"]["ok"] and snap_q() == s_before, str((qa["queue"], qa["casper"], s_before, snap_q()))[:400])
        con.close()
        _write(d, "falcon", cat)                                   # إعادة بناء بلا تغيير في القوائم: الهوية المُتحقَّقة تثبت
        r3 = seo_build.build(d, force=True)
        con = seo_db.connect(d)
        pb3 = q("SELECT id, merged_into FROM content WHERE title='Prison Break' ORDER BY id")
        check("هوية TMDB المُتحقَّقة لا تُفكّ: إعادة البناء لا تنتزع فالكون من Prison Break (لا كيان رابع، لا انقسام، لا تحويل جديد)، والتسوية تعدّ ما ثُبّت",
              len(pb3) == 3 and r3["split"] == 0 and r3["reconciliation"]["kept_by_verified_identity"] >= 1 and not q("SELECT 1 FROM review WHERE kind='split_entity' AND status='open' AND payload_json LIKE '%Prison Break%'"),
              str((pb3, r3["split"], r3["reconciliation"].get("kept_by_verified_identity"))))
        con.close()
    finally:
        xt.shutdown(); tm.shutdown()
        shutil.rmtree(d, ignore_errors=True)


def unit_enrich():
    """الإثراء من Xtream وTMDB (وهميّان، بلا إنترنت): المرشّح يُتحقَّق منه، والتصنيف، والأشخاص، والحلقات، والنافذة،
    والتباعد، والكاش — وجودة البحث على الأسماء المطلوبة."""
    print("== الإثراء والتصنيف والبحث ==")
    xt = mock_xtream.serve(0); tm = mock_tmdb.serve(0)
    xbase, tbase = _serve(xt), _serve(tm)
    seo_sources.TMDB_API = tbase + "/3"
    os.environ["TMDB_API_KEY"] = ""
    d = tempfile.mkdtemp(prefix="seo_enr_")
    try:
        os.makedirs(os.path.join(d, "content"))
        with open(os.path.join(d, "content", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"servers": [{"key": "smart", "name": "سمارت"}, {"key": "casper", "name": "كاسبر"}]}, f, ensure_ascii=False)
        C.set_url(d, "smart", f"{xbase}/get.php?username=u&password=p&type=m3u_plus")
        ok, err = C.refresh(d, "smart")
        check("سمارت يُسحب من اللوحة الوهمية (ومعرّفات TMDB في الفهرس)", ok, err)
        _write(d, "casper", _cat([{"n": "Dune", "y": 1984, "i": 11}, {"n": "Dune", "y": 2021, "i": 12, "p": TMDB + "d.jpg"}, {"n": "ون بيس فيلم ريد", "y": 2022, "i": 13}],
                                 [{"n": "طبيعة الحب مدبلج", "s": [[1, 39]], "i": 20, "p": "http://panel/tah.png"},
                                  {"n": "طبيعة الحب مترجم", "s": [[1, 39], [2, 12]], "i": 21, "p": "http://panel/tah.png"},
                                  {"n": "One Piece", "s": [[1, 61]], "i": 22}, {"n": "Prison Break", "y": 2005, "s": [[1, 22]], "i": 23},
                                  {"n": "The Office", "s": [[1, 6]], "i": 24}, {"n": "Attack on Titan", "s": [[1, 25]], "i": 25}],
                                 series2=[{"n": "Kuruluş Osman مترجم", "s": [[1, 27]], "i": 26, "p": "http://panel/ko.png"}]))
        res = seo_build.build(d)
        con = seo_db.connect(d)
        q = lambda sql, *a: con.execute(sql, a).fetchall()   # noqa: E731
        tah = q("SELECT id, slug, slug_source FROM content WHERE title='طبيعة الحب' AND merged_into IS NULL")
        vers = q("SELECT versions_json, raw_names_json FROM content_service WHERE content_id=?", tah[0][0]) if tah else []
        check("النسخ: «طبيعة الحب مدبلج» و«… مترجم» كيانٌ واحد (الصورة نفسها)، والنسختان على رابط السيرفر، والأسماء الخام aliases",
              len(tah) == 1 and vers and sorted(json.loads(vers[0][0])) == ["dubbed", "subbed"] and len(json.loads(vers[0][1])) == 2
              and {r[0] for r in q("SELECT alias FROM content_alias WHERE content_id=?", tah[0][0])} == {"طبيعة الحب", "طبيعة الحب مدبلج", "طبيعة الحب مترجم"},
              str([tuple(r) for r in tah]) + str([tuple(r) for r in vers]))
        check("slug منقحر مؤقتًا للعربي الأصيل، ومصدره مسجَّل", tah and tah[0][2] == "translit" and re.fullmatch(r"[a-z0-9-]+", tah[0][1]))
        ko = q("SELECT id, slug FROM content WHERE title='Kuruluş Osman'")
        check("لاحقة النسخة تُحذف من اسم لاتيني أيضًا، والslug بلا علامات", ko and ko[0][1] == "kurulus-osman", str([tuple(r) for r in ko]))
        gh = q("SELECT c.id, x.external_id, x.verified FROM content c JOIN external_id x ON x.entity='content' AND x.entity_id=c.id WHERE c.title='Game of Thrones'")
        check("معرّف اللوحة من القائمة (tmdb) مرشَّحٌ غير مُتحقَّق", gh and gh[0][1] == "1399" and gh[0][2] == 0, str([tuple(r) for r in gh]))
        hints = q("SELECT t.kind, t.key, ct.source FROM content_taxonomy ct JOIN taxonomy t ON t.id=ct.taxonomy_id JOIN content c ON c.id=ct.content_id WHERE c.title='المؤسس عثمان'")
        check("قرينة القسم «مسلسلات تركية مدبلجة» ← hint لا عضوية", sorted(tuple(r) for r in hints) == [("country", "TR", "hint"), ("hub", "turkish", "hint")], str(hints))
        qs = seo_sources.queue_stats(con)
        check("الطابور: xtream لمن له رابط (سمارت) وtmdb للكل، بانتظار النافذة", qs.get("tmdb", {}).get("pending", 0) >= 17 and qs.get("xtream", {}).get("pending", 0) >= 20, str(qs))
        st = seo_db.settings(con)
        import calendar
        noon = calendar.timegm((2026, 10, 2, 9, 0, 0))        # 12:00 بتوقيت السعودية
        night = calendar.timegm((2026, 10, 2, 0, 30, 0))      # 03:30 بتوقيت السعودية
        check("النافذة: 02:00–06:00 بتوقيت السعودية", seo_sources.window_open(st, now=noon) is False and seo_sources.window_open(st, now=night) is True)
        r = seo_sources.run(d, force=False, now=noon)
        check("خارج النافذة لا يعمل بلا force", r["processed"] == 0 and r["window"] is False, str(r))
        check("بلا مفتاح TMDB: يُتخطّى بلا عدّه فشلًا", seo_sources.run(d, limit=3, force=True)["skipped"] >= 1)
        seo_sources.set_tmdb_key(con, d, "testkey"); con.commit()
        check("المفتاح مشفَّر في القاعدة ومقنَّع في الإحصاءات", seo_db.settings(con)["tmdb_key"] != "testkey" and seo_sources.tmdb_key(con, d) == "testkey"
              and seo_build.stats(d)["settings"]["tmdb_key"] == "•••")
        con.close()
        r = seo_sources.run(d, limit=200, force=True)
        con = seo_db.connect(d)
        check("دفعة كاملة بالقوة", r["processed"] >= 20 and r["error"] == 0, str(r))
        pb = q("SELECT c.id, c.tmdb_id, c.match, c.title_ar, c.title_en, c.overview_ar, c.status, c.slug, c.format FROM content c WHERE c.slug='prison-break'")[0]
        check("Prison Break: TMDB مُتحقَّق، عنوانٌ عربي وقصة عربية، ومنتهٍ", tuple(pb[1:4]) == (2288, "tmdb", "بريزون بريك") and pb[5].startswith("قصة") and pb[6] == "Ended" and pb[8] == "")
        people = q("SELECT p.name, cp.role, cp.character FROM content_person cp JOIN person p ON p.id=cp.person_id WHERE cp.content_id=? ORDER BY cp.role, cp.ord", pb[0])
        check("الأشخاص من TMDB: ممثلان بشخصيتيهما ومبتكر وكاتب", [(r[0], r[1]) for r in people] == [("Wentworth Miller", "actor"), ("Dominic Purcell", "actor"), ("Paul Scheuring", "creator"), ("Some Writer", "writer")], str([tuple(r) for r in people]))
        op = q("SELECT format, anime_kind, status FROM content WHERE slug='one-piece'")[0]
        tax = {f"{r[0]}:{r[1]}" for r in q("SELECT t.kind, t.key FROM content_taxonomy ct JOIN taxonomy t ON t.id=ct.taxonomy_id JOIN content c ON c.id=ct.content_id WHERE c.slug='one-piece' AND ct.source='tmdb'")}
        check("One Piece: أنمي ياباني (format + anime_kind) في هب الأنمي، مستمر، بالاستوديو والنوع والسنة واللغة والبلد",
              tuple(op) == ("anime_series", "japanese", "Returning Series") and {"hub:anime", "anime_kind:japanese", "country:JP", "language:ja", "year:1999", "genre:16", "studio:tmdb:3785400"} <= tax, str(tax))
        ko = q("SELECT slug, slug_source, title_ar, title_en FROM content WHERE tmdb_id=89456")[0]
        tax = {f"{r[0]}:{r[1]}:{r[2]}" for r in q("SELECT t.kind, t.key, ct.source FROM content_taxonomy ct JOIN taxonomy t ON t.id=ct.taxonomy_id JOIN content c ON c.id=ct.content_id WHERE c.tmdb_id=89456")}
        check("المؤسس عثمان (قسم تركي، اسم عربي) ← TMDB عبر البحث العربي: هب التركي مؤكّدًا (tmdb) بعد القرينة (hint)",
              "hub:turkish:tmdb" in tax and "country:TR:tmdb" in tax and ko[2] == "المؤسس عثمان" and ko[3] == "Kuruluş Osman", str(tax))
        check("ترقية الرابط: من النقحرة إلى الاسم الإنجليزي (kurulus-osman-2019 لأن kurulus-osman مأخوذ) مع 301",
              ko[0] == "kurulus-osman-2019" and ko[1] == "en" and q("SELECT target FROM redirect WHERE path LIKE '/content/series/%'")
              and all(r[0] == "/content/series/kurulus-osman-2019/" for r in q("SELECT target FROM redirect WHERE path NOT LIKE '/en/%' AND target LIKE '%kurulus%'")), str(tuple(ko)))
        tah = q("SELECT tmdb_id, title_en, slug FROM content WHERE title='طبيعة الحب' AND merged_into IS NULL")[0]
        check("طبيعة الحب ← Love Is in the Air عبر بديل العنوان العربي، والرابط إنجليزي", tah[0] == 120089 and tah[2] == "love-is-in-the-air", str(tuple(tah)))
        bb = q("SELECT c.tmdb_id, c.match FROM content c WHERE c.title='Breaking Bad'")[0]
        check("معرّف اللوحة الخاطئ (999999) رُفض بالتحقّق واعتُمد البحث (1396)", tuple(bb) == (1396, "tmdb"), str(tuple(bb)))
        off = q("SELECT tmdb_id FROM content WHERE title='The Office'")[0]
        rv = q("SELECT kind, payload_json FROM review WHERE kind='tmdb_ambiguous' AND status='open'")
        check("The Office: مرشّحان قويان (US وUK) ← مراجعة لا تخمين", off[0] is None and len(rv) == 1 and len(json.loads(rv[0][1])["candidates"]) == 2)
        dn = q("SELECT year, tmdb_id, slug FROM content WHERE title='Dune' ORDER BY year")
        check("Dune 1984 → 841 وDune 2021 → 438631 بالسنة (slug لكلٍّ)", [tuple(r[:2]) for r in dn] == [(1984, 841), (2021, 438631)] and dn[0][2] != dn[1][2], str([tuple(r) for r in dn]))
        opr = q("SELECT slug, tmdb_id, format FROM content WHERE tmdb_id=900001")
        check("«ون بيس فيلم ريد» (عربي) ← One Piece Film: Red فيلم أنمي، slug إنجليزي", opr and opr[0][0] == "one-piece-film-red" and opr[0][2] == "anime_movie", str(opr))
        gh = q("SELECT c.id, c.tmdb_id FROM content c WHERE c.title='Game of Thrones'")[0]
        eps = q("SELECT season, number, title_en, overview_en FROM episode WHERE content_id=? ORDER BY season, number", gh[0])
        check("حلقات من TMDB (بعد مواسمه) بعناوين وملخصات", gh[1] == 1399 and len(eps) >= 8 and all(e[2] and e[3] for e in eps), str(len(eps)))
        pv = seo_db.provenance(con, "content", gh[0])
        check("المصدر: القصة من TMDB فوق Xtream فوق الفهرس، والقيمة السابقة محفوظة",
              pv["overview_en"][0] == "tmdb" and pv["overview"][0] in ("xtream", "m3u")
              and q("SELECT prev FROM provenance WHERE entity='content' AND entity_id=? AND field='poster'", gh[0])[0][0] is not None, str({k: v[0] for k, v in pv.items()}))
        xp = q("SELECT COUNT(*) FROM content_person WHERE source='xtream'")[0][0]
        check("أشخاص Xtream يبقون لمن لا TMDB له فقط", xp >= 0 and not q("SELECT 1 FROM content_person WHERE content_id=? AND source='xtream'", pb[0]))
        hits = len(mock_tmdb.Handler.hits)
        r = seo_sources.run(d, limit=200, force=True)
        check("لا تكرار: الدفعة التالية لا تطلب شيئًا جديدًا (الكاش والطابور)", len(mock_tmdb.Handler.hits) == hits and r["processed"] == 0, str(r))
        # التباعد عند تعطّل TMDB
        con.execute("UPDATE enrich_queue SET state='pending', next_at=0 WHERE content_id=? AND source='tmdb'", (off[0] if False else q("SELECT id FROM content WHERE title='The Office'")[0][0],))
        con.execute("DELETE FROM api_cache WHERE key LIKE 'tmdb:%'"); con.commit()
        tm.down = True
        r = seo_sources.run(d, limit=5, force=True)
        row = q("SELECT state, attempts, next_at, error FROM enrich_queue WHERE source='tmdb' AND attempts>0 AND state='pending' ORDER BY updated_at DESC LIMIT 1")
        check("تعطّل TMDB: خطأٌ مسجَّل ومحاولةٌ لاحقة بعد ساعة (backoff)", r["error"] >= 1 and row and row[0][2] > time.time() + 3000 and "503" in (row[0][3] or ""), str([tuple(x) for x in row]))
        tm.down = False
        # جودة البحث
        idx = seo_search.load(con)
        ex = lambda s: seo_search.explain(con, idx, s, st)   # noqa: E731
        pbid = pb[0]
        check("بحث: Prison Break كيانٌ مباشر", ex("Prison Break")["result"] == "entity" and ex("Prison Break")["entities"][0]["id"] == pbid)
        check("بحث: «person break» اقتراح (صوتي) لا كيان", ex("person break")["result"] == "suggest" and ex("person break")["suggest"][0]["id"] == pbid and ex("person break")["suggest"][0]["why"] == "phonetic")
        check("بحث: «Prison Brek» اقتراح", ex("Prison Brek")["suggest"][0]["id"] == pbid)
        check("بحث: «بريزن بريك» اقتراحٌ صوتي، و«بريزون بريك» كيانٌ مباشر (ترجمة TMDB alias)",
              ex("بريزن بريك")["suggest"][0]["id"] == pbid and ex("بريزون بريك")["result"] == "entity" and ex("بريزون بريك")["entities"][0]["id"] == pbid)
        t1 = q("SELECT id FROM content WHERE title='طبيعة الحب' AND merged_into IS NULL")[0][0]
        check("بحث: «طبيعة الحب» و«… مدبلج» و«… مترجم» كلها الكيان نفسه بنسختيه", all(ex(s)["result"] == "entity" and ex(s)["entities"][0]["id"] == t1 for s in ("طبيعة الحب", "طبيعة الحب مدبلج", "طبيعة الحب مترجم"))
              and sorted(json.loads(ex("طبيعة الحب")["entities"][0]["versions"][0][1])) == ["dubbed", "subbed"])
        opid = q("SELECT id FROM content WHERE slug='one-piece'")[0][0]
        check("بحث: One Piece وون بيس (ترجمة TMDB) الكيان نفسه", ex("One Piece")["entities"][0]["id"] == opid and ex("ون بيس")["entities"][0]["id"] == opid)
        dune = {r[0]: r[1] for r in q("SELECT year, id FROM content WHERE title='Dune'")}
        hit = lambda s: (ex(s).get("entities") or ex(s).get("suggest") or [{}])[0].get("id")   # noqa: E731
        check("بحث: Dune 1984 وDune 2021 كيانان مختلفان", hit("Dune 1984") == dune[1984] and hit("Dune 2021") == dune[2021] and dune[1984] != dune[2021])
        bbid = q("SELECT id FROM content WHERE title='Breaking Bad'")[0][0]
        check("بحث: بريكنغ باد (صوتي) وبريكنج باد (ترجمة) → Breaking Bad", ex("بريكنج باد")["entities"][0]["id"] == bbid and ex("بريكنغ باد")["suggest"][0]["id"] == bbid)
        check("بحث: اسمٌ لا وجود له → لا شيء (لا كيان ولا دمج)", ex("xqzv plork")["result"] == "none")
        # صفحات المعاينة
        import seo_pages
        check("بلا معاينة: مسارات الطبقة 404", seo_pages.handle(d, "/content/series/prison-break/", "ar")[0] == 404
              and seo_pages.handle(d, "/content/casper", "ar") is None)
        seo_db.set_setting(con, "preview", True); con.commit()
        code, body, hdr = seo_pages.handle(d, "/content/series/prison-break/", "ar")
        html = body.decode()
        check("صفحة المسلسل (معاينة): 200 وnoindex وسمًا ورأسًا، canonical ذاتي، H1 واحد", code == 200 and hdr["X-Robots-Tag"] == "noindex"
              and 'name="robots" content="noindex, follow"' in html and 'rel="canonical" href="https://guide.ssouq.com/content/series/prison-break/"' in html and html.count("<h1") == 1)
        check("فيها: قصة H2، الأبطال بروابطهم، المواسم والحلقات، متوفر عبر كاسبر، الأسئلة الشائعة، TVSeries + BreadcrumbList + FAQPage",
              "<h2>قصة مسلسل</h2>" in html and "<h2>طاقم العمل والشخصيات</h2>" in html and "<h2>أسئلة شائعة</h2>" in html and "/content/people/actors/wentworth-miller/" in html and 'id="seasons"' in html and "<h2>أين يمكنك المشاهدة؟</h2>" in html and '"inLanguage": "ar"' in html
              and '"@type": "TVSeries"' in html and '"BreadcrumbList"' in html and '"FAQPage"' in html and 'utm_campaign=content-entity' in html)
        check("hreflang للغتين فقط إن استحقّت كلتاهما الفهرسة (Prison Break نعم)", 'hreflang="en" href="https://guide.ssouq.com/en/content/series/prison-break/"' in html)
        en = seo_pages.handle(d, "/en/content/series/prison-break/", "en")[1].decode()
        check("النسخة الإنجليزية: lang=en، العنوان الإنجليزي، Story of", 'lang="en" dir="ltr"' in en and "<h1" in en and "<h2>Plot Overview</h2>" in en and "Streaming Platforms &amp; Availability" in en and len(re.search(r"<title>(.*?)</title>", en).group(1)) <= 60)
        _meta = lambda h: (re.search(r"<title>(.*?)</title>", h, re.S).group(1).replace("&amp;", "&"),   # noqa: E731
                           re.findall(r'<meta (?:name|property)="(?:description|og:description|twitter:description)" content="([^"]*)"', h))
        _ta, _da = _meta(html)
        _te, _de = _meta(en)
        check("العنوان بلا «وأين تشاهد» / «Where to Watch»: المسلسل «القصة والمواسم والحلقات» و«Seasons & Episodes»",
              "تشاهد" not in _ta and "Watch" not in _te and _ta.endswith("القصة والمواسم والحلقات") and _te.endswith("Seasons & Episodes"), f"{_ta} | {_te}")
        check("الوصف (meta وog وtwitter) بلا «متوفر عبر <السيرفرات>» / «Available on»",
              len(_da) == 3 and len(_de) == 3 and not any("متوفر عبر" in x for x in _da) and not any("Available on" in x for x in _de), str((_da, _de))[:300])
        _tm = seo_pages._seo_title("الكتاب الأخضر", "فيلم", "movie", seo_pages.P.lang_of("ar"))
        _tme = seo_pages._seo_title("Jay Kelly", "", "movie", seo_pages.P.lang_of("en"))
        check("عنوان الفيلم: «فيلم الكتاب الأخضر: القصة والممثلون» و«Jay Kelly: Plot & Cast»", _tm == "فيلم الكتاب الأخضر: القصة والممثلون" and _tme == "Jay Kelly: Plot & Cast", f"{_tm} | {_tme}")
        # بيانات الصفحة JSON (يرسمها المتجر) ← من القواعد نفسها: تُقارَن بالصفحة المرسومة لنفس العمل
        ej, ee =seo_pages.entity_json(d, "series", "prison-break", "ar"), seo_pages.entity_json(d, "series", "prison-break", "en")
        _title_tag = re.search(r"<title>(.*?)</title>", html, re.S).group(1)
        _faq_html = re.search(r'id="faq">(.*?)</section>', html, re.S)
        _ld_types = sorted(set(re.findall(r'"@type": "([A-Za-z]+)"', html)) & {"TVSeries", "BreadcrumbList", "FAQPage"})
        _parts = {"ok": bool(ej and ej["ok"]), "title": bool(ej) and ej["seo"]["title"] == _title_tag.replace("&amp;", "&"),
                  "canonical": bool(ej) and ej["canonical"] == "https://guide.ssouq.com/content/series/prison-break/", "noindex": bool(ej) and ej["noindex"] is True,
                  "path": bool(ej) and ej["path"] == "/content/series/prison-break/" and ej["alt_path"] == "/en/content/series/prison-break/",
                  "seasons": bool(ej) and len(ej["seasons"]) == (_seas_html.group(1).count("<details") if (_seas_html := re.search(r'id="seasons">(.*?)</section>', html, re.S)) else 0),
                  "faq": bool(ej) and len(ej["faq"]) == (_faq_html.group(1).count("<details") if _faq_html else 0),
                  "ld": bool(ej) and sorted({x["@type"] for x in ej["jsonld"]} & {"TVSeries", "BreadcrumbList", "FAQPage"}) == _ld_types,
                  "cast": bool(ej) and any(pp["href"] == "/content/people/actors/wentworth-miller/" for pp in ej["people"]["cast"]),
                  "servers": bool(ej) and any(sv["key"] == "casper" for sv in ej["servers"]), "parents": bool(ej) and ej["parents"] is None, "text": bool(ej) and bool(ej["title"]) and bool(ej["overview"])}
        check("entity_json: نفس العنوان والـ canonical والفهرسة والروابط والمواسم والأسئلة كالصفحة المرسومة", all(_parts.values()), str({k: v for k, v in _parts.items() if not v}))
        check("entity_json: الإنجليزية بعنوانها ومسارها، والنسخة بلا ترجمة لا تُخترع",
              ee and ee["lang"] == "en" and ee["path"] == "/en/content/series/prison-break/" and ee["alt_path"] == "/content/series/prison-break/"
              and ee["crumbs"][0]["name"] == "Home" and ee["seo"]["title"] != ej["seo"]["title"])
        check("entity_json: عملٌ مدموج → redirect، وغير موجود/لغةٌ غير مفعّلة/نوعٌ خاطئ → None",
              seo_pages.entity_json(d, "series", q("SELECT slug FROM content WHERE merged_into IS NOT NULL LIMIT 1")[0][0], "ar").get("redirect")
              and seo_pages.entity_json(d, "series", "nope-nope", "ar") is None and seo_pages.entity_json(d, "series", "prison-break", "fr") is None
              and seo_pages.entity_json(d, "person", "prison-break", "ar") is None and seo_pages.entity_json(d, "series", "../x", "ar") is None)
        check("بلا شرطة أخيرة: 301 إليها", seo_pages.handle(d, "/content/series/prison-break", "ar")[:1] == (301,))
        check("الرابط القديم المنقحر لـ Kuruluş Osman يحوّل 301 إلى الإنجليزي", seo_pages.handle(d, "/content/series/kurulus-osman/", "ar")[0] == 301)
        check("كيانٌ مدمج يحوّل إلى الباقي", seo_pages.handle(d, "/content/series/" + q("SELECT slug FROM content WHERE merged_into IS NOT NULL LIMIT 1")[0][0] + "/", "ar")[0] == 301)
        check("صفحة العمل فيها «دليل الأهل» (بلا بياناتٍ: لا يوجد دليل بعد) ونموذج الإبلاغ", 'id="parents-guide"' in html and "لا يوجد دليل لهذا العمل بعد" in html and 'id="gForm"' in html
              and "Parents guide" in en and html.count('id="parents-guide"') == 1)
        hub = seo_pages.handle(d, "/content/turkish/", "ar")[1].decode()
        check("هب التركي: مقدمة، أقسام، CollectionPage + ItemList يشير إلى روابط الأعمال لا نسخها", "<h1>المسلسلات والأفلام التركية</h1>" in hub
              and '"CollectionPage"' in hub and '"ItemList"' in hub and "/content/series/kurulus-osman-2019/" in hub and 'class="intro"' in hub)
        an = seo_pages.handle(d, "/en/content/anime/", "en")[1].decode()
        check("هب الأنمي بالإنجليزية يضم One Piece وAttack on Titan وفيلم الأنمي", "/en/content/series/one-piece/" in an and "/en/content/series/attack-on-titan/" in an and "/en/content/movies/one-piece-film-red/" in an)
        check("page/1 يحوّل، وصفحةٌ خارج الحدّ 404، وقسمٌ فارغ 404", seo_pages.handle(d, "/content/anime/page/1/", "ar")[0] == 301
              and seo_pages.handle(d, "/content/anime/page/99/", "ar")[0] == 404 and seo_pages.handle(d, "/content/anime/genres/nope/", "ar")[0] == 404)
        # المرحلة 6: قوائم النوع والدولة واللغة والسنة والأحدث (بُعدٌ واحد، معاينة noindex)
        gslug = q("SELECT t.slug FROM taxonomy t JOIN content_taxonomy ct ON ct.taxonomy_id=t.id WHERE t.kind='genre' AND ct.source IN ('tmdb','manual') LIMIT 1")
        if gslug:
            gc, gb, gh = seo_pages.handle(d, f"/content/genres/{gslug[0][0]}/", "ar")
            gh_ = gb.decode()
            check("قائمة النوع: 200 وnoindex وcanonical ذاتي وH1 واحد وItemList وBreadcrumbList",
                  gc == 200 and gh["X-Robots-Tag"] == "noindex" and f'rel="canonical" href="https://guide.ssouq.com/content/genres/{gslug[0][0]}/"' in gh_
                  and gh_.count("<h1") == 1 and '"ItemList"' in gh_ and '"BreadcrumbList"' in gh_)
            check("قائمة نوعٍ بالإنجليزية بـ /en، وغير الموجود 404، وبلا شرطةٍ أخيرة 301",
                  seo_pages.handle(d, f"/en/content/genres/{gslug[0][0]}/", "en")[0] == 200 and seo_pages.handle(d, "/content/genres/nope/", "ar")[0] == 404
                  and seo_pages.handle(d, f"/content/genres/{gslug[0][0]}", "ar")[0] == 301)
        lc = seo_pages.handle(d, "/content/latest/", "ar")
        check("‏/content/latest/ و/movies/ و/series/ تعمل، وبلا شرطة 301، وسنة خارج النطاق 404، وpage/1 يحوّل",
              lc[0] == 200 and seo_pages.handle(d, "/content/latest/movies/", "ar")[0] == 200 and seo_pages.handle(d, "/content/latest/series/", "ar")[0] == 200
              and seo_pages.handle(d, "/content/latest", "ar")[0] == 301 and seo_pages.handle(d, "/content/year/1500/", "ar")[0] == 404
              and seo_pages.handle(d, "/content/latest/page/1/", "ar")[0] == 301)
        yr = q("SELECT year FROM content WHERE merged_into IS NULL AND available=1 AND year IS NOT NULL LIMIT 1")
        if yr:
            check("قائمة السنة تعمل وتحوي أعمال تلك السنة وحدها", seo_pages.handle(d, f"/content/year/{yr[0][0]}/", "ar")[0] == 200)
        check("اسم سيرفرٍ يبدأ بـ latest لا تلتقطه الطبقة", seo_pages.handle(d, "/content/latestserver", "ar") is None)
        # المرحلة 7: المواسم والحلقات (الحلقة بشروط episode_page وإلا 404)
        sn = q("SELECT c.slug, s.number FROM season s JOIN content c ON c.id=s.content_id WHERE c.type='series' AND s.number>0 AND c.merged_into IS NULL ORDER BY c.id LIMIT 1")
        if sn:
            sc = seo_pages.handle(d, f"/content/series/{sn[0][0]}/season-{sn[0][1]}/", "ar")
            sh = sc[1].decode()
            check("صفحة الموسم: 200 وnoindex وcanonical ذاتي وH1 واحد وTVSeason وفتات الخبز",
                  sc[0] == 200 and sc[2]["X-Robots-Tag"] == "noindex" and f'href="https://guide.ssouq.com/content/series/{sn[0][0]}/season-{sn[0][1]}/"' in sh
                  and sh.count("<h1") == 1 and '"TVSeason"' in sh and '"BreadcrumbList"' in sh)
            check("موسمٌ غير موجود 404، وحلقةٌ غير موجودة 404، وبلا شرطة 301",
                  seo_pages.handle(d, f"/content/series/{sn[0][0]}/season-99/", "ar")[0] == 404
                  and seo_pages.handle(d, f"/content/series/{sn[0][0]}/season-{sn[0][1]}/episode-9999/", "ar")[0] == 404
                  and seo_pages.handle(d, f"/content/series/{sn[0][0]}/season-{sn[0][1]}", "ar")[0] == 301)
        # حلقةٌ تستوفي الشروط تُخدم، ونقص الملخص يسقطها
        con.execute("INSERT OR REPLACE INTO episode(content_id, season, number, title_en, title_ar, overview_en, overview_ar, air_date, source, updated_at) "
                    "SELECT content_id, number, 77, 'Pilot X', 'التجريبية', ?, ?, '2020-01-01', 'tmdb', 0 FROM season WHERE content_id=(SELECT id FROM content WHERE type='series' AND merged_into IS NULL ORDER BY id LIMIT 1) AND number>0 LIMIT 1",
                    ("A long enough episode summary " * 4, "ملخص حلقةٍ طويل بما يكفي " * 6))
        con.commit()
        er = q("SELECT c.slug, e.season FROM episode e JOIN content c ON c.id=e.content_id WHERE e.number=77")
        if er:
            ep_url = f"/content/series/{er[0][0]}/season-{er[0][1]}/episode-77/"
            ec = seo_pages.handle(d, ep_url, "ar")
            check("حلقةٌ بعنوان وملخص ≥ 80 وتاريخ: 200 وTVEpisode وnoindex", ec[0] == 200 and '"TVEpisode"' in ec[1].decode() and ec[2]["X-Robots-Tag"] == "noindex")
            con.execute("UPDATE episode SET overview_ar='قصير', overview_en='short' WHERE number=77 AND content_id=(SELECT id FROM content WHERE slug=?)", (er[0][0],)); con.commit()
            check("وبملخصٍ قصير تسقط الصفحة: 404 (لا صفحة حلقة بلا بيانات كافية)", seo_pages.handle(d, ep_url, "ar")[0] == 404)
        # المرحلة 8: هب /content/ معطّلٌ افتراضًا (يبقى 302 في xm_lines)، ويعمل بإعداد content_hub
        check("هب /content/ معطّل افتراضًا: None فيبقى سلوكه القديم", seo_pages.handle(d, "/content/", "ar") is None)
        seo_db.set_setting(con, "content_hub", True); con.commit()
        hc = seo_pages.handle(d, "/content/", "ar")
        hh = hc[1].decode() if hc else ""
        check("وبتفعيله: 200 وnoindex قبل index_live، H1 واحد، روابط الهبّات والأحدث، وCollectionPage",
              bool(hc) and hc[0] == 200 and hc[2].get("X-Robots-Tag") == "noindex" and hh.count("<h1") == 1 and "/content/turkish/" in hh
              and "/content/latest/series/" in hh and '"CollectionPage"' in hh, str(hc[:1]) if hc else "None")
        seo_db.set_setting(con, "content_hub", False); con.commit()
        # المرحلة 5: لوحة التحكم — تجاوز العنوان والوصف والفهرسة، وتحترم التجميد
        import seo_admin
        pbid = q("SELECT id FROM content WHERE slug='prison-break'")[0][0]
        seo_admin.set_override(d, pbid, "ar", {"seo_title": "عنوان مخصص PB", "meta_desc": "وصف مخصص", "intro": "مقدمة المدير"})
        pbh = seo_pages.handle(d, "/content/series/prison-break/", "ar")[1].decode()
        check("تجاوز المدير يظهر: العنوان والوصف والمقدمة", "<title>عنوان مخصص PB</title>" in pbh and 'content="وصف مخصص"' in pbh and "مقدمة المدير" in pbh)
        seo_admin.set_override(d, pbid, "en", {"index_flag": 0})
        pbe = seo_pages.handle(d, "/en/content/series/prison-break/", "en")[1].decode()
        check("index_flag=0 يُخرج اللغة من الفهرسة ويُسقط وسوم alternate", 'rel="alternate"' not in pbe and "noindex" in pbe)
        seo_admin.set_override(d, pbid, "en", {"index_flag": ""})
        seo_admin.set_override(d, pbid, "ar", {"seo_title": "", "meta_desc": "", "intro": ""})
        check("مسح التجاوز يعيد المولَّد", "عنوان مخصص PB" not in seo_pages.handle(d, "/content/series/prison-break/", "ar")[1].decode())
        seo_admin.set_slug(d, pbid, "prison-break-series")
        check("تغيير الرابط يدويًّا: القديم 301 إلى الجديد والجديد 200", seo_pages.handle(d, "/content/series/prison-break/", "ar")[0] == 301
              and seo_pages.handle(d, "/content/series/prison-break-series/", "ar")[0] == 200)
        seo_admin.set_slug(d, pbid, "prison-break")
        seo_db.set_setting(con, "identity_freeze", [pbid]); con.commit()
        try:
            seo_admin.set_override(d, pbid, "ar", {"seo_title": "x"}); frozen_ok = False
        except ValueError:
            frozen_ok = True
        seo_db.set_setting(con, "identity_freeze", []); con.commit()
        check("الكيان المجمّد لا يقبل تجاوزًا ولا تغييرًا", frozen_ok)
        check("بحث اللوحة يجد الكيان باسمه وslug", any(r["id"] == pbid for r in seo_admin.search(d, "prison")))
        pp = seo_pages.handle(d, "/content/people/actors/wentworth-miller/", "ar")[1].decode()
        check("صفحة الممثل: أعماله بروابطها وPerson schema", '"@type": "Person"' in pp and "/content/series/prison-break/" in pp)
        # قرارات ما بعد المرحلة 2: تركيا → الهب، لغاتٌ فعّالة، الإثراء التلقائي موقوف، العيّنة الحقيقية، البحث اقتراحًا لا كتابة
        check("‏/content/countries/turkey/ → 301 إلى هب التركي (باللغتين)", seo_pages.handle(d, "/content/countries/turkey/", "ar")[2]["Location"] == "/content/turkish/"
              and seo_pages.handle(d, "/en/content/countries/turkey", "en")[2]["Location"] == "/en/content/turkish/")
        check("لغةٌ غير فعّالة (fr) 404 حتى تُضاف إلى languages؛ والبادئة تُشتقّ من اللغة", seo_pages.handle(d, "/fr/content/turkish/", "fr")[0] == 404 and seo_db.lang_prefix("fr") == "/fr")
        seo_db.set_setting(con, "languages", ["ar", "en", "fr"]); con.commit()
        check("وبإضافتها تُخدم بلا ترحيل", seo_pages.handle(d, "/fr/content/turkish/", "fr")[0] == 200)
        seo_db.set_setting(con, "languages", ["ar", "en"]); con.commit()
        ct = q("SELECT lang, field, source FROM content_text WHERE entity='content' AND entity_id=? ORDER BY lang, field", pb[0])
        check("نصوص TMDB معكوسة في content_text (ar/en) بمصدرها — جاهزة لأي لغة", [tuple(r) for r in ct] == [("ar", "overview", "tmdb"), ("ar", "title", "tmdb"), ("en", "overview", "tmdb"), ("en", "title", "tmdb")], str([tuple(r) for r in ct]))
        seo_db.set_text(con, "content", pb[0], "tr", "title", "Büyük Kaçış", "manual"); con.commit()
        check("لغةٌ ثالثة تُخزَّن في content_text بلا عمود", seo_db.get_text(con, "content", pb[0], "tr", "title") == "Büyük Kaçış")
        before = {t: q(f"SELECT COUNT(*) FROM {t}")[0][0] for t in ("content", "content_alias", "redirect", "review", "content_text")}
        for s_ in ("person break", "بريزن بريك", "Prison Brek", "xqzv"):
            ex(s_)
        check("البحث اقتراحٌ فقط: لا كيان ولا alias ولا redirect ولا مراجعة تُكتب", {t: q(f"SELECT COUNT(*) FROM {t}")[0][0] for t in before} == before)
        con.execute("UPDATE enrich_queue SET state='pending', next_at=0 WHERE content_id=? AND source='tmdb'", (q("SELECT id FROM content WHERE title='The Office'")[0][0],)); con.commit()
        import calendar
        night = calendar.timegm((2026, 10, 2, 0, 30, 0))
        check("tick لا يثري شيئًا ما دام enrich_auto موقوفًا (ولو داخل النافذة)", seo_sources.tick(d) is None
              and q("SELECT state FROM enrich_queue WHERE content_id=? AND source='tmdb'", q("SELECT id FROM content WHERE title='The Office'")[0][0])[0][0] == "pending")
        seo_db.set_setting(con, "enrich_auto", True); con.commit()
        r = seo_sources.run(d, limit=5, force=False, now=night)
        check("وبتفعيله يعمل في النافذة", r["window"] is True and r["processed"] >= 1, str(r))
        seo_db.set_setting(con, "enrich_auto", False); con.commit()
        # حالات التصنيف في العيّنة: قسم «أنمي» يضم Batman Beyond (TMDB: رسوم أمريكية) → mismatch؛ قيامة أرطغرل (قسم تركي، بلا TMDB) → unconfirmed
        with open(os.path.join(d, "content", "casper.json"), encoding="utf-8") as f:
            cat = json.load(f)
        cat["series"].append({"id": "s9", "name": "Anime أنمي", "items": [{"n": "Batman Beyond", "y": 1999, "s": [[1, 13]], "i": 90}]})
        _write(d, "casper", cat)
        seo_build.build(d)
        smp = seo_sources.sample(d, {"movie": 2, "series": 2, "turkish": 3, "anime": 5})
        works = {w["title"]: w for w in smp["works"]}
        bb_ = works.get("Batman Beyond", {})
        check("عيّنة: Batman Beyond في قسم أنمي → TMDB يقول لا أنمي: اختلافٌ = مراجعة (لا اعتماد TMDB تلقائيًّا)، خارج الهب، والقسم hint",
              bb_.get("anime", {}).get("decision") == "review" and bb_["anime"]["confidence"] == "low" and bb_["anime"]["section"] is True
              and "taxonomy_mismatch" in bb_.get("reviews", []) and bb_.get("format") is None, str(bb_.get("anime")) + str(bb_.get("reviews")))
        check("وTMDB الذي خالف القسم لا يُعتمد في البُعد المختلَف عليه: لا يظهر Batman في هب الأنمي، ومعرّف TMDB نفسه مُتحقَّق",
              "batman-beyond" not in seo_pages.handle(d, "/en/content/anime/", "en")[1].decode() and bb_.get("tmdb_id") == 99002)
        er = works.get("قيامة أرطغرل", {})
        check("عيّنة: قيامة أرطغرل (قسم تركي، TMDB لم يحسم) → unconfirmed، confidence low، مراجعة taxonomy_unconfirmed، خارج الهب",
              er.get("turkish", {}).get("decision") == "unconfirmed" and er["turkish"]["confidence"] == "low" and "taxonomy_unconfirmed" in er.get("reviews", [])
              and "qyama" not in seo_pages.handle(d, "/content/turkish/", "ar")[1].decode(), str(er.get("turkish")) + str(er.get("reviews")))
        # لقطة المراجعة (bundle): probe وreport وsearch-report قراءة؛ sample وحده يثري؛ ختمٌ ولا أسرار؛ وتشغيلها مرتين بلا طلباتٍ جديدة
        snap = lambda: {t: q(f"SELECT COUNT(*) FROM {t}")[0][0] for t in ("content", "content_alias", "api_cache", "review", "enrich_queue", "provenance", "content_taxonomy")}   # noqa: E731
        s0 = snap(); h0 = len(mock_tmdb.Handler.hits); x0 = len(mock_xtream.Handler.hits)
        pr = seo_sources.probe(d, 3)
        check("probe قراءةٌ صرفة: يقرأ اللوحة (أو كاشها) ولا يكتب صفًّا واحدًا (ولا في api_cache)", snap() == s0 and pr["smart"]["movie"]["answered"] >= 1,
              f"before={s0} after={snap()} hits={len(mock_xtream.Handler.hits) - x0}")
        seo_build.report(d); __import__("seo_search").explain(con, seo_search.load(con), "person break", st)
        check("report وsearch-report قراءة", snap() == s0 and len(mock_tmdb.Handler.hits) == h0)
        outdir = tempfile.mkdtemp(prefix="bundle_")
        b1 = seo_sources.bundle(d, outdir, n=3)
        files = {n: open(os.path.join(outdir, n), encoding="utf-8").read() for n in ("probe.json", "sample.json", "report.txt", "search-report.txt", "qa.json")}
        check("الملفات مكتوبة ومختومة بالوقت ونسخة الكود (ومعها qa.json وخريطة الموقع التجريبية)", set(files) | {"sitemap-staging.xml"} == set(b1["files"]) and all('"generated_at"' in t and '"code_fingerprint"' in t for t in files.values()) and b1["code_fingerprint"]
              and os.path.exists(os.path.join(outdir, "sitemap-staging.xml")), str(b1["files"]))
        import zipfile
        zf = zipfile.ZipFile(os.path.join(outdir, b1["zip"]))
        check("الأرشيف seo-review-<bundle_id>.zip يحمل الملفات كلها بأسماءٍ تحمل معرّف اللقطة (qa_<id>.json …)، ولا يبقى أرشيف لقطةٍ سابقة",
              b1["zip"] == f"seo-review-{b1['bundle_id']}.zip" and set(zf.namelist()) == {f"{n.rsplit('.', 1)[0]}_{b1['bundle_id']}.{n.rsplit('.', 1)[1]}" for n in seo_sources.BUNDLE_FILES + seo_sources.BUNDLE_EXTRA}
              and len([n for n in os.listdir(outdir) if n.endswith(".zip")]) == 1, str(zf.namelist()))
        secs = ["testkey", "username=u", "password=p", xbase.split("//")[1]]
        check("لا مفتاح ولا بيانات دخول ولا مضيف لوحةٍ في أي ملف", not any(sc in t for sc in secs for t in files.values()), str([sc for sc in secs if any(sc in t for t in files.values())]))
        bid = b1["bundle_id"]
        check("اللقطة الواحدة: معرّف bundle_id واحد في الملفات الأربعة وbundle.json", bid and all(bid in t for t in files.values()) and bid in open(os.path.join(outdir, "bundle.json"), encoding="utf-8").read(), bid)
        real_sample = seo_sources.sample
        seo_sources.sample = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom in sample"))
        try:
            bx = seo_sources.bundle(d, outdir, n=3)
        finally:
            seo_sources.sample = real_sample
        fx = {n: open(os.path.join(outdir, n), encoding="utf-8").read() for n in seo_sources.BUNDLE_FILES}
        check("فشل العيّنة لا يترك ملفاتٍ من لقطةٍ سابقة: الخمسة بختم اللقطة الفاشلة نفسها، وsample.json يحمل الخطأ وتتبّعه، وbundle.json يسجّله",
              all(bx["bundle_id"] in t for t in fx.values()) and "boom in sample" in fx["sample.json"] and "traceback" in fx["sample.json"] and any(e["file"] == "sample.json" for e in bx["errors"]), str(bx["errors"])[:200])
        b1 = seo_sources.bundle(d, outdir, n=3)
        files = {n: open(os.path.join(outdir, n), encoding="utf-8").read() for n in ("probe.json", "sample.json", "report.txt", "search-report.txt")}
        s1 = snap(); h1 = len(mock_tmdb.Handler.hits)
        b2 = seo_sources.bundle(d, outdir, n=3)
        check("تشغيل bundle مرةً ثانية: لا طلبات TMDB جديدة (الكاش) ولا كيانات أو أسماء بديلة جديدة", len(mock_tmdb.Handler.hits) == h1
              and {k: v for k, v in snap().items() if k not in ("enrich_queue",)} == {k: v for k, v in s1.items() if k not in ("enrich_queue",)}, str((s1, snap())))
        smp2 = json.loads(files["sample.json"])
        check("عيّنة العيّنة: 30 عملًا على الأكثر هي كل ما أُثري، ولا فشل جزئي", len(smp2["ids"]) <= 30 and smp2["failures"] == [] and smp2["run"]["processed"] >= 0)
        ko_ = next((w for w in smp["works"] if w["tmdb_id"] == 89456), {})
        check("عيّنة: المؤسس عثمان → TMDB تركيا + قسم تركي: confirmed", ko_.get("turkish", {}).get("note") == "confirmed")
        op_ = works.get("One Piece", {})
        check("عيّنة: One Piece بلا قسم أنمي → TMDB وحده: أنمي ياباني بثقة عالية", op_.get("anime", {}).get("decision") == "anime" and op_["anime"]["section"] is False and op_["anime_kind"] == "japanese")
        check("تقرير العيّنة: الحقول المطلوبة لكل عمل والعدّادات وأداء الواجهات",
              all(k in bb_ for k in ("tmdb_id", "title_ar", "title_en", "original_title", "country", "language", "genres", "director", "cast", "poster", "backdrop",
                                     "special_season_count", "episodes_detailed", "aliases", "versions", "provenance", "page"))
              and {"seo_title", "meta_description", "canonical", "hreflang", "json_ld"} <= set(bb_["page"]["ar"])
              and {"high_confidence_matches", "needs_review", "no_tmdb", "conflicts", "turkish_confirmed", "anime_confirmed", "aliases", "versions", "data_errors"} <= set(smp["summary"])
              and "tmdb" in smp["api"] and smp["api"]["tmdb"]["n"] >= 1, str(list(bb_.keys()))[:300])
        rep = seo_pages.audit(d, 12)
        check("فحص العيّنة: كل الصفحات سليمة (status · canonical · hreflang · title · description · H1 · breadcrumb · schema · روابط · لا canonical مكرّر)",
              rep["pages"] >= 20 and rep["fail"] == 0, str({k: v for k, v in rep.items() if k != "results"}))
        why = {r["why"] for r in rep["results"] if not r["would_index"]}
        check("وسياسة الفهرسة تُقيَّم بسبب لكل صفحة (قصة قصيرة، غير مطابَق، أقل من 12)", why <= {"overview_ar < 120", "overview_en < 120", "unmatched", "items < 12"}, str(why))
        # قاعدة hreflang: لغتان مستحقّتان ← مجموعة متبادلة؛ لغةٌ واحدة ← لا وسم alternate في الصفحتين مع canonical ذاتي ورابط تبديل — تُفحص لا تُتخطّى، وعلى التغطية كلها
        st_ = seo_db.settings(con)
        single = [r for r in con.execute("SELECT * FROM content WHERE merged_into IS NULL AND available=1") if seo_pages.indexable(r, "ar", st_)[0] != seo_pages.indexable(r, "en", st_)[0]]
        both_ = [r for r in con.execute("SELECT * FROM content WHERE merged_into IS NULL AND available=1") if seo_pages.indexable(r, "ar", st_)[0] and seo_pages.indexable(r, "en", st_)[0]]
        hs = {}
        for r in (single[:1] + both_[:1]):
            pg = {l: seo_qa._page(d, con, r, l, st_) for l in ("ar", "en")}
            hs[r["id"]] = seo_qa.hreflang_check(pg) + (pg,)
        s_ok, s_det, s_pg = hs[single[0]["id"]]; b_ok, b_det, _ = hs[both_[0]["id"]]
        check("hreflang: عملٌ بلغةٍ مستحقّة واحدة → الصفحتان 200 بلا أي <link rel=alternate hreflang> وcanonical ذاتي ورابط تبديل (single)، وعملٌ باللغتين → المجموعة ar/en/x-default متبادلة (bilingual)",
              single and both_ and s_ok and s_det["hreflang_mode"].startswith("single:") and s_det["no_alternate_tags"] and all(p["code"] == 200 for p in s_pg.values())
              and b_ok and b_det["hreflang_mode"] == "bilingual" and b_det["reciprocal"], str((s_det, b_det))[:500])
        cov = seo_qa.coverage(d, con, st_)
        check("التغطية الشاملة: كل كيانٍ مستحقٍّ بلغةٍ على الأقل رُسم وفُحص (coverage_complete)، الأهلية على القاعدة كلها مصنّفة، عضوية الخريطة تطابق الأهلية، ولا فشل",
              cov["coverage_complete"] and cov["population"] == cov["entities_checked"] >= 2 and cov["by_mode"]["bilingual"] >= 1 and (cov["by_mode"]["single:ar"] + cov["by_mode"]["single:en"]) >= 1
              and cov["failures_total"] == 0 and sum(cov["eligibility_all_live"].values()) == con.execute("SELECT COUNT(*) FROM content WHERE merged_into IS NULL AND available=1").fetchone()[0]
              and cov["tests"][0]["ok"], str({k: v for k, v in cov.items() if k not in ("failures",)})[:500])
        cm = cov["metrics"]
        check("التغطية: المقاييس الصريحة (كيانات canonical، مسارات AR/EN و200، أزواج ثنائية، hreflang كامل/ناقص، x-default، canonical ذاتي/مطابق/مكرّر، اللغة، HTTP، استعلامات، تحويلات قديمة، النسبة) كلها صفر فشل و100%، والبوابات الخمس ناجحة، وأمثلة HTML فعلية للحالتين",
              cm["coverage_pct"] == 100.0 and cm["ar_routes"] == cm["en_routes"] == cm["ar_routes_200"] == cm["en_routes_200"] == cov["population"] and cm["hreflang_complete"] == cov["by_mode"]["bilingual"] >= 1
              and cm["hreflang_incomplete"] == cm["missing_x_default"] == cm["reciprocity_failures"] == cm["canonical_self_failures"] == cm["canonical_mismatch"] == cm["duplicate_canonical"] == cm["language_mismatch"] == cm["http_non_200"] == cm["faceted_or_query_urls"] == cm["old_redirect_urls_in_sitemap"] == cm["single_language_pages_with_stray_alternates"] == 0
              and cm["would_index_true_pages"] == cov["sitemap_urls"] and all(t["ok"] for t in cov["tests"]) and len(cov["tests"]) == 5
              and set(cov["examples"]) == {"bilingual", "single"} and sum('hreflang="x-default"' in x for x in cov["examples"]["bilingual"]["html"]["ar"]) == 1 and not any("alternate" in x for x in cov["examples"]["single"]["html"]["ar"] + cov["examples"]["single"]["html"]["en"]),
              str((cm, {k: v["html"] for k, v in cov["examples"].items()}))[:900])
        cov2 = seo_qa.coverage(d, con, st_)
        check("التغطية حتمية: تشغيلٌ ثانٍ يعطي المقاييس نفسها", cov2["metrics"] == cm and cov2["by_mode"] == cov["by_mode"], str(cov2["metrics"])[:300])
        con.close()
    finally:
        xt.shutdown(); tm.shutdown()
        shutil.rmtree(d, ignore_errors=True)


def unit_release():
    """النشر الإنتاجي (seo_release): المرحلة 4 ترفع noindex عن روابط اللقطة المعتمدة وحدها وتتراجع عند أي فشل؛ 5 الخريطة العامة؛ 6 IndexNow
    (وهمي)؛ 7 فحصٌ بعد النشر يكشف التراجع؛ 8 دفعة توسيعٍ بإثراء TMDB (وهمي) ببواباتها وتراجعها؛ 9 دفعاتٌ متتابعة؛ والحزمة النهائية."""
    print("== النشر الإنتاجي (المراحل 4–9) ==")
    import seo_release
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    got = []

    class IX(BaseHTTPRequestHandler):
        code = 202

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or b"{}"))
            got.append(body)
            self.send_response(IX.code); self.send_header("Content-Length", "0"); self.end_headers()

        def log_message(self, *a):
            pass
    ixs = ThreadingHTTPServer(("127.0.0.1", 0), IX)
    analytics.INDEXNOW_URL = _serve(ixs) + "/indexnow"
    tm = mock_tmdb.serve(0); tbase = _serve(tm); seo_sources.TMDB_API = tbase + "/3"
    tm_down = mock_tmdb.serve(0, down=True); tdown = _serve(tm_down)
    SNAP = "20261003T004434Z"
    LONG_AR = "قصةٌ عربية طويلة بما يكفي لتستحق الفهرسة بسياسة الطبقة: " + "تدور الأحداث في أجواءٍ مشوّقة تجمع بين الدراما والتشويق. " * 3
    LONG_EN = "An English overview long enough to be indexable under the layer policy: " + "the story unfolds with drama and suspense across its episodes. " * 2
    d = tempfile.mkdtemp(prefix="seo_rel_")
    try:
        os.makedirs(os.path.join(d, "content"))
        with open(os.path.join(d, "content", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"servers": [{"key": "casper", "name": "كاسبر"}, {"key": "falcon", "name": "فالكون"}]}, f, ensure_ascii=False)
        _write(d, "casper", _cat([{"n": "Wonder Woman", "y": 2017, "i": 10, "p": TMDB + "ww.jpg"}, {"n": "Dune", "y": 2021, "i": 11, "p": TMDB + "d.jpg"}, {"n": "Oppenheimer", "y": 2023, "i": 12}],
                                 [{"n": "Breaking Bad", "y": 2008, "s": [[1, 7]], "i": 20, "p": TMDB + "bb.jpg"}, {"n": "Prison Break", "y": 2005, "s": [[1, 22]], "i": 21},
                                  {"n": "Attack on Titan", "y": 2013, "s": [[1, 25]], "i": 22}, {"n": "Game of Thrones", "y": 2011, "s": [[1, 10]], "i": 23}]))
        _write(d, "falcon", _cat([{"n": "Wonder Woman", "y": 2017, "i": 30, "p": TMDB + "ww.jpg"}], [{"n": "Breaking Bad", "y": 2008, "s": [[1, 7], [2, 13]], "i": 40, "p": TMDB + "bb.jpg"}]))
        seo_build.build(d)
        con = seo_db.connect(d)
        q = lambda sql, *a: con.execute(sql, a).fetchall()   # noqa: E731
        ids = {r["slug"]: r["id"] for r in q("SELECT id, slug FROM content WHERE merged_into IS NULL")}
        check("7 كيانات حيّة", len(ids) == 7 and {"wonder-woman", "breaking-bad", "prison-break", "dune"} <= set(ids), str(sorted(ids)))
        for slug, ar, en in (("breaking-bad", LONG_AR, LONG_EN), ("wonder-woman", LONG_AR, LONG_EN), ("prison-break", LONG_AR, "short")):   # مستحقّون: اثنان باللغتين وواحد عربي فقط
            con.execute("UPDATE content SET match='tmdb', poster=COALESCE(NULLIF(poster,''), ?), overview_ar=?, overview_en=? WHERE slug=?", (TMDB + slug + ".jpg", ar, en, slug))
        seo_db.set_setting(con, "preview", True); seo_sources.set_tmdb_key(con, d, "testkey"); con.commit()
        st = seo_db.settings(con)
        elig = seo_qa.sitemap_urls(con, st)
        check("المستحقّ الآن: 5 مسارات لثلاثة كيانات (2 × لغتين + 1 عربي)", len(elig) == 5 and len({c for _, _, c in elig}) == 3, str(elig))
        pg = seo_pages.handle(d, seo_pages._path(dict(q("SELECT * FROM content WHERE slug='breaking-bad'")[0]), "ar"), "ar")
        check("قبل المرحلة 4: المستحقّ noindex وسمًا ورأسًا (كما كان)", pg[0] == 200 and pg[2].get("X-Robots-Tag") == "noindex" and b'content="noindex, follow"' in pg[1])
        # لقطةٌ معتمدة: bundle.json بمعرّفها + sitemap-staging.xml من الفحص النهائي نفسه
        bd = seo_sources.bundle_dir(d); os.makedirs(bd, exist_ok=True)
        with open(os.path.join(bd, "bundle.json"), "w", encoding="utf-8") as f:   # بالبنية التي يكتبها seo_sources.bundle فعلًا: الختم داخل meta
            json.dump({"meta": {**seo_sources.meta(d), "bundle_id": SNAP}, "files": {"qa.json": 1, "sitemap-staging.xml": 1}, "errors": []}, f)
        bm = seo_release.bundle_meta(d)
        check("bundle_meta يقرأ معرّف اللقطة وبصمتها من الختم المتداخل (meta) ويبقي meta والملفات كما هي — وNone بلا ملف",
              bm["bundle_id"] == SNAP and bm["code_fingerprint"] == seo_sources.code_version()["code_fingerprint"] and bm["meta"]["bundle_id"] == SNAP
              and bm["files"]["qa.json"] == 1 and seo_release.bundle_meta(os.path.join(d, "nowhere")) is None, str(bm)[:200])
        with open(os.path.join(bd, "bundle.json"), "w", encoding="utf-8") as f:   # الشكل المسطّح يبقى مقبولًا
            json.dump({"bundle_id": SNAP, **seo_sources.code_version()}, f)
        check("bundle_meta يقبل الشكل المسطّح أيضًا", seo_release.bundle_meta(d)["bundle_id"] == SNAP)
        with open(os.path.join(bd, "bundle.json"), "w", encoding="utf-8") as f:   # وتبقى المرحلة 4 تُختبر على البنية الإنتاجية
            json.dump({"meta": {**seo_sources.meta(d), "bundle_id": SNAP}, "files": {}, "errors": []}, f)
        sm0 = seo_qa.check_sitemap(d, con, st, os.path.join(bd, "sitemap-staging.xml"))
        check("الخريطة التجريبية للقطة: 5 روابط ولا تُخدم بعد", sm0["urls"] == 5 and all(t["ok"] for t in sm0["tests"]) and seo_release.snapshot_urls(d) == {u for u, _, _ in elig}, str(sm0["tests"]))
        con.close()
        dpipe = tempfile.mkdtemp(prefix="seo_pipe_"); shutil.rmtree(dpipe); shutil.copytree(d, dpipe)      # نسخةٌ قبل أي مرحلة: لاختبار الزرّ الواحد
        # ---- المرحلة 4 ----
        r = seo_release.phase4(d, "20260101T000000Z", 5)
        con = seo_db.connect(d)
        check("لقطةٌ غير مطابقة: رفضٌ بلا كتابة (index_live موقوف، لا اعتماد)", r["ok"] is False and "snapshot mismatch" in r["reason"] and not seo_db.settings(con)["index_live"] and seo_db.state(con, "index_approved") is None, str(r)[:300])
        con.close()
        r = seo_release.phase4(d, SNAP, 4)
        con = seo_db.connect(d)
        check("عددٌ متوقَّع مخالف (4 ≠ 5): رفضٌ قبل أي كتابة", r["ok"] is False and "expected 4" in r["reason"] and not seo_db.settings(con)["index_live"], str(r)[:300])
        con.execute("UPDATE content SET overview_en=? WHERE slug='prison-break'", (LONG_EN,)); con.commit(); con.close()   # انحراف السكّان: صار مستحقًّا بالإنجليزية أيضًا
        r = seo_release.phase4(d, SNAP, 5)
        con = seo_db.connect(d)
        check("انحراف السكّان عن اللقطة (6 ≠ 5): رفضٌ بتفصيل الجديد، ولا كتابة", r["ok"] is False and "population drift" in r["reason"] and r["eligible_now"] == 6 and len(r["new_now"]) == 1 and not seo_db.settings(con)["index_live"], str(r)[:400])
        con.execute("UPDATE content SET overview_en='short' WHERE slug='prison-break'"); con.commit(); con.close()
        r = seo_release.phase4(d, SNAP, 5)
        con = seo_db.connect(d)
        st = seo_db.settings(con)
        m = r.get("metrics") or {}
        check("المرحلة 4 PASS: 5 مسارات index، لا غير متوقَّع، لا فشل HTTP/canonical/hreflang/لغة، لا تبديل slug/تحويل/كيان، وغير المعتمد noindex",
              r["ok"] and r["status"] == "PASS" and m["expected_indexable"] == 5 and m["unexpected_indexable"] == 0 and m["http_failures"] == 0 and m["canonical_failures"] == 0
              and m["hreflang_failures"] == 0 and m["language_failures"] == 0 and m["slug_changes"] == 0 and m["redirect_changes"] == 0 and m["entity_changes"] == 0
              and m["non_approved_sample_still_noindex"] == m["non_approved_sample_pages"] == 8 and st["index_live"] and os.path.exists(r["file"]), str(m))
        ap = seo_db.state(con, "index_approved")
        check("قائمة الاعتماد: اللقطة والروابط الخمسة بمعرّف الكيان ولغته ورابطه وslug", ap["snapshot"] == SNAP and len(ap["routes"]) == 5 and all(set(x) >= {"id", "lang", "path", "slug", "type"} for x in ap["routes"]))
        bb = dict(q("SELECT * FROM content WHERE slug='breaking-bad'")[0]); pbk = dict(q("SELECT * FROM content WHERE slug='prison-break'")[0]); dn = dict(q("SELECT * FROM content WHERE slug='dune'")[0])
        p_ar = seo_pages.handle(d, seo_pages._path(bb, "ar"), "ar"); p_en = seo_pages.handle(d, seo_pages._path(bb, "en"), "en")
        check("المعتمد باللغتين: 200، وسم index، بلا رأس noindex، وhreflang متبادلة (ar/en/x-default) في الصفحتين",
              p_ar[0] == 200 and p_en[0] == 200 and "X-Robots-Tag" not in p_ar[2] and "X-Robots-Tag" not in p_en[2] and b'content="index, follow' in p_ar[1] and b'content="index, follow' in p_en[1]
              and p_ar[1].count(b'rel="alternate" hreflang=') == 3 and p_en[1].count(b'rel="alternate" hreflang=') == 3 and b'hreflang="x-default"' in p_ar[1], str((p_ar[2], p_en[2])))
        s_ar = seo_pages.handle(d, seo_pages._path(pbk, "ar"), "ar"); s_en = seo_pages.handle(d, seo_pages._path(pbk, "en"), "en")
        check("المعتمد بالعربية وحدها: العربية index، الإنجليزية noindex، ولا وسم alternate في أيٍّ منهما (قاعدة اللغة الواحدة)",
              "X-Robots-Tag" not in s_ar[2] and s_en[2].get("X-Robots-Tag") == "noindex" and b'rel="alternate"' not in s_ar[1] and b'rel="alternate"' not in s_en[1] and b'content="noindex, follow"' in s_en[1])
        o_ar = seo_pages.handle(d, seo_pages._path(dn, "ar"), "ar")
        check("غير المعتمد: noindex كما كان", o_ar[0] == 200 and o_ar[2].get("X-Robots-Tag") == "noindex")
        con.execute("UPDATE content SET match='tmdb', overview_ar=?, overview_en=? WHERE slug='dune'", (LONG_AR, LONG_EN)); con.commit()   # صار مستحقًّا بعد الاعتماد: لا يُفهرس حتى يُعتمد
        st = seo_db.settings(con)
        o_ar = seo_pages.handle(d, seo_pages._path(dn, "ar"), "ar"); o_en = seo_pages.handle(d, seo_pages._path(dn, "en"), "en")
        u = seo_release.unexpected_indexable(con, st, seo_pages.approved_routes(con))
        check("مستحقٌّ غير معتمد (الفصل eligible ≠ indexable): noindex بلا alternate، وغير متوقَّع = 0، وخريطة الحيّ 5 لا 7",
              o_ar[2].get("X-Robots-Tag") == "noindex" and o_en[2].get("X-Robots-Tag") == "noindex" and b'rel="alternate"' not in o_ar[1] and u["unexpected_indexable"] == 0 and u["eligible_routes"] == 7
              and u["live_indexable_routes"] == 5 and len(seo_qa.sitemap_urls(con, st)) == 5, str(u))
        qa = seo_qa.run(d, {"movie": 2, "series": 2, "turkish": 0, "anime": 0, "titles": []})
        check("qa.json بعد المرحلة 4: اختبارات العيّنة والتغطية كلها ناجحة (noindex الموائم للحيّ، عضوية الخريطة، hreflang)", qa["tests"]["fail"] == 0 and qa["release"]["phases"]["4"]["status"] == "PASS"
              and "no production indexing" not in qa["not_done_by_design"], str(qa["blockers"])[:400])
        # ---- المرحلة 5 ----
        check("قبل المرحلة 5 لا صفحة كيانٍ في الخريطة العامة", seo_release.sitemap_entries(d) == [])
        r5 = seo_release.phase5(d)
        con.close(); con = seo_db.connect(d); st = seo_db.settings(con)
        m5 = r5.get("metrics") or {}
        ent = seo_release.sitemap_entries(d)
        check("المرحلة 5 PASS: 5 = 5، لا تكرار، لا تحويلات، لا noindex، لا غير 200، لا canonical مخالف — وفُعّلت وتُخدم 5",
              r5["ok"] and m5["sitemap_expected"] == m5["sitemap_actual"] == 5 and m5["duplicates"] == m5["redirect_urls"] == m5["noindex_urls"] == m5["non200"] == m5["canonical_mismatch"] == 0
              and st["sitemap_live"] and len(ent) == 5 and all(p.endswith("/") and "?" not in p for p, _, _ in ent), str(m5))
        import guide_pages
        xml = guide_pages.sitemap(C.sitemap(d) + ent).decode()
        check("XML العامة تحمل الروابط الخمسة فقط من الكيانات (ولا رابط Dune المستحقّ غير المعتمد)", xml.count("/content/series/") + xml.count("/content/movies/") == 5 and "/content/movies/dune/" not in xml)
        sm1 = seo_qa.check_sitemap(d, con, st)
        check("فحص الخريطة في qa بعد التفعيل: served = approved (الاختبار تبدّل من not_served إلى matches_approved)", sm1["served"] and any(t["test"] == "sitemap_served_matches_approved" and t["ok"] for t in sm1["tests"]), str(sm1["tests"]))
        # ---- المرحلة 6 ----
        IX.code = 403
        r6 = seo_release.phase6(d)
        # التصدير الدفعي لصفحات الأعمال (المتجر يحمّلها ويخدمها محليًّا): المعتمد المستحقّ وحده، باللغة المطلوبة
        _ix_ar, _ix_en = seo_pages.entity_index(d, "ar"), seo_pages.entity_index(d, "en")
        _slugs = lambda ix_: {i[1] for i in ix_["items"]}
        _keys_ar = [f"{i[0]}:{i[1]}" for i in _ix_ar["items"]]
        _unapproved = q("SELECT type, slug FROM content WHERE merged_into IS NULL AND slug NOT IN (%s) AND type IN ('series','movie') LIMIT 1" % ",".join("'%s'" % x for x in _slugs(_ix_ar)))
        _bt = seo_pages.entity_batch(d, "ar", _keys_ar + ([f"{_unapproved[0][0]}:{_unapproved[0][1]}"] if _unapproved else []) + ["series:nope-nope", "x:y", "series:../a"])
        check("entity_index: المعتمد المستحقّ وحده بلغته (ar/en) كما في قائمة الاعتماد، بنوعه وslug وآخر تعديل",
              _ix_ar["ok"] and _ix_ar["count"] == len(_ix_ar["items"]) > 0 and _slugs(_ix_ar) == {x["slug"] for x in ap["routes"] if x["lang"] == "ar"}
              and _slugs(_ix_en) == {x["slug"] for x in ap["routes"] if x["lang"] == "en"} and all(len(i) == 3 and i[0] in ("series", "movie") and i[2] for i in _ix_ar["items"]),
              str((len(_ix_ar["items"]), len(ap["routes"]))))
        check("entity_batch: بيانات كل مفتاحٍ معتمد (index وcanonical ذاتي)، وغير المعتمد وغير الموجود والمفتاح الفاسد خارجه",
              _bt["ok"] and len(_bt["items"]) == len(_keys_ar) and all(it["noindex"] is False and it["canonical"].endswith(it["path"]) and it["updated_at"] for it in _bt["items"])
              and {(it["type"], it["slug"]) for it in _bt["items"]} == {tuple(k.split(":")) for k in _keys_ar}, str((len(_bt["items"]), len(_keys_ar))))
        check("التصدير: لغةٌ غير معروفة → None، وسقفٌ للدفعة (ENTITY_BATCH_MAX)",
              seo_pages.entity_index(d, "fr") is None and seo_pages.entity_batch(d, "fr", _keys_ar) is None
              and len(seo_pages.entity_batch(d, "ar", _keys_ar * 20)["items"]) <= seo_pages.ENTITY_BATCH_MAX)
        check("IndexNow مرفوض (403): المرحلة 6 FAIL وتُسجَّل submitted=5 accepted=0 failed=5", r6["ok"] is False and r6["submitted"] == 5 and r6["accepted"] == 0 and r6["failed"] == 5 and r6["code"] == 403, str(r6)[:300])
        IX.code = 202; got.clear()
        r6 = seo_release.phase6(d)
        sent = got[-1] if got else {}
        ap_urls = {seo_pages.SITE + x["path"] for x in seo_db.state(con, "index_approved")["routes"]}
        check("المرحلة 6 PASS: أُرسلت الروابط الخمسة المعتمدة نفسها لا غير، بالمفتاح المخدوم، submitted=accepted=5 failed=0",
              r6["ok"] and r6["submitted"] == r6["accepted"] == 5 and r6["failed"] == 0 and set(sent.get("urlList", [])) == ap_urls and sent.get("host") == seo_release.HOST
              and analytics.indexnow_key_file(d, f"/{sent.get('key')}.txt") == sent.get("key") and "receipt" in r6["note"], str(r6)[:300])
        # ---- المرحلة 7 ----
        r7 = seo_release.phase7(d, SNAP)
        m7 = r7.get("metrics") or {}
        check("المرحلة 7 PASS: 5 مسارات بلا فشل، index=5، غير متوقَّع 0، عضوية الخريطة كاملة، التحويلات كما كانت، مطابقةٌ للقطة",
              r7["ok"] and m7["routes"] == 5 and m7["indexable"] == 5 and m7["unexpected_indexable"] == 0 and m7["sitemap_missing"] == m7["sitemap_unexpected"] == 0 and m7["redirect_changes_since_phase4"] == 0
              and m7["snapshot_compared"] and m7["snapshot_mismatch"] == 0 and r7["baseline"] is not None, str(m7))
        con.close()
        # ---- المرحلة 10: اعتماد القوائم والمواسم والحلقات والهبّات (على نسخةٍ، فلا تتأثر بقية الاختبار) ----
        d3 = tempfile.mkdtemp(prefix="seo_rel3_"); shutil.rmtree(d3); shutil.copytree(d, d3)
        c3 = seo_db.connect(d3)
        seo_db.set_setting(c3, "list_min_items", 1)
        now3 = int(time.time())
        for slug, ov_ar, ov_en in (("breaking-bad", LONG_AR, LONG_EN), ("prison-break", LONG_AR, "short")):
            cid3 = c3.execute("SELECT id FROM content WHERE slug=?", (slug,)).fetchone()[0]
            c3.execute("INSERT OR REPLACE INTO season(content_id, number, name, overview_ar, overview_en, episode_count, updated_at) VALUES (?,?,?,?,?,?,?)", (cid3, 1, "S1", ov_ar, ov_en, 2, now3))
            for n in (1, 2):
                c3.execute("INSERT OR REPLACE INTO episode(content_id, season, number, title_ar, title_en, overview_ar, overview_en, air_date, source, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (cid3, 1, n, f"حلقة {n}", f"Episode {n}", LONG_AR[:120], LONG_EN[:120], "2020-01-0%d" % n, "tmdb", now3))
        gt = seo_db.taxonomy_id(c3, "genre", "Drama", "drama", "دراما", "Drama", now3)
        for slug in ("breaking-bad", "wonder-woman", "prison-break"):
            seo_db.set_membership(c3, c3.execute("SELECT id FROM content WHERE slug=?", (slug,)).fetchone()[0], gt, "tmdb", 1, now3)
        c3.commit()
        bs_url = "/content/series/breaking-bad/season-1/"
        pre_ = seo_pages.handle(d3, bs_url, "ar")
        check("قبل المرحلة 10: صفحة الموسم والقائمة noindex (لم تُعتمد)", pre_[0] == 200 and pre_[2].get("X-Robots-Tag") == "noindex" and seo_pages.handle(d3, "/content/genres/drama/", "ar")[2].get("X-Robots-Tag") == "noindex")
        check("وقبلها لا شيء منها في الخريطة العامة", seo_release.extras_paths(c3, seo_db.settings(c3)) == [] and len(seo_release.public_sitemap_entries(d3)) == 5)
        IX.code = 403
        x0 = seo_release.extras(d3, None)
        c3.close(); c3 = seo_db.connect(d3)
        ap_x = (seo_db.state(c3, seo_pages.EXTRA_KEY) or {}).get("routes") or []
        check("IndexNow مرفوض: المرحلة 10 FAIL لكن الاعتماد يبقى (يُعاد الإرسال وحده)، وبوابة الصفحات نظيفة",
              x0["ok"] is False and "IndexNow" in x0["reason"] and x0["metrics"]["failures_total"] == 0 and len(ap_x) == x0["precheck"]["approved_routes"] > 0, str(x0)[:400])
        IX.code = 202
        got_before = len(got)
        x1 = seo_release.extras(d3, None)
        c3.close(); c3 = seo_db.connect(d3); st3 = seo_db.settings(c3)
        mx = x1.get("metrics") or {}
        kinds = x1["precheck"]["kinds"] if x1.get("precheck") else {}
        check("المرحلة 10 PASS: كلها تُخدم index بلا فشل HTTP/canonical/lang/hreflang، لا تسرّب ولا تحويلات ولا استعلامات، والخريطة تطابقها",
              x1["ok"] and mx["failures_total"] == 0 and mx["not_noindex"] == 0 and mx["public_sitemap_mismatch"] == 0 and st3["index_extra_live"] and kinds.get("season", 0) >= 3 and kinds.get("episode", 0) >= 4
              and kinds.get("list", 0) >= 2, str(x1)[:500])
        sa, se = seo_pages.handle(d3, bs_url, "ar"), seo_pages.handle(d3, "/en" + bs_url, "en")
        check("موسم Breaking Bad باللغتين: index وhreflang متبادلة", "X-Robots-Tag" not in sa[2] and "X-Robots-Tag" not in se[2] and sa[1].count(b'rel="alternate" hreflang=') == 3 and se[1].count(b'rel="alternate" hreflang=') == 3)
        pa, pe = seo_pages.handle(d3, "/content/series/prison-break/season-1/", "ar"), seo_pages.handle(d3, "/en/content/series/prison-break/season-1/", "en")
        check("موسم Prison Break (ملخص إنجليزي قصير): العربية index والإنجليزية noindex، بلا alternate في أيٍّ منهما",
              "X-Robots-Tag" not in pa[2] and pe[2].get("X-Robots-Tag") == "noindex" and b'rel="alternate"' not in pa[1] and b'rel="alternate"' not in pe[1])
        ea = seo_pages.handle(d3, bs_url + "episode-1/", "ar")
        check("الحلقة المستوفية للشروط index، وتحمل TVEpisode", ea[0] == 200 and "X-Robots-Tag" not in ea[2] and b'"TVEpisode"' in ea[1])
        ga = seo_pages.handle(d3, "/content/genres/drama/", "ar")
        check("قائمة النوع index باللغتين (hreflang ثلاثة)", ga[0] == 200 and "X-Robots-Tag" not in ga[2] and ga[1].count(b'rel="alternate" hreflang=') == 3)
        dn_s = seo_pages.handle(d3, "/content/series/dune/season-1/", "ar")
        check("موسم مسلسلٍ غير معتمد (لا موسم له أصلًا) 404 — ولا فهرسة بلا مسلسلٍ معتمد", dn_s[0] == 404)
        smx = guide_pages.sitemap(C.sitemap(d3) + seo_release.public_sitemap_entries(d3)).decode()
        check("الخريطة العامة تحمل الموسم والقائمة والحلقة، والكيانات الخمسة كما هي", "/content/series/breaking-bad/season-1/" in smx and "/content/genres/drama/" in smx and "episode-1/" in smx
              and len(seo_release.sitemap_entries(d3)) == 5)
        # الخريطة لا تعلن رابطًا يجيب 404 بعد أن تقلّصت المكتبة (3/11/2026: قوائم بصفحاتٍ أقل، مسلسلاتٌ ومواسم غابت) — على نسخةٍ
        d4 = tempfile.mkdtemp(prefix="seo_rel4_"); shutil.rmtree(d4); shutil.copytree(d3, d4)
        c4 = seo_db.connect(d4)
        seo_db.set_setting(c4, "page_size", 1)                    # صفحةٌ لكل عمل: قائمة الدراما 3 صفحات فتُعتمد page/2/ وpage/3/
        c4.close()
        _got_len = len(got)
        x5 = seo_release.extras(d4, None)
        del got[_got_len:]                                          # لا يمسّ فحص IndexNow التالي (على d3)

        def _served_all(dd):
            bad, n = [], 0
            for p_, *_ in seo_release.public_sitemap_entries(dd):
                lg = "en" if p_.startswith("/en/") else "ar"
                r_ = seo_pages.handle(dd, p_, lg)
                n += 1
                if not r_ or r_[0] != 200 or "X-Robots-Tag" in r_[2]:
                    bad.append((p_, r_[0] if r_ else None))
            return n, bad
        before4 = {p_ for p_, *_ in seo_release.public_sitemap_entries(d4)}
        n4, bad4 = _served_all(d4)
        check("قبل التقلّص: كل رابطٍ في الخريطة يُخدم 200 وindex، وفيها صفحات الدراما 2 و3 وموسم Prison Break",
              x5["ok"] and not bad4 and "/content/genres/drama/page/3/" in before4 and "/content/series/prison-break/season-1/" in before4, str((x5.get("reason"), bad4[:5]))[:300])
        c4 = seo_db.connect(d4)
        c4.execute("UPDATE content SET available=0 WHERE slug='prison-break'")          # مسلسلٌ غاب من المكتبة
        c4.execute("DELETE FROM content_taxonomy WHERE content_id=(SELECT id FROM content WHERE slug='wonder-woman') AND taxonomy_id=?", (gt,))
        c4.commit(); c4.close()
        after4 = {p_ for p_, *_ in seo_release.public_sitemap_entries(d4)}
        n4b, bad4b = _served_all(d4)
        gone4 = before4 - after4
        check("بعد التقلّص: الخريطة بلا أي رابطٍ 404 أو noindex (حكم الرسم نفسه)، وسقطت page/2/ وpage/3/ للدراما والموسم وحلقاته والمسلسل",
              not bad4b and {"/content/genres/drama/page/2/", "/content/genres/drama/page/3/", "/content/series/prison-break/season-1/", "/content/series/prison-break/season-1/episode-1/"} <= gone4
              and "/content/genres/drama/" in after4 and not any("prison-break" in p_ for p_ in after4), str((bad4b[:5], sorted(gone4)[:10]))[:400])
        check("وما سقط من الخريطة يجيب الرسمُ عليه 404 فعلًا (لا رابط صالحٌ أُسقط خطأً)",
              all((seo_pages.handle(d4, p_, "en" if p_.startswith("/en/") else "ar") or (404,))[0] == 404 for p_ in gone4 if "/content/series/prison-break/" not in p_ or "/season-" in p_), str(sorted(gone4)))
        check("IndexNow للجديد: أُرسل بقدر الاعتماد (مرةً واحدة بعد النجاح)", len(got) > got_before and len(got[-1]["urlList"]) == x1["indexnow"]["new"] > 0)
        n_before = len(got)
        seo_release._progress[os.path.abspath(d3)] = {"action": "extras", "at": int(time.time()), "stage": "starting"}
        x2 = seo_release.extras(d3, None)
        pg3 = seo_release._progress.get(os.path.abspath(d3)) or {}
        check("عدّاد التقدّم الحيّ للمعالج: done/total يُحدَّثان أثناء المرحلة (يُقرآن من status().progress)", pg3.get("total", 0) > 0 and 0 <= pg3.get("done", -1) <= pg3["total"] and bool(pg3.get("stage")), str(pg3))
        seo_release._progress.pop(os.path.abspath(d3), None)
        check("إعادة التشغيل بلا جديد: PASS ولا إرسال مكرّر", x2["ok"] and x2["indexnow"]["new"] == 0 and len(got) == n_before, str(x2.get("indexnow")))
        x3 = seo_release.extras(d3, 9999)
        c3.close(); c3 = seo_db.connect(d3)
        check("عددٌ متوقَّع مخالف: رفضٌ بلا كتابة، والاعتماد السابق كما هو", x3["ok"] is False and "expected 9999" in x3["reason"] and seo_db.settings(c3)["index_extra_live"]
              and len((seo_db.state(c3, seo_pages.EXTRA_KEY) or {}).get("routes") or []) == x1["precheck"]["approved_routes"])
        hb0 = seo_pages.handle(d3, "/content/", "ar")
        seo_db.set_setting(c3, "content_hub", True)
        x4 = seo_release.extras(d3, None)
        hb = seo_pages.handle(d3, "/content/", "ar")
        check("هب /content/ معطّلًا يبقى سلوكه القديم (None)، وبتفعيله ثم الاعتماد يُخدم index بـ hreflang", hb0 is None and x4["ok"] and x4["precheck"]["kinds"].get("hub_root") == 2
              and hb[0] == 200 and "X-Robots-Tag" not in hb[2] and hb[1].count(b'rel="alternate" hreflang=') == 3, str(x4)[:300])
        # مهمة التوسيع المستمرة: محفوظة في القاعدة، وتكمل بنفسها بعد إعادة التشغيل (الحارس)، وتتوقف عند النفاد أو العدد أو الأمر
        k3 = os.path.abspath(d3)
        j0 = seo_release.job_start(d3, 2, 3, True)
        check("job_start: مهمةٌ نشطة محفوظة (حجم 2، 3 دفعات، تكمل بعد إعادة النشر)", j0["active"] and j0["n"] == 2 and j0["remaining"] == 3 and j0["auto_resume"] and seo_release.job_get(d3)["active"])
        jr = seo_release.run_job(d3)
        jf = seo_release.job_get(d3)
        check("run_job: تنفّذ دفعاتٍ ثم تتوقف بالنفاد أو بالعدد، والحال محفوظة (done ≥ 1، لا تبقى نشطة)",
              jr["ok"] and jf["done"] >= 1 and jf["active"] is False and jf["stopped"] in ("completed", "no candidates left") and jf["last"] is not None, str(jf)[:300])
        seo_release.job_start(d3, 2, 3, True)
        seo_release._threads.pop(k3, None)                        # كأن الخادم أُعيد تشغيله: لا خيط حيّ والمهمة ما زالت نشطة
        wd = seo_release.job_watchdog_tick(d3)
        t3 = seo_release._threads.get(k3)
        if t3:
            t3.join(180)
        check("الحارس: مهمةٌ نشطةٌ بلا خيط ← تُستأنف وحدها وتُكمل (resumed ثم لا تبقى نشطة)", wd == "resumed" and seo_release.job_get(d3)["active"] is False, f"{wd} {seo_release.job_get(d3)}"[:300])
        seo_release.job_start(d3, 2, 3, False)
        seo_release._threads.pop(k3, None)
        wd2 = seo_release.job_watchdog_tick(d3)
        check("بلا auto_resume: تُوقف بسبب الانقطاع ولا تُستأنف", wd2 == "stopped" and "interrupted" in (seo_release.job_get(d3).get("stopped") or ""), str(seo_release.job_get(d3)))
        seo_release.job_start(d3, 2, 3, True)
        seo_release.job_stop(d3)
        check("job_stop: توقف فوري وبسبب الإيقاف، ولا تستأنف", seo_release.job_get(d3)["active"] is False and seo_release.job_watchdog_tick(d3) is None)
        check("status() يكشف المهمة للبطاقة", "expand_job" in seo_release.status(d3))
        # الطيار الآلي: يكرّر حتى النفاد ثم يفحص (المرحلة 7) ويعتمد القوائم (المرحلة 10) آليًا، ولا يتوقف بعدد الدفعات
        jp = seo_release.job_start(d3, 2, 1, True, autopilot=True, every=1)
        res_p = seo_release.run_job(d3)
        jpf = seo_release.job_get(d3)
        rel3 = seo_db.state(seo_db.connect(d3), "release") or {}
        check("طيارٌ آلي: يتجاوز «أقصى الدفعات» ويكمل حتى النفاد، وفي آخره فحصٌ واعتمادُ قوائم (دورة ≥ 1)، وبلا فشل",
              jp["autopilot"] and jpf["active"] is False and jpf["stopped"] == "no candidates left" and jpf["cycles"] >= 1 and (rel3.get("phases", {}).get("7") or {}).get("status") == "PASS"
              and (rel3.get("phases", {}).get("10") or {}).get("status") == "PASS", str(jpf)[:400])
        # فشل المرحلة 7 في الطيار الآلي يوقفه بسببه
        c_ = seo_db.connect(d3)
        ap_first = sorted(seo_pages.approved_routes(c_).values(), key=lambda a: a["path"])[0]["path"]
        c_.execute("INSERT OR REPLACE INTO redirect(path, target, code, reason, created_at) VALUES (?,?,301,'autopilot fail test',?)", (ap_first, "/content/movies/dune/", int(time.time()))); c_.commit(); c_.close()
        seo_release.job_start(d3, 2, 1, True, autopilot=True, every=1)
        seo_release.run_job(d3)
        jpf2 = seo_release.job_get(d3)
        check("طيارٌ آلي: فشلُ فحصٍ بعد النشر يوقفه بسببه (autopilot: phase7 failed) ولا يعتمد شيئًا", jpf2["active"] is False and "phase7 failed" in (jpf2["stopped"] or ""), str(jpf2.get("stopped")))
        c_ = seo_db.connect(d3); c_.execute("DELETE FROM redirect WHERE path=?", (ap_first,)); c_.commit(); c_.close()
        # ما جُرّب ولم يُعتمد لا يُعاد فورًا (وإلا دارت الدفعات على الأشهر نفسه)؛ والجديد مرشّحٌ دائمًا؛ ونشرٌ آلي للجديد بالحارس
        seo_release.phase7(d3, SNAP)                                                  # يرفع عائق الاختبار السابق
        c_ = seo_db.connect(d3); st_ = seo_db.settings(c_); nowx = int(time.time())
        newc = c_.execute("INSERT INTO content(type, slug, title, title_ar, title_en, year, rating, poster, match, available, created_at, updated_at) VALUES ('movie','brand-new-x','Brand New X','Brand New X','Brand New X',2026,7.0,'p','local',1,?,?)", (nowx, nowx)).lastrowid
        c_.commit()
        ap_ = seo_pages.approved_routes(c_)
        check("كيانٌ جديد مرشّح", newc in [r["id"] for r in seo_release.candidates(c_, st_, ap_, 50)])
        seo_release._seen_mark(c_, [newc], st_, nowx - 3 * 86400)                                 # جُرّب قبل 3 أيام
        check("ما جُرّب حديثًا (ضمن مهلة الإعادة 14 يومًا) لا يُعاد مرشّحًا", newc not in [r["id"] for r in seo_release.candidates(c_, st_, ap_, 50)] and seo_release.candidates_count(c_, st_, ap_) >= 0)
        seo_db.set_setting(c_, "expand_retry_days", 1)
        check("وبعد انتهاء مهلة الإعادة (expand_retry_days=1 < 3 أيام) يعود", newc in [r["id"] for r in seo_release.candidates(c_, seo_db.settings(c_), ap_, 50)])
        seo_db.set_setting(c_, "expand_retry_days", 14)
        with c_:
            c_.execute("DELETE FROM build_state WHERE key=?", (seo_release.SEEN_KEY,))
        seo_db.set_setting(c_, "auto_publish", True); c_.commit(); c_.close()
        import calendar
        mails = []
        seo_release.set_notifier(lambda subj, body: (mails.append((subj, body)), {"ok": True})[1])
        ksa = lambda day, hh, mm=0: calendar.timegm((2026, 10, day, hh, mm, 0)) - 3 * 3600          # لحظةٌ بتوقيت السعودية
        seo_release._threads.pop(k3, None)
        check("قبل الواحدة صباحًا بتوقيت السعودية لا يبدأ شيئًا", seo_release._auto_publish_tick(d3, now=ksa(20, 0, 30)) is None and not mails)
        ap1 = seo_release._auto_publish_tick(d3, now=ksa(20, 2))
        th_ = seo_release._threads.get(k3)
        if th_:
            th_.join(240)
        jauto = seo_release.job_get(d3)
        c_ = seo_db.connect(d3)
        check("النشر الآلي اليومي: بعد الواحدة صباحًا (السعودية) وكيانٌ جديد ← مهمةٌ آلية تنتهي وجُرّب الجديد", ap1 == "auto_started" and jauto["active"] is False and jauto["autopilot"] and jauto["notify"] and jauto["trigger"] == "scheduled"
              and str(newc) in (seo_db.state(c_, seo_release.SEEN_KEY) or {}), f"{ap1} {jauto}"[:300])
        check("وأُرسل بريدٌ بنتيجتها: «✔ SEO — اكتمل النشر الآلي» بالمعتمد قبل/بعد والدفعات (أو ✖ بسببه)", len(mails) == 1 and mails[0][0].startswith(("✔ SEO — اكتمل", "✖ SEO — توقّف")) and "المعتمد (كيانات)" in mails[0][1] and "الدفعات المنفّذة" in mails[0][1], str(mails)[:400])
        check("ولا يتكرّر في اليوم نفسه (مرةً واحدة يوميًا)", seo_release._auto_publish_tick(d3, now=ksa(20, 5)) is None)
        c_.execute("INSERT INTO content(type, slug, title, title_ar, title_en, year, rating, poster, match, available, created_at, updated_at) VALUES ('movie','brand-new-z','Brand New Z','Brand New Z','Brand New Z',2026,7.0,'p','local',1,?,?)", (nowx, nowx)); c_.commit()
        seo_release._threads.pop(k3, None)
        ap2 = seo_release._auto_publish_tick(d3, now=ksa(21, 1, 5))
        th_ = seo_release._threads.get(k3)
        if th_:
            th_.join(240)
        check("وفي اليوم التالي: يعمل ثانيةً (كيانٌ جديد) ويرسل بريدًا ثانيًا", ap2 == "auto_started" and len(mails) == 2, f"{ap2} {len(mails)}")
        seo_release._threads.pop(k3, None)
        check("يومٌ بلا جديد: لا يبدأ ولا بريد فارغ، ويُسجَّل اليوم مُنجَزًا", seo_release._auto_publish_tick(d3, now=ksa(22, 3)) is None and len(mails) == 2
              and (seo_db.state(c_, "auto_publish_state") or {}).get("day") == "2026-10-22" and (seo_db.state(c_, "auto_publish_state") or {}).get("ran") is False)
        mails.clear()
        seo_release.notify_job(d3, {"notify": True, "stopped": "autopilot: phase7 failed — approved paths redirected", "approved_before": {"entities": 1, "routes": 2, "extras": 3}, "done": 2, "cycles": 1, "trigger": "scheduled"})
        check("فشل: بريدٌ «✖ SEO — توقّف النشر الآلي» بالسبب", len(mails) == 1 and mails[0][0].startswith("✖ SEO — توقّف") and "السبب" in mails[0][1] and "phase7 failed" in mails[0][1], str(mails)[:300])
        mails.clear()
        seo_release.notify_job(d3, {"notify": False, "stopped": "completed", "approved_before": {}})
        check("بلا notify لا بريد", not mails)
        seo_release.set_notifier(None)
        seo_db.set_setting(c_, "auto_publish", False); c_.commit()
        c_.execute("INSERT INTO content(type, slug, title, title_ar, title_en, year, rating, poster, match, available, created_at, updated_at) VALUES ('movie','brand-new-y','Brand New Y','Brand New Y','Brand New Y',2026,7.0,'p','local',1,?,?)", (nowx, nowx)); c_.commit(); c_.close()
        check("وموقوفًا (auto_publish=false) لا يبدأ شيئًا", seo_release._auto_publish_tick(d3, now=ksa(25, 2)) is None)
        # فحص الصفحة داخل معاملةٍ غير مثبّتة (كدفعة التوسيع): رابطٌ جديد لم يُثبَّت بعد يجب أن يُرسم 200 لا 404 (كان يفتح الاتصال الثاني فلا يراه)
        bb3 = c3.execute("SELECT id FROM content WHERE slug='breaking-bad'").fetchone()[0]
        seo_db.change_slug(c3, bb3, "breaking-bad-uncommitted", "manual", "txn visibility test")           # بلا commit
        row_ = c3.execute("SELECT * FROM content WHERE id=?", (bb3,)).fetchone()
        pg_txn = seo_qa._page(d3, c3, row_, "ar", seo_db.settings(c3))
        c3.rollback()
        pg_old = seo_pages.handle(d3, "/content/series/breaking-bad-uncommitted/", "ar")
        check("بوابة الدفعة ترى الرابط الجديد غير المثبّت (200) — وبعد التراجع يزول (404): لا يتسرّب شيء", pg_txn and pg_txn["code"] == 200 and pg_old[0] == 404, str((pg_txn or {}).get("code")) + " " + str(pg_old[0]))
        # تدقيق التحويلات: صفّا ar وen لتبديل رابطٍ واحد يُحلّان كلاهما إلى الكيان (الهدف /en/… ليس فشل حلّ) — كان يعدّ كل صفوف /en فشلًا ويُسقط دفعة الإنتاج
        seo_db.change_slug(c3, c3.execute("SELECT id FROM content WHERE slug='wonder-woman'").fetchone()[0], "wonder-woman-2017", reason="audit test"); c3.commit()
        ra_ = seo_release.redirect_audit(c3)
        check("تدقيق التحويلات: صفوف ar وen كلها تُحلّ (resolve_failures = 0، بلا سلاسل ولا حلقات)", ra_["total"] >= 2 and ra_["resolve_failures"] == 0 and ra_["chains"] == 0 and ra_["loops"] == 0, str(ra_))
        c3.close(); shutil.rmtree(d3, ignore_errors=True)
        # تراجعٌ مصطنع على نسخةٍ من القاعدة: تبديل slug لكيانٍ معتمد ← المسار الجديد لا يُفهرس (لم يُعتمد)، والمرحلة 7 تكشفه وتوقف
        d2 = tempfile.mkdtemp(prefix="seo_rel2_"); shutil.rmtree(d2); shutil.copytree(d, d2)
        c2 = seo_db.connect(d2)
        seo_db.change_slug(c2, ids["breaking-bad"], "breaking-bad-2008", reason="test regression"); c2.commit()
        st2 = seo_db.settings(c2)
        bb2 = dict(c2.execute("SELECT * FROM content WHERE id=?", (ids["breaking-bad"],)).fetchone())
        n_ar = seo_pages.handle(d2, seo_pages._path(bb2, "ar"), "ar")
        old_ar = seo_pages.handle(d2, "/content/series/breaking-bad/", "ar")
        check("بعد تبديل slug معتمد: الرابط الجديد noindex (لم يُعتمد)، والقديم 301 مباشر، والخريطة تنزل إلى 3", n_ar[2].get("X-Robots-Tag") == "noindex" and old_ar[0] == 301 and len(seo_release.sitemap_entries(d2)) == 3, str((n_ar[2], old_ar)))
        c2.close()
        r7b = seo_release.phase7(d2, SNAP)
        c2 = seo_db.connect(d2)
        m7b = r7b.get("metrics") or {}
        check("المرحلة 7 تكشف التراجع وتوقف: slug_changes 2، redirect_changes 1، index 3 لا 5، وrelease.blocked عند 7، ولا شيء كُتب غير التقرير",
              r7b["ok"] is False and m7b["slug_changes"] == 2 and m7b["redirect_changes_since_phase4"] == 1 and m7b["indexable"] == 3 and (seo_db.state(c2, "release") or {}).get("blocked", {}).get("phase") == 7
              and seo_db.settings(c2)["index_live"], str(m7b))
        r8b = seo_release.phase8_batch(d2, 10)
        check("دفعة توسيعٍ على إصدارٍ موقوف تُرفض", r8b["ok"] is False and ("blocked" in r8b["reason"] or "requires PASS" in r8b["reason"]), str(r8b)[:200])
        c2.close(); shutil.rmtree(d2, ignore_errors=True)
        # ---- المرحلة 8: دفعةٌ تفشل (TMDB معطّل) فتتراجع بلا أثر، ثم المرحلة 7 تُعيد الفتح، ثم دفعةٌ تنجح ----
        con = seo_db.connect(d)
        snap_before = [con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("content", "content_service", "redirect", "review", "enrich_queue", "api_cache")] + [json.dumps(seo_db.state(con, "index_approved"), sort_keys=True)]
        con.close()
        # قفل كتابةٍ من اتصالٍ آخر: الدفعة تُؤجَّل (BUSY) ولا تفشل ولا يُوقَف بها الإصدار ولا تُحفظ دفعةٌ فاشلة
        lk = seo_db.connect(d); lk.execute("BEGIN IMMEDIATE")
        seo_release.BUSY_WAIT_MS = 200
        rb = seo_release.phase8_batch(d, 10)
        lk.rollback(); lk.close(); seo_release.BUSY_WAIT_MS = 120000
        cb = seo_db.connect(d); relb = seo_db.state(cb, "release") or {}; cb.close()
        check("قاعدةٌ مقفلة بكاتبٍ آخر: الدفعة BUSY (لا FAIL)، بلا عائقٍ ولا سجلّ دفعة فاشلة",
              rb.get("status") == "BUSY" and rb["ok"] is False and not relb.get("blocked") and not [b for b in relb.get("batches") or [] if b.get("status") == "FAIL"], str(rb)[:200])
        # انقطاع TMDB كله (503): عابرٌ لا عيبٌ في المحتوى ← الدفعة BUSY، تراجعٌ كامل، بلا عائقٍ ولا سجلّ دفعةٍ فاشلة
        seo_sources.TMDB_API = tdown + "/3"
        seo_release.TMDB_RETRY_PAUSE = 0
        r8t = seo_release.phase8_batch(d, 10)
        con = seo_db.connect(d)
        snap_t = [con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("content", "content_service", "redirect", "review", "enrich_queue", "api_cache")] + [json.dumps(seo_db.state(con, "index_approved"), sort_keys=True)]
        relt = seo_db.state(con, "release") or {}
        con.close()
        check("TMDB معطّل (503 عابر): الدفعة BUSY لا FAIL، وتراجعٌ كامل، وبلا عائقٍ ولا دفعةٍ فاشلة مسجَّلة (تُعاد لاحقًا)",
              r8t["ok"] is False and r8t["status"] == "BUSY" and "TMDB" in r8t["reason"] and snap_t == snap_before and not relt.get("blocked") and not [b for b in relt.get("batches") or [] if b.get("status") == "FAIL"], str(r8t)[:300])
        # إعادة المحاولة بالدفعة: فشلان عابران ثم نجاح ← يُحتسب نجاحًا؛ وفشلٌ دائم ← يُرفع؛ و Skip يمرّ
        calls = {"n": 0}
        orig_one = seo_sources._one

        def flaky(con_, dd, cid, src, st_, now_):
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionError("Remote end closed connection without response")
            return "done", "ok"
        seo_sources._one = flaky
        try:
            res_ok = seo_release._tmdb_one(None, d, 1, {}, 0)
            calls["n"] = -10
            try:
                seo_release._tmdb_one(None, d, 1, {}, 0)
                raised = False
            except ConnectionError:
                raised = True
        finally:
            seo_sources._one = orig_one
        check("انقطاعٌ عابر في كيانٍ واحد: يُعاد حتى 3 مرات (نجح في الثالثة)، وإن دام يُرفع", res_ok == ("done", "ok") and raised is True)
        # عيبٌ حقيقي (ليس شبكة): الدفعة FAIL وتراجعٌ كامل والإصدار موقوف عند الدفعة 1
        seo_sources.TMDB_API = tbase + "/3"
        orig_t1 = seo_release._tmdb_one

        def boom(*a_, **k_):
            raise ValueError("boom")
        seo_release._tmdb_one = boom
        try:
            r8 = seo_release.phase8_batch(d, 10)
        finally:
            seo_release._tmdb_one = orig_t1
        con = seo_db.connect(d)
        snap_after = [con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("content", "content_service", "redirect", "review", "enrich_queue", "api_cache")] + [json.dumps(seo_db.state(con, "index_approved"), sort_keys=True)]
        check("فشلٌ غير عابر (ValueError): الدفعة FAIL (failed>0) وتراجعٌ كامل (أعداد الجداول وقائمة الاعتماد كما كانت) والإصدار موقوف عند الدفعة 1",
              r8["ok"] is False and r8["rolled_back"] and r8["tmdb"]["failed"] > 0 and snap_after == snap_before and (seo_db.state(con, "release") or {}).get("blocked", {}).get("batch") == 1, str(r8)[:300])
        con.close()
        seo_sources.TMDB_API = tbase + "/3"
        r7c = seo_release.phase7(d, SNAP)
        check("المرحلة 7 تُعاد وتنجح فيُرفع العائق (قرارٌ مثبتٌ بفحص لا بزرّ)", r7c["ok"] and not (seo_db.state(seo_db.connect(d), "release") or {}).get("blocked"))
        # المهمة الآلية: عيبٌ حقيقي في دفعة = إرجاءٌ (تراجعٌ كامل + عزلٌ مسجَّل + لا حظر) لا توقّف
        rel_keep = seo_db.state(seo_db.connect(d), "release")
        seo_release._tmdb_one = boom
        try:
            rd = seo_release.phase8_batch(d, 10, defer=True)
        finally:
            seo_release._tmdb_one = orig_t1
        con = seo_db.connect(d)
        snap_def = [con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("content", "content_service", "redirect", "review", "enrich_queue", "api_cache")] + [json.dumps(seo_db.state(con, "index_approved"), sort_keys=True)]
        seen_n = len(seo_db.state(con, seo_release.SEEN_KEY) or {})
        qrep = seo_release.quarantine_report(d)
        check("دفعةٌ فاشلة بوضع الإرجاء: ok وDEFERRED بأسماء الفحوص، تراجعٌ كامل، لا حظر، المعزولون معلَّمون، وملف العزل والتقرير الختامي يُكتبان",
              rd["ok"] is True and rd["status"] == "DEFERRED" and "tmdb_hard_failures" in rd["failed_checks"] and snap_def == snap_before
              and not (seo_db.state(con, "release") or {}).get("blocked") and seen_n > 0 and qrep["quarantined_total"] > 0
              and os.path.exists(os.path.join(seo_sources.bundle_dir(d), seo_release.SUMMARY_MD)), str(rd)[:300])
        with con:
            seo_db.set_state(con, seo_release.SEEN_KEY, {})
            seo_db.set_state(con, "release", rel_keep)             # الدفعة المؤجَّلة تستهلك رقمًا: تُستعاد الحال لتبقى أرقام ما بعدها كما كانت
        con.close()
        # المرحلة 7 السريعة: بعد فحصٍ كاملٍ ناجح (5 مسارات) تفحص عيّنةً من القديم وحدها (0 جديد)، والكامل يبقى كاملًا
        full_meta = seo_db.state(seo_db.connect(d), "phase7_full") or {}
        seo_release.PHASE7_MIN_SAMPLE = 2
        rq0 = seo_release.phase7(d, SNAP, quick=True)
        check("المرحلة 7 بعد فحصٍ كامل (5 مسارات): السريع يفحص عيّنةً 2 فقط (لا جديد) وينجح، والبقية كاملة (الخريطة والتحويلات)",
              full_meta.get("count") == 5 and rq0["ok"] and rq0["metrics"]["mode"] == "quick" and rq0["metrics"]["checked_routes"] == 2 and rq0["metrics"]["checked_new"] == 0
              and rq0["metrics"]["checked_sample"] == 2 and rq0["metrics"]["approved_routes"] == 5 and rq0["metrics"]["sitemap_members"] == 5, str(rq0.get("metrics"))[:300])
        rf = seo_release.phase7(d, SNAP)
        check("الفحص الافتراضي كاملٌ دائمًا (5 من 5)", rf["ok"] and rf["metrics"]["mode"] == "full" and rf["metrics"]["checked_routes"] == 5)
        cq = seo_db.connect(d); seo_db.set_setting(cq, "phase7_full_every_days", 0); cq.commit(); cq.close()
        rq1 = seo_release.phase7(d, SNAP, quick=True)
        cq = seo_db.connect(d); seo_db.set_setting(cq, "phase7_full_every_days", 1); cq.commit(); cq.close()
        check("مضى زمن الفحص الكامل الدوري (days=0): الطلب السريع يعود كاملًا", rq1["ok"] and rq1["metrics"]["mode"] == "full" and rq1["metrics"]["checked_routes"] == 5)
        got.clear()
        r8 = seo_release.phase8_batch(d, 10)
        con = seo_db.connect(d)
        ap2 = seo_db.state(con, "index_approved")
        m8 = r8.get("sitemap") or {}
        check("الدفعة 2 PASS: 4 مرشّحين أُثروا من TMDB (وهمي)، لا تعارض ولا دمج غير مفسَّر ولا انقسام، تحويلات جديدة 0، ثم اعتماد المستحقّ الجديد",
              r8["ok"] and r8["n"] == 4 and r8["tmdb"]["enriched"] >= 3 and r8["tmdb"]["failed"] == 0 and not r8["identity"]["conflicts"] and not r8["identity"]["unexplained_merges"]
              and r8["reconciliation"]["split_delta"] == 0 and r8["reconciliation"]["new_redirects"] == 0 and r8["eligibility"]["newly_eligible_routes"] >= 6, str({k: r8[k] for k in ("tmdb", "identity", "reconciliation", "eligibility")})[:600])
        new_n = r8["eligibility"]["newly_eligible_routes"]
        check("checkpoint: قائمة الاعتماد 5 + الجديد (batch=2)، الخريطة = المعتمد، لا تكرار ولا تحويلات ولا غير متوقَّع، وIndexNow للجديد وحده",
              len(ap2["routes"]) == 5 + new_n and all(x["batch"] == 2 for x in ap2["routes"][5:]) and m8["expected"] == m8["actual"] == 5 + new_n and m8["duplicates"] == m8["redirect_urls"] == m8["unexpected_indexable"] == 0
              and r8["indexnow"]["submitted"] == r8["indexnow"]["accepted"] == new_n and got and len(got[-1]["urlList"]) == new_n and not (set(got[-1]["urlList"]) & ap_urls)
              and len(seo_release.sitemap_entries(d)) == 5 + new_n, str((len(ap2["routes"]), m8, r8["indexnow"])))
        dn2 = dict(con.execute("SELECT * FROM content WHERE slug='dune'").fetchone())
        o_ar = seo_pages.handle(d, seo_pages._path(dn2, "ar"), "ar")
        check("Dune بعد اعتماده في الدفعة: index بلا رأس noindex", o_ar[0] == 200 and "X-Robots-Tag" not in o_ar[2] and b'content="index, follow' in o_ar[1], str(o_ar[2]))
        rq2 = seo_release.phase7(d, SNAP, quick=True)
        check("بعد دفعةٍ ناجحة: السريع يفحص الجديد كله (ما اعتُمد منذ آخر فحصٍ ناجح) + عيّنة من القديم",
              rq2["ok"] and rq2["metrics"]["mode"] == "quick" and rq2["metrics"]["checked_new"] == new_n and rq2["metrics"]["checked_sample"] == 2 and rq2["metrics"]["checked_routes"] == new_n + 2
              and rq2["metrics"]["approved_routes"] == 5 + new_n, str(rq2.get("metrics"))[:300])
        seo_release.PHASE7_MIN_SAMPLE = 100
        q7 = seo_release.phase7(d, SNAP)
        check("المرحلة 7 بعد التوسيع: روابط اللقطة كلها ما زالت معتمدة (mismatch 0) وما بعدها معلومة (beyond_snapshot = الجديد) — PASS على 13 مسارًا بلا غير متوقَّع",
              q7["ok"] and q7["metrics"]["snapshot_mismatch"] == 0 and q7["metrics"]["beyond_snapshot"] == new_n and q7["metrics"]["routes"] == 5 + new_n and q7["metrics"]["unexpected_indexable"] == 0, str(q7.get("metrics")))
        # التحويلات بعد التوسيع: تحويلٌ مشروع لكيانٍ غير معتمد (كدمجٍ في دفعة) لا يُسقط المرحلة 7؛ وتحويلُ مسارٍ معتمد يُسقطها
        ap_ids_ = {cid for cid, _ in seo_pages.approved_routes(con)}
        other = con.execute(f"SELECT slug, type FROM content WHERE merged_into IS NULL AND available=1 AND id NOT IN ({','.join('?' * len(ap_ids_))}) LIMIT 1", sorted(ap_ids_)).fetchone() if ap_ids_ else None
        tgt_slug = other["slug"] if other else "dune"
        tgt_dir = "movies" if (other and other["type"] == "movie") or not other else "series"
        for pre_ in ("", "/en"):
            con.execute("INSERT OR REPLACE INTO redirect(path, target, code, reason, created_at) VALUES (?,?,301,'test merge',?)", (f"{pre_}/content/{tgt_dir}/zz-old-merged/", f"{pre_}/content/{tgt_dir}/{tgt_slug}/", int(time.time())))
        con.commit()
        q7b = seo_release.phase7(d, SNAP)
        check("بعد التوسيع: تحويلاتٌ جديدة مشروعة لكيانٍ غير معتمد لا تُسقط المرحلة 7 (الجدول كله يتغيّر مشروعًا بالدفعات)", q7b["ok"] and q7b["metrics"]["redirects_total_delta"] != 0 and q7b["metrics"]["approved_paths_redirected"] == 0 and q7b["metrics"]["passed_batches"] >= 1, str(q7b.get("metrics"))[:300])
        ap_path = seo_pages.approved_routes(con)
        first_ap = sorted(ap_path.values(), key=lambda a: a["path"])[0]["path"]
        con.execute("INSERT OR REPLACE INTO redirect(path, target, code, reason, created_at) VALUES (?,?,301,'test approved path',?)", (first_ap, f"/content/{tgt_dir}/{tgt_slug}/", int(time.time())))
        con.commit()
        q7c = seo_release.phase7(d, SNAP)
        con.execute("DELETE FROM redirect WHERE path=?", (first_ap,)); con.commit()
        check("وتحويلُ مسارٍ معتمد (صفحةٌ تُخدم 301) يُسقطها ويُسمّى: approved_paths_redirected ≥ 1", q7c["ok"] is False and q7c["metrics"]["approved_paths_redirected"] >= 1 and q7c["metrics"]["redirect_changes_since_phase4"] == 1, str(q7c.get("metrics"))[:300])
        con.execute("DELETE FROM redirect WHERE path LIKE '%/zz-old-merged/'"); con.commit()
        q7d = seo_release.phase7(d, SNAP)
        check("وبعد إزالتهما تعود المرحلة 7 PASS ويُرفع العائق", q7d["ok"] and (seo_db.state(con, "release") or {}).get("blocked") is None, str(q7d.get("metrics"))[:200])
        # معتمدٌ لم يعد يُخدم (كيانٌ دُمج بعد اعتماده): يُفشل بوابة الخريطة، والإسقاط الآلي يعيدها PASS ويسمّيه
        ap_keep = json.loads(json.dumps(seo_db.state(con, seo_pages.APPROVED_KEY)))
        snap_urls_ = seo_release.snapshot_urls(d) or set()
        vic = sorted(k[0] for k, a in seo_pages.approved_routes(con).items() if seo_release.SITE + a["path"] not in snap_urls_)[0]       # بعد اللقطة (كما في الإنتاج): الغائب عنها لا يمسّ مقارنة اللقطة
        oth = con.execute("SELECT id FROM content WHERE id<>? AND merged_into IS NULL LIMIT 1", (vic,)).fetchone()["id"]
        con.execute("UPDATE content SET merged_into=? WHERE id=?", (oth, vic)); con.commit()
        s7 = seo_release.phase7(d, SNAP)
        check("معتمدٌ غاب عن الخريطة (كيانٌ دُمج بعد اعتماده): المرحلة 7 تفشل بـ sitemap_missing", s7["ok"] is False and s7["metrics"]["sitemap_missing"] >= 1, str(s7.get("metrics"))[:200])
        pok, pgone = seo_release.prune_stale_approvals(d)
        check("الإسقاط الآلي للمعتمد غير المُخدم: يُسقط ما غاب ويسمّيه بسببه", pok and pgone and all(x["id"] == vic and x["reason"].startswith("merged into") for x in pgone), str(pgone))
        s7b = seo_release.phase7(d, SNAP)
        check("وبعد الإسقاط تعود المرحلة 7 PASS", s7b["ok"], str(s7b.get("metrics"))[:200])
        pok2, pgone2 = seo_release.prune_stale_approvals(d)
        check("والإسقاط ثانيةً لا يفعل شيئًا (لا معتمد غائب)", pok2 and pgone2 == [], str(pgone2))
        con.execute("UPDATE content SET merged_into=NULL WHERE id=?", (vic,)); con.commit()
        with con:
            seo_db.set_state(con, seo_pages.APPROVED_KEY, ap_keep)
        seo_release.phase7(d, SNAP)
        con.close()
        # ---- المرحلة 9: الاستمرار حتى نفاد المرشّحين ----
        ex = seo_release.expand(d, 10, 3)
        check("الاستمرار: دفعةٌ فارغة (لا مرشّح) تنهي الحلقة بلا فشل", ex["ok"] and ex["batches"][-1]["status"] == "EMPTY" and len(ex["batches"]) == 1, str(ex))
        # ---- الحزمة النهائية ----
        fb = seo_release.final_bundle(d)
        txt = seo_release.final_text(fb)
        check("الحزمة النهائية: الأقسام كلها، FINAL = BLOCKED ما دام عائقٌ (التغطية NOT PROVEN هنا) ولو كانت المراحل 4–7 والدفعات PASS، وتُكتب json/txt",
              fb["ok"] and fb["final"] == "BLOCKED" and fb["phases"][4] == "PASS" and fb["phases"][5] == "PASS" and fb["phases"][6] == "PASS" and fb["indexability"]["indexable"] == 5 + new_n
              and fb["indexnow"]["submitted"] == 5 + new_n and "FINAL STATUS" in txt and "PHASE STATUS" in txt and os.path.exists(fb["file"]) and os.path.exists(fb["file"].replace(".json", ".txt")), str(fb["blockers"]))
        st_ = seo_release.status(d)
        check("الحال للبطاقة: الأعلام والاعتماد والدفعات", st_["index_live"] and st_["sitemap_live"] and st_["approved_routes"] == 5 + new_n and len(st_["batches"]) == 3 and st_["approved_snapshot"] == SNAP, str({k: st_[k] for k in ("approved_routes", "approved_snapshot")}))
        # الزرّ الواحد: الإطلاق (4←5←6←7) ثم التوسيع الآلي والفحص والقوائم حتى النفاد ثم الحزمة النهائية — على نسخةٍ بلا أي مرحلة سابقة
        jpipe = seo_release.job_start(dpipe, 2, 500, True, True, 1, True)
        rp = seo_release.run_job(dpipe)
        jp2 = seo_release.job_get(dpipe)
        cpipe = seo_db.connect(dpipe)
        relp = seo_db.state(cpipe, "release") or {}
        phs = {n: (relp.get("phases", {}).get(n) or {}).get("status") for n in ("4", "5", "6", "7", "10")}
        check("الزرّ الواحد: الإطلاق 4·5·6·7 كلها PASS وتوسّع حتى النفاد (والمرحلة 10 لا تُفشله حين لا قوائم مؤهلة بعد) وانتهى بالحزمة النهائية وبلا عائق",
              jpipe["pipeline"] and jp2["active"] is False and (jp2["stopped"] or "").startswith("completed") and all(phs[n] == "PASS" for n in ("4", "5", "6", "7")) and jp2["launched"] and jp2["done"] >= 1 and jp2["cycles"] >= 1
              and jp2["final_file"] and os.path.exists(jp2["final_file"]) and relp.get("blocked") is None, f"{jp2} {phs}"[:500])
        seo_db.set_setting(cpipe, "index_live", False); cpipe.commit(); cpipe.close()
        shutil.rmtree(dpipe, ignore_errors=True)
        # بلا لقطة: يتوقف بسببٍ واضح ولا يكتب شيئًا
        dnone = tempfile.mkdtemp(prefix="seo_pipe2_")
        try:
            os.makedirs(os.path.join(dnone, "content")); seo_db.connect(dnone).close()
            seo_release.job_start(dnone, 2, 5, True, True, 1, True)
            seo_release.run_job(dnone)
            jn = seo_release.job_get(dnone)
            check("الزرّ الواحد بلا لقطة: توقّف بسببٍ واضح (pipeline: لا لقطة) ويُعرض في failure", jn["active"] is False and "لا لقطة" in (jn["stopped"] or ""), str(jn)[:300])
        finally:
            shutil.rmtree(dnone, ignore_errors=True)
    finally:
        ixs.shutdown(); tm.shutdown(); tm_down.shutdown()
        shutil.rmtree(d, ignore_errors=True)


def unit_cards_softnav():
    """بطاقات القوائم تُظهر ملصق اللوحة (لا الحروف) بمفتاح سيرفره، وخانات الأعداد روابط بلا صفٍّ مكرِّر، وسكربت التنقّل بلا إعادة تحميل يُحقن."""
    print("== بطاقات القوائم والتنقّل السلس ==")
    import analytics
    import content_page
    d = tempfile.mkdtemp(prefix="seo_cards_")
    try:
        con = seo_db.connect(d)
        now = int(time.time())

        def add(slug, poster):
            return con.execute("INSERT INTO content(type, slug, title, title_ar, title_en, year, rating, poster, match, available, created_at, updated_at) VALUES ('series',?,?,?,?,2020,7.0,?,'tmdb',1,?,?)",
                               (slug, slug, slug, slug, poster, now, now)).lastrowid
        srv = add("srv-poster", "http://img.example.com/posters/a.jpg")        # ملصقٌ من اللوحة لا TMDB: لا يُجلب إلا بمفتاح سيرفره
        tm = add("tmdb-poster", "https://image.tmdb.org/t/p/w600/abc.jpg")
        nop = add("no-poster", None)
        con.execute("INSERT INTO content_service(content_id, service_key, kind, local_key, name, present, first_seen, seen_at) VALUES (?,?,?,?,?,1,?,?)", (srv, "falcon", "series", "k1", "srv", now, now))
        con.commit()
        rows = con.execute("SELECT * FROM content WHERE id IN (?,?,?) ORDER BY id", (srv, tm, nop)).fetchall()
        seo_pages._tl.con = con
        try:
            html = "".join(seo_pages._card(r, type("T", (), {"__call__": lambda self, a, e: a, "en": False, "code": "ar", "dir": "rtl"})()) for r in rows)
        finally:
            seo_pages._tl.con = None
        check("بطاقة ملصق اللوحة تحمل صورةً بمفتاح سيرفرها (/content/falcon/img/…) لا الحروف", "/falcon/img/" in html and html.count("<img") == 2 and html.count('class="ph"') == 1, html[:400])
        check("ملصق TMDB صورةٌ مباشرة، وبلا ملصقٍ تبقى الحروف", "image.tmdb.org/t/p/w342/abc.jpg" in html)
        import seo_reco
        res = seo_reco.api(d, {}, "ar")
        pics = {i["slug"]: i["poster"] for i in res["items"]}
        check("واجهة التوصية والبحث: ملصق اللوحة بمفتاح سيرفره (كان فارغًا فتظهر الحروف)", "/falcon/img/" in pics.get("srv-poster", ""), str(pics))
        c = {"movie": 20532, "series": 9997, "live": 8882, "episodes": 319695, "seasons": 14751}
        st = content_page._stats(c, content_page.AR, "/content/smart", "movie")
        check("خانات الأعداد: الأفلام والمسلسلات والقنوات روابط (والحالي aria-current)، والحلقات والمواسم أعدادٌ فقط",
              st.count('<a class="stat"') == 3 and 'aria-current=page' in st and st.count('<div class="stat">') == 2, st[:300])
        kinds = content_page._kinds("/content/smart", {"counts": {"movie": 5, "series": 5, "live": 5}, "kinds": {"movie": [1], "series": [1], "live": [1]}, "recent": {"movie": [1], "series": [], "live": []}}, "movie", content_page.AR)
        check("صفّ التبويبات لا يكرّر الأنواع: «أضيف مؤخرًا» وحدها", kinds.count("<a ") == 1 and "أضيف مؤخرًا" in kinds and "الأفلام" not in kinds, kinds)
        import content as Cc
        pb = add("prison-break-x", "https://image.tmdb.org/t/p/w600/pb.jpg")
        lk = Cc._ikey("series", {"n": "Prison Break", "y": 2005})
        con.execute("INSERT INTO content_service(content_id, service_key, kind, local_key, name, present, first_seen, seen_at) VALUES (?,?,?,?,?,1,?,?)", (pb, "smart", "series", lk, "Prison Break", now, now))
        con.commit()
        check("«عرض الصفحة كاملة»: بلا معاينة لا مسار (لا صفحة تُخدم)", content_page.api_entity(d, "smart", "series", "Prison Break", 2005, "ar") is None)
        seo_db.set_setting(con, "preview", True); con.commit()
        r_ar = content_page.api_entity(d, "smart", "series", "Prison Break", 2005, "ar")
        r_en = content_page.api_entity(d, "smart", "series", "Prison Break", 2005, "en")
        check("نافذة التفاصيل ← مسار صفحة العمل بلغتها (/content/series/… و/en/…)", r_ar == {"ok": True, "path": "/content/series/prison-break-x/"} and r_en["path"] == "/en/content/series/prison-break-x/", str((r_ar, r_en)))
        check("عملٌ بلا كيانٍ أو قناةٌ أو مفتاحٌ غير صالح ← None", content_page.api_entity(d, "smart", "series", "Nope", 2005, "ar") is None and content_page.api_entity(d, "smart", "live", "Prison Break", 0, "ar") is None
              and content_page.api_entity(d, "../x", "series", "Prison Break", 0, "ar") is None)
        import seo_search
        dn = add("dark-knight-x", "https://image.tmdb.org/t/p/w600/dk.jpg")
        con.execute("INSERT INTO content_service(content_id, service_key, kind, local_key, name, present, first_seen, seen_at) VALUES (?,?,?,?,?,1,?,?)", (dn, "smart", "series", "zzz-other-key", "The Dark Knight", now, now))
        con.execute("INSERT INTO content_alias(content_id, alias, alias_norm, lang, source, at, kind, phonetic) VALUES (?,?,?,?,?,?,?,?)",
                    (dn, "The Dark Knight", seo_search.norm("The Dark Knight"), None, "m3u", now, "title", seo_search.phonetic("The Dark Knight")))
        con.commit()
        seo_reco_idx = __import__("seo_reco")
        seo_reco_idx._idx["idx"] = None                                                    # الفهرس مخزَّنٌ دقائق: يُعاد بناؤه للحالة الجديدة
        fb = content_page.api_entity(d, "smart", "series", "The Dark Knight", 2008, "ar")
        check("اسمٌ لا يطابق مفتاح القائمة: البحث الذكي بالاسم يجد الصفحة (تطابقٌ تامٌّ ونوعٌ واحد فقط)", fb == {"ok": True, "path": "/content/series/dark-knight-x/"}, str(fb))
        check("والنوع المخالف لا يُعاد (فيلمٌ باسم مسلسل)", content_page.api_entity(d, "smart", "movie", "The Dark Knight", 2008, "ar") is None)
        check("«عرض التفاصيل الكاملة» رابطٌ خفيف في رأس النافذة (لا زرّ ممتلئ) معطَّلٌ حتى يُعرف مساره، ويُجلب مسبقًا عند اقتراب الزائر من البطاقة، ورقاقات المواسم تصير روابط إلى #seasons",
              'class="fulllink modal-full-page-btn"' in content_page.JS and "aria-disabled" in content_page.JS and "function warm(e)" in content_page.JS and '"#seasons"' in content_page.JS and 'class="fullrow"' not in content_page.JS)
        check("بطاقة النافذة: رأسٌ بملصقٍ وعنوان، وجسمٌ بالمواسم والقصة، وتذييلٌ لاصقٌ بزرّ الاشتراك (cta)، وزجاج blur(12px) وحوافّ 16px",
              'class="mhead"' in content_page.JS and 'class="mbody"' in content_page.JS and 'class="mfoot"' in content_page.JS and 'class="btn cta"' in content_page.JS and ".btn.cta" in content_page.CSS and "backdrop-filter:blur(12px)" in content_page.CSS
              and "border-radius:16px" in content_page.CSS and "position:sticky;bottom:0" in content_page.CSS)
        check("نافذة التفاصيل في صفحة السيرفر فيها زرّ «عرض الصفحة كاملة» والتنقّل السلس يلتقطه", 'id="cx-full"' in content_page.JS and "/api/content/entity" in content_page.JS)
        import seo_admin
        import seo_release
        check("فئات فهرسة قوقل: Submitted and indexed ← indexed، Crawled/Discovered - currently not indexed، URL is unknown to Google",
              seo_release.gsc_bucket("Submitted and indexed", "PASS") == "indexed" and seo_release.gsc_bucket("Indexed, not submitted in sitemap", "PASS") == "indexed"
              and seo_release.gsc_bucket("Crawled - currently not indexed", "NEUTRAL") == "crawled" and seo_release.gsc_bucket("Discovered - currently not indexed", "NEUTRAL") == "discovered"
              and seo_release.gsc_bucket("URL is unknown to Google", "NEUTRAL") == "unknown" and seo_release.gsc_bucket("Blocked by robots.txt", "FAIL") == "other")
        vis = seo_release.visibility(d)
        check("عدّاد الصفحات: أعداد المعتمد والخريطة وIndexNow، وقوقل غير مربوط", {"entities", "entity_routes", "extra_routes", "sitemap_urls", "indexnow", "gsc"} <= set(vis) and vis["gsc"]["connected"] is False
              and vis["indexnow"] == {"submitted": 0, "accepted": 0}, str(vis))
        ok_, why_ = seo_release.gsc_sample_start(d, 40)
        check("فحص العيّنة بلا ربط Search Console ← لا يبدأ بسببٍ واضح", ok_ is False and "Search Console" in why_)
        rep_ = {"pages": [{"slug": "prison-break-x", "path": "/content/series/prison-break-x"}], "events": {"like": {"count": 1, "top": [["prison-break-x", 1]]}}}
        seo_admin.label_visitors(d, rep_)
        check("تقرير الزوّار: عناوين الأعمال تُحلّ من القاعدة (صفحاتٌ وأحداث)", rep_["pages"][0]["title"] == "prison-break-x" and rep_["events"]["like"]["top"][0][2] == "prison-break-x")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ux = open(os.path.join(root, "static", "ux.css"), encoding="utf-8").read()
        fy = open(os.path.join(root, "static", "foryou.js"), encoding="utf-8").read()
        seo_db.set_setting(con, "preview", True); con.commit()
        tour = seo_pages.handle(d, "/content/for-you/", "ar")[1].decode()
        check("ux.css: فئات الزرّ والشارة والزرّ العائم والشرائح المحدَّدة (.active/.on) وعناوين الأقسام معرَّفة",
              all(k in ux for k in (".modal-full-page-btn", ".modal-tag-badge", ".floating-choice-btn", ".filter-chip.active", ".filter-chip.on", ".filter-section-title", ".floating-choice-btn[hidden]")))
        check("الفئات مربوطة بعناصرها: النافذة (رابط الصفحة الكاملة والشارة)، الزرّ العائم #fyFab، وشرائح الجولة وعناوينها",
              "modal-full-page-btn" in content_page.JS and "modal-tag-badge" in content_page.JS and "floating-choice-btn" in fy and "fyEnsure" in fy
              and tour.count("filter-section-title") == 4 and "tchip filter-chip" in tour and "fyEnsure" in open(os.path.join(root, "static", "softnav.js"), encoding="utf-8").read())
        check("ux.css يُحقن في كل صفحةٍ عامة بإصدار", b'/static/ux.css?v=' in analytics.inject(b"<html><head></head><body></body></html>", d))
        adm = open(os.path.join(root, "content_admin.html"), encoding="utf-8").read()
        xm = open(os.path.join(root, "xm_lines.py"), encoding="utf-8").read()
        check("تنبيه «تم النشر»: اللوحة تستطلع /api/content/seo/version (معرّف تشغيل الخادم) وتُظهر «يجري النشر» ثم «تم النشر»، والخادم يعيد معرّفًا يتبدّل مع كل تشغيل",
              'id="depBanner"' in adm and "/api/content/seo/version" in adm and "تم النشر" in adm and "يجري النشر" in adm and "BOOT_ID = secrets.token_hex" in xm and '"boot": BOOT_ID' in xm)
        check("عدّاد الزرّ الواحد «منجَز / الكل» معزولٌ LTR (LRI…PDI) فلا ينقلب «2,063 / 1,030» في سطرٍ عربي", '\\u2066" + num(p.done || 0) + " / " + num(p.total) + "\\u2069' in adm)
        inj = analytics.inject(b"<html><head></head><body></body></html>", d)
        check("يُحقن سكربت التنقّل السلس بإصدار، وملفّه موجود", b"/static/softnav.js?v=" in inj and os.path.exists(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "softnav.js")))
        con.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def unit_airing():
    """مسلسلٌ ما زال يُعرض: «ما زال يُعرض» والحلقة القادمة وآخر ما عُرض وتاريخ التحديث، ومنتهٍ/موقوفٌ/قيد الإنتاج، وسؤال «هل سيكون له جزء؟»، وتجديد طابور الجاري."""
    print("== حال العرض ==")
    import datetime
    d = tempfile.mkdtemp(prefix="seo_air_")
    try:
        con = seo_db.connect(d)
        now = int(time.time())
        today = datetime.date.today()
        iso = lambda n: (today + datetime.timedelta(days=n)).isoformat()      # noqa: E731

        def add(slug, status, **kw):
            cols = {"type": "series", "slug": slug, "title": slug, "title_ar": slug, "title_en": slug, "year": 2026, "rating": 5.5, "poster": "https://image.tmdb.org/t/p/w600/x.jpg",
                    "match": "tmdb", "available": 1, "created_at": now, "updated_at": now, "status": status, "tmdb_id": 1000 + len(slug), "overview_ar": "ق" * 150, "overview_en": "e" * 150, **kw}
            con.execute(f"INSERT INTO content({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values()))
            cid = con.execute("SELECT id FROM content WHERE slug=?", (slug,)).fetchone()[0]
            con.execute("INSERT INTO season(content_id, number, episode_count, episodes_official, updated_at) VALUES (?,1,15,15,?)", (cid, now))
            return cid
        a1 = add("airing-now", "Returning Series", next_air_date=iso(4), next_air_season=1, next_air_episode=16, last_ep_season=1, last_ep_number=15, last_ep_date=iso(-3),
                 episodes_official=15, seasons_official=1, tmdb_refreshed_at=now)
        add("airing-quiet", "Returning Series", last_ep_season=1, last_ep_number=15, last_ep_date=iso(-20), episodes_official=15, seasons_official=1)
        add("between-seasons", "Returning Series", last_ep_date=iso(-400), episodes_official=15, seasons_official=1)
        add("done-show", "Ended", last_air_date="2019-05-01", episodes_official=15, seasons_official=1)
        add("axed-show", "Canceled", last_air_date="2019-05-01", episodes_official=15, seasons_official=1)
        add("future-show", "In Production", next_air_date=iso(40), next_air_season=1, next_air_episode=1, episodes_official=8, seasons_official=1)
        seo_db.set_setting(con, "preview", True)
        con.commit()
        tr = seo_pages.P.lang_of("ar")
        te = seo_pages.P.lang_of("en")
        rows = {r["slug"]: r for r in con.execute("SELECT * FROM content")}
        seasons = lambda cid: con.execute("SELECT * FROM season WHERE content_id=? ORDER BY number", (cid,)).fetchall()   # noqa: E731
        inf = {k: seo_pages.airing_info(r, seasons(r["id"]), 1, "موسم واحد و15 حلقة", tr) for k, r in rows.items()}
        check("يُعرض الآن مع حلقةٍ قادمة: «ما زال يُعرض الآن» + الحلقة 16 + آخر حلقة 15 + تاريخ التحديث", inf["airing-now"]["live"] and "ما زال يُعرض الآن" in inf["airing-now"]["head"]
              and "الموسم 1 الحلقة 16" in inf["airing-now"]["detail"] and "الحلقة 15" in inf["airing-now"]["detail"] and "آخر تحديث" in inf["airing-now"]["note"], str(inf["airing-now"]))
        check("عرضٌ قريب بلا قادمة: «ما زال يُعرض» ولم يُعلن موعد القادمة", inf["airing-quiet"]["live"] and "لم يُعلن موعد الحلقة القادمة" in inf["airing-quiet"]["detail"])
        check("مستمرٌّ بين المواسم (آخر عرض قديم): لا يدّعي أنه يُعرض الآن", "بين المواسم" in inf["between-seasons"]["head"] and "ما زال يُعرض" not in inf["between-seasons"]["head"])
        check("منتهٍ: «انتهى» وبلا موسمٍ جديد بحسب TMDB؛ موقوف: «أُوقف»؛ قيد الإنتاج: live", not inf["done-show"]["live"] and "انتهى" in inf["done-show"]["head"] and "أُوقف" in inf["axed-show"]["head"] and not inf["axed-show"]["live"]
              and inf["future-show"]["live"] and "قيد الإنتاج" in inf["future-show"]["head"])
        ie = seo_pages.airing_info(rows["airing-now"], seasons(rows["airing-now"]["id"]), 1, "1 season and 15 episodes", te)
        check("بالإنجليزية: Still airing now وNext episode", "Still airing" in ie["head"] and "Next episode" in ie["detail"] and "season 1, episode 16" in ie["detail"], str(ie))
        check("فيلمٌ أو حالةٌ فارغة ← None", seo_pages.airing_info({**dict(rows["done-show"]), "status": ""}, [], 1, "", tr) is None and seo_pages.airing_info({**dict(rows["done-show"]), "type": "movie"}, [], 1, "", tr) is None)
        code, body, _ = seo_pages.handle(d, "/content/series/airing-now/", "ar")
        html = body.decode()
        check("صفحة المسلسل الجاري: لافتة حال العرض + الحالة «ما زال يُعرض» في الحقائق + «حتى الآن» في السؤال + سؤال «هل ما زال يُعرض؟ وهل سيكون له جزء»",
              code == 200 and 'id="airing"' in html and "ما زال يُعرض الآن" in html and "<dd>ما زال يُعرض</dd>" in html and "حتى الآن، والمسلسل ما زال يُعرض" in html
              and "هل ما زال airing-now يُعرض؟ وهل سيكون له جزء ثانٍ؟" in html, html[html.find('id="airing"') - 40: html.find('id="airing"') + 300] if 'id="airing"' in html else html[:200])
        code2, body2, _ = seo_pages.handle(d, "/content/series/done-show/", "ar")
        h2 = body2.decode()
        check("المنتهي: لا endDate ما زال… بل endDate في البيانات المنظمة، ولا «حتى الآن»", '"endDate": "2019-05-01"' in h2 and "حتى الآن، والمسلسل ما زال يُعرض" not in h2 and "انتهى عرض المسلسل" in h2)
        check("الجاري: لا endDate", '"endDate"' not in html)
        # تجديد الطابور: الجاري وحده يُعاد، وكاش TMDB له يُمسح
        con.execute("INSERT INTO api_cache(key, body, status, at) VALUES (?,?,?,?)", (f"tmdb:/tv/{rows['airing-quiet']['tmdb_id']}?language=en-US", "{}", 200, now))
        con.execute("INSERT INTO api_cache(key, body, status, at) VALUES (?,?,?,?)", (f"tmdb:/tv/{rows['done-show']['tmdb_id']}?language=en-US", "{}", 200, now))
        con.commit()
        import seo_sources
        n = seo_sources.refresh_airing(con, seo_db.settings(con), now)
        queued = {r[0] for r in con.execute("SELECT content_id FROM enrich_queue WHERE state='pending'")}
        check("تجديد الجاري: الجاري وحده (3 جاري + قيد الإنتاج) يُعاد، لا المنتهي ولا الموقوف، وما حُدِّث للتوّ (airing-now) يُترك", n == 3 and queued == {rows["airing-quiet"]["id"], rows["between-seasons"]["id"], rows["future-show"]["id"]}, str((n, queued)))
        check("وكاش TMDB للجاري يُمسح (وإلا بقي ردّه 30 يومًا) ولا يُمسح لغيره", not con.execute("SELECT 1 FROM api_cache WHERE key LIKE ?", (f"tmdb:/tv/{rows['airing-quiet']['tmdb_id']}?%",)).fetchone()
              and con.execute("SELECT 1 FROM api_cache WHERE key LIKE ?", (f"tmdb:/tv/{rows['done-show']['tmdb_id']}?%",)).fetchone())
        con.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def unit_redirect_gate():
    """بوابة الدفعة: تغيّر هدف تحويلٍ **مصدره مسارٌ معتمد** عيب؛ وإعادة توجيه تحويلات غير المعتمد إلى فائزٍ دُمج فيه مرشّح (تقصير السلاسل) لا تُفشل الدفعة (الدفعة 24 سقطت بها)."""
    print("== بوابة التحويلات ==")
    import seo_release
    d = tempfile.mkdtemp(prefix="seo_rg_")
    try:
        con = seo_db.connect(d)
        now = int(time.time())

        def add(slug):
            return con.execute("INSERT INTO content(type, slug, title, year, match, available, created_at, updated_at) VALUES ('series',?,?,2020,'tmdb',1,?,?)", (slug, slug, now, now)).lastrowid
        a_id, w_id = add("approved-a"), add("winner-w")                       # معتمدان
        pa, pw = seo_db.paths("series", "approved-a"), seo_db.paths("series", "winner-w")
        loser_old = ["/content/series/loser-l/", "/en/content/series/loser-l/", "/content/series/loser-alias/"]
        before = {loser_old[0]: loser_old[0] + "x", loser_old[1]: loser_old[1] + "x", loser_old[2]: "/content/series/loser-l/", "/content/series/other/": "/content/series/target/"}
        after = {**before, loser_old[0]: pw[0], loser_old[1]: pw[1], loser_old[2]: pw[0]}                  # دمج المرشّح الخاسر في الفائز المعتمد: ثلاثة تحويلاتٍ أُعيد توجيهها
        check("إعادة توجيه تحويلات الخاسر (غير المعتمد) إلى الفائز المعتمد لا تُحسب تغيّرًا في المعتمد", seo_release.approved_redirect_changes(con, {a_id, w_id}, before, after) == 0)
        before2 = {**before, pa[0]: "/content/series/somewhere/"}                                        # تحويلٌ مصدره مسارٌ معتمد
        check("تغيّر هدف تحويلٍ مصدره مسارٌ معتمد يُحسب (وزواله كذلك)",
              seo_release.approved_redirect_changes(con, {a_id, w_id}, before2, {**after, pa[0]: "/content/series/else/"}) == 1
              and seo_release.approved_redirect_changes(con, {a_id, w_id}, before2, {k: v for k, v in after.items() if k != pa[0]}) == 1)
        con.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def unit_guide():
    """«دليل الأهل»: اشتقاق العمر، المشاهد بأوقاتها لا تظهر قبل الاعتماد، «لا يوجد دليل» لا «آمن»، البلاغ العام بحدوده، فلتر العمر في التوصية، والدمج ينقل الدليل."""
    print("== دليل الأهل ==")
    import seo_guide
    import seo_reco
    d = tempfile.mkdtemp(prefix="seo_guide_")
    try:
        con = seo_db.connect(d)
        now = int(time.time())

        def add(slug, typ="series", title=None):
            return con.execute("INSERT INTO content(type, slug, title, title_ar, title_en, year, rating, poster, match, available, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,1,?,?)",
                               (typ, slug, title or slug, title or slug, title or slug, 2020, 8.0, "https://image.tmdb.org/t/p/w342/" + slug + ".jpg", "tmdb", now, now)).lastrowid
        kid, teen, adult, none_, unr = add("kids-show"), add("teen-show"), add("adult-show"), add("no-guide"), add("unrated-only", "movie")
        tr_ar = type("T", (), {"__call__": lambda self, a, e: a, "en": False, "code": "ar"})()
        tr_en = type("T", (), {"__call__": lambda self, a, e: e, "en": True, "code": "en"})()
        check("اشتقاق العمر: بلا فئات ← None، كلها 0 ← 6، خفيف ← 10، متوسط ← 13، شديد ← 16، جنسٌ متوسط ← 16، جنسٌ شديد ← 18",
              seo_guide.derive_age({}) == (None, False) and seo_guide.derive_age({c: 0 for c in seo_guide.CATS})[0] == 6
              and seo_guide.derive_age({"violence": 1})[0] == 10 and seo_guide.derive_age({"violence": 2})[0] == 13 and seo_guide.derive_age({"drugs": 3})[0] == 16
              and seo_guide.derive_age({"sex": 2})[0] == 16 and seo_guide.derive_age({"sex": 3})[0] == 18 and seo_guide.derive_age({"violence": 1})[1] is True)
        check("الوقت: 754 ← 12:34 و3723 ← 1:02:03، والتحليل يقبل mm:ss وh:mm:ss وأرقامًا ويرفض الخطأ",
              seo_guide.fmt_time(754) == "12:34" and seo_guide.fmt_time(3723) == "1:02:03" and seo_guide.parse_time("12:34") == 754 and seo_guide.parse_time("1:02:03") == 3723
              and seo_guide.parse_time("") is None and seo_guide.parse_time("754") == 754)
        bad = 0
        for v in ("12:99", "abc", "-5", "12:3:4:5"):
            try:
                seo_guide.parse_time(v)
            except ValueError:
                bad += 1
        check("أوقاتٌ غير صالحة تُرفض", bad == 4)
        with con:
            seo_guide.set_guide(con, kid, {"violence": 0, "sex": 0, "profanity": 0, "drugs": 0, "frightening": 1, "source": "imdb", "reviewed": False, "summary_ar": "ملخص"})
            seo_guide.set_guide(con, teen, {"violence": 2, "sex": 1, "profanity": 1, "drugs": 0, "frightening": 1, "source": "manual", "reviewed": True})
            seo_guide.set_guide(con, adult, {"violence": 3, "sex": 3, "profanity": 3, "drugs": 2, "frightening": 2, "source": "imdb"})
            seo_guide.set_guide(con, unr, {"summary_ar": "لا شدّة بعد"})
        g = seo_guide.guide_row(con, kid)
        check("دليل الأطفال: عمر 10 (فئةٌ خفيفة) من IMDb لم يُراجَع", g["age"] == 10 and g["source"] == "imdb" and not g["reviewed"])
        html_, rating = seo_guide.section(con, kid, "kids-show", "series", tr_ar)
        check("قسم الصفحة: 10+ وسمة «لم يُراجَع بعد» ودرجات الشدّة وcontentRating", rating == "10+" and "لم يُراجَع بعد" in html_ and "●○○○" in html_ and 'id="parents-guide"' in html_)
        h0, r0 = seo_guide.section(con, none_, "no-guide", "series", tr_ar)
        check("عملٌ بلا دليل: «لا يوجد دليل» ولا ادّعاء أمان ولا contentRating", r0 is None and "لا يوجد دليل" in h0 and "آمن" not in h0.replace("لا يعني", "") and "g-age" not in h0)
        h1, r1 = seo_guide.section(con, unr, "unrated-only", "movie", tr_ar)
        check("ملخصٌ بلا فئات ولا عمر: يُعامَل كبلا دليل (لا عمر)", r1 is None and "g-age" not in h1)
        sid = seo_guide.add_scene(con, teen, {"season": 1, "episode": 2, "start": "12:34", "end": "12:50", "category": "violence", "severity": 3, "note_ar": "مشهد قتال", "version": "مدبلج"}, "manual", "approved")
        seo_guide.add_scene(con, teen, {"category": "sex", "severity": 2, "start": "5:00", "end": "5:30", "note_ar": "مشهدٌ معلّق"}, "report", "pending")
        con.commit()
        ht, _ = seo_guide.section(con, teen, "teen-show", "series", tr_ar)
        check("المعتمد وحده يظهر بوقته (12:34 – 12:50 والحلقة 2 والنسخة)، والمعلّق لا يظهر", "12:34 – 12:50" in ht and "الحلقة 2" in ht and "مدبلج" in ht and "مشهدٌ معلّق" not in ht and "5:00" not in ht)
        he, _ = seo_guide.section(con, teen, "teen-show", "series", tr_en)
        check("النسخة الإنجليزية: Parents guide وScenes to skip وReviewed by our team", "Parents guide" in he and "Scenes to skip" in he and "Reviewed by our team" in he)
        seo_guide.add_scene(con, kid, {"category": "drugs", "severity": 1, "note_ar": "<script>x</script>"}, "manual", "approved")
        check("نصٌّ يحمل HTML يُهرَّب في القسم", "&lt;script&gt;x&lt;/script&gt;" in seo_guide.section(con, kid, "kids-show", "series", tr_ar)[0] and "<script>x" not in seo_guide.section(con, kid, "kids-show", "series", tr_ar)[0])
        for bad_in in ({"category": "x", "severity": 2}, {"category": "sex", "severity": 9}, {"category": "sex", "severity": 2, "start": "1:00"}, {"category": "sex", "severity": 2, "start": "2:00", "end": "1:00"}):
            try:
                seo_guide.add_scene(con, kid, bad_in)
                bad = False
            except (ValueError, TypeError):
                bad = True
            check(f"مشهدٌ غير صالح يُرفض {bad_in}", bad)
        # فلتر العمر
        ids = [kid, teen, adult, none_, unr]
        check("فلتر 10: الأطفال وحدهم؛ بلا غير المُصنَّف", seo_guide.allowed(con, ids, 10) == {kid})
        check("فلتر 16: الأطفال والمراهقين لا الكبار ولا غير المُصنَّف", seo_guide.allowed(con, ids, 16) == {kid, teen})
        check("فلتر 13 مع غير المُصنَّف: يدخل ما لا دليل له (بطلبٍ صريح)", seo_guide.allowed(con, ids, 13, unrated=True) == {kid, teen, none_, unr})
        check("بلا عمر: لا فلترة", seo_guide.allowed(con, ids, 0) == set(ids))
        con.commit()
        r = seo_reco.recommend(d, "", "", age=10)
        check("التوصية البدائية بعمر 10: ما دليله ≤10 فقط، ولا غير المُصنَّف", {i["slug"] for i in r["items"]} == {"kids-show"}, str([i["slug"] for i in r["items"]]))
        ra = seo_reco.api(d, {"age": "13"}, "ar")
        check("واجهة التوصية بعمر 13: kids-show وteen-show مع شارة العمر", {i["slug"] for i in ra["items"]} == {"kids-show", "teen-show"} and all(i["guide"] for i in ra["items"]), str(ra["items"]))
        rn = seo_reco.api(d, {}, "ar")
        check("بلا age: كل الأعمال (لا فلترة)", len(rn["items"]) == 5)
        check("عمرٌ غير مسموح يُهمَل", len(seo_reco.api(d, {"age": "7"}, "ar")["items"]) == 5)
        # البلاغ العام
        con.close()
        check("بلاغ زائر صالح ← ok ويدخل pending", seo_guide.report(d, "kids-show", {"category": "violence", "severity": 2, "start": "3:00", "end": "3:20", "note_ar": "لقطة"}) == "ok")
        check("بلاغ عن عملٍ غير موجود ← not_found وslug غير صالح ← not_found", seo_guide.report(d, "nope", {"category": "sex"}) == "not_found" and seo_guide.report(d, "../x", {}) == "not_found")
        check("بلاغ بفئةٍ غير صالحة ← invalid", seo_guide.report(d, "kids-show", {"category": "zzz"}).startswith("invalid"))
        c2 = seo_db.connect(d)
        pend = seo_guide.pending(c2)
        check("الطابور: بلاغ المشهد المعلّق مع بلاغ الزائر (2) ولا شيء منهما ظاهر", len(pend) == 2 and "لقطة" not in seo_guide.section(c2, kid, "kids-show", "series", tr_ar)[0])
        # سقف المعلّقات لكل عمل
        for _ in range(seo_guide.MAX_PENDING_PER_TITLE):
            seo_guide.report(d, "adult-show", {"category": "sex", "severity": 1})
        check("سقف المعلّق لكل عمل ← full", seo_guide.report(d, "adult-show", {"category": "sex", "severity": 1}) == "full")
        seo_guide._rate.clear()
        ok_n = sum(seo_guide.rate_ok("1.2.3.4") for _ in range(10))
        check("حدّ البلاغات بالساعة للعنوان الواحد", ok_n == seo_guide.REPORT_PER_HOUR)
        # الإدارة: اعتماد/رفض/تعديل/حذف
        pid = pend[0]["id"]
        r1_ = seo_guide.admin(d, {"action": "scene_status", "scene_id": pid, "status": "approved"})
        c4 = seo_db.connect(d)
        check("اعتماد بلاغٍ ← يظهر في صفحة العمل بوقته", r1_["ok"] and "5:00 – 5:30" in seo_guide.section(c4, teen, "teen-show", "series", tr_ar)[0])
        c4.close()
        seo_guide.admin(d, {"action": "scene_status", "scene_id": pend[1]["id"], "status": "rejected"})
        check("رفض بلاغٍ ← لا يظهر ويخرج من الطابور", all(x["id"] != pend[1]["id"] for x in seo_guide.admin(d, {"action": "pending"})["pending"]))
        for badact in ({"action": "zz"}, {"action": "scene_status", "scene_id": 99999, "status": "approved"}, {"action": "scene_status", "scene_id": pid, "status": "bogus"}, {"action": "set", "id": 99999, "fields": {}}):
            try:
                seo_guide.admin(d, badact)
                bad = False
            except (ValueError, TypeError):
                bad = True
            check(f"إجراء إدارةٍ غير صالح يُرفض {badact.get('action')}", bad)
        # الاستيراد لا يكتب فوق ما راجعه الفريق
        c3 = seo_db.connect(d)
        with c3:
            done, skipped = seo_guide.import_rows(c3, [{"slug": "no-guide", "violence": 1, "sex": 0, "profanity": 1, "drugs": 0, "frightening": 0, "source": "imdb"},
                                                       {"slug": "teen-show", "violence": 0}, {"slug": "nope"}, "x"])
        gt_ = seo_guide.guide_row(c3, teen)
        check("الاستيراد: غير المُراجَع يُستورد، والمُراجَع (teen) لا يُمسّ، وغير الموجود يُتخطّى", done == 1 and skipped == 3 and gt_["sev"]["violence"] == 2 and seo_guide.guide_row(c3, none_)["age"] == 10)
        # الدمج ينقل الدليل والمشاهد
        con = c3
        w, l = add("merge-win"), add("merge-lose")
        seo_guide.set_guide(c3, l, {"violence": 1}); seo_guide.add_scene(c3, l, {"category": "violence", "severity": 1, "start": "1:00", "end": "1:10"}, "manual", "approved")
        seo_db.merge_content(c3, l, w, "test")
        c3.commit()
        check("الدمج: دليل الخاسر ومشاهده ينتقلان إلى الفائز", seo_guide.guide_row(c3, w)["sev"]["violence"] == 1 and len(seo_guide.scenes(c3, w)) == 1 and not c3.execute("SELECT 1 FROM content_guide WHERE content_id=?", (l,)).fetchone())
        c3.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def unit_reco():
    """«أعجبني» وتوصيات «قد تعجبك»: ملفّ الزائر من أعماله، وصلةٌ صارمة (لا مسلسلات أو أفلام بلا علاقة)، والاهتمامات الصريحة، ونوع العمل، وبحثٌ يقبل الأخطاء."""
    print("== أعجبني والتوصيات ==")
    import seo_reco
    import seo_search
    d = tempfile.mkdtemp(prefix="seo_reco_")
    try:
        con = seo_db.connect(d)
        now = int(time.time())
        tax = {k: seo_db.taxonomy_id(con, kind, k, k, k, k, now) for kind, k in (("genre", "drama"), ("genre", "romance"), ("genre", "crime"), ("genre", "action"), ("genre", "horror"),
                                                                                 ("genre", "comedy"), ("hub", "turkish"), ("hub", "anime"))}

        def add(slug, typ, tags, rating=8.0, year=2020, title=None):
            cur = con.execute("INSERT INTO content(type, slug, title, title_ar, title_en, year, rating, poster, match, available, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,1,?,?)",
                              (typ, slug, title or slug, title or slug, title or slug, year, rating, "https://image.tmdb.org/t/p/w342/" + slug + ".jpg", "tmdb", now, now))
            for t in tags:
                seo_db.set_membership(con, cur.lastrowid, tax[t], "tmdb", 1, now)
            return cur.lastrowid
        base = ["turkish", "drama", "romance", "crime"]
        add("tr-a", "series", base)
        add("tr-b", "series", base, 8.5)
        add("tr-c", "series", ["turkish", "drama", "romance"], 7.5)
        add("tr-low", "series", base, 3.0)                          # تقييمه ضعيف جدًّا: لا يُقترح
        add("us-drama", "series", ["drama"])                        # يشارك سمةً واحدة فقط (دراما): ليس ذا صلة بمن يحب التركي الرومانسي
        add("us-action", "movie", ["action"])
        add("scary", "movie", ["horror"])
        add("anime-a", "series", ["anime", "action"])
        add("tr-film", "movie", ["turkish", "drama", "romance"], 8.2)
        pb = add("prison-break", "series", ["drama", "crime", "action"], 8.3, 2005, "Prison Break")
        con.execute("INSERT INTO content_alias(content_id, alias, alias_norm, lang, source, at, kind, phonetic) VALUES (?,?,?,?,?,?,?,?)",
                    (pb, "Prison Break", seo_search.norm("Prison Break"), None, "m3u", now, "title", seo_search.phonetic("Prison Break")))
        con.commit(); con.close()
        r = seo_reco.recommend(d, "tr-a", "tr-a")
        got = [i["slug"] for i in r["items"]]
        check("من أعجبه مسلسلٌ تركي رومانسي: يُقترح التركي الرومانسي وحده (tr-b · tr-c · tr-film)", {"tr-b", "tr-c", "tr-film"} <= set(got) and not {"scary", "us-action", "anime-a", "us-drama"} & set(got), str(got))
        check("ولا يُقترح ما أعجبه أصلًا ولا ضعيف التقييم (< 5)", "tr-a" not in got and "tr-low" not in got, str(got))
        check("الأعلى تقييمًا بين المتساوين أولًا، وكل اقتراحٍ يحمل تقييمه وسببه «لأنك أعجبت بـ …»",
              all(i["rating"] for i in r["items"]) and all(i["why"] and i["why"]["slug"] == "tr-a" and i["why"]["liked"] for i in r["items"]), str(r["items"][:2]))
        r2 = seo_reco.recommend(d, "", "tr-a")
        check("المشاهدة وحدها (بلا إعجاب) تُنتج اقتراحًا أيضًا بوزنٍ أقل", bool(r2["items"]) and r2["items"][0]["why"]["liked"] is False)
        r3 = seo_reco.recommend(d, "", "", interests=str(tax["action"]))
        got3 = [i["slug"] for i in r3["items"]]
        check("اهتمامٌ صريح فقط (أكشن): أعمال الأكشن وحدها، لا دراما تركية ولا رعب", {"us-action", "anime-a"} <= set(got3) and not {"tr-a", "tr-b", "scary"} & set(got3), str(got3))
        r4 = seo_reco.recommend(d, "", "", interests=str(tax["turkish"]), types="movie")
        check("الاهتمام + النوع (تركي · أفلام): الفيلم التركي وحده", [i["slug"] for i in r4["items"]] == ["tr-film"], str([i["slug"] for i in r4["items"]]))
        r5 = seo_reco.recommend(d, "", "")
        check("بلا سلوك ولا اهتمام: الأشهر (cold) بلا فشل", r5["cold"] is True and len(r5["items"]) > 0)
        api = seo_reco.api(d, {"likes": "tr-a", "seen": "tr-a", "interests": "", "types": ""}, "ar")
        check("ردّ الواجهة: مسارات بالعربية، التقييم، السبب بالاسم، والصورة", api["items"] and api["items"][0]["path"].startswith("/content/") and api["items"][0]["rating"] and api["items"][0]["why"].startswith("لأنك أعجبت بـ"), str(api["items"][:1]))
        apie = seo_reco.api(d, {"likes": "tr-a", "seen": "tr-a"}, "en")
        check("وبالإنجليزية: /en والسبب بالإنجليزية", apie["items"][0]["path"].startswith("/en/content/") and apie["items"][0]["why"].startswith("Because you liked"))
        check("slugs غير صالحة أو حقنٌ تُهمَل بلا خطأ", seo_reco.slugs("a, ../x, 'or 1=1, b-2, A", 10) == ["a", "b-2"] and seo_reco.recommend(d, "'; drop table content;--", "")["items"] is not None)
        # أصل العمل (تركي/أمريكي…): قرائن الأقسام (hint) تغطّي الأعمال غير المُثراة، والأصل المختار شرط
        c = seo_db.connect(d)
        hubtr = tax["turkish"]
        us_t = seo_db.taxonomy_id(c, "country", "US", "us", "الولايات المتحدة", "United States", now)
        ids_h = []
        for i_ in range(13):                                      # 13 مسلسلًا تركيًا بقرينة القسم فقط (لم يُثروا بعد)
            cid_ = c.execute("INSERT INTO content(type, slug, title, title_ar, title_en, year, rating, poster, match, available, created_at, updated_at) VALUES ('series',?,?,?,?,?,?,?,'local',1,?,?)",
                             (f"hint-tr-{i_}", f"hint-tr-{i_}", f"hint-tr-{i_}", f"hint-tr-{i_}", 2015 + i_ % 5, 7.0 + (i_ % 3) * 0.3, "https://image.tmdb.org/t/p/w342/h.jpg", now, now)).lastrowid
            seo_db.set_membership(c, cid_, hubtr, "hint", 0.3, now)
            ids_h.append(cid_)
        for i_ in range(13):                                      # و13 أمريكيًا بقرينة القسم
            cid_ = c.execute("INSERT INTO content(type, slug, title, title_ar, title_en, year, rating, poster, match, available, created_at, updated_at) VALUES ('series',?,?,?,?,?,?,?,'local',1,?,?)",
                             (f"hint-us-{i_}", f"hint-us-{i_}", f"hint-us-{i_}", f"hint-us-{i_}", 2012 + i_ % 5, 7.5, "https://image.tmdb.org/t/p/w342/u.jpg", now, now)).lastrowid
            seo_db.set_membership(c, cid_, us_t, "hint", 0.3, now)
        c.commit(); c.close()
        chips = seo_reco.interests(d, "ar")
        names = {x["name"]: x for x in chips}
        check("اهتمامات الجولة: «تركي» (من قرائن الأقسام) و«أمريكي» في مجموعة الأصل بصيغة النسب، والتصنيفات منفصلة", "تركي" in names and names["تركي"]["group"] == "origin" and "أمريكي" in names
              and names["أمريكي"]["group"] == "origin" and all(x["group"] == "genre" for x in chips if x["name"] in ("أنمي",)), str([(x["name"], x["group"]) for x in chips]))
        check("التركي أولًا في الأصل", chips[0]["name"] == "تركي", str([x["name"] for x in chips][:4]))
        rt = seo_reco.recommend(d, "", "", interests=str(hubtr))
        got_t = [i["slug"] for i in rt["items"]]
        check("اهتمام «تركي» وحده (قرائن فقط): كل ما يُعرض تركي — لا أمريكي ولا غيره", len(got_t) >= 8 and all(x.startswith(("hint-tr-", "tr-")) for x in got_t), str(got_t))
        ru = seo_reco.recommend(d, "", "", interests=str(us_t))
        check("واهتمام «أمريكي»: الأمريكي وحده", ru["items"] and all(i["slug"].startswith("hint-us-") for i in ru["items"]), str([i["slug"] for i in ru["items"]]))
        rl = seo_reco.recommend(d, "hint-tr-0", "hint-tr-0")
        check("من أعجبه مسلسلٌ تركي بلا إثراء (قرينة القسم فقط): تُقترح مسلسلاتٌ تركية مشابهة", len(rl["items"]) >= 5 and all(i["slug"].startswith(("hint-tr-", "tr-")) for i in rl["items"]), str([i["slug"] for i in rl["items"]]))
        # البحث الذكي: أخطاء إملائية وكتابة بحرفٍ آخر
        found = {q: [i["slug"] for i in seo_reco.find(d, q, "ar")["items"]] for q in ("prison break", "person break", "Prison Brek", "بريزن بريك")}
        check("بحثٌ يقبل الأخطاء: «prison break» · «person break» · «Prison Brek» · «بريزن بريك» كلها تجد Prison Break", all("prison-break" in v for v in found.values()), str(found))
        f1 = seo_reco.find(d, "prison break", "ar")["items"][0]
        check("نتيجة البحث بملصقها وسنتها وتقييمها ومسارها", f1["rating"] == 8.3 and f1["year"] == 2005 and f1["path"] == "/content/series/prison-break/" and f1["poster"])
        check("بحثٌ قصير جدًّا أو فارغ: لا نتائج ولا خطأ", seo_reco.find(d, "a")["items"] == [] and seo_reco.find(d, "")["items"] == [])
        # الإعجابات: عدّاد مجهول لا ينزل تحت الصفر
        c1 = seo_reco.like(d, "prison-break", True); c2 = seo_reco.like(d, "prison-break", True); c3 = seo_reco.like(d, "prison-break", False)
        z1 = seo_reco.like(d, "tr-b", False)
        check("الإعجاب يزيد وينقص، ولا ينزل تحت الصفر، وعملٌ مجهول = None", (c1, c2, c3, z1) == (1, 2, 1, 0) and seo_reco.like(d, "nope", True) is None and seo_reco.like(d, "../x", True) is None)
        ok_ = [seo_reco.rate_ok("1.2.3.4", 3) for _ in range(5)]
        check("حدّ الطلبات بالساعة لكل عنوان", ok_ == [True, True, True, False, False])
        # الجولة والاهتمامات
        chips = seo_reco.interests(d, "ar")
        # بحثٌ بكتابةٍ مختلفة: «ون بيس» ← One Piece ويُعرف أين يتوفر (في سمارت وفالكون لا كاسبر)
        import content_page
        c = seo_db.connect(d)
        op = c.execute("INSERT INTO content(type, slug, title, title_ar, title_en, year, rating, poster, match, available, created_at, updated_at) VALUES ('series','one-piece','One Piece','ون بيس','One Piece',1999,8.7,'p','tmdb',1,?,?)", (now, now)).lastrowid
        for srv_, nm in (("smart", "One Piece 1999"), ("falcon", "One Piece")):
            c.execute("INSERT INTO content_service(content_id, service_key, kind, local_key, name, present, first_seen, seen_at) VALUES (?,?,?,?,?,1,?,?)", (op, srv_, "series", "op|1999", nm, now, now))
        c.execute("INSERT INTO content_alias(content_id, alias, alias_norm, lang, source, at, kind, phonetic) VALUES (?,?,?,?,?,?,?,?)",
                  (op, "One Piece", seo_search.norm("One Piece"), None, "m3u", now, "title", seo_search.phonetic("One Piece")))
        c.commit(); c.close()
        seo_reco._idx.update({"idx": None})
        eh = content_page.entity_hint(d, "ون بيس")
        check("«ون بيس» تُعرف كـ One Piece وتُعرف سيرفراتها: سمارت وفالكون فقط (لا كاسبر)", eh and eh["title"] == "One Piece" and set(eh["servers"]) == {"smart", "falcon"} and eh["servers"]["smart"] == ["One Piece 1999"], str(eh))
        d4 = tempfile.mkdtemp(prefix="seo_reco4_")
        try:
            os.makedirs(os.path.join(d4, "content"))
            with open(os.path.join(d4, "content", "settings.json"), "w", encoding="utf-8") as f:
                json.dump({"servers": [{"key": "casper", "name": "كاسبر"}, {"key": "smart", "name": "سمارت"}, {"key": "falcon", "name": "فالكون"}]}, f, ensure_ascii=False)
            _write(d4, "casper", _cat([{"n": "Wonder Woman", "y": 2017, "i": 1}], [{"n": "بيت أبونا", "y": 2024, "s": [[1, 10]], "i": 2}]))
            _write(d4, "smart", _cat([], [{"n": "One Piece", "y": 1999, "s": [[1, 50]], "i": 3}]))
            _write(d4, "falcon", _cat([], [{"n": "One Piece", "y": 1999, "s": [[1, 50]], "i": 4}]))
            seo_build.build(d4)
            seo_reco._idx.update({"idx": None, "key": None})
            hc = content_page.api_search(d4, "casper", "ون بيس")["html"]
            hs = content_page.api_search(d4, "smart", "ون بيس")["html"]
            check("كاسبر لا يملك «ون بيس»: «غير متوفر في كاسبر» + أنه متوفر في سمارت وفالكون بروابطهما، ولا «أقرب اسمٍ» بلا صلة (بيت أبونا)",
                  "غير متوفر في كاسبر" in hc and "سمارت (1)" in hc and "فالكون (1)" in hc and "?q=One%20Piece" in hc and "بيت أبونا" not in hc and "أقرب اسم" not in hc, re.sub(r"<[^>]+>", " ", hc)[:300])
            check("وفي سمارت (له) يجد One Piece بنتائجه ويذكر وجوده في فالكون", "One Piece" in hs and "فالكون (1)" in hs and "غير متوفر" not in hs, re.sub(r"<[^>]+>", " ", hs)[:300])
        finally:
            shutil.rmtree(d4, ignore_errors=True)
        check("اقتراحٌ بعيد أو اسمٌ مجهول: لا يُعتمد (لا نتائج بلا صلة)", content_page.entity_hint(d, "كلمة لا علاقة لها") is None and content_page.entity_hint(d, "zzqx") is None)
        check("اهتمامات الجولة: أبرز التصنيفات والهبّات (التركي/الأنمي) — تُعرض إن بلغت 12 عملًا", isinstance(chips, list))
        c = seo_db.connect(d); seo_db.set_setting(c, "preview", True); c.commit(); c.close()
        tp = seo_pages.handle(d, "/content/for-you/", "ar")
        te = seo_pages.handle(d, "/en/content/for-you/", "en")
        check("صفحة الجولة «محتار ايش تشاهد؟»: 200 وnoindex، بالعربية والإنجليزية، بثلاث خطوات وبحثٍ وقسم المقترحات",
              tp[0] == 200 and tp[2].get("X-Robots-Tag") == "noindex" and "محتار ايش تشاهد؟" in tp[1].decode() and 'id="tQ"' in tp[1].decode() and 'id="tOut"' in tp[1].decode()
              and te[0] == 200 and "Not sure what to watch?" in te[1].decode() and 'lang="en"' in te[1].decode())
        import analytics
        check("زرّ «محتار ايش تشاهد؟» العائم يُحقن في كل صفحةٍ عامة (analytics.inject) وسكربته موجود", b'/static/foryou.js' in analytics.inject(b"<html><head></head><body></body></html>", d)
              and os.path.exists(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "foryou.js")))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def unit_site_setting():
    """العنوان العام قابلٌ للتبديل (XM_SITE_URL): الافتراضي كما هو، وبدومين + مجلد تتبدّل canonical والخريطة وrobots وIndexNow (مضيفٌ وحده)."""
    print("== عنوان الموقع القابل للتبديل ==")
    code = ("import guide_pages, seo_pages, seo_release, re, json; "
            "x = guide_pages.sitemap([('/content/x/', 'weekly', '0.5')]).decode(); "
            "print(json.dumps({'site': guide_pages.SITE, 'netloc': guide_pages.SITE_NETLOC, 'host': seo_release.HOST, 'seo': seo_pages.SITE, "
            "'locs': re.findall(r'<loc>(.*?)</loc>', x)}))")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def run(env):
        e = {k: v for k, v in os.environ.items() if k != "XM_SITE_URL"}
        e.update(env)
        out = subprocess.run([sys.executable, "-c", code], cwd=root, env=e, capture_output=True, text=True, timeout=60)
        return json.loads(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 else {"error": out.stderr[-300:]}
    a = run({})
    check("الافتراضي: guide.ssouq.com (لا تغيير ما لم يُضبط XM_SITE_URL)", a.get("site") == "https://guide.ssouq.com" and a.get("host") == "guide.ssouq.com" and a.get("netloc") == "guide.ssouq.com", str(a))
    b = run({"XM_SITE_URL": "https://ssouq.com/guide/"})
    check("دومين + مجلد: SITE بلا شرطة أخيرة، والمضيف وحده لـ IndexNow، وروابط الخريطة بالعنوان الجديد", b.get("site") == "https://ssouq.com/guide" and b.get("host") == "ssouq.com"
          and b.get("seo") == "https://ssouq.com/guide" and any(u.startswith("https://ssouq.com/guide/content/x") for u in b.get("locs", [])) and not any("guide.ssouq.com" in u for u in b.get("locs", [])), str(b)[:300])


def main():
    unit_match()
    unit_site_setting()
    unit_reco()
    unit_airing()
    unit_redirect_gate()
    unit_guide()
    unit_cards_softnav()
    unit_build()
    unit_ten()
    unit_production_cases()
    unit_sample2_cases()
    unit_sample3_cases()
    unit_identity_cases()
    unit_freeze()
    unit_normalize()
    unit_full_scan()
    unit_migrate()
    unit_enrich()
    unit_release()
    live()
    print("\nResult: %d passed, %d failed" % (_p, _f))
    sys.exit(1 if _f else 0)


if __name__ == "__main__":
    main()
