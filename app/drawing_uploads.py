"""Stage uploaded drawing packages without changing the drawing library."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import shutil
import time
import uuid
import zipfile
from typing import Any, Iterable

from app.drawing_import import ARCHIVE_SUFFIXES, SUPPORTED_FILE_TYPES, _seven_zip_path

MAX_FILES = 5000
MAX_EXPANDED_BYTES = 2 * 1024 ** 3


def archive_member_path(name: str) -> PurePosixPath:
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or ".." in path.parts or re.match(r"^[A-Za-z]:", normalized) or ":" in normalized:
        raise ValueError("压缩包包含越界路径")
    return path


def extract_package(archive: Path, destination: Path) -> None:
    """Validate member paths and size before extracting ZIP/RAR/7z locally."""
    destination.mkdir(parents=True, exist_ok=True)
    if archive.suffix.lower() == ".zip":
        with zipfile.ZipFile(archive) as package:
            members = package.infolist()
            if len(members) > MAX_FILES or sum(item.file_size for item in members) > MAX_EXPANDED_BYTES:
                raise ValueError("压缩包解压后超过 5000 个文件或 2GB，请分批导入")
            for item in members:
                archive_member_path(item.filename)
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise ValueError("压缩包包含不支持的符号链接")
            package.extractall(destination)
        return
    seven_zip = _seven_zip_path()
    if not seven_zip:
        raise ValueError("未安装 7-Zip，暂不能识别 RAR/7z 压缩包")
    listing = subprocess.run([seven_zip, "l", "-slt", "-ba", "-sccUTF-8", "-p", str(archive)],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if listing.returncode:
        raise ValueError("压缩包无法读取，可能已损坏或带有密码")
    blocks = re.split(r"\r?\n\s*\r?\n", listing.stdout)
    size = count = 0
    for block in blocks:
        metadata = dict(line.split(" = ", 1) for line in block.splitlines() if " = " in line)
        if "Path" not in metadata:
            continue
        archive_member_path(metadata["Path"])
        if any(key in metadata for key in ("Symbolic Link", "Hard Link")) or "L" in metadata.get("Attributes", ""):
            raise ValueError("压缩包包含不支持的链接")
        size += int(metadata.get("Size", "0") or 0)
        count += 1
    if count > MAX_FILES or size > MAX_EXPANDED_BYTES:
        raise ValueError("压缩包解压后超过 5000 个文件或 2GB，请分批导入")
    extracted = subprocess.run([seven_zip, "x", "-y", "-p", "-sccUTF-8", f"-o{destination}", str(archive)],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if extracted.returncode:
        raise ValueError("压缩包解压失败，可能已损坏或带有密码")


def stage_uploads(root: Path, uploads: Iterable[tuple[str, bytes]]) -> tuple[str, list[dict[str, Any]]]:
    root.mkdir(parents=True, exist_ok=True)
    for old in root.iterdir():
        if old.is_dir() and re.fullmatch(r"[a-f0-9]{32}", old.name) and time.time() - old.stat().st_mtime > 24 * 3600:
            shutil.rmtree(old, ignore_errors=True)
    token = uuid.uuid4().hex
    directory = root / token
    directory.mkdir(parents=True)
    entries: list[dict[str, Any]] = []
    total_bytes = 0

    def visit(filename: str, content: bytes, source: str, depth: int = 0) -> None:
        nonlocal total_bytes
        if len(entries) >= MAX_FILES:
            raise ValueError("单次最多导入 5000 个文件，请分批导入")
        suffix = Path(filename).suffix.lower()
        if suffix in ARCHIVE_SUFFIXES:
            if depth >= 3:
                entries.append({"filename": source, "error": "嵌套压缩包超过三层，请解压后导入"})
                return
            archive = directory / f"archive-{uuid.uuid4().hex}{suffix}"
            archive.write_bytes(content)
            destination = archive.with_suffix("")
            try:
                extract_package(archive, destination)
                candidates = [path for path in destination.rglob("*") if path.is_file()
                              and path.suffix.lower() in SUPPORTED_FILE_TYPES.keys() | ARCHIVE_SUFFIXES]
                if not candidates:
                    raise ValueError("压缩包内没有 PDF、DWG、STEP 图纸")
                for path in sorted(candidates):
                    if path.is_symlink() or destination.resolve() not in path.resolve().parents:
                        raise ValueError("压缩包包含越界路径")
                    visit(path.name, path.read_bytes(), f"{source}!{path.relative_to(destination)}", depth + 1)
            except (ValueError, OSError, zipfile.BadZipFile, subprocess.TimeoutExpired) as exc:
                entries.append({"filename": source, "error": str(exc)})
            return
        if suffix not in SUPPORTED_FILE_TYPES or not content:
            entries.append({"filename": source, "error": "文件为空或格式不支持，请选择 PDF、DWG、STEP 或 ZIP/RAR/7z"})
            return
        total_bytes += len(content)
        if total_bytes > MAX_EXPANDED_BYTES:
            raise ValueError("本批次图纸超过 2GB，请分批导入")
        stored_name = f"{uuid.uuid4().hex}{suffix}"
        stored = directory / stored_name
        stored.write_bytes(content)
        # Re-read staged bytes so hashing matches what confirmation/download will consume.
        # Hash the same readable bytes that confirmation/download will later consume.
        canonical_content = stored.read_bytes()
        unreadable_header = canonical_content.startswith(b"%DEMO-UNREADABLE")
        if unreadable_header and SUPPORTED_FILE_TYPES[suffix] != "step":
            entries.append({"filename": source, "file_type": SUPPORTED_FILE_TYPES[suffix],
                            "error": "文件无法读取，请提供经授权导出的标准格式文件。"})
            return
        entries.append({"filename": source, "original_filename": Path(filename).name,
                        "stored_name": stored_name, "sha256": hashlib.sha256(canonical_content).hexdigest(),
                        "file_type": SUPPORTED_FILE_TYPES[suffix], "file_size": len(canonical_content),
                        "unreadable_header": unreadable_header})

    for filename, content in uploads:
        visit(filename, content, filename)
    return token, entries


def save_manifest(directory: Path, manifest: dict[str, Any]) -> None:
    (directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
