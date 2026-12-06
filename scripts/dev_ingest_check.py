"""Developer check: ingest the (confidential, not committed) NH-753B sample set into a scratch DB and dump claims."""
import sys, time
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.database.session import init_db, SessionLocal
from app.models import Project, ExtractedClaim, Document
from app.services.ingestion.pipeline import register_document, process_document

base = Path(sys.argv[1])
skip = sys.argv[2].split(",") if len(sys.argv) > 2 else []
init_db(); db = SessionLocal()
p = Project(name="NH-753B dev check"); db.add(p); db.commit()
for f in sorted(x for x in base.rglob("*") if x.is_file()):
    if any(s and s in f.name for s in skip):
        continue
    t = time.time(); d, _ = register_document(db, p, f.name, path=f); d = process_document(db, d.id)
    print(f"{time.time()-t:6.1f}s {d.status} {f.name} {d.status_message or ''}", flush=True)
g = defaultdict(list)
for c in db.query(ExtractedClaim).all():
    g[(c.entity_key, c.parameter)].append(c)
docs = {d.id: d.filename[:22] for d in db.query(Document).all()}
for k in sorted(g):
    if k[0].startswith(("structure:", "project:epc", "existing:")) or k[1].startswith("cost."):
        continue
    print(k, [(docs[c.document_id], c.page_no, c.normalized_value) for c in g[k]][:9])
