import argparse
from pathlib import Path
import sys
from ginger.pipeline import run
from ginger.errors import EvalError, TypecheckError

def report_result(result) -> int:

    for event in result.unresolved_events:
        print(
            f"Unresolved failure: {event.failure_id.value}; "
            f"event: #{event.event_id}; "
            f"origin: {event.origin}; call: {event.call_id}",
            file=sys.stderr,
        )

    if result.missing_value_error is not None:
        print(result.missing_value_error, file=sys.stderr)
        return 1

    if result.contract_violation is not None:
        print(result.contract_violation, file=sys.stderr)
        event_id = result.contract_violation.event_id
        if event_id is not None:
            print(result.explain_failure(event_id), file=sys.stderr)
        return 1

    if result.value_contract_violation is not None:
        print(result.value_contract_violation, file=sys.stderr)
        return 1

    return int(result.terminal_failure_event_id is not None)


def main() -> int:
    parser = argparse.ArgumentParser(prog="ginger")
    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
    )

    run_parser = subparsers.add_parser(
        "run",
        help="Run a Ginger source file",
    )
    run_parser.add_argument("file", type=Path)

    args = parser.parse_args()

    if args.command == "run":

        path = args.file

        if not path.is_file() and path.parent == Path("."):
            path = Path(__file__).parent / "scripts" / path.name

        try:
            src = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            print(
                f"ginger: cannot decode UTF-8 source file {str(path)!r} "
                f"at byte offset {exc.start}: {exc.reason}",
                file=sys.stderr,
            )
            return 1
        except OSError as exc:
            print(f"ginger: {exc}", file=sys.stderr)
            return 1

        try:
            return report_result(run(src))
        except (SyntaxError, TypecheckError) as exc:
            print(f"ginger: {exc}", file=sys.stderr)
            return 1
        except EvalError as exc:
            print(f"ginger: {exc}", file=sys.stderr)
            if exc.causal_trace is not None:
                print(exc.causal_trace, file=sys.stderr)
            return 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())