"""Keep personal addresses out of commit metadata, including environment overrides."""

import re
import subprocess
import sys

NOREPLY = re.compile(
    r"(?:[0-9]+\+)?[a-z0-9][a-z0-9-]*@users\.noreply\.github\.com", re.I
)


def allowed(identity: str) -> bool:
    match = re.fullmatch(r"[^<>@\n]+ <([^<>]+)> \d+ [+-]\d{4}", identity.strip())
    return bool(match and NOREPLY.fullmatch(match[1]))


if __name__ == "__main__":
    for role in ("AUTHOR", "COMMITTER"):
        ident = subprocess.check_output(["git", "var", f"GIT_{role}_IDENT"], text=True)
        if not allowed(ident):
            sys.exit(
                f"Set a GitHub noreply address for the Git {role.lower()} before committing."
            )
