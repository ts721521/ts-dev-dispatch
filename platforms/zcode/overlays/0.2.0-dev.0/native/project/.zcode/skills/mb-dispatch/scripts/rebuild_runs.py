"""Legacy run-file rebuild is replaced by the Issue 005 importer."""

ERROR = "legacy run rebuild blocked"


def main() -> None:
    raise SystemExit(ERROR)


if __name__ == "__main__":
    main()
