"""Bind offline roadmap bytes to pins supplied by a trusted local host."""

from dataclasses import dataclass
from hashlib import sha256
import json

from automation.local_control.telemetry import _unique_object

MAX_ROADMAP_BYTES = 131_072


@dataclass(frozen=True)
class RoadmapPins:
    plan_sha256: str
    roadmap_sha256: str


@dataclass(frozen=True)
class BoundRoadmap:
    plan_bytes: bytes
    roadmap_bytes: bytes
    pins: RoadmapPins


def approved_document(binding):
    if type(binding) is not BoundRoadmap or type(binding.pins) is not RoadmapPins:
        return None
    for data, digest in (
        (binding.plan_bytes, binding.pins.plan_sha256),
        (binding.roadmap_bytes, binding.pins.roadmap_sha256),
    ):
        if (type(data) is not bytes or len(data) > MAX_ROADMAP_BYTES
                or type(digest) is not str or sha256(data).hexdigest() != digest):
            return None
    try:
        binding.plan_bytes.decode("utf-8")
        document = json.loads(binding.roadmap_bytes.decode("utf-8"),
                              object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        return None
    if type(document) is dict and document.get("plan_sha256") == binding.pins.plan_sha256:
        return {key: value for key, value in document.items() if key != "plan_sha256"}
    return None


def _read_bounded(path):
    with path.open("rb") as stream:
        return stream.read(MAX_ROADMAP_BYTES + 1)


def load_committed_roadmap(checkout, pins=None):
    """Read fixed paths from a trusted checkout. The host independently verifies its commit."""
    if type(pins) is not RoadmapPins:
        return None
    try:
        binding = BoundRoadmap(
            _read_bounded(checkout / "docs" / "ROADMAP.md"),
            _read_bounded(checkout / "automation" / "roadmap.json"),
            pins,
        )
    except OSError:
        return None
    return binding if approved_document(binding) is not None else None
