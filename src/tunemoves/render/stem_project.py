"""Create a new editable audio session from an already verified stem folder."""
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from tunemoves.core.arrangement import CLIPS, AudioAsset, AudioClip, SampleAnchor
from tunemoves.core.project import Project, Track, new_project, save_project
from tunemoves.platform.temporary import ordinary_directory
from .project import _cancel
from .stem_verify import StemVerification, verify_mix_stems


@dataclass(frozen=True)
class StemProjectPlan:
    verification: StemVerification
    start_sample: int
    tracks: tuple[tuple[str, str], ...]

    def to_dict(self):
        report = self.verification
        return {
            "source_folder": report.directory, "manifest_sha256": report.manifest_sha256,
            "source_project_id": report.project_id, "source_revision": report.project_revision,
            "source_start_sample": report.start_sample, "start_sample": self.start_sample,
            "sample_rate": report.sample_rate, "frames": report.frames, "section": report.section,
            "tracks": [{"name": name, "kind": kind} for name, kind in self.tracks],
            "excluded_reference": True, "excluded_master_delta": report.master_delta,
            "master_match_expected": not report.master_delta,
        }


@dataclass(frozen=True)
class SavedStemProject:
    path: Path
    project_id: str
    plan: StemProjectPlan

    def to_dict(self):
        return {**self.plan.to_dict(), "project": str(self.path), "project_id": self.project_id}


def plan_stem_project(folder, *, start_at_zero=False, cancelled=None):
    """Verify the original balance before deriving a non-mutating import preview."""
    if type(start_at_zero) is not bool:
        raise ValueError("Start at zero must be true or false.")
    report = verify_mix_stems(folder, cancelled=cancelled)
    if not report.within_one_lsb:
        raise ValueError("The stem mix differs by more than one PCM16 step; no editable project was prepared.")
    start = 0 if start_at_zero else report.start_sample
    if start + report.frames > 604800 * report.sample_rate:
        raise ValueError("The stem range exceeds seven days. For a shorter section, try starting at sample zero.")
    tracks = tuple((route.label.strip()[:512] or f"{route.kind.title()} {index}", route.kind)
                   for index, route in enumerate(report.routes, 1) if route.kind in {"track", "bus"})
    if not tracks:
        raise ValueError("The handoff has no editable track or bus contributions.")
    return StemProjectPlan(report, start, tracks)


def _score(plan: StemProjectPlan) -> Project:
    report = plan.verification
    folder = Path(report.directory)
    project = new_project(f"{folder.name} (editable stems)")
    project.sample_rate = report.sample_rate
    anchor = SampleAnchor(plan.start_sample, report.sample_rate)
    tick = project.tempo_map.to_tick(anchor.seconds)
    routes = (route for route in report.routes if route.kind in {"track", "bus"})
    for route, (label, _) in zip(routes, plan.tracks, strict=True):
        asset = AudioAsset(str(uuid4()), str(folder / route.file), route.sha256, report.sample_rate, 2,
                           report.frames, encoding="float32")
        clip = AudioClip(str(uuid4()), asset.id, tick, 0, asset.frames, label=label, sample_anchor=anchor)
        track = Track(label)
        track.metadata[CLIPS] = [clip.to_dict()]
        track.metadata["stem_handoff_route"] = {"kind": route.kind, "source_route_id": route.id}
        project.assets.append(asset.to_dict())
        project.tracks.append(track)
    # Record provenance separately from the editable routing. Never add a
    # copy of the master or its delta as a playable track.
    project.metadata["stem_handoff"] = {
        "manifest_sha256": report.manifest_sha256, "source_project_id": report.project_id,
        "source_revision": report.project_revision, "source_section": report.section,
        "source_start_sample": report.start_sample, "placed_start_sample": plan.start_sample,
        "master_reference_excluded": True, "master_delta_excluded": report.master_delta,
    }
    project.validate()
    return project


def save_stem_project(plan, destination, *, cancelled=None):
    """Recheck the selected handoff after review, then save a fresh score only."""
    destination = Path(destination).expanduser().absolute()
    if destination.suffix.lower() != ".json" or destination.exists() or destination.is_symlink():
        raise ValueError("Choose a new TuneMoves .json project file; existing files will not be overwritten.")
    if not ordinary_directory(destination.parent):
        raise ValueError("The new project requires an existing ordinary parent directory.")
    parent = destination.parent.lstat()
    parent_id = parent.st_dev, parent.st_ino
    folder = Path(plan.verification.directory)
    if destination.resolve().is_relative_to(folder.resolve()):
        raise ValueError("Save the project outside the verified handoff folder.")
    current = verify_mix_stems(folder, cancelled=cancelled)
    if current.manifest_sha256 != plan.verification.manifest_sha256 or not current.within_one_lsb:
        raise ValueError("The stem handoff changed after preview. Review it again before saving.")
    checked = replace(plan, verification=current)
    project = _score(checked)
    after = destination.parent.lstat()
    if not ordinary_directory(destination.parent) or (after.st_dev, after.st_ino) != parent_id:
        raise ValueError("The score destination parent changed during verification.")
    _cancel(cancelled)
    save_project(project, destination, overwrite=False)
    return SavedStemProject(destination, project.id, checked)
