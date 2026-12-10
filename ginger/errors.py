from dataclasses import dataclass

@dataclass
class TypecheckError(Exception):
    message: str
    def __str__(self) -> str:
        return self.message

@dataclass
class EvalError(Exception):
    message: str
    # Optional runtime evidence; the original error text and type stay unchanged.
    causal_trace: str | None = None

    def __str__(self) -> str:
        return self.message

class MissingValueError(EvalError):
    def __init__(self, event, use_pos):
        self.cause_event_id = event.event_id
        self.cause_pos = event.source_pos
        self.use_pos = use_pos
        super().__init__(
            f"MissingValueError at {use_pos}: {event.failure_id.value} "
            f"(event #{event.event_id} at {event.source_pos})")
