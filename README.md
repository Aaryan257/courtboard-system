# CourtBoard — Court Display Board & Queue API

## Features
- Live "now serving" display page that refreshes every second
- Case status lifecycle: queued, upcoming, active, completed, passed over, adjourned
- Server-side rules, e.g. one active case per court per day
- REST API with API-key-protected write endpoints
- SQLite by default, MySQL/MariaDB supported

## Tech stack
Python, Flask, SQLAlchemy, HTML/CSS

Appointment-style "now serving" system for courtrooms. Flask + SQLAlchemy backend,
polled by a read-only TV display page every 1 second.

```
├── app.py                # Flask app: all APIs + display routes
├── models.py             # Court, QueueItem, status lifecycle
├── seed.py               # sample data (2 courts, today's causelist)
├── templates/display.html# TV page (16:9, single window, kiosk-friendly)
└── requirements.txt
```

## Quick start

```bash
pip install -r requirements.txt
python seed.py            # optional: sample data
python app.py             # http://<host>:5000
```

* TV display:  `http://<host>:5000/display/01`   (point the TV browser here, full-screen)
* SQLite by default (`courtboard.db`). For MariaDB/MySQL:
  `DATABASE_URL="mysql+pymysql://user:pw@127.0.0.1/courtboard" python app.py`
  (also `pip install pymysql`)
* Write-API key: `COURTBOARD_API_KEY=yoursecret python app.py` (default `changeme`)

## Status lifecycle

```
QUEUED → UPCOMING → ACTIVE → COMPLETED
              \        \
               \        └→ PASSED_OVER   (separate list, retains item_no,
                \                          called after main list ends)
                 └──────── ADJOURNED / DELETED
```

Rules enforced server-side:
* **One ACTIVE per court/date.** Activating a case demotes the current active
  one to `previous` (default `completed`, or `passed_over` / `queued` / `adjourned`).
* **One UPCOMING per court/date** (operator "get ready" pin). If none is pinned,
  "next up" is computed: head of main queue, else head of pass-over list.
* Pass-over cases keep their item number and appear in a separate section
  below the main queue on the display.

---

## curl examples

`KEY` below = your API key. Base URL assumed `http://localhost:5000`.

### 1. Create / update a court

```bash
curl -X POST http://localhost:5000/api/courts \
  -H "Content-Type: application/json" -H "X-API-Key: changeme" \
  -d '{
    "court_no": "01",
    "court_name": "Court of the Hon'\''ble Chief Justice",
    "judges": ["HON'\''BLE THE CHIEF JUSTICE", "HON'\''BLE MR. JUSTICE SANJEEV NARULA"]
  }'
```

Same endpoint updates an existing court (match on `court_no`) — e.g. change the
bench for the day by posting a new `judges` list.

### 2. List courts

```bash
curl http://localhost:5000/api/courts
```

### 3. Add cases (single or bulk)

Single:

```bash
curl -X POST http://localhost:5000/api/queue/add \
  -H "Content-Type: application/json" -H "X-API-Key: changeme" \
  -d '{
    "court_no": "01",
    "item_no": 11,
    "case_type": "W.P.(C)", "case_no": "5100", "case_year": "2025",
    "petitioner": "Ram Singh", "respondent": "Union of India",
    "pet_adv": "Mr. A. Verma", "res_adv": "Mr. S. Gupta (CGSC)",
    "case_stage": "Admission",
    "date": "2026-07-04"
  }'
```

Bulk (load the day's causelist in one shot):

```bash
curl -X POST http://localhost:5000/api/queue/add \
  -H "Content-Type: application/json" -H "X-API-Key: changeme" \
  -d '{"cases":[
    {"court_no":"01","case_type":"LPA","case_no":"201","case_year":"2025",
     "petitioner":"A","respondent":"B","case_stage":"Admission"},
    {"court_no":"01","case_type":"CRL.M.C.","case_no":"77","case_year":"2025",
     "petitioner":"C","respondent":"State","case_stage":"Arguments"}
  ]}'
```

`item_no` omitted → auto-assigned (max+1). `date` omitted → today.

### 4. Show full queue state

```bash
curl "http://localhost:5000/api/queue?court_no=01&date=2026-07-04"
```

### 5. Mark a case ACTIVE (call it)

```bash
curl -X PUT http://localhost:5000/api/queue/status/3 \
  -H "Content-Type: application/json" -H "X-API-Key: changeme" \
  -d '{"status": "active"}'
```

Previous active case auto-completes. To pass it over instead:

```bash
curl -X PUT http://localhost:5000/api/queue/status/4 \
  -H "Content-Type: application/json" -H "X-API-Key: changeme" \
  -d '{"status": "active", "previous": "passed_over"}'
```

### 6. Pin a case as UPCOMING ("get ready")

```bash
curl -X PUT http://localhost:5000/api/queue/status/5 \
  -H "Content-Type: application/json" -H "X-API-Key: changeme" \
  -d '{"status": "upcoming"}'
```

### 7. Pass over / complete / adjourn / re-queue

```bash
curl -X PUT http://localhost:5000/api/queue/status/6 -H "Content-Type: application/json" \
  -H "X-API-Key: changeme" -d '{"status": "passed_over"}'

curl -X PUT http://localhost:5000/api/queue/status/6 -H "Content-Type: application/json" \
  -H "X-API-Key: changeme" -d '{"status": "completed"}'

curl -X PUT http://localhost:5000/api/queue/status/6 -H "Content-Type: application/json" \
  -H "X-API-Key: changeme" -d '{"status": "adjourned"}'

# bring a passed-over case back into the main queue:
curl -X PUT http://localhost:5000/api/queue/status/6 -H "Content-Type: application/json" \
  -H "X-API-Key: changeme" -d '{"status": "queued"}'
```

### 8. Reorder the main queue

```bash
curl -X PUT http://localhost:5000/api/queue/reorder \
  -H "Content-Type: application/json" -H "X-API-Key: changeme" \
  -d '{"court_no": "01", "order": [5, 2, 9]}'
```

Listed ids take positions 1..n; any queued ids you omit follow in their
existing relative order. Item numbers never change — only display order.

### 9. Remove a case

```bash
curl -X DELETE http://localhost:5000/api/queue/remove/7 -H "X-API-Key: changeme"
```

### 10. Display JSON (what the TV polls)

```bash
curl http://localhost:5000/api/display/01
```

Includes `server_time` (clock sync), `version` (change detection), `active`,
`just_over`, `next_up` (+ `next_src`: queue / passover / pinned), `queue`,
`passover`, `counts`.

---

## Display page behaviour

* Polls `/api/display/<court_no>` every **1 s**; re-renders only when `version` changes.
* **Liveness**: if no successful poll for >4 s, the LIVE badge turns to a red
  OFFLINE badge and a banner appears — a frozen board never silently pretends
  to be current. Recovers automatically.
* Clock is synced to `server_time` (TV clock drift doesn't matter).
* Single 16:9 window, no scrolling; queue auto-paginates (page flips every 8 s).
* Pass-over section rendered separately below the main list, oxblood-marked.

## Deployment notes (your stack)

* Behind nginx: plain `proxy_pass` is enough — polling only, **no WebSockets**,
  so it survives AccOPS WebVPN header stripping.
* Run under gunicorn for production: `gunicorn -w 2 -b 127.0.0.1:5000 app:app`.
* One app instance serves all courts; each TV just opens its own
  `/display/<court_no>` URL.
* Suggested next phase: Court Master control panel UI (same APIs), and a bulk
  importer that pulls the day's causelist from JFMS.
