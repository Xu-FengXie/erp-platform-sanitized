import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.database import Base
from app.material_batch_checks import duplicate_spec_groups, require_unique_new_specs
from app.main import (
    BatchMaterialRequest, BatchMaterialSuggestRequest, MaterialSuggestRequest, SuggestedPurchaseExportRequest,
    batch_create_materials, bulk_decide_new_material_summary, NewMaterialSummaryBulkDecisionRequest,
    export_suggested_materials_purchase_template, suggest_materials_batch,
    export_approved_kingdee_material_file, list_new_material_summary,
)
from app.demand_workflow import create_demand_request
from app.models import DemandRequest, Material, MaterialCategory, NewMaterialSummary, Project


class BatchSpecDuplicateTests(unittest.TestCase):
    def test_normalized_duplicates_keep_original_row_numbers(self):
        groups = duplicate_spec_groups([(2, " ＤＥＭＯ-ＭＥＣＨ-001\u200b "), (5, "demo-mech-001\r\n")])
        self.assertEqual(groups[0]["rows"], [2, 5])
        self.assertIn("第 2、5 行", groups[0]["message"])

    def test_empty_placeholders_and_distinct_model_punctuation_are_not_duplicates(self):
        values = ["", "无", " 无 ", "N/A", "n/a", "A-1", "A1", "A/1", "A.1", "1.0", "1"]
        self.assertEqual(duplicate_spec_groups(list(enumerate(values, 1))), [])

    def test_different_names_and_brands_do_not_hide_duplicate_models(self):
        with self.assertRaisesRegex(ValueError, "第 1、3 行"):
            require_unique_new_specs([(1, "ABC-1"), (3, "abc-1")])

    def test_suggestions_block_all_duplicate_rows_before_classification(self):
        payload = BatchMaterialSuggestRequest(items=[
            MaterialSuggestRequest(name="支架", spec="ABC-1"),
            MaterialSuggestRequest(name="盖板", spec="abc-1", brand="另一品牌"),
            MaterialSuggestRequest(name="外壳", spec="ABC-2"),
        ])
        with patch("app.main.material_suggestion_data", return_value={"status": "可用", "suggested_code": ""}) as suggest:
            result = suggest_materials_batch(payload, None)
        self.assertEqual(suggest.call_count, 1)
        for row in result["results"][:2]:
            self.assertEqual(row["status"], "批内重复")
            self.assertEqual(row["suggested_code"], "")
            self.assertFalse(row["risk_assessment"]["allow_create"])
            self.assertEqual(row["batch_duplicate"]["rows"], [1, 2])

    def test_demand_server_rejects_duplicate_new_specs_before_writing(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            with self.assertRaisesRegex(ValueError, "规格型号重复"):
                create_demand_request(session, {
                    "applicant_name": "测试", "items": [
                        {"is_new_material": True, "spec": "A-1", "quantity": "1"},
                        {"is_new_material": True, "spec": "a-1", "quantity": "1"},
                    ],
                }, idempotency_key="duplicate-new")
            self.assertEqual(list(session.scalars(select(DemandRequest))), [])
        engine.dispose()

    def test_new_demand_rejects_active_master_model_but_ignores_inactive(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            session.add(Project(project_code="QA", project_name="测试项目", status="进行中"))
            session.add(Material(code="QA-1", name="测试", spec="ＡＢＣ-1", material_status="使用中",
                category_prefix="QA", normalized_name="测试", normalized_spec="abc1", normalized_brand=""))
            session.commit()
            payload = {"applicant_name": "测试", "project_no": "QA",
                       "items": [{"is_new_material": True, "spec": "abc - 1", "quantity": "1"}]}
            with self.assertRaisesRegex(ValueError, "QA-1"):
                create_demand_request(session, payload, idempotency_key="master-spec-check")
            session.rollback()
            session.scalar(select(Material)).material_status = "未使用"
            session.commit()
            self.assertTrue(create_demand_request(session, payload, idempotency_key="master-spec-check")["created"])
        engine.dispose()

    def test_share_export_cannot_bypass_check_with_allow_incomplete(self):
        payload = SuggestedPurchaseExportRequest(items=[
            {"code": "", "spec": "A-1", "new_code_flag": "是"},
            {"code": "", "spec": "a-1", "new_code_flag": "是"},
        ], allow_incomplete=True)
        with self.assertRaises(HTTPException) as error:
            export_suggested_materials_purchase_template(payload, None)
        self.assertEqual(error.exception.status_code, 400)
        self.assertIn("规格型号重复", error.exception.detail)

    def test_force_batch_creation_still_blocks_duplicate_models(self):
        payload = BatchMaterialRequest(items=[
            {"category_prefix": "1.MEC.1.01", "name": "支架", "spec": "A-1"},
            {"category_prefix": "1.MEC.2.01", "name": "盖板", "spec": "a-1"},
        ], force=True)
        with patch("app.main.translate_material_items") as translate:
            with self.assertRaises(HTTPException) as error:
                batch_create_materials(payload, None)
            self.assertEqual(error.exception.status_code, 400)
            translate.assert_not_called()

    def test_existing_requisition_repeats_are_allowed_and_unknown_codes_are_new(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            session.add(Project(project_code="QA", project_name="测试项目", status="进行中"))
            session.add(Material(code="1.MEC.1.01.001", name="测试", spec="A-1",
                category_prefix="1.MEC.1.01", normalized_name="测试", normalized_spec="a-1", normalized_brand=""))
            session.commit()
            common = {"material_code": "1.MEC.1.01.001", "spec": "A-1", "quantity": "1"}
            receipt = create_demand_request(session, {
                "applicant_name": "测试", "project_no": "QA", "items": [common, common.copy()],
            }, idempotency_key="existing-repeat")
            self.assertTrue(receipt["created"])
            unknown = {**common, "material_code": "1.MEC.1.01.999"}
            with self.assertRaisesRegex(ValueError, "规格型号重复"):
                create_demand_request(session, {
                    "applicant_name": "测试", "project_no": "QA", "items": [unknown, unknown.copy()],
                }, idempotency_key="unknown-code-repeat")
        engine.dispose()

    def test_approved_export_rejects_duplicate_models_before_writing_file(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            session.add(MaterialCategory(prefix="1.MEC.1.01", name="测试分类", level=4))
            rows = [NewMaterialSummary(source_fingerprint=f"test-{i}", material_name=f"测试{i}",
                spec=spec, suggested_code=f"1.MEC.1.01.00{i}", approval_status="已批准")
                for i, spec in enumerate(["A-1", "a-1"], 1)]
            session.add_all(rows)
            session.commit()
            with patch("app.main.write_kingdee_material_xls") as write:
                with self.assertRaisesRegex(ValueError, "规格型号重复"):
                    export_approved_kingdee_material_file(session, {}, [row.id for row in rows])
                write.assert_not_called()
        engine.dispose()

    def test_main_summary_warns_and_blocks_active_master_duplicate_before_export(self):
        engine = create_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            category = "1.MEC.1.01"
            pending = NewMaterialSummary(source_fingerprint="pending-main", material_name="另一物料",
                spec=" ＤＥＭＯ-ＭＥＣＨ-01-1076Ａ ", suggested_code=f"{category}.002", approval_status="待新增")
            master = Material(code=f"{category}.001", name="原有物料", spec="DEMO-MECH-91-2076A",
                category_prefix=category, normalized_name="原有物料", normalized_spec="demo-mech-91-2076a", normalized_brand="")
            session.add_all([MaterialCategory(prefix=category, name="测试分类", level=4), pending, master])
            session.commit()
            rows = list_new_material_summary(session, compact=True)
            self.assertEqual(rows[0]["spec_risk"]["codes"], [master.code])
            with patch("app.main.write_kingdee_material_xls") as write:
                with self.assertRaisesRegex(ValueError, "规格型号已存在.*1.MEC.1.01.001"):
                    export_approved_kingdee_material_file(session, {}, [pending.id])
                write.assert_not_called()
            master.material_status = "未使用"
            session.commit()
            self.assertIsNone(list_new_material_summary(session, compact=True)[0]["spec_risk"])

    def test_archive_warns_about_other_codes_and_not_about_its_own_code(self):
        engine = create_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            codes = ("1.MEC.1.01.001", "1.MEC.1.01.002")
            for index, code in enumerate(codes):
                session.add(Material(code=code, name=f"测试{index}", spec="A-1", unit="个",
                    category_prefix="1.MEC.1.01", normalized_name=f"测试{index}", normalized_spec="a-1", normalized_brand=""))
                session.add(NewMaterialSummary(source_fingerprint=f"archive-{index}", suggested_code=code,
                    material_name=f"测试{index}", spec="A-1", approval_status="已新增"))
            session.commit()
            rows = {row["suggested_code"]: row for row in list_new_material_summary(session, compact=True)}
            for code, other in (codes, codes[::-1]):
                self.assertEqual(rows[code]["spec_risk"]["codes"], [other])

    def test_bulk_approval_checks_duplicate_specs_before_any_decision(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            rows = [NewMaterialSummary(source_fingerprint=f"pending-{i}", material_name=f"测试{i}",
                spec=spec, approval_status="待审批") for i, spec in enumerate(["A-1", "a-1"], 1)]
            session.add_all(rows)
            session.commit()
            payload = NewMaterialSummaryBulkDecisionRequest(items=[{"summary_id": row.id} for row in rows])
            with patch("app.main.decide_new_material_summary") as decide:
                with self.assertRaisesRegex(ValueError, "规格型号重复"):
                    bulk_decide_new_material_summary(session, payload)
                decide.assert_not_called()
            self.assertTrue(all(row.approval_status == "待审批" for row in rows))
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
