"""
Coordinator's dashboard — the interface used live on placement day.

Design target: a stressed coordinator making decisions fast. Prioritize:
  - current state at a glance (schedule health, unscheduled count)
  - upcoming conflicts flagged before they happen
  - one-click replan buttons with a change summary before/after applying

Run: streamlit run app.py
"""
from __future__ import annotations

import copy
import json
import random

import altair as alt
import pandas as pd
import streamlit as st

from src.generator import generate
from src.metrics import schedule_summary
from src.models import InterviewStatus, ReplanEvent, SchedulingContext
from src.notifications import draft_notifications
from src.replanner import ReplanBudgetExceeded, apply_disruption
from src.scheduler import DATASET_PATH, build_schedule, load_dataset

st.set_page_config(page_title="Placement Week Scheduler", layout="wide", page_icon="📋")

# ------------------------------------------------------------------------ #
# Presentation layer only — a dark theme with restrained motion (CSS       #
# transitions/keyframes; there's no React runtime here for Framer Motion   #
# itself, this is the closest native equivalent). Deliberately avoids      #
# position:fixed + filter:blur layers and backdrop-filter — that           #
# combination is a known trigger for a blank-page compositor bug on some   #
# GPU/driver combinations, which is not a tradeoff worth making for a      #
# decorative background. Every selector targets Streamlit's stable         #
# data-testid attributes. No app logic lives in this block.                #
# ------------------------------------------------------------------------ #
_PREMIUM_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Sora:wght@400;600;700;800&family=Inter:wght@400;500;600;700&display=swap');

:root {
  --bg-1: #0A0E1A;
  --surface: rgba(255,255,255,0.06);
  --surface-hover: rgba(255,255,255,0.10);
  --border: rgba(255,255,255,0.10);
  --border-strong: rgba(255,255,255,0.22);
  --text-0: #F7F8FC;
  --text-1: #AAB2CC;
  --accent-1: #6366F1;
  --accent-2: #22D3EE;
  --accent-3: #A855F7;
  --success: #10B981;
  --warning: #F59E0B;
  --danger: #F43F5E;
  --radius-lg: 18px;
  --radius-md: 12px;
  --ease-spring: cubic-bezier(0.34, 1.56, 0.64, 1);
  --ease-smooth: cubic-bezier(0.16, 1, 0.3, 1);
}

html, body { font-family: 'Inter', -apple-system, sans-serif; }

/* The Sora/Inter webfonts load asynchronously and swap in after first
   paint, reflowing text (new line-heights/widths). Chromium's scroll
   anchoring then "compensates" by silently scrolling the page to offset
   that shift — which can land stMain scrolled past all the content on
   load. Disable it everywhere scrolling happens; nothing here depends on
   scroll-anchoring's read-preservation behavior. */
html, body, [data-testid="stMain"], [data-testid="stAppViewContainer"] { overflow-anchor: none; }
[data-testid="stHeading"] h1, [data-testid="stHeading"] h2, [data-testid="stHeading"] h3,
.hero-title, .hero-kicker { font-family: 'Sora', sans-serif; }

/* ---- static gradient background + SVG dot-grid texture (no fixed layer, no blur filter) ---- */
[data-testid="stApp"] {
  background:
    radial-gradient(1200px 700px at 12% -10%, rgba(99,102,241,0.16), transparent 60%),
    radial-gradient(1000px 600px at 100% 0%, rgba(34,211,238,0.10), transparent 55%),
    radial-gradient(900px 700px at 85% 100%, rgba(168,85,247,0.12), transparent 55%),
    url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='28' height='28'%3E%3Ccircle cx='2' cy='2' r='1.1' fill='rgba(255,255,255,0.05)'/%3E%3C/svg%3E") repeat,
    var(--bg-1) !important;
  background-attachment: fixed;
}
[data-testid="stHeader"], [data-testid="stAppViewContainer"], [data-testid="stMain"] { background: transparent !important; }
[data-testid="stMainBlockContainer"] { padding-top: 2.2rem; max-width: 1300px; }

/* ---- sidebar ---- */
[data-testid="stSidebar"] {
  background: rgba(10,14,26,0.55) !important;
  border-right: 1px solid var(--border);
}
[data-testid="stSidebar"] [data-testid="stMainBlockContainer"] { max-width: none; padding-top: 1.4rem; }
.sidebar-heading {
  font-family: 'Sora', sans-serif; font-size: 0.82rem; font-weight: 700; text-transform: uppercase;
  letter-spacing: 0.08em; color: var(--text-1); margin: 0.2rem 0 0.7rem;
}

/* ---- empty-state landing ---- */
.landing-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 16px; margin: 1.2rem 0 1.4rem;
}
.landing-card {
  background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-lg);
  padding: 1.4rem 1.3rem; transition: transform 0.35s var(--ease-spring), border-color 0.3s;
}
.landing-card:hover { transform: translateY(-4px); border-color: var(--border-strong); }
.landing-icon { font-size: 1.8rem; margin-bottom: 0.6rem; }
.landing-title { font-family: 'Sora', sans-serif; font-weight: 700; font-size: 1.05rem; color: var(--text-0); margin-bottom: 0.4rem; }
.landing-text { font-size: 0.88rem; color: var(--text-1); line-height: 1.5; }
@media (prefers-reduced-motion: no-preference) {
  .landing-card { animation: fade-up 0.5s var(--ease-smooth) both; }
  .landing-card:nth-child(1) { animation-delay: 0.05s; }
  .landing-card:nth-child(2) { animation-delay: 0.12s; }
  .landing-card:nth-child(3) { animation-delay: 0.19s; }
}

/* ---- hero ---- */
.hero-kicker {
  display: inline-flex; align-items: center; gap: 0.45rem;
  font-size: 0.72rem; font-weight: 600; letter-spacing: 0.14em; text-transform: uppercase;
  color: var(--accent-2); background: rgba(34,211,238,0.08); border: 1px solid rgba(34,211,238,0.25);
  padding: 0.32rem 0.75rem; border-radius: 999px; margin-bottom: 0.9rem;
}
.hero-kicker .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--accent-2); box-shadow: 0 0 8px var(--accent-2); }
@media (prefers-reduced-motion: no-preference) { .hero-kicker .dot { animation: pulse-dot 2s ease-in-out infinite; } }
@keyframes pulse-dot { 0%,100% { opacity:1; transform:scale(1); } 50% { opacity:0.45; transform:scale(0.7); } }

h1.hero-title, [data-testid="stMarkdownContainer"] h1.hero-title {
  font-size: 2.35rem !important; font-weight: 800 !important; line-height: 1.15 !important; margin: 0 0 0.55rem 0 !important;
  font-family: 'Sora', sans-serif !important;
  background: linear-gradient(100deg, #FFFFFF 10%, var(--accent-2) 45%, var(--accent-1) 70%, var(--accent-3) 95%) !important;
  background-size: 220% auto !important;
  -webkit-background-clip: text !important; background-clip: text !important;
  -webkit-text-fill-color: transparent !important; color: transparent !important;
}
.hero-caption, [data-testid="stMarkdownContainer"] p.hero-caption {
  font-size: 0.98rem !important; color: var(--text-1) !important; max-width: 780px; margin: 0 !important;
}
@media (prefers-reduced-motion: no-preference) {
  .hero-title { animation: gradient-flow 8s ease infinite, hero-in 0.7s var(--ease-smooth) both; }
  .hero-kicker { animation: hero-in 0.5s var(--ease-smooth) both; }
  .hero-caption { animation: hero-in 0.7s var(--ease-smooth) 0.12s both; }
}
@keyframes gradient-flow { 0% { background-position:0% 50%; } 50% { background-position:100% 50%; } 100% { background-position:0% 50%; } }
@keyframes hero-in { from { opacity:0; transform: translateY(14px); } to { opacity:1; transform:translateY(0); } }

/* ---- cascading reveal for every widget, per parent block ---- */
@media (prefers-reduced-motion: no-preference) {
  [data-testid="stElementContainer"] { animation: fade-up 0.5s var(--ease-smooth) both; }
  [data-testid="stElementContainer"]:nth-of-type(1) { animation-delay: 0.02s; }
  [data-testid="stElementContainer"]:nth-of-type(2) { animation-delay: 0.06s; }
  [data-testid="stElementContainer"]:nth-of-type(3) { animation-delay: 0.10s; }
  [data-testid="stElementContainer"]:nth-of-type(4) { animation-delay: 0.14s; }
  [data-testid="stElementContainer"]:nth-of-type(5) { animation-delay: 0.18s; }
  [data-testid="stElementContainer"]:nth-of-type(n+6) { animation-delay: 0.22s; }
}
@keyframes fade-up { from { opacity:0; transform: translateY(10px); } to { opacity:1; transform:translateY(0); } }

/* ---- buttons ---- */
button[data-testid^="stBaseButton"] {
  border-radius: 12px !important; font-weight: 600 !important; letter-spacing: 0.01em;
  position: relative; overflow: hidden;
  transition: transform 0.25s var(--ease-spring), box-shadow 0.25s var(--ease-smooth),
              border-color 0.25s var(--ease-smooth), background 0.25s var(--ease-smooth) !important;
}
button[data-testid="stBaseButton-primary"] {
  background: linear-gradient(135deg, var(--accent-1), var(--accent-3)) !important; border: none !important;
  box-shadow: 0 8px 24px -8px rgba(99,102,241,0.55);
}
button[data-testid="stBaseButton-primary"]:hover { transform: translateY(-2px) scale(1.015); box-shadow: 0 12px 32px -6px rgba(99,102,241,0.7); }
button[data-testid="stBaseButton-secondary"] { background: var(--surface) !important; border: 1px solid var(--border) !important; }
button[data-testid="stBaseButton-secondary"]:hover:not(:disabled) { background: var(--surface-hover) !important; border-color: var(--border-strong) !important; transform: translateY(-2px); }
button[data-testid^="stBaseButton"]:active:not(:disabled) { transform: translateY(0) scale(0.98) !important; }
button[data-testid^="stBaseButton"]::after {
  content: ""; position: absolute; top:0; left:-60%; width: 40%; height: 100%;
  background: linear-gradient(120deg, transparent, rgba(255,255,255,0.25), transparent);
  transform: skewX(-20deg); transition: left 0.6s var(--ease-smooth);
}
button[data-testid^="stBaseButton"]:hover::after { left: 130%; }

/* ---- metrics ---- */
[data-testid="stMetric"] {
  background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-lg);
  padding: 1.1rem 1.2rem 0.95rem; position: relative; overflow: hidden;
  transition: transform 0.35s var(--ease-spring), border-color 0.3s, box-shadow 0.3s;
}
[data-testid="stMetric"]::before {
  content:""; position:absolute; top:0; left:0; right:0; height:3px;
  background: linear-gradient(90deg, var(--accent-1), var(--accent-2), var(--accent-3)); opacity:0.85;
}
[data-testid="stMetric"]:hover { transform: translateY(-4px); border-color: var(--border-strong); box-shadow: 0 16px 40px -18px rgba(99,102,241,0.5); }
[data-testid="stMetricLabel"] p { color: var(--text-1) !important; font-size: 0.76rem !important; font-weight: 600 !important; text-transform: uppercase; letter-spacing: 0.06em; }
[data-testid="stMetricValue"] { font-family: 'Sora', sans-serif; }
[data-testid="stMetricValue"] p { font-size: 1.85rem !important; font-weight: 700 !important; color: var(--text-0) !important; font-variant-numeric: tabular-nums; }

/* ---- tabs ---- */
[data-testid="stTabs"] { margin-top: 0.4rem; }
[data-testid="stTab"] {
  border-radius: 10px 10px 0 0 !important; padding: 0.55rem 1rem !important;
  color: var(--text-1) !important; font-weight: 600 !important;
  transition: color 0.25s var(--ease-smooth), background 0.25s var(--ease-smooth) !important;
}
[data-testid="stTab"]:hover { color: var(--text-0) !important; background: var(--surface); }
[data-testid="stTab"][aria-selected="true"] { color: var(--text-0) !important; }
[data-testid="stTab"] .react-aria-SelectionIndicator {
  background: linear-gradient(90deg, var(--accent-1), var(--accent-2)) !important;
  height: 2.5px !important; border-radius: 2px; transition: all 0.35s var(--ease-spring) !important;
}

/* ---- expanders, dataframes, alerts ---- */
[data-testid="stExpander"] {
  background: var(--surface); border: 1px solid var(--border) !important; border-radius: var(--radius-md) !important;
  overflow: hidden; transition: border-color 0.3s, box-shadow 0.3s;
}
[data-testid="stExpander"]:hover { border-color: var(--border-strong) !important; }
[data-testid="stExpander"] summary { padding: 0.7rem 1rem !important; font-weight: 600; }

[data-testid="stDataFrame"] { border-radius: var(--radius-md); overflow: hidden; border: 1px solid var(--border); }

[data-testid="stAlertContainer"] {
  border-radius: var(--radius-md) !important; border: 1px solid var(--border) !important;
}
@media (prefers-reduced-motion: no-preference) { [data-testid="stAlertContainer"] { animation: fade-up 0.4s var(--ease-smooth) both; } }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentSuccess"]) { border-left: 3px solid var(--success) !important; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"])    { border-left: 3px solid var(--accent-2) !important; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]) { border-left: 3px solid var(--warning) !important; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"])  { border-left: 3px solid var(--danger) !important; }

[data-testid="stMarkdownContainer"] hr {
  border: none; height: 1px; margin: 1.4rem 0;
  background: linear-gradient(90deg, transparent, var(--border-strong), transparent);
}

[data-testid="stSelectbox"], [data-testid="stMultiSelect"], [data-testid="stNumberInput"], [data-testid="stTextInput"] {
  border-radius: 10px;
}

::-webkit-scrollbar { width: 10px; height: 10px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb { background: var(--border-strong); border-radius: 999px; }
::-webkit-scrollbar-thumb:hover { background: var(--accent-1); }
</style>
"""
st.markdown(_PREMIUM_CSS, unsafe_allow_html=True)

for key, default in {
    "schedule": None,
    "context": None,
    "replan_log": [],
    "pending_replan": None,
    "last_result": None,
    "last_event": None,
    "undo_stack": [],
}.items():
    if key not in st.session_state:
        st.session_state[key] = default

st.markdown(
    """
    <div class="hero">
      <div class="hero-kicker"><span class="dot"></span>Live Coordinator Dashboard</div>
      <h1 class="hero-title">Placement Week — Coordinator Dashboard</h1>
      <p class="hero-caption">35 companies · 800 students · 4 days · 20 rooms —
      greedy-construction schedule with budgeted replanning.</p>
    </div>
    """,
    unsafe_allow_html=True,
)

with st.sidebar:
    st.markdown('<div class="sidebar-heading">⚙️ Actions</div>', unsafe_allow_html=True)
    if st.button("🎲 Generate new dataset", width="stretch"):
        seed = random.randint(1, 1_000_000)
        dataset = generate(seed=seed)
        DATASET_PATH.parent.mkdir(parents=True, exist_ok=True)
        DATASET_PATH.write_text(json.dumps(dataset, indent=2, default=str))
        st.session_state.schedule = None
        st.session_state.context = None
        st.session_state.replan_log = []
        st.session_state.pending_replan = None
        st.session_state.undo_stack = []
        st.success(f"Wrote a new dataset (seed {seed}). Build the schedule to use it.")

    if st.button("🛠️ Build schedule", type="primary", width="stretch", disabled=not DATASET_PATH.exists()):
        with st.spinner("Building schedule — greedy construction over companies/students/rooms…"):
            companies, students, rooms, num_days = load_dataset()
            st.session_state.schedule = build_schedule(companies, students, rooms)
            st.session_state.context = SchedulingContext(
                companies=companies, students=students, rooms=rooms, num_days=num_days
            )
        st.session_state.replan_log = []
        st.session_state.pending_replan = None
        st.session_state.undo_stack = []
        st.success("Schedule built.")

    if not DATASET_PATH.exists():
        st.info("No dataset found — click **Generate new dataset** first.")

schedule = st.session_state.schedule
context: SchedulingContext | None = st.session_state.context

if schedule is None or context is None:
    st.markdown(
        """
        <div class="landing-grid">
          <div class="landing-card">
            <div class="landing-icon">🎲</div>
            <div class="landing-title">Realistic dataset</div>
            <div class="landing-text">Skewed shortlists, tiered companies, CGPA cutoffs —
            generated so top students genuinely clash across mass recruiters, not a
            uniform-random toy case.</div>
          </div>
          <div class="landing-card">
            <div class="landing-icon">🧩</div>
            <div class="landing-title">Feasible scheduling</div>
            <div class="landing-text">Greedy construction ordered by scarcity: no student,
            panel, or room is ever double-booked, and every gap is reported with a reason —
            never a silent failure.</div>
          </div>
          <div class="landing-card">
            <div class="landing-icon">🔀</div>
            <div class="landing-title">Live replanning</div>
            <div class="landing-text">Company late, panel dropped, student withdrew, room
            unavailable — each replans with a disturbance budget and a full diff of who's
            affected.</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.info("👈 Use **Generate new dataset** and **Build schedule** in the sidebar to get started.")
    st.stop()

with st.sidebar:
    st.divider()
    st.markdown('<div class="sidebar-heading">🔍 Timetable filters</div>', unsafe_allow_html=True)
    view_mode = st.radio("View", ["Grid", "Table"], horizontal=True)
    day_options = ["All"] + list(range(1, context.num_days + 1))
    day_filter = st.selectbox("Day", day_options)
    company_filter = st.multiselect(
        "Company",
        options=[c.id for c in context.companies],
        format_func=lambda cid: f"{cid} — {context.company_by_id[cid].name}",
    )
    student_search = st.text_input("Search student (id or name)", "", key="timetable_student_search")
    show_cancelled = st.checkbox("Include cancelled", value=False)


def _student_name(sid: str) -> str:
    student = context.student_by_id.get(sid)
    return student.name if student else sid


def _company_name(cid: str) -> str:
    company = context.company_by_id.get(cid)
    return company.name if company else cid


def _render_stat_cards(stats: list[dict]) -> None:
    """
    Self-contained stat-card row with a count-up animation, rendered via
    st.iframe — a real isolated <iframe>, so its own CSS/JS can never
    touch the main page's compositor. That isolation is deliberate: it's
    what makes JS-driven animation safe to use at all here, after the
    position:fixed + filter:blur combo on the *main* page caused a real
    blank-page bug earlier (see the CSS block below).
    """
    cards_html = "".join(
        f"""<div class="stat-card{' danger' if s.get('danger') else ''}" title="{s['help']}"
                 style="animation-delay:{i * 0.06}s">
              <div class="stat-label">{s['label']}</div>
              <div class="stat-value" data-target="{s['value']}" data-decimals="{s['decimals']}"
                   data-suffix="{s['suffix']}">0{s['suffix']}</div>
            </div>"""
        for i, s in enumerate(stats)
    )
    html = f"""
    <style>
      @import url('https://fonts.googleapis.com/css2?family=Sora:wght@700;800&family=Inter:wght@500;600&display=swap');
      * {{ box-sizing: border-box; }}
      body {{ margin: 0; font-family: 'Inter', -apple-system, sans-serif; background: transparent; }}
      .stat-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(148px, 1fr)); gap: 12px; }}
      .stat-card {{
        background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.10);
        border-radius: 18px; padding: 16px 18px 14px; position: relative; overflow: hidden;
        opacity: 0; animation: cardIn 0.5s cubic-bezier(0.16,1,0.3,1) forwards;
      }}
      .stat-card::before {{
        content: ""; position: absolute; top: 0; left: 0; right: 0; height: 3px;
        background: linear-gradient(90deg, #6366F1, #22D3EE, #A855F7); opacity: 0.85;
      }}
      .stat-card.danger::before {{ background: #F43F5E; }}
      .stat-card.danger {{ border-color: rgba(244,63,94,0.4); }}
      .stat-label {{
        color: #AAB2CC; font-size: 0.76rem; font-weight: 600; text-transform: uppercase;
        letter-spacing: 0.06em; margin-bottom: 6px;
      }}
      .stat-value {{
        font-family: 'Sora', sans-serif; font-size: 1.85rem; font-weight: 700; color: #F7F8FC;
        font-variant-numeric: tabular-nums;
      }}
      .stat-card.danger .stat-value {{ color: #F43F5E; }}
      @keyframes cardIn {{ from {{ opacity: 0; transform: translateY(10px); }} to {{ opacity: 1; transform: translateY(0); }} }}
    </style>
    <div class="stat-grid">{cards_html}</div>
    <script>
      document.querySelectorAll('.stat-value').forEach((el) => {{
        const target = parseFloat(el.dataset.target);
        const decimals = parseInt(el.dataset.decimals, 10);
        const suffix = el.dataset.suffix;
        const duration = 900;
        const start = performance.now();
        function tick(now) {{
          const t = Math.min(1, (now - start) / duration);
          const eased = 1 - Math.pow(1 - t, 3);
          el.textContent = (target * eased).toFixed(decimals) + suffix;
          if (t < 1) requestAnimationFrame(tick);
          else el.textContent = target.toFixed(decimals) + suffix;
        }}
        requestAnimationFrame(tick);
      }});
    </script>
    """
    st.iframe(html, height=136)


# ---------------------------------------------------------------- metrics --
summary = schedule_summary(schedule, context)

_render_stat_cards(
    [
        {"label": "Scheduled", "value": summary["scheduled"], "decimals": 0, "suffix": "",
         "help": "Active (non-cancelled) interviews currently placed on the schedule."},
        {"label": "Unscheduled", "value": summary["unscheduled"], "decimals": 0, "suffix": "",
         "help": "Shortlisted interviews that couldn't be placed — see the Unscheduled tab for reasons."},
        {"label": "% Scheduled", "value": summary["pct_scheduled"] * 100, "decimals": 1, "suffix": "%",
         "help": "Scheduled / (scheduled + unscheduled)."},
        {"label": "Room utilisation", "value": summary["overall_room_utilisation"] * 100, "decimals": 1, "suffix": "%",
         "help": "Booked room-minutes / total available room-minutes, across all rooms and days."},
        {"label": "Avg student wait", "value": summary["avg_student_wait_minutes"], "decimals": 0, "suffix": " min",
         "help": "Mean gap between a student's consecutive same-day interviews (idle time on campus)."},
        {"label": "Student clashes", "value": summary["student_clash_count"], "decimals": 0, "suffix": "",
         "help": "Students with 2+ overlapping interviews — should always be 0, a correctness alarm, not a quality metric.",
         "danger": summary["student_clash_count"] > 0},
    ]
)

if summary["student_clash_count"] > 0:
    st.error(
        f"{summary['student_clash_count']} student(s) have overlapping interviews — "
        "this should never happen; treat it as a bug, not a metric to accept."
    )

tight = summary["tight_turnarounds"]
if tight:
    with st.expander(
        f"⏰ Upcoming risk: {len(tight)} student(s) have under 15 min between back-to-back interviews",
        expanded=False,
    ):
        st.caption(
            "Not clashes (never allowed) — but one company running a few minutes over "
            "makes these students late for the next. Worth flagging before it happens."
        )
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Student": _student_name(f["student_id"]),
                        "Day": f["day"],
                        "Gap (min)": round(f["gap_minutes"], 1),
                        "After": _company_name(f["first_company_id"]),
                        "Ends": f["first_end"].strftime("%H:%M"),
                        "Before": _company_name(f["second_company_id"]),
                        "Starts": f["second_start"].strftime("%H:%M"),
                    }
                    for f in tight
                ]
            ),
            width="stretch",
            hide_index=True,
        )

tab_timetable, tab_rooms, tab_unscheduled, tab_disrupt, tab_log = st.tabs(
    ["📅 Timetable", "🏢 Room utilisation", "⚠️ Unscheduled", "🔀 Disruptions & Replan", "🧾 Replan log"]
)

# -------------------------------------------------------------- timetable --
_TIER_COLORS = {"day1_mass_recruiter": "#6366F1", "core": "#22D3EE", "niche": "#A855F7"}

with tab_timetable:
    st.caption("Filters live in the sidebar — they apply to this tab's grid/table and CSV export.")

    rows = []
    for iv in schedule.interviews:
        if not show_cancelled and iv.status == InterviewStatus.CANCELLED:
            continue
        if day_filter != "All" and iv.day != day_filter:
            continue
        if company_filter and iv.company_id not in company_filter:
            continue
        student_name = _student_name(iv.student_id)
        if student_search and (
            student_search.lower() not in iv.student_id.lower()
            and student_search.lower() not in student_name.lower()
        ):
            continue
        company = context.company_by_id.get(iv.company_id)
        rows.append(
            {
                "Day": iv.day,
                "Start": iv.start_time,
                "End": iv.end_time,
                "Company": _company_name(iv.company_id),
                "Student": student_name,
                "Room": iv.room_id,
                "Panel": iv.panel_id,
                "Status": iv.status.value,
                # Company.priority_tier is a PriorityTier enum when built fresh in
                # memory, but comes back as a plain str after the JSON round-trip
                # through load_dataset() — .value only exists on the enum form.
                "Tier": (getattr(company.priority_tier, "value", company.priority_tier) if company else "unknown"),
            }
        )

    if not rows:
        st.info("No interviews match these filters.")
    else:
        df = pd.DataFrame(rows).sort_values(["Day", "Start"])

        if view_mode == "Grid":
            if day_filter == "All":
                st.caption("Pick a specific day above to see the room x time grid — a 4-day-wide grid isn't readable.")
            else:
                chart = (
                    alt.Chart(df)
                    .mark_bar(cornerRadius=3)
                    .encode(
                        x=alt.X("Start:T", title="Time"),
                        x2="End:T",
                        y=alt.Y("Room:N", sort=sorted(df["Room"].unique()), title="Room"),
                        color=alt.Color(
                            "Tier:N",
                            scale=alt.Scale(domain=list(_TIER_COLORS), range=list(_TIER_COLORS.values())),
                            legend=alt.Legend(title="Priority tier"),
                        ),
                        tooltip=["Company", "Student", "Panel", "Room", "Start:T", "End:T", "Status"],
                    )
                    .properties(height=max(220, 24 * df["Room"].nunique()))
                )
                st.altair_chart(chart, width="stretch")
        else:
            display_df = df.drop(columns=["Tier"]).copy()
            display_df["Start"] = display_df["Start"].dt.strftime("%H:%M")
            display_df["End"] = display_df["End"].dt.strftime("%H:%M")
            st.dataframe(display_df, width="stretch", hide_index=True)

        st.caption(f"{len(rows)} interview(s) shown.")
        csv_df = df.drop(columns=["Tier"]).copy()
        csv_df["Start"] = csv_df["Start"].dt.strftime("%Y-%m-%d %H:%M")
        csv_df["End"] = csv_df["End"].dt.strftime("%Y-%m-%d %H:%M")
        st.download_button(
            "⬇️ Download filtered timetable (CSV)",
            data=csv_df.to_csv(index=False),
            file_name="schedule.csv",
            mime="text/csv",
        )

# -------------------------------------------------------- room utilisation --
with tab_rooms:
    utilisation = {k: v for k, v in summary["room_utilisation"].items() if k != "OVERALL"}
    chart_df = pd.DataFrame(
        {"Room": list(utilisation.keys()), "Utilisation %": [v * 100 for v in utilisation.values()]}
    ).sort_values("Utilisation %", ascending=False)
    room_chart = (
        alt.Chart(chart_df)
        .mark_bar(cornerRadiusTopLeft=6, cornerRadiusTopRight=6)
        .encode(
            x=alt.X("Room:N", sort="-y", title=None),
            y=alt.Y("Utilisation %:Q", title="Utilisation %"),
            color=alt.Color(
                "Utilisation %:Q",
                scale=alt.Scale(scheme="purples"),
                legend=None,
            ),
            tooltip=["Room", alt.Tooltip("Utilisation %:Q", format=".1f")],
        )
        .properties(height=320)
    )
    st.altair_chart(room_chart, width="stretch")
    st.caption(
        f"Overall: {summary['overall_room_utilisation'] * 100:.1f}% of room-minutes booked "
        f"across {len(context.rooms)} rooms x {context.num_days} day(s)."
    )

# ------------------------------------------------------------- unscheduled --
with tab_unscheduled:
    if not schedule.unscheduled:
        st.success("Nothing unscheduled.")
    else:
        rows = []
        for iv in schedule.unscheduled:
            rows.append(
                {
                    "Company": _company_name(iv.company_id),
                    "Student": _student_name(iv.student_id),
                    "Day": iv.day,
                    "Reason": iv.unschedulable_reason,
                }
            )
        udf = pd.DataFrame(rows)
        st.dataframe(udf, width="stretch", hide_index=True)
        st.download_button(
            "⬇️ Download unscheduled list (CSV)",
            data=udf.to_csv(index=False),
            file_name="unscheduled.csv",
            mime="text/csv",
        )

        by_company = (
            udf.groupby("Company").size().sort_values(ascending=False).reset_index(name="Unscheduled")
        )
        st.caption("Unscheduled count by company:")
        unscheduled_chart = (
            alt.Chart(by_company)
            .mark_bar(cornerRadiusTopLeft=6, cornerRadiusTopRight=6, color="#A855F7")
            .encode(
                x=alt.X("Company:N", sort="-y", title=None),
                y=alt.Y("Unscheduled:Q"),
                tooltip=["Company", "Unscheduled"],
            )
            .properties(height=300)
        )
        st.altair_chart(unscheduled_chart, width="stretch")

# -------------------------------------------------------- disruptions/replan
with tab_disrupt:
    st.subheader("Inject a disruption")
    disruption_kind = st.selectbox(
        "Type",
        ["company_late", "panel_dropped", "student_withdrew", "room_unavailable"],
        format_func=lambda k: {
            "company_late": "Company running late",
            "panel_dropped": "Panel dropped",
            "student_withdrew": "Student withdrew",
            "room_unavailable": "Room unavailable",
        }[k],
    )

    payload: dict = {}

    if disruption_kind == "company_late":
        company_id = st.selectbox(
            "Company",
            options=[c.id for c in context.companies],
            format_func=lambda cid: f"{cid} — {context.company_by_id[cid].name} (day {context.company_by_id[cid].preferred_day})",
        )
        delay_minutes = st.number_input("Delay (minutes)", min_value=5, max_value=240, value=30, step=5)
        payload = {"company_id": company_id, "delay_minutes": int(delay_minutes)}

    elif disruption_kind == "panel_dropped":
        company_id = st.selectbox(
            "Company",
            options=[c.id for c in context.companies],
            format_func=lambda cid: f"{cid} — {context.company_by_id[cid].name}",
            key="panel_company",
        )
        panel_id = st.selectbox("Panel", options=context.company_panels[company_id])
        payload = {"panel_id": panel_id}

    elif disruption_kind == "student_withdrew":
        st.caption("Pick one student, or several at once (e.g. \"15 students just withdrew\").")
        search = st.text_input("Search student (id or name)", "", key="withdraw_student_search")
        candidates = [
            s
            for s in context.students
            if search.lower() in s.id.lower() or search.lower() in s.name.lower()
        ] if search else context.students[:200]
        student_ids = st.multiselect(
            "Student(s)",
            options=[s.id for s in candidates],
            format_func=lambda sid: f"{sid} — {context.student_by_id[sid].name} ({context.student_by_id[sid].branch})",
        )
        payload = {"student_ids": student_ids}

    elif disruption_kind == "room_unavailable":
        room_id = st.selectbox("Room", options=[r.id for r in context.rooms])
        day = st.selectbox("Day", options=list(range(1, context.num_days + 1)))
        payload = {"room_id": room_id, "day": int(day)}

    def _commit(event: ReplanEvent, force_apply: bool) -> None:
        # Snapshot before attempting — only kept (pushed to the undo stack)
        # if the replan actually commits; a budget-exceeded/invalid attempt
        # never mutates `schedule` in the first place, so nothing to undo.
        snapshot = copy.deepcopy(schedule)
        try:
            diff = apply_disruption(schedule, event, context, force=force_apply)
        except ReplanBudgetExceeded as exc:
            st.session_state.pending_replan = {"event": event, "diff": exc.diff, "budget": exc.budget}
            st.session_state.last_result = None
        except ValueError as exc:
            st.session_state.pending_replan = None
            st.session_state.last_result = None
            st.error(str(exc))
        else:
            st.session_state.undo_stack.append(snapshot)
            del st.session_state.undo_stack[:-10]  # cap history, oldest first
            st.session_state.pending_replan = None
            st.session_state.replan_log.append({"event": event, "diff": diff})
            st.session_state.last_result = diff
            st.session_state.last_event = event
            # apply_disruption mutates `schedule` in place, but the metrics row
            # above was already computed earlier in this same script pass —
            # rerun so it (and every tab) reflects the post-replan state.
            st.rerun()

    replan_disabled = disruption_kind == "student_withdrew" and not payload.get("student_ids")
    if st.button("Replan", type="primary", disabled=replan_disabled):
        _commit(ReplanEvent(kind=disruption_kind, payload=payload), force_apply=False)

    pending = st.session_state.pending_replan
    if pending is not None:
        st.warning(
            f"This replan would touch **{pending['diff'].churn_count}** interviews, exceeding the "
            f"disturbance budget of **{pending['budget']}**. Nothing has been applied yet."
        )
        if st.button("⚠️ Force replan anyway"):
            _commit(pending["event"], force_apply=True)

    result = st.session_state.last_result
    if result is not None:
        st.divider()
        st.subheader("Replan result")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Moved", len(result.moved), help="Kept, but time/room/panel changed.")
        c2.metric("Cancelled", len(result.cancelled), help="Explicitly removed (e.g. the student who withdrew).")
        c3.metric(
            "Newly unscheduled", len(result.newly_unscheduled),
            help="Was scheduled, no replacement slot could be found — worst-case outcome.",
        )
        c4.metric("Backfilled", len(result.backfilled), help="Promoted from the waitlist into a freed slot.")

        st.markdown("**Who needs to be informed**")
        n1, n2 = st.columns(2)
        with n1:
            st.caption(f"{len(result.affected_students)} student(s)")
            if result.affected_students:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {"Student": sid, "Name": context.student_by_id[sid].name}
                            for sid in sorted(result.affected_students)
                            if sid in context.student_by_id
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )
        with n2:
            st.caption(f"{len(result.affected_companies)} company(ies)")
            if result.affected_companies:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {"Company": cid, "Name": context.company_by_id[cid].name}
                            for cid in sorted(result.affected_companies)
                            if cid in context.company_by_id
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )

        if st.session_state.last_event is not None:
            notification_text = draft_notifications(result, context, st.session_state.last_event)
            with st.expander("📨 Draft notifications (copy-paste ready)"):
                st.caption("One message per affected student, plus a company summary. Click the copy icon top-right of the block.")
                st.code(notification_text, language=None)

        if result.moved:
            with st.expander(f"Moved ({len(result.moved)})"):
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Student": _student_name(b.student_id),
                                "Company": _company_name(b.company_id),
                                "Before": f"Day{b.day} {b.start_time:%H:%M}-{b.end_time:%H:%M} room {b.room_id} panel {b.panel_id}",
                                "After": f"Day{a.day} {a.start_time:%H:%M}-{a.end_time:%H:%M} room {a.room_id} panel {a.panel_id}",
                            }
                            for b, a in result.moved
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )
        if result.cancelled:
            with st.expander(f"Cancelled ({len(result.cancelled)})"):
                st.dataframe(
                    pd.DataFrame(
                        [{"Student": _student_name(i.student_id), "Company": _company_name(i.company_id), "Day": i.day} for i in result.cancelled]
                    ),
                    width="stretch",
                    hide_index=True,
                )
        if result.newly_unscheduled:
            with st.expander(f"Newly unscheduled ({len(result.newly_unscheduled)})"):
                st.dataframe(
                    pd.DataFrame(
                        [
                            {"Student": _student_name(i.student_id), "Company": _company_name(i.company_id), "Reason": i.unschedulable_reason}
                            for i in result.newly_unscheduled
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )
        if result.backfilled:
            with st.expander(f"Backfilled from waitlist ({len(result.backfilled)})"):
                st.dataframe(
                    pd.DataFrame(
                        [{"Student": _student_name(i.student_id), "Company": _company_name(i.company_id), "Day": i.day} for i in result.backfilled]
                    ),
                    width="stretch",
                    hide_index=True,
                )

# -------------------------------------------------------------- replan log --
with tab_log:
    if not st.session_state.replan_log:
        st.info("No disruptions applied yet this session.")
    else:
        if st.session_state.undo_stack:
            if st.button(f"↩️ Undo last replan ({len(st.session_state.undo_stack)} available)"):
                st.session_state.schedule = st.session_state.undo_stack.pop()
                if st.session_state.replan_log:
                    st.session_state.replan_log.pop()
                st.session_state.last_result = None
                st.session_state.last_event = None
                st.session_state.pending_replan = None
                st.success("Reverted the last replan.")
                st.rerun()
            st.divider()

        for entry in reversed(st.session_state.replan_log):
            event, diff = entry["event"], entry["diff"]
            st.markdown(
                f"**{event.kind}** `{event.payload}` — churn {diff.churn_count} "
                f"(moved {len(diff.moved)}, cancelled {len(diff.cancelled)}, "
                f"newly unscheduled {len(diff.newly_unscheduled)}, backfilled {len(diff.backfilled)})"
            )
