(function(){
  var opts = document.querySelectorAll(".lp-bundle-opt");
  for (var i = 0; i < opts.length; i++) {
    opts[i].addEventListener("click", function() {
      for (var j = 0; j < opts.length; j++) opts[j].classList.remove("is-selected");
      this.classList.add("is-selected");
    });
  }
  var thumbs = document.querySelectorAll(".lp-th");
  for (var k = 0; k < thumbs.length; k++) {
    thumbs[k].addEventListener("click", function() {
      var main = document.querySelector(".lp-hero-media .lp-img-wrap img");
      if (main && this.dataset.src) main.src = this.dataset.src;
    });
  }
})();
