"""Native local-generation request, independent of the Qt dialog."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from tunemoves.core.takes import VerifiedTake, inspect_take
from tunemoves.core.timing import require_int
from tunemoves.integrations.local_music import MusicRequest, generate_local_music
from tunemoves.integrations.stable_music import StableAudioRequest, generate_stable_audio
from tunemoves.integrations.vibeflow import producer, publish_take


@dataclass(frozen=True)
class GeneratedDesktopTake:
    receipt: Path
    take: VerifiedTake


@dataclass(frozen=True)
class GenerationJob:
    request: MusicRequest | StableAudioRequest
    python: Path
    model_root: Path
    output: Path
    start_tick: int | None = None

    def validate(self):
        self.request.validate()
        if not self.python.is_file():
            raise FileNotFoundError("Select Python from the model's installed environment.")
        if not self.model_root.is_dir():
            raise FileNotFoundError("Select the ACE-Step checkout or the Stable Audio Hub cache.")
        if self.output.exists() or self.output.is_symlink():
            raise FileExistsError("Choose a new take folder name; existing takes are protected.")
        if not self.output.parent.is_dir():
            raise FileNotFoundError("Choose an existing parent folder for generated takes.")
        if self.start_tick is not None:
            require_int(self.start_tick, "take start tick", 0, 2**53 - 1)

    def run(self, *, cancelled=None) -> GeneratedDesktopTake:
        with producer(desktop=True) as service:
            result = self._generate(cancelled=cancelled)
            publish_take(service, result.take, result.receipt.with_name("take.wav"),
                         cancelled=cancelled)
            return result

    def _generate(self, *, cancelled=None) -> GeneratedDesktopTake:
        if isinstance(self.request, MusicRequest):
            result = generate_local_music(
                self.request, self.output, python=self.python, ace_root=self.model_root,
                cancelled=cancelled,
            )
        else:
            result = generate_stable_audio(
                self.request, self.output, python=self.python, model_cache=self.model_root,
                cancelled=cancelled,
            )
        receipt = Path(result["receipt_path"])
        return GeneratedDesktopTake(receipt, inspect_take(receipt))
