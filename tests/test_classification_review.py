import unittest

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.classification_learning import matching_classification_experiences
from app.classification_review import (
    capture_classification_review,
    classification_review_summary,
    decide_classification_review,
)
from app.database import Base
from app.main import MaterialClassificationRequest, app
from app.models import (
    MaterialCategory,
    MaterialClassificationExperience,
    MaterialClassificationReview,
)


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)()


def classification_result(prefix="1.ELC.5.1", action="人工确认", percent=78):
    return {
        "recommended_category": {"prefix": prefix, "name": "压力传感器"},
        "confidence": {
            "level": "中" if percent < 90 else "高",
            "percent": percent,
            "score": 84.0 if percent < 90 else 122.0,
            "gap": 12.0 if percent < 90 else 35.0,
        },
        "decision": {"action": action, "auto_apply": action == "自动采用", "reason": "测试"},
        "hierarchy": {
            "complete": True,
            "recommended_prefix": prefix,
            "path": [{"prefix": "1"}, {"prefix": "1.ELC"}, {"prefix": prefix}],
        },
        "candidates": [
            {"category": {"prefix": prefix, "name": "压力传感器"}, "score": 84.0},
            {"category": {"prefix": "1.ELC.5.2", "name": "光电传感器"}, "score": 72.0},
        ],
        "search": {"network_status": "未联网（仅本地判断）", "evidence": []},
    }


class ClassificationReviewTests(unittest.TestCase):
    def test_review_and_rule_api_routes_are_registered(self):
        routes = {
            (route.path, method)
            for route in app.routes
            for method in (getattr(route, "methods", None) or set())
        }
        self.assertIn(("/api/classification-reviews", "GET"), routes)
        self.assertIn(("/api/classification-reviews/summary", "GET"), routes)
        self.assertIn(("/api/classification-reviews/{review_id}/decision", "POST"), routes)
        self.assertIn(("/api/classification-rules", "GET"), routes)
        self.assertIn(("/api/classification-rules/{category_prefix}", "PUT"), routes)

    def setUp(self):
        self.session = make_session()
        self.session.add_all([
            MaterialCategory(prefix="1", name="原材料", full_name="原材料", level=1),
            MaterialCategory(prefix="1.ELC", name="电气类", full_name="原材料_电气类", parent_prefix="1", level=2),
            MaterialCategory(prefix="1.ELC.5", name="传感器", full_name="原材料_电气类_传感器", parent_prefix="1.ELC", level=3),
            MaterialCategory(prefix="1.ELC.5.1", name="压力传感器", full_name="原材料_电气类_传感器_压力传感器", parent_prefix="1.ELC.5", level=4),
            MaterialCategory(prefix="1.ELC.5.2", name="光电传感器", full_name="原材料_电气类_传感器_光电传感器", parent_prefix="1.ELC.5", level=4),
        ])
        self.session.commit()
        self.payload = MaterialClassificationRequest(
            name="压力传感器",
            spec="PSE-001",
            product_name="Pressure sensor",
            brand="SMC",
            material_attr="外购",
            unit="个",
            online=False,
        )

    def tearDown(self):
        self.session.close()

    def test_capture_upserts_same_material_instead_of_duplicating_rows(self):
        first = capture_classification_review(self.session, self.payload, classification_result())
        second = capture_classification_review(self.session, self.payload, classification_result(percent=82))
        self.session.commit()

        rows = self.session.scalars(select(MaterialClassificationReview)).all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(first.id, second.id)
        self.assertEqual(rows[0].occurrence_count, 2)
        self.assertEqual(rows[0].status, "待审核")
        self.assertEqual(rows[0].confidence_percent, 82)

    def test_capture_waits_for_name_and_spec_before_adding_review(self):
        incomplete = self.payload.model_copy(update={"spec": ""})

        review = capture_classification_review(self.session, incomplete, classification_result())
        self.session.commit()

        self.assertIsNone(review)
        self.assertEqual(self.session.scalars(select(MaterialClassificationReview)).all(), [])

    def test_capture_collapses_progressive_edits_by_stable_name_and_spec(self):
        first_payload = self.payload.model_copy(update={"brand": "", "product_desc": ""})
        complete_payload = self.payload.model_copy(update={"brand": "SMC", "product_desc": "0-1MPa"})

        first = capture_classification_review(self.session, first_payload, classification_result())
        second = capture_classification_review(self.session, complete_payload, classification_result(percent=83))
        self.session.commit()

        rows = self.session.scalars(select(MaterialClassificationReview)).all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(first.id, second.id)
        self.assertEqual(rows[0].brand, "SMC")
        self.assertEqual(rows[0].occurrence_count, 2)

    def test_confirmed_review_creates_trusted_classification_experience(self):
        review = capture_classification_review(self.session, self.payload, classification_result())
        self.session.commit()

        decided = decide_classification_review(
            self.session,
            review,
            action="确认",
            final_category_prefix="1.ELC.5.1",
            reviewer="物料管理员",
            note="分类正确",
        )
        self.session.commit()

        experience = self.session.scalar(select(MaterialClassificationExperience))
        matches = matching_classification_experiences(self.session, self.payload)
        self.assertEqual(decided.status, "已确认")
        self.assertEqual(experience.review_status, "已确认")
        self.assertEqual(experience.category_prefix, "1.ELC.5.1")
        self.assertEqual(len(matches), 1)

    def test_corrected_review_uses_final_category_and_counts_correction(self):
        review = capture_classification_review(self.session, self.payload, classification_result())
        self.session.commit()

        decided = decide_classification_review(
            self.session,
            review,
            action="纠正",
            final_category_prefix="1.ELC.5.2",
            reviewer="物料管理员",
            note="实际为光电传感器",
        )
        self.session.commit()

        experience = self.session.scalar(select(MaterialClassificationExperience))
        self.assertEqual(decided.status, "已纠正")
        self.assertEqual(decided.final_category_prefix, "1.ELC.5.2")
        self.assertEqual(experience.category_prefix, "1.ELC.5.2")
        self.assertEqual(experience.correction_count, 1)

    def test_summary_marks_calibration_as_insufficient_below_twenty_reviews(self):
        review = capture_classification_review(
            self.session,
            self.payload,
            classification_result(action="自动采用", percent=96),
        )
        decide_classification_review(
            self.session,
            review,
            action="确认",
            final_category_prefix="1.ELC.5.1",
            reviewer="物料管理员",
        )
        self.session.commit()

        summary = classification_review_summary(self.session)

        self.assertEqual(summary["reviewed_count"], 1)
        self.assertEqual(summary["calibration"]["status"], "样本不足")
        self.assertEqual(summary["calibration"]["minimum_samples"], 20)


if __name__ == "__main__":
    unittest.main()
