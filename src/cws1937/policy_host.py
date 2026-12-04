"""Opt-in Linux process host for untrusted policies."""

from dataclasses import dataclass
import json
from math import isfinite
import os
from pathlib import Path
from selectors import DefaultSelector, EVENT_READ
import signal
import subprocess
from tempfile import TemporaryFile
from time import monotonic

from .kernel import MAX_PROPOSAL_BYTES, Simulation, ValidationError


@dataclass(frozen=True)
class IsolatedPolicyHost:
    """Engine-owned actor binding and one sandboxed worker per observation."""

    simulation: Simulation
    actor: str
    rootfs: Path
    command: tuple[str, ...]
    bubblewrap: Path = Path("/usr/bin/bwrap")
    timeout: float = 5.0

    def __post_init__(self):
        rootfs = self.rootfs.resolve(strict=True)
        if rootfs == Path("/") or not rootfs.is_dir():
            raise ValueError("policy rootfs must be a dedicated runtime directory")
        if not self.bubblewrap.is_absolute():
            raise ValueError("bubblewrap path must be absolute")
        if not self.command or not self.command[0].startswith("/"):
            raise ValueError("policy executable must be an absolute sandbox path")
        if not isinstance(self.actor, str) or not self.actor.strip():
            raise ValueError("policy actor must be a non-empty string")
        if not isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("policy timeout must be finite and positive")
        object.__setattr__(self, "rootfs", rootfs)
        object.__setattr__(self, "command", tuple(self.command))

    def run(self) -> None:
        """Exchange one observation and submit a response for the bound actor."""
        request = self.simulation.policy_observation(self.actor)
        tick = json.loads(request)["observation"]["tick"]
        response = self._exchange(request)
        self.simulation.submit_policy_proposal(self.actor, response, observed_tick=tick)

    def _exchange(self, request: bytes) -> bytes:
        argv = [
            str(self.bubblewrap), "--unshare-all", "--unshare-user", "--die-with-parent",
            "--cap-drop", "ALL", "--clearenv", "--ro-bind", str(self.rootfs), "/",
            "--proc", "/proc", "--dev", "/dev", "--chdir", "/", "--", *self.command,
        ]
        # A regular input file avoids blocking on a worker that never reads.
        # Reopen it read-only via procfs before passing it across the boundary.
        with TemporaryFile() as observation:
            observation.write(request)
            observation.flush()
            with open(f"/proc/self/fd/{observation.fileno()}", "rb") as stdin:
                return self._run_worker(argv, stdin)

    def _run_worker(self, argv: list[str], stdin) -> bytes:
        deadline = monotonic() + self.timeout
        with subprocess.Popen(
            argv, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={}, cwd="/", close_fds=True, start_new_session=True,
        ) as process:
            try:
                response = bytearray()
                with DefaultSelector() as selector:
                    selector.register(process.stdout, EVENT_READ)
                    while True:
                        if not selector.select(max(0, deadline - monotonic())):
                            raise TimeoutError("isolated policy timed out")
                        chunk = os.read(process.stdout.fileno(), MAX_PROPOSAL_BYTES + 1 - len(response))
                        if not chunk:
                            break
                        response.extend(chunk)
                        if len(response) > MAX_PROPOSAL_BYTES:
                            raise ValidationError("isolated policy response exceeds byte limit")
                if process.wait(timeout=max(0, deadline - monotonic())) != 0:
                    raise ValidationError("isolated policy process failed")
                return bytes(response)
            except subprocess.TimeoutExpired as error:
                raise TimeoutError("isolated policy timed out") from error
            finally:
                # The namespace dies with its init process, including workers
                # that create their own process groups inside the sandbox.
                if process.returncode is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
