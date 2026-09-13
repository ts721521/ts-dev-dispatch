"""Pure merge eligibility with an isolated mutation adapter."""

ERROR = "merge blocked"


def plan(branches, reviews, worktrees):
    if not all(isinstance(value, dict) for value in (reviews, worktrees)):
        raise TypeError(ERROR)
    result = []
    for branch in branches:
        review = reviews.get(branch, {})
        tree = worktrees.get(branch, {})
        if (
            isinstance(branch, str)
            and review.get("status") == "approved"
            and tree.get("clean") is True
            and tree.get("head") == review.get("head")
        ):
            result.append({"branch": branch, "head": tree["head"], "action": "merge"})
    return result


def apply(plan_value, adapter=None):
    if adapter is None:
        raise RuntimeError(ERROR)
    return adapter.apply(tuple(plan_value))
