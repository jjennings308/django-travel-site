// Warn before leaving a page with unsaved form changes (standards-alignment S4).
// Forms marked data-unsaved-warning are compared with a snapshot taken when the page loaded; submitting the
// form (or any form on the page) clears the warning. Pages opened inside the trip page's item panel don't load
// this script, so the panel is unaffected.
(function () {
  "use strict";
  var watched = [];
  var submitting = false;

  function snapshot(form) {
    var parts = [];
    new FormData(form).forEach(function (value, key) {
      parts.push(key + "=" + (typeof value === "string" ? value : value.name + ":" + value.size));
    });
    return parts.join("&");
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("form[data-unsaved-warning]").forEach(function (form) {
      watched.push({ form: form, initial: snapshot(form) });
    });
    document.addEventListener("submit", function () { submitting = true; }, true);
  });

  window.addEventListener("beforeunload", function (event) {
    if (submitting) return;
    for (var i = 0; i < watched.length; i++) {
      if (snapshot(watched[i].form) !== watched[i].initial) {
        event.preventDefault();
        event.returnValue = "";
        return;
      }
    }
  });
})();
