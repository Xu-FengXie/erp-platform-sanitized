from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from statistics import mean
import sys
import tempfile
from time import perf_counter

from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.category_knowledge import (
    category_knowledge_statistics,
    invalidate_knowledge_index,
    rebuild_category_knowledge_cards,
)
from app.database import DB_PATH, PROJECT_DIR, SessionLocal
from app.main import MaterialClassificationRequest, material_intelligent_classification_data
from app.models import Material, MaterialCategoryKnowledgeCard


CURATED_CASES = [
    {
        "label": "企业级机械硬盘",
        "expected": "1.ELC.7.3.05",
        "payload": {
            "name": "企业级机械硬盘",
            "spec": "EX20000HD002A 20TB SATA 3.5英寸",
            "product_name": "Enterprise Hard Disk",
            "product_desc": "工业计算机数据存储",
            "brand": "Seagate",
        },
    },
    {
        "label": "服务器内存条",
        "expected": "1.ELC.7.3.04",
        "payload": {
            "name": "服务器内存条",
            "spec": "DDR5 ECC 4800 32GB DIMM",
            "product_name": "Memory Module",
            "product_desc": "服务器 RAM 扩展",
            "brand": "Kingston",
        },
    },
    {
        "label": "RAID控制卡",
        "expected": "1.ELC.7.3.10",
        "payload": {
            "name": "RAID卡",
            "spec": "EXRAID01-2IR PCIe NVMe RAID 0/1",
            "product_name": "RAID controller card",
            "product_desc": "M.2 SSD hardware RAID controller",
            "brand": "LSI",
        },
    },
    {
        "label": "服务器主板",
        "expected": "1.ELC.7.3.03",
        "payload": {
            "name": "服务器主板",
            "spec": "EXBOARD-01 LGA PCIe",
            "product_name": "Server Motherboard",
            "product_desc": "工业服务器主板",
            "brand": "Supermicro",
        },
    },
    {
        "label": "专业显卡",
        "expected": "1.ELC.7.3.06",
        "payload": {
            "name": "显卡",
            "spec": "DEMO GPU 01 20GB GDDR6",
            "product_name": "Graphics Card",
            "product_desc": "GPU accelerator",
            "brand": "NVIDIA",
        },
    },
    {
        "label": "电脑电源",
        "expected": "1.ELC.7.3.07",
        "payload": {
            "name": "电脑电源",
            "spec": "1200W 80 PLUS ATX",
            "product_name": "Power Supply",
            "product_desc": "computer PSU",
            "brand": "Great Wall",
        },
    },
]


def percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * ratio)))
    return ordered[index]


def selected_reference_materials(sample_size: int) -> list[dict[str, str]]:
    with SessionLocal() as session:
        cards = session.scalars(
            select(MaterialCategoryKnowledgeCard)
            .where(
                MaterialCategoryKnowledgeCard.active == 1,
                MaterialCategoryKnowledgeCard.terminal == 1,
                MaterialCategoryKnowledgeCard.material_sample_count > 0,
            )
            .order_by(MaterialCategoryKnowledgeCard.category_prefix)
        ).all()
        references: list[tuple[str, str]] = []
        for card in cards:
            rows = json.loads(card.representative_materials or "[]")
            if rows and rows[0].get("code"):
                references.append((card.category_prefix, rows[0]["code"]))
        if len(references) > sample_size:
            references = [
                references[min(len(references) - 1, int(index * len(references) / sample_size))]
                for index in range(sample_size)
            ]
        materials = {
            row.code: row
            for row in session.scalars(
                select(Material).where(Material.code.in_([code for _, code in references]))
            ).all()
        }
        return [
            {
                "expected_prefix": prefix,
                "code": code,
                "name": materials[code].name,
                "spec": materials[code].spec,
                "brand": materials[code].brand,
                "product_desc": materials[code].product_desc,
                "product_name": materials[code].product_name,
                "brand_en": materials[code].brand_en,
                "product_desc_en": materials[code].product_desc_en,
                "material_attr": materials[code].material_attr,
                "unit": materials[code].unit,
            }
            for prefix, code in references
            if code in materials
        ]


def backup_to_temporary_database() -> Path:
    handle = tempfile.NamedTemporaryFile(prefix="material-classification-eval-", suffix=".db", delete=False)
    handle.close()
    destination = Path(handle.name)
    source_connection = sqlite3.connect(DB_PATH)
    destination_connection = sqlite3.connect(destination)
    try:
        source_connection.backup(destination_connection)
    finally:
        destination_connection.close()
        source_connection.close()
    return destination


def classify_case(session, payload: dict[str, str], expected: str, label: str) -> dict[str, object]:
    request_values = dict(payload)
    request_values["material_attr"] = payload.get("material_attr") or "外购"
    request_values["unit"] = payload.get("unit") or "个"
    request_values["online"] = False
    request = MaterialClassificationRequest(**request_values)
    started = perf_counter()
    result = material_intelligent_classification_data(session, request)
    elapsed_ms = (perf_counter() - started) * 1000
    recommended = result.get("recommended_category") or {}
    candidate_prefixes = [
        (row.get("category") or {}).get("prefix", "")
        for row in result.get("candidates", [])[:3]
    ]
    return {
        "label": label,
        "expected_prefix": expected,
        "recommended_prefix": recommended.get("prefix", ""),
        "status": result.get("status", ""),
        "confidence_percent": (result.get("confidence") or {}).get("percent", 0),
        "top3_prefixes": candidate_prefixes,
        "top1_correct": recommended.get("prefix", "") == expected,
        "top3_correct": expected in candidate_prefixes,
        "elapsed_ms": round(elapsed_ms, 2),
        "retrieved_count": (result.get("knowledge") or {}).get("retrieved_count", 0),
        "scope_count": (result.get("knowledge") or {}).get("scope_count", 0),
    }


def summarize(rows: list[dict[str, object]]) -> dict[str, object]:
    total = len(rows)
    timings = [float(row["elapsed_ms"]) for row in rows]
    return {
        "total": total,
        "recommended": sum(bool(row["recommended_prefix"]) for row in rows),
        "top1_correct": sum(bool(row["top1_correct"]) for row in rows),
        "top1_rate": round(sum(bool(row["top1_correct"]) for row in rows) / total, 4) if total else 0,
        "top3_correct": sum(bool(row["top3_correct"]) for row in rows),
        "top3_rate": round(sum(bool(row["top3_correct"]) for row in rows) / total, 4) if total else 0,
        "average_ms": round(mean(timings), 2) if timings else 0,
        "p95_ms": round(percentile(timings, 0.95), 2),
        "average_retrieved_count": round(mean(float(row["retrieved_count"]) for row in rows), 1) if rows else 0,
        "average_scope_count": round(mean(float(row["scope_count"]) for row in rows), 1) if rows else 0,
    }


def evaluate(sample_size: int) -> dict[str, object]:
    references = selected_reference_materials(sample_size)
    temporary_database = backup_to_temporary_database()
    engine = create_engine(
        f"sqlite:///{temporary_database}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    try:
        with factory() as session:
            held_out_codes = [row["code"] for row in references]
            if held_out_codes:
                session.execute(delete(Material).where(Material.code.in_(held_out_codes)))
                session.commit()
            rebuild_category_knowledge_cards(session)
            session.commit()
            invalidate_knowledge_index()

            reference_rows = [
                classify_case(
                    session,
                    {
                        key: value
                        for key, value in row.items()
                        if key not in {"expected_prefix", "code"}
                    },
                    row["expected_prefix"],
                    f"{row['code']} {row['name']}",
                )
                for row in references
            ]
            curated_rows = [
                classify_case(session, case["payload"], case["expected"], case["label"])
                for case in CURATED_CASES
            ]
            return {
                "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "source_database": str(DB_PATH),
                "knowledge_stats": category_knowledge_statistics(session),
                "methodology": {
                    "reference_holdout": "每个抽样末级分类抽取一条代表物料，并在临时数据库删除后重建知识卡，再进行离线分类。",
                    "curated_cases": "覆盖硬盘、内存、RAID卡、主板、显卡和电脑电源的冲突场景。",
                    "limitation": "历史分类仍可能包含未被概念规则识别的错误，因此参考集指标不等同于人工标注准确率。",
                },
                "baseline": {
                    "description": "优化前20条近期物料自参考基线",
                    "average_ms": 2059.1,
                    "p95_ms": 2256.8,
                },
                "reference_holdout": {
                    "summary": summarize(reference_rows),
                    "failures": [row for row in reference_rows if not row["top1_correct"]],
                },
                "curated": {
                    "summary": summarize(curated_rows),
                    "rows": curated_rows,
                },
            }
    finally:
        engine.dispose()
        invalidate_knowledge_index()
        temporary_database.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="评估分类知识卡的离线准确性与速度")
    parser.add_argument("--sample-size", type=int, default=60)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = args.output or (
        PROJECT_DIR / "outputs" / f"classification_knowledge_evaluation_{datetime.now():%Y%m%d_%H%M%S}.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    report = evaluate(max(6, min(args.sample_size, 150)))
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(output)
    print(json.dumps({
        "reference_holdout": report["reference_holdout"]["summary"],
        "curated": report["curated"]["summary"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
