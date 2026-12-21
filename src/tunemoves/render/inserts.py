"""Bounded, streaming stereo DSP. Internal samples are never quantized to PCM."""
from __future__ import annotations

from array import array
from math import exp, isfinite, log10, pi, tan


class _Gain:
    def __init__(self, db):
        self.factor = 10 ** (db / 20)

    def apply(self, data):
        for i, value in enumerate(data):
            data[i] = value * self.factor


class _Filter:
    def __init__(self, kind, hz, rate):
        if hz >= rate / 2:
            raise ValueError(f"{kind} cutoff {hz:g} Hz must be below Nyquist ({rate / 2:g} Hz).")
        g = tan(pi * hz / rate)
        self.a1 = (g - 1) / (g + 1)
        if kind == "lowpass":
            self.b0 = self.b1 = g / (g + 1)
        else:
            self.b0 = 1 / (g + 1)
            self.b1 = -self.b0
        self.state = [0.0, 0.0]

    def apply(self, data):
        s0, s1 = self.state
        b0, b1, a1 = self.b0, self.b1, self.a1
        for i in range(0, len(data), 2):
            left, right = data[i], data[i + 1]
            out_l, out_r = b0 * left + s0, b0 * right + s1
            s0, s1 = b1 * left - a1 * out_l, b1 * right - a1 * out_r
            data[i], data[i + 1] = out_l, out_r
        self.state[:] = s0, s1


class _Delay:
    def __init__(self, ms, feedback, wet, rate):
        self.ring = array("d", [0.0]) * (2 * max(1, round(ms * rate / 1000)))
        self.feedback, self.wet, self.index = feedback, wet, 0

    def apply(self, data):
        ring, index = self.ring, self.index
        wet, feedback, length = self.wet, self.feedback, len(ring)
        dry = 1 - wet
        for i, value in enumerate(data):
            echo = ring[index]
            ring[index] = value + feedback * echo
            data[i] = dry * value + wet * echo
            index += 1
            if index == length:
                index = 0
        self.index = index


class _Dynamics:
    def __init__(self, kind, rack_index, values, rate):
        self.kind, self.rack_index = kind, rack_index
        self.release = exp(-1000 / (rate * values["release_ms"]))
        self.gain = self.minimum = 1.0
        if kind == "compressor":
            attack = values["attack_ms"]
            self.attack = exp(-1000 / (rate * attack)) if attack else 0.0
            self.threshold = values["threshold_db"]
            self.slope = 1.0 - 1.0 / values["ratio"]
            self.knee = values["knee_db"]
            self.makeup = 10 ** (values["makeup_db"] / 20)
        else:
            self.ceiling = min(32767, 32768 * 10 ** (values["ceiling_db"] / 20))

    def compressor_gain(self, peak):
        if not peak or not self.slope:
            return 1.0
        over = 20 * log10(peak / 32768) - self.threshold
        half = self.knee / 2
        if over <= -half:
            return 1.0
        if over < half:
            over = (over + half) ** 2 / (2 * self.knee)
        return 10 ** (-over * self.slope / 20)

    def apply(self, data):
        gain, minimum, release = self.gain, self.minimum, self.release
        if self.kind == "compressor":
            attack, makeup, target_for = self.attack, self.makeup, self.compressor_gain
            for i in range(0, len(data), 2):
                left, right = data[i], data[i + 1]
                target = target_for(max(abs(left), abs(right)))
                coefficient = attack if target < gain else release
                gain = target + coefficient * (gain - target)
                minimum = min(minimum, gain)
                scale = gain * makeup
                data[i], data[i + 1] = left * scale, right * scale
        else:
            ceiling = self.ceiling
            for i in range(0, len(data), 2):
                left, right = data[i], data[i + 1]
                peak = max(abs(left), abs(right))
                target = ceiling / peak if peak > ceiling else 1.0
                # Recover toward unity between peaks; never exceed the current
                # instantaneous cap. Both channels always get the same gain.
                gain = min(target, 1 - release * (1 - gain))
                minimum = min(minimum, gain)
                data[i], data[i + 1] = left * gain, right * gain
        self.gain, self.minimum = gain, minimum

    def stats(self):
        return {"kind": self.kind, "rack_index": self.rack_index,
                "max_gain_reduction_db": round(-20 * log10(max(self.minimum, 1e-30)), 4)}


class InsertChain:
    """Construct once per render, reuse through every PCM block."""

    def __init__(self, items, rate):
        self.stages = []
        self.stateful = False
        for rack_index, item in enumerate(items):
            if not item.enabled:
                continue
            values = dict(item.values)
            if item.kind == "gain":
                if values["db"] != 0:
                    self.stages.append(_Gain(values["db"]))
            elif item.kind == "delay":
                if values["wet"]:
                    self.stages.append(_Delay(rate=rate, **values))
                    self.stateful = True
            elif item.kind in {"compressor", "limiter"}:
                self.stages.append(_Dynamics(item.kind, rack_index, values, rate))
                self.stateful = True
            else:
                self.stages.append(_Filter(item.kind, values["hz"], rate))
                self.stateful = True

    def dynamics(self):
        return [stage.stats() for stage in self.stages if isinstance(stage, _Dynamics)]

    def apply(self, data):
        for stage in self.stages:
            stage.apply(data)
        if self.stages and any(not isfinite(sample) for sample in data):
            raise ValueError("An insert produced a non-finite signal; no output was published.")
