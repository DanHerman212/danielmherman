/* content/static/js/architecture_hub.js — Interactive 12-Layer Control-Flow Controller */
(function () {
    "use strict";

    var dataEl = document.getElementById("arch-hub-data");
    if (!dataEl) return;

    var payload;
    try {
        payload = JSON.parse(dataEl.textContent || "{}");
    } catch (err) {
        return;
    }

    var layersById = payload.layers || {};
    var traceSteps = payload.traceSteps || [];

    var mapNodes = document.querySelectorAll(".cf-node");
    var mapEdges = document.querySelectorAll(".cf-edge-group");
    var tethers = {
        "09": document.getElementById("tether-09"),
        "10": document.getElementById("tether-10"),
        "11": document.getElementById("tether-11"),
        "12": document.getElementById("tether-12")
    };

    var beatTitle = document.getElementById("arch-beat-title");
    var beatBadge = document.getElementById("arch-beat-badge");
    var beatSummary = document.getElementById("arch-beat-summary");
    var beatPurpose = document.getElementById("arch-beat-purpose");
    var beatBoundary = document.getElementById("arch-beat-boundary");
    var beatStack = document.getElementById("arch-beat-stack");

    var traceBtn = document.getElementById("arch-trace-btn");
    var tracePrevBtn = document.getElementById("arch-trace-prev-btn");
    var traceResetBtn = document.getElementById("arch-trace-reset-btn");
    var traceCounter = document.getElementById("arch-trace-counter");

    if (!mapNodes.length || !beatTitle) return;

    var traceStepIdx = -1;

    function resetMapClasses() {
        mapNodes.forEach(function (el) {
            el.classList.remove("is-active", "is-dimmed", "is-gov-active");
        });
        mapEdges.forEach(function (el) {
            el.classList.remove("is-active", "is-dimmed");
        });
        Object.keys(tethers).forEach(function (k) {
            if (tethers[k]) tethers[k].classList.remove("is-active");
        });
    }

    function renderLayerBeat(id, traceStory, stepLabel) {
        var layer = layersById[id];
        if (!layer) return;

        beatTitle.textContent = layer.id + " " + layer.name;
        if (beatBadge) {
            beatBadge.textContent = stepLabel || "Selected Layer";
        }
        beatSummary.textContent = traceStory || layer.beatSummary;
        beatPurpose.textContent = layer.purpose;
        beatBoundary.textContent = layer.boundary;
        beatStack.textContent = layer.stack;
    }

    function selectLayerManually(id) {
        traceStepIdx = -1;
        if (traceCounter) traceCounter.classList.add("is-hidden");
        if (tracePrevBtn) tracePrevBtn.classList.add("is-hidden");
        if (traceResetBtn) traceResetBtn.classList.add("is-hidden");
        if (traceBtn) traceBtn.textContent = "Trace a Request";

        resetMapClasses();
        mapNodes.forEach(function (el) {
            if (el.dataset.layer === id) {
                el.classList.add("is-active");
            }
        });
        renderLayerBeat(id, null, "Selected Layer");
    }

    function applyTraceStep(idx) {
        if (!traceSteps.length) return;
        traceStepIdx = idx;
        var step = traceSteps[idx];
        var govSet = step.gov || [];
        var edgeSet = step.edges || [];

        resetMapClasses();
        mapNodes.forEach(function (el) {
            var lid = el.dataset.layer;
            if (lid === step.layer) {
                el.classList.add("is-active");
            } else if (govSet.indexOf(lid) !== -1) {
                el.classList.add("is-gov-active");
                if (tethers[lid]) tethers[lid].classList.add("is-active");
            } else {
                el.classList.add("is-dimmed");
            }
        });

        mapEdges.forEach(function (el) {
            if (edgeSet.indexOf(el.id) !== -1) {
                el.classList.add("is-active");
            } else {
                el.classList.add("is-dimmed");
            }
        });

        var counterLabel = "Step " + (idx + 1) + " / " + traceSteps.length;
        if (traceCounter) {
            traceCounter.textContent = counterLabel;
            traceCounter.classList.remove("is-hidden");
        }
        if (tracePrevBtn) tracePrevBtn.classList.remove("is-hidden");
        if (traceResetBtn) traceResetBtn.classList.remove("is-hidden");
        if (traceBtn) {
            traceBtn.textContent = idx === traceSteps.length - 1 ? "Restart Trace" : "Next Step \u2192";
        }

        renderLayerBeat(step.layer, step.story, counterLabel);
    }

    mapNodes.forEach(function (el) {
        el.addEventListener("click", function () {
            selectLayerManually(el.dataset.layer);
        });
        el.addEventListener("keydown", function (e) {
            if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                selectLayerManually(el.dataset.layer);
            }
        });
    });

    if (traceBtn) {
        traceBtn.addEventListener("click", function () {
            var nextIdx = (traceStepIdx + 1) % traceSteps.length;
            applyTraceStep(nextIdx);
        });
    }

    if (tracePrevBtn) {
        tracePrevBtn.addEventListener("click", function () {
            var prevIdx = traceStepIdx <= 0 ? traceSteps.length - 1 : traceStepIdx - 1;
            applyTraceStep(prevIdx);
        });
    }

    if (traceResetBtn) {
        traceResetBtn.addEventListener("click", function () {
            selectLayerManually("01");
        });
    }

    selectLayerManually("01");
})();
