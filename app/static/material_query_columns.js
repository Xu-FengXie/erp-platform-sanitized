(function exposeMaterialQueryColumns(global) {
  global.MaterialQueryColumns = Object.freeze([
    Object.freeze({ key: "code", label: "物料代码" }),
    Object.freeze({ key: "name", label: "物料名称" }),
    Object.freeze({ key: "spec", label: "规格型号" }),
    Object.freeze({ key: "product_desc", label: "产品描述" }),
    Object.freeze({ key: "product_name", label: "Product name" }),
    Object.freeze({ key: "product_desc_en", label: "Product description" }),
    Object.freeze({ key: "brand", label: "商品品牌" }),
    Object.freeze({ key: "brand_en", label: "Brand" }),
    Object.freeze({ key: "unit", label: "计量单位" }),
    Object.freeze({ key: "material_attr", label: "物料属性" }),
    Object.freeze({ key: "material_status", label: "物料状态" }),
  ]);
})(window);
