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