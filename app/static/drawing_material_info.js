(function exposeDrawingMaterialInfo(global) {
  const fields = Object.freeze([
    "drawing_no", "name_cn", "name_en", "category", "group", "subgroup", "group_path",
    "material_code", "material_name", "material_spec", "material_description",
    "material_product_name", "material_description_en", "material_supplier",
    "material_brand", "material_brand_en", "material_unit",
  ]);
  const normalize = (value) => String(value ?? "").normalize("NFKC").toLowerCase().replace(/[-_\s]+/g, "");
  global.DrawingMaterialInfo = Object.freeze({
    matchesQuery(row, query) {
      const keyword = normalize(query);
      return !keyword || fields.some((field) => normalize(row[field]).includes(keyword));
    },
    metadataRows(row) {
      return [
        ["物料代码", row.material_code || "未绑定"],
        ["物料名称", row.material_name],
        ["规格型号", row.material_spec],
        ["描述", row.material_description],
        ["商品品牌", row.material_brand],
        ["Brand", row.material_brand_en],
      ];
    },
  });
})(window);
