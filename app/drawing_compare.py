"""Local, conservative content fingerprints; matches always require human review."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ALGORITHM = "drawing-content-v2"
_WORKERS = threading.BoundedSemaphore(2)


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def _pdf_summary(path: Path) -> dict[str, Any]:
    import pymupdf

    pages = []
    with pymupdf.open(stream=path.read_bytes(), filetype="pdf") as document:
        if document.needs_pass or not 0 < len(document) <= 100:
            raise ValueError("PDF加密或超过100页，请人工核对")
        for page in document:
            # Exact pixels, not perceptual similarity: tiny visible changes must not be ignored.
            if page.rect.width * page.rect.height * (200 / 72) ** 2 > 80_000_000:
                raise ValueError("PDF页面过大，请人工核对")
            image = page.get_pixmap(dpi=200, colorspace=pymupdf.csRGB, alpha=False, annots=True)
            pages.append({"size": list(page.rect), "crop": list(page.cropbox), "rotation": page.rotation,
                          "pixels": [image.width, image.height, hashlib.sha256(image.samples).hexdigest()],
                          "text": page.get_text("words")})
    return {"digest": _digest(pages), "detail": f"PDF共{len(pages)}页，200 DPI逐页像素及文字位置核对"}


def _step_summary(path: Path) -> dict[str, Any]:
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepTools import BRepTools
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_FACE, TopAbs_EDGE, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone or reader.TransferRoots() == 0:
        raise ValueError("STEP模型读取失败或未包含可读取的几何体")
    shape = reader.OneShape()
    if shape.IsNull() or not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError("STEP几何体无效，请人工核对")
    counts = []
    for kind in (TopAbs_SOLID, TopAbs_FACE, TopAbs_EDGE):
        explorer, count = TopExp_Explorer(shape, kind), 0
        while explorer.More():
            count += 1
            explorer.Next()
        counts.append(count)
    if counts[1] == 0:
        raise ValueError("STEP缺少曲面，无法比较完整模型")
    # Canonical kernel BREP includes surfaces, curves, topology and tolerances; no STEP headers/IDs.
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "shape.brep"
        BRepTools.Write_s(shape, str(target))
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
    return {"digest": digest, "detail": f"STEP几何摘要：{counts[0]}实体/{counts[1]}面/{counts[2]}边（含曲面、拓扑及公差）"}


def _dwg_summary(path: Path) -> dict[str, Any]:
    converter = os.environ.get("DRAWING_DWGREAD") or shutil.which("dwgread")
    if not converter:
        candidate = ROOT / "tools" / "libredwg-0.14" / "dwgread.exe"
        converter = str(candidate) if candidate.is_file() else ""
    if not converter:
        raise ValueError("未配置LibreDWG，无法比对DWG几何摘要")
    result = subprocess.run([converter, "-O", "JSON", str(path)], capture_output=True,
                            timeout=45, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    diagnostic = result.stderr.decode("utf-8", errors="replace").lower()
    if result.returncode or any(word in diagnostic for word in (
            "error", "unsupported", "unhandled", "unknown", "unimplemented", "skipping")):
        raise ValueError("DWG含无法完整解析的对象或转换异常，请人工核对")
    document = json.loads(result.stdout)
    objects = document.get("OBJECTS", [])
    if any(any(word in str(obj.get("entity", obj.get("object", ""))).upper()
               for word in ("PROXY", "UNKNOWN", "UNDERLAY", "IMAGE", "VBA")) for obj in objects):
        raise ValueError("DWG含代理或外部图像对象，请人工核对")
    embedded = [obj for obj in objects if str(obj.get("entity", "")).startswith("OLE")]
    if any(not obj.get("data") for obj in embedded):
        raise ValueError("DWG嵌入对象数据不完整，请人工核对")
    if any(obj.get("xref_pname") or obj.get("is_xref") or obj.get("blkisxref") for obj in objects):
        raise ValueError("DWG含外部参照，不能仅凭当前文件判断重复")
    count = sum("entity" in obj for obj in objects)
    if count == 0:
        raise ValueError("DWG未解析到图形实体，请人工核对")
    geometry_objects = {"LAYER", "LTYPE", "STYLE", "DIMSTYLE", "BLOCK_HEADER", "MATERIAL", "UCS", "VIEW", "VPORT"}
    ignored = {"index", "handle", "size", "bitsize", "address", "preview", "preview_size", "preview_exists"}
    # Keep references and their order conservatively. Renumbered object handles may yield a
    # false difference, but cannot hide a changed dimension/style by dropping its reference.
    normalized = [{key: value for key, value in obj.items() if key not in ignored}
                  for obj in objects if "entity" in obj or obj.get("object") in geometry_objects]
    header = {key: value for key, value in document.get("HEADER", {}).items()
              if key.startswith("DIM") or key in {"INSUNITS", "MEASUREMENT", "LTSCALE", "LUNITS", "LUPREC"}}
    summary = {"objects": normalized, "units_and_dimensions": header}
    return {"digest": _digest(summary), "detail": f"DWG几何摘要：{count}个实体，含图块、文字、标注及图层样式"
            + (f"；{len(embedded)}个嵌入对象按完整数据比较" if embedded else "")}


def fingerprint(path: Path, file_type: str, cache_dir: Path) -> dict[str, Any]:
    """Run heavyweight/native parsers outside the web process; cache only successes."""
    try:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache = cache_dir / f"{ALGORITHM}-{file_type}-{digest}.json"
        if cache.is_file():
            return json.loads(cache.read_text(encoding="utf-8"))
        with _WORKERS:
            result = subprocess.run([sys.executable, "-m", "app.drawing_compare", file_type, str(path.resolve())],
                                    cwd=ROOT, capture_output=True, timeout=75,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            return {"available": False, "detail": "比对进程未完成，请人工核对"}
        summary = json.loads(result.stdout.decode("utf-8").split("DRAWING_RESULT:")[-1])
        if summary.get("available"):
            temporary = cache.with_suffix(f".{threading.get_ident()}.tmp")
            temporary.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
            temporary.replace(cache)
        return summary
    except subprocess.TimeoutExpired:
        return {"available": False, "detail": "内容比对超时，请人工核对"}
    except (OSError, ValueError) as exc:
        return {"available": False, "detail": f"无法比对：{str(exc)[:160]}"}


def step_file_comparison() -> dict[str, str]:
    return {"result": "未进行内容比对", "detail": "STEP仅按原文件归档，不读取模型内容；仅校验文件字节，字节不同按升版处理，请人工核对"}


def compare_files(new_path: Path, old_path: Path, file_type: str, cache_dir: Path) -> dict[str, Any]:
    if file_type == "step":
        return step_file_comparison()
    new = fingerprint(new_path, file_type, cache_dir)
    old = fingerprint(old_path, file_type, cache_dir) if new.get("available") else new
    if not new.get("available") or not old.get("available"):
        return {"result": "无法比对", "detail": new["detail"] if not new.get("available") else old["detail"]}
    same = new["digest"] == old["digest"]
    return {"result": "内容重复但文件字节不同" if same else "内容有差异", "detail": new["detail"]}


if __name__ == "__main__":
    try:
        summary = {"pdf": _pdf_summary, "step": _step_summary, "dwg": _dwg_summary}[sys.argv[1]](Path(sys.argv[2]))
        result = {"available": True, **summary}
    except Exception as exc:
        result = {"available": False, "detail": f"无法比对：{str(exc)[:180]}"}
    print("DRAWING_RESULT:" + json.dumps(result, ensure_ascii=True))
