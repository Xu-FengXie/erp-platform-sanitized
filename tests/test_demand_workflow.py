import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.database import Base, configure_sqlite_connection
from app.coding import clean_text
from app.demand_workflow import (
    assign_demand_final_code,
    create_demand_request,
    decide_demand_item,
    decide_demand_request,
    list_demand_requests,
    synchronize_demand_material_items,
    track_demand_request,
    convert_approved_demands,
)
from app.models import (
    DemandDocumentLink,
    DemandEvent,
    DemandItem,
    DemandRequest,
    DemandSupplySnapshot,
    Material,
    Project,
    PurchaseRequisition,
    PurchaseRequisitionItem,
)


def make_session():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)()


def material(code="1.ELC.1.01.001", *, stock="10", allocated="2", transit="3", pending="2", safety="1"):
    return Material(
        code=code,
        name="测试物料",
        spec="SPEC-1",
        brand="测试品牌",
        product_desc="测试描述",
        product_name="Test material",
        brand_en="Test brand",
        product_desc_en="Test description",
        material_attr="外购",
        unit="个",
        material_status="使用中",
        requested_qty="0",
        in_transit_qty=transit,
        pending_inbound_qty=pending,
        stock_qty=stock,
        allocated_qty=allocated,
        moq_qty="1",
        safety_stock_qty=safety,
        category_prefix="1.ELC.1.01",
        category_full_name="测试分类",
        normalized_name="测试物料",
        normalized_spec="spec1",
        normalized_brand="测试品牌",
    )


def request_payload(*, code="1.ELC.1.01.001", quantity="5", is_new=False):
    return {
        "applicant_name": "张三",
        "department": "生产部",
        "contact": "example-contact-01",
        "project_no": "P-001",
        "project_name": "示例项目甲",
        "required_date": "2026-08-15",
        "purpose": "装机",
        "remark": "无",
        "items": [
            {
                "material_code": code,
                "material_name": "测试物料" if not is_new else "新增测试物料",
                "spec": "SPEC-1" if not is_new else "NEW-SPEC",
                "brand": "测试品牌",
                "product_desc": "测试描述",
                "product_name": "Test material",
                "brand_en": "Test brand",
                "product_desc_en": "Test description",
                "material_attr": "外购",
                "unit": "个",
                "quantity": quantity,
                "required_date": "2026-08-15",
                "purpose": "装机",
                "remark": "无",
                "is_new_material": is_new,
            }
        ],
    }


class DemandWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.session.add(Project(project_code="P-001", project_name="示例项目甲", status="进行中"))
        self.session.add(material())
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_clean_text_discards_invisible_and_quoted_empty_values(self):
        self.assertEqual(clean_text("\ufeff\u200b\u00a0 '' \u3000"), "")
        self.assertEqual(clean_text("  精密 安装座  "), "精密 安装座")

    def test_demand_submission_does_not_persist_pasted_empty_markers(self):
        payload = request_payload(is_new=True)
        payload["items"][0].update({
            "material_code": "\ufeff 1.ELC.1.01.待编码 \u200b",
            "material_name": "\u00a0 新增测试物料 \u3000",
            "spec": "''",
            "product_desc": "\"\"",
            "brand": "\u200b\u00a0''\u00a0",
            "brand_en": "\ufeff '' \u200b",
        })

        receipt = create_demand_request(
            self.session,
            payload,
            idempotency_key="paste-empty-marker-001",
        )
        item = self.session.query(DemandItem).filter_by(demand_id=receipt["id"]).one()

        self.assertEqual(item.original_material_code, "1.ELC.1.01.待编码")
        self.assertEqual(item.material_name, "新增测试物料")
        self.assertEqual(item.spec, "")
        self.assertEqual(item.product_desc, "")
        self.assertEqual(item.brand, "")
        self.assertEqual(item.brand_en, "")

    def test_submit_is_idempotent_and_tracking_code_is_not_stored_in_plain_text(self):
        first = create_demand_request(self.session, request_payload(), idempotency_key="browser-request-001")
        second = create_demand_request(self.session, request_payload(), idempotency_key="browser-request-001")

        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["flow_no"], second["flow_no"])
        self.assertEqual(first["query_code"], second["query_code"])
        with self.assertRaisesRegex(ValueError, "内容已发生变化"):
            create_demand_request(self.session, request_payload(quantity="6"), idempotency_key="browser-request-001")
        stored = self.session.query(DemandRequest).one()
        self.assertNotEqual(stored.query_code_hash, first["query_code"])
        self.assertNotIn(first["query_code"], stored.query_code_hash)
        tracked = track_demand_request(self.session, first["flow_no"], first["query_code"])
        self.assertEqual(tracked["applicant_name"], "张三")
        with self.assertRaisesRegex(ValueError, "查询码"):
            track_demand_request(self.session, first["flow_no"], "wrong-code")

    def test_submit_snapshot_remains_unchanged_when_material_supply_changes(self):
        created = create_demand_request(self.session, request_payload(quantity="12"), idempotency_key="snapshot-001")
        item = self.session.query(DemandItem).one()
        submit_snapshot = self.session.query(DemandSupplySnapshot).filter_by(
            demand_item_id=item.id,
            snapshot_type="提交",
        ).one()
        self.assertEqual(submit_snapshot.available_stock_qty, "7")
        self.assertEqual(submit_snapshot.pipeline_qty, "3")

        master = self.session.query(Material).filter_by(code=item.material_code).one()
        master.stock_qty = "0"
        master.in_transit_qty = "1"
        master.pending_inbound_qty = "0"
        self.session.commit()

        decide_demand_item(
            self.session,
            item.id,
            action="批准",
            operator="PMC",
            approved_qty="12",
            note="供应不足，批准采购",
        )
        snapshots = self.session.query(DemandSupplySnapshot).filter_by(demand_item_id=item.id).order_by(DemandSupplySnapshot.id).all()
        self.assertEqual([(row.snapshot_type, row.available_stock_qty) for row in snapshots], [("提交", "7"), ("审批", "0")])
        self.assertEqual(snapshots[0].pipeline_qty, "3")
        self.assertEqual(snapshots[1].pipeline_qty, "1")

    def test_line_decision_requires_reason_and_new_material_waits_for_code(self):
        new_payload = request_payload(code="1.ELC.9.09.待编码", quantity="2", is_new=True)
        new_payload["items"][0]["suggested_code"] = "1.ELC.9.09.001"
        created = create_demand_request(
            self.session,
            new_payload,
            idempotency_key="new-material-001",
        )
        item = self.session.query(DemandItem).one()
        self.assertEqual(item.original_material_code, "1.ELC.9.09.待编码")
        self.assertEqual(item.suggested_code, "1.ELC.9.09.001")

        with self.assertRaisesRegex(ValueError, "原因"):
            decide_demand_item(self.session, item.id, action="驳回", operator="PMC", note="")

        result = decide_demand_item(
            self.session,
            item.id,
            action="批准",
            operator="PMC",
            approved_qty="2",
            note="需求合理，待建码",
        )
        self.assertEqual(result["status"], "待建码")
        self.assertEqual(result["approved_qty"], "2")
        self.assertEqual(result["purchase_qty"], "2")

        with self.assertRaisesRegex(ValueError, "主数据"):
            convert_approved_demands(self.session, [created["id"]], operator="PMC")

    def test_master_sync_releases_a_coded_new_material_for_requisition(self):
        new_payload = request_payload(code="1.ELC.1.01.待编码", quantity="2", is_new=True)
        new_payload["items"][0]["suggested_code"] = "1.ELC.1.01.002"
        create_demand_request(self.session, new_payload, idempotency_key="new-material-master-sync-001")
        item = self.session.query(DemandItem).one()
        decide_demand_item(
            self.session,
            item.id,
            action="批准",
            operator="PMC",
            approved_qty="2",
            note="批准新增",
        )
        assign_demand_final_code(
            self.session,
            item.id,
            final_material_code="1.ELC.1.01.002",
            operator="PMC",
        )
        master = material(code="1.ELC.1.01.002", stock="0", allocated="0", transit="0", pending="0", safety="0")
        master.name = "主数据名称"
        self.session.add(master)
        self.session.commit()

        result = synchronize_demand_material_items(self.session)
        self.session.commit()
        self.session.refresh(item)

        self.assertEqual(result["matched_rows"], 1)
        self.assertEqual(item.material_code, "1.ELC.1.01.002")
        self.assertEqual(item.material_name, "主数据名称")
        self.assertEqual(item.status, "待请购")
        self.assertEqual(item.purchase_qty, "2")

    def test_existing_material_converts_to_formal_requisition_with_quantity_link(self):
        created = create_demand_request(self.session, request_payload(quantity="15"), idempotency_key="convert-001")
        item = self.session.query(DemandItem).one()
        decision = decide_demand_item(
            self.session,
            item.id,
            action="批准",
            operator="PMC",
            approved_qty="15",
            note="项目需求合理",
        )
        self.assertEqual(decision["stock_cover_qty"], "7")
        self.assertEqual(decision["inbound_cover_qty"], "3")
        self.assertEqual(decision["purchase_qty"], "5")
        self.assertEqual(decision["status"], "待请购")

        converted = convert_approved_demands(self.session, [created["id"]], operator="PMC")
        self.assertEqual(len(converted["requisitions"]), 1)
        requisition = self.session.query(PurchaseRequisition).one()
        requisition_item = self.session.query(PurchaseRequisitionItem).one()
        link = self.session.query(DemandDocumentLink).one()
        self.assertEqual(requisition.project_name, "示例项目甲")
        self.assertEqual(requisition.requester, "张三")
        self.assertEqual(requisition.department, "")
        self.assertEqual(requisition.source_method, "需求审批汇总")
        self.assertEqual(requisition_item.quantity, "5")
        self.assertEqual(link.source_demand_item_id, item.id)
        self.assertEqual(link.target_requisition_item_id, requisition_item.id)
        self.assertEqual(link.quantity, "5")
        self.session.refresh(item)
        self.assertEqual(item.converted_qty, "5")
        self.assertEqual(item.status, "已转请购")

    def test_conversion_keeps_different_applicants_in_separate_requisitions(self):
        first_payload = request_payload(quantity="15")
        second_payload = request_payload(quantity="15")
        second_payload["applicant_name"] = "李四"
        first = create_demand_request(self.session, first_payload, idempotency_key="applicant-one-001")
        second = create_demand_request(self.session, second_payload, idempotency_key="applicant-two-001")
        for item in self.session.query(DemandItem).order_by(DemandItem.id).all():
            decide_demand_item(
                self.session,
                item.id,
                action="批准",
                operator="PMC",
                approved_qty="15",
                note="项目需求合理",
            )

        converted = convert_approved_demands(
            self.session,
            [first["id"], second["id"]],
            operator="PMC",
        )

        self.assertEqual(len(converted["requisitions"]), 2)
        requisitions = self.session.query(PurchaseRequisition).order_by(PurchaseRequisition.id).all()
        self.assertEqual([row.requester for row in requisitions], ["张三", "李四"])

    def test_one_demand_can_convert_lines_for_different_projects(self):
        self.session.add(Project(project_code="P-002", project_name="DEMO-SYS-1001", status="进行中"))
        self.session.commit()
        payload = request_payload(quantity="15")
        payload["items"][0]["purpose"] = "示例项目甲"
        payload["items"].append({
            **payload["items"][0],
            "quantity": "15",
            "purpose": "DEMO-SYS-1001",
        })
        created = create_demand_request(self.session, payload, idempotency_key="multi-project-001")
        for item in self.session.query(DemandItem).order_by(DemandItem.id).all():
            decide_demand_item(
                self.session,
                item.id,
                action="批准",
                operator="PMC",
                approved_qty="15",
                note="项目需求合理",
            )

        converted = convert_approved_demands(self.session, [created["id"]], operator="PMC")

        self.assertEqual(len(converted["requisitions"]), 2)
        requisitions = self.session.query(PurchaseRequisition).order_by(PurchaseRequisition.project_no).all()
        self.assertEqual(
            [(row.project_no, row.project_name) for row in requisitions],
            [("P-001", "示例项目甲"), ("P-002", "DEMO-SYS-1001")],
        )

    def test_single_line_delete_is_soft_deleted_and_hidden_from_default_list(self):
        created = create_demand_request(self.session, request_payload(), idempotency_key="delete-line-001")
        item = self.session.query(DemandItem).one()

        result = decide_demand_item(
            self.session,
            item.id,
            action="删除",
            operator="PMC",
            note="重复申请",
        )

        self.assertEqual(result["status"], "已删除")
        self.assertEqual(self.session.get(DemandRequest, created["id"]).status, "已删除")
        self.assertEqual(list_demand_requests(self.session), [])
        self.assertEqual(list_demand_requests(self.session, status="已删除")[0]["flow_no"], created["flow_no"])
        event = self.session.query(DemandEvent).filter_by(event_type="审批明细").order_by(DemandEvent.id.desc()).first()
        self.assertEqual(event.after_status, "已删除")
        self.assertEqual(event.note, "重复申请")

    def test_whole_request_actions_apply_to_every_open_line(self):
        payload = request_payload(quantity="2")
        payload["items"].append({**payload["items"][0], "quantity": "3"})
        created = create_demand_request(self.session, payload, idempotency_key="whole-approve-001")

        approved = decide_demand_request(
            self.session,
            created["id"],
            action="批准",
            operator="PMC主管",
            note="整单需求合理",
        )

        self.assertEqual(approved["status"], "已批准")
        self.assertEqual([row["decision_action"] for row in approved["items"]], ["批准", "批准"])
        self.assertEqual([row["approved_qty"] for row in approved["items"]], ["2", "3"])

        returned = decide_demand_request(
            self.session,
            created["id"],
            action="退回",
            operator="PMC主管",
            note="项目用途需补充",
        )
        self.assertEqual(returned["status"], "已退回")
        self.assertTrue(all(row["status"] == "待补充" for row in returned["items"]))


class DemandApprovalConcurrencyTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict("os.environ", {"MATERIAL_DEMAND_TRACKING_SECRET": "test-secret"}))
        self.enterContext(patch("app.time_utils.start_network_time_refresh"))
        engine = create_engine(
            f"sqlite:///{Path(directory) / 'approvals.sqlite'}",
            poolclass=NullPool,
        )
        self.addCleanup(engine.dispose)
        event.listen(engine, "connect", configure_sqlite_connection)
        Base.metadata.create_all(engine)
        self.engine = engine
        self.sessions = sessionmaker(bind=engine, autoflush=False)
        self.submit_index = 1
        with self.sessions.begin() as session:
            session.add(Project(project_code="P-001", project_name="Approval test", status="进行中"))
            session.add(material())

    def test_concurrent_first_submit_with_same_key_returns_same_receipt(self):
        first_insert = Event()
        second_write = Event()

        def coordinate(conn, cursor, statement, params, context, executemany):
            is_insert = statement.lstrip().upper().startswith("INSERT INTO DEMAND_REQUESTS ")
            role = conn.info.get("submission_role")
            if role == "leader" and is_insert:
                first_insert.set()
                self.assertTrue(second_write.wait(5))
            if role == "contender" and (is_insert or statement == "BEGIN IMMEDIATE"):
                second_write.set()

        def submit(role):
            if role == "contender":
                self.assertTrue(first_insert.wait(5))
            with self.sessions() as session:
                session.connection().info["submission_role"] = role
                return create_demand_request(session, request_payload(), idempotency_key="parallel-submit")

        event.listen(self.engine, "before_cursor_execute", coordinate)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                leader = pool.submit(submit, "leader")
                contender = pool.submit(submit, "contender")
                first, second = leader.result(timeout=8), contender.result(timeout=8)
        finally:
            event.remove(self.engine, "before_cursor_execute", coordinate)
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["flow_no"], second["flow_no"])
        self.assertEqual(first["query_code"], second["query_code"])

    def submit(self, quantities):
        with self.sessions() as session:
            payload = request_payload(quantity=quantities[0])
            payload["items"] = [{**payload["items"][0], "quantity": qty} for qty in quantities]
            receipt = create_demand_request(session, payload, idempotency_key=f"race-{self.submit_index}")
            self.submit_index += 1
            item_ids = session.scalars(
                select(DemandItem.id).where(DemandItem.demand_id == receipt["id"]).order_by(DemandItem.id)
            ).all()
            return receipt["id"], item_ids

    def overlap_approvals(self, leader, contender, *, preload_item_id):
        leader_at_insert = Event()
        contender_at_write = Event()
        cached_before_approval = Event()
        connections = {}

        def coordinate(conn, cursor, statement, params, context, executemany):
            sql = statement.lstrip().upper()
            is_snapshot_insert = sql.startswith("INSERT INTO DEMAND_SUPPLY_SNAPSHOTS ")
            role = conn.info.get("approval_race_role")
            if role == "leader" and is_snapshot_insert and not leader_at_insert.is_set():
                leader_at_insert.set()
                if not contender_at_write.wait(5):
                    raise AssertionError("Contender never reached its write boundary")
            elif role == "contender" and (is_snapshot_insert or sql == "BEGIN IMMEDIATE"):
                contender_at_write.set()

        def run(role, operation):
            with self.sessions() as session:
                conn = session.connection()
                conn.info["approval_race_role"] = role
                connections[role] = conn.connection.driver_connection
                if role == "contender":
                    # Retain the same stale object a long-lived Session can already hold.
                    cached = session.get(DemandItem, preload_item_id)
                    self.assertEqual(cached.status, "待提单")
                    cached_before_approval.set()
                    if not leader_at_insert.wait(5):
                        raise AssertionError("Leader never reached its snapshot insert")
                return operation(session)

        event.listen(self.engine, "before_cursor_execute", coordinate)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                second = pool.submit(run, "contender", contender)
                self.assertTrue(cached_before_approval.wait(5))
                first = pool.submit(run, "leader", leader)
                results = first.result(timeout=20), second.result(timeout=20)
        finally:
            event.remove(self.engine, "before_cursor_execute", coordinate)
        self.assertIsNot(connections["leader"], connections["contender"])
        return results

    def approve_one(self, session, demand_id, item_id, qty):
        return decide_demand_item(session, item_id, action="批准", operator="PMC", approved_qty=qty)

    def approve_batch(self, session, demand_ids):
        try:
            rows = [decide_demand_request(session, demand_id, action="批准", operator="PMC", commit=False) for demand_id in demand_ids]
            session.commit()
            return {"processed": len(rows), "rows": rows}
        except ValueError as exc:
            session.rollback()
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def allocation(self, row):
        return tuple(row[field] for field in ("stock_cover_qty", "inbound_cover_qty", "purchase_qty"))

    def test_concurrent_item_approvals_share_stock_and_pipeline_once(self):
        first_demand, [first_id] = self.submit(["8"])
        second_demand, [second_id] = self.submit(["8"])

        first, second = self.overlap_approvals(
            lambda session: self.approve_one(session, first_demand, first_id, "8"),
            lambda session: self.approve_one(session, second_demand, second_id, "8"),
            preload_item_id=first_id,
        )

        self.assertEqual(self.allocation(first), ("7", "1", "0"))
        self.assertEqual(self.allocation(second), ("0", "2", "6"))
        snapshot = second["snapshots"][-1]
        self.assertEqual(snapshot["platform_stock_committed_qty"], "7")
        self.assertEqual(snapshot["platform_inbound_committed_qty"], "1")
        with self.sessions() as session:
            self.assertEqual(session.execute(
                select(DemandItem.stock_cover_qty, DemandItem.inbound_cover_qty, DemandItem.purchase_qty)
                .order_by(DemandItem.id)
            ).all(), [("7", "1", "0"), ("0", "2", "6")])

    def test_concurrent_batch_and_item_approval_share_stock_and_pipeline_once(self):
        first_demand, [first_id, _] = self.submit(["3", "2"])
        second_demand, _ = self.submit(["3"])
        contender_demand, [contender_id] = self.submit(["8"])

        batch, contender = self.overlap_approvals(
            lambda session: self.approve_batch(session, [first_demand, second_demand]),
            lambda session: self.approve_one(session, contender_demand, contender_id, "8"),
            preload_item_id=first_id,
        )

        self.assertEqual(batch["processed"], 2)
        self.assertEqual([self.allocation(item) for row in batch["rows"] for item in row["items"]], [
            ("3", "0", "0"), ("2", "0", "0"), ("2", "1", "0"),
        ])
        self.assertEqual(self.allocation(contender), ("0", "2", "6"))
        with self.sessions() as session:
            self.assertEqual(session.scalars(
                select(DemandRequest.status).order_by(DemandRequest.id)
            ).all(), ["已批准"] * 3)

    def test_failed_batch_rolls_back_all_writes_before_contending_approval(self):
        demand_id, [item_id] = self.submit(["8"])
        contender_demand, [contender_id] = self.submit(["8"])

        def failed_batch(session):
            with self.assertRaises(HTTPException) as failure:
                self.approve_batch(session, [demand_id, -1])
            self.assertEqual((failure.exception.status_code, failure.exception.detail), (400, "需求单不存在"))

        _, contender = self.overlap_approvals(
            failed_batch,
            lambda session: self.approve_one(session, contender_demand, contender_id, "8"),
            preload_item_id=item_id,
        )

        self.assertEqual(self.allocation(contender), ("7", "1", "0"))
        with self.sessions() as session:
            self.assertEqual(session.get(DemandRequest, demand_id).status, "待提单")
            item = session.get(DemandItem, item_id)
            self.assertEqual((item.status, item.approved_qty, item.stock_cover_qty), ("待提单", "0", "0"))
            self.assertEqual(session.scalars(
                select(DemandSupplySnapshot.snapshot_type).where(DemandSupplySnapshot.demand_item_id == item_id)
            ).all(), ["提交"])
            self.assertEqual(len(session.scalars(
                select(DemandEvent).where(DemandEvent.demand_id == demand_id)
            ).all()), 2)


if __name__ == "__main__":
    unittest.main()
