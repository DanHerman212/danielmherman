"""Demo User Guide and Synthetic Patient Directory views."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.views.decorators.http import require_GET

from .models import DemoConfig, DemoPatient, Profile

STARTER_PATIENT_GUIDANCE = (
    (90000005, 'Try /ehr for readmission risk, TreeSHAP drivers, and PubMed benchmark'),
    (90000015, 'Try /meds and /labs for polypharmacy table and inpatient sparklines'),
    (90000090, 'Try /pubmed + topic to compare geriatric hip fracture cohorts'),
    (90000023, 'Complex oncology history with multiple prior admissions'),
)


def _guide_interactive_data():
    """Structured interactive data for the User Guide's canvas spotlight and carousel."""
    return {
        'zones': {
            'drawer': {
                'badge': 'Zone 1',
                'title': 'Patients Drawer',
                'summary': (
                    'Keeps one dedicated conversation thread per patient so chart '
                    'records stay cleanly isolated across encounters.'
                ),
                'box': {
                    'left': '0%',
                    'top': '0%',
                    'width': '17.19%',
                    'height': '100%',
                    'radius': '0px',
                },
                'points': [
                    'Re-selecting a patient resumes their existing live thread seamlessly instead of scattering notes across duplicate chats.',
                    'Click the magnifying glass icon to filter threads by patient name, or pin and delete threads from each row menu.',
                    'Each thread stores up to 20 turns and remains saved for 7 days before automatic cleanup.',
                ],
            },
            'feed': {
                'badge': 'Zone 2',
                'title': 'Clinical Canvas',
                'summary': (
                    'Agent composed UI components and text, streams in real time, '
                    'as agents respond to clinician questions, using appropriate tools.'
                ),
                'box': {
                    'left': '17.19%',
                    'top': '12.2%',
                    'width': '82.81%',
                    'height': '76.8%',
                    'radius': '6px',
                },
                'points': [
                    'Structured UI widgets (risk cards, TreeSHAP charts, medication grids, lab sparklines, literature tables) render right inside the response.',
                    "Hover over any numbered citation pill to inspect the exact source passage from the patient's chart or open the cited PubMed article.",
                    'Use the thumbs-up and thumbs-down buttons below any turn to record quality feedback directly on the trace.',
                ],
            },
            'composer': {
                'badge': 'Zone 3',
                'title': 'Unified Composer (@ and /)',
                'summary': (
                    'Everything starts in the bottom composer. Lock a patient with '
                    '@ first, then type /slash command or question.'
                ),
                'box': {
                    'left': '34.38%',
                    'top': '89.5%',
                    'width': '48.49%',
                    'height': '9.9%',
                    'radius': '9999px',
                },
                'points': [
                    'Typing @ opens live autocomplete across synthetic patients and pins a removable patient pill on the left of the input box.',
                    'Typing / opens the four /slash commands (/ehr, /meds, /labs, /pubmed + research topic) as structured tasks can be executed quickly without typing out questions.',
                ],
            },
        },
        'slideOrder': ['risk', 'dual_rag', 'labs'],
        'slides': {
            'risk': {
                'badge': 'Slide 1 of 3',
                'title': 'Risk Model, Explanations & PubMed Literature',
                'summary': (
                    'Running /ehr scores 30-day readmission probability, explains every '
                    "driver with TreeSHAP, and surfaces peer-reviewed PubMed research matched to the patient's phenotype directly underneath."
                ),
                'imageSrc': f"{static('images/guide/carousel_slide1_risk.jpg')}?v=2",
                'imageAlt': (
                    'Readmission risk matrix showing 23.0 percent risk above 11.0 percent '
                    'threshold, TreeSHAP feature drivers, and peer-reviewed PubMed phenotype comparison table underneath'
                ),
                'points': [
                    "Calibrated probability and threshold: Places the patient's 30-day risk estimate alongside the 11.0% decision threshold so clinical urgency stands out immediately.",
                    'Patient-specific TreeSHAP drivers: Ranks the exact increasing and decreasing factors from this admission rather than returning an opaque score.',
                    "Peer-reviewed phenotype match: Directly under the risk matrix, PubMed cohort research matched to the patient's specific condition benchmarks the predicted risk against published readmission rates.",
                ],
            },
            'dual_rag': {
                'badge': 'Slide 2 of 3',
                'title': 'Dual RAG: Patient Chart & PubMed Literature',
                'summary': (
                    "Combines targeted retrieval from the locked patient's chart and "
                    'peer-reviewed PubMed literature, reasoning across both to deliver one grounded comparative summary.'
                ),
                'imageSrc': f"{static('images/guide/carousel_slide2_dual_rag.jpg')}?v=2",
                'imageAlt': (
                    "Dual RAG clinical synthesis reconciling the patient's 9.5 percent "
                    'readmission trajectory against peer-reviewed geriatric hip fracture cohorts with inline numbered citations'
                ),
                'points': [
                    "Joint chart and literature retrieval: Grounds clinical answers in both the patient's hospital records and external PubMed cohort outcomes for that exact phenotype.",
                    'Deep multi-turn reasoning: Ask follow-ups in natural language or run /pubmed + research topic to weigh published evidence against the active admission without leaving the thread.',
                    'Hover-to-verify grounding: Hover over inline citation pills to inspect the supporting discharge note excerpt or PubMed abstract right inside the canvas.',
                ],
            },
            'labs': {
                'badge': 'Slide 3 of 3',
                'title': 'Agent-Composed UI: /labs Sparklines',
                'summary': (
                    'The agent dynamically composes structured clinical UI components onto '
                    'the canvas, turning dense inpatient lab timestamps into visual sparkline trends.'
                ),
                'imageSrc': f"{static('images/guide/carousel_slide3_labs.jpg')}?v=2",
                'imageAlt': (
                    'Agent-composed /labs UI table displaying longitudinal sparkline '
                    'trajectories, reference ranges, and abnormal flags across RDW, RBC, Hemoglobin, Sodium, and renal markers'
                ),
                'points': [
                    'Visual trajectories over prose: Running /labs renders multi-day sparklines beside exact reference intervals so upward or downward shifts stand out at a glance.',
                    'Automated abnormal flags: Highlights high and repeated low excursions (such as RDW rising to 15.6% or hemoglobin nadirs) without manual chart scrolling.',
                    'Built-in follow-up continuity: Continue in natural language to isolate specific analytes or check how those lab trends tie back to readmission risk.',
                ],
            },
        },
    }


@login_required
@require_GET
def guide(request):
    """The Demo User Guide built from the verified interactive prototype."""
    if not DemoConfig.is_demo_enabled():
        return redirect('login')
    profile = Profile.for_user(request.user)
    if not profile.guide_onboarding_dismissed:
        profile.guide_onboarding_dismissed = True
        profile.save(update_fields=['guide_onboarding_dismissed'])
    return render(request, 'demo/guide.html', {
        'patient_count': DemoPatient.objects.count(),
        'credit_limit': settings.DEMO_CREDIT_LIMIT,
        'turn_ceiling': settings.DEMO_CONVERSATION_TURN_CEILING,
        'retention_days': settings.DEMO_CONVERSATION_TTL_HOURS // 24,
        'guide_data': _guide_interactive_data(),
    })


@login_required
@require_GET
def patient_directory(request):
    """Searchable directory of all synthetic cohort patients with 1-click launch."""
    if not DemoConfig.is_demo_enabled():
        return redirect('login')
    patients = list(DemoPatient.objects.all().order_by('display_name'))
    by_id = {p.hadm_id: p for p in patients}

    featured = []
    for hadm_id, hint in STARTER_PATIENT_GUIDANCE:
        patient = by_id.get(hadm_id)
        if patient is not None:
            featured.append({'patient': patient, 'hint': hint})

    if not featured and patients:
        for patient in patients[:4]:
            featured.append({
                'patient': patient,
                'hint': 'Start with /ehr to inspect readmission risk and chart evidence',
            })

    return render(request, 'demo/patients.html', {
        'featured_patients': featured,
        'patients': patients,
        'patient_count': len(patients),
    })
