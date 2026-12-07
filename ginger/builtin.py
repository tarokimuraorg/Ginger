from typing import Callable, Dict, Any, Literal, Tuple
from .string_value import STRING_MAX_LENGTH
from .numeric import float_value_error, INT_MIN, INT_MAX
from .core.failure_spec import FailureId, FailureSet, EMPTY_FAILURES, failures, union_failures
from .runtime.failures import RaisedFailure

# Managed implementation contracts, specialized after concrete impl dispatch.
# Custom builtin sigs remain trusted declarations; this is not Python effect inference.
INT_ARITHMETIC_FAILURES = {
    f"core.int.{name}": failures(FailureId.IntegerOverflow)
    for name in ("add", "sub", "mul")
}


FLOAT_ARITHMETIC_FAILURES = {
    f"core.float.{name}": (failures(FailureId.FloatOverflow, FailureId.FloatUnderflow)
                            if name in ("mul", "div") else failures(FailureId.FloatOverflow))
    for name in ("add", "sub", "mul", "div")
}


MANAGED_FAILURES = {
    **INT_ARITHMETIC_FAILURES,
    **FLOAT_ARITHMETIC_FAILURES,
    "core.string.add": failures(FailureId.StringOverflow),
}


def builtin_failure_contract(declared: FailureSet, implementation: str | None,
                             *, direct_builtin: bool) -> FailureSet:
    """Shared static/runtime contract, excluding argument evaluation.

    Direct builtin aliases retain their own sig contract; only capability-based
    dispatch adds the managed implementation's specialized arithmetic contract.
    """
    if direct_builtin:
        return declared
    return union_failures(declared, MANAGED_FAILURES.get(implementation, EMPTY_FAILURES))


def string_add(left: str, right: str) -> str:
    if len(left) + len(right) > STRING_MAX_LENGTH:
        raise RaisedFailure(FailureId.StringOverflow)
    return left + right


def checked_int_result(result: int) -> int:
    if not INT_MIN <= result <= INT_MAX:
        raise RaisedFailure(FailureId.IntegerOverflow)
    return result

def checked_float_result(result: float, *, exact_zero: bool = True) -> float:
    # Operands have passed the value boundary. Each operation supplies its
    # exact zero condition for mul/div; add/sub cannot lose nonzero to zero.
    error = float_value_error(result)
    if error == "non_finite":
        raise RaisedFailure(FailureId.FloatOverflow)
    if result == 0.0 and not exact_zero:
        raise RaisedFailure(FailureId.FloatUnderflow)
    return result


def float_div(a: float, b: float) -> float:
    # This is the builtin's declared failure, not a host-exception translation.
    if b == 0.0:
        raise RaisedFailure(FailureId.DivideByZero)
    return checked_float_result(a / b, exact_zero=a == 0.0)


# いまのランタイム値（必要なら ginger/eval.py 側の Value と合わせる）
Value = Any
BuiltinFn = Callable[..., Value]

# Ordering の最小表現（型タグ付き）
OrderingTag = Literal["Left", "Flat", "Right"]
OrderingValue = Tuple[str, OrderingTag]     # ("Ordering", tag)

def ordering(tag: OrderingTag) -> OrderingValue:
    return ("Ordering", tag)

def _cmp_result(a, b):
    # Numeric implementations share value comparison, not Ginger type inference.
    return ordering("Left") if a > b else ordering("Flat") if a == b else ordering("Right")


BUILTINS: Dict[str, BuiltinFn] = {

    "core.string.add": string_add,
    "core.int.add":   lambda a, b: checked_int_result(a + b),
    "core.float.add": lambda a, b: checked_float_result(a + b),

    "core.int.sub":   lambda a, b: checked_int_result(a - b),
    "core.float.sub": lambda a, b: checked_float_result(a - b),

    "core.int.mul":   lambda a, b: checked_int_result(a * b),
    "core.float.mul": lambda a, b: checked_float_result(a * b, exact_zero=a == 0.0 or b == 0.0),

    "core.float.div": float_div,

    "core.int.neg": lambda a: -a,
    "core.float.neg": lambda a:-a,
    
    "core.int.toFloat": lambda a: float(a),

    "core.int.print":     lambda x: (print(x), None)[1],  # Unit は None 表現
    "core.float.print": lambda x: (print(x), None)[1],
    "core.string.print": lambda x: (print(x), None)[1],
    "core.slope.print": lambda s: (print(s[1]), None)[1],
    "core.ordering.print": lambda o: (print(o[1]), None)[1],
    "core.bool.print": lambda x: (print(str(x).lower()), None)[1],

    # --- cmp (Ordering) ---
    "core.int.cmp": _cmp_result,
    "core.float.cmp": _cmp_result,

    # --- Equatable.eq ---
    "core.int.eq":   lambda a, b: a == b,
    "core.float.eq": lambda a, b: a == b,
    "core.string.eq": lambda a, b: a == b,

    # --- lt (via cmp) ---
    "core.int.lt":   lambda a, b: (_cmp_result(a, b)[1] == "Right"),
    "core.float.lt": lambda a, b: (_cmp_result(a, b)[1] == "Right"),

}

def call_builtin(builtin_id: str, *args: Value) -> Value:
    try:
        fn = BUILTINS[builtin_id]
    except KeyError as e:
        raise KeyError(f"unknown builtin '{builtin_id}'") from e
    return fn(*args)


def project_comparison(value: OrderingValue, projection: str) -> Value:
    """Interpret a validated canonical Ord.cmp result without another call."""
    if projection == "balance":
        return value
    if projection == "eq":
        return value[1] == "Flat"
    if projection == "lt":
        return value[1] == "Right"
    if projection == "gt":
        return value[1] == "Left"
    if projection == "slope":
        return ("Slope", {"Left": "Falling", "Flat": "Flat", "Right": "Rising"}[value[1]])
    raise ValueError(f"unknown comparison projection: {projection}")
