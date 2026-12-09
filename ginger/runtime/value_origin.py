"""Small, bounded snapshots of where successfully produced values came from.

These records contain no operand payloads and are never part of Ginger's
semantic value or failure identity. Only live values carry them until a
failure occurs. Branches and depth are deliberately bounded.
"""
from dataclasses import dataclass, field

MAX_ORIGIN_DEPTH = 5
MAX_ORIGIN_PARENTS = 3


@dataclass(frozen=True)
class ValueOrigin:
    kind: str
    label: str
    call_id: int | None = None
    source_pos: int | None = field(default=None, compare=False)
    write_id: int | None = None
    parents: tuple["ValueOrigin", ...] = ()
    truncated: bool = False


def _bounded(origin: ValueOrigin, depth: int) -> ValueOrigin:
    if depth <= 1:
        return ValueOrigin(
            origin.kind, origin.label, origin.call_id, origin.source_pos,
            origin.write_id, (),
            origin.truncated or bool(origin.parents))
    parents = tuple(
        _bounded(parent, depth - 1)
        for parent in origin.parents[:MAX_ORIGIN_PARENTS])
    return ValueOrigin(
        origin.kind, origin.label, origin.call_id, origin.source_pos,
        origin.write_id, parents,
        origin.truncated or len(origin.parents) > MAX_ORIGIN_PARENTS)


def make_origin(kind: str, label: str, *, call_id: int | None = None,
                source_pos: int | None = None, write_id: int | None = None,
                parents: tuple[ValueOrigin | None, ...] = ()) -> ValueOrigin:
    """Bound carried provenance; no history is accumulated on success."""
    known = tuple(parent for parent in parents if parent is not None)
    return ValueOrigin(
        kind, label, call_id, source_pos, write_id,
        tuple(_bounded(parent, MAX_ORIGIN_DEPTH - 1)
              for parent in known[:MAX_ORIGIN_PARENTS]),
        len(known) > MAX_ORIGIN_PARENTS)
