"""Self-checks for the simulator and the Layer 1 safety rules. Run: python test_sim.py"""
import numpy as np
import neobreath_sim as s

# Severinghaus curve: P50 of adult haemoglobin is ~26.8 mmHg
assert abs(s.spo2_from_pao2(26.8) - 50) < 1.5

# Same seed -> identical baby events whatever FiO2 is given (fair manual vs auto comparison)
a, b = s.VirtualBaby(3, seed=5), s.VirtualBaby(3, seed=5)
for _ in range(600):
    a.step(0.21), b.step(0.60)
assert np.array_equal(a.apnoea_left, b.apnoea_left) and np.array_equal(a.probe_left, b.probe_left)

# Low SpO2 -> FiO2 goes up; high SpO2 -> FiO2 goes down; never outside the doctor's limits
c = s.AutoController(1, fio2_start=0.30)
for _ in range(600):
    c.step(np.array([80.0]))
assert c.fio2[0] == c.fio2_max
for _ in range(1200):
    c.step(np.array([99.0]))
assert c.fio2[0] == c.fio2_min

# Probe off -> FiO2 held, alarm raised
c = s.AutoController(1, fio2_start=0.35)
c.step(np.array([np.nan]))
assert c.fio2[0] == 0.35 and c.alarms["probe off (FiO2 held)"][0]

# Controller killed -> watchdog backup FiO2
c.killed = True
c.step(np.array([99.0]))
assert c.fio2[0] == c.backup_fio2

# Early warning only fires on a fast drop while still in range
assert s.early_warning([95, 95, 94, 93, 92, 92], lo=90)
assert not s.early_warning([93, 93, 93, 93], lo=90)

# Auto beats manual on time in target for the same babies
res = {}
for name, pol in [("manual", s.ManualNurse(10)), ("auto", s.AutoController(10))]:
    spo2, fio2 = s.simulate(pol, s.VirtualBaby(10, seed=3), 2)
    res[name] = np.median(s.metrics(spo2, fio2)["in target (%)"])
assert res["auto"] > res["manual"], res

print("all checks passed", {k: round(float(v), 1) for k, v in res.items()})
