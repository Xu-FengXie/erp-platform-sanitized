import unittest
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.main import (
    DuplicateReviewRequest,
    build_duplicate_groups,
    duplicate_count,
    duplicate_identity_count,
    material_duplicates,
    save_duplicate_review,
)
from app.importer import recompute_material_review_statuses
from app.models import DuplicateReview, Material
from app.main import MaterialSuggestRequest


class DuplicateMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def add_material(self, code, name, spec, brand="", status="使用中"):
        material = Material(
            code=code,
            name=name,
            spec=spec,
            brand=brand,
            material_attr="外购",
            category_prefix="1.MEC.1",
            normalized_name=name.casefold(),
            normalized_spec=spec.casefold(),
            normalized_brand=brand.casefold(),
            material_status=status,
        )
        self.session.add(material)
        self.session.commit()
        return material

    def test_disabled_material_is_excluded_from_duplicate_groups_and_suggestions(self):
        self.add_material("M-001", "支架", "PP-001")
        self.add_material("M-002", "支架", "PP-001", status="已禁用")

        self.assertEqual(duplicate_count(self.session, Material.normalized_spec), 0)
        self.assertEqual(duplicate_identity_count(self.session), 0)
        self.assertEqual(build_duplicate_groups(self.session, "spec", None), [])
        duplicates = material_duplicates(
            self.session,
            MaterialSuggestRequest(name="新支架", spec="PP-001"),
        )
        self.assertEqual([row["code"] for row in duplicates["spec"]], ["M-001"])

    def test_manual_resolution_hides_duplicate_group_and_suggestions(self):
        self.add_material("M-001", "支架A", "PP-002")
        self.add_material("M-002", "支架B", "PP-002")

        self.assertEqual(len(build_duplicate_groups(self.session, "spec", None)), 1)
        result = save_duplicate_review(
            DuplicateReviewRequest(group_type="spec", group_key="pp-002", status="已修正", note="描述不同，人工确认"),
            self.session,
        )

        self.assertEqual(result["status"], "已修正")
        self.assertEqual(result["affected_materials"], 2)
        self.assertEqual(build_duplicate_groups(self.session, "spec", None), [])
        self.assertEqual(duplicate_count(self.session, Material.normalized_spec), 0)
        self.assertEqual(
            material_duplicates(self.session, MaterialSuggestRequest(name="新支架", spec="PP-002"))["spec"],
            [],
        )

    def test_confirmed_duplicate_remains_visible_for_follow_up(self):
        self.add_material("M-001", "支架A", "PP-003")
        self.add_material("M-002", "支架B", "PP-003")

        save_duplicate_review(
            DuplicateReviewRequest(group_type="spec", group_key="pp-003", status="已确认重复"),
            self.session,
        )

        groups = build_duplicate_groups(self.session, "spec", None)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["group_key"], "pp-003")

    def test_review_recompute_ignores_disabled_materials_and_suppressed_groups(self):
        self.add_material("M-001", "支架A", "PP-004")
        self.add_material("M-002", "支架B", "PP-004", status="已禁用")
        recompute_material_review_statuses(self.session)
        active = self.session.query(Material).filter_by(code="M-001").one()
        self.assertEqual(active.review_status, "正常")

        self.add_material("M-003", "支架C", "PP-004")
        self.session.add(DuplicateReview(group_type="spec", group_key="pp-004", status="已修正"))
        self.session.commit()
        recompute_material_review_statuses(self.session)
        self.assertEqual(self.session.query(Material).filter_by(code="M-001").one().review_status, "正常")

    def test_duplicate_maintenance_button_is_explicit(self):
        app_js = Path(__file__).parents[1] / "app" / "static" / "app.js"
        source = app_js.read_text(encoding="utf-8")
        self.assertIn("确认维护", source)
        self.assertNotIn('data-dup-save="${index}"]}>标记', source)


if __name__ == "__main__":
    unittest.main()
