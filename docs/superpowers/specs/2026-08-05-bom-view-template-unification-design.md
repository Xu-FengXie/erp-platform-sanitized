# BOM View And Template Unification Design

## Goal

Unify BOM browsing and export around two views: an expandable multi-level BOM and an aggregated comprehensive BOM. Both views use material-master attributes and the same column order, while exports use a live standard workbook stored under `data/demo/bom`.

## View Model

- Remove the existing flat multi-level button and implementation entry from the BOM structure toolbar.
- Rename the existing expandable single-level tree button to `多级BOM`.
- Keep `综合BOM` for terminal-material aggregation.
- Use this common display order: material code, name, specification, description, Product name, Product description, supplier, Brand, quantity, unit, master-data check. The multi-level tree retains indentation and an edit action; master-data check is always the last data column.
- Comprehensive BOM no longer exposes occurrence count or source path.

## Data Source

Material name, specification, description, Product name, Product description, Chinese supplier/brand, English Brand and unit are resolved by material code from the `materials` table. Imported BOM text remains structural input; it does not override matched material-master attributes.

## Export And Template

- `多级BOM` export writes the hierarchy into a `多级BOM` sheet and includes the root row.
- `综合BOM` export writes aggregated terminal demand into a `综合BOM` sheet.
- Both exports include a live `物料数据库` sheet and a live `BOM索引` sheet.
- The standard template is `data/demo/bom-template.xlsx`. It has `使用说明`, `多级BOM`, `综合BOM`, `BOM索引` and `物料数据库` sheets.
- A content digest of material and BOM master data controls regeneration. Downloads and exports always use the current digest, so material/BOM edits appear without manually rebuilding the template.

## Compatibility

Existing BOM import parsers, approval, Kingdee export, change history and source refresh behavior remain intact. The old `/api/bom/multilevel` endpoint may remain for compatibility, but the duplicate UI control is removed.

## Verification

Automated tests cover toolbar labels, unified columns, master-data enrichment, template sheets, current-view export and regeneration after a BOM/material change. Browser verification covers both views, left/right width allocation, export action and console errors. The generated template is reopened, inspected and rendered before delivery.
