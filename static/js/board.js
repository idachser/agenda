(() => {
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  document.addEventListener("htmx:configRequest", (event) => {
    event.detail.headers["X-CSRFToken"] = csrf;
  });

  // htmx 2 does not swap error responses, so the board would keep the dropped card
  // where the server refused it; reloading shows the real state.
  const recover = (message) => {
    if (message) window.alert(message);
    window.location.reload();
  };
  document.addEventListener("htmx:responseError", (event) => {
    const xhr = event.detail.xhr;
    const plain = (xhr.getResponseHeader("Content-Type") || "").startsWith("text/plain");
    recover(plain ? xhr.responseText : `Request failed (${xhr.status}); reloading the board.`);
  });
  document.addEventListener("htmx:sendError", () => recover("Network error; reloading the board."));

  document.querySelectorAll("details.dropdown").forEach((dropdown) => {
    const summary = dropdown.querySelector("summary");
    document.addEventListener("click", (event) => {
      if (dropdown.open && !dropdown.contains(event.target)) dropdown.open = false;
    });
    dropdown.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || !dropdown.open) return;
      dropdown.open = false;
      summary.focus();
    });
    dropdown.addEventListener("focusout", (event) => {
      if (event.relatedTarget && !dropdown.contains(event.relatedTarget)) dropdown.open = false;
    });
  });

  const sidebar = document.querySelector(".sidebar");
  if (sidebar && window.matchMedia("(max-width: 767px)").matches) sidebar.open = false;

  const board = document.getElementById("board");
  if (!board) return;

  // The card the dropped one now precedes: the next visible card, or, below the last
  // visible card of a collapsed Done column, the first hidden one.
  const anchorKey = (card, list) => {
    for (let next = card.nextElementSibling; next; next = next.nextElementSibling) {
      if (next.classList.contains("card")) return next.dataset.key;
    }
    const more = list.closest(".column").querySelector(".more");
    return more ? more.dataset.nextKey : "";
  };

  // The label was rendered with the page; after a drop into or out of the visible Done
  // cards it is recomputed from the fresh count.
  const updateMore = () => {
    const more = board.querySelector(".more");
    const count = document.getElementById("count-done");
    if (!more || !count) return;
    const shown = board.querySelectorAll('.cards[data-status="done"] .card').length;
    more.querySelector(".more-count").textContent = Math.max(Number(count.textContent) - shown, 1);
  };

  const onEnd = (event) => {
    if (event.from === event.to && event.oldIndex === event.newIndex) return;
    const url = board.dataset.moveUrl.replace("__KEY__", encodeURIComponent(event.item.dataset.key));
    htmx.ajax("POST", url, {
      swap: "none",
      values: {
        status: event.to.dataset.status,
        before: anchorKey(event.item, event.to),
        project: board.dataset.project,
        waiting: board.dataset.waiting,
        type: board.dataset.type,
      },
    }).then(updateMore);
  };

  board.querySelectorAll(".cards").forEach((list) => {
    Sortable.create(list, {
      group: "board",
      draggable: ".card",
      animation: 150,
      delay: 200,
      delayOnTouchOnly: true,
      onEnd,
    });
  });
})();
