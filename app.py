"""NeoBreath bench simulator: manual nurse vs auto control on the same virtual baby.

Run (from this folder): streamlit run app.py
"""
import altair as alt
import numpy as np
import streamlit as st
import neobreath_sim as s

st.set_page_config(page_title="NeoBreath bench simulator", layout="wide")
FONT = "Google Sans, Segoe UI, Arial, sans-serif"
SIDES = ["Manual nurse", "NeoBreath auto"]
WINDOW_S = 30 * 60  # chart shows the last 30 simulated minutes

# Deck palette: navy text, slate labels, SpO2 blue, FiO2 amber, target band green
NAVY, SLATE, LINE, SPO2_C, FIO2_C, BAND_C, RED = "#0B1F3A", "#5B6B7F", "#C9D8E6", "#1F78C1", "#D97706", "#4ADE9C", "#C62828"

st.markdown(f"""<style>
html, body, [class*="st-"], .stMarkdown, button, input {{ font-family: "Google Sans", "Segoe UI", Arial, sans-serif; }}
.block-container {{ padding-top: 1.6rem; max-width: 1400px; }}
h1.nb {{ font-size: 1.55rem; font-weight: 600; color: {NAVY}; margin: 0; letter-spacing: -0.01em; }}
.sub {{ color: {SLATE}; font-size: .9rem; margin: .15rem 0 1rem; }}
.mon {{ border: 1px solid {LINE}; border-radius: 4px; background: #fff; }}
.mon-head {{ display: flex; justify-content: space-between; align-items: center; padding: .45rem .8rem;
             border-bottom: 1px solid {LINE}; font-size: .85rem; }}
.mon-head .who {{ font-weight: 600; color: {NAVY}; text-transform: uppercase; letter-spacing: .06em; }}
.alarm {{ font-weight: 600; font-size: .8rem; padding: .1rem .45rem; border-radius: 2px; }}
.alarm.ok {{ color: {SLATE}; }}
.alarm.hi {{ color: #fff; background: {RED}; }}
.alarm.adv {{ color: #7A4A00; background: #FFF1D6; }}
.reads {{ display: grid; grid-template-columns: repeat(3, 1fr); padding: .5rem .8rem .3rem; }}
.reads label {{ display: block; font-size: .72rem; color: {SLATE}; text-transform: uppercase; letter-spacing: .08em; }}
.reads b {{ font-size: 2.6rem; font-weight: 500; line-height: 1.05; font-variant-numeric: tabular-nums; }}
.reads small {{ font-size: .95rem; color: {SLATE}; margin-left: .15rem; }}
.clock {{ font-variant-numeric: tabular-nums; color: {SLATE}; font-size: .85rem; text-align: right; }}
.foot {{ color: {SLATE}; font-size: .78rem; margin-top: .8rem; border-top: 1px solid {LINE}; padding-top: .5rem; }}
</style>""", unsafe_allow_html=True)


def reset():
    seed = int(st.query_params.get("seed", np.random.default_rng().integers(1_000_000)))
    st.session_state.sim = {
        "t": 0,
        "babies": {k: s.VirtualBaby(1, seed=seed, lung=0.5) for k in SIDES},
        "policies": {"Manual nurse": s.ManualNurse(1, seed=seed + 1), "NeoBreath auto": s.AutoController(1)},
        "measured": {k: np.array([np.nan]) for k in SIDES},
        "hist": {k: {"minute": [], "SpO2": [], "FiO2": []} for k in SIDES},
        "in_target": {k: 0 for k in SIDES},
        "events": {k: [] for k in SIDES},  # injected events, drawn as labelled bands on the chart
    }


if "sim" not in st.session_state:
    reset()
sim = st.session_state.sim
auto = sim["policies"]["NeoBreath auto"]

# ---------------------------------------------------------------- controls
with st.sidebar:
    st.subheader("Virtual baby")
    lung = st.slider("Lung efficiency (lower = sicker)", 0.25, 0.75, 0.5, 0.05)
    apnoea = st.slider("Apnoeas per hour", 0.0, 20.0, 4.0, 1.0)
    noise = st.slider("Oximeter noise (± SpO₂ points)", 0.0, 3.0, 1.0, 0.5)
    st.subheader("Clinician settings")
    lo, hi = st.slider("Target SpO₂ (%)", 85, 98, (90, 95))
    fio2_max = st.slider("FiO₂ upper limit (%)", 30, 100, 60, 5) / 100
    st.subheader("Run")
    speed = st.select_slider("Simulated seconds per update", [1, 5, 10, 30, 60], value=10)
    running = st.toggle("Running", value="warmup" not in st.query_params)  # warmup links open paused
    if st.button("Reset", width="stretch"):
        reset()
        st.rerun()

for side in SIDES:
    b, p = sim["babies"][side], sim["policies"][side]
    b.lung_base[:], b.apnoea_per_hour, b.noise_sd = lung, apnoea, noise
    p.lo, p.hi = lo, hi
auto.setpoint, auto.fio2_max = (lo + hi) / 2, fio2_max

st.markdown('<h1 class="nb">NeoBreath bench simulator</h1>'
            '<div class="sub">Same virtual baby, same events on both sides. Only who sets the oxygen differs.</div>',
            unsafe_allow_html=True)

def log(label, seconds=None, sides=SIDES):
    for side in sides:
        sim["events"][side].append({"start": sim["t"] / 60, "label": label,
                                    "end": None if seconds is None else (sim["t"] + seconds) / 60})


def fail():
    auto.killed = True
    log("controller failed", sides=["NeoBreath auto"])


def restore():
    auto.killed = False
    for e in sim["events"]["NeoBreath auto"]:
        e["end"] = e["end"] or sim["t"] / 60


EVENTS = {
    "apnoea": lambda: ([b.trigger_apnoea(30) for b in sim["babies"].values()], log("apnoea", 30)),
    "probe": lambda: ([b.pull_probe(45) for b in sim["babies"].values()], log("probe off", 45)),
    "fail": fail,
}


# ---------------------------------------------------------------- live loop
def advance(steps):
    for _ in range(steps):
        sim["t"] += 1
        for side in SIDES:
            fio2 = sim["policies"][side].step(sim["measured"][side])
            true, sim["measured"][side] = sim["babies"][side].step(fio2)
            h = sim["hist"][side]
            h["minute"].append(sim["t"] / 60)
            h["SpO2"].append(float(sim["measured"][side][0]))  # NaN = gap while probe is off
            h["FiO2"].append(100 * float(fio2[0]))
            sim["in_target"][side] += int(lo <= true[0] <= hi)
    for h in (sim["hist"][k] for k in SIDES):
        for key in h:
            del h[key][:-WINDOW_S]


def chart(h, lo, hi, events):
    """SpO2 and FiO2 on one 20-100% axis, target band and injected events shaded. Colours match the readouts."""
    rows = [{"minute": m, "series": k, "value": None if np.isnan(v) else v}  # None breaks the line: probe off
            for k in ("SpO2", "FiO2") for m, v in zip(h["minute"], h[k])]
    scale = alt.Scale(domain=[20, 100], clamp=True)
    band = alt.Chart(alt.Data(values=[{"lo": lo, "hi": hi}])).mark_rect(opacity=0.22, color=BAND_C).encode(
        y=alt.Y("lo:Q", scale=scale), y2="hi:Q")
    lines = alt.Chart(alt.Data(values=rows)).mark_line(strokeWidth=1.6, interpolate="monotone").encode(
        x=alt.X("minute:Q", title="minutes"),
        y=alt.Y("value:Q", title=None, scale=scale, axis=alt.Axis(values=[20, 40, 60, 80, 90, 95, 100])),
        color=alt.Color("series:N", legend=None, scale=alt.Scale(domain=["SpO2", "FiO2"], range=[SPO2_C, FIO2_C])))
    layers = band + lines
    if h["minute"]:
        t0, now = h["minute"][0], h["minute"][-1]
        shown = [{"start": max(e["start"], t0), "end": min(e["end"] or now, now), "label": e["label"]}
                 for e in events if (e["end"] or now) >= t0]
        if shown:
            ev = alt.Chart(alt.Data(values=shown))
            layers = (ev.mark_rect(color=SLATE, opacity=0.12).encode(x="start:Q", x2="end:Q")
                      + ev.mark_text(align="left", baseline="bottom", dx=2, dy=-3, color=NAVY, font=FONT, fontSize=12,
                                     fontWeight="bold").encode(x="start:Q", y=alt.value(0), text="label:N")
                      + layers)
    return (layers.properties(height=280, background="#ffffff", padding={"left": 8, "right": 12, "top": 22, "bottom": 4})
            .configure_view(stroke=None)
            .configure_axis(labelColor=SLATE, titleColor=SLATE, gridColor="#E8EEF4", domainColor=LINE, tickColor=LINE,
                            labelFont=FONT, titleFont=FONT, labelFontSize=11, titleFontSize=11,
                            titleFontWeight="normal"))


def panel(side, p, h):
    spo2 = sim["measured"][side][0]
    active = [name for name, on in p.alarms.items() if on[0]]
    if active:
        status = f'<span class="alarm hi">{" · ".join(active)}</span>'
    elif side == "NeoBreath auto" and s.early_warning(h["SpO2"], lo=lo):
        status = '<span class="alarm adv">Advisory: SpO₂ falling, check baby</span>'
    else:
        status = '<span class="alarm ok">No active alarms</span>'
    spo2_txt = "--" if np.isnan(spo2) else f"{spo2:.0f}"
    in_range = 100 * sim["in_target"][side] / max(sim["t"], 1)
    st.markdown(f"""<div class="mon"><div class="mon-head"><span class="who">{side}</span>{status}</div>
<div class="reads">
 <div><label>SpO₂</label><b style="color:{SPO2_C}">{spo2_txt}</b><small>%</small></div>
 <div><label>FiO₂</label><b style="color:{FIO2_C}">{100 * p.fio2[0]:.0f}</b><small>%</small></div>
 <div><label>Time in {lo}–{hi}%</label><b style="color:{NAVY}">{in_range:.0f}</b><small>%</small></div>
</div></div>""", unsafe_allow_html=True)
    st.altair_chart(chart(h, lo, hi, sim["events"][side]), width="stretch", key=f"chart-{side}")


@st.fragment(run_every=0.5 if running else None)
def live():
    if running:
        advance(speed)
    t = sim["t"]
    st.markdown(f'<div class="clock">Simulated time {t // 3600:02d}:{t // 60 % 60:02d}:{t % 60:02d}</div>',
                unsafe_allow_html=True)
    for col, side in zip(st.columns(2, gap="medium"), SIDES):
        with col:
            panel(side, sim["policies"][side], sim["hist"][side])


if sim["t"] == 0 and "warmup" in st.query_params:  # screenshots: ?warmup=1500&at=600:apnoea,1480:probe
    for when, name in sorted((int(t), e) for t, e in (x.split(":") for x in st.query_params.get("at", "").split(",") if x)):
        advance(when - sim["t"])
        EVENTS[name]()
    advance(int(st.query_params["warmup"]) - sim["t"])
c1, c2, c3, _ = st.columns([1, 1, 1, 2])
if c1.button("Apnoea · 30 s", width="stretch"):
    EVENTS["apnoea"]()
if c2.button("Probe off · 45 s", width="stretch"):
    EVENTS["probe"]()
c3.button("Restore controller" if auto.killed else "Fail controller", width="stretch",
          type="primary" if auto.killed else "secondary", on_click=restore if auto.killed else fail)
live()

st.markdown(f"""<div class="foot">
Manual: nurse checks every 30–60 min, steps FiO₂ by 10% / 5%, answers a low-SpO₂ alarm in 2–5 min.
Auto: correction every second within 21–{100 * fio2_max:.0f}% FiO₂; probe off holds FiO₂; controller failure
switches to {100 * auto.backup_fio2:.0f}% backup (Uno watchdog). Advisory alerts never move the valves.<br>
Teaching-level physiology model (alveolar gas equation, Severinghaus curve). Not clinical data.
</div>""", unsafe_allow_html=True)
