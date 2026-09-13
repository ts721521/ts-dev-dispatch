"""Read-only quota projection."""


def summarize(values):
    return {"items": len(values), "values": dict(values)}
