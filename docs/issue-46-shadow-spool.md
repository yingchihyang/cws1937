# Issue #46 synthetic shadow spool

This Stage B-0 slice exercises the private file boundary around the existing
[Stage A comparator](issue-44-shadow-comparison.md). It uses the same version
1 cycle documents and emits the same version 2 comparison report. The test
fixtures reuse authored LF03B and v4 observations with fictional identities,
SHAs, dates and decisions. They support software verification only.

## Local verification

Run the Python 3.12 standard-library tests from the repository root.

```sh
PYTHONPATH=src python3.12 -B -m unittest discover -s tests -p test_controller_v4_shadow_spool.py
```

For manual replay, put two or three previously sanitized synthetic Stage A
cycle files in a private local directory. Use simple JSON basenames and
choose an unused output name.

```sh
python3.12 -B -m automation.controller_v4.shadow_spool --synthetic \
  --directory "$spool" --cycle first.json --cycle second.json --output report.json
```

Set `spool` to an absolute path. The directory must have mode 0700 and
belong to the effective user. Ancestors must belong to root or that user and
must disallow group and other writes, with an exception for root-owned
sticky directories such as a standard Linux `/tmp`. The process opens each
directory component without following symlinks and uses the resulting directory
descriptor for all cycle and report operations. Inputs must be owner-private
regular files of at most 16 KiB. Keep inputs stable during replay and use a
local filesystem with trusted mounts and private access. Before using a
service account in a future approved integration, audit effective account,
directory ownership and access, filesystem and mount policy, and ACLs separately.

The adapter rejects provenance other than `synthetic` and uses no in-process
attestation. The only output is a private report, created atomically at mode
0600. A pre-existing destination, including a symlink, causes failure. Exit
3 indicates an inconclusive report, exit 1 indicates a blocked report, and
exit 2 indicates invalid arguments, malformed input or file access failure.
Reports carry `authorization: NONE` and `host_validation: not_run`. Only
admit sanitized inputs. A synthetic label is a fixture declaration, and the
adapter cannot establish that the entered identifiers are fictional or that
the files contain no secrets. Keep reports within the private directory.
Disable the adapter by ceasing standalone invocations.

## Remaining acceptance

- Inventory and authenticate the exact live source contracts, account scopes,
  owner roadmap pin, event identities, ledger, replay history and watermarks.
- Implement authenticated read providers and their handoff. Verify actual
  actions, freshness, permissions, cross-cycle conflicts and races. The
  private spool exercises inconclusive and drifted input, with matched
  attested synthetic actions covered by existing Stage A tests.
- Complete the authorized operator runbook, including host and installed
  revision checks, preflight and postflight hashes, ACLs, retention, resource
  thresholds, independent audit and abort and rollback drills.
- Obtain exact-SHA hosted CI, independent formal review and human merge for
  B-0. Stage B-1 on `pkrocky09a` remains `not_run` and requires separate owner
  approval and a secure channel before collecting two or three real cycles.
