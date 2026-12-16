"""Secrets never leave the host: values of secret-looking variables are masked before storage."""

from __future__ import annotations

import re

SECRET_PATTERN = re.compile(r"(PASS|SECRET|TOKEN|KEY|CREDENTIAL|PRIVATE|AUTH|SALT)", re.IGNORECASE)
MASK = "********"


def mask_env(env: dict[str, str]) -> dict[str, str]:
    return {k: (MASK if SECRET_PATTERN.search(k) and v else v) for k, v in sorted(env.items())}
