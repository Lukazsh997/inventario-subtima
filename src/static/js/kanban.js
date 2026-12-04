// Quadro de chamados: arrastar e soltar (mouse) ou menu "Mover para" (toque e teclado).
(function () {
  "use strict";
  var board = document.getElementById("kanban");
  if (!board) { return; }
  var csrf = board.dataset.csrf;
  var dragged = null;
  var pending = null; // { card, column } aguardando a observação do modal
  var modalEl = document.getElementById("moveModal");
  var modal = modalEl ? bootstrap.Modal.getOrCreateInstance(modalEl) : null;

  function columnFor(status) { return board.querySelector('.kanban-col[data-status="' + status + '"]'); }

  function refreshCounts() {
    board.querySelectorAll(".kanban-col").forEach(function (col) {
      var n = col.querySelectorAll(".kanban-card").length;
      col.querySelector('[data-role="count"]').textContent = n;
      col.querySelector(".kanban-empty").hidden = n > 0;
    });
  }

  function toast(message) {
    document.getElementById("kanbanToastBody").textContent = message;
    bootstrap.Toast.getOrCreateInstance(document.getElementById("kanbanToast")).show();
  }

  function send(card, column, note) {
    var body = new URLSearchParams({ status: column.dataset.status, nota: note || "" });
    card.classList.add("is-saving");
    return fetch(card.dataset.moveUrl, {
      method: "POST",
      headers: { "X-CSRFToken": csrf, "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded" },
      body: body.toString(),
      credentials: "same-origin"
    }).then(function (response) {
      return response.json().catch(function () { return { ok: false, error: "Erro ao salvar (HTTP " + response.status + ")." }; });
    }).then(function (data) {
      card.classList.remove("is-saving");
      if (!data.ok) { throw new Error(data.error || "Não foi possível mover o chamado."); }
      var list = column.querySelector('[data-role="list"]');
      list.insertBefore(card, list.firstChild);
      if (data.assignee) {
        var icon = document.createElement("i");
        icon.className = "bi bi-person-fill";
        card.querySelector('[data-role="assignee"]').replaceChildren(icon, document.createTextNode(" " + data.assignee));
      }
      // Atualiza o menu "Mover para" do cartão.
      card.querySelectorAll("[data-move-to]").forEach(function (item) {
        item.closest("li").hidden = item.dataset.moveTo === data.status;
      });
      refreshCounts();
      return data;
    });
  }

  function move(card, column) {
    if (!card || !column || card.closest(".kanban-col") === column) { return; }
    if (column.dataset.note && modal) {
      pending = { card: card, column: column };
      document.getElementById("moveModalTitle").textContent = "Mover para " + column.dataset.label;
      document.getElementById("moveNoteLabel").textContent = column.dataset.note;
      document.getElementById("moveNote").value = "";
      document.getElementById("moveError").classList.add("d-none");
      modal.show();
      return;
    }
    send(card, column, "").catch(function (error) { toast(error.message); });
  }

  if (modalEl) {
    modalEl.addEventListener("shown.bs.modal", function () { document.getElementById("moveNote").focus(); });
    modalEl.addEventListener("hidden.bs.modal", function () { pending = null; });
    document.getElementById("moveForm").addEventListener("submit", function (event) {
      event.preventDefault();
      if (!pending) { return; }
      var note = document.getElementById("moveNote").value.trim();
      var errorBox = document.getElementById("moveError");
      if (!note) { errorBox.textContent = "Preencha este campo."; errorBox.classList.remove("d-none"); return; }
      var target = pending;
      send(target.card, target.column, note).then(function () { modal.hide(); }).catch(function (error) {
        errorBox.textContent = error.message; errorBox.classList.remove("d-none");
      });
    });
  }

  board.addEventListener("dragstart", function (event) {
    var card = event.target.closest(".kanban-card[draggable]");
    if (!card) { return; }
    dragged = card;
    card.classList.add("is-dragging");
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", card.dataset.ticket);
  });
  board.addEventListener("dragend", function () {
    if (dragged) { dragged.classList.remove("is-dragging"); }
    dragged = null;
    board.querySelectorAll(".is-over").forEach(function (el) { el.classList.remove("is-over"); });
  });
  board.addEventListener("dragover", function (event) {
    var column = event.target.closest(".kanban-col");
    if (!dragged || !column) { return; }
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    board.querySelectorAll(".is-over").forEach(function (el) { if (el !== column) { el.classList.remove("is-over"); } });
    column.classList.add("is-over");
  });
  board.addEventListener("drop", function (event) {
    var column = event.target.closest(".kanban-col");
    if (!dragged || !column) { return; }
    event.preventDefault();
    column.classList.remove("is-over");
    move(dragged, column);
  });
  board.addEventListener("click", function (event) {
    var item = event.target.closest("[data-move-to]");
    if (!item) { return; }
    move(item.closest(".kanban-card"), columnFor(item.dataset.moveTo));
  });

  // Atualiza o quadro a cada 2 minutos quando a aba está visível e ninguém está mexendo nele.
  setInterval(function () {
    if (document.visibilityState === "visible" && !dragged && !pending && !document.querySelector(".dropdown-menu.show")) {
      window.location.reload();
    }
  }, 120000);
})();
