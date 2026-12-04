"""Opt-in deployment gate using the real Bubblewrap binary."""

import os
from pathlib import Path
import subprocess

import pytest

from cws1937.policy_host import IsolatedPolicyHost
from test_kernel import example


WORKER = r"""
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    char namespace_path[64], namespace_id[128], request[4096];
    const char *namespaces[] = {"user", "pid", "net", "ipc", "mnt"};
    if (argc != 7) return 1;
    for (int i = 0; i < 5; i++) {
        snprintf(namespace_path, sizeof(namespace_path), "/proc/self/ns/%s", namespaces[i]);
        ssize_t size = readlink(namespace_path, namespace_id, sizeof(namespace_id) - 1);
        if (size < 0) return 2;
        namespace_id[size] = '\0';
        if (strcmp(namespace_id, argv[i + 1]) == 0) return 3;
    }
    if (access(argv[6], F_OK) == 0 || errno != ENOENT) return 4;
    if (fopen("/write-probe", "w") != NULL || errno != EROFS) return 5;
    size_t size = fread(request, 1, sizeof(request) - 1, stdin);
    request[size] = '\0';
    if (ferror(stdin) || !strstr(request, "\"nanjing\"") ||
        !strstr(request, "\"central\"") || strstr(request, "\"regional\"")) return 6;

    puts("{\"schema_version\":1,\"tick\":0,\"action\":{\"formation_id\":\"central\","
         "\"destination\":\"B\",\"kind\":\"move\",\"dispatch_delay\":1}}");
    return 0;
}
"""


def test_bubblewrap_deployment(tmp_path):
    if os.environ.get("CWS1937_BWRAP_SMOKE") != "1":
        pytest.skip("deployment smoke requires CWS1937_BWRAP_SMOKE=1 on the Bubblewrap host")

    rootfs = tmp_path / "rootfs"
    rootfs.mkdir()
    (rootfs / "proc").mkdir()
    (rootfs / "dev").mkdir()
    rootfs.joinpath("write-probe").touch()
    host_only = tmp_path / "host-only"
    host_only.touch()
    subprocess.run(
        ["cc", "-static", "-x", "c", "-o", str(rootfs / "worker"), "-"],
        input=WORKER, text=True, check=True, timeout=30,
    )
    namespaces = tuple(
        os.readlink(Path("/proc/self/ns") / name) for name in ("user", "pid", "net", "ipc", "mnt")
    )
    sim = example()
    host = IsolatedPolicyHost(sim, "nanjing", rootfs, ("/worker", *namespaces, str(host_only)))
    host.run()
    assert sim.state.events[-1].kind == "order_queued"
    assert sim.state.events[-1].actor_id == "nanjing"
    assert sim.state.pending_orders[0][2].formation_id == "central"
