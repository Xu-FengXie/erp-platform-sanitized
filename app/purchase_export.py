from __future__ import annotations

from copy import copy
from io import BytesIO
from pathlib import Path
import re
from typing import Any, Iterable, Mapping

from openpyxl import load_workbook
from openpyxl.worksheet.cell_range import CellRange, MultiCellRange
from openpyxl.worksheet.datavalidation import DataValidation


PURCHASE_SHEET_NAME = "请购单"
PURCHASE_COLUMN_COUNT = 17
PURPOSE_COLUMN = 14
MATERIAL_COLUMNS = {
    3: "code",
    4: "name",
    5: "spec",
    6: "product_desc",
    7: "product_name",
    8: "product_desc_en",
    9: "brand",
    10: "brand_en",
    11: "unit",
}
REQUEST_COLUMNS = {
    2: "requester",
    12: "quantity",
    13: "required_date",
    14: "purpose",
    15: "remark",
    16: "new_code_flag",
    17: "proxy_purchase_flag",
}

PROJECT_LIST_SHEET_NAME = "项目清单"
PROJECT_NAME_LIST_COLUMN = 9
MATERIAL_DETAIL_SHEET_NAME = "物料明细"
CATEGORY_INDEX_SHEET_NAME = "分类索引"
MATERIAL_DETAIL_COLUMNS = (
    ("物料编码", "code"),
    ("物料名称", "name"),
    ("规格型号", "spec"),
    ("产品描述", "product_desc"),
    ("Product name", "product_name"),
    ("Product description", "product_desc_en"),
    ("商品品牌", "brand"),
    ("Brand", "brand_en"),
    ("计量单位组", "unit"),
    ("物料属性", "material_attr"),
)
PROJECT_DETAIL_COLUMNS = (
    ("项目代码", "project_code"),
    ("项目名称", "project_name"),
    ("立项时间", "start_date"),
    ("结项时间", "completion_date"),
    ("状态", "status"),
    ("审核人", "auditor"),
    ("原表代码", "source_code"),
)
LEGACY_BLANK_PLACEHOLDER_COLUMNS = {
    "物料分类": (7, 8, 9, 10, 11, 12, 14),
}


def item_value(item: Any, field: str) -> str:
    if isinstance(item, Mapping):
        value = item.get(field, "")
    else:
        value = getattr(item, field, "")
    return "" if value is None else str(value).strip()


def copy_row_format(sheet, source_row: int, target_row: int) -> None:
    for column in range(1, PURCHASE_COLUMN_COUNT + 1):
        source = sheet.cell(source_row, column)
        target = sheet.cell(target_row, column)
        if source.has_style:
            target._style = copy(source._style)
        if source.number_format:
            target.number_format = source.number_format
        target.protection = copy(source.protection)
        target.alignment = copy(source.alignment)
    sheet.row_dimensions[target_row].height = sheet.row_dimensions[source_row].height


def copy_lookup_row_format(sheet, source_row: int, target_row: int, column_count: int) -> None:
    for column in range(1, column_count + 1):
        source = sheet.cell(source_row, column)
        target = sheet.cell(target_row, column)
        if source.has_style:
            target._style = copy(source._style)
        if source.number_format:
            target.number_format = source.number_format
        target.protection = copy(source.protection)
        target.alignment = copy(source.alignment)
    sheet.row_dimensions[target_row].height = sheet.row_dimensions[source_row].height


def clear_lookup_values(sheet, column_count: int, target_last_row: int) -> None:
    previous_last_row = max(sheet.max_row, 1)
    if target_last_row > previous_last_row and previous_last_row >= 2:
        for row_index in range(previous_last_row + 1, target_last_row + 1):
            copy_lookup_row_format(sheet, previous_last_row, row_index, column_count)
    for row_index in range(2, max(previous_last_row, target_last_row) + 1):
        for column in range(1, column_count + 1):
            sheet.cell(row_index, column).value = None


def lookup_value(item: Any, field: str) -> str | None:
    value = item_value(item, field)
    return value or None


def refresh_material_detail_sheet(workbook, materials: Iterable[Any]) -> int:
    rows = sorted(list(materials), key=lambda item: item_value(item, "code"))
    sheet = (
        workbook[MATERIAL_DETAIL_SHEET_NAME]
        if MATERIAL_DETAIL_SHEET_NAME in workbook.sheetnames
        else workbook.create_sheet(MATERIAL_DETAIL_SHEET_NAME)
    )
    column_count = len(MATERIAL_DETAIL_COLUMNS)
    clear_lookup_values(sheet, column_count, max(2, len(rows) + 1))
    for column, (header, _) in enumerate(MATERIAL_DETAIL_COLUMNS, start=1):
        sheet.cell(1, column).value = header
    for row_index, item in enumerate(rows, start=2):
        for column, (_, field) in enumerate(MATERIAL_DETAIL_COLUMNS, start=1):
            sheet.cell(row_index, column).value = lookup_value(item, field)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:J{max(2, len(rows) + 1)}"
    return max(2, len(rows) + 1)


def refresh_material_lookup_formula_ranges(sheet, material_last_row: int) -> None:
    sheet_name = re.escape(MATERIAL_DETAIL_SHEET_NAME)
    range_pattern = re.compile(
        rf"((?:'{sheet_name}'|{sheet_name})!\$[A-Z]+\$2:\$[A-Z]+\$)\d+"
    )
    for row in sheet.iter_rows(min_row=2, min_col=4, max_col=11):
        for cell in row:
            formula = cell.value
            if not isinstance(formula, str) or not formula.startswith("="):
                continue
            if MATERIAL_DETAIL_SHEET_NAME not in formula:
                continue
            refreshed = range_pattern.sub(rf"\g<1>{material_last_row}", formula)
            cell.value = refreshed.replace(
                f"{MATERIAL_DETAIL_SHEET_NAME}!",
                f"'{MATERIAL_DETAIL_SHEET_NAME}'!",
            )


def refresh_project_detail_sheet(workbook, projects: Iterable[Any]) -> None:
    rows = sorted(list(projects), key=lambda item: item_value(item, "project_code"))
    selectable = [row for row in rows if bool(row.get("is_selectable"))] if rows and isinstance(rows[0], Mapping) else [
        row for row in rows if bool(getattr(row, "is_selectable", False))
    ]
    sheet = (
        workbook[PROJECT_LIST_SHEET_NAME]
        if PROJECT_LIST_SHEET_NAME in workbook.sheetnames
        else workbook.create_sheet(PROJECT_LIST_SHEET_NAME)
    )
    target_last_row = max(2, len(rows) + 1, len(selectable) + 1)
    clear_lookup_values(sheet, 9, target_last_row)
    for column, (header, _) in enumerate(PROJECT_DETAIL_COLUMNS, start=1):
        sheet.cell(1, column).value = header
    sheet.cell(1, 8).value = "用途可选"
    sheet.cell(1, 9).value = "用途下拉名称（系统）"
    for row_index, item in enumerate(rows, start=2):
        for column, (_, field) in enumerate(PROJECT_DETAIL_COLUMNS, start=1):
            sheet.cell(row_index, column).value = lookup_value(item, field)
        is_selectable = (
            bool(item.get("is_selectable"))
            if isinstance(item, Mapping)
            else bool(getattr(item, "is_selectable", False))
        )
        sheet.cell(row_index, 8).value = "是" if is_selectable else "否"
    for row_index, item in enumerate(selectable, start=2):
        sheet.cell(row_index, 9).value = lookup_value(item, "project_name")
    sheet.column_dimensions["I"].hidden = True
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:I{target_last_row}"


def clear_legacy_blank_placeholders(workbook) -> None:
    for sheet_name, columns in LEGACY_BLANK_PLACEHOLDER_COLUMNS.items():
        if sheet_name not in workbook.sheetnames:
            continue
        sheet = workbook[sheet_name]
        for row_index in range(2, sheet.max_row + 1):
            for column in columns:
                cell = sheet.cell(row_index, column)
                if str(cell.value or "").strip() == "41":
                    cell.value = None


def remove_category_index_sheet(workbook) -> None:
    if CATEGORY_INDEX_SHEET_NAME in workbook.sheetnames:
        workbook.remove(workbook[CATEGORY_INDEX_SHEET_NAME])


def extend_data_validations(sheet, original_last_row: int, target_last_row: int) -> None:
    if target_last_row <= original_last_row:
        return
    for validation in sheet.data_validations.dataValidation:
        ranges = []
        changed = False
        for original in validation.ranges.ranges:
            cell_range = CellRange(str(original))
            if cell_range.max_row == original_last_row and cell_range.min_row >= 2:
                cell_range.max_row = target_last_row
                changed = True
            ranges.append(cell_range)
        if changed:
            validation.sqref = MultiCellRange(ranges)


def extend_auto_filter(sheet, target_last_row: int) -> None:
    if not sheet.auto_filter.ref:
        return
    cell_range = CellRange(sheet.auto_filter.ref)
    cell_range.max_row = target_last_row
    cell_range.max_col = PURCHASE_COLUMN_COUNT
    sheet.auto_filter.ref = str(cell_range)


def remove_validation_columns(sheet, columns: set[int]) -> None:
    for validation in list(sheet.data_validations.dataValidation):
        retained = [
            CellRange(str(cell_range))
            for cell_range in validation.ranges.ranges
            if not any(cell_range.min_col <= column <= cell_range.max_col for column in columns)
        ]
        if retained:
            validation.sqref = MultiCellRange(retained)
        else:
            sheet.data_validations.dataValidation.remove(validation)


def remove_legacy_project_columns(sheet) -> None:
    project_code_header = item_value({"value": sheet.cell(1, 18).value}, "value")
    project_name_header = item_value({"value": sheet.cell(1, 19).value}, "value")
    if project_code_header == "项目代码" and project_name_header == "项目名称":
        remove_validation_columns(sheet, {18, 19})
        sheet.delete_cols(18, 2)


def ensure_project_selection_validation(workbook, sheet, target_last_row: int) -> None:
    if PROJECT_LIST_SHEET_NAME not in workbook.sheetnames:
        return
    project_sheet = workbook[PROJECT_LIST_SHEET_NAME]
    project_last_row = max(
        (
            row
            for row in range(2, project_sheet.max_row + 1)
            if project_sheet.cell(row, PROJECT_NAME_LIST_COLUMN).value
        ),
        default=1,
    )
    remove_validation_columns(sheet, {PURPOSE_COLUMN})
    if project_last_row < 2:
        return

    source = f'=INDIRECT("\'{PROJECT_LIST_SHEET_NAME}\'!$I$2:$I${project_last_row}")'
    validation = DataValidation(type="list", formula1=source, allow_blank=False)
    validation.add(f"N2:N{max(2, target_last_row)}")
    validation.showInputMessage = True
    validation.promptTitle = "请选择已立项项目"
    validation.prompt = "用途必须从项目名称下拉清单中选择。"
    validation.showErrorMessage = True
    validation.errorStyle = "stop"
    validation.errorTitle = "项目不在已立项清单中"
    validation.error = "只能从已立项项目名称下拉清单中选择，不能输入清单外项目。"
    sheet.add_data_validation(validation)


def allow_exported_values_in_detail_validation(sheet) -> None:
    for validation in sheet.data_validations.dataValidation:
        covers_material_details = any(
            cell_range.min_col <= 4 and cell_range.max_col >= 11
            for cell_range in validation.ranges.ranges
        )
        if validation.type != "custom" or not covers_material_details:
            continue
        validation.formula1 = (
            'OR(AND($P2<>"是",OR(_xlfn.ISFORMULA(D2),'
            'AND($C2<>"",LEN(TRIM(D2))>0))),'
            'AND($P2="是",LEN(TRIM(D2))>0))'
        )


def build_purchase_request_workbook(
    template_path: Path,
    materials: Iterable[Any],
    *,
    material_master: Iterable[Any] | None = None,
    project_master: Iterable[Any] | None = None,
) -> BytesIO:
    path = Path(template_path)
    if not path.is_file():
        raise FileNotFoundError(path)

    rows = list(materials)
    workbook = load_workbook(path)
    if PURCHASE_SHEET_NAME not in workbook.sheetnames:
        raise ValueError(f"模板缺少工作表：{PURCHASE_SHEET_NAME}")
    sheet = workbook[PURCHASE_SHEET_NAME]
    remove_category_index_sheet(workbook)
    clear_legacy_blank_placeholders(workbook)
    if material_master is not None:
        material_last_row = refresh_material_detail_sheet(workbook, material_master)
        refresh_material_lookup_formula_ranges(sheet, material_last_row)
    if project_master is not None:
        refresh_project_detail_sheet(workbook, project_master)
    remove_legacy_project_columns(sheet)
    original_last_row = max(sheet.max_row, 2)
    target_last_row = max(original_last_row, len(rows) + 1)

    if target_last_row > original_last_row:
        for row_index in range(original_last_row + 1, target_last_row + 1):
            copy_row_format(sheet, original_last_row, row_index)
        extend_data_validations(sheet, original_last_row, target_last_row)
    extend_auto_filter(sheet, target_last_row)
    allow_exported_values_in_detail_validation(sheet)
    ensure_project_selection_validation(workbook, sheet, target_last_row)

    for sequence, item in enumerate(rows, start=1):
        row_index = sequence + 1
        for column in range(1, PURCHASE_COLUMN_COUNT + 1):
            sheet.cell(row_index, column).value = None
        sheet.cell(row_index, 1).value = sequence
        for column, field in MATERIAL_COLUMNS.items():
            sheet.cell(row_index, column).value = item_value(item, field)
        for column, field in REQUEST_COLUMNS.items():
            value = (
                item_value(item, "project_name") or item_value(item, field)
                if field == "purpose"
                else item_value(item, field)
            )
            if value:
                sheet.cell(row_index, column).value = value

    calculation = getattr(workbook, "calculation", None)
    if calculation is not None:
        calculation.fullCalcOnLoad = True
        calculation.forceFullCalc = True
        calculation.calcMode = "auto"

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer
