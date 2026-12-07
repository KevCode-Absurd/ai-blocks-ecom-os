(function() {
  var QUIZ_DATA = __QUIZ_DATA__;

  function evaluateQuiz(answers, customCfg) {
    var cfg = customCfg || QUIZ_DATA;
    var ans = answers || {};
    var skus = cfg.skus || [];
    var stepsById = {};
    for (var i = 0; i < (cfg.steps || []).length; i++) {
      stepsById[cfg.steps[i].id] = cfg.steps[i];
    }

    var scores = {};
    var excluded = {};
    var maxPriceCap = null;
    for (var s = 0; s < skus.length; s++) {
      scores[skus[s].id] = 0;
    }

    var path = [];
    var curId = (cfg.steps && cfg.steps[0]) ? cfg.steps[0].id : null;
    var guard = 0;
    while (curId && stepsById[curId] && guard < 20) {
      guard++;
      var step = stepsById[curId];
      path.push(curId);
      var pickedOptId = ans[curId];
      if (!pickedOptId) break;
      var opt = null;
      for (var o = 0; o < step.options.length; o++) {
        if (step.options[o].id === pickedOptId) { opt = step.options[o]; break; }
      }
      if (!opt) break;

      var w = opt.weights || {};
      for (var skuId in w) {
        if (Object.prototype.hasOwnProperty.call(w, skuId)) {
          scores[skuId] = (scores[skuId] || 0) + Number(w[skuId] || 0);
        }
      }
      var exList = opt.exclude_skus || [];
      for (var e = 0; e < exList.length; e++) excluded[exList[e]] = true;
      var exTags = opt.exclude_tags || [];
      for (var s2 = 0; s2 < skus.length; s2++) {
        var stags = skus[s2].tags || [];
        for (var t = 0; t < exTags.length; t++) {
          if (stags.indexOf(exTags[t]) >= 0) excluded[skus[s2].id] = true;
        }
      }
      if (opt.max_price !== undefined && opt.max_price !== null) {
        var cap = Number(opt.max_price);
        if (maxPriceCap === null || cap < maxPriceCap) maxPriceCap = cap;
      }
      curId = opt.next_step || null;
    }

    var eligible = [];
    for (var k = 0; k < skus.length; k++) {
      var item = skus[k];
      if (excluded[item.id]) continue;
      if (maxPriceCap !== null && Number(item.price_num || 0) > maxPriceCap) continue;
      eligible.push({
        sku: item,
        score: scores[item.id] || 0
      });
    }

    // Deterministic tie-breaking: score DESC -> hero flag -> catalog_index ASC -> name ASC
    eligible.sort(function(a, b) {
      if (b.score !== a.score) return b.score - a.score;
      if (!!b.sku.is_hero !== !!a.sku.is_hero) return b.sku.is_hero ? 1 : -1;
      if ((a.sku.catalog_index || 0) !== (b.sku.catalog_index || 0)) {
        return (a.sku.catalog_index || 0) - (b.sku.catalog_index || 0);
      }
      return String(a.sku.name).localeCompare(String(b.sku.name));
    });

    if (!eligible.length) {
      return {
        matched: false,
        winner: null,
        runnerUp: null,
        fallbackBestSeller: cfg.best_seller || skus[0] || null,
        reason: "No catalog SKU satisfies every selected filter constraint.",
        scores: scores,
        path: path
      };
    }
    return {
      matched: true,
      winner: eligible[0].sku,
      winnerScore: eligible[0].score,
      runnerUp: eligible.length > 1 ? eligible[1].sku : null,
      fallbackBestSeller: cfg.best_seller || skus[0] || null,
      scores: scores,
      path: path
    };
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { config: QUIZ_DATA, evaluate: evaluateQuiz };
  }
  if (typeof window !== "undefined") {
    window.__ECOMOS_QUIZ__ = { config: QUIZ_DATA, evaluate: evaluateQuiz };
  }
  if (typeof document === "undefined") return;

  function mountQuiz() {
    var root = document.getElementById("ecomos-quiz-root");
    if (!root || !QUIZ_DATA.steps || !QUIZ_DATA.steps.length) return;
    var stepsById = {};
    for (var i = 0; i < QUIZ_DATA.steps.length; i++) stepsById[QUIZ_DATA.steps[i].id] = QUIZ_DATA.steps[i];
    var history = [QUIZ_DATA.steps[0].id];
    var answers = {};
    var done = false;

    function esc(s) {
      return String(s || "").replace(/[&<>"]/g, function(c) {
        return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c];
      });
    }

    function draw() {
      var curId = history[history.length - 1];
      var step = stepsById[curId];
      if (!done && step) {
        var pct = Math.round((history.length / QUIZ_DATA.steps.length) * 100);
        var optsHtml = step.options.map(function(o) {
          var sel = answers[step.id] === o.id ? " is-selected" : "";
          return '<button type="button" class="qz-opt' + sel + '" data-opt="' + esc(o.id) + '">' +
            '<strong>' + esc(o.label) + '</strong></button>';
        }).join("");
        root.innerHTML =
          '<div class="qz-prog"><i style="width:' + pct + '%"></i></div>' +
          '<div class="qz-step-meta">Step ' + history.length + '</div>' +
          '<h3 class="qz-q">' + esc(step.title) + '</h3>' +
          (step.subtitle ? '<p class="qz-sub">' + esc(step.subtitle) + '</p>' : '') +
          '<div class="qz-opts">' + optsHtml + '</div>' +
          '<div class="qz-nav">' +
            (history.length > 1 ? '<button type="button" id="quiz-back" class="qz-btn-sec">Back</button>' : '<span></span>') +
            '<button type="button" id="quiz-restart" class="qz-btn-sec">Restart</button>' +
          '</div>';

        var btns = root.querySelectorAll(".qz-opt");
        for (var b = 0; b < btns.length; b++) {
          btns[b].addEventListener("click", function() {
            var oid = this.getAttribute("data-opt");
            answers[step.id] = oid;
            var picked = null;
            for (var j = 0; j < step.options.length; j++) {
              if (step.options[j].id === oid) { picked = step.options[j]; break; }
            }
            if (picked && picked.next_step && stepsById[picked.next_step]) {
              history.push(picked.next_step);
            } else {
              done = true;
            }
            draw();
          });
        }
      } else {
        var res = evaluateQuiz(answers, QUIZ_DATA);
        var cardHtml = "";
        if (res.matched && res.winner) {
          cardHtml =
            '<div class="qz-res-badge">Recommended Match (Score: ' + res.winnerScore + ')</div>' +
            '<h3>' + esc(res.winner.name) + '</h3>' +
            '<p class="qz-sub">' + esc(res.winner.benefit) + '</p>' +
            (res.winner.features ? '<p class="qz-feats">' + esc(res.winner.features) + '</p>' : '') +
            '<div class="qz-price">' + esc(res.winner.price) + '</div>' +
            '<a class="lp-btn" href="' + esc(res.winner.url) + '" target="_blank" rel="noopener">View ' + esc(res.winner.name) + '</a>';
        } else {
          var fb = res.fallbackBestSeller;
          cardHtml =
            '<div class="qz-res-badge is-nomatch">No Exact Match Found</div>' +
            '<h3>No single item matched every selected filter</h3>' +
            '<p class="qz-sub">' + esc(res.reason) + ' You can look at our main product below or change an answer.</p>' +
            (fb ? '<div class="qz-fb"><strong>Main product: ' + esc(fb.name) + ' (' + esc(fb.price) + ')</strong>' +
              '<p>' + esc(fb.benefit) + '</p>' +
              '<a class="lp-btn" href="' + esc(fb.url) + '" target="_blank" rel="noopener">Explore ' + esc(fb.name) + '</a></div>' : '');
        }
        root.innerHTML =
          '<div class="qz-result">' + cardHtml + '</div>' +
          '<div class="qz-nav">' +
            '<button type="button" id="quiz-back" class="qz-btn-sec">Back</button>' +
            '<button type="button" id="quiz-restart" class="qz-btn-sec">Restart Quiz</button>' +
          '</div>';
      }

      var backEl = document.getElementById("quiz-back");
      if (backEl) backEl.addEventListener("click", function() {
        if (done) {
          done = false;
        } else if (history.length > 1) {
          var popped = history.pop();
          delete answers[popped];
        }
        draw();
      });
      var rstEl = document.getElementById("quiz-restart");
      if (rstEl) rstEl.addEventListener("click", function() {
        history = [QUIZ_DATA.steps[0].id];
        answers = {};
        done = false;
        draw();
      });
    }

    draw();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountQuiz);
  } else {
    mountQuiz();
  }
})();
