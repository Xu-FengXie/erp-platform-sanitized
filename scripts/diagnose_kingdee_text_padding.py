"""Read-only evidence for whitespace introduced across KIS import workbooks."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

import xlrd


def inspect(path: Path) -> dict:
    result = {"path": str(path), "exists": path.is_file()}
    if not path.is_file():
        return result
    content = path.read_bytes()
    result.update(size=len(content), sha256=hashlib.sha256(content).hexdigest())
    book = xlrd.open_workbook(file_contents=content)
    sheets = []
    for sheet in book.sheets():
        headers = [str(v).strip().lstrip("'") for v in sheet.row_values(0)] if sheet.nrows else []
        counts: Counter = Counter()
        samples = []
        first_rows = []
        for row in range(1, sheet.nrows):
            cells = {}
            for col, value in enumerate(sheet.row_values(row)):
                header = headers[col]
                if header in {"代码", "名称", "规格型号", "产品描述", "Product name", "Product description", "供应商", "供应商名称", "Brand"}:
                    if row < 4:
                        cells[header] = {"value": value, "length": len(value) if isinstance(value, str) else None}
                    if isinstance(value, str) and value != value.strip():
                        counts[header] += 1
                        if len(samples) < 20:
                            samples.append({"row": row + 1, "header": header, "length": len(value), "trimmed_length": len(value.strip()), "value": value[:90], "tail_codes": [ord(c) for c in value[-12:]]})
            if row < 4:
                first_rows.append(cells)
        sheets.append({"name": sheet.name, "rows": sheet.nrows, "columns": sheet.ncols, "first_rows": first_rows, "padding_counts": dict(counts), "samples": samples})
    result["sheets"] = sheets
    return result


if __name__ == "__main__":
    import sys
    print(json.dumps([inspect(Path(p)) for p in sys.argv[1:]], ensure_ascii=True, indent=2))
