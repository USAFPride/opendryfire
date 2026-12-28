"""Development-only synthetic generic session exercise; writes no records."""
from __future__ import annotations
import argparse
from opendryfire.generic_session import GenericSession

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rounds', type=int, default=2)
    parser.add_argument('--events-per-round', type=int, default=3)
    args = parser.parse_args()
    if args.rounds < 1 or args.events_per_round < 0:
        parser.error('rounds must be positive and events-per-round nonnegative')
    now = [0.0]
    session = GenericSession('Neutral synthetic exercise', 1.0, 0.5, lambda: now[0])
    session.start()
    for round_index in range(args.rounds):
        for _ in range(args.events_per_round):
            session.add_event()
        if round_index + 1 < args.rounds:
            now[0] += 1.0
            session.tick()
            now[0] += 0.5
            session.tick()
    now[0] += 0.5
    record = session.stop()
    print(f'{len(record.rounds)} synthetic rounds, {record.event_count} synthetic events')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
