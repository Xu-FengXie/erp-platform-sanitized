(() => {
  const endpoint = "/api/demand-requests/procurement-handoff";
  const byId = id => document.getElementById(id);
  const dialog = byId("procurementHandoffDialog");
  const info = byId("procurementHandoffInfo");
  const send = byId("procurementHandoffSend");
  let selection = null, rows = [], enabled = false, sending = false;
  const labels = {new:"未导入",pending:"待重试",blocked:"待核对",sent:"已导入"};
  const types = {standard:"标准件",processing:"定制件"};

  async function load() {
    const result = await api(endpoint + "/preview", {method:"POST",body:JSON.stringify(selection)});
    enabled = result.enabled;
    rows = result.rows;
    byId("procurementHandoffRows").innerHTML = rows.map(r => `<tr>
      <td>${escapeHtml(r.trace_no)}</td><td>${escapeHtml(r.code)}</td>
      <td>${escapeHtml(r.project)}</td><td>${escapeHtml(r.requester)}</td>
      <td>${types[r.platform] || "未识别"}</td><td>${escapeHtml(r.qty)}</td><td>${escapeHtml(r.unit)}</td>
      <td>${escapeHtml(r.oa || "-")}</td><td>${escapeHtml(r.pr || "-")}</td>
      <td title="${escapeHtml(r.handoff_error || "")}">${escapeHtml(labels[r.handoff_state] || r.handoff_state)}</td></tr>`).join("");
    const alreadySent = rows.every(row => row.handoff_state === "sent");
    send.disabled = !enabled || alreadySent;
    info.textContent = !enabled ? "采购接收接口尚未配置" : alreadySent ? "本批需求已导入" : `共 ${rows.length} 条待核对。`;
  }
  byId("procurementHandoffBtn").addEventListener("click", async () => {
    try {
      const chosen = selectedKingdeeSelection();
      selection = {demand_ids:chosen.demand_ids,item_ids:chosen.item_ids};
      await load();
      dialog.showModal();
    } catch (error) { showError(error); }
  });
  byId("procurementHandoffClose").addEventListener("click", () => { if (!sending) dialog.close(); });
  dialog.addEventListener("cancel", event => { if (sending) event.preventDefault(); });
  send.addEventListener("click", async () => {
    if (sending || !enabled) return;
    sending = true;
    send.disabled = true;
    byId("procurementHandoffClose").disabled = true;
    info.textContent = "正在发送采购需求...";
    try {
      const result = await api(endpoint + "/send", {method:"POST",body:JSON.stringify(selection)});
      await load();
      info.textContent = `已导入 ${result.sent} 条，待重试 ${result.pending} 条，待核对 ${result.blocked} 条。`;
      await Promise.all([loadSummary(), loadRequests()]);
    } catch (error) {
      info.textContent = "导入失败：" + error.message;
      send.disabled = false;
    } finally {
      sending = false;
      byId("procurementHandoffClose").disabled = false;
    }
  });
})();
