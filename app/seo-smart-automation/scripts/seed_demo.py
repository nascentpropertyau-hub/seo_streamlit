"""Load clearly-marked DEMO data (is_demo = true) so you can see the dashboard working.
Demo rows are hidden on the dashboard unless 'Show demo data' is switched on, and
they never mix with live numbers unless you ask.

  python ../scripts/seed_demo.py            # add demo data  (run from the backend folder)
  python ../scripts/seed_demo.py --remove   # delete ALL demo data

No backlink websites are invented: the backlink_sites table is never touched.
"""
import random
import sys
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, ".")
from sqlalchemy import delete, select  # noqa: E402

from app.db.models import BacklinkSubmission, Client, Task, User, Website  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402

DEMO_CLIENTS = [("Demo Bakery Co", "demo-bakery.example"), ("Demo Dental Clinic", "demo-dental.example"),
                ("Demo Law Associates", "demo-law.example")]
random.seed(7)

with SessionLocal() as db:
    if "--remove" in sys.argv:
        db.execute(delete(Client).where(Client.is_demo.is_(True)))  # cascades to websites/backlinks/tasks
        db.commit()
        print("Demo data removed.")
        sys.exit()

    staff = db.scalars(select(User).where(User.is_active.is_(True))).all()
    if not staff:
        sys.exit("Create an admin first (scripts/create_admin.py)")
    now = datetime.now(timezone.utc)
    for name, domain in DEMO_CLIENTS:
        if db.scalar(select(Client).where(Client.name == name)):
            continue
        c = Client(name=name, is_demo=True)
        db.add(c)
        db.flush()
        w = Website(client_id=c.id, url=f"https://{domain}", normalized_domain=domain, is_demo=True,
                    niche="demo", industry="demo", country="IN")
        db.add(w)
        db.flush()
        for _ in range(random.randint(12, 25)):
            status = random.choices(
                ["pending", "in_progress", "submitted", "live", "failed", "rejected", "lost"],
                weights=[2, 2, 3, 8, 1, 1, 1])[0]
            db.add(BacklinkSubmission(client_id=c.id, website_id=w.id, status=status, is_demo=True,
                                      assigned_to=random.choice(staff).id, backlink_type="demo",
                                      verified_at=now if status in ("live", "lost") else None,
                                      created_at=now - timedelta(days=random.randint(0, 150))))
        for i in range(random.randint(5, 9)):
            st = random.choice(["pending", "in_progress", "completed", "completed", "failed"])
            db.add(Task(title=f"Demo task {i + 1} for {name}", client_id=c.id, status=st, is_demo=True,
                        assigned_to=random.choice(staff).id,
                        deadline=date.today() + timedelta(days=random.randint(-6, 14)),
                        created_at=now - timedelta(days=random.randint(0, 20))))
    db.commit()
    print("Demo data added (marked is_demo = true).")
