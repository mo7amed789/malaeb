/* malaeb · theme bootstrap. Runs synchronously before the stylesheet so the first
   paint already has the right theme (no flash); app.js owns the toggle itself. */
(function () {
  "use strict";
  var t = null;
  try { t = localStorage.getItem("malaeb-theme"); } catch (e) {}
  if (t !== "dark" && t !== "light") {
    t = (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) ? "dark" : "light";
  }
  document.documentElement.setAttribute("data-theme", t);
})();
