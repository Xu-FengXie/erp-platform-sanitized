from __future__ import annotations

import json
import logging
import os
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from threading import Event, Lock, Thread
from typing import Any
from unicodedata import normalize
from urllib.parse import urlsplit

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.coding import clean_text
from app.database import DATA_DIR, SessionLocal
from app.demand_reconciliation import qty
from app.material_master import normalize_material_lookup_code
from app.models import ApprovalHandoff, DemandEvent, DemandItem, DemandRequest, ProcurementDemandSnapshot, Project
from app.time_utils import BEIJING_TZ

PROGRESS_PATH = "/api/integrations/demo/progress"
APPROVED_ORIGIN = "https://procurement.example.invalid"
KEY_PATH = DATA_DIR / "procurement-progress-key.bin"
VISITOR_PATH = DATA_DIR / "procurement-progress-visitor.bin"
SYNC_SECONDS = 60
VISITOR_REQUIRED_FIELDS = {"code", "pr", "oa", "project", "qty", "status", "agreedDate", "warning", "po", "contract", "supplier"}
VISITOR_OPTIONAL_FIELDS = {"expectedDate"}
logger = logging.getLogger(__name__)
DISPLAY_FIELDS = {
    "progress": "procurement_progress", "agreed_date": "procurement_agreed_date",
    "warning": "procurement_warning", "po_no": "procurement_po_no",
    "contract": "procurement_contract", "supplier": "procurement_supplier",
}
INACTIVE = {"已删除", "已取消", "已退回", "已驳回"}
CLOSED_PROGRESS = {"已到货", "已完成", "已结案", "已关闭", "已取消", "取消"}
REVIEW_LOCKED = INACTIVE | CLOSED_PROGRESS
REVIEW_PROGRESS_OPTIONS = (
    "待提单", "已提单", "未下单", "订单审批中", "生产备货中", "即将到货", "已到货", "已取消",
)
EMPTY_VALUES = {"", "/", "-", "—", "无", "暂无", "未下单", "未设定"}
PR_EXCEPTION_MATCH_NOTE = "采购系统唯一匹配；PR 差异复核"
PROCUREMENT_RELINK_EVENT = "采购同步关联校正"


def read_connection() -> tuple[str, str] | None:
    url = os.getenv("PMC_PROCUREMENT_PROGRESS_URL", APPROVED_ORIGIN + PROGRESS_PATH).strip()
    secret = os.getenv("PMC_PROCUREMENT_PROGRESS_KEY", "")
    if not secret and KEY_PATH.is_file():
        try:
            import win32crypt
            _, data = win32crypt.CryptUnprotectData(KEY_PATH.read_bytes(), None, None, None, 0)
            secret = data.decode("utf-8")
        except Exception as exc:
            raise ValueError("无法读取采购进度专用密钥") from exc
    if not secret:
        return None
    parsed = urlsplit(url)
    if (parsed.scheme != "https" and url != APPROVED_ORIGIN + PROGRESS_PATH
            or parsed.path != PROGRESS_PATH or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or not 32 <= len(secret) <= 256 or not secret.isascii() or any(ch.isspace() for ch in secret)):
        raise ValueError("采购进度接口地址或专用密钥配置无效")
    return url, secret


def read_visitor_credential() -> tuple[str, str] | None:
    if not VISITOR_PATH.is_file():
        return None
    try:
        import win32crypt
        _, data = win32crypt.CryptUnprotectData(VISITOR_PATH.read_bytes(), None, None, None, 1)
        credential = json.loads(data)
        account, password = credential["account"], credential["password"]
        if not isinstance(account, str) or not isinstance(password, str) or not account or not password:
            raise ValueError
        return account, password
    except Exception as exc:
        raise ValueError("无法读取采购访客凭据") from exc


def _response_records(response: httpx.Response) -> list[dict]:
    response.raise_for_status()
    data = response.json()
    records = data.get("records") if isinstance(data, dict) and data.get("ok") is True else None
    if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
        raise ValueError("采购进度接口返回格式不正确")
    return records


def fetch_records(client: httpx.Client, url: str, secret: str) -> list[dict]:
    return _response_records(client.get(url, headers={"X-Demo-Progress-Key": secret, "Accept": "application/json"}))


def fetch_visitor_records(client: httpx.Client, account: str, password: str) -> list[dict]:
    client.cookies.clear()
    logged_in = False
    try:
        login = client.post(APPROVED_ORIGIN + "/api/login", json={"account": account, "password": password},
                            follow_redirects=False)
        login.raise_for_status()
        logged_in = True
        data = login.json()
        user = data.get("user") if isinstance(data, dict) and data.get("ok") is True else None
        columns = user.get("visibleColumns") if isinstance(user, dict) else None
        visible = {column for column in columns if isinstance(column, str)} if isinstance(columns, list) else set()
        if (not user or user.get("role") != "visitor" or user.get("scope") != "all"
                or not VISITOR_REQUIRED_FIELDS <= visible):
            raise PermissionError("采购访客账号未开放全部进度字段或记录范围")
        response = client.get(APPROVED_ORIGIN + "/api/v1/records", follow_redirects=False)
        allowed = visible & (VISITOR_REQUIRED_FIELDS | VISITOR_OPTIONAL_FIELDS) | {"uid", "pmcSourceTrace"}
        return [{key: value for key, value in row.items() if key in allowed} for row in _response_records(response)]
    finally:
        try:
            if logged_in:
                client.post(APPROVED_ORIGIN + "/api/logout", follow_redirects=False)
        except httpx.HTTPError:
            pass
        finally:
            client.cookies.clear()


def _field(value: Any) -> str:
    return "" if value is None or isinstance(value, (dict, list, bool)) else clean_text(value)


def _code(value: Any) -> str:
    return normalize_material_lookup_code(_field(value))


def _local_code(item: DemandItem) -> str:
    return _code(item.final_material_code or item.material_code or item.original_material_code)


def _comparison_text(value: Any) -> str:
    return " ".join(normalize("NFKC", _field(value)).casefold().split())


def _project_keys(session: Session):
    codes = set()
    aliases: dict[str, set[str]] = defaultdict(set)
    for code, name, full_name, source_code in session.execute(
            select(Project.project_code, Project.project_name, Project.full_name, Project.source_code)):
        project = _comparison_text(code)
        if not project:
            continue
        codes.add(project)
        for value in (name, full_name, source_code):
            if alias := _comparison_text(value):
                aliases[alias].add(project)

    def project_key(value: Any) -> str:
        candidate = _comparison_text(value)
        matches = aliases.get(candidate)
        if candidate in codes or not matches:
            return candidate
        return next(iter(matches)) if len(matches) == 1 else ""

    return project_key


def _historically_matched(item: DemandItem) -> bool:
    note = item.procurement_match_note or ""
    return note.startswith(("采购系统唯一匹配", "采购系统匹配：")) or "历史已交接" in note


def pr_independent_evidence(item: DemandItem, row: dict) -> str:
    trace = _field(row.get("pmcSourceTrace"))
    if trace:
        return "来源追踪号一致" if trace == item.trace_no else ""
    local_po = _comparison_text(item.po_no)
    if (local_po not in EMPTY_VALUES and _field(item.po_check).startswith("一致")
            and _comparison_text(row.get("po")) == local_po):
        return "已核实的 PO 一致"
    return ""


def _confirmed_legacy_trace(session: Session, item: DemandItem, receipt: ApprovalHandoff | None, uid: str) -> bool:
    if receipt is None or receipt.remote_uid != uid:
        return False
    if session.get(DemandItem, receipt.item_id) is not None or session.get(DemandRequest, receipt.demand_id) is not None:
        return False
    if session.scalar(select(DemandItem.id).where(DemandItem.trace_no == receipt.trace_no).limit(1)) is not None:
        return False
    snapshot = session.scalar(select(DemandEvent.snapshot).where(
        DemandEvent.demand_id == item.demand_id, DemandEvent.demand_item_id == item.id,
        DemandEvent.event_type == PROCUREMENT_RELINK_EVENT,
    ).order_by(DemandEvent.id.desc()).limit(1))
    try:
        decision = json.loads(snapshot or "null")
    except ValueError:
        return False
    return (isinstance(decision, dict) and decision.get("remote_uid") == uid
            and decision.get("legacy_trace") == receipt.trace_no)


def _progress_values(row: dict, today: date) -> dict[str, str]:
    status = _field(row.get("status"))
    po, contract = _field(row.get("po")), _field(row.get("contract"))
    po = "" if po in EMPTY_VALUES else po
    contract = "" if contract in EMPTY_VALUES else contract
    if status == "取消":
        status = "已取消"
    if status in {"", "待提单", "已提单", "未下单", "订单审批中", "生产备货中"} and (po or contract):
        status = "生产备货中" if po else "订单审批中"
    elif not status or (row.get("pmcSourceTrace") and status in {"待提单", "已提单"}):
        status = "未下单"
    date_text = _field(row.get("agreedDate"))
    warning = _field(row.get("warning"))
    if not warning:
        if status in {"已到货", "已取消", "未下单"}:
            warning = status
        else:
            try:
                delivery = date_text if date_text not in EMPTY_VALUES else _field(row.get("expectedDate"))
                days = (date.fromisoformat(delivery) - today).days
                warning = f"已逾期{-days}天" if days < 0 else f"还有{days}天到期" if days else "今天到期"
            except ValueError:
                warning = "未设置交期"
    return dict(progress=status[:80], agreed_date=date_text[:80], warning=warning[:120],
                po_no=po[:500], contract=contract[:500], supplier=_field(row.get("supplier"))[:500])


def apply_snapshot(session: Session, records: list[dict], *, today: date) -> dict[str, int]:
    by_uid: dict[str, list[dict]] = defaultdict(list)
    by_pr_code: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in records:
        uid = _field(row.get("uid"))
        if uid:
            by_uid[uid].append(row)
        pr, code = _field(row.get("pr")).upper(), _code(row.get("code"))
        if uid and pr and code:
            by_pr_code[pr, code].append(row)

    handoffs = list(session.scalars(select(ApprovalHandoff).where(ApprovalHandoff.state == "sent")))
    by_item = {row.item_id: row for row in handoffs}
    by_trace = {row.trace_no: row for row in handoffs}
    receipt_counts = Counter(row.remote_uid for row in handoffs if row.remote_uid)
    items = list(session.execute(
        select(DemandItem, DemandRequest).join(DemandRequest, DemandRequest.id == DemandItem.demand_id)
        .where(DemandItem.status.notin_(INACTIVE), DemandRequest.status.notin_(INACTIVE),
               or_(DemandItem.pr_no != "", DemandItem.procurement_match_note.startswith(PR_EXCEPTION_MATCH_NOTE),
                   DemandItem.id.in_(
                   select(ApprovalHandoff.item_id).where(ApprovalHandoff.state == "sent"))))
    ))
    local_keys = Counter((_field(item.pr_no).upper(), _local_code(item)) for item, _ in items)
    old = {row.item_id: row for row in session.scalars(select(ProcurementDemandSnapshot))}
    snapshot_owners: dict[str, set[int]] = defaultdict(set)
    for row in old.values():
        snapshot_owners[row.remote_uid].add(row.item_id)
    project_key = _project_keys(session)

    def detail_key(project: Any, quantity: Any):
        project_id, amount = project_key(project), qty(quantity)
        return (project_id, amount) if project_id and amount is not None else None

    local_detail = {item.id: detail_key(
        item.purpose or demand.project_no or demand.project_name, item.requested_qty,
    ) for item, demand in items}
    local_detail_counts = Counter((_field(item.pr_no).upper(), _local_code(item), local_detail[item.id])
                                  for item, _ in items)
    counts = {"eligible": 0, "matched": 0, "updated": 0}
    for item, demand in items:
        handoff = by_item.get(item.id)
        if not handoff and not _historically_matched(item):
            continue
        current = old.get(item.id)
        if not handoff and current is None and item.procurement_progress == "待核对":
            continue
        if (item.status in CLOSED_PROGRESS or demand.status in CLOSED_PROGRESS
                or item.procurement_progress in CLOSED_PROGRESS
                or (current is not None and current.progress in CLOSED_PROGRESS)):
            continue
        counts["eligible"] += 1
        material = _local_code(item)
        if handoff:
            uid = handoff.remote_uid
            candidates = by_uid.get(uid, []) if receipt_counts[uid] == 1 else []
        else:
            key = (_field(item.pr_no).upper(), material)
            candidates = by_pr_code.get(key, [])
            if current is not None:
                # A confirmed UID stays with its original PR and material even when the lines look identical.
                candidates = [row for row in candidates if _field(row.get("uid")) == current.remote_uid]
                if not candidates and (item.procurement_match_note or "").startswith(PR_EXCEPTION_MATCH_NOTE):
                    detail = local_detail[item.id]
                    candidates = [row for row in by_uid.get(current.remote_uid, [])
                                  if detail is not None
                                  and detail_key(row.get("project"), row.get("qty")) == detail
                                  and pr_independent_evidence(item, row)]
            elif candidates and (len(candidates) > 1 or local_keys[key] > 1):
                # Duplicate PR/material lines must be unique by project and quantity in both systems.
                detail = local_detail[item.id]
                if detail is None or local_detail_counts[(*key, detail)] != 1:
                    continue
                candidates = [row for row in candidates
                              if detail_key(row.get("project"), row.get("qty")) == detail]
        if len(candidates) != 1:
            continue
        row = candidates[0]
        uid, trace = _field(row.get("uid")), _field(row.get("pmcSourceTrace"))
        expected_trace = handoff.trace_no if handoff else item.trace_no
        if len(by_uid[uid]) != 1 or not material or _code(row.get("code")) != material:
            continue
        if snapshot_owners[uid] - {item.id}:
            continue
        if current is not None and current.remote_uid != uid:
            # A changed or recycled remote identifier needs reconciliation, not rebinding.
            continue
        if (trace and trace != expected_trace) or (not handoff and receipt_counts[uid]):
            # Only an audited, already pinned match may reuse an orphaned receipt's trace.
            detail = local_detail[item.id]
            if not (handoff is None and current is not None and trace and receipt_counts[uid] == 1
                    and detail is not None and detail_key(row.get("project"), row.get("qty")) == detail
                    and _confirmed_legacy_trace(session, item, by_trace.get(trace), uid)):
                continue
        counts["matched"] += 1
        values = _progress_values(row, today)
        if current is None:
            session.add(ProcurementDemandSnapshot(item_id=item.id, remote_uid=uid, **values))
            snapshot_owners[uid].add(item.id)
        elif all(getattr(current, field) == value for field, value in values.items()):
            continue
        else:
            for field, value in values.items():
                setattr(current, field, value)
        counts["updated"] += 1
    if records:
        # Reserve existing matches before considering unbound review lines.
        if counts["updated"]:
            session.flush()
        reviews = collect_procurement_reviews(session, records, explicit_only=True)
        confirmed = [review for review in reviews if review.remote is not None]
        bind_procurement_reviews(session, confirmed, today)
        counts["eligible"] += len(reviews)
        counts["matched"] += len(confirmed)
        counts["updated"] += len(confirmed)
    return counts


def procurement_review_pending(status: str, demand_status: str, progress: str, pr_no: str, handoff_state: str) -> bool:
    if status == "待补充" or status in REVIEW_LOCKED or demand_status in REVIEW_LOCKED:
        return False
    return progress == "待核对" or (not progress and (bool(pr_no) or handoff_state == "sent"))


@dataclass
class Review:
    item: DemandItem
    oa: str
    project: str
    reason: str
    candidates: list[dict[str, Any]]
    remote: dict[str, Any] | None = None
    pr_exception: bool = False


def collect_procurement_reviews(
    session: Session, records: list[dict[str, Any]], *, explicit_only: bool = False,
) -> list[Review]:
    project_key = _project_keys(session)
    items = session.execute(
        select(DemandItem, DemandRequest).join(DemandRequest, DemandRequest.id == DemandItem.demand_id)
        .where(DemandItem.status.notin_(INACTIVE), DemandRequest.status.notin_(INACTIVE))
        .order_by(DemandItem.id)
    ).all()
    snapshots = {row.item_id: row for row in session.scalars(select(ProcurementDemandSnapshot))}
    handoffs = {row.item_id: row for row in session.scalars(
        select(ApprovalHandoff).where(ApprovalHandoff.state == "sent"))}
    handoff_ids = set(session.scalars(select(ApprovalHandoff.item_id)))
    owners = defaultdict(set)
    for row in [*snapshots.values(), *handoffs.values()]:
        owners[row.remote_uid].add(row.item_id)

    def detail(project, amount):
        return project_key(project), qty(amount)

    by_pr_code = defaultdict(list)
    by_code_detail = defaultdict(list)
    uid_counts = Counter(_field(row.get("uid")) for row in records)
    for row in records:
        code = _code(row.get("code"))
        by_pr_code[_field(row.get("pr")).upper(), code].append(row)
        by_code_detail[code, detail(row.get("project"), row.get("qty"))].append(row)

    local_detail = {
        item.id: detail(item.purpose or demand.project_no or demand.project_name, item.requested_qty)
        for item, demand in items
    }
    local_counts = Counter((_field(item.pr_no).upper(), _local_code(item), local_detail[item.id]) for item, _ in items)
    local_without_pr = Counter((_local_code(item), local_detail[item.id]) for item, _ in items)
    result = []
    for item, demand in items:
        if (item.id in snapshots or item.id in handoff_ids or item.procurement_progress_override
                or (explicit_only and item.procurement_progress != "待核对")
                or not procurement_review_pending(item.status, demand.status, item.procurement_progress, item.pr_no, "")):
            continue
        pr, code = _field(item.pr_no).upper(), _local_code(item)
        fingerprint = local_detail[item.id]
        project, quantity = fingerprint
        review = Review(item, item.oa_no_override if item.oa_no_override is not None else (demand.oa_no or ""),
                        item.purpose or demand.project_name or demand.project_no, "", [])
        result.append(review)
        if not code or not project or quantity is None or quantity <= 0:
            review.reason = "本地关键信息不完整"
            continue
        candidates = by_pr_code[pr, code] if pr not in EMPTY_VALUES else []
        review.candidates = candidates
        exact = [row for row in candidates
                 if detail(row.get("project"), row.get("qty")) == fingerprint]
        if not exact:
            alternatives = by_code_detail[code, fingerprint]
            verified = [row for row in alternatives if _field(row.get("pr")) not in EMPTY_VALUES
                        and pr_independent_evidence(item, row)]
            if len(verified) == 1 and local_without_pr[code, fingerprint] == 1:
                review.pr_exception = True
                exact = verified
            else:
                if alternatives:
                    review.candidates = alternatives
                    review.reason = "PR 不同或缺失；物料、项目和数量一致，但无法独立确认唯一对应关系"
                elif not candidates:
                    review.reason = "采购端无相同 PR 和物料编码"
                else:
                    review.reason = ("采购候选已绑定且项目或数量不符"
                                     if all(owners[_field(row.get("uid"))] for row in candidates)
                                     else "同 PR 和物料编码，但项目或数量不一致")
                continue
        review.candidates = exact
        if len(exact) != 1 or local_counts[pr, code, fingerprint] != 1:
            review.reason = "同一组匹配字段对应多条明细"
            continue
        remote = exact[0]
        uid, trace = _field(remote.get("uid")), _field(remote.get("pmcSourceTrace"))
        if not uid or uid_counts[uid] != 1:
            review.reason = "采购记录标识缺失或重复"
        elif owners[uid] or (trace and trace != item.trace_no):
            review.reason = "采购候选已绑定其他需求行"
        else:
            if review.pr_exception:
                review.reason = f"PR 不同或缺失；{pr_independent_evidence(item, remote)}，保留原 PR"
            else:
                review.reason = "PR、物料编码、项目和数量一致"
            if _comparison_text(review.oa) != _comparison_text(remote.get("oa")):
                review.reason += "；OA 不同，保留原值"
            review.remote = remote
    claims = Counter(_field(review.remote.get("uid")) for review in result if review.remote is not None)
    for review in result:
        if review.remote is not None and claims[_field(review.remote.get("uid"))] > 1:
            review.remote = None
            review.reason = "同一采购候选对应多条需求明细"
    return result


def bind_procurement_reviews(session: Session, rows: list[Review], today: date) -> None:
    for row in rows:
        if row.remote is None:
            continue
        prefix = PR_EXCEPTION_MATCH_NOTE if row.pr_exception else "采购系统唯一匹配"
        row.item.procurement_match_note = f"{prefix}；{row.reason}"
        session.add(ProcurementDemandSnapshot(
            item_id=row.item.id, remote_uid=_field(row.remote["uid"]), **_progress_values(row.remote, today),
        ))


def enrich_procurement_progress(session: Session, rows: list[dict]) -> None:
    by_id = {row["id"]: row for row in rows}
    for row in rows:
        if procurement_review_pending(row.get("status"), row.get("demand_status"), row.get("procurement_progress"),
                                      row.get("pr_no"), row.get("handoff_state")):
            row["grid_progress_editable"] = True
    ids = list(by_id)
    for start in range(0, len(ids), 500):
        snapshots = session.scalars(select(ProcurementDemandSnapshot).where(
            ProcurementDemandSnapshot.item_id.in_(ids[start:start + 500])))
        for record in snapshots:
            row = by_id[record.item_id]
            row["grid_progress_editable"] = False
            if row.get("status") not in INACTIVE:
                locally_closed = row.get("status") in CLOSED_PROGRESS or row.get("procurement_progress") in CLOSED_PROGRESS
                row.update({name: getattr(record, field) for field, name in DISPLAY_FIELDS.items()
                            if not (locally_closed and field in {"progress", "warning"})})


class ProcurementProgressSync:
    def __init__(self) -> None:
        self._stop = Event()
        self._wake = Event()
        self._lock = Lock()
        self._thread: Thread | None = None
        self._state: dict[str, Any] = {"status": "unconfigured", "revision": 0, "last_success": ""}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _update(self, **values: Any) -> None:
        with self._lock:
            self._state.update(values)

    def start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = Thread(target=self._run, daemon=True, name="procurement-progress")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def _run(self) -> None:
        with httpx.Client(timeout=12, follow_redirects=False, trust_env=False) as client:
            while not self._stop.is_set():
                self._wake.clear()
                try:
                    self._run_once(client)
                except httpx.HTTPStatusError as exc:
                    self._update(status="error", error=f"采购端返回 HTTP {exc.response.status_code}")
                except PermissionError as exc:
                    self._update(status="error", error=str(exc))
                except ValueError as exc:
                    self._update(status="error", error="采购进度配置或接口返回无效")
                    logger.warning("Procurement sync validation failed: %s", type(exc).__name__)
                except Exception as exc:
                    self._update(status="error", error="采购进度读取失败，保留上次数据")
                    logger.warning("Procurement sync failed: %s", type(exc).__name__)
                self._wake.wait(SYNC_SECONDS)

    def _run_once(self, client: httpx.Client) -> None:
        connection = read_connection()
        if connection is not None:
            rows = fetch_records(client, *connection)
        else:
            credential = read_visitor_credential()
            if credential is None:
                self._update(status="unconfigured")
                return
            rows = fetch_visitor_records(client, *credential)
        now = datetime.now(BEIJING_TZ)
        if self._stop.is_set():
            return
        with SessionLocal() as session:
            connection = session.connection()
            if connection.dialect.name == "sqlite":
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            counts = apply_snapshot(session, rows, today=now.date())
            session.commit()
        with self._lock:
            self._state.update(status="ok", error="", last_success=now.isoformat(timespec="seconds"), **counts)
            if counts["updated"]:
                self._state["revision"] += 1


progress_sync = ProcurementProgressSync()
