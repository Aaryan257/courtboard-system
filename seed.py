"""Seed sample data: two courts + today's causelist. Run: python seed.py"""
import json
from datetime import date
from app import create_app
from models import db, Court, QueueItem, QUEUED

SAMPLE = [
    dict(item_no=1,  case_type="W.P.(C)",    case_no="4521",  case_year="2024",
         petitioner="Rakesh Kumar Sharma", respondent="Union of India & Ors.",
         pet_adv="Mr. A. Verma", res_adv="Mr. S. Gupta (CGSC)", case_stage="Admission"),
    dict(item_no=2,  case_type="CRL.M.C.",   case_no="1187",  case_year="2025",
         petitioner="Sunita Devi", respondent="State (NCT of Delhi)",
         pet_adv="Ms. P. Nair", res_adv="APP for State", case_stage="Arguments"),
    dict(item_no=3,  case_type="FAO(OS)",    case_no="88",    case_year="2023",
         petitioner="M/s Trident Buildwell Pvt. Ltd.", respondent="DDA",
         pet_adv="Mr. K. Malhotra, Sr. Adv.", res_adv="Ms. R. Chandra", case_stage="Final Hearing"),
    dict(item_no=4,  case_type="W.P.(CRL)",  case_no="672",   case_year="2025",
         petitioner="Mohd. Irfan", respondent="Commissioner of Police & Anr.",
         pet_adv="Mr. T. Ahmed", res_adv="Mr. V. Singh (ASC)", case_stage="Notice"),
    dict(item_no=5,  case_type="CS(COMM)",   case_no="311",   case_year="2024",
         petitioner="Zenith Pharma Ltd.", respondent="Medicorp India Pvt. Ltd.",
         pet_adv="Ms. D. Kapoor", res_adv="Mr. H. Bhatia", case_stage="Case Management"),
    dict(item_no=6,  case_type="MAT.APP.",   case_no="45",    case_year="2025",
         petitioner="Anjali Mehra", respondent="Vikram Mehra",
         pet_adv="Ms. S. Bedi", res_adv="Mr. N. Chopra", case_stage="Directions"),
    dict(item_no=7,  case_type="W.P.(C)",    case_no="9902",  case_year="2023",
         petitioner="Delhi Teachers Assn.", respondent="GNCTD & Ors.",
         pet_adv="Mr. R. Iyer", res_adv="Standing Counsel, GNCTD", case_stage="Rejoinder"),
    dict(item_no=8,  case_type="BAIL APPLN.",case_no="2210",  case_year="2025",
         petitioner="Suresh Chand", respondent="State (NCT of Delhi)",
         pet_adv="Mr. J. Khanna", res_adv="APP for State", case_stage="Arguments"),
    dict(item_no=9,  case_type="LPA",        case_no="156",   case_year="2024",
         petitioner="Nagar Nigam Karamchari Sangh", respondent="MCD",
         pet_adv="Ms. A. Qureshi", res_adv="Mr. P. Aggarwal", case_stage="Admission"),
    dict(item_no=10, case_type="CONT.CAS(C)",case_no="509",   case_year="2025",
         petitioner="Geeta Rani", respondent="Secretary, DUSIB",
         pet_adv="Mr. M. Farooqui", res_adv="Mr. L. Yadav", case_stage="Compliance"),
]

app = create_app()
with app.app_context():
    db.drop_all(); db.create_all()

    c1 = Court(court_no="01", court_name="Court of the Hon'ble Chief Justice",
               judges=json.dumps(["HON'BLE THE CHIEF JUSTICE",
                                  "HON'BLE MR. JUSTICE SANJEEV NARULA"]))
    c2 = Court(court_no="14", court_name="Single Bench — Civil Writ",
               judges=json.dumps(["HON'BLE MS. JUSTICE PRATIBHA M. SINGH"]))
    db.session.add_all([c1, c2]); db.session.flush()

    for s in SAMPLE:
        db.session.add(QueueItem(court_id=c1.id, hearing_date=date.today(),
                                 position=float(s["item_no"]), status=QUEUED, **s))
    # a couple of cases in court 14 too
    for s in SAMPLE[:3]:
        s2 = dict(s); s2["case_no"] = str(int(s["case_no"]) + 7000)
        db.session.add(QueueItem(court_id=c2.id, hearing_date=date.today(),
                                 position=float(s2["item_no"]), status=QUEUED, **s2))
    c1.bump(); c2.bump()
    db.session.commit()
    print("Seeded courts 01 and 14 with today's causelist.")
