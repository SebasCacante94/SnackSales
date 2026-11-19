/*!
 * SnacksalesCharts - the Application Shell's chart helper.
 *
 * Chart-agnostic on purpose: it knows how to fetch a chart runtime once, for
 * every chart on the page, and how to release a chart when HTMX removes its
 * canvas. It knows nothing about a chart's data, options or markup, so a
 * second visualization can use it without touching this file.
 *
 * Loaded synchronously from the shell's <head> (ADR 0020), before any inline
 * content script runs: a deferred helper would execute after the trend's
 * bootstrap and the bootstrap would not find it defined. The shell document
 * persists across boosted navigation, so this file and its single cleanup
 * listener are installed once per document.
 *
 * Chart.js itself is never loaded here. load() is the only door, and only a
 * screen with a chart calls it.
 */
(function (global) {
  'use strict';

  var document = global.document;

  // The in-flight or resolved runtime load. Chart.js persists on `window`
  // after it executes, so a repeat visit resolves immediately instead of
  // injecting a second script.
  var pending = null;

  // A stalled request must not leave the page waiting forever: the trend
  // reveals its chart only after this promise settles, so the timeout is what
  // turns a hung request into the visible fallback instead of a blank page.
  var LOAD_TIMEOUT_MS = 10000;

  function forget() {
    pending = null;
  }

  /**
   * Fetch the chart runtime once and resolve with its global.
   *
   * Two charts asking at the same time share one injection; a visit after
   * the runtime already loaded resolves immediately. A failed load forgets
   * the promise so the next navigation can retry instead of reusing a
   * rejected one.
   *
   * @param {string} src The runtime's URL, supplied by the server so the
   *   hashed static manifest stays authoritative.
   * @returns {Promise<object>} The runtime's global (`window.Chart`).
   */
  function load(src) {
    if (global.Chart) {
      return Promise.resolve(global.Chart);
    }
    if (pending) {
      return pending;
    }
    if (!src) {
      return Promise.reject(new Error('SnacksalesCharts.load: missing source'));
    }
    pending = new Promise(function (resolve, reject) {
      var script = document.createElement('script');
      var settled = false;
      var timer = null;

      function fail(message) {
        if (settled) return;
        settled = true;
        if (timer) global.clearTimeout(timer);
        forget();
        if (script.parentNode) script.parentNode.removeChild(script);
        reject(new Error(message));
      }

      // Without this timer a request that never settles would keep the chart
      // surfaces hidden and no fallback would ever replace them.
      timer = global.setTimeout(function () {
        fail('SnacksalesCharts.load: the runtime timed out');
      }, LOAD_TIMEOUT_MS);
      script.src = src;
      script.async = true;
      script.onload = function () {
        if (settled) return;
        if (global.Chart) {
          settled = true;
          global.clearTimeout(timer);
          resolve(global.Chart);
          return;
        }
        fail('SnacksalesCharts.load: the runtime did not load');
      };
      script.onerror = function () {
        fail('SnacksalesCharts.load: the runtime failed');
      };
      document.head.appendChild(script);
    });
    return pending;
  }

  /**
   * Destroy every chart instance bound to a canvas inside `root`.
   *
   * htmx fires `htmx:beforeCleanupElement` recursively on the element being
   * removed and on each child before removal, so the swapped target and the
   * canvases it contains are all visited. Destroying through
   * `Chart.getChart(canvas)` needs no registry of our own and removes
   * Chart.js's own canvas listeners with the instance.
   *
   * @param {Element} root The element htmx is about to remove.
   */
  function destroyWithin(root) {
    if (!root || !global.Chart || typeof global.Chart.getChart !== 'function') {
      return;
    }
    var canvases = [];
    if (root.tagName === 'CANVAS') {
      canvases.push(root);
    } else if (root.querySelectorAll) {
      canvases = root.querySelectorAll('canvas');
    }
    for (var index = 0; index < canvases.length; index += 1) {
      var chart = global.Chart.getChart(canvases[index]);
      if (chart) {
        chart.destroy();
      }
    }
  }

  // One listener per document: the shell survives boosted navigation, so a
  // second registration would accumulate handlers, not cover more swaps.
  document.addEventListener('htmx:beforeCleanupElement', function (event) {
    destroyWithin(event.target);
  });

  global.SnacksalesCharts = { load: load };
})(window);
