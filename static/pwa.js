/* malaeb · installable app support: service worker, offline notice, install button. */
(function () {
  "use strict";
  var MSG = "أنت غير متصل بالإنترنت. المواعيد والحجز محتاجين اتصال، ومفيش أي حجز هيتم لحد ما الاتصال يرجع.";

  if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost")) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () {});
    });
  }

  var bar = null;
  function show() {
    if (bar) return;
    bar = document.createElement("div");
    bar.className = "offline-bar";
    bar.setAttribute("role", "alert");
    bar.textContent = MSG;
    document.body.appendChild(bar);
  }
  function hide() { if (bar) { bar.remove(); bar = null; } }
  function sync() { if (navigator.onLine) hide(); else show(); }
  window.addEventListener("offline", sync);
  window.addEventListener("online", sync);
  document.addEventListener("DOMContentLoaded", sync);

  // never let a booking or admin form go out while offline: say so instead of a browser error page
  document.addEventListener("submit", function (ev) {
    if (!navigator.onLine) { ev.preventDefault(); ev.stopImmediatePropagation(); show(); }
  }, true);

  document.addEventListener("click", function (ev) {
    var t = ev.target.closest ? ev.target.closest("[data-reload],[data-print],[data-install]") : null;
    if (!t) return;
    if (t.hasAttribute("data-reload")) { location.reload(); return; }
    if (t.hasAttribute("data-print")) {
      var card = t.closest(".qrcard");
      var all = document.querySelectorAll(".qrcard");
      for (var i = 0; i < all.length; i++) all[i].classList.remove("printing");
      if (card) card.classList.add("printing");
      document.body.classList.toggle("print-one", !!card);
      window.print();
    }
  });
  window.addEventListener("afterprint", function () {
    document.body.classList.remove("print-one");
    var all = document.querySelectorAll(".qrcard.printing");
    for (var i = 0; i < all.length; i++) all[i].classList.remove("printing");
  });

  var deferred = null, btn = null;
  window.addEventListener("beforeinstallprompt", function (ev) {
    ev.preventDefault();
    deferred = ev;
    if (btn || !document.body) return;
    btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-sm pwa-install";
    btn.textContent = "ثبّت التطبيق على موبايلك";
    btn.addEventListener("click", function () {
      if (!deferred) return;
      deferred.prompt();
      deferred.userChoice.then(function () { deferred = null; if (btn) { btn.remove(); btn = null; } });
    });
    document.body.appendChild(btn);
  });
  window.addEventListener("appinstalled", function () { if (btn) { btn.remove(); btn = null; } deferred = null; });
})();
