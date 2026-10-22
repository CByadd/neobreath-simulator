# NeoBreath software prototype

A ₹0, software-only prototype of NeoBreath's core idea: **automatic, SpO₂-driven oxygen control for newborns**.
It has three parts that share one codebase:

| Part | File | What it gives you |
|---|---|---|
| Virtual baby + controller + nurse baseline | `neobreath_sim.py` | The "digital twin". The controller here is the Layer 1 logic that will be ported to the ESP32. |
| In-silico trial | `trial.py` | Evidence: 100 virtual babies × 24 h, manual vs auto, with a chart and a results table |
| Interactive simulator | `app.py` | Stage demo: manual and auto side by side, with buttons for judges to press |
| Self-checks | `test_sim.py` | Confirms the safety rules and that auto beats manual |

> **Honest framing (say this in the pitch):** this is a *teaching-level* physiology model, not a validated clinical one.
> The results show **how the controller behaves**, not clinical outcomes. Real device makers use this kind of
> in-silico testing before bench and clinical testing.

---

## 1. Run it

Windows, from this `software` folder:

```bash
uv venv .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
```

```bash
.venv/Scripts/python.exe test_sim.py
```

```bash
.venv/Scripts/python.exe trial.py --babies 100 --hours 24
```

```bash
.venv/Scripts/python.exe -m streamlit run app.py
```

Without `uv`: `python -m venv .venv` then `.venv\Scripts\pip install -r requirements.txt`.
The trial takes about 1.5 minutes. The app opens at http://localhost:8501.

---

## 2. Results (100 virtual babies × 24 h, seed 2026)

Both policies face **identical babies and identical events** (same apnoeas, same probe-offs, same lung changes).
Median [interquartile range] across babies. Target SpO₂ 90–95%.

| Measure (per baby) | Manual nurse | NeoBreath auto |
|---|---|---|
| Time in target 90–95% | 60.1% [55.4–66.2] | **91.1%** [90.5–91.7] |
| Time above target while on extra O₂ (ROP risk) | 29.5% [22.8–34.0] | **5.7%** [5.3–6.1] |
| Time below 85% | 3.1% [2.8–3.3] | 2.4% [2.3–2.6] |
| Time below 80% | 2.2% [2.0–2.4] | 1.9% [1.8–2.1] |
| Mean FiO₂ (oxygen used) | 27.1% | 26.2% |

Chart: `results/trial_chart.png`. Table: `results/trial_summary.md`.

**How to read it:**
- The big win is **less time with too much oxygen** (29.5% → 5.7%), which is the ROP-blindness risk NeoBreath targets.
- Time below 85% improves only a little, because apnoeas are sudden and the gas takes ~10 s to reach the lungs.
  No controller can fully prevent those drops; it can only shorten them. Say this openly if asked.
- The real-world Lancet Global Health trial (Nigeria) reported 88% vs 30% time in target. Our simulated
  91% vs 60% is in the same direction, but **do not present our numbers as clinical evidence**.

---

## 3. The virtual baby (`VirtualBaby`)

```
FiO2 set ──(10 s tubing delay)──► lungs ──► PaO2 ──(15 s lag)──► true SpO2 ──► oximeter ──► measured SpO2
                                   │                                             │
                    lung efficiency (sick ↔ healthy,               noise, ~8 s averaging,
                    drifts slowly over hours)                      random probe-off (NaN)
                    apnoeas: lung efficiency × 0.3 for 10–40 s
```

| Step | Formula / value |
|---|---|
| Alveolar oxygen | `PAO2 = FiO2 × 713 − 40 / 0.8` (alveolar gas equation, PaCO₂ 40 mmHg) |
| Arterial oxygen | `PaO2 = PAO2 × lung` with `lung` 0.35–0.65 per baby (lower = sicker) |
| Saturation | `SpO2 = 100 / (1 + 23400 / (PaO2³ + 150 × PaO2))` (Severinghaus curve) |
| Lung drift | Mean-reverting random walk, ~1 h time scale, sd ≈ 0.05 |
| Apnoea | ~4 per hour, 10–40 s, lung efficiency × 0.3 during the event |
| Sensor | Noise sd 1 point, ~8 s averaging, rounded to whole %, probe-off ~0.5 per hour for 30–120 s |

Babies built with the **same seed live through the same events**, whatever oxygen they get.
That is what makes the manual-vs-auto comparison fair (`test_sim.py` checks it).

---

## 4. The controller (`AutoController`, Layer 1, to port to the ESP32)

Runs **every second**:

```
error   = setpoint − SpO2                       (setpoint = middle of the doctor's band, e.g. 92.5)
gain    = 2 if SpO2 < band low else 1           (react faster to LOW oxygen)
change  = gain × (Kp × (error − previous error) + Ki × error)
change  = clamp(change, −1%, +1%)               (max FiO2 step per second)
FiO2    = clamp(FiO2 + change, FiO2 min, FiO2 max)   (doctor's limits, default 21–60%)
```

- **Kp = 0.008, Ki = 0.0004** (FiO₂ fraction per SpO₂ point). Picked from a 3×3 grid search on 20 babies × 3 h:
  best time in target with smooth FiO₂.
- This "incremental PI" form has **no integral wind-up** and is a few lines of C on the ESP32.

**Fail-safes** (`test_sim.py` checks the FiO₂ limits, probe-off hold and watchdog backup):

| Situation | What the controller does |
|---|---|
| Probe off / no signal (NaN) | **Holds the last FiO₂** and alarms. Never drops oxygen on signal loss. |
| SpO₂ < 85% for 10 s | Alarm (still correcting) |
| FiO₂ at the doctor's upper limit | Alarm: the baby needs a doctor, not more automation |
| ESP32 dies ("Kill controller") | The Arduino Uno watchdog forces a fixed **backup FiO₂ (40%)** and alarms |

**Layer 2 AI copilot (`early_warning`)** is advisory only: if SpO₂ is still in range but fell ≥ 3 points in
10 s, it warns the nurse. It never touches the valves. A trained model can replace this rule later.

### The manual nurse baseline (`ManualNurse`)
- Checks this baby every 30–60 min. Below band: FiO₂ +10%. Above band: FiO₂ −5%.
- Answers a low-SpO₂ alarm (< 85% for 10 s) after 2–5 min.
- This is **generous to the nurse**: the 2020 SNCU study found alarms were correctly set for only 1 of 18 babies.

---

## 5. The interactive demo (`app.py`)

- **Left:** manual nurse. **Right:** NeoBreath auto. Same baby, same events.
- **Sidebar:** lung efficiency, apnoea rate, sensor noise, the doctor's SpO₂ band and max FiO₂, speed.
- **Buttons:**
  - *Apnoea · 30 s*: both babies desaturate. Auto raises FiO₂ within seconds; manual waits for the alarm.
  - *Probe off · 45 s*: auto holds FiO₂ and shows "probe off (FiO2 held)"; the SpO₂ trace breaks during the gap.
  - *Fail controller*: auto switches to the 40% backup FiO₂ with a red alarm (the Uno watchdog story).
- Monitor-style panels: SpO₂ in blue, FiO₂ in amber (same colours as the chart lines), time in target so far, and an alarm strip.
- Light theme in the deck's colours (`.streamlit/config.toml`).
- Screenshot link: `http://localhost:8501/?warmup=1500&seed=43` opens paused with 25 simulated minutes already drawn.
  `results/simulator_screenshot.png` (used on deck slide 05) was taken this way.
- Scripted events for screenshots: add `&at=300:apnoea,575:probe,420:fail` (simulated seconds).
  Injected events show on the chart as grey labelled bands.
  `results/scenario_*.png` (deck slide 06) were taken with `?seed=43&warmup=240&at=90:apnoea`,
  `?seed=43&warmup=180&at=140:probe` and `?seed=43&warmup=300&at=150:fail` (short windows so the event fills the chart).

**Suggested 2-minute stage script:** let it run at speed 10 → point at the time-in-target gap → press
*Apnoea* → press *Probe off* → press *Fail controller*: *"Even if our main computer dies,
the baby keeps getting oxygen."*

---

## 6. From here to hardware

1. Port `AutoController.step` to ESP32 C++ (same numbers, same limits). Test it in **Wokwi** with a potentiometer as the SpO₂ input.
2. **Hardware-in-the-loop:** keep the virtual baby on the Raspberry Pi; send simulated SpO₂ to the ESP32 over
   MQTT/serial and let the ESP32 drive the real pumps. Same controller, real actuators.
3. Add the Uno watchdog (heartbeat pin) and the MAX30102 live-finger mode.

## 7. Limits to state openly
- Adult haemoglobin curve (Severinghaus). Newborns have fetal haemoglobin, which shifts the curve left.
- No CO₂, heart-rate or blood-pressure model; apnoea is a simple scale-down of lung efficiency.
- The gains are tuned on this model only. Real tuning needs bench tests and clinical input.
- The SpO₂ band (90–95%) and FiO₂ limits must be confirmed by a neonatologist.
