/* content/static/js/architecture_layer.js — Zero-cutoff all-LR ELK Mermaid renderer */
(function () {
    "use strict";

    document.addEventListener("DOMContentLoaded", async function () {
        var stage = document.getElementById("arch-layer-mermaid");
        var dataEl = document.getElementById("arch-layer-mermaid-data");
        if (!stage || !dataEl || typeof window.mermaid === "undefined") return;

        var source;
        try {
            source = JSON.parse(dataEl.textContent || '""');
        } catch (err) {
            return;
        }
        if (!source || typeof source !== "string") return;

        window.mermaid.initialize({
            startOnLoad: false,
            theme: "base",
            look: "classic",
            layout: "elk",
            securityLevel: "strict",
            flowchart: {
                htmlLabels: true,
                wrappingWidth: 160,
                nodeSpacing: 24,
                rankSpacing: 34,
                padding: 12,
                useMaxWidth: false
            },
            elk: {
                mergeEdges: false,
                nodePlacementStrategy: "BRANDES_KOEPF"
            },
            themeVariables: {
                fontFamily: "'Inter', -apple-system, BlinkMacSystemFont, sans-serif",
                fontSize: "14px",
                background: "#ffffff",
                mainBkg: "#eff6ff",
                primaryColor: "#eff6ff",
                primaryTextColor: "#0f172a",
                primaryBorderColor: "#93c5fd",
                lineColor: "#475569",
                secondaryColor: "#f8fafc",
                secondaryBorderColor: "#cbd5e1",
                secondaryTextColor: "#0f172a",
                tertiaryColor: "#f8fafc",
                tertiaryBorderColor: "#cbd5e1",
                tertiaryTextColor: "#0f172a",
                clusterBkg: "#f8fafc",
                clusterBorder: "#cbd5e1",
                edgeLabelBackground: "#ffffff",
                nodeTextColor: "#0f172a"
            }
        });

        function fitDiagram() {
            var svg = stage.querySelector("svg");
            if (!svg) return;
            var card = stage.closest(".arch-mermaid-card");
            var vb = svg.viewBox && svg.viewBox.baseVal;
            var natW = (vb && vb.width) || parseFloat(svg.getAttribute("width")) || 0;
            if (!natW) return;

            var availW = Math.max(280, (card ? card.clientWidth : stage.clientWidth) - 40);
            var targetW = Math.min(natW, availW);

            svg.removeAttribute("height");
            svg.style.width = Math.round(targetW) + "px";
            svg.style.height = "auto";
            svg.style.maxWidth = "100%";
        }

        try {
            var rendered = await window.mermaid.render("arch-layer-diagram", source);
            stage.innerHTML = rendered.svg;
            fitDiagram();
            window.addEventListener("resize", fitDiagram);
        } catch (err) {
            var fallback = document.createElement("pre");
            fallback.className = "arch-mermaid-fallback";
            fallback.textContent = source;
            stage.replaceChildren(fallback);
        }
    });
})();
