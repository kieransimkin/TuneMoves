"""Bounded PCM foldback: never writes to or alters the dry recording."""
from array import array

from .timing import require_int

MAX_MONITOR_PERCENT = 40
MAX_MONITOR_QUEUE_MS = 40


class HeadphoneMix:
    def __init__(self, backing, rate, channels, gain_percent):
        self.rate = require_int(rate, "monitor sample rate", 8000, 96000)
        self.channels = require_int(channels, "monitor channels", 1, 2)
        self.gain = require_int(gain_percent, "monitor level", 0, MAX_MONITOR_PERCENT) / 100
        self.stride = self.channels * 2
        self.maximum = (rate * MAX_MONITOR_QUEUE_MS // 1000) * self.stride
        if not backing or len(backing) % 4:
            raise ValueError("Monitoring needs a whole-frame stereo backing cue.")
        self.backing = backing
        self.cursor = 0
        self.pending_input = bytearray()
        self.partial = b""
        self.dropped = 0
        self.missing = 0

    @property
    def exhausted(self):
        return self.cursor == len(self.backing)

    def feed(self, data):
        block = self.partial + data
        size = len(block) - len(block) % self.stride
        self.partial = block[size:]
        self.pending_input.extend(block[:size])
        excess = len(self.pending_input) - self.maximum
        if excess > 0:
            del self.pending_input[:excess]
            self.dropped += excess // self.stride

    def render(self, frames):
        require_int(frames, "monitor block frames", 0, 4096)
        size = min(frames * 4, len(self.backing) - self.cursor)
        backing = array("h", self.backing[self.cursor:self.cursor + size])
        self.cursor += size
        input_bytes = min(len(self.pending_input), size // 4 * self.stride)
        dry = array("h", self.pending_input[:input_bytes])
        del self.pending_input[:input_bytes]
        present = len(dry) // self.channels
        self.missing += size // 4 - present
        # At most 25% backing plus 40% input. Missing capture is silence,
        # not a delay in the backing clock.
        for frame in range(size // 4):
            for channel in range(2):
                index = frame * 2 + channel
                incoming = dry[frame * self.channels + min(self.channels - 1, channel)] if frame < present else 0
                backing[index] = round(backing[index] * .25 + incoming * self.gain)
        return backing.tobytes()
