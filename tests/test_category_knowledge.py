import unittest
from unittest.mock import patch

from fastapi import BackgroundTasks
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.category_knowledge import (
    build_category_knowledge_card,
    category_knowledge_card_to_dict,
    category_knowledge_statistics,
    enrich_category_knowledge_card,
    rebuild_category_knowledge_cards,
    retrieve_category_knowledge,
)
from app.database import Base
from app.main import (
    CategoryCreateRequest,
    ClassificationKnowledgeRebuildRequest,
    MaterialClassificationRequest,
    MaterialCreateRequest,
    MaterialSuggestRequest,
    classification_knowledge_card_detail,
    classification_knowledge_cards,
    create_category,
    create_material,
    infer_material_category,
    material_classification_candidates,
    material_intelligent_classification_data,
    rebuild_classification_knowledge,
)
from app.models import (
    Material,
    MaterialCategory,
    MaterialCategoryClassificationRule,
    MaterialCategoryKnowledgeCard,
)


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)()


def add_category(session, prefix, name, full_name, parent_prefix=""):
    session.add(MaterialCategory(
        prefix=prefix,
        name=name,
        full_name=full_name,
        parent_prefix=parent_prefix,
        level=len(prefix.split(".")),
    ))


def add_material(
    session,
    code,
    category_prefix,
    name,
    spec,
    *,
    description="",
    product_name="",
    brand="",
    status="使用中",
):
    session.add(Material(
        code=code,
        name=name,
        full_name=f"{category_prefix}_{name}",
        spec=spec,
        brand=brand,
        product_desc=description,
        product_name=product_name,
        brand_en="",
        product_desc_en="",
        material_attr="外购",
        unit="个",
        category_prefix=category_prefix,
        category_full_name=category_prefix,
        serial_number=int(code.split(".")[-1]),
        serial_width=len(code.split(".")[-1]),
        normalized_name="".join(name.split()).casefold(),
        normalized_spec="".join(spec.split()).casefold(),
        normalized_brand="".join(brand.split()).casefold(),
        material_status=status,
    ))


class CategoryKnowledgeCardTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        add_category(self.session, "1", "原材料", "原材料")
        add_category(self.session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(self.session, "1.ELC.7", "计算机类", "原材料_电气类_计算机类", "1.ELC")
        add_category(self.session, "1.ELC.7.3", "主机部件", "原材料_电气类_计算机类_主机部件", "1.ELC.7")
        add_category(
            self.session,
            "1.ELC.7.3.04",
            "内存卡（RAM）",
            "原材料_电气类_计算机类_主机部件_内存卡（RAM）",
            "1.ELC.7.3",
        )
        add_category(
            self.session,
            "1.ELC.7.3.05",
            "存储硬盘",
            "原材料_电气类_计算机类_主机部件_存储硬盘",
            "1.ELC.7.3",
        )
        add_category(
            self.session,
            "1.ELC.7.3.06",
            "磁带存储设备",
            "原材料_电气类_计算机类_主机部件_磁带存储设备",
            "1.ELC.7.3",
        )
        self.session.add_all([
            MaterialCategoryClassificationRule(
                category_prefix="1.ELC.7.3.04",
                aliases="内存条\nRAM\nMemory Module",
                positive_keywords="DDR4\nDDR5\nDIMM",
                negative_keywords="硬盘\nSSD\nSATA\nNVMe",
            ),
            MaterialCategoryClassificationRule(
                category_prefix="1.ELC.7.3.05",
                aliases="硬盘\n机械硬盘\n固态硬盘\nHard Disk\nSSD\nHDD",
                positive_keywords="SATA\nSAS\nNVMe\nM.2\nTB",
                negative_keywords="RAM\nDDR\nDIMM\n内存条",
            ),
        ])
        add_material(
            self.session,
            "1.ELC.7.3.05.001",
            "1.ELC.7.3.05",
            "机械硬盘",
            "EX8000HD000A",
            description="SATA 8TB 3.5英寸，用于工业计算机数据存储",
            product_name="Hard Disk",
            brand="希捷",
        )
        add_material(
            self.session,
            "1.ELC.7.3.05.002",
            "1.ELC.7.3.05",
            "报废硬盘",
            "OLD-DISK",
            description="历史禁用型号",
            status="已禁用",
        )
        add_material(
            self.session,
            "1.ELC.7.3.04.001",
            "1.ELC.7.3.04",
            "内存条",
            "DDR4-3200-32G",
            description="DDR4 DIMM 32GB，用于工控机内存扩展",
            product_name="Memory Module",
            brand="金士顿",
        )
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_build_card_contains_required_sections_and_excludes_disabled_materials(self):
        card = build_category_knowledge_card(self.session, "1.ELC.7.3.05")
        self.session.commit()

        self.assertIsInstance(card, MaterialCategoryKnowledgeCard)
        self.assertIn("SATA", card.essential_attributes)
        self.assertIn("计算机类", card.technical_domain)
        self.assertIn("存储硬盘", card.standard_classification)
        self.assertIn("数据存储", card.typical_uses)
        self.assertEqual(card.material_sample_count, 1)
        self.assertNotIn("OLD-DISK", card.search_text)
        first_version = card.version

        rebuilt = build_category_knowledge_card(self.session, "1.ELC.7.3.05")
        self.assertEqual(rebuilt.id, card.id)
        self.assertEqual(rebuilt.version, first_version)

    def test_retrieval_distinguishes_storage_from_memory(self):
        rebuild_category_knowledge_cards(self.session)
        self.session.commit()

        storage = retrieve_category_knowledge(self.session, {
            "name": "企业级机械硬盘",
            "spec": "EX20000HD002A 20TB SATA 3.5英寸",
            "product_name": "Enterprise Hard Disk",
            "product_desc": "用于工业计算机海量数据存储",
            "brand": "希捷",
        })
        memory = retrieve_category_knowledge(self.session, {
            "name": "服务器内存条",
            "spec": "DDR5 64GB ECC DIMM",
            "product_name": "Memory Module",
        })

        self.assertEqual(storage[0]["category_prefix"], "1.ELC.7.3.05")
        self.assertEqual(memory[0]["category_prefix"], "1.ELC.7.3.04")
        self.assertNotIn("1.ELC.7.3.04", {row["category_prefix"] for row in storage})

    def test_empty_terminal_category_can_be_retrieved_from_its_knowledge_card(self):
        rebuild_category_knowledge_cards(self.session)
        self.session.commit()

        matches = retrieve_category_knowledge(self.session, {
            "name": "磁带存储设备",
            "spec": "LTO-9",
            "product_desc": "离线归档备份",
        })

        self.assertEqual(matches[0]["category_prefix"], "1.ELC.7.3.06")
        self.assertEqual(matches[0]["material_sample_count"], 0)
        self.assertIn("知识卡", " ".join(matches[0]["reasons"]))

    def test_rebuild_creates_one_card_for_every_category(self):
        result = rebuild_category_knowledge_cards(self.session)
        count = len(self.session.scalars(select(MaterialCategoryKnowledgeCard)).all())

        self.assertEqual(result["total"], 7)
        self.assertEqual(count, 7)
        self.assertEqual(result["terminal"], 3)

    def test_classifier_uses_knowledge_scope_and_reports_knowledge_evidence(self):
        rebuild_category_knowledge_cards(self.session)
        self.session.commit()
        payload = MaterialClassificationRequest(
            name="企业级硬盘",
            spec="EX20000HD002A 20TB SATA",
            product_name="Enterprise Hard Disk",
            product_desc="3.5英寸工业计算机数据存储",
            brand="希捷",
            material_attr="外购",
            unit="个",
            online=False,
        )
        matches = retrieve_category_knowledge(self.session, payload)
        scope = {row["category_prefix"] for row in matches}

        candidates = material_classification_candidates(
            self.session,
            payload,
            category_prefix_scope=scope,
            knowledge_matches=matches,
            limit=10,
        )
        result = material_intelligent_classification_data(self.session, payload)

        self.assertEqual(candidates[0]["category"]["prefix"], "1.ELC.7.3.05")
        self.assertGreater(candidates[0]["knowledge_score"], 0)
        self.assertIn("知识卡", " ".join(candidates[0]["reasons"]))
        self.assertTrue(result["knowledge"]["enabled"])
        self.assertGreater(result["knowledge"]["retrieved_count"], 0)
        self.assertEqual(result["recommended_category"]["prefix"], "1.ELC.7.3.05")

    def test_classifier_prefilters_unrelated_materials_inside_knowledge_scope(self):
        for index in range(180):
            add_material(
                self.session,
                f"1.ELC.7.3.05.{100 + index:03d}",
                "1.ELC.7.3.05",
                "测试支架",
                f"FRAME-{index:03d}",
                description="不相关的机械安装结构",
                product_name="Mounting Frame",
            )
        self.session.commit()
        rebuild_category_knowledge_cards(self.session)
        self.session.commit()
        payload = MaterialClassificationRequest(
            name="企业级机械硬盘",
            spec="EX8000HD000A 8TB SATA",
            product_name="Enterprise Hard Disk",
            product_desc="工业计算机数据存储",
            brand="希捷",
            online=False,
        )
        matches = retrieve_category_knowledge(self.session, payload)

        with patch(
            "app.main.material_category_match_score",
            wraps=material_classification_candidates.__globals__["material_category_match_score"],
        ) as score_spy:
            candidates = material_classification_candidates(
                self.session,
                payload,
                category_prefix_scope={"1.ELC.7.3.05"},
                knowledge_matches=matches,
                limit=5,
            )

        self.assertEqual(candidates[0]["category"]["prefix"], "1.ELC.7.3.05")
        self.assertEqual(candidates[0]["matched_material"]["code"], "1.ELC.7.3.05.001")
        self.assertLess(score_spy.call_count, 30)

    def test_encoding_suggestion_inference_reuses_knowledge_scope(self):
        rebuild_category_knowledge_cards(self.session)
        self.session.commit()
        payload = MaterialSuggestRequest(
            name="企业级硬盘",
            spec="EX20000HD002A 20TB SATA",
            product_name="Enterprise Hard Disk",
            product_desc="3.5英寸工业计算机数据存储",
            brand="希捷",
            material_attr="外购",
            unit="个",
        )

        with patch(
            "app.main.material_classification_candidates",
            wraps=material_classification_candidates,
        ) as candidate_spy:
            result = infer_material_category(self.session, payload, None)

        self.assertIsNotNone(result)
        self.assertEqual(result["category"].prefix, "1.ELC.7.3.05")
        self.assertTrue(candidate_spy.call_args.kwargs["category_prefix_scope"])
        self.assertTrue(candidate_spy.call_args.kwargs["knowledge_matches"])

    def test_online_enrichment_is_bounded_and_keeps_provenance(self):
        build_category_knowledge_card(self.session, "1.ELC.7.3.05")
        calls = []

        def fake_search(query, limit):
            calls.append((query, limit))
            return [
                {
                    "title": f"Enterprise storage {index}",
                    "url": f"https://example.test/storage/{len(calls)}/{index}",
                    "snippet": "SAS SATA NVMe enterprise hard disk for industrial data storage",
                }
                for index in range(6)
            ]

        result = enrich_category_knowledge_card(
            self.session,
            "1.ELC.7.3.05",
            search_fetcher=fake_search,
        )
        card_data = category_knowledge_card_to_dict(result["card"])
        online_rows = [
            row for row in card_data["evidence_sources"]
            if row.get("kind") == "online"
        ]

        self.assertLessEqual(len(calls), 2)
        self.assertTrue(all(limit <= 4 for _, limit in calls))
        self.assertGreater(len(online_rows), 0)
        self.assertLessEqual(len(online_rows), 8)
        self.assertTrue(all(row.get("query") for row in online_rows))
        self.assertTrue(all(row.get("collected_at") for row in online_rows))
        self.assertEqual(result["status"], "已获取")

    def test_online_enrichment_failure_keeps_existing_card_and_evidence(self):
        original = build_category_knowledge_card(
            self.session,
            "1.ELC.7.3.05",
            online_evidence=[{
                "channel": "轻量搜索",
                "source": "既有证据",
                "title": "Existing storage reference",
                "url": "https://example.test/existing",
                "snippet": "enterprise disk",
                "query": "existing query",
                "collected_at": "2026-07-30T10:00:00+08:00",
            }],
        )
        original_hash = original.content_hash

        def failing_search(query, limit):
            raise RuntimeError("offline")

        result = enrich_category_knowledge_card(
            self.session,
            "1.ELC.7.3.05",
            search_fetcher=failing_search,
        )
        online_rows = [
            row for row in category_knowledge_card_to_dict(result["card"])["evidence_sources"]
            if row.get("kind") == "online"
        ]

        self.assertIn("本地数据", result["status"])
        self.assertEqual(len(online_rows), 1)
        self.assertEqual(result["card"].content_hash, original_hash)

    def test_online_enrichment_discards_irrelevant_search_results(self):
        build_category_knowledge_card(self.session, "1.ELC.7.3.05")

        def mixed_search(query, limit):
            return [
                {
                    "title": "Television forum discussion",
                    "url": "https://example.test/unrelated",
                    "snippet": "weather and television programme comments",
                },
                {
                    "title": "Enterprise Hard Disk Guide",
                    "url": "https://example.test/storage",
                    "snippet": "SAS SATA HDD for industrial data storage",
                },
            ]

        result = enrich_category_knowledge_card(
            self.session,
            "1.ELC.7.3.05",
            search_fetcher=mixed_search,
        )
        online_rows = [
            row
            for row in category_knowledge_card_to_dict(result["card"])["evidence_sources"]
            if row.get("kind") == "online"
        ]

        self.assertEqual(result["evidence_count"], 1)
        self.assertGreaterEqual(result["discarded_count"], 1)
        self.assertEqual([row["url"] for row in online_rows], ["https://example.test/storage"])

    def test_category_creation_refreshes_new_and_parent_knowledge_cards(self):
        result = create_category(
            CategoryCreateRequest(
                parent_prefix="1.ELC.7.3",
                name="光盘驱动器",
                code_segment="07",
            ),
            self.session,
        )

        self.assertEqual(result["prefix"], "1.ELC.7.3.07")
        prefixes = set(self.session.scalars(select(MaterialCategoryKnowledgeCard.category_prefix)).all())
        self.assertIn("1.ELC.7.3", prefixes)
        self.assertIn("1.ELC.7.3.07", prefixes)

    def test_category_creation_queues_online_enrichment_after_response(self):
        background_tasks = BackgroundTasks()
        create_category(
            CategoryCreateRequest(
                parent_prefix="1.ELC.7.3",
                name="光盘驱动器",
                code_segment="07",
            ),
            self.session,
            background_tasks,
        )

        self.assertEqual(len(background_tasks.tasks), 1)

    def test_material_creation_refreshes_category_knowledge_card(self):
        result = create_material(
            MaterialCreateRequest(
                category_prefix="1.ELC.7.3.06",
                code="1.ELC.7.3.06.001",
                name="磁带存储设备",
                spec="LTO-9",
                brand="IBM",
                product_desc="用于工业数据离线归档备份",
                product_name="Tape Storage Drive",
                brand_en="IBM",
                product_desc_en="Offline industrial data archive storage",
                material_attr="外购",
                unit="个",
                force=True,
            ),
            self.session,
        )
        card = self.session.scalar(
            select(MaterialCategoryKnowledgeCard).where(
                MaterialCategoryKnowledgeCard.category_prefix == "1.ELC.7.3.06"
            )
        )

        self.assertEqual(result["code"], "1.ELC.7.3.06.001")
        self.assertIsNotNone(card)
        self.assertEqual(card.material_sample_count, 1)
        self.assertIn("LTO-9", card.specification_features)

    def test_material_creation_trims_boundary_whitespace_from_all_text_fields(self):
        result = create_material(
            MaterialCreateRequest(
                category_prefix="\u200b 1.ELC.7.3.06 \u3000",
                code="\ufeff1.ELC.7.3.06.002\u200b",
                name="\u200b 磁盘 阵列 \u200b",
                spec="\t RAID 10 \r\n",
                brand="\u00a0 IBM \u3000",
                product_desc="\n 工业 数据存储 \t",
                product_name="\u200b Disk Array \u200b",
                brand_en="\ufeff IBM \u200b",
                product_desc_en="\u3000 Industrial data storage \u00a0",
                material_attr="\t 外购 \n",
                unit="\u200b 个 \u200b",
                force=True,
            ),
            self.session,
        )

        self.assertEqual(result["code"], "1.ELC.7.3.06.002")
        self.assertEqual(result["name"], "磁盘 阵列")
        self.assertEqual(result["spec"], "RAID 10")
        self.assertEqual(result["brand"], "IBM")
        self.assertEqual(result["product_desc"], "工业 数据存储")
        self.assertEqual(result["product_name"], "Disk Array")
        self.assertEqual(result["brand_en"], "IBM")
        self.assertEqual(result["product_desc_en"], "Industrial data storage")
        self.assertEqual(result["material_attr"], "外购")
        self.assertEqual(result["unit"], "个")

    def test_knowledge_management_api_helpers_rebuild_list_and_read_cards(self):
        rebuilt = rebuild_classification_knowledge(
            ClassificationKnowledgeRebuildRequest(prefixes=[]),
            self.session,
        )
        listing = classification_knowledge_cards(
            query="硬盘",
            terminal_only=True,
            page=1,
            page_size=20,
            session=self.session,
        )
        detail = classification_knowledge_card_detail("1.ELC.7.3.05", self.session)

        self.assertEqual(rebuilt["total"], 7)
        self.assertEqual(listing["total"], 1)
        self.assertEqual(listing["items"][0]["category_prefix"], "1.ELC.7.3.05")
        self.assertEqual(detail["category_prefix"], "1.ELC.7.3.05")
        self.assertTrue(detail["essential_attributes"])

    def test_cached_knowledge_index_survives_commit_and_detach(self):
        rebuild_category_knowledge_cards(self.session)
        first = retrieve_category_knowledge(self.session, {
            "name": "机械硬盘",
            "spec": "SATA 8TB",
        })
        self.session.commit()
        self.session.expunge_all()

        second = retrieve_category_knowledge(self.session, {
            "name": "固态硬盘",
            "spec": "NVMe 2TB",
        })

        self.assertEqual(first[0]["category_prefix"], "1.ELC.7.3.05")
        self.assertEqual(second[0]["category_prefix"], "1.ELC.7.3.05")

    def test_full_rebuild_prefetches_data_instead_of_querying_per_category(self):
        for index in range(20):
            add_category(
                self.session,
                f"1.ELC.7.3.{20 + index}",
                f"测试分类{index}",
                f"原材料_电气类_计算机类_主机部件_测试分类{index}",
                "1.ELC.7.3",
            )
        self.session.commit()
        select_count = 0

        def count_selects(conn, cursor, statement, parameters, context, executemany):
            nonlocal select_count
            if statement.lstrip().upper().startswith("SELECT"):
                select_count += 1

        bind = self.session.get_bind()
        event.listen(bind, "before_cursor_execute", count_selects)
        try:
            rebuild_category_knowledge_cards(self.session)
        finally:
            event.remove(bind, "before_cursor_execute", count_selects)

        self.assertLessEqual(select_count, 12)

    def test_knowledge_statistics_use_two_database_queries(self):
        rebuild_category_knowledge_cards(self.session)
        select_count = 0

        def count_selects(conn, cursor, statement, parameters, context, executemany):
            nonlocal select_count
            if statement.lstrip().upper().startswith("SELECT"):
                select_count += 1

        bind = self.session.get_bind()
        event.listen(bind, "before_cursor_execute", count_selects)
        try:
            stats = category_knowledge_statistics(self.session)
        finally:
            event.remove(bind, "before_cursor_execute", count_selects)

        self.assertEqual(stats["terminal_coverage"], 1.0)
        self.assertLessEqual(select_count, 2)

    def test_conflicting_historical_samples_are_quarantined_from_knowledge(self):
        add_category(
            self.session,
            "1.ELC.7.3.07",
            "光驱（Optical Drive）",
            "原材料_电气类_计算机类_主机部件_光驱（Optical Drive）",
            "1.ELC.7.3",
        )
        add_category(
            self.session,
            "1.ELC.7.3.08",
            "扩展卡",
            "原材料_电气类_计算机类_主机部件_扩展卡",
            "1.ELC.7.3",
        )
        add_material(
            self.session,
            "1.ELC.7.3.07.001",
            "1.ELC.7.3.07",
            "RAID卡",
            "EXRAID01-2IR",
            product_name="RAID controller card",
            description="PCIe NVMe RAID controller",
        )
        add_material(
            self.session,
            "1.ELC.7.3.08.001",
            "1.ELC.7.3.08",
            "RS232串口卡",
            "PCIE-1620",
            product_name="Serial expansion card",
            description="PCIe expansion card",
        )
        self.session.commit()

        rebuild_category_knowledge_cards(self.session)
        optical_card = self.session.scalar(
            select(MaterialCategoryKnowledgeCard).where(
                MaterialCategoryKnowledgeCard.category_prefix == "1.ELC.7.3.07"
            )
        )
        evidence = category_knowledge_card_to_dict(optical_card)["evidence_sources"]
        local_evidence = next(row for row in evidence if row.get("kind") == "local_material")
        matches = retrieve_category_knowledge(self.session, {
            "name": "RAID卡",
            "spec": "EXRAID01-2IR PCIe NVMe",
            "product_name": "RAID controller card",
        })

        self.assertEqual(optical_card.material_sample_count, 0)
        self.assertEqual(optical_card.review_status, "数据冲突")
        self.assertEqual(local_evidence["excluded_count"], 1)
        self.assertNotIn("EXRAID01-2IR", optical_card.search_text)
        self.assertEqual(matches[0]["category_prefix"], "1.ELC.7.3.08")

    def test_concept_match_can_retrieve_an_empty_terminal_category(self):
        add_category(
            self.session,
            "1.ELC.7.3.07",
            "光驱（Optical Drive）",
            "原材料_电气类_计算机类_主机部件_光驱（Optical Drive）",
            "1.ELC.7.3",
        )
        add_category(
            self.session,
            "1.ELC.7.3.08",
            "扩展卡",
            "原材料_电气类_计算机类_主机部件_扩展卡",
            "1.ELC.7.3",
        )
        self.session.commit()
        rebuild_category_knowledge_cards(self.session)

        matches = retrieve_category_knowledge(self.session, {
            "name": "RAID卡",
            "spec": "EXRAID01-2IR PCIe NVMe",
            "product_name": "RAID controller card",
        })

        self.assertEqual(matches[0]["category_prefix"], "1.ELC.7.3.08")
        self.assertIn("技术概念一致", matches[0]["reasons"])


if __name__ == "__main__":
    unittest.main()
