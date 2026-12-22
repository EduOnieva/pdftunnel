// The panel's comforts, and one thing more: the name of this browser's time zone, for a
// document that starts at a time. Every page works without this file; only that one choice
// is not offered then.
(function () {
  "use strict";

  // 1. "Copy the link": the button stays hidden without a script, and the link can be
  //    copied by hand. On a document's page it copies its field; in the list, its own value
  document.querySelectorAll("[data-copy], [data-copy-value]").forEach(function (button) {
    var field = document.getElementById(button.getAttribute("data-copy"));
    var value = button.getAttribute("data-copy-value");
    if ((!field && !value) || !navigator.clipboard) { return; }
    button.hidden = false;
    button.addEventListener("click", function () {
      navigator.clipboard.writeText(field ? field.value : value).then(function () {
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
      // A small file in KB: "0.0 MB" says nothing
      var size = chosen.size < 1048576
        ? Math.max(1, Math.round(chosen.size / 1024)) + " KB"
        : (chosen.size / 1048576).toFixed(1) + " MB";
      note.textContent = chosen.name + " · " + size + " · " + limit;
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

  // 4. A start time is typed as this browser's clock shows it. Only the browser knows its
  //    time zone: its name goes with the form, and the server works out the moment. What
  //    needs the name stays hidden without it
  var zone = "";
  try { zone = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch (e) { zone = ""; }
  if (zone) {
    document.querySelectorAll("input[name=zone]").forEach(function (field) { field.value = zone; });
    document.querySelectorAll("[data-zone-name]").forEach(function (name) { name.textContent = zone; });
    document.querySelectorAll("[data-needs-zone]").forEach(function (block) { block.hidden = false; });
    // The day and the time are there only while "at a time" is the choice; a form that
    // comes back with that choice made opens with them
    var timed = document.querySelector("input[name=start_mode][value=timed]");
    var when = document.querySelector("[data-start-when]");
    if (timed && when) {
      var showWhen = function () { when.hidden = !timed.checked; };
      document.querySelectorAll("input[name=start_mode]").forEach(function (choice) {
        choice.addEventListener("change", showWhen);
      });
      showWhen();
    }
    // 5. The moment a document starts, as this browser's clock will show it. The page
    //    carries it in UTC; the browser's own rules turn it round, a second way to the
    //    same answer as the server's
    var two = function (n) { return (n < 10 ? "0" : "") + n; };
    document.querySelectorAll("time[data-local]").forEach(function (shown) {
      var at = new Date(shown.getAttribute("datetime"));
      if (isNaN(at.getTime())) { return; }
      var text = at.getFullYear() + "-" + two(at.getMonth() + 1) + "-" + two(at.getDate()) +
        " " + two(at.getHours()) + ":" + two(at.getMinutes());
      if (at.getSeconds()) { text += ":" + two(at.getSeconds()); }
      shown.textContent = text + " (" + zone + ")";
    });
  }
})();
