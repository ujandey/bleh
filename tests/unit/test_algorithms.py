from concurrent.futures import ThreadPoolExecutor

import fitz
import pytest

from app.database.session import SessionLocal, init_db
from app.models import AuditEvent
from app.services.audit.hashchain import record_event, verify_chain
from app.services.extraction.pdf import extract_pdf
from app.services.normalization.chainage import safe_parse_chainage
from app.services.normalization.units import to_canonical
from app.services.quantity.reconstruction import ReconstructionError, trapezoidal_volume
from app.services.revisions.compare import scope_drift
from app.services.validation.meci import Obs, meci, pair, qdi


@pytest.mark.parametrize("raw,metres", [("12+500",12500), ("Km 12+025",12025), ("unknown",None)])
def test_chainage(raw, metres):
    assert safe_parse_chainage(raw) == metres


def test_units_and_meci():
    assert to_canonical(0.12, "km") == (120, "m")
    assert to_canonical(120, "m") == (120, "m")
    a, b = Obs(120,.81,1), Obs(125,1,1)
    s, comparisons = meci([a,b], abs_tol=2)
    assert s == pytest.approx(2.25)
    assert comparisons[0].abs_diff == 5
    assert pair(a,b,5).within_tolerance
    assert qdi(0,0) == 0
    assert qdi(100,80) == .2


def test_quantity():
    calc = trapezoidal_volume([0,20,60], [4,8,12], area_uncertainty=.5)
    assert (calc.volume, calc.volume_low, calc.volume_high) == (520,490,550)
    assert calc.intervals == {20:1, 40:1}
    assert trapezoidal_volume([0,2], [0,0]).volume == 0
    for stations, areas in [([0,0],[5,1]), ([0,1],[5,-1]), ([0],[1]), ([0,2],[1])]:
        with pytest.raises(ReconstructionError):
            trapezoidal_volume(stations, areas)


def test_revision_exposure():
    drift = scope_drift({"a":(10,2)}, {"a":(15,2), "b":(3,4)}, 100)
    assert 10 in drift.values() and 12 in drift.values()
    assert .22 == pytest.approx(next(v for v in drift.values() if isinstance(v,float) and 0 < v < 1))


def test_rotated_pdf_and_ruled_table(tmp_path):
    target = tmp_path / "grid.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.set_rotation(90)
        for x in (50,130,210):
            page.draw_line((x,50),(x,110))
        for y in (50,80,110):
            page.draw_line((50,y),(210,y))
        for pt, text in [((56,65),"Item"),((136,65),"Volume"),((56,95),"Fill"),((136,95),"500")]:
            page.insert_text(pt,text)
        pdf.save(target)
    data = extract_pdf(target)
    assert data.pages[0].rotation == 90 and "500" in data.pages[0].text
    assert data.tables[0].rows == [["Item","Volume"],["Fill","500"]]


def test_scan_and_corrupt_pdf(tmp_path):
    from io import BytesIO
    from PIL import Image

    target = tmp_path / "scan.pdf"
    raster = BytesIO()
    Image.new("RGB",(40,40),"white").save(raster,format="PNG")
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_image((40,40,100,100), stream=raster.getvalue())
        pdf.save(target)
    content = extract_pdf(target, extract_tables=False)
    assert content.pages[0].is_scanned and "manual verification" in content.warnings[0]
    broken = tmp_path / "bad.pdf"
    broken.write_bytes(b"%PDF corrupted")
    with pytest.raises(ValueError, match="corrupt"):
        extract_pdf(broken)


def test_audit_transactions_and_tamper_detection():
    init_db()
    def write(index):
        with SessionLocal() as session:
            record_event(session,"TEST",{"i":index},commit=False)
            session.commit()
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(write, range(12)))
    with SessionLocal() as db:
        assert verify_chain(db)["valid"]
        ev = db.query(AuditEvent).order_by(AuditEvent.seq.desc()).first()
        ev.payload = {"altered":True}
        db.commit()
        assert not verify_chain(db)["valid"]
        ev.payload = original = {"i": next(i for i in range(12) if _matches(ev, i))}
        db.commit()
        assert original and verify_chain(db)["valid"]


def _matches(event, index):
    from app.services.audit.hashchain import canonical, chain_hash
    return chain_hash(event.prev_hash,canonical(event.event_type,event.actor,event.project_id,{"i":index},event.seq)) == event.hash
