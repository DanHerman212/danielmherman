# 02 — Showcase Video Recording Script (4 Live Clips)

Once you are ready to swap the interactive previews on `/` for real screen recordings of your frozen backend (`fd6bb3b`), record these **4 muted 1080p clips** (`30–48s` each).

---

## Recording Settings (Consistent Across All 4 Clips)
- **Resolution:** `1920 × 1080` (16:9), browser zoom `100%`, clean window (bookmarks bar hidden).
- **Audio:** Muted (captions and UI chrome narrate each workflow).
- **Output Path:** Save compressed `.mp4` files into `content/static/videos/` (served directly by WhiteNoise under `'self'` CSP with zero CSP changes needed).

---

## Clip 1 (`0:45`) — `/ehr` Risk, SHAP & Literature Matrix
1. Start on `/demo/a2ui/` with **`@Bruce Hollingsworth` (`#90000023`)** selected.
2. Type `/ehr` and press Enter.
3. Let SSE progress stages and grounded clinical synthesis stream in.
4. Scroll smoothly to the **Readmission Risk card (`31.7%` Above Threshold)**, **TreeSHAP attribution bars**, and **PubMed Comparative Risk Matrix**.
5. Click 1 inline citation pill (showing the source popover), then click a **context-aware follow-up chip** and let the follow-up answer begin rendering.

## Clip 2 (`0:40`) — Agent-Composed UI (`/meds` & `/labs`)
1. Stay on **`@Bruce Hollingsworth`** (or `@Cynthia Petrov`).
2. Run `/meds` → pause 3s on the structured polypharmacy grid.
3. Run `/labs` → pause 3s on the longitudinal sparklines table.
4. Submit a natural-language analyte follow-up (e.g., *"Plot the RDW and hemoglobin trends separately"*) to show the agent dynamically composing single-analyte A2UI components.

## Clip 3 (`0:48`) — Multi-Turn Reasoning & `/pubmed`
1. Open a conversation with **`@Gregory Delgado` (`#90000090`)**.
2. Ask: *"How does the unplanned readmission risk trajectory compare to peer-reviewed medical literature?"*
3. Click 1 EHR citation pill and 1 PMID citation pill to verify source grounding.
4. Submit `/pubmed elderly hip fracture hemiarthroplasty readmission` (or click a follow-up chip) showing the **Evidence Ledger** reusing prior context with zero redundant EHR calls.

## Clip 4 (`0:42`) — Live Telemetry & Feedback Loop (Langfuse)
1. Start on the ECC response from Clip 1 and click the **thumbs-up (`helpful`)** feedback button.
2. Switch to your self-hosted **Langfuse v4** trace view for that exact request.
3. Hover/highlight the top telemetry pills (**Latency, TTFT, Token Budget, Cost, `rev:fd6bb3b`, `hadm`**).
4. Toggle to the **LangGraph Execution DAG** view, then open **Scores (`user-feedback: 1.00`)** showing the front-end thumbs-up recorded on the trace.

---

## Fast Web Compression (`ffmpeg`)
```bash
ffmpeg -i raw_clip1.mov -vcodec libx264 -crf 24 -preset slow -pix_fmt yuv420p -an -movflags +faststart content/static/videos/clip1_ehr.mp4
```

## Wiring Into `command_center.js`
In `content/static/js/command_center.js`, update `SHOWCASE_TABS[1..4].videoSrc` from `null` to your static paths:
```javascript
1: { durationSec: 45, videoSrc: '/static/videos/clip1_ehr.mp4', ... }
2: { durationSec: 40, videoSrc: '/static/videos/clip2_meds_labs.mp4', ... }
3: { durationSec: 48, videoSrc: '/static/videos/clip3_pubmed.mp4', ... }
4: { durationSec: 42, videoSrc: '/static/videos/clip4_telemetry.mp4', ... }
```
Then run `collectstatic` and bump `?v=2` on `command_center.js` in `base.html`.
