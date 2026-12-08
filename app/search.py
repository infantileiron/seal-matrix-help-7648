from app.cache import _TTLOrderedCache
from app.domain.contracts import DEMOS
from app.domain.engine import evaluate
from app.domain.evidence import authorized_records
from app.errors import BusinessError, Missing
from app.jsoncodec import dump, object_value
from app.policies import get
from app.releases import active, checked_snapshot

# Authorized row sets are derived only from an immutable generation's records,
# an immutable policy revision and the caller's role, so they are reusable.
AUTHORIZED = _TTLOrderedCache()


def context_for(actor, current, query):
    context = {"actor": actor.name, "role": actor.role,
               "revision": current["revision"], "generation": current["generation"]}
    if "minute" in query:
        context["minute"] = query["minute"]
    return context


def execute(query, rows, policy, context, cacheable=False):
    query = object_value(query, "query")
    if sum(len(str(key)) for key in query) > 1500 or len(dump(query).encode("utf-8")) > 16000:
        raise BusinessError("Query exceeds its size limit")
    role = context.get("role", "viewer")
    try:
        if cacheable:
            # Freshness is inherited: snapshots and policies are re-verified on
            # every call, and an immutable (generation, revision, role) key can
            # never map to a different row set.
            scoped = AUTHORIZED.get_or_load(
                (context.get("generation", 0), context.get("revision", 0), role),
                lambda: authorized_records(rows, policy, role))
        else:
            # Preview and release checks evaluate unpublished drafts: never
            # key a reusable cache on their tentative generation context.
            scoped = authorized_records(rows, policy, role)
        result = object_value(evaluate(query, scoped, policy, context), "result")
        items = result.get("items")
        if not isinstance(items, list) or any(not isinstance(item, dict) or
             not isinstance(item.get("id"), str) or not item["id"] for item in items):
            raise BusinessError("Invalid item list returned by search")
        dump(result)
    except (ValueError, TypeError, KeyError, OverflowError) as error:
        raise BusinessError(str(error)[:300]) from error
    return result


def live_search(db, query, actor):
    query = object_value(query, "query")
    current = active(db)
    if current is None:
        raise Missing("Publish a catalog before searching")
    rows = checked_snapshot(db, current)
    policy = get(db, current["revision"])
    context = context_for(actor, current, query)
    result = execute(query, [body for _, _, body in rows], policy, context, cacheable=True)
    return {**result, "generation": current["generation"], "revision": current["revision"],
            "snapshot": current["checksum"]}


def validate_examples(rows, policy, actor, examples=None, current=None):
    current = current or {"revision": 0, "generation": 0}
    cases = examples if examples is not None else DEMOS
    if not isinstance(cases, (list, tuple)) or not 1 <= len(cases) <= 100:
        raise BusinessError("Supply 1–100 query examples")
    output = []
    for case in cases:
        if not isinstance(case, (list, tuple)) or len(case) != 2:
            raise BusinessError("Each example is [query, expected_top_id]")
        query, expected = case
        query = object_value(query, "example query")
        if expected is not None and not isinstance(expected, str):
            raise BusinessError("Expected item ID must be a string or null")
        result = execute(query, rows, policy, context_for(actor, current, query))
        actual = result["items"][0]["id"] if result["items"] else None
        output.append({"expected": expected, "actual": actual, "pass": actual == expected})
    return {"matched": sum(row["pass"] for row in output), "total": len(output), "cases": output}
