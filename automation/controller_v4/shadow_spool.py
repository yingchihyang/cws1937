"""Replay two or three sanitized synthetic shadow cycles from a private spool."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import stat

from automation.local_control.telemetry import _read_snapshot

from .shadow_compare import compare_cycles

_ROOT_UID = 0


@contextmanager
def _private_directory(path):
    if not path.is_absolute() or path.anchor != "/" or ".." in path.parts or path == Path("/"):
        raise ValueError("expected absolute spool directory")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open("/", flags)
    uid = os.geteuid()
    try:
        for component in path.parts[1:]:
            parent = os.fstat(directory)
            writable = parent.st_mode & 0o022
            sticky_root = parent.st_uid == _ROOT_UID and parent.st_mode & stat.S_ISVTX
            if parent.st_uid not in (_ROOT_UID, uid) or (writable and not sticky_root):
                raise ValueError("unsafe spool ancestor")
            child = os.open(component, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        metadata = os.fstat(directory)
        if metadata.st_uid != uid or stat.S_IMODE(metadata.st_mode) != 0o700:
            raise ValueError("expected owner-only spool directory")
        yield directory
    finally:
        os.close(directory)


def _write_report(directory, output, data):
    temporary = ".shadow-" + secrets.token_hex(16)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    descriptor = os.open(temporary, flags, 0o600, dir_fd=directory)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, output, src_dir_fd=directory, dst_dir_fd=directory,
                follow_symlinks=False)
    finally:
        os.unlink(temporary, dir_fd=directory)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "shadow-spool: invalid arguments\n")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--synthetic", action="store_true", required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--cycle", action="append", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    names = [*args.cycle, args.output]
    if (len(names) not in (3, 4) or len(set(names)) != len(names)
            or any(not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}\.json", name)
                   for name in names)):
        parser.error("invalid spool filenames")

    try:
        with _private_directory(args.directory) as directory:
            cycles = [_read_snapshot(name, private=True, dir_fd=directory)
                      for name in args.cycle]
            report = compare_cycles(cycles)
            if any(cycle["expected"]["provenance"] != "synthetic"
                   or cycle["review_collection"]["provenance"] != "synthetic"
                   or any(export is not None and export["provenance"] != "synthetic"
                          for export in cycle["exports"].values())
                   for cycle in cycles):
                raise ValueError("expected synthetic provenance")
            _write_report(directory, args.output, json.dumps(report, sort_keys=True) + "\n")
    except (OSError, ValueError, RecursionError):
        parser.exit(2, "shadow-spool: invalid input or inaccessible spool\n")
    return 1 if report["status"] == "BLOCKED" else 3


if __name__ == "__main__":
    raise SystemExit(main())
