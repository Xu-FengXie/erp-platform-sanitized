import unittest

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.classification_rules import category_rule_score, ensure_default_classification_rules
from app.database import Base
from app.main import MaterialSuggestRequest
from app.models import MaterialCategory, MaterialCategoryClassificationRule


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)()


class ClassificationRuleTests(unittest.TestCase):
    def test_positive_storage_features_support_storage_category(self):
        category = MaterialCategory(prefix="1.ELC.7.3.05", name="存储硬盘", full_name="存储硬盘", level=5)
        rule = MaterialCategoryClassificationRule(
            category_prefix=category.prefix,
            aliases="存储硬盘\n硬盘\nHard Disk\nSSD\nHDD",
            positive_keywords="SATA\nNVMe\nTB\n2.5英寸\n3.5英寸",
            negative_keywords="RAM\nDDR\nDIMM\n内存条\n内存卡",
        )
        payload = MaterialSuggestRequest(
            name="机械硬盘",
            product_name="Hard Disk",
            spec="EX8000HD000A",
            product_desc="SATA 8TB，3.5英寸",
        )

        result = category_rule_score(payload, category, rule)

        self.assertFalse(result["conflict"])
        self.assertGreaterEqual(result["score"], 40)
        self.assertIn("分类知识正向匹配", result["reasons"])

    def test_storage_features_conflict_with_ram_category_rule(self):
        category = MaterialCategory(prefix="1.ELC.7.3.04", name="内存卡（RAM）", full_name="内存卡（RAM）", level=5)
        rule = MaterialCategoryClassificationRule(
            category_prefix=category.prefix,
            aliases="内存卡\n内存条\nRAM\nMemory Module",
            positive_keywords="DDR\nDIMM",
            negative_keywords="硬盘\nHard Disk\nSSD\nHDD\nSATA\nNVMe",
        )
        payload = MaterialSuggestRequest(
            name="机械硬盘",
            product_name="Hard Disk",
            product_desc="SATA 8TB，3.5英寸",
        )

        result = category_rule_score(payload, category, rule)

        self.assertTrue(result["conflict"])
        self.assertIn("分类知识排除词命中", result["reasons"])

    def test_bilingual_name_is_one_rule_evidence_group(self):
        category = MaterialCategory(prefix="1.ELC.7.3.05", name="存储硬盘", full_name="存储硬盘", level=5)
        rule = MaterialCategoryClassificationRule(
            category_prefix=category.prefix,
            aliases="硬盘\nHard Disk",
            positive_keywords="",
            negative_keywords="",
        )

        chinese = category_rule_score(MaterialSuggestRequest(name="硬盘"), category, rule)
        bilingual = category_rule_score(
            MaterialSuggestRequest(name="硬盘", product_name="Hard Disk"),
            category,
            rule,
        )

        self.assertEqual(chinese["score"], bilingual["score"])

    def test_default_rules_are_seeded_for_storage_and_ram_categories(self):
        session = make_session()
        session.add_all([
            MaterialCategory(prefix="1.ELC.7.3.04", name="内存卡（RAM）", full_name="内存卡（RAM）", level=5),
            MaterialCategory(prefix="1.ELC.7.3.05", name="存储硬盘", full_name="存储硬盘", level=5),
        ])
        session.commit()

        created = ensure_default_classification_rules(session)
        rows = session.scalars(select(MaterialCategoryClassificationRule)).all()

        self.assertEqual(created, 2)
        self.assertEqual({row.category_prefix for row in rows}, {"1.ELC.7.3.04", "1.ELC.7.3.05"})
        ram_rule = next(row for row in rows if row.category_prefix == "1.ELC.7.3.04")
        self.assertIn("硬盘", ram_rule.negative_keywords)

    def test_system_default_rules_are_upgraded_without_overwriting_manual_rules(self):
        session = make_session()
        session.add_all([
            MaterialCategory(
                prefix="1.ELC.7.3.07",
                name="电源供应器（PSU）",
                full_name="原材料_电气类_计算机类_主机模块_电源供应器（PSU）",
                level=5,
            ),
            MaterialCategory(
                prefix="1.ELC.7.3.08",
                name="备用电源供应器（PSU）",
                full_name="原材料_电气类_计算机类_主机模块_备用电源供应器（PSU）",
                level=5,
            ),
            MaterialCategoryClassificationRule(
                category_prefix="1.ELC.7.3.07",
                aliases="旧规则",
                positive_keywords="ATX",
                negative_keywords="传感器",
                source="系统默认",
            ),
            MaterialCategoryClassificationRule(
                category_prefix="1.ELC.7.3.08",
                aliases="人工规则",
                positive_keywords="人工正向词",
                negative_keywords="人工排除词",
                source="人工维护",
            ),
        ])
        session.commit()

        ensure_default_classification_rules(session)
        system_rule = session.scalar(
            select(MaterialCategoryClassificationRule).where(
                MaterialCategoryClassificationRule.category_prefix == "1.ELC.7.3.07"
            )
        )
        manual_rule = session.scalar(
            select(MaterialCategoryClassificationRule).where(
                MaterialCategoryClassificationRule.category_prefix == "1.ELC.7.3.08"
            )
        )

        self.assertIn("线性电源", system_rule.negative_keywords)
        self.assertIn("Power Supply", system_rule.aliases)
        self.assertEqual(manual_rule.aliases, "人工规则")
        self.assertEqual(manual_rule.negative_keywords, "人工排除词")

    def test_stale_optical_rule_is_disabled_for_mechanical_lens_mount_parts(self):
        session = make_session()
        session.add_all([
            MaterialCategory(
                prefix="1.MEC.1.4.03",
                name="卡环压圈",
                full_name="原材料_机械类_机械标准件_透镜套筒及配件_卡环压圈",
                level=5,
            ),
            MaterialCategoryClassificationRule(
                category_prefix="1.MEC.1.4.03",
                aliases="透镜\n镜片\nLens",
                positive_keywords="焦距\nFocal Length",
                source="系统默认",
                active=1,
            ),
        ])
        session.commit()

        ensure_default_classification_rules(session)
        rule = session.scalar(
            select(MaterialCategoryClassificationRule).where(
                MaterialCategoryClassificationRule.category_prefix == "1.MEC.1.4.03"
            )
        )

        self.assertEqual(rule.active, 0)


if __name__ == "__main__":
    unittest.main()
