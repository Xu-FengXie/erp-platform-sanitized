import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from openpyxl import Workbook, load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import DemandItem, DemandRequest, Material, Project, ApprovalHandoff
from app.demand_workflow import list_pending_demand_items
from app.approved_procurement import deliver, preview, prepare
from app.kingdee_purchase_request import TEMPLATE_HEADERS, build_export


class DirectProcurementTest(TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", future=True)
        Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine, future=True)()
        self.session.add_all([
            Project(project_code="P1", source_code="P1", project_name="Test project", full_name="Test project"),
            Material(code="1.TEST.001", name="Test", spec="A", category_prefix="1.TEST", normalized_name="test", normalized_spec="a", normalized_brand="", unit="个"),
            DemandRequest(id=1, flow_no="MR-TEST", idempotency_key="direct-test", project_no="P1", project_name="Test project", applicant_name="Test applicant", oa_no="OA1", status="待提单"),
            DemandItem(id=1, demand_id=1, trace_no="MR-TEST-L001", material_code="1.TEST.001", material_name="Test", unit="个", spec="A", requested_qty="5", approved_qty="0", purchase_qty="0", status="待提单", purpose="P1"),
        ])
        self.session.commit()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_direct_export_uses_requested_quantity(self):
        with TemporaryDirectory() as folder:
            template = Path(folder) / "template.xlsx"
            output = Path(folder) / "output.xlsx"
            book = Workbook(); book.active.append(TEMPLATE_HEADERS); book.save(template)
            with patch("app.kingdee_purchase_request.resolve_template", return_value=template), patch("app.kingdee_purchase_request.resolve_output", return_value=output):
                result = build_export(self.session, [1], [])
            self.assertEqual(result["count"], 1)
            self.assertEqual(str(load_workbook(output).active.cell(2, 9).value), "5")
        self.assertEqual(self.session.get(DemandItem, 1).decision_action, "")

    def test_direct_handoff_does_not_require_approval(self):
        rows = preview(self.session, [1], [])
        self.assertEqual(rows[0]["qty"], "5")
        self.assertEqual(rows[0]["project"], "Test project")
        self.assertEqual(rows[0]["platform"], "standard")
        prepare(self.session, [1], [])
        self.assertIsNotNone(self.session.get(ApprovalHandoff, "MR-TEST-L001"))
        self.assertEqual(self.session.get(DemandItem, 1).decision_action, "")

    def test_handoff_type_matches_effective_custom_classification(self):
        item = self.session.get(DemandItem, 1)
        master = self.session.get(Material, 1)
        for model, drawing_no, override, expected in [
            ("A", "", None, "standard"),
            ("DEMO-MECH-91-1042B", "", None, "processing"),
            ("A", "", "是", "processing"),
            ("A", "DEMO-MECH-91-1042B", "否", "standard"),
        ]:
            with self.subTest(model=model, drawing_no=drawing_no, override=override):
                item.spec = "A" if model != "A" else "DEMO-MECH-91-1042B"
                master.spec = model
                master.drawing_no = drawing_no
                item.is_custom_override = override
                self.session.flush()
                displayed = list_pending_demand_items(self.session)[0]["is_custom"]
                row = preview(self.session, [1], [])[0]
                self.assertEqual(row["platform"], expected)
                self.assertEqual(row["platform"], {"是": "processing", "否": "standard"}[displayed])

    def test_handoff_retry_keeps_original_type_and_sends_frozen_payload(self):
        item = self.session.get(DemandItem, 1)
        item.is_custom_override = "是"
        self.session.commit()
        rows = prepare(self.session, [1], [])
        self.assertEqual(rows[0]["platform"], "processing")
        item.is_custom_override = "否"
        self.session.commit()
        self.assertEqual(preview(self.session, [1], [])[0]["platform"], "processing")
        self.assertEqual(prepare(self.session, [1], []), rows)
        client = Mock()
        client.post.return_value = Mock(status_code=200, **{
            "json.return_value": {"results": [{"trace_no": item.trace_no, "status": "created", "uid": "QA-ID"}]},
        })
        self.assertEqual(deliver(self.session, rows, client, "https://example.test", "test")["sent"], 1)
        self.assertEqual(client.post.call_args.kwargs["json"]["records"][0]["platform"], "processing")

    def test_pending_list_includes_direct_requests(self):
        rows = list_pending_demand_items(self.session)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["applicant_name"], "Test applicant")

    def test_only_created_receipt_sets_local_initial_status(self):
        item = self.session.get(DemandItem, 1)
        item.procurement_progress = "待提单"
        rows = prepare(self.session, [1], [])
        client = Mock()
        for receipt_status, expected in (("existing", "待提单"), ("created", "未下单")):
            self.session.get(ApprovalHandoff, item.trace_no).state = "pending"
            self.session.commit()
            client.post.return_value = Mock(status_code=200, **{
                "json.return_value": {"results": [{"trace_no": item.trace_no, "status": receipt_status, "uid": "QA-ID"}]},
            })
            self.assertEqual(deliver(self.session, rows, client, "https://example.test", "test")["sent"], 1)
            self.assertEqual(item.procurement_progress, expected)
        self.assertEqual(item.status, "待提单")
        self.assertNotIn("status", json.loads(self.session.get(ApprovalHandoff, item.trace_no).payload))

    def test_rebound_sent_receipt_is_already_imported_and_not_sent_again(self):
        frozen = {**prepare(self.session, [1], [])[0]}
        receipt = self.session.get(ApprovalHandoff, frozen["trace_no"])
        receipt.state = "sent"
        receipt.remote_uid = "standard:original"
        self.session.get(DemandItem, 1).trace_no = "IMPORTED-TRACE"
        self.session.commit()

        self.assertEqual(preview(self.session, [], [1])[0]["handoff_state"], "sent")
        rows = prepare(self.session, [], [1])
        self.assertEqual(rows, [frozen])
        client = Mock()
        self.assertEqual(deliver(self.session, rows, client, "https://example.test", "test")["sent"], 1)
        client.post.assert_not_called()
        self.assertIsNone(self.session.get(ApprovalHandoff, "IMPORTED-TRACE"))
        self.assertEqual(json.loads(receipt.payload), frozen)
