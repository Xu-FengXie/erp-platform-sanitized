(function () {
  function number(value) {
    const result = Number(String(value ?? "0").replace(/,/g, "").trim());
    return Number.isFinite(result) ? result : 0;
  }

  function latestSnapshot(item = {}) {
    return (item.snapshots || []).at(-1) || {};
  }

  function previewAllocation(item = {}, approvedQty = null) {
    const approved = Math.max(0, number(approvedQty ?? item.requested_qty));
    if (item.is_new_material === "是") {
      return { approved, stock: 0, pipeline: 0, purchase: approved };
    }
    const snapshot = latestSnapshot(item);
    const stock = Math.min(approved, Math.max(0, number(snapshot.available_stock_qty)));
    const pipeline = Math.min(Math.max(approved - stock, 0), Math.max(0, number(snapshot.pipeline_qty)));
    return {
      approved,
      stock,
      pipeline,
      purchase: Math.max(approved - stock - pipeline, 0),
    };
  }

  function itemActionHint(item = {}) {
    if (item.is_new_material === "是" && !String(item.final_material_code || "").trim()) {
      return "批准后待确认物料代码";
    }
    const allocation = previewAllocation(item);
    if (allocation.purchase > 0) return `预计需请购 ${allocation.purchase}`;
    if (allocation.pipeline > 0) return "预计由在途/待入库满足";
    return "预计由库存满足";
  }

  function convertibleDemandIds(demands = []) {
    return demands.flatMap((demand) => {
      const eligible = (demand.items || []).some((item) => (
        ["待请购", "已批准"].includes(item.status)
        && number(item.purchase_qty) > number(item.converted_qty)
      ));
      return eligible ? [demand.id] : [];
    });
  }

  window.DemandApprovalRules = {
    itemActionHint,
    latestSnapshot,
    previewAllocation,
    convertibleDemandIds,
  };
})();
