import unittest
from difflib import SequenceMatcher
from unittest.mock import Mock, patch

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import (
    CategorySuggestRequest,
    BatchMaterialSuggestRequest,
    MaterialClassificationRequest,
    MaterialClassificationFeedbackRequest,
    MaterialCreateRequest,
    MaterialSuggestRequest,
    category_duplicates,
    create_material,
    material_classification_candidates,
    material_intelligent_classification_data,
    material_online_evidence_score,
    record_material_classification_feedback,
    material_suggestion_data,
    material_suggest_with_defaults,
    share_readonly_allowed,
    suggest_category,
    text_match_score,
)
from app.classification_learning import classification_experience_match_score
from app.classification_rules import ensure_default_classification_rules
from app.models import Material, MaterialCategory, MaterialClassificationExperience, MaterialManagementDetail
from app.material_intelligence import fetch_bing_rss, supplier_provider


class MaterialOnlineSearchCacheTests(unittest.TestCase):
    def test_repeated_online_search_reuses_the_cached_result(self):
        response = Mock()
        response.content = b"<rss><channel><item><title>Servo motor</title><link>https://example.com</link><description>Industrial servo motor</description></item></channel></rss>"
        response.raise_for_status.return_value = None

        fetch_bing_rss.cache_clear()
        with patch("app.material_intelligence.httpx.get", return_value=response) as request:
            first = fetch_bing_rss("MISUMI servo motor", 4)
            second = fetch_bing_rss("MISUMI servo motor", 4)

        self.assertEqual(first, second)
        self.assertEqual(request.call_count, 1)
        fetch_bing_rss.cache_clear()


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return session_factory()


def add_category(session, prefix, name, full_name, parent_prefix=None):
    session.add(
        MaterialCategory(
            prefix=prefix,
            name=name,
            full_name=full_name,
            parent_prefix=parent_prefix,
            level=len(prefix.split(".")),
        )
    )


def add_material(
    session,
    code,
    category_prefix,
    name,
    spec,
    brand="无",
    unit="PCS",
    product_name="",
    product_desc="",
    brand_en="",
    product_desc_en="",
):
    session.add(
        Material(
            code=code,
            name=name,
            full_name=f"{category_prefix}_{name}",
            spec=spec,
            brand=brand,
            product_desc=product_desc,
            product_name=product_name,
            brand_en=brand_en,
            product_desc_en=product_desc_en,
            material_attr="外购",
            unit=unit,
            category_prefix=category_prefix,
            category_full_name=category_prefix,
            serial_number=int(code.split(".")[-1]),
            serial_width=len(code.split(".")[-1]),
            normalized_name="".join(name.split()).casefold(),
            normalized_spec="".join(spec.split()).casefold(),
            normalized_brand="".join(brand.split()).casefold(),
        )
    )


class ClassificationCheckTests(unittest.TestCase):
    def test_text_match_score_keeps_existing_fuzzy_threshold_and_score(self):
        for query, value in (("abcxyz", "abcxyq"), ("diskdrive", "memorycard")):
            ratio = SequenceMatcher(None, query, value).ratio()
            expected = ratio * 28 if ratio >= 0.58 else 0.0
            self.assertAlmostEqual(
                text_match_score(query, value, exact=36, contains=28, fuzzy=28),
                expected,
            )

    def test_public_classification_payloads_reject_oversized_fields_and_batches(self):
        with self.assertRaises(ValidationError):
            MaterialClassificationRequest(name="X" * 501)
        with self.assertRaises(ValidationError):
            BatchMaterialSuggestRequest(
                items=[MaterialSuggestRequest(name=f"物料{index}") for index in range(501)]
            )

    def test_ambiguous_terminal_candidates_require_manual_confirmation(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.2", "连接器", "原材料_电气类_连接器", "1.ELC")
        add_category(session, "1.ELC.2.1", "圆形连接器", "原材料_电气类_连接器_圆形连接器", "1.ELC.2")
        add_category(session, "1.ELC.2.1.01", "连接头A", "原材料_电气类_连接器_圆形连接器_连接头A", "1.ELC.2.1")
        add_category(session, "1.ELC.2.1.02", "连接头B", "原材料_电气类_连接器_圆形连接器_连接头B", "1.ELC.2.1")
        add_material(session, "1.ELC.2.00.01.001", "1.ELC.2.1.01", "航空连接头", "M12-通用")
        add_material(session, "1.ELC.2.00.02.001", "1.ELC.2.1.02", "航空连接头", "M12-通用")
        session.commit()

        result = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(name="航空连接头", spec="M12-通用", online=False),
        )

        self.assertEqual(result["hierarchy"]["stop_reason"], "同级候选接近")
        self.assertIsNone(result["recommended_category"])
        self.assertEqual(result["status"], "需人工确认")
        self.assertEqual(result["selection_check"]["status"], "待确认")

    def test_connector_pin_count_excludes_conflicting_terminal_categories(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.2", "连接器", "原材料_电气类_连接器", "1.ELC")
        add_category(session, "1.ELC.2.1", "圆形连接器", "原材料_电气类_连接器_圆形连接器", "1.ELC.2")
        for suffix, pin_count in (("02", 2), ("04", 4), ("05", 5), ("08", 8)):
            prefix = f"1.ELC.2.1.{suffix}"
            add_category(
                session,
                prefix,
                f"M12航插连接头{pin_count}PIN连接器",
                f"原材料_电气类_连接器_圆形连接器_M12航插连接头{pin_count}PIN连接器",
                "1.ELC.2.1",
            )
            add_material(session, f"{prefix}.001", prefix, "M12航空插头", f"M12-{pin_count}芯-直母")
        session.commit()

        result = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="M12航空插头",
                spec="M12-8芯-直母(焊接式)",
                product_desc="M12航空插头，8芯，中继母头",
                online=False,
            ),
        )

        self.assertEqual(result["recommended_category"]["prefix"], "1.ELC.2.1.08")
        self.assertIn("针芯数量匹配", result["candidates"][0]["reasons"])
        self.assertNotIn("1.ELC.2.1.02", {row["category"]["prefix"] for row in result["candidates"]})

    def test_default_rules_distinguish_linear_supply_and_dac_network_cable(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.3", "电源类", "原材料_电气类_电源类", "1.ELC")
        add_category(session, "1.ELC.3.3", "电源模块", "原材料_电气类_电源类_电源模块", "1.ELC.3")
        add_category(session, "1.ELC.3.3.01", "直流电源模块", "原材料_电气类_电源类_电源模块_直流电源模块", "1.ELC.3.3")
        add_category(session, "1.ELC.7", "计算机类", "原材料_电气类_计算机类", "1.ELC")
        add_category(session, "1.ELC.7.3", "主机模块", "原材料_电气类_计算机类_主机模块", "1.ELC.7")
        add_category(session, "1.ELC.7.3.07", "电源供应器（PSU）", "原材料_电气类_计算机类_主机模块_电源供应器（PSU）", "1.ELC.7.3")
        add_category(session, "1.ELC.7.4", "网络模块", "原材料_电气类_计算机类_网络模块", "1.ELC.7")
        add_category(session, "1.ELC.7.4.03", "网络类", "原材料_电气类_计算机类_网络模块_网络类", "1.ELC.7.4")
        session.commit()
        ensure_default_classification_rules(session)
        session.commit()

        linear = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="线性电源",
                spec="25W TALEMA",
                product_name="Linear Power Supply",
                product_desc="STUDER900稳压线性电源模块",
                online=False,
            ),
        )
        dac = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="万兆DAC线缆",
                spec="DEMO-DAC-SFP-2M",
                product_name="10G DAC Cable",
                product_desc="SFP+ Direct Attach Cable 10G",
                online=False,
            ),
        )

        self.assertEqual(linear["recommended_category"]["prefix"], "1.ELC.3.3.01")
        self.assertEqual(dac["recommended_category"]["prefix"], "1.ELC.7.4.03")

    def test_signal_converter_semantics_outweigh_short_model_code_fragment(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.4", "逻辑控制及运动控制类", "原材料_电气类_逻辑控制及运动控制类", "1.ELC")
        add_category(session, "1.ELC.4.9", "其它", "原材料_电气类_逻辑控制及运动控制类_其它", "1.ELC.4")
        add_category(
            session,
            "1.ELC.4.9.02",
            "信号转换模块",
            "原材料_电气类_逻辑控制及运动控制类_其它_信号转换模块",
            "1.ELC.4.9",
        )
        add_category(session, "1.OPT", "光学类", "原材料_光学类", "1")
        add_category(session, "1.OPT.4", "光学模块", "原材料_光学类_光学模块", "1.OPT")
        add_category(session, "1.OPT.4.2", "样例光学模块", "原材料_光学类_光学模块_样例光学模块", "1.OPT.4")
        add_category(
            session,
            "1.OPT.4.2.03",
            "样例光学配件",
            "原材料_光学类_光学模块_样例光学模块_样例光学配件",
            "1.OPT.4.2",
        )
        add_material(
            session,
            "1.ELC.4.9.02.004",
            "1.ELC.4.9.02",
            "差分转集电极模块",
            "DEMO-D2C-01",
            product_name="Differential to Collector Module",
            product_desc="单通道差分转集电极，12V推挽输出",
        )
        add_material(
            session,
            "1.OPT.4.2.03.001",
            "1.OPT.4.2.03",
            "样例光学配件",
            "C2",
        )
        session.commit()
        ensure_default_classification_rules(session)
        session.commit()

        result = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="集电极转差分",
                spec="DEMO-C2D-01",
                product_name="Collector pole shift differential",
                product_desc="单通道集电极转差分；3.3V输入；3.3VRS422输出",
                product_desc_en="1-channel collector to differential; 3.3V input; 3.3V RS422 output",
                online=False,
            ),
        )

        self.assertEqual(result["recommended_category"]["prefix"], "1.ELC.4.9.02")
        self.assertIn("分类知识正向匹配", result["candidates"][0]["reasons"])
        self.assertNotIn(
            "1.OPT.4.2.03",
            {item["category"]["prefix"] for item in result["candidates"]},
        )

    def test_polarizing_prism_maps_to_existing_polarizing_beamsplitter_category(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.OPT", "光学类", "原材料_光学类", "1")
        add_category(session, "1.OPT.7", "光学元件(单片)", "原材料_光学类_光学元件(单片)", "1.OPT")
        add_category(session, "1.OPT.7.4", "棱镜", "原材料_光学类_光学元件(单片)_棱镜", "1.OPT.7")
        add_category(
            session,
            "1.OPT.7.4.05",
            "偏振分束镜",
            "原材料_光学类_光学元件(单片)_棱镜_偏振分束镜",
            "1.OPT.7.4",
        )
        add_material(
            session,
            "1.OPT.7.4.05.004",
            "1.OPT.7.4.05",
            "偏振分光棱镜",
            "PBS-DEMO-01",
            product_name="Polarizing Beamsplitter Cube",
            product_desc="示例偏振分光棱镜",
        )
        session.commit()
        ensure_default_classification_rules(session)
        session.commit()

        result = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="偏振分光棱镜",
                spec="DEMO-OPT-93-1018A",
                brand="示例光学",
                product_name="Polarizing beamsplitter prism",
                product_desc="光学偏振分光器件，标准通光口径示例",
                product_desc_en="optical polarizing splitter sample, standard aperture",
                online=False,
            ),
        )

        self.assertEqual(result["recommended_category"]["prefix"], "1.OPT.7.4.05")
        self.assertFalse(result["need_new_category"])
        self.assertIn("分类知识正向匹配", result["candidates"][0]["reasons"])

    def test_category_rules_override_conflicting_historical_materials(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.7", "计算机类", "原材料_电气类_计算机类", "1.ELC")
        add_category(session, "1.ELC.7.3", "主机模块", "原材料_电气类_计算机类_主机模块", "1.ELC.7")
        add_category(
            session,
            "1.ELC.7.3.04",
            "内存卡（RAM）",
            "原材料_电气类_计算机类_主机模块_内存卡（RAM）",
            "1.ELC.7.3",
        )
        add_category(
            session,
            "1.ELC.7.3.05",
            "存储硬盘",
            "原材料_电气类_计算机类_主机模块_存储硬盘",
            "1.ELC.7.3",
        )
        add_material(
            session,
            "1.ELC.7.3.04.001",
            "1.ELC.7.3.04",
            "数据存储设备",
            "EX8000HD000A",
            brand="SEAGATE",
            product_name="Storage device",
            product_desc="SATA 8TB，3.5英寸",
        )
        session.commit()
        ensure_default_classification_rules(session)
        session.commit()

        result = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="数据存储设备",
                spec="EX8000HD000B",
                product_name="Storage device",
                product_desc="SATA 8TB，3.5英寸",
                brand="SEAGATE",
                online=False,
            ),
        )

        self.assertEqual(result["recommended_category"]["prefix"], "1.ELC.7.3.05")
        self.assertIn("分类知识正向匹配", result["candidates"][0]["reasons"])

    def test_bilingual_fields_count_once_in_local_classification_score(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(
            session,
            "1.ELC.5",
            "光电传感器",
            "原材料_电气类_光电传感器",
            "1.ELC",
        )
        add_material(
            session,
            "1.ELC.5.001",
            "1.ELC.5",
            "光电传感器",
            "DEMO-FS-11N",
            brand="示例传感器",
            brand_en="Example Sensor",
            product_name="Photoelectric Sensor",
            product_desc="数字输出型",
            product_desc_en="Digital output type",
        )
        session.commit()

        chinese_only = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="光电传感器",
                spec="DEMO-FS-11N",
                brand="示例传感器",
                product_desc="数字输出型",
                unit="PCS",
                online=False,
            ),
        )
        bilingual = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="光电传感器",
                spec="DEMO-FS-11N",
                brand="示例传感器",
                brand_en="Example Sensor",
                product_name="Photoelectric Sensor",
                product_desc="数字输出型",
                product_desc_en="Digital output type",
                unit="PCS",
                online=False,
            ),
        )

        self.assertEqual(
            chinese_only["candidates"][0]["local_score"],
            bilingual["candidates"][0]["local_score"],
        )
        self.assertEqual(
            chinese_only["candidates"][0]["score"],
            bilingual["candidates"][0]["score"],
        )
        self.assertEqual(
            chinese_only["confidence"]["percent"],
            bilingual["confidence"]["percent"],
        )

    def test_bilingual_fields_count_once_in_classification_experience_score(self):
        experience = MaterialClassificationExperience(
            fingerprint="bilingual-score-test",
            category_prefix="1.ELC.5",
            name="光电传感器",
            spec="",
            brand="示例传感器",
            product_desc="数字输出型",
            product_name="Photoelectric Sensor",
            brand_en="Example Sensor",
            product_desc_en="Digital output type",
            material_attr="外购",
            trust_level=50,
            confirmed_count=1,
            correction_count=0,
            active=1,
        )
        chinese_score, _ = classification_experience_match_score(
            MaterialClassificationRequest(
                name="光电传感器",
                brand="示例传感器",
                product_desc="数字输出型",
                material_attr="外购",
            ),
            experience,
        )
        bilingual_score, bilingual_reasons = classification_experience_match_score(
            MaterialClassificationRequest(
                name="光电传感器",
                product_name="Photoelectric Sensor",
                brand="示例传感器",
                brand_en="Example Sensor",
                product_desc="数字输出型",
                product_desc_en="Digital output type",
                material_attr="外购",
            ),
            experience,
        )

        self.assertEqual(chinese_score, bilingual_score)
        self.assertEqual(bilingual_reasons.count("品名经验匹配"), 1)

    def test_online_bilingual_name_evidence_uses_the_stronger_match_only(self):
        material = Material(
            name="硬盘",
            product_name="Hard Disk",
            spec="",
            brand="",
            brand_en="",
        )
        category = MaterialCategory(prefix="1.ELC.7.3.05", name="存储设备", full_name="存储设备")

        chinese_score = material_online_evidence_score("硬盘", material, category)
        english_score = material_online_evidence_score("Hard Disk", material, category)
        bilingual_score = material_online_evidence_score("硬盘 Hard Disk", material, category)

        self.assertEqual(bilingual_score, max(chinese_score, english_score))

    def test_confirmed_classification_experience_is_reused_for_similar_materials(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.1", "通用电气件", "原材料_电气类_通用电气件", "1.ELC")
        add_category(session, "1.ELC.5", "传感器", "原材料_电气类_传感器", "1.ELC")
        add_category(session, "1.ELC.5.3", "光传感器", "原材料_电气类_传感器_光传感器", "1.ELC.5")
        add_category(
            session,
            "1.ELC.5.3.03",
            "数字输出型光传感器",
            "原材料_电气类_传感器_光传感器_数字输出型光传感器",
            "1.ELC.5.3",
        )
        add_material(
            session,
            "1.ELC.1.001",
            "1.ELC.1",
            "数字检测单元",
            "DEMO-FS-10N",
            brand="示例传感器",
            brand_en="Example Sensor",
            product_name="Digital detection unit",
        )
        session.commit()

        feedback = record_material_classification_feedback(
            session,
            MaterialClassificationFeedbackRequest(
                name="数字光纤传感器",
                spec="DEMO-FS-11N",
                product_desc="NPN主单元",
                product_name="Digital fibre-optic sensor",
                brand="示例传感器",
                brand_en="Example Sensor",
                selected_category_prefix="1.ELC.5.3.03",
                suggested_category_prefix="1.ELC.1",
                source="后台人工确认",
            ),
        )

        result = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="数字光纤传感器",
                spec="DEMO-FS-11P",
                product_desc="PNP主单元",
                product_name="Digital fibre-optic sensor",
                brand="示例传感器",
                brand_en="Example Sensor",
                online=False,
            ),
        )

        self.assertEqual(feedback["category_prefix"], "1.ELC.5.3.03")
        self.assertEqual(result["recommended_category"]["prefix"], "1.ELC.5.3.03")
        self.assertGreaterEqual(result["learning"]["matched_count"], 1)
        self.assertIn("已确认分类经验", result["candidates"][0]["reasons"])

    def test_share_feedback_stays_pending_and_is_not_used_for_classification(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.5", "传感器", "原材料_电气类_传感器", "1.ELC")
        session.commit()

        feedback = record_material_classification_feedback(
            session,
            MaterialClassificationFeedbackRequest(
                name="压力传感器",
                spec="PSE-TEST-01",
                product_name="Pressure sensor",
                selected_category_prefix="1.ELC.5",
                source="分享页导出确认",
            ),
        )
        result = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="压力传感器",
                spec="PSE-TEST-02",
                product_name="Pressure sensor",
                online=False,
            ),
        )

        self.assertEqual(feedback["review_status"], "待审核")
        self.assertEqual(result["learning"]["matched_count"], 0)

    def test_backend_confirmation_is_immediately_available_as_trusted_experience(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.5", "传感器", "原材料_电气类_传感器", "1.ELC")
        session.commit()

        feedback = record_material_classification_feedback(
            session,
            MaterialClassificationFeedbackRequest(
                name="压力传感器",
                spec="PSE-TRUSTED-01",
                product_name="Pressure sensor",
                selected_category_prefix="1.ELC.5",
                source="后台人工确认",
            ),
        )
        result = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="压力传感器",
                spec="PSE-TRUSTED-02",
                product_name="Pressure sensor",
                online=False,
            ),
        )

        self.assertEqual(feedback["review_status"], "已确认")
        self.assertGreaterEqual(result["learning"]["matched_count"], 1)

    def test_repeated_feedback_updates_one_experience_instead_of_duplicating_it(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.6", "连接件", "原材料_机械类_连接件", "1.MEC")
        session.commit()
        payload = MaterialClassificationFeedbackRequest(
            name="隔板接头",
            spec="EX2E06-00AJ",
            brand="SMC",
            product_name="Bulkhead fitting",
            selected_category_prefix="1.MEC.6",
            suggested_category_prefix="1.MEC.1",
            source="请购单导出确认",
        )

        record_material_classification_feedback(session, payload)
        record_material_classification_feedback(session, payload)

        rows = session.query(MaterialClassificationExperience).all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].confirmed_count, 2)
        self.assertEqual(rows[0].correction_count, 2)

    def test_classification_experience_does_not_cross_material_attributes(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "外购安装件", "原材料_机械类_外购安装件", "1.MEC")
        add_category(session, "1.SEM", "半成品", "半成品", "1")
        add_category(session, "1.SEM.1", "自制安装件", "半成品_自制安装件", "1.SEM")
        add_material(
            session,
            "1.MEC.1.001",
            "1.MEC.1",
            "安装板",
            "PLATE-01",
            brand="无",
            product_name="Mounting plate",
        )
        session.commit()
        record_material_classification_feedback(
            session,
            MaterialClassificationFeedbackRequest(
                name="安装板",
                spec="PLATE-02",
                product_name="Mounting plate",
                material_attr="自制",
                selected_category_prefix="1.SEM.1",
                source="正式新增物料",
            ),
        )

        result = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="安装板",
                spec="PLATE-03",
                product_name="Mounting plate",
                material_attr="外购",
                online=False,
            ),
        )

        self.assertEqual(result["learning"]["matched_count"], 0)
        self.assertEqual(result["recommended_category"]["prefix"], "1.MEC.1")

    def test_confirmed_material_creation_automatically_becomes_high_trust_experience(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "连接件", "原材料_机械类_连接件", "1.MEC")
        session.commit()

        create_material(
            MaterialCreateRequest(
                code="1.MEC.1.001",
                category_prefix="1.MEC.1",
                name="隔板接头",
                spec="EX2E06-00AJ",
                brand="SMC",
                product_desc="面板安装快插接头",
                product_name="Bulkhead fitting",
                brand_en="SMC",
                product_desc_en="Panel-mounted one-touch fitting",
                material_attr="外购",
                unit="个",
            ),
            session,
        )

        row = session.query(MaterialClassificationExperience).one()
        self.assertEqual(row.category_prefix, "1.MEC.1")
        self.assertEqual(row.source, "正式新增物料")
        self.assertEqual(row.trust_level, 100)

    def test_lower_trust_share_confirmation_cannot_replace_official_experience_source(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "连接件", "原材料_机械类_连接件", "1.MEC")
        session.commit()
        official = MaterialClassificationFeedbackRequest(
            name="隔板接头",
            spec="EX2E06-00AJ",
            brand="SMC",
            selected_category_prefix="1.MEC.1",
            source="正式新增物料",
        )
        shared = official.model_copy(update={"source": "请购单导出确认"})

        record_material_classification_feedback(session, official)
        record_material_classification_feedback(session, shared)

        row = session.query(MaterialClassificationExperience).one()
        self.assertEqual(row.category_prefix, "1.MEC.1")
        self.assertEqual(row.source, "正式新增物料")
        self.assertEqual(row.trust_level, 100)

    def test_puls_brand_uses_the_official_product_platform(self):
        provider = supplier_provider("示例电源", "Example Power")

        self.assertEqual(provider["provider"], "PULS")
        self.assertEqual(provider["domain"], "products.pulspower.com")

    def test_blank_material_unit_defaults_to_ge(self):
        payload = material_suggest_with_defaults(MaterialSuggestRequest(unit=""))

        self.assertEqual(payload.unit, "个")

    def test_category_duplicates_find_similar_name_across_siblings(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "紧固件", "原材料_机械类_紧固件", "1.MEC")
        add_category(session, "1.MEC.2", "紧固 件", "原材料_机械类_紧固 件", "1.MEC")
        session.commit()

        duplicates = category_duplicates(session, "1.MEC", "紧固件")

        self.assertEqual(len(duplicates), 2)
        self.assertEqual({item["prefix"] for item in duplicates}, {"1.MEC.1", "1.MEC.2"})
        self.assertTrue(all(item["duplicate_reason"] in {"同父级名称重复", "同父级名称高度相似"} for item in duplicates))

    def test_suggest_category_warns_about_existing_full_name_elsewhere(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.ELC.1", "配电柜", "原材料_电气类_配电柜", "1.ELC")
        session.commit()

        result = suggest_category(CategorySuggestRequest(parent_prefix="1.MEC", name="配电柜"), session)

        self.assertTrue(result["duplicates"])
        self.assertTrue(any("其它父级" in warning for warning in result["warnings"]))

    def test_material_suggestion_warns_when_selected_category_does_not_match_best_category(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.MEC.1", "机械加工件", "原材料_机械类_机械加工件", "1.MEC")
        add_category(session, "1.ELC.1", "电缆", "原材料_电气类_电缆", "1.ELC")
        add_material(session, "1.ELC.1.001", "1.ELC.1", "电缆", "RVV 4*0.75", product_name="Cable")
        add_material(session, "1.ELC.1.002", "1.ELC.1", "电缆", "RVV 6*0.75", product_name="Cable")
        session.commit()

        result = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                category_prefix="1.MEC.1",
                name="电缆",
                spec="RVV 8*0.75",
                brand="无",
                brand_en="None",
                product_name="Cable",
                product_desc="控制电缆",
                product_desc_en="Cable",
                unit="米",
            ),
        )

        self.assertEqual(result["status"], "需确认")
        self.assertEqual(result["category"]["prefix"], "1.MEC.1")
        self.assertEqual(result["category_validation"]["best_category"]["prefix"], "1.ELC.1")
        classifier = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                category_prefix="1.MEC.1",
                name="电缆",
                spec="RVV 8*0.75",
                brand="无",
                brand_en="None",
                product_name="Cable",
                product_desc="控制电缆",
                product_desc_en="Cable",
                unit="米",
                online=False,
            ),
        )
        self.assertEqual(
            result["category_validation"]["best_category"]["prefix"],
            classifier["recommended_category"]["prefix"],
        )
        self.assertFalse(result["category_inference"]["applied"])
        self.assertTrue(any("更像属于" in warning for warning in result["warnings"]))

    def test_material_suggestion_reuses_one_classification_inference_for_validation(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "机械加工件", "原材料_机械类_机械加工件", "1.MEC")
        add_material(session, "1.MEC.1.001", "1.MEC.1", "安装板", "DEMO-001")
        session.commit()

        with patch("app.main.infer_material_category", return_value=None) as inference:
            material_suggestion_data(
                session,
                MaterialSuggestRequest(
                    category_prefix="1.MEC.1",
                    name="安装板",
                    spec="DEMO-002",
                    brand="无",
                    product_name="Mounting plate",
                    product_desc="铝合金安装板",
                    product_desc_en="Aluminium mounting plate",
                    brand_en="None",
                    unit="个",
                ),
            )

        self.assertEqual(inference.call_count, 1)

    def test_material_suggestion_uses_precomputed_classification_hint_without_rescanning(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "机械加工件", "原材料_机械类_机械加工件", "1.MEC")
        add_material(session, "1.MEC.1.001", "1.MEC.1", "安装板", "DEMO-001")
        session.commit()

        payload = MaterialSuggestRequest(
            category_prefix="1.MEC.1",
            name="安装板",
            spec="DEMO-002",
            brand="无",
            product_name="Mounting plate",
            product_desc="铝合金安装板",
            product_desc_en="Aluminium mounting plate",
            brand_en="None",
            unit="个",
            classification_hint={
                "recommended_prefix": "1.MEC.1",
                "decision_action": "人工确认",
                "auto_apply": False,
                "score": 88,
                "confidence_percent": 78,
                "matched_material_code": "1.MEC.1.001",
            },
        )

        with patch("app.main.infer_material_category") as inference:
            result = material_suggestion_data(session, payload)

        self.assertEqual(inference.call_count, 0)
        self.assertEqual(result["category_validation"]["status"], "匹配")
        self.assertEqual(result["category_inference"]["category"]["prefix"], "1.MEC.1")

    def test_material_suggestion_auto_applies_canonical_classifier_for_incomplete_category(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.5", "传感器", "原材料_电气类_传感器", "1.ELC")
        add_category(session, "1.ELC.5.3", "光传感器", "原材料_电气类_传感器_光传感器", "1.ELC.5")
        add_category(
            session,
            "1.ELC.5.3.03",
            "数字输出型光传感器",
            "原材料_电气类_传感器_光传感器_数字输出型光传感器",
            "1.ELC.5.3",
        )
        add_material(
            session,
            "1.ELC.5.3.03.001",
            "1.ELC.5.3.03",
            "数字光纤传感器",
            "DEMO-FS-11N",
            brand="示例传感器",
            brand_en="Example Sensor",
            product_name="Digital fibre-optic sensor",
        )
        session.commit()
        payload = MaterialSuggestRequest(
            category_prefix="1.ELC.5",
            name="数字光纤传感器",
            spec="DEMO-FS-11P",
            brand="示例传感器",
            brand_en="Example Sensor",
            product_name="Digital fibre-optic sensor",
            product_desc="PNP主单元",
            product_desc_en="PNP main module",
            unit="个",
        )

        suggestion = material_suggestion_data(session, payload)
        classifier = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(**payload.model_dump(), online=False),
        )

        self.assertEqual(suggestion["category"]["prefix"], "1.ELC.5.3.03")
        self.assertEqual(
            suggestion["category"]["prefix"],
            classifier["recommended_category"]["prefix"],
        )
        self.assertTrue(suggestion["category_inference"]["applied"])

    def test_material_suggestion_keeps_user_locked_category_when_classifier_prefers_a_child(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.5", "传感器", "原材料_电气类_传感器", "1.ELC")
        add_category(session, "1.ELC.5.3", "光传感器", "原材料_电气类_传感器_光传感器", "1.ELC.5")
        add_category(
            session,
            "1.ELC.5.3.03",
            "数字输出型光传感器",
            "原材料_电气类_传感器_光传感器_数字输出型光传感器",
            "1.ELC.5.3",
        )
        add_material(
            session,
            "1.ELC.5.3.03.001",
            "1.ELC.5.3.03",
            "数字光纤传感器",
            "DEMO-FS-11N",
            brand="示例传感器",
            brand_en="Example Sensor",
            product_name="Digital fibre-optic sensor",
        )
        session.commit()

        suggestion = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                category_prefix="1.ELC.5",
                category_locked=True,
                name="数字光纤传感器",
                spec="DEMO-FS-11P",
                brand="示例传感器",
                brand_en="Example Sensor",
                product_name="Digital fibre-optic sensor",
                product_desc="PNP主单元",
                product_desc_en="PNP main module",
                unit="个",
            ),
        )

        self.assertEqual(suggestion["category"]["prefix"], "1.ELC.5")
        self.assertFalse(suggestion["category_inference"]["applied"])

    def test_material_name_duplicate_is_medium_low_risk_without_blocking(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "接头", "原材料_机械类_接头", "1.MEC")
        add_material(session, "1.MEC.1.001", "1.MEC.1", "直通接头", "EX2H06-00A", brand="SMC")
        session.commit()

        result = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                category_prefix="1.MEC.1",
                name="直通接头",
                spec="EX2H08-00A",
                brand="SMC",
                brand_en="SMC",
                product_name="Straight fitting",
                product_desc="直通接头",
                product_desc_en="Straight fitting",
                unit="个",
            ),
        )

        self.assertEqual(result["duplicate_risk"]["level"], "中低风险")
        self.assertFalse(result["duplicate_risk"]["blocking"])
        self.assertEqual(result["duplicate_risk"]["items"][0]["type"], "name")
        self.assertEqual(result["status"], "可用")
        self.assertEqual(result["naming_rule"]["message"], "名称结构符合该分类命名习惯")
        self.assertEqual(result["risk_assessment"]["level"], "中低风险")
        self.assertTrue(result["risk_assessment"]["allow_create"])
        self.assertEqual(result["risk_assessment"]["action"], "提示后可继续")

    def test_material_spec_duplicate_is_high_risk_and_blocks_confirmation(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "接头", "原材料_机械类_接头", "1.MEC")
        add_material(session, "1.MEC.1.001", "1.MEC.1", "直通接头", "EX2E06-00AJ", brand="SMC")
        session.commit()

        result = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                category_prefix="1.MEC.1",
                name="隔板接头",
                spec="EX2E06-00AJ",
                brand="SMC",
                brand_en="SMC",
                product_name="Bulkhead fitting",
                product_desc="面板安装接头",
                product_desc_en="Bulkhead fitting",
                unit="个",
            ),
        )

        self.assertEqual(result["duplicate_risk"]["level"], "高风险")
        self.assertTrue(result["duplicate_risk"]["blocking"])
        self.assertEqual(result["duplicate_risk"]["items"][0]["type"], "spec")
        self.assertIn("1.MEC.1.001", result["duplicate_risk"]["items"][0]["codes"])
        self.assertEqual(result["status"], "高风险")
        self.assertEqual(result["risk_assessment"]["level"], "高风险")
        self.assertFalse(result["risk_assessment"]["allow_create"])
        self.assertEqual(result["risk_assessment"]["action"], "禁止直接新增")

    def test_material_spec_format_variant_is_medium_risk_without_duplicate_messages(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.7", "计算机类", "原材料_电气类_计算机类", "1.ELC")
        add_material(
            session,
            "1.ELC.7.001",
            "1.ELC.7",
            "固态硬盘",
            "EX-SSD02NBW",
            brand="三星",
            brand_en="Samsung",
            product_name="Solid State Drive",
        )
        session.commit()

        result = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                category_prefix="1.ELC.7",
                name="固态硬盘",
                spec="EXSSD02NBW",
                brand="三星",
                brand_en="Samsung",
                product_name="Solid State Drive",
                product_desc="2TB M.2 SSD",
                product_desc_en="2TB M.2 SSD",
                unit="个",
            ),
        )

        self.assertEqual(result["duplicate_risk"]["level"], "中风险")
        self.assertFalse(result["duplicate_risk"]["blocking"])
        self.assertEqual(result["duplicate_risk"]["items"][0]["type"], "spec_format")
        self.assertEqual(result["status"], "需确认")
        self.assertEqual(result["risk_assessment"]["level"], "中风险")

    def test_material_missing_required_data_is_high_risk(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "接头", "原材料_机械类_接头", "1.MEC")
        session.commit()

        result = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                category_prefix="1.MEC.1",
                name="直通接头",
                spec="EX2H08-00A",
                brand="",
                brand_en="",
                product_name="Straight fitting",
                product_desc="",
                product_desc_en="",
                unit="个",
            ),
        )

        self.assertEqual(result["risk_assessment"]["level"], "高风险")
        self.assertFalse(result["risk_assessment"]["allow_create"])
        self.assertTrue(any(item["rule"] == "required_fields" for item in result["risk_assessment"]["items"]))

    def test_empty_character_check_covers_all_material_fields_before_defaults_clean_them(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "接头", "原材料_机械类_接头", "1.MEC")
        session.commit()

        result = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                category_prefix="1.MEC.1",
                name="直通接头",
                spec="EX2H08-00A",
                brand="SMC",
                brand_en="\u00a0SMC",
                product_name=" Straight fitting",
                product_desc="直通\n接头",
                product_desc_en="Straight  fitting",
                material_attr="外购 ",
                unit=" 个",
            ),
        )

        warning_text = "；".join(result["empty_char_warnings"])
        for label in ("产品描述", "Product name", "Brand", "Product description", "物料属性", "计量单位"):
            self.assertIn(label, warning_text)

    def test_conflicting_bilingual_name_or_brand_is_high_risk(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.7", "计算机类", "原材料_电气类_计算机类", "1.ELC")
        add_category(session, "1.ELC.7.3", "主机模块", "原材料_电气类_计算机类_主机模块", "1.ELC.7")
        add_category(
            session,
            "1.ELC.7.3.05",
            "存储硬盘",
            "原材料_电气类_计算机类_主机模块_存储硬盘",
            "1.ELC.7.3",
        )
        session.commit()

        result = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                category_prefix="1.ELC.7.3.05",
                name="固态硬盘",
                spec="SSD-TEST-001",
                brand="欧姆龙",
                brand_en="Example Sensor",
                product_name="Memory Module",
                product_desc="2TB固态硬盘",
                product_desc_en="2TB solid state drive",
                unit="个",
            ),
        )

        self.assertGreaterEqual(len(result["bilingual_conflicts"]), 2)
        self.assertEqual(result["risk_assessment"]["level"], "高风险")
        self.assertFalse(result["risk_assessment"]["allow_create"])
        self.assertEqual(result["status"], "高风险")

    def test_material_clean_new_item_is_low_risk(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "接头", "原材料_机械类_接头", "1.MEC")
        session.commit()

        result = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                category_prefix="1.MEC.1",
                name="直通接头",
                spec="EX2H08-00A",
                brand="SMC",
                brand_en="SMC",
                product_name="Straight fitting",
                product_desc="直通接头",
                product_desc_en="Straight fitting",
                unit="个",
            ),
        )

        self.assertEqual(result["risk_assessment"]["level"], "低风险")
        self.assertTrue(result["risk_assessment"]["allow_create"])
        self.assertEqual(result["risk_assessment"]["action"], "可直接新增")

    def test_high_risk_spec_duplicate_cannot_be_forced_into_database(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "接头", "原材料_机械类_接头", "1.MEC")
        add_material(session, "1.MEC.1.001", "1.MEC.1", "直通接头", "EX2E06-00AJ", brand="SMC")
        session.commit()

        payload = MaterialCreateRequest(
            category_prefix="1.MEC.1",
            code="1.MEC.1.002",
            name="隔板接头",
            spec="EX2E06-00AJ",
            brand="SMC",
            brand_en="SMC",
            product_name="Bulkhead fitting",
            product_desc="面板安装接头",
            product_desc_en="Bulkhead fitting",
            unit="个",
            force=True,
        )

        with self.assertRaises(HTTPException) as context:
            create_material(payload, session)

        self.assertEqual(context.exception.status_code, 409)
        self.assertEqual(context.exception.detail["risk_assessment"]["level"], "高风险")

    def test_missing_category_requests_new_category_and_keeps_name_duplicate_check(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "接头", "原材料_机械类_接头", "1.MEC")
        add_material(session, "1.MEC.1.001", "1.MEC.1", "标准接头", "MODEL-A", brand="SMC")
        session.commit()

        result = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                category_prefix="1.NEW.9",
                name="标准接头",
                spec="UNIQUE-MODEL-B",
                brand="新品牌",
                brand_en="NEW",
                product_name="Special fitting",
                product_desc="特殊连接件",
                product_desc_en="Special fitting",
                unit="个",
            ),
        )

        self.assertEqual(result["status"], "需新增分类")
        self.assertTrue(result["category_recommendation"]["required"])
        self.assertEqual(result["duplicate_risk"]["level"], "中低风险")
        self.assertEqual(result["duplicate_risk"]["items"][0]["type"], "name")
        self.assertTrue(any("已继续核对" in warning for warning in result["warnings"]))

    def test_missing_category_requests_new_category_and_keeps_spec_duplicate_check(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.MEC", "机械类", "原材料_机械类", "1")
        add_category(session, "1.MEC.1", "接头", "原材料_机械类_接头", "1.MEC")
        add_material(session, "1.MEC.1.001", "1.MEC.1", "标准接头", "MODEL-A", brand="SMC")
        session.commit()

        result = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                category_prefix="1.NEW.9",
                name="特殊安装件",
                spec="MODEL-A",
                brand="新品牌",
                brand_en="NEW",
                product_name="Special mount",
                product_desc="特殊安装件",
                product_desc_en="Special mount",
                unit="个",
            ),
        )

        self.assertEqual(result["status"], "需新增分类")
        self.assertTrue(result["category_recommendation"]["required"])
        self.assertEqual(result["duplicate_risk"]["level"], "高风险")
        self.assertEqual(result["duplicate_risk"]["items"][0]["type"], "spec")
        self.assertIn("1.MEC.1.001", result["duplicate_risk"]["items"][0]["codes"])

    def test_intelligent_classification_recommends_terminal_category_and_brand_platform(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.5", "传感器", "原材料_电气类_传感器", "1.ELC")
        add_category(session, "1.ELC.5.3", "光纤传感器", "原材料_电气类_传感器_光纤传感器", "1.ELC.5")
        add_category(session, "1.ELC.5.3.03", "光纤单元", "原材料_电气类_传感器_光纤传感器_光纤单元", "1.ELC.5.3")
        add_category(session, "1.PNE", "气动类", "原材料_气动类", "1")
        add_category(session, "1.PNE.1", "气动接头", "原材料_气动类_气动接头", "1.PNE")
        add_material(
            session,
            "1.ELC.5.3.03.001",
            "1.ELC.5.3.03",
            "反射型光纤单元",
            "DEMO-FU-11X",
            brand="示例传感器",
            brand_en="Example Sensor",
            product_name="Reflective fibre-optic unit",
            product_desc="D1.5 mm，R4 mm 耐弯曲",
            product_desc_en="D1.5 mm, R4 mm bent",
        )
        add_material(
            session,
            "1.PNE.1.001",
            "1.PNE.1",
            "直通接头",
            "EX2H06-00A",
            brand="SMC",
            brand_en="SMC",
            product_name="Straight fitting",
        )
        session.add(
            MaterialManagementDetail(
                source_type="在途",
                material_code="1.ELC.5.3.03.001",
                material_name="反射型光纤单元",
                spec="DEMO-FU-11X",
                brand="示例传感器",
                unit="个",
                quantity="2",
                supplier="示例传感科技",
            )
        )
        session.commit()

        result = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="反射型光纤单元",
                spec="DEMO-FU-11X",
                brand="示例传感器",
                brand_en="Example Sensor",
                product_name="Reflective fibre-optic unit",
                product_desc="D1.5 mm，R4 mm 耐弯曲",
                online=False,
            ),
        )

        self.assertEqual(result["status"], "推荐现有分类")
        self.assertEqual(result["recommended_category"]["prefix"], "1.ELC.5.3.03")
        self.assertEqual(result["candidates"][0]["matched_material"]["code"], "1.ELC.5.3.03.001")
        self.assertIn(result["confidence"]["level"], {"高", "中"})
        self.assertFalse(result["need_new_category"])
        self.assertTrue(result["hierarchy"]["complete"])
        self.assertEqual(result["decision"]["action"], "自动采用")
        self.assertTrue(result["decision"]["auto_apply"])
        self.assertIsInstance(result["search"]["supplier"], list)
        self.assertIn("示例传感科技", result["search"]["supplier_history"])
        self.assertTrue(result["search"]["lightweight"])

    def test_intelligent_classification_uses_online_evidence_and_degrades_cleanly(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.PNE", "气动类", "原材料_气动类", "1")
        add_category(session, "1.PNE.1", "气动接头", "原材料_气动类_气动接头", "1.PNE")
        add_material(
            session,
            "1.PNE.1.001",
            "1.PNE.1",
            "隔板接头",
            "EX2E06-00AJ",
            brand="SMC",
            brand_en="SMC",
            product_name="Bulkhead fitting",
        )
        session.commit()
        queries = []

        def fake_search(query, limit=4):
            queries.append(query)
            return [{
                "title": "SMC KQ2E one-touch fitting",
                "url": "https://www.smcworld.com/example",
                "snippet": "EX2E06-00AJ bulkhead fitting",
            }]

        result = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="面板安装接头",
                spec="EX2E06-00AJ",
                brand="SMC",
                product_name="Bulkhead fitting",
                online=True,
            ),
            search_fetcher=fake_search,
        )

        self.assertTrue(any("site:smcworld.com" in query for query in queries))
        self.assertEqual(result["search"]["network_status"], "已获取")
        self.assertTrue(result["search"]["evidence"])
        self.assertEqual(result["search"]["channel_summary"]["品牌平台"]["count"], 1)
        self.assertEqual(result["search"]["channel_summary"]["轻量搜索"]["count"], 1)
        self.assertEqual(result["recommended_category"]["prefix"], "1.PNE.1")

        def failing_search(query, limit=4):
            raise TimeoutError("offline")

        degraded = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="隔板接头",
                spec="EX2E06-00AJ",
                brand="SMC",
                online=True,
            ),
            search_fetcher=failing_search,
        )

        self.assertEqual(degraded["search"]["network_status"], "联网失败，已使用本地数据")
        self.assertEqual(degraded["recommended_category"]["prefix"], "1.PNE.1")

    def test_intelligent_classification_scores_the_material_pool_only_once(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.PNE", "气动类", "原材料_气动类", "1")
        add_category(session, "1.PNE.1", "气动接头", "原材料_气动类_气动接头", "1.PNE")
        add_material(session, "1.PNE.1.001", "1.PNE.1", "隔板接头", "EX2E06-00AJ", brand="SMC")
        session.commit()

        with patch(
            "app.main.material_classification_candidates",
            wraps=material_classification_candidates,
        ) as candidates:
            material_intelligent_classification_data(
                session,
                MaterialClassificationRequest(
                    name="隔板接头",
                    spec="EX2E06-00AJ",
                    brand="SMC",
                    product_name="Bulkhead fitting",
                    online=False,
                ),
            )

        self.assertEqual(candidates.call_count, 1)

    def test_intelligent_classification_uses_category_semantics_for_a_new_model(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.5", "传感器", "原材料_电气类_传感器", "1.ELC")
        add_category(session, "1.ELC.5.3", "光传感器", "原材料_电气类_传感器_光传感器", "1.ELC.5")
        add_category(
            session,
            "1.ELC.5.3.03",
            "数字输出型光传感器",
            "原材料_电气类_传感器_光传感器_数字输出型光传感器",
            "1.ELC.5.3",
        )
        add_material(
            session,
            "1.ELC.5.3.03.001",
            "1.ELC.5.3.03",
            "数字激光传感器",
            "LV-NH62",
            brand="示例传感器",
            brand_en="Example Sensor",
            product_name="Digital Laser Sensor",
        )
        session.commit()

        result = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="数字光纤传感器",
                spec="DEMO-FS-11N",
                product_desc="NPN主单元",
                product_name="Digital fibre-optic sensor",
                product_desc_en="NPN main module",
                brand="示例传感器",
                brand_en="Example Sensor",
                online=False,
            ),
        )

        self.assertEqual(result["status"], "推荐现有分类")
        self.assertEqual(result["recommended_category"]["prefix"], "1.ELC.5.3.03")
        self.assertIn("分类名称相似", result["candidates"][0]["reasons"])
        self.assertGreaterEqual(result["confidence"]["evidence_group_count"], 3)
        self.assertGreaterEqual(result["confidence"]["percent"], 60)
        self.assertLessEqual(result["confidence"]["percent"], 99)

    def test_intelligent_classification_rejects_hard_drive_history_under_ram_category(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.ELC", "电气类", "原材料_电气类", "1")
        add_category(session, "1.ELC.7", "计算机类", "原材料_电气类_计算机类", "1.ELC")
        add_category(session, "1.ELC.7.3", "主机模块", "原材料_电气类_计算机类_主机模块", "1.ELC.7")
        add_category(
            session,
            "1.ELC.7.3.04",
            "内存卡（RAM）",
            "原材料_电气类_计算机类_主机模块_内存卡（RAM）",
            "1.ELC.7.3",
        )
        add_category(
            session,
            "1.ELC.7.3.05",
            "存储硬盘",
            "原材料_电气类_计算机类_主机模块_存储硬盘",
            "1.ELC.7.3",
        )
        add_material(
            session,
            "1.ELC.7.3.04.002",
            "1.ELC.7.3.04",
            "硬盘",
            "EX20000HD002A-3X001",
            brand="希捷酷狼",
            brand_en="SEAGATE",
            product_name="Hard Disk",
            product_desc="SATA 20TB，3.5英寸",
        )
        add_material(
            session,
            "1.ELC.7.3.05.001",
            "1.ELC.7.3.05",
            "显卡",
            "NVIDIA DEMO GPU 01",
            brand="丽台",
            product_name="GPU",
        )
        session.commit()

        result = material_intelligent_classification_data(
            session,
            MaterialClassificationRequest(
                name="硬盘",
                spec="EX20000HD002A-3",
                product_desc="SATA 20TB，3.5英寸",
                product_name="Hard Disk",
                brand="希捷酷狼",
                brand_en="SEAGATE",
                unit="个",
                online=False,
            ),
        )

        self.assertEqual(result["recommended_category"]["prefix"], "1.ELC.7.3.05")
        self.assertIn("分类名称语义匹配", result["candidates"][0]["reasons"])
        self.assertIsNone(result["candidates"][0]["matched_material"])
        self.assertEqual(result["confidence"]["level"], "中")
        self.assertIn("语义", result["confidence"]["message"])
        self.assertGreaterEqual(result["confidence"]["percent"], 60)
        self.assertLessEqual(result["confidence"]["percent"], 79)
        self.assertEqual(result["decision"]["action"], "人工确认")
        self.assertFalse(result["decision"]["auto_apply"])

        unselected_suggestion = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                name="硬盘",
                spec="EX20000HD002A-4",
                product_desc="SATA 20TB，3.5英寸",
                product_name="Hard Disk",
                brand="希捷酷狼",
                brand_en="SEAGATE",
                product_desc_en="SATA 20TB 3.5 inch hard drive",
                unit="个",
            ),
        )
        self.assertEqual(unselected_suggestion["status"], "需确认分类")
        self.assertFalse(unselected_suggestion["category_inference"]["applied"])
        self.assertEqual(unselected_suggestion["category_inference"]["decision"]["action"], "人工确认")

        correct_suggestion = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                category_prefix="1.ELC.7.3.05",
                name="硬盘",
                spec="EX20000HD002A-4",
                product_desc="SATA 20TB，3.5英寸",
                product_name="Hard Disk",
                brand="希捷酷狼",
                brand_en="SEAGATE",
                product_desc_en="SATA 20TB 3.5 inch hard drive",
                unit="个",
            ),
        )
        self.assertEqual(correct_suggestion["category_validation"]["status"], "匹配")
        self.assertEqual(correct_suggestion["naming_rule"]["status"], "无参考")
        self.assertEqual(correct_suggestion["naming_rule"]["examples"], [])

        wrong_suggestion = material_suggestion_data(
            session,
            MaterialSuggestRequest(
                category_prefix="1.ELC.7.3.04",
                name="硬盘",
                spec="EX20000HD002A-4",
                product_desc="SATA 20TB，3.5英寸",
                product_name="Hard Disk",
                brand="希捷酷狼",
                brand_en="SEAGATE",
                product_desc_en="SATA 20TB 3.5 inch hard drive",
                unit="个",
            ),
        )
        self.assertEqual(wrong_suggestion["category_validation"]["status"], "需确认")
        self.assertIn("语义冲突", wrong_suggestion["category_validation"]["message"])

        semantic_cases = (
            ("机械硬盘", "EX2000HD000B", "Hard disk", "1.ELC.7.3.05"),
            ("固态硬盘", "EX-SSD02NBW", "Solid State Drive", "1.ELC.7.3.05"),
            ("内存条", "DDR4 32GB", "Memory module", "1.ELC.7.3.04"),
        )
        for name, spec, product_name, expected_prefix in semantic_cases:
            with self.subTest(name=name):
                semantic_result = material_intelligent_classification_data(
                    session,
                    MaterialClassificationRequest(
                        name=name,
                        spec=spec,
                        product_name=product_name,
                        unit="个",
                        online=False,
                    ),
                )
                self.assertEqual(
                    semantic_result["recommended_category"]["prefix"],
                    expected_prefix,
                )

    def test_intelligent_classification_keeps_same_named_product_series_in_same_category(self):
        session = make_session()
        add_category(session, "1", "原材料", "原材料")
        add_category(session, "1.OPT", "光学类", "原材料_光学类", "1")
        add_category(session, "1.OPT.7", "光学元件(单片)", "原材料_光学类_光学元件(单片)", "1.OPT")
        add_category(session, "1.OPT.7.1", "光学透镜", "原材料_光学类_光学元件(单片)_光学透镜", "1.OPT.7")
        add_category(
            session,
            "1.OPT.7.1.02",
            "可见光球面透镜",
            "原材料_光学类_光学元件(单片)_光学透镜_可见光球面透镜",
            "1.OPT.7.1",
        )
        add_category(
            session,
            "1.OPT.7.1.04",
            "宽光谱球面透镜",
            "原材料_光学类_光学元件(单片)_光学透镜_宽光谱球面透镜",
            "1.OPT.7.1",
        )
        add_material(
            session,
            "1.OPT.7.1.02.001",
            "1.OPT.7.1.02",
            "透镜",
            "DEMO-LENS-A",
            brand="示例光学",
            product_name="lens",
        )
        add_material(
            session,
            "1.OPT.7.1.04.009",
            "1.OPT.7.1.04",
            "双凸透镜",
            "DEMO-LENS-B-VIS",
            brand="示例光学",
            brand_en="Oupute",
            product_name="biconvex lens",
        )
        session.commit()

        results = []
        for spec in ("DEMO-LENS-C-01", "DEMO-LENS-C-02"):
            results.append(material_intelligent_classification_data(
                session,
                MaterialClassificationRequest(
                    name="氟化钙双凸透镜",
                    spec=spec,
                    brand="示例光学",
                    brand_en="Opt",
                    product_name="Calcium fluoride double convex lens",
                    product_desc="D=25.40mm",
                    product_desc_en="D=25.40mm",
                    unit="个",
                    online=False,
                ),
            ))

        self.assertEqual(
            [result["recommended_category"]["prefix"] for result in results],
            ["1.OPT.7.1.04", "1.OPT.7.1.04"],
        )
        self.assertTrue(all(not result["need_new_category"] for result in results))

    def test_share_readonly_mode_allows_intelligent_classification(self):
        self.assertTrue(share_readonly_allowed("POST", "/api/materials/classify"))


if __name__ == "__main__":
    unittest.main()
