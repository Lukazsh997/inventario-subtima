// Caixa de tarefas: edição direto na tabela (status, prioridade, prazo, projeto, responsável)
// e envio de arquivos arrastando para a área de anexos.
(function () {
  "use strict";

  // --- Tabela ---------------------------------------------------------------------------
  var table = document.getElementById("task-table");
  if (table) {
    var csrf = table.dataset.csrf;

    var toast = function (message) {
      document.getElementById("taskToastBody").textContent = message;
      bootstrap.Toast.getOrCreateInstance(document.getElementById("taskToast")).show();
    };

    var save = function (row, field, value) {
      var body = new URLSearchParams({ field: field, value: value, agrupar: table.dataset.agrupar, show_owner: table.dataset.showOwner });
      row.classList.add("is-saving");
      return fetch(row.dataset.fieldUrl, {
        method: "POST",
        headers: { "X-CSRFToken": csrf, "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded" },
        body: body.toString(),
        credentials: "same-origin"
      }).then(function (response) {
        return response.json().catch(function () { return { ok: false, error: "Erro ao salvar (HTTP " + response.status + ")." }; });
      }).then(function (data) {
        row.classList.remove("is-saving");
        if (!data.ok) { throw new Error(data.error || "Não foi possível salvar."); }
        if (data.group !== row.dataset.group) { window.location.reload(); return; }  // mudou de grupo
        var holder = document.createElement("tbody");
        holder.innerHTML = data.row.trim();
        var fresh = holder.firstElementChild;
        row.replaceWith(fresh);
        fresh.classList.add("is-saved");
        setTimeout(function () { fresh.classList.remove("is-saved"); }, 900);
      }).catch(function (error) {
        row.classList.remove("is-saving");
        toast(error.message);
      });
    };

    table.addEventListener("click", function (event) {
      var item = event.target.closest("[data-set-field]");
      if (!item) { return; }
      save(item.closest(".task-row"), item.dataset.setField, item.dataset.value);
    });
    table.addEventListener("change", function (event) {
      var input = event.target.closest(".task-inline");
      if (!input) { return; }
      save(input.closest(".task-row"), input.dataset.field, input.value);
    });
    table.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && event.target.classList.contains("task-topic")) { event.preventDefault(); event.target.blur(); }
    });
  }

  // --- Anexos (página da tarefa) ---------------------------------------------------------
  var drop = document.getElementById("task-drop");
  if (drop) {
    var input = document.getElementById("task-files");
    var send = function () { if (input.files.length) { drop.requestSubmit ? drop.requestSubmit() : drop.submit(); } };
    input.addEventListener("change", send);
    ["dragenter", "dragover"].forEach(function (name) {
      drop.addEventListener(name, function (event) { event.preventDefault(); drop.classList.add("is-over"); });
    });
    ["dragleave", "drop"].forEach(function (name) {
      drop.addEventListener(name, function () { drop.classList.remove("is-over"); });
    });
    drop.addEventListener("drop", function (event) {
      event.preventDefault();
      input.files = event.dataTransfer.files;
      send();
    });
  }
})();
