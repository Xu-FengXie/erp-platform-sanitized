# BOM Dashboard Drilldown Design

## Goal

Make every BOM summary metric actionable, export the exact result currently shown, reduce the terminal-BOM specification column width, and add focused BOM-rule validation without changing imported BOM records.

## Interaction

- Render each top metric as a button.
- Clicking a metric loads its detail view into the existing `#bomResultPanel` and scrolls that panel into view.
- Supported metrics: all rows, BOM list, independent assemblies, unique components, unmatched rows, status rows, and rule issues.
- Keep direct composition and terminal explosion as separate views selected from the BOM tree.
- Add one `导出当前表格` button beside the result title. The lower export button uses the same active-view logic.

## Backend

- Add a shared dashboard-detail builder so screen and export use one calculation path.
- BOM and assembly views are derived from current `BomItem` records.
- Unique components are grouped by material code, or by normalized name/spec/brand when code is blank.
- Rule issues cover: missing revision, missing/invalid quantity, missing unit, self-reference, exact duplicate line, unmatched material master, and circular reference.
- Add dashboard export and terminal-summary export endpoints; direct rows continue using the existing BOM export endpoint.

## Layout

- Add a fixed terminal table `colgroup`.
- Set specification to 220 px with wrapping.
- Keep source path wider because it carries the multilevel trace.
- Preserve responsive table scrolling and avoid page-level horizontal overflow.

## BOM Governance Basis

- Multi-level explosion keeps assemblies in structural context and multiplies required quantities through levels.
- Revision/effectivity and controlled changes are BOM governance concerns; this iteration surfaces missing revision and preserves existing change records without adding a full ECO workflow.
- Material master remains the authority for component name, model, brand, and unit.

## Verification

- Unit-test metric counts, component grouping, rule issues, and generated workbooks.
- Static-test clickable cards, active-view export routing, and terminal specification width.
- Browser-test all metric cards, terminal export, desktop/mobile layout, and console errors.
