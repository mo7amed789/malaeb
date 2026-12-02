/* malaeb · interface behaviour. No dependencies, no inline handlers (CSP-safe). */
(function () {
  "use strict";

  var body = document.body;
  var side = document.getElementById("sidebar");
  var opener = document.querySelector("[data-nav-open]");
  var MOBILE = 980;

  function isMobile() { return window.innerWidth <= MOBILE; }

  function syncInert() {
    if (!side) return;
    try { side.inert = isMobile() && !body.classList.contains("nav-open"); } catch (e) {}
  }

  function setNav(open) {
    body.classList.toggle("nav-open", open);
    if (opener) opener.setAttribute("aria-expanded", open ? "true" : "false");
    syncInert();
    if (!isMobile()) return;
    if (open && side) {
      var first = side.querySelector("a[href], button");
      if (first) first.focus({ preventScroll: true });
    } else if (opener) {
      opener.focus({ preventScroll: true });
    }
  }

  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-nav-open]")) { setNav(true); return; }
    if (e.target.closest("[data-nav-close]")) { setNav(false); return; }
    if (body.classList.contains("nav-open") && side && !side.contains(e.target)) { setNav(false); return; }

    var copy = e.target.closest("[data-copy]");
    if (!copy) return;
    e.preventDefault();
    var value = copy.getAttribute("data-copy") || "";
    var target = copy.querySelector(".copy-label") || copy;
    var original = target.textContent;
    var finish = function () {
      copy.classList.add("is-copied");
      target.textContent = copy.getAttribute("data-copied-label") || "تم النسخ";
      setTimeout(function () {
        copy.classList.remove("is-copied");
        target.textContent = original;
      }, 1600);
    };
    var fallback = function () {
      var t = document.createElement("textarea");
      t.value = value;
      t.setAttribute("readonly", "");
      t.style.position = "fixed";
      t.style.opacity = "0";
      document.body.appendChild(t);
      t.select();
      try { document.execCommand("copy"); finish(); } catch (err) {}
      document.body.removeChild(t);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(value).then(finish, fallback);
    } else {
      fallback();
    }
  });

  var ipOpen = document.querySelector("[data-instapay-open]");
  if (ipOpen) {
    ipOpen.addEventListener("click", function () {
      var start = Date.now();
      window.open("instapay://", "_blank");
      setTimeout(function () {
        if (document.hidden || Date.now() - start > 3000) return;
        var area = document.querySelector("[data-instapay-area]");
        if (!area) return;
        area.textContent = "";
        var p = document.createElement("p");
        p.className = "muted";
        p.textContent = "التطبيق ما اتفتحش. حوّل من تطبيق البنك بتاعك على رقم إنستاباي اللي فوق.";
        area.appendChild(p);
      }, 1000);
    });
  }

  var themeBtn = document.querySelector("[data-theme-toggle]");
  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      var next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try { localStorage.setItem("malaeb-theme", next); } catch (e) {}
    });
  }

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && body.classList.contains("nav-open")) setNav(false);
  });

  window.addEventListener("resize", function () {
    if (!isMobile() && body.classList.contains("nav-open")) setNav(false);
    syncInert();
  });

  var ticking = false;
  window.addEventListener("scroll", function () {
    if (ticking) return;
    ticking = true;
    window.requestAnimationFrame(function () {
      body.classList.toggle("scrolled", window.scrollY > 8);
      ticking = false;
    });
  }, { passive: true });

  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (form.dataset && form.dataset.confirm && !window.confirm(form.dataset.confirm)) {
      e.preventDefault();
    }
  });

  /* Back from the browser cache must never show a dashboard after logout. */
  window.addEventListener("pageshow", function (e) {
    if (e.persisted && document.body.classList.contains("app")) window.location.reload();
  });

  /* Day switch (daynav): stay where you were instead of jumping to the top.
     Click saves scrollY for this pathname; load restores it only when the path
     matches, then clears it — any other navigation starts at the top as usual. */
  var SCROLL_KEY = "malaeb-daynav-scroll";
  document.addEventListener("click", function (e) {
    var a = e.target.closest(".daynav a[href]");
    if (!a) return;
    try {
      sessionStorage.setItem(SCROLL_KEY, JSON.stringify({ p: location.pathname, y: window.scrollY }));
    } catch (err) {}
  });
  (function restoreDayScroll() {
    var saved = null;
    try {
      saved = JSON.parse(sessionStorage.getItem(SCROLL_KEY) || "null");
      sessionStorage.removeItem(SCROLL_KEY);
    } catch (err) {}
    if (!saved || saved.p !== location.pathname) return;
    function apply() {
      var max = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
      window.scrollTo(0, Math.min(saved.y || 0, max));
    }
    // نستنى اكتمال التحميل عشان أبعاد الصفحة تكون صح قبل ما نرجّع المكان
    if (document.readyState === "complete") apply();
    else window.addEventListener("load", apply);
  })();

  syncInert();
  body.classList.toggle("scrolled", window.scrollY > 8);
})();

  // ---- idle sign-out (admin shell only: the logout form carries the per-role limits; the server enforces them on requests too)
  var logoutForm = document.querySelector("form[action='/logout'][data-idle-limit]");
  if (logoutForm) {
    var idleLimit = parseInt(logoutForm.getAttribute("data-idle-limit"), 10) || 0;
    var idleWarn = parseInt(logoutForm.getAttribute("data-idle-warn"), 10) || 60;
    var warnAt = Math.max(1, idleLimit - idleWarn) * 1000;
    var warnT = null, outT = null, tickT = null, warnEl = null, remain = 0, lastReset = 0;

    function hideWarn() {
      if (warnEl) { warnEl.remove(); warnEl = null; }
      if (tickT) { clearInterval(tickT); tickT = null; }
    }
    function showWarn() {
      if (warnEl) return;
      remain = Math.max(1, Math.round((idleLimit * 1000 - warnAt) / 1000));
      warnEl = document.createElement("div");
      warnEl.className = "idle-warn";
      warnEl.setAttribute("role", "alert");
      var msg = document.createElement("span");
      msg.className = "idle-warn-t";
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-sm";
      btn.textContent = "أنا لسه موجود";
      warnEl.appendChild(msg);
      warnEl.appendChild(btn);
      document.body.appendChild(warnEl);
      function paint() { msg.textContent = "هيتم تسجيل خروجك خلال " + remain + " ثانية بسبب عدم النشاط."; }
      paint();
      tickT = setInterval(function () { if (remain > 0) { remain -= 1; paint(); } }, 1000);
    }
    function arm() {
      if (warnT) clearTimeout(warnT);
      if (outT) clearTimeout(outT);
      hideWarn();
      warnT = setTimeout(showWarn, warnAt);
      outT = setTimeout(function () { logoutForm.submit(); }, idleLimit * 1000);
    }
    ["mousemove", "mousedown", "keydown", "scroll", "touchstart"].forEach(function (ev) {
      window.addEventListener(ev, function () {
        var t = Date.now();
        if (t - lastReset < 1000) return;
        lastReset = t;
        arm();
      }, { passive: true });
    });
    arm();
  }
