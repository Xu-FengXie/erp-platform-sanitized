"""KIS Excel reader compatibility for text fields that acquire 256 spaces."""
from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4


def schema_text_patches(rows: list[list[Any]]) -> list[tuple[int, int, str]]:
    """Return 1-based cell patches without changing keys, captions or precision."""
    if not rows:
        return []
    columns = {str(value).strip(): i for i, value in enumerate(rows[0])}
    if not {"FType", "FValueType", "FPrecision"}.issubset(columns):
        raise ValueError("金蝶 t_Schema 字段定义不完整，未修改文件")
    patches = []
    for index, row in enumerate(rows[1:], start=2):
        if str(row[columns["FType"]]).strip() != "FieldInfo":
            continue
        kind = str(row[columns["FValueType"]]).strip().lower()
        if kind not in {"text", "ntext"}:
            continue
        try:
            precision = int(float(row[columns["FPrecision"]]))
        except (ValueError, TypeError):
            raise ValueError(f"金蝶 t_Schema 第 {index} 行文本长度无效，未修改文件") from None
        if not 0 < precision <= 4000:
            raise ValueError(f"金蝶 t_Schema 第 {index} 行文本长度 {precision} 无法安全转换，未修改文件")
        patches.append((index, columns["FValueType"] + 1, f"nvarchar({precision})"))
    return patches


def patch_open_workbook_schema(workbook: Any) -> int:
    names = [workbook.Worksheets.Item(i).Name for i in range(1, workbook.Worksheets.Count + 1)]
    if "t_Schema" not in names:
        return 0
    sheet = workbook.Worksheets("t_Schema")
    values = sheet.UsedRange.Value2
    patches = schema_text_patches([list(row) for row in values])
    for row, column, value in patches:
        sheet.Cells(row, column).Value2 = value
    return len(patches)


def repair_material_schema_file(path: Path, backup_root: Path) -> dict[str, Any]:
    """Back up and atomically repair only schema types; verify every cell."""
    import xlrd

    path = path.resolve()
    try:
        book = xlrd.open_workbook(str(path))
    except xlrd.XLRDError as exc:
        raise ValueError("金蝶物料导入文件不是有效的 XLS 文件，请重新导出") from exc
    try:
        if "t_Schema" not in book.sheet_names():
            return {"changed": 0, "backup": ""}
        schema = book.sheet_by_name("t_Schema")
        patches = schema_text_patches([schema.row_values(r) for r in range(schema.nrows)])
        if not patches:
            return {"changed": 0, "backup": ""}
        snapshot = {s.name: [s.row_values(r) for r in range(s.nrows)] for s in book.sheets()}
    finally:
        book.release_resources()
    backup_dir = backup_root / (datetime.now().strftime("kis-schema-%Y%m%d-%H%M%S-") + uuid4().hex[:8])
    backup_dir.mkdir(parents=True, exist_ok=False)
    backup = backup_dir / path.name
    shutil.copy2(path, backup)
    temporary = path.with_name(f".{path.stem}.{uuid4().hex}.schema.xls")
    shutil.copy2(path, temporary)
    import pythoncom
    import win32com.client

    application = workbook = None
    pythoncom.CoInitialize()
    try:
        application = win32com.client.DispatchEx("Excel.Application")
        application.Visible = False
        application.DisplayAlerts = False
        workbook = application.Workbooks.Open(str(temporary))
        changed = patch_open_workbook_schema(workbook)
        workbook.Save()
        workbook.Close(False)
        workbook = None
        verified = xlrd.open_workbook(str(temporary))
        expected_schema = snapshot["t_Schema"]
        for row, column, value in patches:
            expected_schema[row - 1][column - 1] = value
        actual = {s.name: [s.row_values(r) for r in range(s.nrows)] for s in verified.sheets()}
        verified.release_resources()
        if actual != snapshot:
            raise ValueError("金蝶字段兼容修复检测到其它单元格变化，已保留原文件")
        os.replace(temporary, path)
        return {"changed": changed, "backup": str(backup)}
    finally:
        if workbook is not None:
            workbook.Close(False)
        if application is not None:
            application.Quit()
        pythoncom.CoUninitialize()
        temporary.unlink(missing_ok=True)
