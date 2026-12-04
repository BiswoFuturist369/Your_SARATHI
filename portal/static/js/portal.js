// Rajya Parivahan Sewa (Demo) - Client utility controls
(function () {
  window.setTextSize = function (mode) {
    document.body.classList.remove("font-sm", "font-md", "font-lg");
    document.body.classList.add("font-" + mode);
    try {
      localStorage.setItem("rps_font_size", mode);
    } catch (e) {}
  };

  window.toggleContrast = function () {
    document.body.classList.toggle("high-contrast");
    try {
      localStorage.setItem(
        "rps_contrast",
        document.body.classList.contains("high-contrast") ? "1" : "0"
      );
    } catch (e) {}
  };

  try {
    var savedFont = localStorage.getItem("rps_font_size");
    if (savedFont) {
      window.setTextSize(savedFont);
    }
    if (localStorage.getItem("rps_contrast") === "1") {
      document.body.classList.add("high-contrast");
    }
  } catch (e) {}
})();
