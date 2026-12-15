from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

# key, full label, short label. Each section has a score (<key>), an optional maximum (<key>_total)
# and an optional questions-attempted count (<key>_att).
SECTIONS = [
    ("va", "Verbal Ability", "VA"),
    ("dilr", "Data Interpretation & Logical Reasoning", "DILR"),
    ("qa", "Quantitative Ability", "QA"),
    ("gk", "General Knowledge", "GK"),
    ("la", "LA", "LA"),
]


class User(db.Model):
    """Centre heads and admins."""
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    name = db.Column(db.String(120), default="")
    password_hash = db.Column(db.String(255), nullable=False)
    is_admin = db.Column(db.Boolean, default=False, nullable=False)
    # comma separated centre names this head may see. "*" = all centres
    centers = db.Column(db.Text, default="")
    active = db.Column(db.Boolean, default=True, nullable=False)

    @property
    def center_list(self):
        return [c.strip() for c in (self.centers or "").split(",") if c.strip()]

    @property
    def sees_all(self):
        return self.is_admin or "*" in self.center_list


class Result(db.Model):
    """One row per student per test (a row of one of the result tabs)."""
    __tablename__ = "results"
    __table_args__ = (db.UniqueConstraint("exam", "imspin", "test_id", name="uq_exam_pin_test"),)
    id = db.Column(db.Integer, primary_key=True)
    exam = db.Column(db.String(60), nullable=False, index=True, default="")     # "IPM BBA" / "IPM Indore" (= which tab the row came from)
    imspin = db.Column(db.String(40), nullable=False, index=True)
    test_id = db.Column(db.String(60), nullable=False)
    test_name = db.Column(db.String(160), index=True, default="")
    name = db.Column(db.String(200), default="")
    branch = db.Column(db.String(160), default="")
    variant = db.Column(db.String(200), default="")      # the student's course, e.g. "IPM Indore 2027"
    center = db.Column(db.String(160), index=True, default="")
    air_rank = db.Column(db.Integer)
    center_rank = db.Column(db.Integer)
    total_score = db.Column(db.Float)
    overall = db.Column(db.Float)
    overall_att = db.Column(db.Float)                    # overall questions attempted (optional)
    va = db.Column(db.Float); va_total = db.Column(db.Float); va_att = db.Column(db.Float)
    dilr = db.Column(db.Float); dilr_total = db.Column(db.Float); dilr_att = db.Column(db.Float)
    qa = db.Column(db.Float); qa_total = db.Column(db.Float); qa_att = db.Column(db.Float)
    gk = db.Column(db.Float); gk_total = db.Column(db.Float); gk_att = db.Column(db.Float)
    la = db.Column(db.Float); la_total = db.Column(db.Float); la_att = db.Column(db.Float)


class Meta(db.Model):
    __tablename__ = "meta"
    key = db.Column(db.String(60), primary_key=True)
    value = db.Column(db.Text, default="")


class LoginAttempt(db.Model):
    """Failed logins, used to slow down guessing."""
    __tablename__ = "login_attempts"
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(100), index=True)
    at = db.Column(db.DateTime, index=True)
