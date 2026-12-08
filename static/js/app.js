(function () {
  // Offline / Online detection (SRS Section 18)
  function updateOnlineState() {
    var banner = document.getElementById("offline-banner");
    if (!banner) return;
    if (navigator.onLine) {
      banner.classList.remove("visible");
    } else {
      banner.classList.add("visible");
    }
  }
  window.addEventListener("online", updateOnlineState);
  window.addEventListener("offline", updateOnlineState);
  updateOnlineState();

  // Confirmation dialogs for critical actions
  document.addEventListener("click", function (e) {
    var target = e.target.closest("[data-confirm]");
    if (target) {
      var msg = target.getAttribute("data-confirm");
      if (!window.confirm(msg)) {
        e.preventDefault();
      }
    }
  });

  // Render UTC ISO timestamps in local time unambiguously
  document.querySelectorAll("[data-utc]").forEach(function (el) {
    var iso = el.getAttribute("data-utc");
    if (!iso) return;
    var d = new Date(iso);
    if (!isNaN(d.getTime())) {
      el.textContent = d.toLocaleString();
    }
  });
})();
