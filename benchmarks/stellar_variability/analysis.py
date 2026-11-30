"""Public, history-only comparison methods and a deterministic example participant."""

from math import ceil
from statistics import mean, median


def line(xs, ys):
    xbar, ybar = mean(xs), mean(ys)
    spread = sum((x - xbar) ** 2 for x in xs)
    slope = sum((x - xbar) * (y - ybar) for x, y in zip(xs, ys, strict=True)) / spread if spread else 0.0
    return ybar - slope * xbar, slope


def predict(rows, value, method):
    if method == "historical_median":
        return median(r["y"] for r in rows)
    intercept, slope = line([r["v"] for r in rows], [r["y"] for r in rows])
    return intercept + slope * value


def baseline(packet, method):
    rows = [r for r in packet["history"] if r["source"] == packet["focus"]]
    # All scale information, including this leave-one-visit-out width, comes from history.
    errors = sorted(abs(r["y"] - predict(rows[:i] + rows[i+1:], r["v"], method)) for i, r in enumerate(rows))
    width = errors[min(len(errors), ceil(packet["interval_level"] * (len(errors) + 1))) - 1]
    result = {}
    for r in packet["test"]:
        mid = predict(rows, r["v"], method)
        result[r["id"]] = {"p10": mid - width, "p50": mid, "p90": mid + width}
    return result


def auxiliary_fit(packet, band):
    rows = [r for r in packet["history"] if r["source"] == packet["focus"] and band in r["aux"]]
    if len(rows) < 3:
        raise ValueError("Reference requires three historical measurements in the chosen band")
    vs = [r["v"] for r in rows]
    a, b = line(vs, [r["aux"][band]["value"] for r in rows])
    aux_residual = [r["aux"][band]["value"] - (a + b * r["v"]) for r in rows]
    y_residual = [r["y"] - predict(rows, r["v"], "optical_linear") for r in rows]
    _, gain = line(aux_residual, y_residual)
    return rows, a + b * packet["anchor"]["v"], aux_residual, gain


def reference_plan(packet):
    band = packet["followup_options"][0]["band"]
    rows, center, residual, _ = auxiliary_fit(packet, band)
    # Convert "brighter" into the appropriate numerical direction for this edition.
    sign = -1 if packet["unit"] == "mag" else 1
    width = max(median(abs(x) for x in residual), 1e-6)
    bright = sorted((center, center + sign * 2 * width))
    faint = sorted((center - sign * 2 * width, center))
    order = sorted(range(len(rows)), key=lambda i: sign * residual[i])
    hypotheses = [
        {"mechanism": "A variable hot continuum adds blue light beyond the V trend.",
         "prediction": "The anchor blue band is brighter than the historical V-conditioned estimate.",
         "falsifier": "A blue measurement on the faint side of that estimate goes against this prediction.",
         "followup_range": bright, "evidence_ids": [rows[order[-1]]["id"]]},
        {"mechanism": "Variable obscuration preferentially attenuates the blue emission.",
         "prediction": "The anchor blue band is fainter than the V-conditioned estimate.",
         "falsifier": "A blue excess at this V goes against the stated attenuation prediction.",
         "followup_range": faint, "evidence_ids": [rows[order[0]]["id"]]},
    ]
    return {"band": band, "choice_reason": "The bluest available band probes opposite signed colour residuals.",
            "forecasts": baseline(packet, "optical_linear"), "hypotheses": hypotheses}


def reference_final(packet, plan, observation, *, persistence=0.5, half_life_days=None):
    _, center, _, gain = auxiliary_fit(packet, observation["band"])
    residual = observation["value"] - center
    # Illustrative persistence rule fixed before scoring. The anchor may be unrepresentative.
    shift = persistence * gain * residual
    updated = {}
    for visit in packet["test"]:
        delta = shift
        if half_life_days is not None:
            anchor_day = packet["anchor"]["day"] + observation["offset_hours"] / 24
            delta *= 2 ** (-max(0, visit["day"] - anchor_day) / half_life_days)
        rid = visit["id"]
        updated[rid] = {k: v + delta for k, v in plan["forecasts"][rid].items()}
    bright = residual < 0 if packet["unit"] == "mag" else residual > 0
    interpretation = ("Blue excess is consistent with the proposed hot component." if bright else
                      "The blue band is on the fainter side, consistent with the attenuation prediction.")
    rule = "Use half the historical residual regression shift."
    if persistence != 0.5 or half_life_days is not None:
        rule = f"Apply {persistence:g} of the fitted residual shift."
        if half_life_days is not None:
            rule += f" Decay it with a half-life of {half_life_days:g} days."
    return {"forecasts": updated, "interpretation": interpretation,
            "limitations": rule + " One colour and non-simultaneous data cannot identify a cause or establish persistence across visits."}
