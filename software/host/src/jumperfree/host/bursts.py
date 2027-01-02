"""Capture limits shared by local discovery and the two acquisition paths."""
from dataclasses import dataclass

from .errors import HostError
from .revb import RATES


@dataclass(frozen=True)
class Burst:
    channels: int
    low: int
    high: int
    frames: int = 1
    rates: tuple[int, ...] = ()
    samples: int | None = None

    def accepts(self, n, hz, frames):
        return (n == self.channels and type(hz) is int and self.low <= hz <= self.high
                and (not self.rates or hz in self.rates)
                and type(frames) is int and 1 <= frames <= self.frames)

    def describe(self):
        rates = "/".join(map(str, self.rates)) if self.rates else f"{self.low}..{self.high}"
        count = f", {self.samples} samples/channel" if self.samples else ""
        mode = "analog" if self.channels == 2 else "logic"
        frames = "1 frame" if self.frames == 1 else f"1..{self.frames} frames"
        return f"{self.channels} {mode} Clips at {rates} Hz, {frames}{count}"


MINI = (Burst(2, 64000, 320000, samples=256), Burst(3, 100000, 3200000, samples=512))
LEGACY = (Burst(2, min(RATES), max(RATES), 32, RATES), Burst(3, 100000, 6400000))


def describe(limits):
    if limits == MINI:
        return "Mini immediate burst on distinct Clips. " + " or ".join(b.describe() for b in limits)
    return ("Legacy capture. " + " or ".join(b.describe() for b in limits)
            + ". ADC requires an empty matrix. Above 128000 Hz frames have gaps and statistics "
              "cover the last frame. ADC can retry twice after invalid transfers. Logic requires "
              "distinct Clips and triggers on the first rising edge.")


def check(limits, n, rate, frames=1):
    for spec in limits:
        if spec.accepts(n, rate, frames):
            return spec
    raise HostError("BAD_ARG", describe(limits))


def schema(limits):
    variants = []
    for b in limits:
        rate = dict(type="integer", minimum=b.low, maximum=b.high)
        if b.rates:
            rate["enum"] = list(b.rates)
        nodes = dict(type="array", minItems=b.channels, maxItems=b.channels, items=dict(type="string"))
        if limits == MINI or b.channels == 3:
            nodes["uniqueItems"] = True
        variants.append(dict(properties=dict(nodes=nodes, rate=rate,
                                             frames=dict(type="integer", minimum=1, maximum=b.frames))))
    props = dict(nodes=dict(type="array", minItems=2, maxItems=3, items=dict(type="string")),
                 rate=dict(type="integer", minimum=min(b.low for b in limits),
                           maximum=max(b.high for b in limits)),
                 frames=dict(type="integer", minimum=1, maximum=max(b.frames for b in limits)),
                 raw=dict(type="boolean"))
    return dict(type="object", properties=props, required=["nodes", "rate"],
                additionalProperties=False, anyOf=variants)
