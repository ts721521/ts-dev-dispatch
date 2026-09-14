"""Read-only quota projection."""


def summarize(values):
    return {"items": len(values), "values": dict(values)}

if __name__ == "__main__":
    print("unsupported in the hidden-canary candidate", file=__import__("sys").stderr)
    raise SystemExit(2)
