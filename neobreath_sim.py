"""NeoBreath software prototype: virtual preterm baby, Layer 1 auto controller, manual-nurse baseline.

Teaching-level physiology, NOT a validated clinical model. Results show how the controller behaves,
not clinical outcomes. Everything works on numpy arrays of shape (n,), so one call steps n babies
at once (the trial uses n=100, the demo app uses n=1).
"""
import numpy as np

DT = 1.0  # seconds per simulation step


# ---------------------------------------------------------------- physiology

def spo2_from_pao2(pao2):
    """Severinghaus (1979) oxygen-haemoglobin dissociation curve: PaO2 (mmHg) -> SpO2 (%)."""
    return 100.0 / (1.0 + 23400.0 / (pao2 ** 3 + 150.0 * pao2))


def pao2_target(fio2, lung):
    """Alveolar gas equation (760-47 mmHg, PaCO2 40, RQ 0.8), scaled by lung efficiency 0..1."""
    return np.maximum(fio2 * 713.0 - 40.0 / 0.8, 1.0) * lung


class VirtualBaby:
    """n virtual preterm babies.

    lung:       lung efficiency (0.8 = near-healthy, 0.3 = very sick); drifts slowly over hours.
    apnoea:     random breathing pauses that make SpO2 fall within ~20 s.
    sensor:     noise, ~8 s averaging, random probe-off dropouts (reported as NaN).
    gas delay:  a FiO2 change reaches the lungs after `delay_s` seconds.

    The random draws per step are the same whatever FiO2 is given, so two babies built with the
    same seed live through identical events. That is how manual vs auto get a fair comparison.
    """

    def __init__(self, n=1, seed=0, lung=None, apnoea_per_hour=4.0, probe_off_per_hour=0.5,
                 noise_sd=1.0, delay_s=10, tau_s=15.0):
        self.n, self.rng = n, np.random.default_rng(seed)
        self.lung_base = self.rng.uniform(0.35, 0.65, n) if lung is None else np.full(n, float(lung))
        self.lung = self.lung_base.copy()
        self.apnoea_per_hour, self.probe_off_per_hour = apnoea_per_hour, probe_off_per_hour
        self.noise_sd, self.tau_s = noise_sd, tau_s
        self.pao2 = pao2_target(0.30, self.lung)
        self.fio2_pipe = np.full((max(int(delay_s / DT), 1), n), 0.30)  # gas in the tubing
        self.apnoea_left = np.zeros(n)
        self.probe_left = np.zeros(n)
        self.reading = spo2_from_pao2(self.pao2)

    def trigger_apnoea(self, seconds=30):
        self.apnoea_left[:] = seconds

    def pull_probe(self, seconds=45):
        self.probe_left[:] = seconds

    def step(self, fio2):
        """Deliver FiO2 for one step. Returns (true SpO2, measured SpO2 with NaN when probe is off)."""
        r, n = self.rng, self.n
        u_apnoea, apnoea_len = r.random(n), r.uniform(10, 40, n)
        u_probe, probe_len = r.random(n), r.uniform(30, 120, n)
        drift, noise = r.standard_normal(n), r.standard_normal(n)

        self.fio2_pipe = np.roll(self.fio2_pipe, -1, axis=0)
        self.fio2_pipe[-1] = fio2
        delivered = self.fio2_pipe[0]

        # Lung efficiency wanders around its baseline (mean-reverting, ~1 h time scale, sd ~0.05)
        self.lung += (self.lung_base - self.lung) * DT / 3600 + 0.0012 * np.sqrt(DT) * drift
        self.lung = np.clip(self.lung, 0.15, 0.9)

        start = (self.apnoea_left <= 0) & (u_apnoea < self.apnoea_per_hour * DT / 3600)
        self.apnoea_left = np.where(start, apnoea_len, np.maximum(self.apnoea_left - DT, 0))
        effective = self.lung * np.where(self.apnoea_left > 0, 0.3, 1.0)

        self.pao2 += (pao2_target(delivered, effective) - self.pao2) * DT / self.tau_s
        true = spo2_from_pao2(self.pao2)

        start = (self.probe_left <= 0) & (u_probe < self.probe_off_per_hour * DT / 3600)
        self.probe_left = np.where(start, probe_len, np.maximum(self.probe_left - DT, 0))
        self.reading += (true + self.noise_sd * noise - self.reading) * DT / 8.0  # oximeter averaging
        measured = np.where(self.probe_left > 0, np.nan, np.clip(np.round(self.reading), 0, 100))
        return true, measured


# ---------------------------------------------------------------- policies

class AutoController:
    """Layer 1 safety controller: deterministic incremental PI with hard limits. Port this to the ESP32.

    - Doctor sets the SpO2 band (lo-hi) and the FiO2 limits.
    - Reacts twice as fast below the band (low oxygen is the more urgent side).
    - FiO2 change is capped per second, and FiO2 never leaves [fio2_min, fio2_max].
    - Probe off (NaN): HOLD the last FiO2 and alarm. Never drops oxygen on signal loss.
    - `killed=True` simulates the ESP32 dying: the Uno watchdog forces backup_fio2.
    """

    def __init__(self, n=1, fio2_start=0.30, lo=90, hi=95, fio2_min=0.21, fio2_max=0.60,
                 kp=0.008, ki=0.0004, low_boost=2.0, max_step=0.01, backup_fio2=0.40):
        self.fio2 = np.full(n, fio2_start)
        self.lo, self.hi, self.setpoint = lo, hi, (lo + hi) / 2
        self.fio2_min, self.fio2_max = fio2_min, fio2_max
        self.kp, self.ki, self.low_boost, self.max_step = kp, ki, low_boost, max_step
        self.backup_fio2, self.killed = backup_fio2, False
        self.prev_err = np.zeros(n)
        self.low_s = np.zeros(n)
        self.alarms = {}

    def step(self, spo2):
        ok = ~np.isnan(spo2)
        if self.killed:
            self.fio2 = np.full_like(self.fio2, self.backup_fio2)
        else:
            err = np.where(ok, self.setpoint - np.nan_to_num(spo2), 0.0)
            gain = np.where(ok & (np.nan_to_num(spo2) < self.lo), self.low_boost, 1.0)
            change = gain * (self.kp * (err - self.prev_err) + self.ki * err * DT)
            change = np.clip(change, -self.max_step, self.max_step)
            self.fio2 = np.where(ok, np.clip(self.fio2 + change, self.fio2_min, self.fio2_max), self.fio2)
            self.prev_err = np.where(ok, err, self.prev_err)
        self.low_s = np.where(ok & (np.nan_to_num(spo2) < 85), self.low_s + DT, 0)
        self.alarms = {
            "controller failed (backup O2)": np.full(self.fio2.shape, self.killed),
            "probe off (FiO2 held)": ~ok,
            "SpO2 < 85% for 10 s": self.low_s >= 10,
            "FiO2 at upper limit": self.fio2 >= self.fio2_max - 1e-9,
        }
        return self.fio2


class ManualNurse:
    """Baseline: one nurse, many babies. Checks this baby every 30-60 min and adjusts in big steps;
    answers a low-SpO2 alarm after 2-5 min. Generous: the 2020 SNCU study found alarms mostly unset."""

    def __init__(self, n=1, seed=1, fio2_start=0.30, lo=90, hi=95, step_up=0.10, step_down=0.05,
                 check_min=(30, 60), alarm_delay_s=(120, 300)):
        self.rng, self.n = np.random.default_rng(seed), n
        self.fio2 = np.full(n, fio2_start)
        self.lo, self.hi, self.step_up, self.step_down = lo, hi, step_up, step_down
        self.check_min, self.alarm_delay_s = check_min, alarm_delay_s
        self.next_check = self.rng.uniform(0, check_min[1] * 60, n)
        self.alarm_eta = np.full(n, np.inf)
        self.low_s = np.zeros(n)
        self.alarms = {}

    def step(self, spo2):
        r, n = self.rng, self.n
        next_gap, alarm_gap = r.uniform(*self.check_min, n) * 60, r.uniform(*self.alarm_delay_s, n)
        s = np.nan_to_num(spo2, nan=self.lo)  # probe off: nurse sees nothing to act on
        self.low_s = np.where(s < 85, self.low_s + DT, 0)
        self.alarm_eta = np.where((self.low_s >= 10) & np.isinf(self.alarm_eta), alarm_gap, self.alarm_eta - DT)
        self.next_check -= DT
        act = (self.next_check <= 0) | (self.alarm_eta <= 0)
        change = np.where(s < self.lo, self.step_up, np.where(s > self.hi, -self.step_down, 0.0))
        self.fio2 = np.where(act, np.clip(self.fio2 + change, 0.21, 1.0), self.fio2)
        self.next_check = np.where(act, next_gap, self.next_check)
        self.alarm_eta = np.where(self.alarm_eta <= 0, np.inf, self.alarm_eta)
        self.alarms = {"SpO2 < 85% for 10 s": self.low_s >= 10}
        return self.fio2


# ---------------------------------------------------------------- Layer 2 (advisory only)

def early_warning(spo2_history, lo=90, drop=3.0, window_s=10):
    """Advisory alert: SpO2 still in range but fell >= `drop` points in the last `window_s` seconds.
    Only warns the nurse; it never touches the valves."""
    h = [x for x in spo2_history[-int(window_s / DT) - 1:] if not np.isnan(x)]
    return len(h) >= 2 and h[-1] >= lo and h[0] - h[-1] >= drop


# ---------------------------------------------------------------- simulation + metrics

def simulate(policy, baby, hours):
    """Run a policy on a baby. Returns (true SpO2, FiO2) arrays of shape (steps, n)."""
    steps = int(hours * 3600 / DT)
    spo2_rec = np.empty((steps, baby.n), np.float32)
    fio2_rec = np.empty((steps, baby.n), np.float32)
    measured = np.full(baby.n, np.nan)
    for t in range(steps):
        fio2 = policy.step(measured)
        true, measured = baby.step(fio2)
        spo2_rec[t], fio2_rec[t] = true, fio2
    return spo2_rec, fio2_rec


def metrics(spo2, fio2, lo=90, hi=95):
    """Per-baby percentages of time, plus mean FiO2 (a proxy for oxygen used)."""
    on_o2 = fio2 > 0.21 + 1e-6
    return {
        "in target (%)": 100 * np.mean((spo2 >= lo) & (spo2 <= hi), axis=0),
        "above target on O2 (%)": 100 * np.mean((spo2 > hi) & on_o2, axis=0),
        "below 85% (%)": 100 * np.mean(spo2 < 85, axis=0),
        "below 80% (%)": 100 * np.mean(spo2 < 80, axis=0),
        "mean FiO2 (%)": 100 * np.mean(fio2, axis=0),
    }
