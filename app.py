import base64
import csv
import importlib.util
import io
import json
import os
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from functools import wraps

from flask import (Flask, Response, abort, flash, redirect, render_template,
                   jsonify, request, send_file, session, url_for)
from sqlalchemy import desc, false, func, inspect, text
from werkzeug.security import check_password_hash, generate_password_hash

import ingest

try:
    from logo_data import LOGO_B64          # optional: the site still works if this file is missing
except Exception:
    LOGO_B64 = ""
from models import LoginAttempt, Meta, Result, User, db

FIRST_ROWS = 100         # rows shown when the student list opens
MORE_ROWS = 50           # rows added by each click on "View more"
FAIL_LIMIT, FAIL_WINDOW = 10, timedelta(minutes=15)
def test_key(name):
    """Orders tests by year (if any), then by their last number: SimIPMAT Indore 2 comes before SimIPMAT Indore 10."""
    y = re.search(r"\((\d{4})\)", name or "")
    nums = re.findall(r"\d+", re.sub(r"\(\d{4}\)", "", name or ""))
    return (int(y.group(1)) if y else 0, int(nums[-1]) if nums else -1, name or "")


def nat_key(name):
    """Alphabetical order where numbers count as numbers: 'SimIPM BBA 2' comes before 'SimIPM BBA 10'."""
    return [(0, int(p)) if p.isdigit() else (1, p.lower()) for p in re.split(r"(\d+)", name or "")]


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def create_app():
    app = Flask(__name__, template_folder=os.path.dirname(os.path.abspath(__file__)))
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-only-change-me")
    uri = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    if uri:
        driver = "psycopg2" if importlib.util.find_spec("psycopg2") else "psycopg"
        uri = re.sub(r"^postgres(ql)?(\+\w+)?://", f"postgresql+{driver}://", uri)
        uri = uri.replace("&channel_binding=require", "").replace("channel_binding=require&", "")
    else:
        path = "/tmp/results.db" if os.environ.get("VERCEL") else os.path.join(os.path.dirname(__file__), "results.db")
        uri = "sqlite:///" + path
    app.config.update(SQLALCHEMY_DATABASE_URI=uri, SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
                      MAX_CONTENT_LENGTH=4 * 1024 * 1024, SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=bool(os.environ.get("VERCEL")))
    db.init_app(app)
    state = {"ready": False}

    def ensure_admin():
        email = (os.environ.get("ADMIN_EMAIL") or "").strip().lower()
        pw = os.environ.get("ADMIN_PASSWORD") or ""
        if email and pw and not User.query.filter_by(email=email).first():
            db.session.add(User(email=email, name="Admin", is_admin=True, centers="*",
                                password_hash=generate_password_hash(pw)))
            db.session.commit()

    @app.before_request
    def _init():
        if not state["ready"]:
            db.create_all()
            try:                                  # a database made by an earlier version: add the column that holds the sections
                if "secs" not in {c["name"] for c in inspect(db.engine).get_columns("results")}:
                    db.session.execute(text("ALTER TABLE results ADD COLUMN secs TEXT"))
                    db.session.commit()
            except Exception as e:
                db.session.rollback()
                app.logger.warning("Column migration skipped: %s", e)
            try:
                ensure_admin()
            except Exception as e:
                db.session.rollback()
                app.logger.warning("Admin setup skipped: %s", e)
            state["ready"] = True

    @app.after_request
    def _headers(resp):
        if request.endpoint != "logo":
            resp.headers["Cache-Control"] = "no-store"      # results are personal data
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        return resp

    # ---------- helpers ----------
    def csrf():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return session["csrf"]

    app.jinja_env.globals["csrf"] = csrf
    app.jinja_env.globals["has_logo"] = bool(LOGO_B64)

    @app.template_filter("initials")
    def initials(name):
        parts = [p for p in re.split(r"\s+", name or "") if p]
        return "".join(p[0] for p in parts[:2]).upper() or "?"

    @app.template_filter("n")
    def fmt_num(x):
        if x is None:
            return "–"
        x = float(x)
        return str(int(x)) if x.is_integer() else f"{x:.2f}".rstrip("0").rstrip(".")

    @app.before_request
    def _csrf_check():
        if request.method == "POST" and request.form.get("csrf") != session.get("csrf"):
            abort(400, "Bad CSRF token, reload the page")

    def client_key(prefix):
        ip = (request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote_addr or "?")
        return f"{prefix}:{ip}"

    def too_many(key):
        return LoginAttempt.query.filter(LoginAttempt.key == key,
                                         LoginAttempt.at > _now() - FAIL_WINDOW).count() >= FAIL_LIMIT

    def record_fail(key):
        LoginAttempt.query.filter(LoginAttempt.at < _now() - timedelta(days=1)).delete()
        db.session.add(LoginAttempt(key=key, at=_now()))
        db.session.commit()

    def setting(key, default):
        m = db.session.get(Meta, key)
        return m.value if m else default

    def current_user():
        uid = session.get("uid")
        u = db.session.get(User, uid) if uid else None
        return u if u and u.active else None

    def staff_required(admin=False):
        def deco(f):
            @wraps(f)
            def wrapper(*a, **kw):
                u = current_user()
                if not u:
                    return redirect(url_for("staff_login"))
                if admin and not u.is_admin:
                    abort(403)
                return f(u, *a, **kw)
            return wrapper
        return deco

    # ---------- exams (the two tabs) ----------
    def exam_list():
        have = {e for (e,) in db.session.query(Result.exam).distinct() if e}
        return [e for e in ingest.EXAMS if e in have] + sorted(have - set(ingest.EXAMS))

    def cur_exam():
        exams = exam_list()
        e = request.args.get("exam")
        return e if e in exams else (exams[0] if exams else "")

    @app.context_processor
    def _exam_ctx():
        try:
            return dict(exams=exam_list(), exam=cur_exam())
        except Exception:
            db.session.rollback()
            return dict(exams=[], exam="")

    def in_exam(q):
        return q.filter(Result.exam == cur_exam())

    def exam_layout(exam):
        """(sections, has overall attempted, has total score) as found in the headers of this exam's tab."""
        m = db.session.get(Meta, "layout:" + exam)
        try:
            lay = json.loads(m.value) if m else {}
        except ValueError:
            lay = {}
        return lay.get("sections", []), bool(lay.get("overall_att")), bool(lay.get("total", True))

    def scoped(u):
        q = Result.query
        if u.sees_all:
            return q
        names = [c.lower() for c in u.center_list]
        return q.filter(func.lower(Result.center).in_(names)) if names else q.filter(false())     # no centres = no rows

    def student_table(rows):
        """Everything the student page and its CSV need: cards, the dropdown, one line per test and the average line.
        The columns follow the sheet: Overall (Questions Attempted, Total Score, Overall Marks), then each section."""
        exam = cur_exam()
        heads, o_att, has_total = exam_layout(exam)
        mine = {r.test_name: r for r in rows}
        names_all = {t for (t,) in db.session.query(Result.test_name).filter(Result.exam == exam).distinct() if t}
        all_tests = sorted(names_all, key=nat_key)                          # alphabetical, 1 2 3 ... in number order
        done = [t for t in all_tests if t in mine]                          # the ones this student took
        recent = [t for t in sorted(names_all, key=test_key) if t in mine][-5:]   # the five most recent of them
        sel = request.args.get("test", "all")
        if sel == "last5":
            names = [t for t in done if t in recent]
        elif sel in all_tests:
            names = [sel]
        else:
            sel, names = "all", all_tests
        lines = []
        for t in names:
            r = mine.get(t)
            if r is None:
                lines.append(dict(test=t, done=False))
                continue
            lines.append(dict(test=t, done=True, air=r.air_rank, overall=r.overall, overall_att=r.overall_att, total=r.total_score,
                              secs={h["key"]: dict(att=r.sec(h["key"], "att"), score=r.sec(h["key"], "score")) for h in heads}))
        shown = [x for x in lines if x["done"]]
        avg = None
        if len(shown) > 1:
            avg = dict(overall=mean(x["overall"] for x in shown), overall_att=mean(x["overall_att"] for x in shown),
                       total=mean(x["total"] for x in shown),
                       secs={h["key"]: dict(att=mean(x["secs"][h["key"]]["att"] for x in shown),
                                            score=mean(x["secs"][h["key"]]["score"] for x in shown)) for h in heads})
        maxima = {r.total_score for r in rows if r.total_score}
        cards = dict(conducted=len(all_tests), attempted=len(done),
                     avg=mean(mine[t].overall for t in done), last5=mean(mine[t].overall for t in recent),
                     total=next(iter(maxima)) if len(maxima) == 1 else None)
        groups = [dict(name="Overall", cols=([dict(kind="oatt", label="Questions Attempted", flat="Overall Questions Attempted")] if o_att else [])
                       + ([dict(kind="total", label="Total Score", flat="Total Score")] if has_total else [])
                       + [dict(kind="overall", label="Overall Marks", flat="Overall Marks")])]
        for h in heads:
            groups.append(dict(name=h["label"], cols=([dict(kind="att", key=h["key"], label="Questions Attempted", flat=h["label"] + " Questions Attempted")] if h["att"] else [])
                               + [dict(kind="score", key=h["key"], label="Score", flat=h["label"] + " Score")]))
        n = sum(len(g["cols"]) for g in groups)
        widths = ["22%", "5%"] + [f"{73 / n:.2f}%"] * n
        flat = ["SimTest", "AIR"] + [c["flat"] for g in groups for c in g["cols"]]
        return dict(sel=sel, all_tests=all_tests, my_tests=done, lines=lines, avg=avg, cards=cards, groups=groups,
                    widths=widths, ncols=2 + n, flat_head=flat)

    def result_page(rows, staff):
        person = max(rows, key=lambda r: (test_key(r.test_name), r.id))          # latest row carries the current centre / variant
        data = student_table(rows)
        return render_template("result.html", staff=staff, person=person, u=current_user() if staff else None, **data)

    @app.route("/logo.jpg")
    def logo():
        if not LOGO_B64:
            abort(404)
        resp = Response(base64.b64decode(LOGO_B64), mimetype="image/jpeg")
        resp.headers["Cache-Control"] = "public, max-age=86400"
        return resp

    def toppers_data(centre_scope="all"):
        """Top 10 overall and top 5 per centre for one test of the current exam (default: the newest test).
        centre_scope: "all" = every centre, or a list of centre names = only those centres (empty list = none)."""
        exam = cur_exam()
        tests = sorted({t for (t,) in db.session.query(Result.test_name).filter(Result.exam == exam).distinct() if t}, key=test_key)
        if not tests:
            return None
        ranked = {t for (t,) in db.session.query(Result.test_name).filter(Result.exam == exam, Result.air_rank.isnot(None)).distinct()}
        newest_ranked = next((t for t in reversed(tests) if t in ranked), tests[-1])     # default: newest test that has AIR ranks
        test = request.args.get("test") if request.args.get("test") in tests else newest_ranked
        here = [Result.exam == exam, Result.test_name == test]
        top10 = (Result.query.filter(*here, Result.air_rank.isnot(None)).order_by(Result.air_rank, Result.id).limit(10).all())
        q = Result.query.filter(*here, Result.center_rank.isnot(None), Result.center_rank <= 5, Result.center != "")
        if centre_scope != "all":
            names = [c.lower() for c in centre_scope]
            q = q.filter(func.lower(Result.center).in_(names)) if names else q.filter(false())   # none = no rows
        rows = q.order_by(Result.center, Result.center_rank, Result.id).all()
        centres = {}
        for r in rows:
            if len(centres.setdefault(r.center, [])) < 5:
                centres[r.center].append(r)
        return dict(test=test, tests=sorted(tests, key=nat_key), top10=top10, centres=centres,
                    appeared=Result.query.filter(*here).count())

    # ---------- entry point ----------
    # Staff-only site: the first page is the staff login; everything else needs a login.
    @app.route("/")
    def home():
        return redirect(url_for("centre") if current_user() else url_for("staff_login"))

    @app.route("/toppers")
    @staff_required()
    def toppers(u):
        scope = "all" if u.sees_all else u.center_list          # staff: own centres (admin: all)
        return render_template("toppers.html", u=u, tp=toppers_data(scope), own=(scope != "all"), mine=set(), show_tabs=True)

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        return redirect(url_for("home"))

    # ---------- staff ----------
    @app.route("/login", methods=["GET", "POST"])
    def staff_login():
        if request.method == "GET" and current_user():
            return redirect(url_for("centre"))
        if request.method == "POST":
            key = client_key("staff")
            if too_many(key):
                flash("Too many tries. Please wait 15 minutes and try again.", "err")
                return redirect(url_for("staff_login"))
            u = User.query.filter_by(email=request.form.get("email", "").strip().lower()).first()
            if u and u.active and check_password_hash(u.password_hash, request.form.get("password", "")):
                session.clear()
                session["uid"] = u.id
                return redirect(url_for("centre"))
            record_fail(key)
            flash("Wrong email or password", "err")
        return render_template("staff_login.html")

    def centre_ctx(u, paged=True, offset=0, limit=FIRST_ROWS):
        base = in_exam(scoped(u))
        heads = exam_layout(cur_exam())[0]
        tests = sorted({t for (t,) in base.with_entities(Result.test_name).distinct() if t},
                       key=test_key, reverse=True)
        tq = request.args.get("tq", "").strip()                                                         # search in the test names
        if tq:
            tests = [t for t in tests if tq.lower() in t.lower()]
        want = request.args.get("test")
        if want == "all" and tests:                              # "All SimTests": every test (or every test matching the search)
            test = "all"
        else:
            test = want if want in tests else (tests[0] if tests else "")                        # default: newest match
        shown_tests = tests                                                                      # tests the search leaves
        tests = sorted(tests, key=nat_key)                                                     # dropdown: alphabetical
        q = base.filter(Result.test_name.in_(shown_tests)) if test == "all" else base.filter(Result.test_name == test)
        variants = sorted({v for (v,) in q.with_entities(Result.variant).distinct() if v})
        centers = sorted({c for (c,) in q.with_entities(Result.center).distinct() if c})
        variant = request.args.get("variant") if request.args.get("variant") in variants else ""
        center = request.args.get("center") if request.args.get("center") in centers else ""
        if variant:
            q = q.filter(Result.variant == variant)
        if center:
            q = q.filter(Result.center == center)
        s = request.args.get("q", "").strip()
        if s:
            like = f"%{s.lower()}%"
            q = q.filter(func.lower(Result.name).like(like) | func.lower(Result.imspin).like(like))
        if test == "all":
            q = q.order_by(Result.center, Result.name, Result.imspin, Result.test_name, Result.id)
        else:
            q = q.order_by(Result.center, Result.center_rank, Result.air_rank, Result.id)
        total = q.count()
        rows = q.offset(offset).limit(limit).all() if paged else q.all()
        return dict(heads=heads, tests=tests, test=test, variants=variants, variant=variant, centers=centers,
                    center=center, s=s, tq=tq, rows=rows, total=total, shown=len(rows),
                    next_offset=offset + len(rows), remaining=max(0, total - offset - len(rows)) if paged else 0,
                    more=MORE_ROWS, show_center=len(centers) > 1)

    @app.route("/centre")
    @staff_required()
    def centre(u):
        return render_template("centre.html", u=u, updated=setting("last_updated", None), show_tabs=True, **centre_ctx(u))

    @app.route("/centre/more")
    @staff_required()
    def centre_more(u):
        """The next MORE_ROWS rows of the student list, as table rows (used by the 'View more' button)."""
        off = max(0, request.args.get("offset", 0, type=int))
        ctx = centre_ctx(u, offset=off, limit=MORE_ROWS)
        return jsonify(html=render_template("_centre_rows.html", **ctx), next=ctx["next_offset"],
                       remaining=ctx["remaining"], more=min(MORE_ROWS, ctx["remaining"]))

    def _safe(x):
        x = "" if x is None else str(x)
        return "'" + x if x[:1] in ("=", "+", "-", "@") else x

    @app.route("/centre.csv")
    @staff_required()
    def centre_csv(u):
        ctx = centre_ctx(u, paged=False)
        buf = io.StringIO()
        w = csv.writer(buf)
        head = ["Test", "Service Center Name", "Centre rank", "AIR", "Name", "IMS PIN", "Variant", "Overall Score"]
        w.writerow(head + [h["label"] + " Score" for h in ctx["heads"]])
        for r in ctx["rows"]:
            w.writerow([_safe(r.test_name), _safe(r.center), r.center_rank, r.air_rank, _safe(r.name), r.imspin,
                        _safe(r.variant), r.overall] + [r.sec(h["key"]) for h in ctx["heads"]])
        return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename=simtest-{cur_exam().replace(" ", "-")}-{date.today():%Y-%m-%d}.csv"})

    @app.route("/centre/student/<pin>")
    @staff_required()
    def centre_student(u, pin):
        rows = in_exam(scoped(u)).filter(func.upper(Result.imspin) == pin.upper()).all()
        if not rows:
            abort(404)
        return result_page(rows, staff=True)

    def _n(x):
        return int(x) if isinstance(x, float) and x.is_integer() else x

    @app.route("/centre/student-csv/<pin>")
    @staff_required()
    def centre_student_csv(u, pin):
        rows = in_exam(scoped(u)).filter(func.upper(Result.imspin) == pin.upper()).all()
        if not rows:
            abort(404)
        d = student_table(rows)
        buf = io.StringIO()
        w = csv.writer(buf)
        cols = [c for g in d["groups"] for c in g["cols"]]

        def val(x, c):
            k = c["kind"]
            return {"oatt": x.get("overall_att"), "total": x.get("total"), "overall": x.get("overall")}.get(k) if k in ("oatt", "total", "overall") \
                else x["secs"][c["key"]]["att" if k == "att" else "score"]
        w.writerow(d["flat_head"])
        for x in d["lines"]:
            if not x["done"]:
                w.writerow([_safe(x["test"]), "Not attempted"])
                continue
            w.writerow([_safe(x["test"]), x["air"]] + [_n(val(x, c)) for c in cols])
        if d["avg"]:
            r2 = lambda v: None if v is None else round(v, 2)
            w.writerow(["Average (attempted)", ""] + [r2(val(d["avg"], c)) for c in cols])
        person = max(rows, key=lambda r: (test_key(r.test_name), r.id))
        fname = re.sub(r"[^A-Za-z0-9_-]+", "-", person.imspin or "student")
        return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename=simtest-{fname}-{date.today():%Y-%m-%d}.csv"})

    # ---------- admin ----------
    @app.route("/admin/users")
    @staff_required(admin=True)
    def admin_users(u):
        centers = sorted({c for (c,) in db.session.query(Result.center).distinct() if c})
        return render_template("admin_users.html", u=u, users=User.query.order_by(User.email).all(), centers=centers)

    @app.route("/admin/users/save", methods=["POST"])
    @staff_required(admin=True)
    def admin_user_save(u):
        uid = request.form.get("id")
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        t = db.session.get(User, int(uid)) if uid else None
        if not t:
            if not email or len(pw) < 6:
                flash("Email and a password of at least 6 characters are required", "err")
                return redirect(url_for("admin_users"))
            if User.query.filter_by(email=email).first():
                flash("That email already exists", "err")
                return redirect(url_for("admin_users"))
            t = User(email=email)
            db.session.add(t)
        t.name = request.form.get("name", "").strip()
        t.centers = request.form.get("centers", "").strip()
        t.is_admin = bool(request.form.get("is_admin"))
        t.active = bool(request.form.get("active")) if uid else True
        if t.id == u.id:
            t.is_admin, t.active = True, True
        if pw:
            if len(pw) < 6:
                flash("Password must be at least 6 characters", "err")
                return redirect(url_for("admin_users"))
            t.password_hash = generate_password_hash(pw)
        db.session.commit()
        flash(f"Saved {t.email}", "ok")
        return redirect(url_for("admin_users"))

    @app.route("/admin/users/<int:uid>/delete", methods=["POST"])
    @staff_required(admin=True)
    def admin_user_delete(u, uid):
        t = db.session.get(User, uid)
        if t and t.id != u.id:
            db.session.delete(t)
            db.session.commit()
            flash(f"Deleted {t.email}", "ok")
        return redirect(url_for("admin_users"))

    @app.route("/admin/data")
    @staff_required(admin=True)
    def admin_data(u):
        summary = (db.session.query(Result.exam, Result.test_name, func.count(Result.id), func.count(func.distinct(Result.center)))
                   .group_by(Result.exam, Result.test_name).order_by(Result.exam, func.max(Result.id).desc()).all())
        return render_template("admin_data.html", u=u, summary=summary,
            students=db.session.query(func.count(func.distinct(Result.imspin))).scalar() or 0,
            updated=setting("last_updated", "never"), source=setting("last_source", "–"),
            gsheet=ingest.gsheet_configured(), exam_sheets=ingest.EXAM_SHEETS)

    def _run(loader, label):
        try:
            n, skipped = ingest.store(loader(), label)
            flash(f"Loaded {n} results from {label}." + (f" Skipped {skipped} rows without IMS PIN or test name." if skipped else ""), "ok")
            for note in ingest.NOTES:
                flash(note, "err")
        except Exception as e:
            db.session.rollback()
            flash(f"Import failed: {e}", "err")

    @app.route("/admin/data/upload", methods=["POST"])
    @staff_required(admin=True)
    def admin_upload(u):
        fl = request.files.get("file")
        if not fl or not fl.filename.lower().endswith((".xlsx", ".xlsm")):
            flash("Choose the .xlsx file", "err")
        else:
            _run(lambda: ingest.rows_from_xlsx(fl.stream), f"upload: {fl.filename}")
        return redirect(url_for("admin_data"))

    @app.route("/admin/data/sync", methods=["POST"])
    @staff_required(admin=True)
    def admin_sync(u):
        _run(ingest.rows_from_gsheet, "Google Sheet")
        return redirect(url_for("admin_data"))

    @app.route("/api/cron-sync")
    def cron_sync():
        secret = os.environ.get("CRON_SECRET")
        if not secret or request.headers.get("Authorization") != f"Bearer {secret}":
            abort(401)
        n, _ = ingest.store(ingest.rows_from_gsheet(), "Google Sheet (daily)")
        return {"ok": True, "results": n}

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=True, port=5000)
