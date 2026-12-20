"""Bounded, streaming stereo DSP. Internal samples are never quantized to PCM."""
from __future__ import annotations

from array import array
from math import isfinite, pi, tan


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


class InsertChain:
    """Construct once per render, reuse through every PCM block."""

    def __init__(self, items, rate):
        self.stages = []
        self.stateful = False
        for item in items:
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
            else:
                self.stages.append(_Filter(item.kind, values["hz"], rate))
                self.stateful = True

    def apply(self, data):
        for stage in self.stages:
            stage.apply(data)
        if self.stages and any(not isfinite(sample) for sample in data):
            raise ValueError("An insert produced a non-finite signal; no output was published.")
