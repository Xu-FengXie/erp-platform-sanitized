from __future__ import annotations

import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.importer import recompute_material_review_statuses
from app.models import Material


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return factory()


def material(code: str, category: str, name: str, review_status: str = "正常") -> Material:
    segment = code.rsplit(".", 1)[-1]
    return Material(
        code=code,
        name=name,
        spec=f"SPEC-{name}",
        category_prefix=category,
        serial_number=int(segment),
        serial_width=len(segment),
        normalized_name=name.casefold(),
        normalized_spec=f"spec-{name}".casefold(),
        normalized_brand="none",
        review_status=review_status,
    )


class SerialWidthReviewTests(unittest.TestCase):
    def test_mixed_widths_under_one_category_are_marked_for_maintenance(self):
        session = make_session()
        session.add_all(
            [
                material("1.ELC.2.3.10.001", "1.ELC.2.3.10", "A"),
                material("1.ELC.2.3.10.0002", "1.ELC.2.3.10", "B"),
                material("1.ELC.2.3.11.001", "1.ELC.2.3.11", "C"),
            ]
        )
        session.commit()

        recompute_material_review_statuses(session)

        rows = {item.code: item for item in session.query(Material).all()}
        for code in ("1.ELC.2.3.10.001", "1.ELC.2.3.10.0002"):
            self.assertEqual(rows[code].review_status, "待维护")
            self.assertIn("流水号位数异常", rows[code].review_note)
            self.assertIn("3位、4位", rows[code].review_note)
        self.assertEqual(rows["1.ELC.2.3.11.001"].review_status, "正常")

    def test_manual_mark_is_preserved_while_width_issue_is_recorded(self):
        session = make_session()
        marked = material("1.ELC.2.3.10.001", "1.ELC.2.3.10", "A", "已标记")
        marked.review_note = "人工关注"
        session.add_all(
            [
                marked,
                material("1.ELC.2.3.10.0002", "1.ELC.2.3.10", "B"),
            ]
        )
        session.commit()

        recompute_material_review_statuses(session)

        self.assertEqual(marked.review_status, "已标记")
        self.assertIn("人工关注", marked.review_note)
        self.assertIn("流水号位数异常", marked.review_note)

    def test_width_issue_mark_is_removed_after_data_is_corrected(self):
        session = make_session()
        first = material("1.ELC.2.3.10.001", "1.ELC.2.3.10", "A")
        second = material("1.ELC.2.3.10.0002", "1.ELC.2.3.10", "B")
        session.add_all([first, second])
        session.commit()
        recompute_material_review_statuses(session)

        second.serial_width = 3
        second.serial_number = 2
        recompute_material_review_statuses(session)

        self.assertEqual(first.review_status, "正常")
        self.assertEqual(second.review_status, "正常")
        self.assertNotIn("流水号位数异常", first.review_note)
        self.assertNotIn("流水号位数异常", second.review_note)


if __name__ == "__main__":
    unittest.main()
