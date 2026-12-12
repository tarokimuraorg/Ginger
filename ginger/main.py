from pathlib import Path
import sys
from ginger.pipeline import run


def report_result(result) -> int:
    for event in result.unresolved_events:
        print(f"Unresolved failure: {event.failure_id.value}; event: #{event.event_id}; "
              f"origin: {event.origin}; call: {event.call_id}", file=sys.stderr)
    if result.missing_value_error is not None:
        print(result.missing_value_error, file=sys.stderr)
        return 1

    if result.contract_violation is not None:
        print(result.contract_violation, file=sys.stderr)
        return 1
    if result.value_contract_violation is not None:
        print(result.value_contract_violation, file=sys.stderr)
        return 1
    return int(result.terminal_failure_event_id is not None)


def main() -> int:
    root = Path(__file__).parent
    scene_id = 3
    src = (root / f"scripts/Scene_{scene_id}.ginger").read_text(encoding="utf-8")
    return report_result(run(src))


if __name__ == "__main__":
    raise SystemExit(main())
