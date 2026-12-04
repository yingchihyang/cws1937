"""Command line for explicit, version-checked task transitions."""

import argparse
from dataclasses import asdict
import json
import sqlite3

from . import Ledger, LedgerError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True, help='local SQLite database path')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('init')

    enqueue = commands.add_parser('enqueue')
    enqueue.add_argument('task_id')
    enqueue.add_argument('scope')
    enqueue.add_argument('--max-revisions', type=int, default=3)

    transition = commands.add_parser('transition')
    transition.add_argument('task_id')
    transition.add_argument('target')
    transition.add_argument('--expected-version', required=True, type=int)
    transition.add_argument('--head-sha')

    for command in (enqueue, transition):
        command.add_argument('--operation-key', required=True)
        command.add_argument('--actor', required=True)

    status = commands.add_parser('status')
    status.add_argument('task_id')
    status.add_argument('--json', action='store_true', required=True)

    args = vars(parser.parse_args())
    ledger = Ledger(args.pop('db'))
    command = args.pop('command')
    try:
        if command == 'status':
            result = asdict(ledger.get(args['task_id']))
        elif command == 'init':
            ledger.init()
            return
        else:
            result = {'event_version': getattr(ledger, command)(**args)}
    except (LedgerError, sqlite3.Error, OSError) as exc:
        parser.exit(1, f'{exc}\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
