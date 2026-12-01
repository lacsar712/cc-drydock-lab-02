(function () {
  "use strict";
  var PAGE = "exit_survey.js";
  var UI = window.DrydockUI;
  function loadRows() {
    return UI.apiGet("/api/surveys").then(function (payload) {
      var items = payload.items || [];
      if (payload.alerts && payload.alerts.length) {
        console.info(PAGE, "alerts", payload.alerts.length);
      }
      return {
        items: items,
        gateSeals: payload.gate_seals || [],
        shadows: payload.shadows || [],
        reconciliation: payload.reconciliation || [],
      };
    });
  }
  function kitPill(value) {
    var span = document.createElement("span");
    span.className = "pill";
    span.textContent = value ? "齐套" : "未齐套";
    span.style.background = value ? "#d8f3e3" : "#fde8e8";
    span.style.color = value ? "#2d6a4f" : "#b33a3a";
    return span;
  }
  function verdictPill(value) {
    var span = document.createElement("span");
    span.className = "pill";
    span.textContent = value || "";
    span.style.background = value === "通过" ? "#d8f3e3" : "#eef3f8";
    span.style.color = value === "通过" ? "#2d6a4f" : "#2c4f6e";
    return span;
  }
  function render() {
    loadRows().then(function (payload) {
      UI.renderTable("data-table", [
        { key: 'survey_no', label: '贯验号' },
        { key: 'ship_name', label: '船名' },
        { key: 'result', label: '结果' },
        { key: 'gate_clearance', label: '门禁' },
        { key: 'checklist_json', label: '检查项' },
      ], payload.items);
      // 正式贯验闸印：齐套灯与结论严格分栏，不合成单绿灯
      UI.renderTable("gate-seal-table", [
        { key: 'ship_name', label: '船名' },
        { key: 'survey_no', label: '贯验号' },
        { key: 'kit_complete', label: '齐套灯', render: kitPill },
        { key: 'verdict', label: '结论', render: verdictPill },
        { key: 'fingerprint', label: '闸印指纹' },
      ], payload.gateSeals);
      // 旁影单列：非权威，不并入绿灯
      UI.renderTable("shadow-table", [
        { key: 'ship_name', label: '船名' },
        { key: 'shadow_kind', label: '影类型' },
        { key: 'grade', label: '缺陷级' },
        { key: 'detail', label: '影子明细' },
        { key: 'fingerprint', label: '指纹' },
      ], payload.shadows);
      // 跨表对账：每缺陷一行，齐套灯与结论分开看
      UI.renderTable("reconcile-table", [
        { key: 'ship_name', label: '船名' },
        { key: 'defect_code', label: '缺陷码' },
        { key: 'grade', label: '分级' },
        { key: 'wo_count', label: '工单数' },
        { key: 'kit_complete', label: '齐套灯', render: kitPill },
        { key: 'verdict', label: '结论', render: verdictPill },
      ], payload.reconciliation);
    }).catch(function (err) {
      UI.flash(err.message || "加载失败", true);
    });
  }
  function buildForm() {
    var host = document.getElementById("form-fields");
    if (!host) { return; }
    host.innerHTML = "";
    (function () {
      var lbl = document.createElement("label");
      lbl.textContent = "船舶ID ";
      var input = document.createElement("input");
      input.type = "number";
      input.name = "ship_id";
      input.dataset.key = "ship_id";
      lbl.appendChild(input);
      host.appendChild(lbl);
    })();
    (function () {
      var lbl = document.createElement("label");
      lbl.textContent = "贯验单号 ";
      var input = document.createElement("input");
      input.type = "text";
      input.name = "survey_no";
      input.dataset.key = "survey_no";
      lbl.appendChild(input);
      host.appendChild(lbl);
    })();
  }
  function readForm() {
    var data = {};
    document.querySelectorAll("[data-key]").forEach(function (node) {
      var key = node.dataset.key;
      if (node.type === "number") {
        data[key] = Number(node.value);
      } else {
        data[key] = node.value;
      }
    });
    return data;
  }
  document.getElementById("action-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var body = readForm();
    UI.apiPost("/api/surveys", body).then(function () {
      UI.flash("已写入坞检库", false);
      render();
    }).catch(function (err) {
      UI.flash(err.message, true);
    });
  });
  document.addEventListener('DOMContentLoaded', function () {
    buildForm();
    render();
  });
})();
