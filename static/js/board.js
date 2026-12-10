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

  // Placed once before it shows, when it cannot be measured yet (so by its 18rem maximum
  // width, avoiding a frame at the viewport corner), and again with its real size.
  const placeRule = (rule, toggle, width, height) => {
    const rect = toggle.getBoundingClientRect();
    const viewWidth = document.documentElement.clientWidth;
    const below = rect.bottom + 6;
    const fitsBelow = below + height <= innerHeight || rect.top - 6 - height < 0;
    rule.style.top = `${fitsBelow ? below : rect.top - 6 - height}px`;
    rule.style.left = `${Math.max(8, Math.min(rect.left, viewWidth - 8 - width))}px`;
  };
  if ("showPopover" in HTMLElement.prototype) {
    board.querySelectorAll(".column-rule").forEach((rule) => {
      const toggle = board.querySelector(`[popovertarget="${rule.id}"]`);
      rule.addEventListener("beforetoggle", (event) => {
        if (event.newState !== "open") return;
        const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
        placeRule(rule, toggle, Math.min(18 * rem, document.documentElement.clientWidth - 32), 0);
      });
      rule.addEventListener("toggle", (event) => {
        if (event.newState === "open") placeRule(rule, toggle, rule.offsetWidth, rule.offsetHeight);
      });
    });
    const hideRule = () => document.querySelector(".column-rule:popover-open")?.hidePopover();
    board.addEventListener("scroll", hideRule, { passive: true });
    window.addEventListener("scroll", hideRule, { passive: true });
    // Mobile browsers resize the viewport's height when the URL bar shows or hides.
    let lastWidth = innerWidth;
    window.addEventListener("resize", () => {
      if (innerWidth !== lastWidth) hideRule();
      lastWidth = innerWidth;
    }, { passive: true });
  }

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

  // A move to another column changes the card, so it is no longer stale; the response only
  // carries counters. Reordering within a column leaves its age alone.
  const freshen = (card) => {
    card.classList.remove("stale");
    card.querySelector(".badge.stale")?.remove();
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
    }).then(() => {
      updateMore();
      if (event.from !== event.to) freshen(event.item);
    });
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
