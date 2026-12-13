/**
 * Command Center Homepage & Navigation Controller
 * Faithful CSP-compliant port of docs/site_redesign/command_center_homepage_prototype.html
 */
(function () {
    'use strict';

    var currentWorkflow = 1;
    var isPlayerPlaying = false;
    var isScrubbing = false;
    var playerProgress = 0;
    var playerTimer = null;
    var trackedVideos = {};

    var WORKFLOW_DURATIONS = { 1: 37, 2: 49, 3: 60, 4: 63 };

    var WORKFLOW_CAPTIONS = {
        1: '<strong class="cc-cap-strong">Real-Time Risk, SHAP &amp; Literature Orchestration:</strong> Execute <code class="cc-inline-code">/ehr</code> to run live readmission inference with Shapley explanations and rank peer reviewed PubMed studies into a comparative risk matrix in ~10s. Other commands include <code class="cc-inline-code">/meds</code> and <code class="cc-inline-code">/labs</code> tables followed by context aware follow up questions.',
        2: '<strong class="cc-cap-strong">Multi-Turn Clinical Reasoning via an Evidence Ledger:</strong> Drill into complex patient histories and targeted <code class="cc-inline-code">/pubmed</code> literature using natural language. Every claim carries inline EHR and PMID citations backed by a stateful Evidence Ledger that eliminates redundant tool calls.',
        3: '<strong class="cc-cap-strong">Targeted PubMed Search &amp; Cross-Turn Evidence Ledger:</strong> Switch to Gregory Delgado and run <code class="cc-inline-code">/pubmed</code> to synthesize peer-reviewed orthopaedic cohorts with clickable PMID abstract drawers. Follow up in natural language to reconcile the patient\'s 9.5% readmission estimate against all four session studies while flagging non-30-day cohorts.',
        4: '<strong class="cc-cap-strong">Immutable Traceability &amp; Clinician Feedback:</strong> Follow a clinician\'s thumbs-up/down evaluation directly from the chat UI into version-controlled Langfuse execution traces, capturing step-by-step tool latencies, prompt versions, and audit-ready telemetry.'
    };

    var WORKFLOW_CAPTION_BEATS = {
        1: [
            {
                start: 0,
                accent: 'blue',
                title: 'Patient Scoping & /ehr',
                html: 'Scope <code class="cc-inline-code">@Alan Marchetti</code> and run <code class="cc-inline-code">/ehr</code> to orchestrate notes, risk inference, and PubMed benchmarks in parallel.'
            },
            {
                start: 11,
                accent: 'emerald',
                title: 'Grounded Chart Synthesis',
                html: 'Stream a structured clinical summary with inline EHR citations and automated verification against the patient chart.'
            },
            {
                start: 19,
                accent: 'violet',
                title: 'Risk, SHAP & PubMed Matrix',
                html: 'Inspect the 23.0% readmission score, Shapley feature drivers, peer-reviewed cohort matrix (PMID 39596716), and source drawer.'
            },
            {
                start: 28,
                accent: 'amber',
                title: 'Risk-Driver Drill-Down',
                html: 'Click any SHAP driver to pull verified lab trajectories (RDW 11.5 &rarr; 17.6%), sparkline flags, and contextual follow-ups.'
            }
        ],
        2: [
            {
                start: 0,
                accent: 'blue',
                title: 'Patient Switch & /meds',
                html: 'Switch isolated chart context to <code class="cc-inline-code">Cynthia Petrov</code> and run <code class="cc-inline-code">/meds</code> to extract 11 verified discharge medications.'
            },
            {
                start: 20,
                accent: 'emerald',
                title: 'Dosing & Taper Follow-Up',
                html: 'Click the suggested <code class="cc-inline-code">oxycodone SR</code> follow-up to confirm the 10-day taper schedule cited to Discharge Instructions.'
            },
            {
                start: 28,
                accent: 'violet',
                title: 'Inpatient /labs Sparklines',
                html: 'Run <code class="cc-inline-code">/labs</code> to surface abnormal trends (RDW, RBC, Hgb, Na) with multi-day sparklines and reference flags.'
            },
            {
                start: 39,
                accent: 'amber',
                title: 'Abnormal Trend Verification',
                html: 'Drill into flagged discharge RBC (3.47) to trace the admission trajectory (4.13 &rarr; 2.71 nadir &rarr; 3.47) with source proof.'
            }
        ],
        3: [
            {
                start: 0,
                accent: 'blue',
                title: 'Patient Switch & /pubmed',
                html: 'Switch chart to <code class="cc-inline-code">Gregory Delgado</code> (90yo hip fracture) and launch a targeted <code class="cc-inline-code">/pubmed</code> search with live reasoning steps.'
            },
            {
                start: 23,
                accent: 'emerald',
                title: 'Evidence Synthesis & PMIDs',
                html: 'Synthesize peer-reviewed orthopaedic cohorts (<code class="cc-inline-code">PMID 37271234</code>, <code class="cc-inline-code">36764408</code>) into grounded prose with abstract drawers.'
            },
            {
                start: 35,
                accent: 'violet',
                title: 'Free-Text Comparative Query',
                html: 'Ask in natural language how the patient\'s unplanned risk compares to published literature while streaming live thought stages.'
            },
            {
                start: 51,
                accent: 'amber',
                title: 'Cross-Turn Evidence Ledger',
                html: 'Reconcile the 9.5% estimate against all 4 session studies (9.35% trauma, 9.4%/7.7% NSQIP) while flagging non-30-day studies.'
            }
        ],
        4: [
            {
                start: 0,
                accent: 'blue',
                title: 'Inline Clinician Feedback',
                html: 'Submit thumbs-up and thumbs-down ratings directly in the chat UI and pivot to the live Langfuse observability console.'
            },
            {
                start: 20,
                accent: 'emerald',
                title: 'Telemetry & Score Ledger',
                html: 'Review live trace volume, multi-model cost splits, and the Scores table tagged by patient and commit (<code class="cc-inline-code">rev:31182c7</code>).'
            },
            {
                start: 29,
                accent: 'violet',
                title: 'Trace Tree & Execution DAG',
                html: 'Open the flagged turn (<code class="cc-inline-code">ttft_s: 2.93</code>, <code class="cc-inline-code">-1.00</code>) to inspect the LangGraph execution DAG, output, and routing metadata.'
            },
            {
                start: 44,
                accent: 'amber',
                title: 'Span Prompt & TTFT Audit',
                html: 'Inspect the helpful trace\'s <code class="cc-inline-code">ChatGoogleGenerativeAI</code> node to audit exact system prompts, token counts, cost, and TTFT.'
            }
        ]
    };

    var CITATION_DB = {
        '1-1-1': {
            title: '1. History of present illness',
            type: 'Clinical Note',
            body: 'Mr. ABC is a 60-year-old white male veteran with multiple comorbidities, who has a history of bladder cancer diagnosed approximately two years ago by the VA Hospital. He underwent a resection there and was admitted for planned cystectomy evaluation.'
        },
        '1-1-2': {
            title: '2. Brief hospital course',
            type: 'Clinical Note',
            body: 'Mr. ABC presented to the Day Hospital in anticipation for Urology surgery. On evaluation, EKG and echocardiogram were abnormal; cardiology consult obtained. Cardiac adenosine stress MRI was positive for inducible ischemia; LHC revealed two-vessel CAD treated with four bare metal stents.'
        },
        '1-1-3': {
            title: '3. Discharge diagnosis',
            type: 'Clinical Note',
            body: '1. Coronary artery disease status post percutaneous coronary artery intervention to the right coronary artery and LAD. 2. Bladder cancer. 3. Diabetes. 4. Dyslipidemia. 5. Hypertension. 6. Carotid artery stenosis s/p right CEA.'
        },
        '1-1-4': {
            title: '4. Discharge instructions',
            type: 'Clinical Note',
            body: 'Follow a low-fat, low-salt, low-cholesterol heart-healthy diabetic diet. Adhere to post-coronary intervention lifting and driving restrictions; monitor groin site and follow up with PCP Dr. XYZ and Urology clinic.'
        },
        '1-1-5': {
            title: '5. Global Comparison of Readmission Rates for Patients With Heart Failure',
            type: 'PubMed · JACC 2023 · PMID 37495280',
            body: 'Hospitalised heart failure, pooled across 24 observational reports and ~1.5 million patients: 13.2% (95% CI: 10.5%–16.1%) were readmitted within 30 days.'
        },
        '2-1-1': {
            title: '1. Brief hospital course',
            type: 'Clinical Note',
            body: '90-year-old male admitted following a fall resulting in a right femoral neck fracture. Orthopedics and Medicine co-managed right hip hemiarthroplasty; baseline confusion and dementia secondary to Alzheimer\'s persisted at baseline.'
        },
        '2-2-4': {
            title: '4. Predicting Instability Risk Following Hemiarthroplasty for Femoral Neck Hip Fractures in Geriatric Patients',
            type: 'PubMed · The Journal of Arthroplasty · 2024 · PMID 37778983',
            body: 'Dementia and higher ASA comorbidity class were identified as primary discriminative risk factors for postoperative complications and 30-day readmission following geriatric hip hemiarthroplasty.'
        },
        '2-2-6': {
            title: '6. Can We Predict 30-Day Readmission After Hip Fracture?',
            type: 'PubMed · Journal of Orthopaedic Trauma · 2025 · PMID 39655937',
            body: 'Retrospective cohort study at a Level 1 trauma center evaluating perioperative length of stay, ASA score, pulmonary complications, and discharge disposition as 30-day readmission drivers.'
        }
    };

    function renderTurnBadges(labels) {
        return '<div class="cc-badge-row">' + labels.map(function (lbl) {
            if (lbl === 'Verified against the chart') {
                return '<span class="cc-badge-verified"><i class="fas fa-check" aria-hidden="true"></i> ' + lbl + '</span>';
            }
            return '<span class="cc-badge-intent">' + lbl + '</span>';
        }).join('') + '</div>';
    }

    function renderWorkflowStepsDrawer(id, stepCountLabel, steps) {
        var listHtml = steps.map(function (s) {
            return '<li><span class="cc-step-dot"></span><span>' + s + '</span></li>';
        }).join('');
        return (
            '<div class="cc-steps-wrap">' +
            '<button type="button" class="cc-steps-btn" data-drawer-id="' + id + '">' +
            '<i id="drawer-icon-' + id + '" class="fas fa-chevron-right cc-steps-chev" aria-hidden="true"></i>' +
            '<span>Agent workflow &middot; ' + stepCountLabel + '</span>' +
            '</button>' +
            '<ul id="drawer-body-' + id + '" class="cc-steps-body is-hidden">' + listHtml + '</ul>' +
            '</div>'
        );
    }

    var WORKFLOWS = {
        1: {
            sidebarActive: 'bruce',
            patientName: 'Bruce Hollingsworth',
            patientMrn: '#90000023',
            renderThread: function () {
                return (
                    '<div class="cc-turn-block">' +
                    '<div class="cc-turn-head">' +
                    '<div class="cc-turn-title">/ehr</div>' +
                    renderTurnBadges(['Patient Chart Synthesis', 'Verified against the chart']) +
                    '</div>' +
                    renderWorkflowStepsDrawer('1-1', '8 steps', [
                        'Sending the question',
                        'Reading the Summary Request',
                        'Reading the Note Sections',
                        'Found 4 Note Sections',
                        'Reading the Risk Model',
                        'Searching the Literature',
                        'Reviewing the Evidence',
                        'Checking the Answer Against the Evidence'
                    ]) +
                    '<div class="cc-turn-prose">' +
                    '<p><strong>Hospital course.</strong> Mr. ABC, a veteran with a history of bladder cancer, was admitted for a planned cystectomy but was found to have abnormal cardiac testing, including a positive stress MRI for inducible ischemia, leading to a left heart catheterization that revealed two-vessel coronary artery disease treated with four bare metal stents, after which he had a stable post-procedural course and was stable for discharge ' +
                    '<button type="button" data-cite-turn="1-1" data-cite-num="1" class="ecc-cite-pill">1 History of present illness</button>' +
                    '<button type="button" data-cite-turn="1-1" data-cite-num="2" class="ecc-cite-pill">2 Brief hospital course</button>.</p>' +
                    '<p><strong>Discharge diagnosis.</strong> The diagnoses include coronary artery disease status post percutaneous coronary artery intervention, bladder cancer, diabetes, dyslipidemia, hypertension, carotid artery stenosis status post right carotid endarterectomy, multiple resections of the bladder tumor, and a distant history of appendectomy and ankle surgery ' +
                    '<button type="button" data-cite-turn="1-1" data-cite-num="3" class="ecc-cite-pill">3 Discharge diagnosis</button>.</p>' +
                    '<p><strong>Discharge instructions.</strong> The patient was discharged home with instructions to follow a heart-healthy diabetic diet, adhere to post-intervention restrictions regarding lifting, driving, and water immersion, monitor his groin site for complications, and attend follow-up appointments with his primary care physician, Dr. XYZ, and the Urology clinic ' +
                    '<button type="button" data-cite-turn="1-1" data-cite-num="4" class="ecc-cite-pill">4 Discharge instructions</button>.</p>' +
                    '<p><strong>Readmission risk &amp; trajectory.</strong> The patient\'s readmission risk is 31.7%, which is above the 11.0% threshold. The primary drivers increasing this risk include his oncology history, prior inpatient days, red cell distribution width, and lowest monocyte count, while the medication order count acts as a factor that decreases the risk.</p>' +
                    '</div>' +
                    '<div id="ecc-shap-poster-anchor" class="cc-shap-card">' +
                    '<div class="cc-shap-head">' +
                    '<div class="cc-shap-score-wrap"><span class="cc-shap-score">31.7%</span><span class="cc-shap-band">ABOVE THRESHOLD</span></div>' +
                    '<span class="cc-shap-thresh">Threshold 11.0%</span>' +
                    '</div>' +
                    '<div class="cc-shap-label">INCREASING RISK</div>' +
                    '<div class="cc-shap-list">' +
                    '<div><div>oncology history</div><div class="ecc-risk-bar-track"><div class="ecc-risk-bar-fill cc-w-100"></div></div></div>' +
                    '<div><div>prior inpatient days</div><div class="ecc-risk-bar-track"><div class="ecc-risk-bar-fill cc-w-28"></div></div></div>' +
                    '<div><div>red cell distribution width (RDW)</div><div class="ecc-risk-bar-track"><div class="ecc-risk-bar-fill cc-w-24"></div></div></div>' +
                    '<div><div>lowest monocyte count</div><div class="ecc-risk-bar-track"><div class="ecc-risk-bar-fill cc-w-18"></div></div></div>' +
                    '</div>' +
                    '<div class="cc-shap-label">DECREASING RISK</div>' +
                    '<div class="cc-shap-dec">' +
                    '<div><div>medication order count</div><div class="ecc-risk-bar-track"><div class="ecc-risk-bar-fill cc-w-26"></div></div></div>' +
                    '</div>' +
                    '<table class="cc-comp-table">' +
                    '<thead><tr><th class="cc-col-pop">POPULATION / TREATMENT</th><th class="cc-col-rate">30-DAY READMISSION</th><th class="cc-col-src">SOURCE</th></tr></thead>' +
                    '<tbody>' +
                    '<tr><td class="cc-cell-accent"><div class="cc-cell-strong">Index admission, this patient</div><div class="cc-cell-sub">Discharge readmission evaluation</div></td><td><div class="cc-cell-strong">31.7%</div><div class="cc-cell-sub">Above threshold, threshold 11.0%</div></td><td><div class="cc-cell-strong">Enterprise Clinical Copilot</div><div class="cc-cell-sub-muted">Model readmission-final-20260917T173217</div></td></tr>' +
                    '<tr><td class="cc-cell-indent"><div class="cc-cell-strong">Hospitalised heart failure, pooled across 24 observational reports and ~1.5 million patients</div><div class="cc-cell-sub-muted">Meta-Analysis &middot; 13.2% (95% CI: 10.5%–16.1%)</div></td><td><div class="cc-cell-strong">13.2%</div><div class="cc-cell-sub">30-day</div></td><td><button type="button" data-cite-turn="1-1" data-cite-num="5" class="ecc-cite-pill">5 J. Am. Coll. Cardiol. &middot; 2023</button></td></tr>' +
                    '</tbody>' +
                    '</table>' +
                    '</div>' +
                    '</div>' +
                    '<div class="cc-turn-block cc-turn-divider">' +
                    '<div class="cc-turn-head">' +
                    '<div class="cc-turn-title">/labs</div>' +
                    renderTurnBadges(['Patient Chart Synthesis', 'Verified against the chart']) +
                    '</div>' +
                    renderWorkflowStepsDrawer('1-2', '6 steps', [
                        'Sending the question',
                        'Reading the Lab Trajectories',
                        'Reviewing the Evidence',
                        'Checking Answer Against Laboratory Ranges'
                    ]) +
                    '<p class="cc-labs-summary">Inpatient trajectories across 9.9 hospital days show elevated RDW peaking at 15.7% on day 9.9, persistent anemia with RBC nadir 3.33 &times;10&#8310;/uL and hemoglobin discharge 11.5 g/dL, while renal and electrolyte panels remained within reference intervals.</p>' +
                    '<table class="cc-comp-table">' +
                    '<thead><tr><th class="cc-col-meas">MEASUREMENT</th><th class="cc-col-ref">REFERENCE</th><th class="cc-col-course">COURSE</th><th class="cc-col-flag">FLAGS</th></tr></thead>' +
                    '<tbody>' +
                    '<tr><td><div class="cc-cell-strong">RDW</div><div class="cc-cell-sub-muted">%</div></td><td class="cc-cell-muted">11.5–14.5</td><td><svg width="96" height="16" viewBox="0 0 96 16"><polyline fill="none" stroke="#2563eb" stroke-width="1.6" points="2,14 20,12 40,10 60,6 80,4 94,2"/></svg><div class="cc-cell-sub">11.6 &rarr; 15.7 (higher), 6 pts over 9.9d</div></td><td><span class="cc-flag-amber">H &times;2</span></td></tr>' +
                    '<tr><td><div class="cc-cell-strong">Red blood cells</div><div class="cc-cell-sub-muted">&times;10&#8310;/uL</div></td><td class="cc-cell-muted">4.2–5.4</td><td><svg width="96" height="16" viewBox="0 0 96 16"><polyline fill="none" stroke="#2563eb" stroke-width="1.6" points="2,3 22,13 44,10 66,9 82,8 94,13"/></svg><div class="cc-cell-sub">4.49 &rarr; 3.33 (lower), 6 pts over 9.9d</div></td><td><span class="cc-flag-rose">L &times;5</span></td></tr>' +
                    '<tr><td><div class="cc-cell-strong">Hemoglobin</div><div class="cc-cell-sub-muted">g/dL</div></td><td class="cc-cell-muted">12–15.5</td><td><svg width="96" height="16" viewBox="0 0 96 16"><polyline fill="none" stroke="#2563eb" stroke-width="1.6" points="2,4 22,14 44,12 66,10 82,11 94,9"/></svg><div class="cc-cell-sub">12.3 &rarr; 11.5 (lower), 6 pts over 9.9d</div></td><td><span class="cc-flag-rose">L &times;5</span></td></tr>' +
                    '</tbody>' +
                    '</table>' +
                    '</div>'
                );
            }
        },
        2: {
            sidebarActive: 'gregory',
            patientName: 'Gregory Delgado',
            patientMrn: '#90000090',
            renderThread: function () {
                return (
                    '<div class="cc-turn-block">' +
                    '<div class="cc-turn-head">' +
                    '<div class="cc-turn-title">what makes the readmission risk seem higher than what is reported in the medical literature?</div>' +
                    renderTurnBadges(['General Medical Evidence', 'Verified against the chart']) +
                    '</div>' +
                    renderWorkflowStepsDrawer('2-1', '6 steps', [
                        'Routing Free-Text Clinical Reasoning Inquiry',
                        'Consulting Patient Evidence Ledger (#90000090)',
                        'Searching PubMed Literature ("hip fracture hemiarthroplasty readmission")',
                        'Cross-Checking Patient Chart vs Cohort Baselines'
                    ]) +
                    '<div class="cc-turn-prose">' +
                    '<p>The readmission risk for this patient is <strong>9.5%</strong>, which is below the 11.0% threshold. Whether this risk appears higher than published benchmarks depends on the surgical cohort being compared.</p>' +
                    '<p>Published geriatric trauma literature following femoral neck hip fracture indicates markedly elevated 30-day readmission risk with advanced age, higher ASA comorbidity burden, and hemiarthroplasty rather than elective total joint arthroplasty ' +
                    '<button type="button" data-cite-turn="2-2" data-cite-num="6" class="ecc-cite-pill">6 Journal of orthopaedic trauma &middot; 2025</button>. ' +
                    'Additionally, baseline dementia has been identified as a high discriminative driver for postoperative complications and readmission ' +
                    '<button type="button" data-cite-turn="2-2" data-cite-num="4" class="ecc-cite-pill">4 The Journal of arthroplasty &middot; 2024</button>.</p>' +
                    '<p>The clinical record documents that this patient is 90 years old with baseline confusion and dementia secondary to Alzheimer\'s disease undergoing urgent right hip hemiarthroplasty after a fall ' +
                    '<button type="button" data-cite-turn="2-1" data-cite-num="1" class="ecc-cite-pill">1 Brief hospital course</button>, ' +
                    'explaining why his patient-specific estimate (9.5%) exceeds elective arthroplasty cohorts (3.4%) while remaining mitigated by zero prior inpatient or ED admissions.</p>' +
                    '</div>' +
                    '<div class="cc-ledger-note">PubMed &middot; 3 record(s) for "readmission risk factors elderly hip fracture hemiarthroplasty" &middot; Evidence Ledger active</div>' +
                    '</div>' +
                    '<div class="cc-turn-block cc-turn-divider">' +
                    '<div class="cc-turn-head">' +
                    '<div class="cc-turn-title">What else does the published literature report on readmission risk factors elderly hip fracture hemiarthroplasty?</div>' +
                    renderTurnBadges(['General Medical Evidence']) +
                    '</div>' +
                    renderWorkflowStepsDrawer('2-2', '3 steps', [
                        'Reading Active Evidence Ledger (0 Redundant EHR Calls)',
                        'Synthesizing Retrieved Orthopaedic Trauma Studies',
                        'Verifying Inline PMID Citations'
                    ]) +
                    '<ul class="cc-turn-bullets">' +
                    '<li><strong>Complications during initial stay:</strong> Major or minor perioperative complications significantly elevate 30-day readmission <button type="button" data-cite-turn="2-2" data-cite-num="6" class="ecc-cite-pill">6 J. Orthop. Trauma &middot; 2025</button>.</li>' +
                    '<li><strong>Discharge disposition:</strong> Discharge to a skilled nursing or rehabilitation facility rather than home is associated with higher 30-day readmission <button type="button" data-cite-turn="2-2" data-cite-num="6" class="ecc-cite-pill">6 J. Orthop. Trauma &middot; 2025</button>.</li>' +
                    '<li><strong>Pulmonary &amp; morphological factors:</strong> Postoperative pneumonia, COPD exacerbation, and acetabular dysplasia increase instability and readmission risk <button type="button" data-cite-turn="2-2" data-cite-num="4" class="ecc-cite-pill">4 J. Arthroplasty &middot; 2024</button>.</li>' +
                    '</ul>' +
                    '</div>'
                );
            }
        }
    };

    function formatSeconds(sec) {
        var s = Math.max(0, Math.round(sec));
        var mins = Math.floor(s / 60);
        var rem = s % 60;
        return mins + ':' + (rem < 10 ? '0' + rem : rem);
    }

    function updateScrubUI() {
        var totalSec = WORKFLOW_DURATIONS[currentWorkflow] || 48;
        var currentSec = (playerProgress / 100) * totalSec;
        var timeEl = document.getElementById('player-time-display');
        var inputEl = document.getElementById('player-scrub-input');
        var iconEl = document.getElementById('player-play-icon');

        if (timeEl) timeEl.textContent = formatSeconds(currentSec) + ' / ' + formatSeconds(totalSec);
        if (inputEl) inputEl.value = String(playerProgress);
        if (iconEl) iconEl.className = isPlayerPlaying ? 'fas fa-pause' : 'fas fa-play';
    }

    function switchLangfuseTab(tabName) {
        var prevBtn = document.getElementById('lf-subtab-preview');
        var scoreBtn = document.getElementById('lf-subtab-scores');
        var prevPane = document.getElementById('lf-pane-preview');
        var scorePane = document.getElementById('lf-pane-scores');
        if (!prevBtn || !scoreBtn || !prevPane || !scorePane) return;

        var isScores = tabName === 'scores';
        prevPane.classList.toggle('is-hidden', isScores);
        scorePane.classList.toggle('is-hidden', !isScores);
        scoreBtn.classList.toggle('is-active', isScores);
        prevBtn.classList.toggle('is-active', !isScores);
    }

    function syncViewportToProgress(pct) {
        if (currentWorkflow === 4) {
            switchLangfuseTab(pct > 68 ? 'scores' : 'preview');
            return;
        }
        var scrollEl = document.getElementById('ecc-scroll-container');
        if (!scrollEl) return;
        var maxScroll = Math.max(0, scrollEl.scrollHeight - scrollEl.clientHeight);
        scrollEl.scrollTop = (pct / 100) * maxScroll;
    }

    function getVideoEl() {
        return document.getElementById('wf-video-player');
    }

    function videoSrcForWorkflow(wfId) {
        var btn = document.getElementById('wf-tab-' + wfId);
        return btn ? (btn.getAttribute('data-video-src') || '') : '';
    }

    function ensureVideoLoaded(wfId) {
        var videoSrc = videoSrcForWorkflow(wfId);
        var videoEl = getVideoEl();
        if (!videoSrc || !videoEl) return null;
        if (videoEl.getAttribute('src') !== videoSrc) {
            videoEl.setAttribute('src', videoSrc);
            videoEl.load();
        }
        return videoEl;
    }

    function stopPlaybackLoop() {
        isPlayerPlaying = false;
        if (playerTimer) {
            window.clearInterval(playerTimer);
            playerTimer = null;
        }
        var videoEl = getVideoEl();
        if (videoEl && !videoEl.paused) {
            videoEl.pause();
        }
        updateScrubUI();
    }

    function startPlaybackLoop(resetToStart) {
        var overlay = document.getElementById('player-poster-overlay');
        if (overlay) overlay.classList.add('is-hidden');

        if (videoSrcForWorkflow(currentWorkflow)) {
            var videoEl = ensureVideoLoaded(currentWorkflow);
            if (videoEl) {
                if (resetToStart) {
                    if (videoEl.readyState >= 1) {
                        videoEl.currentTime = 0;
                    }
                    playerProgress = 0;
                }
                videoEl.play().catch(function () {});
                isPlayerPlaying = true;
                updateScrubUI();
                return;
            }
        }

        if (resetToStart) {
            playerProgress = 0;
            syncViewportToProgress(0);
        }

        isPlayerPlaying = true;
        if (playerTimer) window.clearInterval(playerTimer);

        var totalSec = WORKFLOW_DURATIONS[currentWorkflow] || 48;
        var stepPerTick = 100 / (totalSec * 5);

        playerTimer = window.setInterval(function () {
            playerProgress += stepPerTick;
            if (playerProgress >= 100) {
                playerProgress = 0;
            }
            syncViewportToProgress(playerProgress);
            updateScrubUI();
        }, 200);

        updateScrubUI();
    }

    function closeCitationPopover() {
        var pop = document.getElementById('ecc-citation-popover');
        if (pop) pop.classList.add('is-hidden');
    }

    function showCitationPopover(turnKey, num) {
        var data = CITATION_DB[turnKey + '-' + num];
        var pop = document.getElementById('ecc-citation-popover');
        if (!data || !pop) return;
        document.getElementById('ecc-citation-popover-title').textContent = data.title;
        document.getElementById('ecc-citation-popover-type').textContent = data.type;
        document.getElementById('ecc-citation-popover-body').textContent = data.body;
        pop.classList.remove('is-hidden');
    }

    function seekToBeat(beatStart) {
        var overlay = document.getElementById('player-poster-overlay');
        if (overlay) overlay.classList.add('is-hidden');

        var videoEl = getVideoEl();
        if (!videoEl || !videoSrcForWorkflow(currentWorkflow)) return;

        var targetSec = beatStart === 0 ? 0.05 : beatStart + 0.05;
        if (videoEl.readyState >= 1) {
            var maxSeek = videoEl.duration ? Math.max(0, videoEl.duration - 0.05) : targetSec;
            videoEl.currentTime = Math.min(targetSec, maxSeek);
            if (videoEl.duration) {
                playerProgress = (videoEl.currentTime / videoEl.duration) * 100;
            }
        }
        syncCaptionToTime(currentWorkflow, targetSec);
        videoEl.play().catch(function () {});
        isPlayerPlaying = true;
        updateScrubUI();
    }

    function renderBeatCards(wfId) {
        var gridEl = document.getElementById('wf-beat-grid');
        var fallbackEl = document.getElementById('wf-caption-fallback');
        var captionEl = document.getElementById('wf-dynamic-caption');
        if (!gridEl || !fallbackEl) return;

        var beats = WORKFLOW_CAPTION_BEATS[wfId];
        if (!beats || !beats.length) {
            gridEl.innerHTML = '';
            gridEl.classList.add('is-hidden');
            fallbackEl.classList.remove('is-hidden');
            if (captionEl) captionEl.innerHTML = WORKFLOW_CAPTIONS[wfId] || '';
            return;
        }

        fallbackEl.classList.add('is-hidden');
        gridEl.classList.remove('is-hidden');
        gridEl.innerHTML = beats.map(function (beat, idx) {
            var numLabel = idx + 1 < 10 ? '0' + (idx + 1) : String(idx + 1);
            return (
                '<button type="button" class="cc-beat-card" data-beat-idx="' + idx + '" data-accent="' + beat.accent + '">' +
                '<div class="cc-beat-head">' +
                '<span class="cc-beat-step">' + numLabel + ' &middot; ' + formatSeconds(beat.start) + '</span>' +
                '</div>' +
                '<div class="cc-beat-title">' + beat.title + '</div>' +
                '<p class="cc-beat-body">' + beat.html + '</p>' +
                '<div class="cc-beat-progress" aria-hidden="true"><div class="cc-beat-progress-fill"></div></div>' +
                '</button>'
            );
        }).join('');

        gridEl.querySelectorAll('.cc-beat-card').forEach(function (card) {
            card.addEventListener('click', function () {
                var idx = Number(card.getAttribute('data-beat-idx'));
                var beat = beats[idx];
                if (beat) seekToBeat(beat.start);
            });
        });
    }

    function syncCaptionToTime(wfId, sec) {
        var gridEl = document.getElementById('wf-beat-grid');
        var beats = WORKFLOW_CAPTION_BEATS[wfId];
        if (!gridEl || !beats || !beats.length) return;

        var idx = 0;
        for (var i = 0; i < beats.length; i += 1) {
            if (sec >= beats[i].start) idx = i;
        }

        var videoEl = getVideoEl();
        var totalDur = (videoEl && videoEl.duration && !isNaN(videoEl.duration))
            ? videoEl.duration
            : (WORKFLOW_DURATIONS[wfId] || 37);

        var cards = gridEl.querySelectorAll('.cc-beat-card');
        for (var j = 0; j < cards.length; j += 1) {
            var card = cards[j];
            var isCurrent = j === idx;
            card.classList.toggle('is-active', isCurrent);
            if (isCurrent) {
                card.setAttribute('aria-current', 'step');
            } else {
                card.removeAttribute('aria-current');
            }

            var fill = card.querySelector('.cc-beat-progress-fill');
            if (fill) {
                var pct = 0;
                if (j < idx) {
                    pct = 100;
                } else if (isCurrent) {
                    var start = beats[j].start;
                    var end = beats[j + 1] ? beats[j + 1].start : totalDur;
                    pct = Math.max(0, Math.min(100, ((sec - start) / Math.max(0.5, end - start)) * 100));
                }
                fill.style.width = pct.toFixed(1) + '%';
            }
        }
    }

    function selectWorkflow(wfId, isInitialCalmLoad) {
        stopPlaybackLoop();
        currentWorkflow = wfId;
        closeCitationPopover();

        [1, 2, 3, 4].forEach(function (num) {
            var btn = document.getElementById('wf-tab-' + num);
            if (!btn) return;
            var active = num === wfId;
            btn.classList.toggle('is-active', active);
            btn.setAttribute('aria-selected', active ? 'true' : 'false');
        });

        var prevBtn = document.getElementById('wf-prev-btn');
        var nextBtn = document.getElementById('wf-next-btn');
        if (prevBtn) prevBtn.disabled = wfId <= 1;
        if (nextBtn) nextBtn.disabled = wfId >= 4;

        renderBeatCards(wfId);
        syncCaptionToTime(wfId, 0);

        var videoViewport = document.getElementById('video-app-viewport');
        var eccViewport = document.getElementById('ecc-app-viewport');
        var lfViewport = document.getElementById('langfuse-app-viewport');
        if (!eccViewport || !lfViewport) return;

        var videoSrc = videoSrcForWorkflow(wfId);
        if (videoSrc && videoViewport) {
            eccViewport.classList.add('is-hidden');
            lfViewport.classList.add('is-hidden');
            videoViewport.classList.remove('is-hidden');

            if (isInitialCalmLoad) {
                playerProgress = 0;
                updateScrubUI();
            } else {
                ensureVideoLoaded(wfId);
                startPlaybackLoop(true);
            }
            return;
        }

        if (videoViewport) {
            videoViewport.classList.add('is-hidden');
        }

        if (wfId === 4) {
            eccViewport.classList.add('is-hidden');
            lfViewport.classList.remove('is-hidden');
            switchLangfuseTab('preview');
            startPlaybackLoop(true);
            return;
        }

        lfViewport.classList.add('is-hidden');
        eccViewport.classList.remove('is-hidden');

        var wf = WORKFLOWS[wfId];
        if (!wf) return;

        ['bruce', 'gregory'].forEach(function (patKey) {
            var el = document.getElementById('sidebar-pat-' + patKey);
            if (el) el.classList.toggle('is-active', patKey === wf.sidebarActive);
        });

        document.getElementById('ecc-patient-name').textContent = wf.patientName;
        document.getElementById('ecc-patient-mrn').textContent = wf.patientMrn;
        document.getElementById('input-patient-pill-text').textContent = wf.patientName;

        var container = document.getElementById('ecc-thread-content');
        if (container) container.innerHTML = wf.renderThread();

        var scrollEl = document.getElementById('ecc-scroll-container');
        if (scrollEl) scrollEl.scrollTop = 0;
        startPlaybackLoop(true);
    }

    function initHeaderMenu() {
        var container = document.getElementById('nav-menu-container');
        var btn = document.getElementById('nav-hamburger-btn');
        var icon = document.getElementById('nav-hamburger-icon');
        var menu = document.getElementById('nav-dropdown-menu');
        if (!btn || !menu) return;

        function setOpen(open) {
            menu.classList.toggle('is-hidden', !open);
            btn.setAttribute('aria-expanded', open ? 'true' : 'false');
            if (icon) icon.className = open ? 'fas fa-xmark' : 'fas fa-bars';
        }

        btn.addEventListener('click', function (e) {
            e.stopPropagation();
            setOpen(menu.classList.contains('is-hidden'));
        });

        menu.querySelectorAll('a').forEach(function (a) {
            a.addEventListener('click', function () {
                setOpen(false);
            });
        });

        document.addEventListener('click', function (e) {
            if (container && !container.contains(e.target)) {
                setOpen(false);
            }
        });

        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') setOpen(false);
        });
    }

    function initShowcase() {
        if (!document.getElementById('ecc-app-viewport')) return;

        document.querySelectorAll('[data-wf-tab]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var wfId = Number(btn.getAttribute('data-wf-tab'));
                if (wfId) selectWorkflow(wfId, false);
            });
        });

        var prevBtn = document.getElementById('wf-prev-btn');
        if (prevBtn) {
            prevBtn.addEventListener('click', function () {
                if (currentWorkflow > 1) selectWorkflow(currentWorkflow - 1, false);
            });
        }

        var nextBtn = document.getElementById('wf-next-btn');
        if (nextBtn) {
            nextBtn.addEventListener('click', function () {
                if (currentWorkflow < 4) selectWorkflow(currentWorkflow + 1, false);
            });
        }

        var overlay = document.getElementById('player-poster-overlay');
        if (overlay) {
            overlay.addEventListener('click', function () {
                startPlaybackLoop(true);
            });
            overlay.addEventListener('keydown', function (e) {
                if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    startPlaybackLoop(true);
                }
            });
        }

        var playToggle = document.getElementById('player-play-toggle');
        if (playToggle) {
            playToggle.addEventListener('click', function () {
                if (overlay && !overlay.classList.contains('is-hidden')) {
                    startPlaybackLoop(true);
                    return;
                }
                if (isPlayerPlaying) stopPlaybackLoop();
                else startPlaybackLoop(false);
            });
        }

        var scrubInput = document.getElementById('player-scrub-input');
        if (scrubInput) {
            scrubInput.addEventListener('pointerdown', function () {
                isScrubbing = true;
            });
            scrubInput.addEventListener('mousedown', function () {
                isScrubbing = true;
            });
            scrubInput.addEventListener('pointerup', function () {
                isScrubbing = false;
            });
            scrubInput.addEventListener('mouseup', function () {
                isScrubbing = false;
            });
            scrubInput.addEventListener('change', function () {
                isScrubbing = false;
            });
            scrubInput.addEventListener('input', function () {
                var targetPct = parseFloat(scrubInput.value) || 0;
                playerProgress = targetPct;
                if (overlay) overlay.classList.add('is-hidden');
                stopPlaybackLoop();
                playerProgress = targetPct;
                if (videoSrcForWorkflow(currentWorkflow)) {
                    var videoEl = ensureVideoLoaded(currentWorkflow);
                    if (videoEl && videoEl.duration) {
                        var seekSec = Math.min(
                            (targetPct / 100) * videoEl.duration,
                            Math.max(0, videoEl.duration - 0.05)
                        );
                        videoEl.currentTime = seekSec;
                        syncCaptionToTime(currentWorkflow, seekSec || 0);
                    }
                } else {
                    syncViewportToProgress(targetPct);
                }
                updateScrubUI();
            });
        }

        var videoEl = getVideoEl();
        if (videoEl) {
            videoEl.addEventListener('loadedmetadata', function () {
                if (videoEl.duration && !isNaN(videoEl.duration) && videoSrcForWorkflow(currentWorkflow)) {
                    WORKFLOW_DURATIONS[currentWorkflow] = videoEl.duration;
                    var badgeEl = document.getElementById('player-poster-badge');
                    if (badgeEl) {
                        badgeEl.textContent = 'Play workflow preview (' + formatSeconds(videoEl.duration) + ')';
                    }
                    if (!isPlayerPlaying && videoEl.currentTime < 0.05) {
                        videoEl.currentTime = 0.1;
                    }
                    syncCaptionToTime(currentWorkflow, videoEl.currentTime || 0);
                    updateScrubUI();
                }
            });
            videoEl.addEventListener('timeupdate', function () {
                if (videoSrcForWorkflow(currentWorkflow) && videoEl.duration && !isScrubbing) {
                    playerProgress = (videoEl.currentTime / videoEl.duration) * 100;
                    syncCaptionToTime(currentWorkflow, videoEl.currentTime);
                    updateScrubUI();
                }
            });
            videoEl.addEventListener('play', function () {
                if (videoSrcForWorkflow(currentWorkflow)) {
                    isPlayerPlaying = true;
                    updateScrubUI();
                    if (!trackedVideos[currentWorkflow]) {
                        trackedVideos[currentWorkflow] = true;
                        if (window.dmhTrack) {
                            window.dmhTrack('video_play', { video: 'video_' + currentWorkflow });
                        }
                    }
                }
            });
            videoEl.addEventListener('pause', function () {
                if (videoSrcForWorkflow(currentWorkflow)) {
                    isPlayerPlaying = false;
                    updateScrubUI();
                }
            });
            videoEl.addEventListener('canplay', function () {
                if (isPlayerPlaying && videoEl.paused && videoSrcForWorkflow(currentWorkflow)) {
                    videoEl.play().catch(function () {});
                }
            });
            videoEl.addEventListener('ended', function () {
                if (!videoSrcForWorkflow(currentWorkflow)) return;
                if (!isScrubbing && currentWorkflow < 4) {
                    selectWorkflow(currentWorkflow + 1, false);
                    return;
                }
                isPlayerPlaying = false;
                playerProgress = 0;
                videoEl.currentTime = 0.1;
                syncCaptionToTime(currentWorkflow, 0);
                updateScrubUI();
            });
            videoEl.addEventListener('click', function () {
                if (!videoSrcForWorkflow(currentWorkflow)) return;
                if (overlay && !overlay.classList.contains('is-hidden')) {
                    startPlaybackLoop(true);
                    return;
                }
                if (isPlayerPlaying) stopPlaybackLoop();
                else startPlaybackLoop(false);
            });
        }

        var closeCiteBtn = document.getElementById('ecc-citation-close');
        if (closeCiteBtn) {
            closeCiteBtn.addEventListener('click', closeCitationPopover);
        }

        document.querySelectorAll('[data-lf-subtab]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                switchLangfuseTab(btn.getAttribute('data-lf-subtab'));
            });
        });

        var threadEl = document.getElementById('ecc-thread-content');
        if (threadEl) {
            threadEl.addEventListener('click', function (e) {
                var citeBtn = e.target.closest('[data-cite-turn]');
                if (citeBtn) {
                    showCitationPopover(
                        citeBtn.getAttribute('data-cite-turn'),
                        citeBtn.getAttribute('data-cite-num')
                    );
                    return;
                }
                var drawerBtn = e.target.closest('[data-drawer-id]');
                if (drawerBtn) {
                    var id = drawerBtn.getAttribute('data-drawer-id');
                    var body = document.getElementById('drawer-body-' + id);
                    var icon = document.getElementById('drawer-icon-' + id);
                    if (body) body.classList.toggle('is-hidden');
                    if (icon) icon.classList.toggle('is-rotated');
                }
            });
        }

        selectWorkflow(1, true);
    }

    document.addEventListener('DOMContentLoaded', function () {
        initHeaderMenu();
        initShowcase();
    });
})();
