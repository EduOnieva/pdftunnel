// The panel's three comforts. Every page works without this file.
(function () {
  "use strict";

  // 1. "Copy the link": the button stays hidden without a script, and the field can be
  //    copied by hand
  document.querySelectorAll("[data-copy]").forEach(function (button) {
    var field = document.getElementById(button.getAttribute("data-copy"));
    if (!field || !navigator.clipboard) { return; }
    button.hidden = false;
    button.addEventListener("click", function () {
      navigator.clipboard.writeText(field.value).then(function () {
        var label = button.textContent;
        button.textContent = button.getAttribute("data-copied");
        setTimeout(function () { button.textContent = label; }, 2000);
      });
    });
  });

  // 2. The chosen file's name and size, before the upload starts
  var file = document.getElementById("file");
  var note = document.getElementById("file-note");
  if (file && note) {
    var limit = note.textContent;
    file.addEventListener("change", function () {
      var chosen = file.files && file.files[0];
      if (!chosen) { note.textContent = limit; return; }
      var megabytes = chosen.size / 1048576;
      note.textContent = chosen.name + " · " + megabytes.toFixed(1) + " MB · " + limit;
    });
  }

  // 3. The tick "On the list page" follows the chosen host name, until it is touched
  var host = document.getElementById("host");
  var listed = document.getElementById("listed");
  if (host && listed && document.querySelector("form[action='/new']")) {
    var touched = false;
    listed.addEventListener("change", function () { touched = true; });
    host.addEventListener("change", function () {
      var option = host.options[host.selectedIndex];
      if (!touched && option) { listed.checked = option.getAttribute("data-listed") === "1"; }
    });
  }
})();
