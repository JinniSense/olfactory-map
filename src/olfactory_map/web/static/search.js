// Filtering for the static build: the server that used to run these queries is not
// there any more, so the cards ship with the page and this hides the ones that do
// not match. The URL is the state -- every control is a plain GET, and a reload with
// ?q=...&concept=... lands here again, so links can be shared.
(function () {
  var PAGE_SIZE = 20;
  var form = document.querySelector("form.search");
  var list = document.querySelector("[data-cards]");
  if (!form || !list) return;

  var cards = Array.prototype.slice.call(list.querySelectorAll("li.card"));
  var count = document.getElementById("hit-count");
  var scope = document.getElementById("hit-scope");
  var pager = document.querySelector("[data-pager]");
  var empty = document.querySelector("[data-empty]");
  var conceptMap = readConceptMap();
  var termMap = readTermMap();

  function readConceptMap() {
    var node = document.getElementById("concept-map");
    if (!node) return {};
    try {
      return JSON.parse(node.textContent);
    } catch (error) {
      return {};
    }
  }

  // The vocabulary, as the browser sees it: 果香 -> fruity. Without this the search
  // box would look for the characters 果香 in English descriptor rows and find nothing.
  function readTermMap() {
    var node = document.getElementById("term-map");
    if (!node) return {};
    try {
      return JSON.parse(node.textContent);
    } catch (error) {
      return {};
    }
  }

  function state() {
    var params = new URLSearchParams(window.location.search);
    var query = (params.get("q") || "").trim().toLowerCase();
    return {
      q: query,
      qConcept: termMap[query] || "",
      concept: params.get("concept") || "",
      wholeFamily: !!params.get("whole_family"),
      descriptor: (params.get("descriptor") || "").trim().toLowerCase(),
      lang: params.get("lang") || "",
      source: params.get("source") || "",
      offset: Math.max(parseInt(params.get("offset") || "0", 10) || 0, 0)
    };
  }

  function matches(card, s) {
    if (s.q && card.dataset.keys.indexOf(s.q) === -1) {
      // The word may still name a concept: 果香 is not on the card, fruity is.
      if (!s.qConcept || card.dataset.concepts.split(" ").indexOf(s.qConcept) === -1) {
        return false;
      }
    }
    if (s.descriptor && card.dataset.keys.indexOf(s.descriptor) === -1) return false;
    if (s.lang && (" " + card.dataset.langs + " ").indexOf(" " + s.lang + " ") === -1) return false;
    if (s.source && (" " + card.dataset.sources + " ").indexOf(" " + s.source + " ") === -1) {
      return false;
    }
    if (s.concept) {
      if (s.wholeFamily) {
        var category = conceptMap[s.concept];
        if (!category) return card.dataset.concepts.split(" ").indexOf(s.concept) !== -1;
        return card.dataset.categories.split(" ").indexOf(category) !== -1;
      }
      return card.dataset.concepts.split(" ").indexOf(s.concept) !== -1;
    }
    return true;
  }

  function link(offset, s) {
    var params = new URLSearchParams();
    if (s.q) params.set("q", s.q);
    if (s.concept) params.set("concept", s.concept);
    if (s.wholeFamily) params.set("whole_family", "1");
    if (s.descriptor) params.set("descriptor", s.descriptor);
    if (s.lang) params.set("lang", s.lang);
    if (s.source) params.set("source", s.source);
    if (offset) params.set("offset", String(offset));
    var query = params.toString();
    return window.location.pathname + (query ? "?" + query : "");
  }

  function syncForm(s) {
    form.q.value = s.q;
    form.concept.value = s.concept;
    form.lang.value = s.lang;
    form.source.value = s.source;
    if (form.whole_family) form.whole_family.checked = s.wholeFamily;
  }

  function describe(s) {
    if (!s.concept) {
      // The query itself may have been read as a concept; say so, or 62 hits for a
      // word that appears on no card looks like a bug.
      if (s.qConcept) return "· 关键词按概念 " + (conceptMap[s.qConcept] || s.qConcept) + " 匹配";
      return "";
    }
    if (s.wholeFamily) {
      var category = conceptMap[s.concept] || s.concept;
      return "· 分类 " + category + "（含同类）";
    }
    return "· 概念 " + s.concept;
  }

  function render() {
    var s = state();
    syncForm(s);
    var hits = cards.filter(function (card) {
      return matches(card, s);
    });

    var offset = Math.min(s.offset, Math.max(0, (Math.ceil(hits.length / PAGE_SIZE) - 1) * PAGE_SIZE));
    var visible = hits.slice(offset, offset + PAGE_SIZE);
    cards.forEach(function (card) {
      card.hidden = visible.indexOf(card) === -1;
    });

    if (count) count.textContent = String(hits.length);
    if (scope) scope.textContent = describe(s);
    if (empty) empty.hidden = hits.length !== 0;

    if (!pager) return;
    pager.hidden = hits.length <= PAGE_SIZE;
    if (pager.hidden) return;

    var prev = pager.querySelector("[data-prev]");
    var next = pager.querySelector("[data-next]");
    var range = pager.querySelector("[data-range]");
    prev.innerHTML = "";
    next.innerHTML = "";
    if (offset > 0) {
      prev.innerHTML = '<a href="' + link(Math.max(offset - PAGE_SIZE, 0), s) + '">← 上一页</a>';
    }
    if (offset + PAGE_SIZE < hits.length) {
      next.innerHTML = '<a href="' + link(offset + PAGE_SIZE, s) + '">下一页 →</a>';
    }
    range.textContent =
      "第 " + (offset + 1) + "–" + (offset + visible.length) + " 条，共 " + hits.length + " 条";
  }

  render();
})();
