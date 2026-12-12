class SourceError(RuntimeError):
    def __init__(self, reason, message, **scope):
        super().__init__(message)
        self.reason, self.scope = reason, scope


class ArgumentRejection(ValueError):
    """A call was rejected before execution. scope is returned on the existing gap."""

    def __init__(self, message, *, path, value=None, executed=False, correctable=None, legal_value_source=None, suggestion=None, example=None, next_action=None):
        super().__init__(message)
        self.scope = {'path': path, 'executed': executed}
        for key, item in (('value', value), ('correctable', correctable), ('legal_value_source', legal_value_source), ('suggestion', suggestion), ('example', example), ('next_action', next_action)):
            if item is not None:
                self.scope[key] = item


def edit_distance_at_most(left, right, limit):
    if abs(len(left) - len(right)) > limit:
        return False
    previous = list(range(len(right) + 1))
    for character in left:
        current = [previous[0] + 1]
        best = current[0]
        for index, other in enumerate(right, 1):
            cost = 0 if character == other else 1
            current.append(min(previous[index] + 1, current[-1] + 1, previous[index - 1] + cost))
            best = min(best, current[-1])
        if best > limit:
            return False
        previous = current
    return previous[-1] <= limit


def close_names(requested, names):
    """Published spellings that differ only by case, or by an edit distance of 1.

    The list keeps every match. It does not choose one.
    """
    if not isinstance(requested, str) or not requested:
        return []
    folded = requested.casefold()
    published = [name for name in names if isinstance(name, str)]
    case_match = [name for name in published if name != requested and name.casefold() == folded]
    if case_match:
        return case_match
    return [name for name in published if name.casefold() != folded and edit_distance_at_most(folded, name.casefold(), 1)]


def unique_near_name(requested, names):
    """Return one exact published spelling. Never choose among several candidates."""
    found = close_names(requested, names)
    return found[0] if len(found) == 1 else None


def unique_table_ref(requested, tables):
    """Return one schema.table. Never choose among several candidates.

    tables is an iterable of (key, name). A matching bare name is returned as its key.
    """
    if not isinstance(requested, str) or not requested:
        return None
    owner, sep, tail = requested.partition('.')
    if sep and (not owner or not tail or '.' in tail):
        return None
    candidates = [
        (key, name) for key, name in tables
        if isinstance(key, str) and isinstance(name, str)
        and (not sep or key.partition('.')[0].casefold() == owner.casefold())
    ]
    target = tail if sep else requested
    exact = [key for key, name in candidates if name.casefold() == target.casefold()]
    if exact:
        return exact[0] if len(exact) == 1 else None
    matches = close_names(target, [name for _, name in candidates])
    if len(matches) != 1:
        return None
    return next(key for key, name in candidates if name == matches[0])
