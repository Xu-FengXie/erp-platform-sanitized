const test = require("node:test");
const assert = require("node:assert/strict");

const {
  buildBatchSuggestionMessages,
  buildRiskAssessmentSummary,
  buildSuggestionStatusSummary,
  filterStructuredWarnings,
} = require("../app/static/suggestion_messages.js");

test("batch suggestion keeps duplicate and category conclusions only once", () => {
  const categoryMessage =
    "输入信息更像属于 1.MEC.5.6.01 快速管接头，当前选择为 1.MEC.5.6.06 隔板，请核对物料归类";
  const result = {
    warnings: [
      "名称或规格型号存在相似/重复记录",
      categoryMessage,
      "该分类存在下级类型，请确认是否应选择末级分类",
    ],
    duplicates: {
      identity: [],
      name: [{ code: "A" }, { code: "B" }],
      spec: [{ code: "C" }],
    },
    missing_fields: [],
    empty_char_warnings: [],
    naming_rule: { status: "符合", message: "" },
    category_validation: {
      status: "需确认",
      message: categoryMessage,
    },
    duplicate_risk: {
      level: "高风险",
      blocking: true,
      items: [
        {
          type: "spec",
          level: "高风险",
          message: "规格型号重复 1 条，可能为同一物料，请优先核对已有编码：C",
          codes: ["C"],
        },
        {
          type: "name",
          level: "中低风险",
          message: "物料名称重复 2 条，名称允许复用，但需确认规格型号、品牌和用途；参考编码：A、B",
          codes: ["A", "B"],
        },
      ],
    },
  };

  assert.deepEqual(buildBatchSuggestionMessages(result), [
    "规格型号重复 1 条，可能为同一物料，请优先核对已有编码：C",
    "物料名称重复 2 条，名称允许复用，但需确认规格型号、品牌和用途；参考编码：A、B",
    `归类判断：${categoryMessage}`,
    "该分类存在下级类型，请确认是否应选择末级分类",
  ]);
});

test("share hint delegates category guidance to the smart classification field", () => {
  const categoryMessage =
    "输入信息更像属于 1.ELC.7.3.05 存储硬盘，当前选择为 1.ELC.7.3.04 内存卡（RAM），请核对物料归类";
  const result = {
    warnings: [
      categoryMessage,
      "该分类存在下级类型，建议确认是否应选择末级分类",
      "当前编码段已用完",
    ],
    category_validation: { status: "需确认", message: categoryMessage },
    category_inference: {
      status: "已匹配",
      applied: true,
      message: "已根据名称/规格/品牌匹配到细分类型：1.ELC.7.3.05 存储硬盘",
    },
  };

  assert.deepEqual(
    buildBatchSuggestionMessages(result, { includeCategoryGuidance: false }),
    ["当前编码段已用完"],
  );
});

test("single suggestion keeps duplicate warning but removes structured repeats", () => {
  const categoryMessage = "当前分类与历史同类物料不一致，请核对物料归类";
  const result = {
    warnings: [
      "名称或规格型号存在相似/重复记录",
      categoryMessage,
      categoryMessage,
    ],
    empty_char_warnings: [],
    naming_rule: { message: "" },
    category_validation: { status: "需确认", message: categoryMessage },
  };

  assert.deepEqual(filterStructuredWarnings(result), [
    "名称或规格型号存在相似/重复记录",
  ]);
});

test("risk assessment summary shows level and required action", () => {
  assert.equal(
    buildRiskAssessmentSummary({
      risk_assessment: {
        level: "高风险",
        action: "禁止直接新增",
        allow_create: false,
      },
    }),
    "综合风险：高风险｜禁止直接新增",
  );
});

test("batch hint prefers canonical risk items and excludes fields owned elsewhere", () => {
  const result = {
    warnings: [
      "名称或规格型号存在相似/重复记录",
      "当前分类建议调整",
      "物料名称包含品牌",
      "产品描述包含换行",
    ],
    risk_assessment: {
      level: "高风险",
      action: "禁止直接新增",
      items: [
        { rule: "duplicate_spec", level: "高风险", message: "规格型号重复 1 条" },
        { rule: "required_fields", level: "高风险", message: "必填数据缺失：Brand" },
        { rule: "category_validation", level: "中风险", message: "当前分类建议调整" },
        { rule: "naming_rule", level: "中风险", message: "物料名称包含品牌" },
        { rule: "text_standardization", level: "中风险", message: "产品描述包含换行" },
      ],
    },
  };

  assert.deepEqual(
    buildBatchSuggestionMessages(result, { includeCategoryGuidance: false }),
    ["规格型号重复 1 条", "必填数据缺失：Brand"],
  );
});

test("batch hint leaves risk level exclusively in the status summary", () => {
  const result = {
    risk_assessment: {
      level: "高风险",
      action: "禁止直接新增",
      items: [
        { rule: "duplicate_spec", level: "高风险", message: "规格型号重复 1 条" },
        { rule: "duplicate_name", level: "中低风险", message: "物料名称重复 2 条" },
      ],
    },
  };

  assert.equal(buildSuggestionStatusSummary(result), "高风险｜禁止直接新增");
  assert.deepEqual(buildBatchSuggestionMessages(result), ["规格型号重复 1 条", "物料名称重复 2 条"]);
});

test("status summary renders one concise conclusion", () => {
  assert.equal(
    buildSuggestionStatusSummary({
      status: "需确认",
      risk_assessment: { level: "中风险", action: "需人工复核" },
    }),
    "中风险｜需人工复核",
  );
  assert.equal(
    buildSuggestionStatusSummary({
      status: "可用",
      risk_assessment: { level: "低风险", action: "可直接新增" },
    }),
    "可用｜低风险",
  );
  assert.equal(
    buildSuggestionStatusSummary({
      status: "已用完",
      risk_assessment: { level: "高风险", action: "禁止直接新增" },
    }),
    "已用完｜高风险｜禁止直接新增",
  );
});
