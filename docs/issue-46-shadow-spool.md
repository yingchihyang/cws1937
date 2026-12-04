# Issue #46 Stage B-0 shadow collector

[Review 6198350198](https://github.com/yingchihyang/cws1937/pull/47#pullrequestreview-6198350198)
requested injectable read contracts, a collection audit, host readiness and
coverage of the private file boundary. The
[source contract and readiness matrix](issue-46-shadow-contract.json)
identifies the repository's versioned bridges, source owners, expected
permissions, mappings and gaps. Installed v3.1 and phase2e raw formats,
export paths, effective scopes and live timestamps are still unknown.

## Offline verification

Run the Python 3.12 standard-library tests from the repository root.

```sh
PYTHONPATH=src python3.12 -B -m unittest discover -s tests -p 'test_controller_v4_shadow*.py'
```

To replay two or three sanitized synthetic Stage A cycles, set `spool`
to a private absolute directory and use simple JSON basenames.

```sh
python3.12 -B -m automation.controller_v4.shadow_spool --synthetic \
  --directory "$spool" --cycle first.json --cycle second.json --output report.json
```

The spool must be mode 0700 and belong to the effective user. Ancestors
must belong to root or that user and disallow group and other writes, with
an exception for root-owned sticky directories such as Linux `/tmp`. The
adapter opens every component without following symlinks. Files must be
owner-private regular files of at most 16 KiB. File operations use the
opened directory descriptor. The output is mode 0600 and atomically
created at an unused basename. Exit 3 indicates unknown, exit 1 indicates
blocked, and exit 2 indicates invalid arguments, malformed input or file
access failure.

`collect_cycles` accepts separate `CycleReader` and `AssertionReader`
interfaces. The spool uses `FixtureReader` for JSON observations alone.
Tests can use a separate in-process handoff with simulated pins to exercise
Stage A comparison. An unavailable source is null and an unavailable slot
leaves the series inconclusive. The collector issues no network requests,
does no database work and keeps no replay state. Run cooperating fixtures
with stable inputs. System ACLs and mount semantics require operator audit.

Report schema 3 retains the Stage A comparisons and adds requested slot
numbers, per-source audit data, counts of admitted sanitized records
(including partial LF03B events), canonical evidence digests, cutoff,
freshness budget and readback/replay pins where available. Hashes identify
the sanitized records. Source authentication remains `UNKNOWN`, and all
real-host readiness checks remain `not_run`, including for matched
simulations. A blocked or incomplete series has a `STOP` advisory. Within
one series a changed head or base on the same PR requires a new baseline,
and a repeated review or non-increasing cutoff is a conflict. Independently
supplied review history and later reads exercise replay and refetch checks.
The report carries `authorization: NONE`.

## Future approved operator procedure on pkrocky09a

All steps below remain `not_run`. Begin only after human merge of B-0,
separate B-1 owner approval and access over an independently approved secure
channel. Record the approval reference, approved installed SHA, permitted
role views, approved wall-time/CPU/RSS/disk/request limits, retention and
independent witness. Obtain absolute paths and exact unit names from that
approval. Installed source layout, unit names and a live read provider are
unverified. Pause if the supplied inventory is incomplete. Keep all command
output private.

1. In the approved shell, verify the host and effective account. The
   operator supplies `install_root`, `approved_sha`, `source_file`,
   `service_unit`, `timer_unit` and an already approved private parent
   directory in `audit_parent`. Repeat the path and ACL checks for each
   sanitized file and its ancestors. Walk every ancestor using the same
   `getfacl` check until reaching `/`. Compare named users, groups, default
   ACLs and mount policy against the approved account inventory before
   opening sources.

   ```sh
   hostname -s
   id
   test "$(hostname -s)" = pkrocky09a
   git -C "$install_root" rev-parse --verify HEAD
   test "$(git -C "$install_root" rev-parse --verify HEAD)" = "$approved_sha"
   namei -l -- "$source_file"
   findmnt -T "$source_file" -o TARGET,FSTYPE,OPTIONS
   path="$source_file"
   while :; do
     getfacl -p -- "$path" || break
     test "$path" != / || break
     path="$(dirname -- "$path")"
   done
   test -r "$source_file"
   systemctl show "$service_unit" -p User -p Group -p FragmentPath -p DropInPaths -p ActiveState -p MainPID
   systemctl show "$timer_unit" -p FragmentPath -p DropInPaths -p ActiveState -p Unit
   ```

   Use the approved account inventory to verify Developer and Reviewer
   access and report the Publisher boundary from sanitized owner audit
   evidence. Audit effective repository and installation scopes and
   Reviewer independence. Token content, environment values and raw service
   command lines stay outside the collection. Treat missing ACL or scope
   evidence as unknown.

2. Create private audit storage. `approved_manifest` is an independently
   supplied `sha256sum` manifest covering the approved installed files,
   sanitized input snapshots and stable unit files. Use absolute paths in
   the manifest and verify its own digest against the owner's pinned
   digest privately. For each new cycle, record and hash the frozen
   read-only exports at intake. Do not expect legitimately changing
   production data or timer ticks to have identical postflight hashes.

   ```sh
   umask 077
   audit="$(mktemp -d -- "$audit_parent/shadow.XXXXXXXX")"
   sha256sum -- "$approved_manifest" > "$audit/manifest.sha256"
   sha256sum -c -- "$approved_manifest" > "$audit/preflight.txt"
   ```

3. After the scope audit, the operator can verify repository evidence
   using only the separately approved read identity. Run the following in
   that identity's authorized shell. Pin `repository`, `pr`, `head`,
   `base_ref` (URL encoded), and `run_id` independently for each cycle.
   These reads are examples of the required surfaces. Capture only
   allowlisted fields, complete paginated results, receipt digests and UTC
   read times in private storage. Use the approved effective branch rules
   export when the protection endpoint is unavailable or incomplete.

   ```sh
   gh api --method GET "repos/$repository/pulls/$pr" --jq '{number,state,user_id:.user.id,head:.head.sha,base:.base.sha}'
   gh api --method GET --paginate "repos/$repository/pulls/$pr/files" --jq '.[] | {filename,status,previous_filename}'
   gh api --method GET --paginate "repos/$repository/pulls/$pr/reviews" --jq '.[] | {id,user_id:.user.id,commit_id,state,submitted_at}'
   gh api --method GET "repos/$repository/actions/runs/$run_id" --jq '{id,head_sha,status,conclusion,run_attempt}'
   gh api --method GET --paginate "repos/$repository/commits/$head/check-runs" --jq '.check_runs[] | {id,name,app_id:.app.id,head_sha,status,conclusion,completed_at}'
   gh api --method GET "repos/$repository/branches/$base_ref/protection" --jq '{required_status_checks,enforce_admins:.enforce_admins.enabled}'
   ```

   Use the matrix and [Stage A handoff procedure](issue-44-shadow-comparison.md#in-process-operator-integration)
   to bind both SHAs, run and check identity, formal review, source cutoffs,
   the actual v3.1 action and independent ledger/owner pins. Refetch after
   the reviewer readback. Record two or three distinct cycles and their
   verified readiness evidence. An installed live provider and any
   integration for authenticated comparisons belong to the separately
   approved B-1 execution. The B-0 spool command remains synthetic-only.

4. Record measured UTC and monotonic elapsed times, errors, request
   counts and resource usage where available. Stop for uncertainty about
   access, ambiguous or stale sources, a race, replay, divergence, exceeded
   budget, suspected secret exposure or production mutation. The disable
   drill is to stop standalone collection and discard the in-process
   handoff. Re-run the read-only account, configuration and hash checks.
   Withhold affected artifacts and privately record an abort reason.

   ```sh
   sha256sum -c -- "$audit/manifest.sha256"
   sha256sum -c -- "$approved_manifest" > "$audit/postflight.txt"
   cmp -- "$audit/preflight.txt" "$audit/postflight.txt"
   stat -c '%a %u %n' -- "$audit"
   ```

   When an independently reviewed sanitized report exists, hash it with
   `sha256sum -- "$sanitized_report"` and record the hash, independent
   witness, approval and remaining unknowns. Keep inputs and receipts in
   approved mode-0700 storage for up to seven days, subject to a shorter
   owner limit. Assign cleanup of approved audit artifacts to the operator.
   Share only the sanitized summary and approved hashes.

Exact-SHA hosted CI, independent formal re-review and human merge are
pending for this revision. Stage B-1 remains `not_run`.
