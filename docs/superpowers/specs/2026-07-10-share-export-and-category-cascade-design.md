# Share Export And Category Cascade Design

## Goal

Improve material-code suggestion entry on both the main platform and the read-only share page without changing existing database write permissions.

## User Experience

- The share page exposes an `导出建议请购单` button beside `生成建议`.
- The button exports the currently generated suggestion rows into the existing purchase-request workbook template. It never writes materials or categories to the database.
- The share-page usage instructions are collapsed on first load and remain available through the native disclosure control.
- Material category selection uses simultaneous cascading selects. The first select lists only root categories; each selection reveals one select for the selected category's direct children. Changing an earlier level removes all later selections and reloads the next level.
- The same category selector is used by the main single-material form, main batch-suggestion rows, and share batch-suggestion rows.
- Imported raw values remain available to the suggestion engine so existing full material codes and pending-code markers continue to be detected.

## Data Flow

The category control uses the existing `/api/category-children` endpoint and keeps a hidden `category_prefix` input as the form contract. The export action collects each active row plus its rendered `suggested_code`, posts these read-only values to a dedicated export endpoint, and downloads a workbook generated from `物料采购申请模板_7.10.xlsx`.

## Error Handling

- Export stays disabled until at least one suggestion row has a generated code.
- Rows without a generated code are excluded from export.
- The API rejects empty exports and reports missing template errors using existing API error conventions.
- Category loading errors remain visible inside the selector and in the page status area.

## Verification

- Node tests cover simultaneous level selects, main/share selector wiring, collapsed instructions, and share export wiring.
- Python tests cover exporting unsaved suggestion rows and read-only access to the export endpoint.
- Browser checks cover the main single form and share batch form at desktop width.
