"""Clean unit labels in KIS material exports without changing other fields."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
import shutil
from typing import Any
from uuid import uuid4

from app.coding import clean_text
from app.kingdee_purchase_request import normalize_unit


Snapshot = dict[str, list[list[Any]]]
Patches = dict[str, list[tuple[int, int, str]]]
UNIT_HEADER = re.compile(
    r"^(?:单位|计量单位组|(?:基本|采购|销售|生产|库存)?计量单位|条码标签打印单位|电子秤导出单位)"
    r"(?:_(?:FName|FGroupName))?$"
)


def unit_cell_patches(snapshot: Snapshot) -> Patches:
    captions: dict[str, dict[str, str]] = {}
    schema = snapshot.get("t_Schema", [])
    if schema:
        columns = {clean_text(value): i for i, value in enumerate(schema[0])}
        if {"FType", "FFieldName", "FCaption", "FPage"}.issubset(columns):
            for row in schema[1:]:
                if clean_text(row[columns["FType"]]) != "FieldInfo":
                    continue
                try:
                    page = f"Page{int(float(row[columns['FPage']]))}"
                except (TypeError, ValueError):
                    continue
                captions.setdefault(page, {})[clean_text(row[columns["FFieldName"]])] = clean_text(row[columns["FCaption"]])
    patches: Patches = {}
    for name, rows in snapshot.items():
        if name == "t_Schema" or not rows:
            continue
        unit_columns = []
        for column, header in enumerate(rows[0]):
            label = clean_text(header)
            for field, caption in sorted(captions.get(name, {}).items(), key=lambda item: len(item[0]), reverse=True):
                if field and (label == field or label.startswith(field + "_")):
                    label = caption + label[len(field):]
                    break
            if UNIT_HEADER.fullmatch(label):
                unit_columns.append(column)
        for row_number, row in enumerate(rows[1:], start=2):
            for column in unit_columns:
                value = row[column] if column < len(row) else None
                if isinstance(value, str) and not value.startswith("="):
                    normalized = normalize_unit(value)
                    if value != normalized:
                        patches.setdefault(name, []).append((row_number, column + 1, normalized))
    return patches


def _snapshot(path: Path, *, xlsx: bool) -> Snapshot:
    if xlsx:
        from openpyxl import load_workbook

        book = load_workbook(BytesIO(path.read_bytes()), data_only=False)
        try:
            return {sheet.title: [list(row) for row in sheet.values] for sheet in book}
        finally:
            book.close()
    import xlrd

    book = xlrd.open_workbook(str(path))
    try:
        return {sheet.name: [sheet.row_values(row) for row in range(sheet.nrows)] for sheet in book.sheets()}
    finally:
        book.release_resources()


def _write_patches(path: Path, patches: Patches, *, xlsx: bool) -> None:
    if xlsx:
        from openpyxl import load_workbook

        book = load_workbook(BytesIO(path.read_bytes()), data_only=False)
        try:
            for name, changes in patches.items():
                for row, column, value in changes:
                    book[name].cell(row, column).value = value
            book.save(path)
        finally:
            book.close()
        return
    import pythoncom
    import win32com.client

    application = workbook = None
    pythoncom.CoInitialize()
    try:
        application = win32com.client.DispatchEx("Excel.Application")
        application.Visible = False
        application.DisplayAlerts = False
        application.EnableEvents = False
        application.AutomationSecurity = 3
        workbook = application.Workbooks.Open(str(path), UpdateLinks=0, ReadOnly=False)
        for name, changes in patches.items():
            sheet = workbook.Worksheets(name)
            # Batch adjacent changed cells; never rewrite untouched columns or formulas.
            ordered = sorted(changes, key=lambda item: (item[1], item[0]))
            index = 0
            while index < len(ordered):
                row, column, value = ordered[index]
                values = [(value,)]
                end = index + 1
                while end < len(ordered) and ordered[end][:2] == (row + len(values), column):
                    values.append((ordered[end][2],))
                    end += 1
                sheet.Range(sheet.Cells(row, column), sheet.Cells(row + len(values) - 1, column)).Value2 = tuple(values)
                index = end
        workbook.Save()
    finally:
        try:
            if workbook is not None:
                workbook.Close(False)
        finally:
            try:
                if application is not None:
                    application.Quit()
            finally:
                pythoncom.CoUninitialize()


def clean_material_export_units(path: Path, backup_root: Path) -> dict[str, Any]:
    """Back up, patch a temporary copy, verify all cell values, then replace."""
    path = path.resolve()
    original_hash = hashlib.sha256(path.read_bytes()).digest()
    with path.open("rb") as stream:
        xlsx = stream.read(2) == b"PK"
    try:
        snapshot = _snapshot(path, xlsx=xlsx)
    except Exception as exc:
        raise ValueError(f"无法读取金蝶物料引出文件，未修改原文件：{path}") from exc
    patches = unit_cell_patches(snapshot)
    count = sum(len(changes) for changes in patches.values())
    if not count:
        return {"changed_cells": 0, "backup": ""}
    backup_dir = backup_root.resolve() / (datetime.now().strftime("kis-material-units-%Y%m%d-%H%M%S-") + uuid4().hex[:8])
    backup_dir.mkdir(parents=True, exist_ok=False)
    backup = backup_dir / path.name
    shutil.copy2(path, backup)
    temporary = path.with_name(f".{path.stem}.{uuid4().hex}.units{path.suffix}")
    try:
        shutil.copy2(path, temporary)
        _write_patches(temporary, patches, xlsx=xlsx)
        expected = deepcopy(snapshot)
        for name, changes in patches.items():
            for row, column, value in changes:
                expected[name][row - 1][column - 1] = value
        if _snapshot(temporary, xlsx=xlsx) != expected:
            raise ValueError("金蝶物料单位清理校验失败，已保留原文件")
        if hashlib.sha256(path.read_bytes()).digest() != original_hash:
            raise ValueError("金蝶物料引出文件在清理期间被更新，已保留原文件，请重新刷新")
        os.replace(temporary, path)
    except PermissionError as exc:
        raise ValueError(f"金蝶物料引出文件被占用，已保留原文件，请关闭表格后重试：{path}") from exc
    finally:
        temporary.unlink(missing_ok=True)
    return {"changed_cells": count, "backup": str(backup)}
