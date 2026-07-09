r"""
CourtBoard — database models.

Two tables:
  Court      : one row per courtroom (multi-court from day one)
  QueueItem  : one row per listed case per hearing date

Status lifecycle for a QueueItem:

    QUEUED ──> UPCOMING ──> ACTIVE ──> COMPLETED
       ^            \          \
       |             \          +──> PASSED_OVER  (kept in a separate
       |              +────────/      pass-over list, called after the
       +──── (re-queue) ──────/       main list; retains its item_no)
                                \
                                 +──> ADJOURNED / DELETED (terminal)
"""
import json
from datetime import datetime, date

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

# ---------------------------------------------------------------- statuses
QUEUED      = "QUEUED"
UPCOMING    = "UPCOMING"      # operator-pinned "get ready" case (max one per court/date)
ACTIVE      = "ACTIVE"        # now being heard (max one per court/date)
COMPLETED   = "COMPLETED"
PASSED_OVER = "PASSED_OVER"   # separate list, called after main list ends
ADJOURNED   = "ADJOURNED"
DELETED     = "DELETED"       # soft delete

ALL_STATUSES = {QUEUED, UPCOMING, ACTIVE, COMPLETED, PASSED_OVER, ADJOURNED, DELETED}
# statuses an operator may set through the status API (lower-case accepted too)
SETTABLE = {QUEUED, UPCOMING, ACTIVE, COMPLETED, PASSED_OVER, ADJOURNED}


class Court(db.Model):
    __tablename__ = "courts"

    id         = db.Column(db.Integer, primary_key=True)
    court_no   = db.Column(db.String(20), unique=True, nullable=False, index=True)
    court_name = db.Column(db.String(200), nullable=False, default="")
    # JSON-encoded list of judge names (coram), in bench order
    judges     = db.Column(db.Text, nullable=False, default="[]")
    is_active  = db.Column(db.Boolean, nullable=False, default=True)
    # monotonically increasing counter bumped on ANY change affecting this
    # court's board — lets the display detect both change and liveness.
    version    = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.now,
                           onupdate=datetime.now)

    items = db.relationship("QueueItem", backref="court", lazy="dynamic")

    # -- helpers -----------------------------------------------------------
    def judge_list(self):
        try:
            return json.loads(self.judges or "[]")
        except (TypeError, ValueError):
            return []

    def bump(self):
        self.version = (self.version or 0) + 1
        self.updated_at = datetime.now()

    def to_dict(self):
        return {
            "id": self.id,
            "court_no": self.court_no,
            "court_name": self.court_name,
            "judges": self.judge_list(),
            "is_active": self.is_active,
            "version": self.version,
        }


class QueueItem(db.Model):
    __tablename__ = "queue_items"
    __table_args__ = (
        db.Index("ix_queue_court_date_status", "court_id", "hearing_date", "status"),
    )

    id           = db.Column(db.Integer, primary_key=True)
    court_id     = db.Column(db.Integer, db.ForeignKey("courts.id"), nullable=False)
    hearing_date = db.Column(db.Date, nullable=False, default=date.today, index=True)

    item_no      = db.Column(db.Integer, nullable=False)      # causelist serial — never changes
    position     = db.Column(db.Float,   nullable=False)      # sort key in main queue — reorderable

    case_type    = db.Column(db.String(40),  nullable=False)  # e.g. W.P.(C)
    case_no      = db.Column(db.String(40),  nullable=False)  # e.g. 4521
    case_year    = db.Column(db.String(8),   nullable=False)  # e.g. 2024
    petitioner   = db.Column(db.String(300), nullable=False, default="")
    respondent   = db.Column(db.String(300), nullable=False, default="")
    pet_adv      = db.Column(db.String(300), nullable=False, default="")  # petitioner's advocate(s)
    res_adv      = db.Column(db.String(300), nullable=False, default="")  # respondent's advocate(s)
    case_stage   = db.Column(db.String(120), nullable=False, default="")

    status       = db.Column(db.String(20), nullable=False, default=QUEUED, index=True)

    created_at     = db.Column(db.DateTime, nullable=False, default=datetime.now)
    called_at      = db.Column(db.DateTime)   # when last marked ACTIVE
    completed_at   = db.Column(db.DateTime)   # when marked COMPLETED
    passed_over_at = db.Column(db.DateTime)   # when marked PASSED_OVER (orders pass-over list)
    updated_at     = db.Column(db.DateTime, nullable=False, default=datetime.now,
                               onupdate=datetime.now)

    # -- helpers -----------------------------------------------------------
    @property
    def case_display(self):
        return f"{self.case_type} {self.case_no}/{self.case_year}"

    def to_dict(self, full=True):
        d = {
            "id": self.id,
            "item_no": self.item_no,
            "case": self.case_display,
            "case_type": self.case_type,
            "case_no": self.case_no,
            "case_year": self.case_year,
            "petitioner": self.petitioner,
            "respondent": self.respondent,
            "case_stage": self.case_stage,
            "status": self.status,
        }
        if full:
            d.update({
                "pet_adv": self.pet_adv,
                "res_adv": self.res_adv,
                "position": self.position,
                "hearing_date": self.hearing_date.isoformat(),
                "called_at": self.called_at.isoformat(timespec="seconds") if self.called_at else None,
                "completed_at": self.completed_at.isoformat(timespec="seconds") if self.completed_at else None,
                "passed_over_at": self.passed_over_at.isoformat(timespec="seconds") if self.passed_over_at else None,
            })
        return d
