"""G1 bounded execution and reproducibility checks for the uncalibrated kernel.

Runs only an explicitly bounded sequence of daily advances with no newly
submitted actions. Pre-existing pending work inside the supplied State may run.
Additional action transcripts and configured submodels need a separate contract.
"""
from __future__ import annotations

from dataclasses import asdict

from .kernel import Simulation, State
from .manifest import ManifestError, assert_replay_match, canonical_bytes, make_manifest, sha256


def run_daily_replay(
    *, initial: State, days: int, revision: str, seed: int,
    inputs: dict[str, bytes], profiles: dict[str, dict],
) -> dict:
    """Execute the actual engine and fingerprint its resulting events.

    Input bytes and profiles must describe the run; this function does not
    interpret scenario files. Only the provided State, seed and days are used.
    Refuse to imply that profile settings changed engine behavior. The caller's
    attachment bytes are not bound to execution and are marked unverified.
    """
    if type(initial) is not State:
        raise ManifestError("initial state must be State")
    if type(days) is not int or not 0 <= days <= 366:
        raise ManifestError("days must be an integer in [0,366]")
    if any(key != "reporting" for key in profiles):
        raise ManifestError("profile mechanics are not integrated; reporting only")
    if "run_plan" in inputs:
        raise ManifestError("reserved input name run_plan")
    sim = Simulation(initial, seed=seed)
    initial_digest = sim.digest()
    for _ in range(days):
        sim.advance()
    final = sim.state
    event_digest = sha256(canonical_bytes([asdict(event) for event in final.events]))
    return make_manifest(
        revision=revision, seed=seed,
        inputs={**inputs, "run_plan": canonical_bytes({"type": "daily_advance_v1", "days": days})},
        profiles=profiles,
        initial_state_digest=initial_digest,
        final_state_digest=sim.digest(),
        event_digest=event_digest,
    )


def compare_daily_replays(**kwargs) -> tuple[dict, dict]:
    """Independently execute twice and demand identical complete result hashes."""
    first = run_daily_replay(**kwargs)
    second = run_daily_replay(**kwargs)
    assert_replay_match(first, second)
    return first, second
