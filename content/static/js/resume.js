// content/static/js/resume.js
(function () {
    const dataEl = document.getElementById("resume-domain-data");
    if (!dataEl) return;

    const DOMAIN_DATA = JSON.parse(dataEl.textContent);

    const summaryLead = document.getElementById("res-summary-lead");
    const summarySupport = document.getElementById("res-summary-support");
    const proofHeading = document.getElementById("res-proof-heading");
    const proofList = document.getElementById("res-proof-list");
    const snapshotTitle = document.getElementById("res-snapshot-title");
    const snapshotList = document.getElementById("res-snapshot-list");
    const capabilitiesList = document.getElementById("res-capabilities-list");
    const domainTabs = Array.from(document.querySelectorAll(".res-domain-tab"));
    const roleCards = Array.from(document.querySelectorAll(".res-role-card"));
    const fadePanels = Array.from(document.querySelectorAll(".res-fade-panel"));

    function createEl(tag, className, textContent) {
        const el = document.createElement(tag);
        if (className) el.className = className;
        if (textContent !== undefined) el.textContent = textContent;
        return el;
    }

    function bindProofCard(item) {
        const btn = item.querySelector(".res-proof-btn");
        const body = item.querySelector(".res-proof-body");
        if (!btn || !body) return;
        btn.addEventListener("click", () => {
            const currentlyOpen = btn.getAttribute("aria-expanded") === "true";
            btn.setAttribute("aria-expanded", currentlyOpen ? "false" : "true");
            body.classList.toggle("is-hidden", currentlyOpen);
        });
    }

    function renderProofCards(cards, autoExpandFirst) {
        proofList.innerHTML = "";
        cards.forEach((card, idx) => {
            const wrapper = createEl("div", "res-proof-item");
            const isOpen = autoExpandFirst && idx === 0;

            const btn = createEl("button", "res-proof-btn");
            btn.type = "button";
            btn.setAttribute("aria-expanded", isOpen ? "true" : "false");

            const left = createEl("div", "res-proof-head");
            const titleRow = createEl("div", "res-proof-title-row");
            titleRow.appendChild(createEl("span", "res-proof-title", card.title));
            titleRow.appendChild(createEl("span", "res-proof-badge", card.metric_badge));
            left.appendChild(titleRow);
            left.appendChild(createEl("div", "res-proof-subtitle", card.subtitle));

            const chevron = createEl("span", "res-proof-chevron no-print", "\u25B6");
            btn.appendChild(left);
            btn.appendChild(chevron);

            const body = createEl(
                "div",
                `res-proof-body print-expand${isOpen ? "" : " is-hidden"}`
            );
            card.details_paragraphs.forEach(pText => {
                body.appendChild(createEl("p", "", pText));
            });

            wrapper.appendChild(btn);
            wrapper.appendChild(body);
            bindProofCard(wrapper);
            proofList.appendChild(wrapper);
        });
    }

    function renderSnapshot(items) {
        snapshotList.innerHTML = "";
        items.forEach((item, idx) => {
            const row = createEl(
                "div",
                idx > 0 ? "res-snapshot-row res-snapshot-row-divided" : "res-snapshot-row"
            );
            row.appendChild(createEl("div", "res-snapshot-label", item.label));
            row.appendChild(createEl("div", "res-snapshot-val", item.value));
            snapshotList.appendChild(row);
        });
    }

    function renderCapabilities(capabilities) {
        capabilitiesList.innerHTML = "";
        capabilities.forEach((cap, idx) => {
            const block = createEl(
                "div",
                idx > 0 ? "res-cap-item res-cap-item-divided" : "res-cap-item"
            );
            block.appendChild(createEl("div", "res-cap-title", cap.title));
            block.appendChild(createEl("p", "res-cap-principle", cap.principle));
            block.appendChild(createEl("div", "res-cap-applied", cap.applied_in));
            capabilitiesList.appendChild(block);
        });
    }

    function highlightRoles(domainKey) {
        roleCards.forEach(card => {
            const track = card.dataset.track;
            const isSpecialized = domainKey !== "complete";
            const isMatch = !isSpecialized || track === domainKey;
            card.classList.toggle("is-highlighted", isSpecialized && isMatch);
            card.classList.toggle("is-dimmed", isSpecialized && !isMatch);
        });
    }

    let activeDomain = "complete";

    function applyDomain(domainKey) {
        const cfg = DOMAIN_DATA[domainKey] || DOMAIN_DATA.complete;
        if (!cfg) return;
        activeDomain = domainKey;

        fadePanels.forEach(el => el.classList.add("is-swapping"));

        summaryLead.textContent = cfg.summary_lead;
        summarySupport.textContent = cfg.summary_support;
        proofHeading.textContent = cfg.proof_heading;
        snapshotTitle.textContent = cfg.snapshot_title;

        renderProofCards(cfg.proof_cards, domainKey !== "complete");
        renderSnapshot(cfg.snapshot_items);
        renderCapabilities(cfg.capabilities);
        highlightRoles(domainKey);

        domainTabs.forEach(tab => {
            tab.setAttribute("aria-selected", tab.dataset.domain === domainKey ? "true" : "false");
        });

        requestAnimationFrame(() => {
            fadePanels.forEach(el => el.classList.remove("is-swapping"));
        });
    }

    // Bind initial SSR proof cards cleanly
    Array.from(proofList.querySelectorAll(".res-proof-item")).forEach(bindProofCard);

    domainTabs.forEach(tab => {
        tab.addEventListener("click", () => {
            applyDomain(tab.dataset.domain);
            if (window.dmhTrack) {
                window.dmhTrack("resume_lens_toggle", { domain: tab.dataset.domain });
            }
        });
    });

    const printBtn = document.getElementById("res-print-btn");
    if (printBtn) {
        printBtn.addEventListener("click", () => {
            if (window.dmhTrack) {
                window.dmhTrack("resume_print", { domain: activeDomain });
            }
            window.print();
        });
    }
})();
