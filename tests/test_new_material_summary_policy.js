const test = require("node:test");
const assert = require("node:assert/strict");

const policy = require("../app/static/new_material_summary_policy.js");

test("material code parent is the default final category while smart classification stays advisory", () => {
  const result = policy.evaluateClassification({
    materialCode: "1.ELC.3.3.01.025",
    rowCategory: "1.ELC.3.3.01",
    smartCategory: "1.ELC.7.3.07",
    confidencePercent: 79,
    confidenceLevel: "中",
  });

  assert.equal(result.codeCategory, "1.ELC.3.3.01");
  assert.equal(result.finalCategory, "1.ELC.3.3.01");
  assert.equal(result.smartCategory, "1.ELC.7.3.07");
  assert.equal(result.smartMatchesFinal, false);
  assert.equal(result.canAutoConfirm, false);
});

test("smart classification can auto-confirm only at high confidence and when it matches the code", () => {
  const matching = policy.evaluateClassification({
    materialCode: "1.ELC.2.3.01.014",
    smartCategory: "1.ELC.2.3.01",
    confidencePercent: 92,
    confidenceLevel: "高",
  });
  const lowConfidence = policy.evaluateClassification({
    materialCode: "1.ELC.2.3.01.014",
    smartCategory: "1.ELC.2.3.01",
    confidencePercent: 60,
    confidenceLevel: "中",
  });
  const different = policy.evaluateClassification({
    materialCode: "1.ELC.2.3.01.014",
    smartCategory: "1.ELC.2.3.10",
    confidencePercent: 96,
    confidenceLevel: "高",
  });

  assert.equal(matching.canAutoConfirm, true);
  assert.equal(lowConfidence.canAutoConfirm, false);
  assert.equal(different.canAutoConfirm, false);
});

test("approval validation distinguishes incomplete codes from category mismatches", () => {
  const valid = policy.validateApproval({
    materialCode: "1.ELC.3.3.01.025",
    finalCategory: "1.ELC.3.3.01",
  });
  const mismatch = policy.validateApproval({
    materialCode: "1.ELC.3.3.01.025",
    finalCategory: "1.ELC.7.3.07",
  });
  const incomplete = policy.validateApproval({
    materialCode: "1.ELC.3.3.01",
    finalCategory: "1.ELC.3.3.01",
  });

  assert.equal(valid.valid, true);
  assert.equal(mismatch.reason, "category_mismatch");
  assert.equal(mismatch.codeCategory, "1.ELC.3.3.01");
  assert.equal(incomplete.reason, "incomplete_code");
});

test("new material summary keeps pending rows active and archives every processed row", () => {
  const result = policy.partitionApprovalRows([
    { id: 1, approval_status: "待新增", export_file: "material.xls" },
    { id: 2, approval_status: "待新增" },
    { id: 3, approval_status: "已新增" },
    { id: 4, approval_status: "已驳回" },
    { id: 5, approval_status: "已失效" },
  ]);

  assert.deepEqual(result.pending.map((row) => row.id), [1, 2]);
  assert.deepEqual(result.archived.map((row) => row.id), [3, 4, 5]);
});

test("only pending registration rows are selectable for Kingdee export", () => {
  assert.equal(policy.isExportableApprovalStatus("待新增"), true);
  assert.equal(policy.isExportableApprovalStatus("已新增"), false);
  assert.equal(policy.isExportableApprovalStatus("待审批"), false);
  assert.equal(policy.isExportableApprovalStatus("已驳回"), false);
  assert.equal(policy.isExportableApprovalStatus("已失效"), false);
});
