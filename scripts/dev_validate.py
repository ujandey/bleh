"""Developer check: run validation on the scratch DB and print findings."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.database.session import SessionLocal
from app.models import Finding, Project
from app.services.validation.engine import run_validation
db = SessionLocal()
p = db.query(Project).first()
run = run_validation(db, p.id)
import json
print(json.dumps(run.stats, indent=1, default=str)[:3000])
for f in db.query(Finding).filter(Finding.is_active == True).order_by(Finding.code).all():
    print(f"{f.code} {f.severity:9} {f.finding_class[:12]:12} {f.check_key[:40]:40} | {f.title[:110]}")
