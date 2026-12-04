"""Fixed fictional approvals used only by the synthetic CLI demonstration."""

from hashlib import sha256
import json

from .roadmap import BoundRoadmap, RoadmapPins


def fixture_roadmap():
    plan = b"Synthetic Controller v4 CLI fixture. No owner approval.\n"
    plan_hash = sha256(plan).hexdigest()
    roadmap = json.dumps({
        "schema_version": 1,
        "plan_sha256": plan_hash,
        "approved_milestones": ["fixture"],
        "issues": [{
            "issue": 9001,
            "milestone": "fixture",
            "body_sha256": sha256(b"Synthetic CLI issue\n").hexdigest(),
            "depends_on": [],
            "priority": 1,
            "max_attempts": 2,
            "max_revisions": 1,
        }],
    }, sort_keys=True).encode("utf-8")
    return BoundRoadmap(plan, roadmap, RoadmapPins(plan_hash, sha256(roadmap).hexdigest()))
