from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import threading
import time
from typing import Any, Callable, Iterable
from uuid import uuid4


@dataclass(frozen=True)
class KingdeeExportDefinition:
    key: str
    label: str
    source_key: str
    filename: str
    mode: str
    bos_category: str = ""
    bos_task: str = ""
    menu_path: tuple[str, ...] = ()
    window_title: str = ""
    export_action: str = "数据引出"
    export_scheme: str = ""


KINGDEE_EXPORT_DEFINITIONS: dict[str, KingdeeExportDefinition] = {
    "material": KingdeeExportDefinition(
        key="material",
        label="物料",
        source_key="material_master",
        filename="物料.XLS",
        mode="bos",
        bos_category="基础资料",
        bos_task="物料导出",
    ),
    "material_brand": KingdeeExportDefinition(
        key="material_brand",
        label="商品品牌",
        source_key="material_brand",
        filename="商品品牌.XLS",
        mode="bos",
        bos_category="基础资料",
        bos_task="商品品牌导出",
    ),
    "requested": KingdeeExportDefinition(
        key="requested",
        label="请购",
        source_key="management_requested",
        filename="请购.xls",
        mode="business",
        menu_path=("供应链", "采购管理", "采购申请", "采购申请单-维护"),
        window_title="采购申请单-维护",
        export_scheme="请购文件",
    ),
    "in_transit": KingdeeExportDefinition(
        key="in_transit",
        label="在途",
        source_key="management_in_transit",
        filename="在途.xls",
        mode="business",
        menu_path=("供应链", "采购管理", "采购订单", "采购订单-维护"),
        window_title="采购订单-维护",
        export_scheme="在途文件",
    ),
    "pending_inbound": KingdeeExportDefinition(
        key="pending_inbound",
        label="待入库",
        source_key="management_pending_inbound",
        filename="待入库.xls",
        mode="business",
        menu_path=("供应链", "采购管理", "收料通知", "收料通知单-维护"),
        window_title="收料通知单-维护",
        export_scheme="待入库文件",
    ),
    "stock": KingdeeExportDefinition(
        key="stock",
        label="库存",
        source_key="management_stock",
        filename="库存.xls",
        mode="business",
        menu_path=("供应链", "仓存管理", "库存查询", "即时库存查询"),
        window_title="即时库存查询",
        export_action="引出",
        export_scheme="库存文件",
    ),
}


def selected_export_definitions(keys: Iterable[str]) -> list[KingdeeExportDefinition]:
    requested = {str(key or "").strip() for key in keys if str(key or "").strip()}
    unknown = requested.difference(KINGDEE_EXPORT_DEFINITIONS)
    if unknown:
        raise ValueError(f"不支持的金蝶数据类型：{'、'.join(sorted(unknown))}")
    if not requested:
        raise ValueError("至少选择一项需要引出的金蝶数据")
    return [definition for key, definition in KINGDEE_EXPORT_DEFINITIONS.items() if key in requested]


ItemReporter = Callable[[str, str], None]
ItemExecutor = Callable[[KingdeeExportDefinition, str, ItemReporter], Path]
FileProcessor = Callable[[KingdeeExportDefinition, Path], dict[str, Any]]


class KingdeeDataExportJobs:
    TERMINAL_STATUSES = {"completed", "partial_failed", "failed"}

    def __init__(self, execute_item: ItemExecutor, process_file: FileProcessor) -> None:
        self.execute_item = execute_item
        self.process_file = process_file
        self._jobs: dict[str, dict[str, Any]] = {}
        self._events: dict[str, threading.Event] = {}
        self._lock = threading.RLock()
        self._active_job_id = ""

    @staticmethod
    def _timestamp() -> str:
        return datetime.now().isoformat(timespec="seconds")

    def start(self, selected: Iterable[str], login_password: str = "") -> dict[str, Any]:
        definitions = selected_export_definitions(selected)
        with self._lock:
            if self._active_job_id:
                active = self._jobs.get(self._active_job_id, {})
                if active.get("status") not in self.TERMINAL_STATUSES:
                    raise RuntimeError("已有金蝶数据引出任务正在执行，请等待完成")
            job_id = uuid4().hex
            job = {
                "job_id": job_id,
                "status": "queued",
                "note": "等待引出金蝶数据",
                "selected": [item.key for item in definitions],
                "items": {
                    item.key: {
                        "key": item.key,
                        "label": item.label,
                        "source_key": item.source_key,
                        "status": "pending",
                        "note": "等待执行",
                    }
                    for item in definitions
                },
                "created_at": self._timestamp(),
                "updated_at": self._timestamp(),
            }
            self._jobs[job_id] = job
            self._events[job_id] = threading.Event()
            self._active_job_id = job_id
        thread = threading.Thread(
            target=self._run,
            args=(job_id, definitions, login_password),
            name=f"kingdee-data-export-{job_id[:8]}",
            daemon=True,
        )
        thread.start()
        return self.get(job_id)

    def _update_item(self, job_id: str, key: str, status: str, note: str, **extra: Any) -> None:
        with self._lock:
            item = self._jobs[job_id]["items"][key]
            item.update({"status": status, "note": note, **extra})
            item["updated_at"] = self._timestamp()
            self._jobs[job_id]["updated_at"] = self._timestamp()

    def _run(
        self,
        job_id: str,
        definitions: list[KingdeeExportDefinition],
        login_password: str,
    ) -> None:
        with self._lock:
            self._jobs[job_id].update({
                "status": "running",
                "note": "正在串行引出金蝶数据",
                "started_at": self._timestamp(),
                "updated_at": self._timestamp(),
            })
        failures = 0
        try:
            for definition in definitions:
                try:
                    self._update_item(job_id, definition.key, "opening", f"正在打开{definition.label}")

                    def report(status: str, note: str) -> None:
                        self._update_item(job_id, definition.key, status, note)

                    path = Path(self.execute_item(definition, login_password, report))
                    self._update_item(
                        job_id,
                        definition.key,
                        "refreshing_transfer",
                        f"{definition.label}已引出，正在刷新中转文件",
                        file=str(path),
                    )
                    processed = self.process_file(definition, path) or {}
                    sync = processed.get("database_sync") or {}
                    status = "success" if not sync.get("failed_count") else "verification_required"
                    note = (
                        f"{definition.label}已引出并同步数据库"
                        if status == "success"
                        else f"{definition.label}文件已引出，数据库同步需要核验"
                    )
                    cleaned_units = (processed.get("unit_cleanup") or {}).get("changed_cells", 0)
                    if cleaned_units:
                        note += f"，已清理 {cleaned_units} 处单位隐藏字符"
                    self._update_item(
                        job_id,
                        definition.key,
                        status,
                        note,
                        file=str(path),
                        transfer=processed,
                    )
                    if status != "success":
                        failures += 1
                except Exception as exc:
                    failures += 1
                    self._update_item(job_id, definition.key, "failed", str(exc))
            if failures == 0:
                status, note = "completed", "所选金蝶数据已全部引出并同步"
            elif failures == len(definitions):
                status, note = "failed", "所选金蝶数据均未完成引出"
            else:
                status, note = "partial_failed", "部分金蝶数据引出或同步失败"
            with self._lock:
                self._jobs[job_id].update({
                    "status": status,
                    "note": note,
                    "finished_at": self._timestamp(),
                    "updated_at": self._timestamp(),
                })
        finally:
            with self._lock:
                if self._active_job_id == job_id:
                    self._active_job_id = ""
                self._events[job_id].set()

    def get(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            if job_id not in self._jobs:
                raise KeyError(job_id)
            return deepcopy(self._jobs[job_id])

    def wait(self, job_id: str, timeout: float = 30.0) -> dict[str, Any]:
        with self._lock:
            event = self._events.get(job_id)
        if event is None:
            raise KeyError(job_id)
        if not event.wait(timeout=max(float(timeout), 0.0)):
            raise TimeoutError(f"等待金蝶数据引出任务超时：{job_id}")
        return self.get(job_id)
