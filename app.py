"""
CourtBoard — court display-board queue system (appointment-style).

Run:
    python app.py                          # SQLite (courtboard.db), port 5000
    DATABASE_URL=mysql+pymysql://user:pw@host/db python app.py

Write endpoints require header:  X-API-Key: <COURTBOARD_API_KEY>   (default "changeme")
Display endpoints are read-only and open (intended for LAN TVs).

API summary (full curl examples in README.md):

  Courts
    POST   /api/courts                     create / update a court (court_no, court_name, judges[])
    GET    /api/courts                     list courts

  Queue control
    POST   /api/queue/add                  add one case or a list of cases
    DELETE /api/queue/remove/<id>          soft-delete a case from the board
    PUT    /api/queue/reorder              reorder main queue (list of ids in new order)
    PUT    /api/queue/status/<id>          mark active / upcoming / completed / passed_over /
                                           adjourned / queued (re-queue)
    GET    /api/queue                      full state  ?court_no=..&date=YYYY-MM-DD

  Display
    GET    /api/display/<court_no>         compact JSON polled by the TV page every 1 s
    GET    /display/<court_no>             the TV page itself (1920x1080, kiosk-friendly)
"""
import os
from datetime import datetime, date

from flask import Flask, request, jsonify, render_template, abort

from models import (
    db, Court, QueueItem,
    QUEUED, UPCOMING, ACTIVE, COMPLETED, PASSED_OVER, ADJOURNED, DELETED,
    SETTABLE,
)

API_KEY = os.environ.get("COURTBOARD_API_KEY", "changeme")


def create_app():
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
        "DATABASE_URL", "sqlite:///courtboard.db"
    )
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True}
    app.config["JSON_SORT_KEYS"] = False
    db.init_app(app)
    with app.app_context():
        db.create_all()
    register_routes(app)
    return app


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def require_key():
    """Guard for write endpoints."""
    if request.headers.get("X-API-Key") != API_KEY:
        abort(jsonify_error("invalid or missing X-API-Key header", 401))


def jsonify_error(msg, code):
    resp = jsonify({"ok": False, "error": msg})
    resp.status_code = code
    return resp


def parse_date(s):
    """YYYY-MM-DD -> date; None/'' -> today; bad input -> None."""
    if not s:
        return date.today()
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def get_court_or_404(court_no):
    court = Court.query.filter_by(court_no=str(court_no)).first()
    if not court:
        abort(jsonify_error(f"court '{court_no}' not found — create it via POST /api/courts", 404))
    return court


def day_items(court, d):
    """All non-deleted items for a court/date."""
    return (QueueItem.query
            .filter_by(court_id=court.id, hearing_date=d)
            .filter(QueueItem.status != DELETED))


def board_state(court, d):
    """Assemble the full board state used by both /api/queue and /api/display."""
    items = day_items(court, d).all()

    active    = next((i for i in items if i.status == ACTIVE), None)
    upcoming  = next((i for i in items if i.status == UPCOMING), None)

    queued    = sorted([i for i in items if i.status == QUEUED],
                       key=lambda i: (i.position, i.item_no))
    passover  = sorted([i for i in items if i.status == PASSED_OVER],
                       key=lambda i: (i.passed_over_at or datetime.min, i.item_no))
    completed = sorted([i for i in items if i.status == COMPLETED],
                       key=lambda i: (i.completed_at or datetime.min))

    just_over = completed[-1] if completed else None

    # "next up": operator-pinned UPCOMING wins; else head of main queue;
    # else (main list exhausted) head of pass-over list.
    if upcoming:
        next_up, next_src = upcoming, "pinned"
    elif queued:
        next_up, next_src = queued[0], "queue"
    elif passover:
        next_up, next_src = passover[0], "passover"
    else:
        next_up, next_src = None, None

    return {
        "active": active, "just_over": just_over,
        "next_up": next_up, "next_src": next_src,
        "queued": queued, "passover": passover, "completed": completed,
        "adjourned": [i for i in items if i.status == ADJOURNED],
    }


# --------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------
def register_routes(app):

    # ---------------------------------------------------------- courts ----
    @app.post("/api/courts")
    def upsert_court():
        require_key()
        data = request.get_json(silent=True) or {}
        court_no = str(data.get("court_no") or "").strip()
        if not court_no:
            return jsonify_error("court_no is required", 400)

        court = Court.query.filter_by(court_no=court_no).first()
        created = court is None
        if created:
            court = Court(court_no=court_no)
            db.session.add(court)

        if "court_name" in data:
            court.court_name = str(data["court_name"]).strip()
        if "judges" in data:
            judges = data["judges"]
            if not isinstance(judges, list):
                return jsonify_error("judges must be a list of names", 400)
            import json as _json
            court.judges = _json.dumps([str(j).strip() for j in judges])
        if "is_active" in data:
            court.is_active = bool(data["is_active"])

        court.bump()
        db.session.commit()
        return jsonify({"ok": True, "created": created, "court": court.to_dict()}), (201 if created else 200)

    @app.get("/api/courts")
    def list_courts():
        return jsonify({"ok": True,
                        "courts": [c.to_dict() for c in Court.query.order_by(Court.court_no).all()]})

    # ------------------------------------------------------- queue: add ---
    @app.post("/api/queue/add")
    def queue_add():
        """
        Body: single object or {"cases":[...]} list. Each case:
          court_no*, case_type*, case_no*, case_year*,
          petitioner, respondent, pet_adv, res_adv, case_stage,
          item_no (optional -> auto max+1), date (optional -> today)
        """
        require_key()
        data = request.get_json(silent=True) or {}
        cases = data.get("cases") if isinstance(data.get("cases"), list) else [data]

        added, errors = [], []
        for idx, c in enumerate(cases):
            court_no = str(c.get("court_no") or "").strip()
            if not court_no:
                errors.append({"index": idx, "error": "court_no is required"}); continue
            court = Court.query.filter_by(court_no=court_no).first()
            if not court:
                errors.append({"index": idx, "error": f"court '{court_no}' not found"}); continue

            d = parse_date(c.get("date"))
            if d is None:
                errors.append({"index": idx, "error": "date must be YYYY-MM-DD"}); continue

            missing = [f for f in ("case_type", "case_no", "case_year") if not str(c.get(f) or "").strip()]
            if missing:
                errors.append({"index": idx, "error": f"missing: {', '.join(missing)}"}); continue

            item_no = c.get("item_no")
            if item_no is None:
                cur_max = db.session.query(db.func.max(QueueItem.item_no)).filter(
                    QueueItem.court_id == court.id, QueueItem.hearing_date == d).scalar()
                item_no = (cur_max or 0) + 1
            try:
                item_no = int(item_no)
            except (TypeError, ValueError):
                errors.append({"index": idx, "error": "item_no must be an integer"}); continue

            item = QueueItem(
                court_id=court.id, hearing_date=d,
                item_no=item_no, position=float(item_no),
                case_type=str(c["case_type"]).strip(),
                case_no=str(c["case_no"]).strip(),
                case_year=str(c["case_year"]).strip(),
                petitioner=str(c.get("petitioner") or "").strip(),
                respondent=str(c.get("respondent") or "").strip(),
                pet_adv=str(c.get("pet_adv") or "").strip(),
                res_adv=str(c.get("res_adv") or "").strip(),
                case_stage=str(c.get("case_stage") or "").strip(),
                status=QUEUED,
            )
            db.session.add(item)
            court.bump()
            added.append(item)

        db.session.commit()
        return jsonify({"ok": not errors, "added": [i.to_dict() for i in added], "errors": errors}), (200 if not errors else 207)

    # ---------------------------------------------------- queue: remove ---
    @app.delete("/api/queue/remove/<int:item_id>")
    def queue_remove(item_id):
        require_key()
        item = db.session.get(QueueItem, item_id)
        if not item or item.status == DELETED:
            return jsonify_error("item not found", 404)
        item.status = DELETED
        item.court.bump()
        db.session.commit()
        return jsonify({"ok": True, "removed": item.id})

    # --------------------------------------------------- queue: reorder ---
    @app.put("/api/queue/reorder")
    def queue_reorder():
        """
        Body: {court_no, date?, order:[item ids in the new main-queue order]}
        Only QUEUED items may be reordered. Ids omitted from `order`
        keep their relative order and are placed after the listed ones.
        """
        require_key()
        data = request.get_json(silent=True) or {}
        court = get_court_or_404(data.get("court_no"))
        d = parse_date(data.get("date"))
        if d is None:
            return jsonify_error("date must be YYYY-MM-DD", 400)
        order = data.get("order")
        if not isinstance(order, list) or not order:
            return jsonify_error("order must be a non-empty list of item ids", 400)

        queued = {i.id: i for i in day_items(court, d).filter_by(status=QUEUED).all()}
        bad = [i for i in order if i not in queued]
        if bad:
            return jsonify_error(f"ids not in this court/date's main queue: {bad}", 400)

        pos = 1.0
        for iid in order:
            queued[iid].position = pos; pos += 1
        # unlisted queued items follow, preserving their previous relative order
        rest = sorted((i for i in queued.values() if i.id not in set(order)),
                      key=lambda i: (i.position, i.item_no))
        for it in rest:
            it.position = pos; pos += 1

        court.bump()
        db.session.commit()
        state = board_state(court, d)
        return jsonify({"ok": True, "queue": [i.to_dict(full=False) for i in state["queued"]]})

    # ---------------------------------------------------- queue: status ---
    @app.put("/api/queue/status/<int:item_id>")
    def queue_status(item_id):
        """
        Body: {"status": "active|upcoming|completed|passed_over|adjourned|queued",
               "previous": "completed|passed_over|queued|adjourned"}   (optional)

        Rules enforced:
          * max one ACTIVE per court/date — activating a case moves the current
            active case to `previous` (default: completed).
          * max one UPCOMING per court/date — pinning a new one un-pins the old.
        """
        require_key()
        item = db.session.get(QueueItem, item_id)
        if not item or item.status == DELETED:
            return jsonify_error("item not found", 404)

        data = request.get_json(silent=True) or {}
        new = str(data.get("status") or "").strip().upper()
        if new not in SETTABLE:
            return jsonify_error(f"status must be one of: {sorted(s.lower() for s in SETTABLE)}", 400)

        court, d, now = item.court, item.hearing_date, datetime.now()
        demoted = None

        if new == ACTIVE:
            prev = str(data.get("previous") or "completed").strip().upper()
            if prev not in {COMPLETED, PASSED_OVER, QUEUED, ADJOURNED}:
                return jsonify_error("previous must be completed|passed_over|queued|adjourned", 400)
            cur = day_items(court, d).filter_by(status=ACTIVE).first()
            if cur and cur.id != item.id:
                cur.status = prev
                if prev == COMPLETED:   cur.completed_at = now
                if prev == PASSED_OVER: cur.passed_over_at = now
                demoted = cur
            item.status, item.called_at = ACTIVE, now

        elif new == UPCOMING:
            cur = day_items(court, d).filter_by(status=UPCOMING).first()
            if cur and cur.id != item.id:
                cur.status = QUEUED
                demoted = cur
            item.status = UPCOMING

        elif new == COMPLETED:
            item.status, item.completed_at = COMPLETED, now

        elif new == PASSED_OVER:
            item.status, item.passed_over_at = PASSED_OVER, now

        elif new == ADJOURNED:
            item.status = ADJOURNED

        elif new == QUEUED:            # re-queue (e.g. bring a pass-over back)
            item.status = QUEUED

        court.bump()
        db.session.commit()
        return jsonify({"ok": True,
                        "item": item.to_dict(),
                        "demoted": demoted.to_dict(full=False) if demoted else None})

    # ----------------------------------------------------- queue: show ----
    @app.get("/api/queue")
    def queue_show():
        court = get_court_or_404(request.args.get("court_no"))
        d = parse_date(request.args.get("date"))
        if d is None:
            return jsonify_error("date must be YYYY-MM-DD", 400)
        s = board_state(court, d)
        return jsonify({
            "ok": True,
            "court": court.to_dict(),
            "date": d.isoformat(),
            "active":    s["active"].to_dict() if s["active"] else None,
            "upcoming":  s["next_up"].to_dict() if s["next_up"] else None,
            "queue":     [i.to_dict() for i in s["queued"]],
            "passover":  [i.to_dict() for i in s["passover"]],
            "completed": [i.to_dict() for i in s["completed"]],
            "adjourned": [i.to_dict() for i in s["adjourned"]],
        })

    # -------------------------------------------------------- display -----
    @app.get("/api/display/<court_no>")
    def display_api(court_no):
        """Compact payload polled by the TV every second."""
        court = get_court_or_404(court_no)
        d = parse_date(request.args.get("date"))
        if d is None:
            return jsonify_error("date must be YYYY-MM-DD", 400)
        s = board_state(court, d)

        def slim(i):
            return i.to_dict(full=False) if i else None

        total = len(s["queued"]) + len(s["passover"]) + len(s["completed"]) \
              + len(s["adjourned"]) + (1 if s["active"] else 0) \
              + (1 if s["next_src"] == "pinned" else 0)

        payload = {
            "ok": True,
            "court": {"court_no": court.court_no, "court_name": court.court_name,
                      "judges": court.judge_list()},
            "date": d.isoformat(),
            "server_time": datetime.now().isoformat(timespec="seconds"),
            "version": court.version,
            "active":   slim(s["active"]),
            "just_over": slim(s["just_over"]),
            "next_up":  slim(s["next_up"]),
            "next_src": s["next_src"],
            "queue":    [i.to_dict(full=False) for i in s["queued"]],
            "passover": [i.to_dict(full=False) for i in s["passover"]],
            "counts": {"total": total, "completed": len(s["completed"]),
                       "remaining": len(s["queued"]) + len(s["passover"]),
                       "passover": len(s["passover"]),
                       "adjourned": len(s["adjourned"])},
        }
        if s["active"] and s["active"].called_at:
            payload["active"]["called_at"] = s["active"].called_at.isoformat(timespec="seconds")
        if s["just_over"]:
            payload["just_over"]["pet_adv"] = s["just_over"].pet_adv
            payload["just_over"]["res_adv"] = s["just_over"].res_adv
        if s["active"]:
            payload["active"]["pet_adv"] = s["active"].pet_adv
            payload["active"]["res_adv"] = s["active"].res_adv
        if s["next_up"]:
            payload["next_up"]["pet_adv"] = s["next_up"].pet_adv
            payload["next_up"]["res_adv"] = s["next_up"].res_adv

        resp = jsonify(payload)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/display/<court_no>")
    def display_page(court_no):
        court = get_court_or_404(court_no)
        return render_template("display.html", court=court)

    @app.get("/")
    def index():
        courts = Court.query.order_by(Court.court_no).all()
        links = "".join(
            f'<li><a href="/display/{c.court_no}">Court {c.court_no} — {c.court_name}</a></li>'
            for c in courts) or "<li>No courts yet — POST /api/courts</li>"
         
        return "<h3>CourtBoard Mainframe Core</h3>"
    

    # ====================================================================
    # MAINFRAME INTEGRATION: MODULAR MICRO-APIS FOR DECOUPLED SCREENS
    # ====================================================================

    @app.get("/api/mainframe/coram/<court_no>")
    def api_coram(court_no):
        court = get_court_or_404(court_no)
        return jsonify({"court_no": court.court_no, "court_name": court.court_name, "judges": court.judge_list(), "version": court.version})

    @app.get("/api/mainframe/ongoing/<court_no>")
    def api_ongoing(court_no):
        court = get_court_or_404(court_no)
        s = board_state(court, date.today())
        return jsonify({"active": s["active"].to_dict(full=True) if s["active"] else None})

    @app.get("/api/mainframe/pipeline/<court_no>")
    def api_pipeline(court_no):
        court = get_court_or_404(court_no)
        s = board_state(court, date.today())
        payload = {
            "next_up": s["next_up"].to_dict() if s["next_up"] else None,
            "queue": [i.to_dict(full=False) for i in s["queued"]],
            "passover": [i.to_dict(full=False) for i in s["passover"]],
            "completed": [i.to_dict(full=False) for i in s["completed"]]
        }
        
        # EXPLICIT DATA PURGE: Completely strip document keys out of the network packet
        for key in ["queue", "passover", "completed"]:
            for item in payload[key]:
                item.pop("briefcase", None)
                item.pop("documents", None)
                item.pop("protected_files", None)
                
        if payload["next_up"]:
            payload["next_up"].pop("briefcase", None)
            payload["next_up"].pop("documents", None)
            payload["next_up"].pop("protected_files", None)
            
        return jsonify(payload)
        

    # ----------------------------------------------------------------
    # ADMINISTRATIVE HUB FRONTEND ROUTING PATHWAYS
    # ----------------------------------------------------------------

    @app.route('/judge/<court_no>')
    def judge_page(court_no):
        return render_template('judge.html')

    @app.route('/clerk/<court_no>')
    def clerk_page(court_no):
        return render_template('clerk.html')

    @app.put("/api/queue/edit/<int:item_id>")
    def api_edit_case(item_id):
        from models import QueueItem, db  # Safe internal imports
        from flask import request, jsonify
        
        item = QueueItem.query.get_or_404(item_id)
        data = request.get_json() or {}
        
        if "case_no" in data:
            item.case_no = data["case_no"]
        if "petitioner" in data:
            item.petitioner = data["petitioner"]
        if "respondent" in data:
            item.respondent = data["respondent"]
            
        db.session.commit()
        return jsonify({"status": "success", "message": "Case data synchronized successfully"})
    @app.post("/api/queue/auto-advance/<court_no>")
    def api_auto_advance(court_no):
        from models import QueueItem, db # Safe internal imports
        from datetime import date
        
        court = get_court_or_404(court_no)
        s = board_state(court, date.today())
        
        # 1. Conclude the currently active case (if there is one)
        if s["active"]:
            s["active"].status = "COMPLETED"
            
        # 2. Promote the next upcoming case to the Judge's screen
        if s["next_up"]:
            s["next_up"].status = "ACTIVE"
        elif len(s["queued"]) > 0:
            # Fallback if there is no official "next up" tagged
            s["queued"][0].status = "ACTIVE"
            
        db.session.commit()
        return jsonify({"status": "success", "message": "Master session advanced"})
    @app.put("/api/queue/swap/<court_no>")
    def api_swap_items(court_no):
        from models import QueueItem, db
        from datetime import date
        from flask import request
        
        data = request.json
        item_a = QueueItem.query.filter_by(court_no=court_no, date=date.today(), item_no=data.get("a")).first()
        item_b = QueueItem.query.filter_by(court_no=court_no, date=date.today(), item_no=data.get("b")).first()
        
        if item_a and item_b:
            temp = item_a.item_no
            item_a.item_no = item_b.item_no
            item_b.item_no = temp
            db.session.commit()
            return jsonify({"status": "success", "message": "Cases interchanged successfully"})
            
        return jsonify({"status": "error", "message": "Items not found"}), 404
app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), threaded=True)
