import unittest

from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.main import BomHeaderUpdateRequest, bom_summaries, update_bom_header
from app.models import BomHeader, BomItem


class ManualCategoryTests(unittest.TestCase):
    def test_manual_category_overrides_code_and_can_be_changed_back(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            header = BomHeader(structure_code="2.TEST.001", version="001",
                               parent_name="Test module", is_current=True,
                               approval_status="待审批")
            session.add(header)
            session.flush()
            session.add(BomItem(bom_header_id=header.id, bom_code=header.structure_code,
                                parent_code=header.structure_code, child_code="MAT-1",
                                quantity="1", level="1"))
            session.commit()
            for category in ("finished", "module"):
                result = update_bom_header(session, header.id, BomHeaderUpdateRequest(bom_category=category))
                self.assertEqual(result["bom_category"], category)
                self.assertEqual(bom_summaries(session, include_pending=True)[0]["bom_category"], category)
        engine.dispose()

    def test_invalid_category_is_rejected(self):
        with self.assertRaises(ValidationError):
            BomHeaderUpdateRequest(bom_category="other")


if __name__ == "__main__":
    unittest.main()
