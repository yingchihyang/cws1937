"""Command line for the offline task ledger."""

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
    enqueue.add_argument('--depends-on', dest='dependencies', action='append', default=[])
    enqueue.add_argument('--priority', type=int, default=0)

    next_task = commands.add_parser('next', help='claim the next ready task')

    transition = commands.add_parser('transition')
    transition.add_argument('task_id')
    transition.add_argument('target')
    transition.add_argument('--expected-version', required=True, type=int)
    transition.add_argument('--head-sha')
    transition.add_argument('--request-sync', action='store_true')

    for command in (enqueue, next_task, transition):
        command.add_argument('--operation-key', required=True)
        command.add_argument('--actor', required=True)

    status = commands.add_parser('status')
    status.add_argument('task_id', nargs='?')
    status.add_argument('--json', action='store_true', required=True)

    outbox = commands.add_parser('outbox')
    outbox.add_argument('--json', action='store_true', required=True)
    outbox.add_argument('--after', type=int, default=0)
    outbox.add_argument('--limit', type=int, default=100)

    args = vars(parser.parse_args())
    ledger = Ledger(args.pop('db'))
    command = args.pop('command')
    try:
        if command == 'status':
            task_id = args['task_id']
            result = asdict(ledger.get(task_id)) if task_id else ledger.status()
        elif command == 'next':
            result = ledger.claim_next(**args)
        elif command == 'outbox':
            args.pop('json')
            result = ledger.outbox(**args)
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
