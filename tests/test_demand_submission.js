const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function loadRules() {
  const context = { window: {} };
  const file = path.join(__dirname, "..", "app", "static", "demand_submission.js");
  assert.ok(fs.existsSync(file), "demand_submission.js must exist");
  vm.runInNewContext(fs.readFileSync(file, "utf8"), context);
  return context.window.DemandSubmission;
}

function existingLine(overrides = {}) {
  return {
    material_code: "1.ELC.7.3.05.002",
    name: "机械硬盘",
    spec: "EX2000HD000B",
    quantity: "3",
    required_date: "2026-07-30",
    project_code: "DEMO-PRJ-C",
    project_name: "DEMO-PRJ-C",
    purpose: "DEMO-PRJ-C",
    new_code_flag: "否",
    proxy_purchase_flag: "否",
    _master_backed: true,
    ...overrides,
  };
}

test("submission requires an applicant and at least one line", () => {
  const rules = loadRules();

  assert.match(rules.buildPayload({}, [existingLine()]).errors.join("；"), /申请人/);
  assert.match(rules.buildPayload({ applicant_name: "张三" }, []).errors.join("；"), /请购明细/);
});

test("submission validation identifies the exact missing field and detail row", () => {
  const rules = loadRules();
  const result = rules.buildPayload(
    { applicant_name: "张三" },
    [existingLine({ quantity: "0", project_code: "", project_name: "", purpose: "" })],
  );

  assert.deepEqual(
    Array.from(result.issues, (issue) => ({ ...issue })),
    [
      { message: "第 1 行请购数量必须大于 0", field: "quantity", lineIndex: 0 },
      { message: "第 1 行请选择用途（项目）", field: "project_code", lineIndex: 0 },
    ],
  );
});

test("submission keeps original input code and suggested code for a new material", () => {
  const rules = loadRules();
  const result = rules.buildPayload(
    { applicant_name: "张三", department: "研发部", contact: "example-contact-01" },
    [existingLine({
      material_code: "1.ELC.7.3.05.待编码",
      category_prefix: "1.ELC.7.3.05",
      new_code_flag: "是",
      _master_backed: false,
      suggested_code: "1.ELC.7.3.05.004",
    })],
    { idempotency_key: "request-20260726-0001" },
  );

  assert.deepEqual(Array.from(result.errors), []);
  assert.equal(result.payload.items[0].material_code, "1.ELC.7.3.05.待编码");
  assert.equal(result.payload.items[0].suggested_code, "1.ELC.7.3.05.004");
  assert.equal(result.payload.items[0].is_new_material, true);
  assert.equal(result.payload.applicant_name, "张三");
  assert.equal(Object.hasOwn(result.payload, "department"), false);
});

test("existing materials must be backed by the master database", () => {
  const rules = loadRules();
  const result = rules.buildPayload(
    { applicant_name: "张三" },
    [existingLine({ _master_backed: false })],
  );

  assert.match(result.errors.join("；"), /后台物料数据库/);
});

test("one demand request can keep a different project on each line", () => {
  const rules = loadRules();
  const result = rules.buildPayload(
    { applicant_name: "张三" },
    [
      existingLine(),
      existingLine({
        material_code: "1.ELC.7.3.05.003",
        project_code: "DEMO1000001",
        project_name: "DEMO-SYS-1001",
        purpose: "DEMO-SYS-1001",
      }),
    ],
  );

  assert.deepEqual(Array.from(result.errors), []);
  assert.equal(result.payload.items[0].purpose, "DEMO-PRJ-C");
  assert.equal(result.payload.items[1].purpose, "DEMO-SYS-1001");
});

test("tracking rows are ordered and expose downstream document information", () => {
  const rules = loadRules();
  const result = rules.normalizeTracking({
    flow_no: "MR-20000101-0001",
    status: "已转请购",
    events: [
      { id: 2, event_type: "审批", created_at: "2026-07-26T10:10:00" },
      { id: 1, event_type: "提交需求", created_at: "2026-07-26T10:00:00" },
    ],
    links: [{ downstream_type: "请购单", downstream_no: "PR-001", quantity: "3" }],
  });

  assert.equal(result.events[0].event_type, "提交需求");
  assert.equal(result.links[0].downstream_no, "PR-001");
  assert.equal(rules.statusTone("驳回"), "danger");
  assert.equal(rules.statusTone("已转请购"), "success");
});
