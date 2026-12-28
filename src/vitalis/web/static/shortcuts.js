/* Optional keyboard shortcuts (Settings > Appearance). "g" then a letter goes to a page. Nothing else needs this file. */
(function () {
  var targets = { t: "/", l: "/log", p: "/plans", r: "/reminders", s: "/settings", a: "/settings/appearance", n: "/settings/notifications" };
  var armed = false;
  var timer = null;
  document.addEventListener("keydown", function (event) {
    if (event.ctrlKey || event.metaKey || event.altKey) { return; }
    var el = event.target;
    var tag = el && el.tagName ? el.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || tag === "select" || (el && el.isContentEditable)) { return; }
    if (typeof event.key !== "string") { return; }
    var key = event.key.toLowerCase();
    if (!armed) {
      if (key === "g") { armed = true; timer = setTimeout(function () { armed = false; }, 1500); }
      return;
    }
    armed = false;
    clearTimeout(timer);
    if (Object.prototype.hasOwnProperty.call(targets, key)) { window.location.href = targets[key]; }
  });
})();
