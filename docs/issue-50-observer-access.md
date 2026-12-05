# Issue #50 offline observer access design

## Decision and scope

Keep the owner's existing Tailscale management channel. In Option C, use
the separate [#49 evidence worker](issue-49-evidence-job.md) for scheduled
pull-based jobs and reserve a possible second SSH listener for supervised,
read-only inspection. The provisional observer design uses OpenSSH over
Tailscale on a dedicated port. The owner-reported management path is an
input to the design. Its implementation and current reachability are unknown.

| Mode | Authentication and boundary |
| --- | --- |
| OpenSSH over Tailscale | Tailnet policy controls network reachability. OpenSSH independently checks its host key, login identity and authorized key. A dedicated listener can enforce a fixed command. |
| Tailscale SSH | If enabled on a destination, Tailscale handles port 22 on its tailnet IP. Both network permission and a tailnet SSH rule are required. A `check` rule can prompt for reauthentication. OpenSSH key options and forced commands do not govern this listener. |
| ChatGPT Work remote environment | A separate client would need verified tailnet enrollment and owner authorization. A chat session, cloud container, or GitHub connector does not establish that capability. |

[Tailscale SSH behavior](https://tailscale.com/docs/features/tailscale-ssh)
· [Tailscale access control](https://tailscale.com/docs/features/access-control)
· [OpenSSH configuration](https://man.openbsd.org/sshd_config.5)

## Threat model and policy examples

The tailnet operator controls source membership and network policy. The host
operator controls the independent SSH key list, OS identity and evidence views.
A compromised observer device or key, broad inherited ACL, shared account,
writable wrapper or evidence path, stale session, and a forged report are
distinct failure modes. Treat repo text, job bodies, user-supplied SSH input
and collected evidence as untrusted. A compromised host administrator or
tailnet administrator is outside the protection of this listener.

The [before network example](../tests/fixtures/issue-50/tailnet.json),
[after network example](../tests/fixtures/issue-50/tailnet-after.json), and
[dedicated listener example](../tests/fixtures/issue-50/sshd_config) are
hand-authored synthetic fixtures. The IP addresses are documentation
addresses, and the identities, tags, port assignment and paths are examples.
They represent no observation of a real machine or historical scenario.
The #53 revocation canary keeps the original observer tag and destination
fixed and removes the observer ACL in the after fixture. It expects TCP
access to the observer port before revocation and denial afterward. The
owner's management port must stay allowed in both fixtures. The mock rejects
additional ACLs and policy constructs outside the literal fixture, including
grants and selectors that would require resolving effective membership.

For future tailnet verification, use Tailscale's policy validation and run the
cases against the *complete* effective policies before and after revocation, including all
existing ACLs and grants, group/posture membership, tag assignment and
ownership, advertised routes and other permitted destinations. Matching allow
rules accumulate. A denied test asserts the absence of an allow. Provision
any future observer client tag through an independently controlled enrollment
process and restrict who can assign it. Check host-side access from LAN and
other interfaces separately, including routed traffic to the listener.

## ForceCommand boundary

The sshd example is for a separate process with its own approved host key,
bound to the actual verified tailnet address if approved. OpenSSH invokes
the account's configured login shell with `-c` even for a forced command.
`PermitUserRC no` disables the user's SSH rc hook only. Shell startup,
system SSH hooks, inherited environment, and executable files need their
own checks. [OpenSSH ForceCommand](https://man.openbsd.org/sshd_config.5#ForceCommand) ·
[OpenSSH session implementation](https://github.com/openssh/openssh-portable/blob/master/session.c)

The provisional design pins a statically linked `dash` build as the account
shell at `/example-fixture/bin/dash`. The expected argument vector is
`["dash", "-c", "exec /example-fixture/bin/read-approved-snapshot"]`.
This is a noninteractive command invocation with no login-shell flag.
In dash, login mode reads `/etc/profile` and `.profile`, and interactive
startup can source `ENV`. Require zero startup file reads for the modeled
invocation. Audit any dormant profile files and their ancestors if present.
The synthetic inventory includes two read-only profiles to check their
permissions independently of the expected empty startup trace. Require the
system SSH rc hook to be absent in the audited execution context and audit
any pre-shell hooks of the chosen sshd build and platform.
[dash invocation and startup](https://manpages.debian.org/bookworm/dash/dash.1.en.html#Invocation)

Use the literal absolute path with the shell's `exec` builtin. Pin the
reader as a static native binary with no script interpreter, dynamic loader,
runtime plugins or module search. Before launch, require the effective
session environment to contain only approved account fields, a fixed
absolute `PATH` with protected entries, and inert SSH connection metadata
generated by sshd. No client environment is accepted. Check effective
`AcceptEnv`, `PermitUserEnvironment`, service environment, and any PAM,
login-class, or other platform-specific environment sources before the shell
starts. Exclude startup and loader hooks such as `ENV`, `BASH_ENV`, and
`LD_*`. A reader-side check alone runs too late to protect shell startup.

The future reader accepts a session request without a client command. It
rejects a present `SSH_ORIGINAL_COMMAND`, including an empty value, and
rejects extra arguments or unexpected environment. It ignores stdin and
opens only the fixed sanitized snapshot, with no client paths, subprocesses,
checkout execution or network calls. Require OS-enforced isolation for the
shell and reader before session startup, including a read-only approved
view, no access to Publisher secrets or production write paths, and no
inherited descriptors that bypass the filesystem boundary. The mock models
those permissions as inputs. Process isolation and the reader implementation
remain unverified.

The observer account must be unprivileged, own no service or publishing credentials, have no sudo
or privileged group memberships, and lack write access to the reader, evidence
sources, production services and Publisher paths. Record SHA-256 pins for
the actual shell and reader builds. Check that the binaries, approved
startup and environment dependencies, snapshot, authorized key file and
all parent directories are root-controlled. Audit effective mode bits,
supplementary groups, ACL entries and masks, symlink resolution and mounts
for replacement or write access, including the home and PATH directories.
Check for alternate login paths and other ways to read secrets or write through shared groups or
mounts. Restrict session duration at a trusted supervisor and use promptly
revocable, short-lived access. Any troubleshooting identity needs its own
approval, account, and policy. It is outside this example.

## Future owner preflight

The owner can inventory the existing host via their current access without
creating an account or changing configuration. The following commands are
for that future operator. Use local variables set from the approved inventory
and keep raw output private. Stop on unknown identity or scope. Use existing
authorized privileges for restricted reads and record unavailable checks as
unknown. Keep key material, credentials, raw unit contents and unredacted peer
inventory out of reports.

Run locally on the intended client for path and CLI availability. Ping is
an active connectivity check that requires the approved client and destination.

```sh
tailscale version
tailscale status
tailscale ping --c=1 "$approved_node"
tailscale ssh --help
```

From the owner's established host session, identify the host, effective user,
listening processes and installed service definitions. Correlate listeners
with owner-confirmed node settings and the owner path. A CLI help screen or
a listening socket alone cannot identify which server handled a connection.

```sh
hostnamectl --static
id
tailscale ip
ss -lntp
systemctl show "$owner_ssh_unit" "$tailscale_unit" -p Id -p ActiveState -p FragmentPath -p DropInPaths
systemctl list-timers --all --no-pager
git -C "$approved_checkout" rev-parse HEAD
```

For each identified OpenSSH listener, inspect its own config and effective
settings as the operator. Supply the actual source/destination tuple for
each account and check the owner and observer paths separately. Include
each config drop-in and service unit resolved from the inventory in pre/post
hash checks. Hash the separately exported candidate tailnet policy locally
and retain the policy revision and hash privately.

```sh
sshd -t -f "$listener_config"
sshd -T -f "$listener_config" -C "user=$checked_user,host=$client_name,addr=$client_ip,laddr=$listener_ip,lport=$listener_port"
getent passwd "$checked_user"
id "$checked_user"
sudo -n -l -U "$checked_user"
namei -l "$approved_path"
getfacl -p -- "$approved_path"
findmnt -T "$approved_path" -n -o TARGET,FSTYPE,OPTIONS
sha256sum -- "$listener_config" "$approved_unit_file" "$approved_policy_export"
journalctl -u "$listener_unit" --since "$start_utc" --until "$end_utc" --no-pager
```

Run the path checks on each approved parent, shell, reader, snapshot, evidence
mount, authorized key path and Publisher boundary. For the proposed listener
repeat on a staged copy and then on the effective configuration if later
activated. Creation of any listener, account, key authorization, Tailscale
enrollment/tag/ACL or firewall change needs separate owner approval.

## Future canaries, evidence and rollback

| Check | Expected outcome |
| --- | --- |
| Owner session and fresh owner reconnect | Both succeed by the established path before, during and after the change. |
| Authorized observer client and approved key | The fixed reader returns the approved redacted view. |
| Shell and reader entry | Verify the binary pins, actual argument vectors, effective startup environment and absence of startup reads with trusted observation on the staged build. |
| Same formerly allowed observer client, outsider, owner port from observer, other host or subnet | After revocation, the same observer client fails a fresh connection to the observer port. Check each other denied path separately. Confirm source revocation and key revocation separately, and verify termination of existing observer sessions. |
| Wrong Unix user or root | The dedicated listener denies login even with the observer key. |
| Observer sudo, privileged groups, Publisher access and writes | Owner-side audit confirms no privileges, credential access, or writable production paths. |
| PTY, client commands and arguments, environment requests, SFTP and agent, TCP, socket, X11 or tunnel forwarding | These requests cannot select a command, change the reader input, or open a forwarding channel. A command-free session returns only the approved view. |
| Lateral movement from the listener | No shell or client-directed file or network requests. Validate egress and filesystem isolation separately with the eventual reader. |

For a future change, record the existing endpoint and save the exact current
policy revision and relevant configs under owner control. Dry-run the complete
candidate policy and staged sshd config first. Open and verify an independent
owner control session, with an owner-controlled recovery path available.
Activate only approved additions, with the new network permission last.
Stop on an owner reconnect failure, unexpected permission or budget overrun.
Remove the new observer allow and check for policy drift before editing the
current revision. Disable only the dedicated listener, end observer sessions
and revoke that account's key and enrollment. Verify a fresh owner login,
the observer denial and post-rollback hashes. Reconcile concurrent policy
changes with the owner before restoring a prior revision. This sequencing
preserves the design boundary, but an operational rollback guarantee still
requires a witnessed recovery drill.

If a future Work environment can authenticate as the approved client, allow
one supervised snapshot request through the fixed reader. Otherwise the
owner retains interactive access. Scheduled collection stays within the
separately approved #49 manifest and reader boundary. Neither channel
interprets GitHub text as shell commands or uses Publisher credentials.
Keep raw artifacts in owner-controlled private storage (0700 directory and
0600 files). Share only a redacted envelope with the independent auditor,
including actor and channel, approved scope, UTC interval, relevant revisions,
source digests and canary results. Pin the owner authorization separately.
Provisional limits for review are one concurrent observer session, one
snapshot per session, a 60-second wall limit, a 256 KiB output limit and
seven-day private retention. CPU/memory enforcement, secret-free logging,
and deletion need confirmation before activation.
[GitHub Actions secure use](https://docs.github.com/en/actions/reference/security/secure-use)

## Verification and acceptance gaps

```sh
PYTHONPATH=src python3.12 -B -m unittest discover -s tests -p 'test_issue_50_access_canaries.py'
```

The Python 3.12 stdlib tests check literal fixture access tuples, embedded
cases and listener directives. Residual observer, alternate identity, group,
tag and wildcard ACLs and an additive grant are synthetic rejection cases.
These checks use a closed fixture model. Official Tailscale policy compilation,
effective membership and existing-session termination remain `not_run`.
[Tailscale policy syntax and tests](https://tailscale.com/docs/reference/syntax/policy-file#tests)

The ForceCommand canaries for issue #53 check a synthetic shell argument
vector, startup trace, effective path permissions, environment, symbolic
binary pins and reader permissions. The negative cases alter those claims
and expect rejection. The tests execute no shell or reader, inspect no live
paths, and use no artifact digests from a host.
[#53](https://github.com/yingchihyang/cws1937/issues/53) ·
[PR #54 review](https://github.com/yingchihyang/cws1937/pull/54#pullrequestreview-6202641979)

Effective sshd configuration, actual binary and account checks, reader
implementation, OS isolation, live negative canaries and rollback rehearsal
remain open. The offline result carries
`authorization: NONE`, `host_validation: not_run` and
`source_authentication: UNKNOWN`. Stage B-1 remains subject to [#48](https://github.com/yingchihyang/cws1937/issues/48).
Exact-SHA CI, independent review and owner-gated merge are pending.
