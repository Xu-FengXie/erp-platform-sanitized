(function () {
  function clean(value) {
    return String(value ?? "").trim();
  }

  function isYes(value) {
    return ["是", "yes", "y", "1", "true"].includes(clean(value).toLowerCase());
  }

  function makeIdempotencyKey() {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
    return `demand-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
  }

  function buildPayload(applicant = {}, sourceItems = [], options = {}) {
    const errors = [];
    const issues = [];
    const addIssue = (message, field = "", lineIndex = null) => {
      errors.push(message);
      issues.push({ message, field, lineIndex });
    };
    const applicantName = clean(applicant.applicant_name);
    if (!applicantName) addIssue("请填写申请人姓名", "applicant_name");
    if (!sourceItems.length) addIssue("请至少填写一条请购明细", "items");

    const items = sourceItems.map((source, index) => {
      const lineNo = index + 1;
      const isNew = isYes(source.new_code_flag ?? source.is_new_material);
      const quantity = Number(clean(source.quantity ?? source.requested_qty).replace(/,/g, ""));
      const projectNo = clean(source.project_code || source.project_no);
      const projectName = clean(source.project_name || source.purpose);
      const projectKey = projectNo || projectName;
      if (!Number.isFinite(quantity) || quantity <= 0) {
        addIssue(`第 ${lineNo} 行请购数量必须大于 0`, "quantity", index);
      }
      if (!projectKey) addIssue(`第 ${lineNo} 行请选择用途（项目）`, "project_code", index);
      if (!isNew && source._master_backed !== true) {
        addIssue(`第 ${lineNo} 行非新增物料必须来源于后台物料数据库`, "material_code", index);
      }
      return {
        material_code: clean(source.material_code || source.code),
        suggested_code: isNew ? clean(source.suggested_code) : "",
        category_prefix: clean(source.category_prefix),
        material_name: clean(source.name || source.material_name),
        spec: clean(source.spec),
        brand: clean(source.brand),
        product_desc: clean(source.product_desc),
        product_name: clean(source.product_name),
        brand_en: clean(source.brand_en),
        product_desc_en: clean(source.product_desc_en),
        material_attr: clean(source.material_attr) || "外购",
        unit: clean(source.unit) || "个",
        quantity: Number.isFinite(quantity) && quantity > 0 ? String(quantity) : clean(source.quantity),
        required_date: clean(source.required_date),
        project_code: projectNo,
        purpose: projectName,
        remark: clean(source.remark) || "无",
        is_new_material: isNew,
        is_proxy_purchase: isYes(source.proxy_purchase_flag ?? source.is_proxy_purchase),
      };
    });

    const first = sourceItems[0] || {};
    return {
      errors,
      issues,
      payload: {
        idempotency_key: clean(options.idempotency_key) || makeIdempotencyKey(),
        applicant_name: applicantName,
        contact: clean(applicant.contact),
        project_no: clean(first.project_code || first.project_no),
        project_name: clean(first.project_name || first.purpose),
        required_date: clean(first.required_date),
        purpose: clean(first.project_name || first.purpose),
        remark: clean(applicant.remark) || "无",
        items,
      },
    };
  }

  function statusTone(status) {
    const value = clean(status);
    if (["驳回", "退回", "已取消"].some((item) => value.includes(item))) return "danger";
    if (["已转请购", "已完成", "已审批", "已批准"].some((item) => value.includes(item))) return "success";
    if (["部分批准", "待建码", "待处理"].some((item) => value.includes(item))) return "warning";
    return "info";
  }

  function normalizeTracking(data = {}) {
    return {
      ...data,
      events: [...(data.events || [])].sort((left, right) => (
        String(left.created_at || "").localeCompare(String(right.created_at || ""))
        || Number(left.id || 0) - Number(right.id || 0)
      )),
      items: [...(data.items || [])].sort((left, right) => Number(left.line_no || 0) - Number(right.line_no || 0)),
      links: [...(data.links || [])],
    };
  }

  window.DemandSubmission = {
    buildPayload,
    makeIdempotencyKey,
    normalizeTracking,
    statusTone,
  };
})();
