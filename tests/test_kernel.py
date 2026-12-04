from io import StringIO
import json
import os
import subprocess
import sys

import pytest

from cws1937 import (
    Action, AuthorityError, Edge, Formation, InvariantError, Simulation, State, ValidationError
)


def example():
    return Simulation(State(
        formations={
            "central": Formation("central", "nanjing", "A", 500),
            "regional": Formation("regional", "regional", "A", 400),
        },
        stocks={"A": 10, "B": 0, "C": 0},
        edges=(Edge("A", "B", 2, 5), Edge("B", "C", 1, 3)),
    ))


def test_reject_unauthorized_order():
    sim = example()
    with pytest.raises(AuthorityError):
        sim.submit(Action("nanjing", "regional", "B"))
    assert sim.state.formations["regional"].location == "A"


def test_delayed_order_and_visibility():
    sim = example()
    assert "regional" not in sim.observe("nanjing")["formations"]
    sim.submit(Action("nanjing", "central", "B", dispatch_delay=2))
    sim.advance()
    assert sim.state.formations["central"].location == "A"
    sim.advance()
    assert sim.state.formations["central"].location == "A"
    assert sim.observe("nanjing")["formations"]["central"]["movement"]["arrival_tick"] == 4
    sim.advance()
    assert sim.state.formations["central"].location == "A"
    sim.advance()
    assert sim.state.formations["central"].location == "B"
    assert sim.observe("nanjing")["formations"]["central"]["movement"] is None


def test_policy_gets_detached_observation_and_queues_delayed_order():
    sim = example()

    def decide(observation):
        assert set(observation) == {"tick", "formations"}
        assert set(observation["formations"]) == {"central"}
        observation["formations"]["central"]["troops"] = 0
        return Action("nanjing", "central", "B", dispatch_delay=2)

    sim.submit_policy_order("nanjing", decide)
    assert sim.state.formations["central"].troops == 500
    assert sim.state.pending_orders[0][0] == 2
    sim.advance()
    assert not sim.state.movements
    sim.advance()
    assert sim.state.movements[0].destination == "B"
    assert sim.state.formations["central"].location == "A"


@pytest.mark.parametrize("order", [
    Action("regional", "regional", "B"),
    Action("nanjing", "regional", "B"),
])
def test_policy_cannot_queue_orders_outside_its_authority(order):
    sim = example()
    before = sim.state.digest()
    with pytest.raises(AuthorityError):
        sim.submit_policy_order("nanjing", lambda observation: order)
    assert sim.state.digest() == before


def test_policy_can_abstain_and_invalid_result_is_rejected():
    sim = example()
    before = sim.state.digest()
    sim.submit_policy_order("nanjing", lambda observation: None)
    with pytest.raises(ValidationError, match="policy must return"):
        sim.submit_policy_order("nanjing", lambda observation: [])
    assert sim.state.digest() == before


def test_supply_latency_capacity_and_conservation():
    sim = example()
    sim.move_supply("A", "B", 5)
    assert sim.state.total_supply() == 10
    with pytest.raises(ValidationError):
        sim.move_supply("A", "B", 1)
    with pytest.raises(ValidationError):
        sim.move_supply("A", "C", 1)
    sim.advance()
    assert sim.state.stocks["B"] == 0
    sim.advance()
    assert sim.state.stocks["B"] == 5
    sim.move_supply("B", "C", 3)
    sim.advance()
    assert sim.state.stocks["C"] == 3
    assert sim.state.total_supply() == 10


def test_identical_input_replays_identically():
    a, b = example(), example()
    for sim in (a, b):
        sim.submit(Action("nanjing", "central", "B"))
        sim.move_supply("A", "B", 4)
        sim.advance()
        sim.advance()
    assert a.state.digest() == b.state.digest()
    assert a.state.events == b.state.events


def test_seeded_streams_replay_independently_of_other_streams():
    first = Simulation(State(), seed=42)
    replay = Simulation(State(), seed=42)
    other_seed = Simulation(State(), seed=43)

    geography_draws = [first.random_stream("geography").random() for _ in range(4)]
    policy_draws = [first.random_stream("policy").random() for _ in range(2)]

    replay_policy = replay.random_stream("policy")
    assert replay_policy.random() == policy_draws[0]
    assert [replay.random_stream("geography").random() for _ in range(4)] == geography_draws
    assert replay_policy.random() == policy_draws[1]
    assert geography_draws[0] != policy_draws[0]
    assert other_seed.random_stream("geography").random() != geography_draws[0]
    assert len(set(geography_draws)) == len(geography_draws)


def test_random_stream_input_validation():
    with pytest.raises(ValidationError, match="seed"):
        Simulation(State(), seed=None)
    with pytest.raises(ValidationError, match="name"):
        example().random_stream("")


def test_ledger_export_preserves_event_order_and_run_metadata():
    exports = []
    for stream_names in (("policy", "logistics"), ("logistics", "policy")):
        sim = Simulation(example().state, seed=42)
        for name in stream_names:
            sim.random_stream(name)
        sim.submit(Action("nanjing", "central", "B"))
        sim.move_supply("A", "B", 4)
        for _ in range(3):
            sim.advance()

        digest = sim.digest()
        destination = StringIO()
        sim.write_ledger(destination, run_id="fixture-run", scenario_id="synthetic")
        exports.append(destination.getvalue())
        assert sim.digest() == digest

    assert exports[0] == exports[1]
    ledger = json.loads(exports[0])
    assert ledger["schema_version"] == 3
    assert (ledger["run_id"], ledger["scenario_id"], ledger["tick"]) == ("fixture-run", "synthetic", 3)
    assert ledger["simulation_digest"] == digest
    events = ledger["events"]
    assert [(e["sequence"], e["tick"], e["event_type"]) for e in events] == [
        (0, 0, "order_queued"), (1, 0, "supply_dispatched"), (2, 1, "movement_started"),
        (3, 2, "supply_arrived"), (4, 3, "movement_arrived"),
    ]
    assert events[0] == {
        "sequence": 0, "tick": 0, "run_id": "fixture-run", "actor_id": "nanjing",
        "event_type": "order_queued", "source_or_rule_id": "command.dispatch.v1", "rng_stream": None,
        "inputs": {"actor": "nanjing", "formation_id": "central", "destination": "B",
                   "kind": "move", "dispatch_delay": 1},
        "outputs": {"order_sequence": 0, "execution_tick": 1},
    }
    assert events[3]["inputs"]["dispatch_sequence"] == events[1]["sequence"]
    assert events[4]["inputs"]["order_sequence"] == events[0]["outputs"]["order_sequence"]
    assert Simulation.from_checkpoint(ledger["checkpoint"]).digest() == digest


@pytest.mark.parametrize("run_id, scenario_id", [("", "synthetic"), ("fixture-run", " ")])
def test_ledger_requires_run_and_scenario_ids(run_id, scenario_id):
    destination = StringIO()
    with pytest.raises(ValidationError):
        example().write_ledger(destination, run_id=run_id, scenario_id=scenario_id)
    assert destination.getvalue() == ""


def test_invalid_inputs():
    with pytest.raises(ValidationError):
        Edge("A", "B", 0, 3)
    with pytest.raises(ValidationError):
        Action("nanjing", "central", "B", dispatch_delay=0)
    with pytest.raises(ValidationError):
        example().move_supply("A", "B", -1)


def test_orders_cannot_teleport_and_in_transit_order_is_rejected():
    sim = example()
    sim.submit(Action("nanjing", "central", "B"))
    sim.advance()
    assert sim.state.formations["central"].location == "A"
    assert len(sim.state.movements) == 1
    with pytest.raises(ValidationError):
        sim.submit(Action("nanjing", "central", "B"))
    sim.advance()
    assert sim.state.formations["central"].location == "A"
    sim.advance()
    assert sim.state.formations["central"].location == "B"
    assert not sim.state.movements
    assert [e.kind for e in sim.state.events if e.kind.startswith("movement_")] == [
        "movement_started", "movement_arrived"
    ]


def test_competing_orders_do_not_move_formation_twice():
    sim = example()
    sim.submit(Action("nanjing", "central", "B"))
    sim.submit(Action("nanjing", "central", "B"))
    sim.advance()
    assert len(sim.state.movements) == 1
    assert any(e.kind == "order_rejected" and e.outputs["reason"] == "already_in_transit"
               for e in sim.state.events)


def proposal(**action):
    return json.dumps({
        "schema_version": 1, "tick": 0,
        "action": {"formation_id": "central", "destination": "B", "kind": "move",
                   "dispatch_delay": 1, **action},
    }).encode()


def test_policy_protocol_round_trip_with_external_process():
    sim = example()
    worker = """
import json
import sys
request = json.load(sys.stdin)
observation = request["observation"]
assert set(observation) == {"tick", "formations"}
assert set(observation["formations"]) == {"central"}
observation["formations"]["central"]["troops"] = 0
print(json.dumps({"schema_version": request["schema_version"], "tick": observation["tick"],
                  "action": {"formation_id": "central", "destination": "B",
                             "kind": "move", "dispatch_delay": 2}}))
"""
    reply = subprocess.run([sys.executable, "-I", "-c", worker],
                           input=sim.policy_observation("nanjing"), capture_output=True,
                           check=True, timeout=5).stdout
    sim.submit_policy_proposal("nanjing", reply)
    assert sim.state.formations["central"].troops == 500
    assert sim.state.pending_orders[0][0] == 2
    sim.advance()
    with pytest.raises(ValidationError, match="stale"):
        sim.submit_policy_proposal("nanjing", reply)


@pytest.mark.parametrize("reply, error", [
    (proposal(formation_id="regional"), AuthorityError),
    (proposal(actor="regional"), ValidationError),
    (proposal(dispatch_delay=True), ValidationError),
    (proposal(dispatch_delay=1.5), ValidationError),
    (b'{"schema_version": 1, "schema_version": 1, "tick": 0, "action": null}', ValidationError),
    (b' ' * 4097, ValidationError),
    (b'\xff', ValidationError),
])
def test_untrusted_policy_cannot_bypass_proposal_validation(reply, error):
    sim = example()
    before = sim.digest()
    with pytest.raises(error):
        sim.submit_policy_proposal("nanjing", reply)
    assert sim.digest() == before


def test_trusted_callback_has_host_privileges_but_snapshots_are_detached():
    initial = example().state
    sim = Simulation(initial)
    initial.stocks["A"] = 0

    def trusted_callback(observation):
        sim.state.stocks["A"] = 0
        # A captured engine reference still permits other privileged operations.
        sim.move_supply("A", "B", 3)
        return None

    sim.submit_policy_order("nanjing", trusted_callback)
    assert sim.state.stocks["A"] == 7
    snapshot = sim.state
    snapshot.events[0].inputs["amount"] = 0
    assert sim.state.events[0].inputs["amount"] == 3


def test_checkpoint_continues_rng_gaussian_cache_and_scheduler():
    sim = Simulation(example().state, seed=13)
    sim.submit(Action("nanjing", "central", "B"))
    sim.move_supply("A", "B", 4)
    latest = sim.random_stream("policy")
    before_draw = sim.digest()
    latest.gauss(0, 1)
    assert sim.digest() != before_draw
    sim.random_stream("logistics").getrandbits(31)
    resumed = Simulation.from_checkpoint(json.loads(json.dumps(sim.checkpoint())))
    assert resumed.digest() == sim.digest()
    for run in (sim, resumed):
        with pytest.raises(ValidationError, match="capacity"):
            run.move_supply("A", "B", 2)
        run.advance()
        run.move_supply("A", "B", 2)
        run.advance()
        run.advance()
        run.submit(Action("nanjing", "central", "C"))
        assert run.state.pending_orders[0][1] == 1
    assert resumed.random_stream("policy").gauss(0, 1) == latest.gauss(0, 1)
    assert resumed.random_stream("logistics").random() == sim.random_stream("logistics").random()
    assert resumed.random_stream("new").random() == sim.random_stream("new").random()
    assert resumed.digest() == sim.digest()


@pytest.mark.parametrize("operation", [
    lambda sim: sim.submit(Action("nanjing", "central", "B")),
    lambda sim: sim.move_supply("A", "B", 1),
    lambda sim: sim.advance(),
])
def test_failed_invariant_check_rolls_back_whole_transition(monkeypatch, operation):
    sim = example()
    before = sim.digest()
    with monkeypatch.context() as patch:
        def fail_commit(state):
            raise InvariantError("injected commit failure")

        patch.setattr(State, "verify", fail_commit)
        with pytest.raises(InvariantError, match="injected"):
            operation(sim)
    assert sim.digest() == before
    operation(sim)
    assert sim.digest() != before


def test_arrivals_precede_due_orders_and_orders_use_sequence():
    initial = example().state
    initial.edges += (Edge("A", "C", 1, 2),)
    sim = Simulation(initial)
    sim.move_supply("A", "B", 2)
    sim.submit(Action("nanjing", "central", "B"))
    sim.submit(Action("nanjing", "central", "C", dispatch_delay=3))
    sim.submit(Action("nanjing", "central", "C", dispatch_delay=3))
    sim.advance()
    sim.move_supply("A", "B", 3)
    sim.advance()
    sim.advance()
    assert [(e.kind, e.outputs.get("reason")) for e in sim.state.events if e.tick == 3] == [
        ("supply_arrived", None), ("movement_arrived", None),
        ("movement_started", None), ("order_rejected", "already_in_transit"),
    ]
    assert sim.state.movements[0].source == "B"
    assert sim.state.movements[0].order_sequence == 1


def test_atomic_ledger_and_replay(tmp_path, monkeypatch):
    sim = example()
    initial = sim.checkpoint()
    sim.submit(Action("nanjing", "central", "B", dispatch_delay=2))
    sim.move_supply("A", "B", 2)
    sim.advance()
    sim.random_stream("policy").random()
    sim.move_supply("A", "B", 4)
    sim.advance()
    sim.advance()
    destination = tmp_path / "ledger.json"
    provenance = [{"input_id": "map", "version": "fixture-1", "source_id": "synthetic-fixture",
                   "provenance_class": "assumed", "confidence": None, "method": "test fixture"}]
    metadata = dict(run_id="run", scenario_id="fixture", scenario_inputs=provenance)
    trusted_digest = sim.save_ledger(destination, **metadata)
    original = destination.read_bytes()
    ledger = json.loads(original)
    assert ledger["scenario_inputs"] == provenance
    assert Simulation.replay_ledger(
        initial, ledger, expected_ledger_digest=trusted_digest,
    ).digest() == sim.digest()

    with monkeypatch.context() as patch:
        def fail_replace(source, target):
            raise OSError("injected publication failure")

        patch.setattr("cws1937.kernel.os.replace", fail_replace)
        with pytest.raises(OSError, match="publication"):
            sim.save_ledger(destination, **metadata)
    assert destination.read_bytes() == original
    assert list(tmp_path.iterdir()) == [destination]

    ledger["events"][0]["outputs"]["execution_tick"] = 99
    refresh_ledger_digest(ledger)
    with pytest.raises(ValidationError, match="ledger does not match"):
        Simulation.replay_ledger(initial, ledger)

    ledger = json.loads(original)
    initial["state"]["stocks"]["A"] += 1
    with pytest.raises(ValidationError, match="initial checkpoint digest"):
        Simulation.replay_ledger(initial, ledger)


def export_ledger(sim, **kwargs):
    output = StringIO()
    sim.write_ledger(output, run_id="run", scenario_id="fixture", **kwargs)
    return json.loads(output.getvalue())


def refresh_ledger_digest(ledger):
    from cws1937.kernel import _digest

    ledger.pop("ledger_digest")
    ledger["ledger_digest"] = _digest(ledger)


def test_replay_rejects_same_word_count_rng_tampering():
    sim = example()
    initial = sim.checkpoint()
    sim.random_stream("policy").getrandbits(15)
    ledger = export_ledger(sim)
    trusted_digest = ledger["ledger_digest"]
    assert Simulation.replay_ledger(
        initial, ledger, expected_ledger_digest=trusted_digest,
    ).digest() == sim.digest()

    operation = ledger["rng_operations"][1]
    assert operation[:3] == ["policy", "getrandbits", [15]]
    operation[2][0] = 16
    with pytest.raises(ValidationError, match="ledger checksum mismatch"):
        Simulation.replay_ledger(initial, ledger)

    # A rewritten checksum restores internal consistency. Both draw sizes
    # consume the same MT19937 word and leave identical simulation state.
    refresh_ledger_digest(ledger)
    assert Simulation.replay_ledger(initial, ledger).digest() == sim.digest()
    with pytest.raises(ValidationError, match="trusted digest"):
        Simulation.replay_ledger(initial, ledger, expected_ledger_digest=trusted_digest)


@pytest.mark.parametrize("tamper", ["delete", "reorder", "inject", "gaussian", "checkpoint"])
def test_replay_rejects_tampered_rng_history(tamper):
    from cws1937.kernel import _digest

    sim = example()
    initial = sim.checkpoint()
    stream = sim.random_stream("policy")
    stream.gauss()
    stream.getrandbits(15)
    stream.gauss()  # consumes the cache, even though no MT19937 words are drawn
    ledger = export_ledger(sim)
    assert Simulation.replay_ledger(initial, ledger).digest() == sim.digest()
    operations = ledger["rng_operations"]
    if tamper == "delete":
        del operations[2]
    elif tamper == "reorder":
        operations[1], operations[2] = operations[2], operations[1]
    elif tamper == "inject":
        operations.append(["policy", "random", [], 0, None])
    elif tamper == "gaussian":
        operations.pop()
    elif tamper == "checkpoint":
        ledger["checkpoint"]["rng"]["streams"]["policy"][1][-1] += 1
        ledger["simulation_digest"] = _digest(ledger["checkpoint"])
    refresh_ledger_digest(ledger)
    with pytest.raises(ValidationError, match="RNG"):
        Simulation.replay_ledger(initial, ledger)


def test_rng_resume_tracks_distribution_draws_and_stream_creation():
    from random import Random

    sim = example()
    sim.random_stream("policy").gauss()
    initial = sim.checkpoint()
    resumed = Simulation.from_checkpoint(initial)
    stream = resumed.random_stream("policy")
    reference = Random()
    reference.setstate(stream.getstate())
    assert stream.sample(range(100), 8) == reference.sample(range(100), 8)
    assert stream.getrandbits(4100) == reference.getrandbits(4100)
    assert stream.gauss(3, 5) == reference.gauss(3, 5)
    resumed.random_stream("unused")
    assert Simulation.replay_ledger(initial, export_ledger(resumed)).digest() == resumed.digest()
    for mutation in ("seed", "setstate", "gauss_next"):
        assert not hasattr(stream, mutation)


def test_concurrent_draws_and_ledger_exports_are_consistent():
    from concurrent.futures import ThreadPoolExecutor

    sim = example()
    initial = sim.checkpoint()
    stream = sim.random_stream("policy")
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = []
        for _ in range(20):
            futures.append(pool.submit(stream.sample, range(1000), 40))
            futures.append(pool.submit(export_ledger, sim))
        ledgers = [future.result() for future in futures[1::2]]
    for ledger in ledgers:
        assert Simulation.replay_ledger(initial, ledger).digest() == ledger["simulation_digest"]
    assert Simulation.replay_ledger(initial, export_ledger(sim)).digest() == sim.digest()


@pytest.mark.parametrize("change", [
    {"method": None}, {"input_id": " "}, {"provenance_class": "unknown"},
    {"confidence": True}, {"confidence": float("inf")}, {"confidence": 1.1},
    {"provenance_class": "primary"}, {"unit": "troops"}, {"value": 0},
    {"unknown_field": 1},
])
def test_malformed_provenance_rejected_on_export_and_replay(change):
    sim = example()
    initial = sim.checkpoint()
    record = dict(input_id="map", version="1", source_id="fixture", provenance_class="assumed",
                  confidence=None, method="synthetic fixture")
    ledger = export_ledger(sim, scenario_inputs=[record])
    bad_record = {**record, **change}
    with pytest.raises(ValidationError):
        export_ledger(sim, scenario_inputs=[bad_record])
    ledger["scenario_inputs"] = [bad_record]
    with pytest.raises(ValidationError):
        Simulation.replay_ledger(initial, ledger)


def test_historical_numerical_provenance_and_version():
    sim = example()
    initial = sim.checkpoint()
    record = dict(input_id="strength", version="1", source_id="fixture", provenance_class="primary",
                  source_locator="folio 10", confidence=0.5, method="transcription", unit="people",
                  entity_id="central", basis="observed", valid_from="1937-01-01",
                  valid_to="1937-01-31", lower=10, upper=15)
    ledger = export_ledger(sim, scenario_inputs=[record])
    assert Simulation.replay_ledger(initial, ledger).digest() == sim.digest()
    for change in ({"valid_to": "1937-02-31"}, {"valid_to": "1936-12-31"}, {"lower": 20}):
        with pytest.raises(ValidationError):
            export_ledger(sim, scenario_inputs=[{**record, **change}])
    with pytest.raises(ValidationError, match="duplicate"):
        export_ledger(sim, scenario_inputs=[record, record])
    del ledger["scenario_provenance_version"]
    with pytest.raises(ValidationError, match="provenance version"):
        Simulation.replay_ledger(initial, ledger)


def test_isolated_host_binds_actor_and_launches_with_minimal_mounts(tmp_path, monkeypatch):
    from cws1937.policy_host import IsolatedPolicyHost

    sim = example()
    host = IsolatedPolicyHost(sim, "nanjing", tmp_path, ("/worker",))

    def worker(argv, stdin):
        assert argv[0] == "/usr/bin/bwrap"
        assert {"--unshare-all", "--unshare-user", "--die-with-parent", "--clearenv"} <= set(argv)
        assert argv[argv.index("--ro-bind") + 1:argv.index("--ro-bind") + 3] == [str(tmp_path), "/"]
        assert argv[-2:] == ["--", "/worker"]
        request = json.load(stdin)
        assert request["actor_id"] == "nanjing"
        assert set(request["observation"]["formations"]) == {"central"}
        return json.dumps({"schema_version": 1, "tick": 0, "action": {
            "formation_id": "central", "destination": "B", "kind": "move", "dispatch_delay": 1,
        }}).encode()

    monkeypatch.setattr(IsolatedPolicyHost, "_run_worker", lambda self, *args: worker(*args))
    host.run()
    assert sim.state.events[-1].actor_id == "nanjing"


def test_isolated_host_rejects_reply_claiming_new_tick(tmp_path, monkeypatch):
    from cws1937.policy_host import IsolatedPolicyHost

    sim = example()
    host = IsolatedPolicyHost(sim, "nanjing", tmp_path, ("/worker",))

    def exchange(self, request):
        assert json.loads(request)["observation"]["tick"] == 0
        sim.advance()
        return b'{"schema_version":1,"tick":1,"action":null}'

    monkeypatch.setattr(IsolatedPolicyHost, "_exchange", exchange)
    with pytest.raises(ValidationError, match="stale"):
        host.run()


@pytest.mark.parametrize("behavior, error", [
    ("print('x' * 4097)", ValidationError),
    ("raise SystemExit(3)", ValidationError),
    ("import time; time.sleep(10)", TimeoutError),
])
def test_isolated_host_worker_failures(tmp_path, behavior, error):

    from cws1937.policy_host import IsolatedPolicyHost

    sim = example()
    host = IsolatedPolicyHost(sim, "nanjing", tmp_path, ("/worker",), timeout=0.5)
    with open(os.devnull, "rb") as stdin:
        with pytest.raises(error):
            host._run_worker([sys.executable, "-c", behavior], stdin)
    assert not sim.state.events
