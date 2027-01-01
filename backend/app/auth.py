"""Optional login (issue #13).

Three modes, set with LABDEX_AUTH:
- ``none`` (default): no login; run Labdex on a trusted network or behind a proxy with auth.
- ``password``: one user, one password. The password is stored as a scrypt hash, the session is a
  signed cookie (HttpOnly, SameSite=Strict) and every write request must carry the
  ``X-Labdex-CSRF`` header, which a foreign site cannot set without a CORS preflight.
- ``proxy``: a reverse proxy with forward auth (Authelia, Authentik, ...) logs the user in and
  passes the user name in a header (default ``Remote-User``).

With a login, scripts can read with an API token instead of a session (see app/tokens.py).

Run ``python -m app.auth`` to turn a password into a hash for LABDEX_PASSWORD_HASH.
"""

from __future__ import annotations

import base64
import getpass
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import sys
import threading
import time
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app import tokens
from app.config import settings

log = logging.getLogger(__name__)

COOKIE = "labdex_session"
CSRF_HEADER = "X-Labdex-CSRF"
SESSION_DAYS = 14
PUBLIC_PATHS = {"/api/health", "/api/auth/me", "/api/auth/login", "/api/auth/logout"}
# Checks its own token and never looks at the session, so it needs no CSRF header either.
HOOK_PATH = "/api/hooks/scan"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

# scrypt cost: ~50 ms and 16 MiB per check on a small server.
_N, _R, _P = 2**14, 8, 1


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, digest = stored.split("$")
        if algo != "scrypt":
            return False
        expected = _unb64(digest)
        actual = hashlib.scrypt(
            password.encode(), salt=_unb64(salt), n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def _password_hash() -> str | None:
    if settings.password_hash:
        return settings.password_hash
    if settings.password:
        # Plain password from the environment: hash once per process, never store it.
        if _state.get("plain_hash") is None:
            _state["plain_hash"] = hash_password(settings.password)
        return _state["plain_hash"]
    return None


_state: dict[str, str | None] = {}


_secret_lock = threading.Lock()


def _secret() -> bytes:
    """Signing key for session cookies, created once in the data directory.

    The file is created with O_EXCL and mode 0600 in one step, so it is never readable by others
    and two workers starting at once cannot overwrite each other's key.
    """
    path = settings.data_dir / "session.key"
    with _secret_lock:
        if not path.exists():
            settings.data_dir.mkdir(parents=True, exist_ok=True)
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass  # another process won the race: use its key
            else:
                with os.fdopen(fd, "wb") as f:
                    f.write(secrets.token_bytes(32))
        key = path.read_bytes()
    if len(key) < 32:
        raise RuntimeError(f"{path} is shorter than 32 bytes; delete it to create a new key")
    return key


def _sign(payload: str) -> str:
    return _b64(hmac.new(_secret(), payload.encode(), hashlib.sha256).digest())


def _password_mark() -> str:
    """Changes when the password changes, so older sessions stop working. Keyed with the
    session secret: the cookie shows it, and it must not help to guess the password."""
    source = settings.password_hash or settings.password or ""
    return _b64(hmac.new(_secret(), source.encode(), hashlib.sha256).digest()[:12])


def make_session(user: str = "admin") -> str:
    expires = int(time.time()) + SESSION_DAYS * 86400
    # The random part makes every login its own session: without it, two logins in the same
    # second share a cookie, and logging out of one ends the other.
    payload = f"{secrets.token_hex(8)}|{user}|{expires}|{_password_mark()}"
    return f"{_b64(payload.encode())}.{_sign(payload)}"


def read_session(token: str | None) -> str | None:
    if not token or "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    try:
        payload = _unb64(raw).decode()
        user, expires, mark = payload.rsplit("|", 2)
        valid_until = int(expires)
    except (ValueError, UnicodeDecodeError):
        return None
    if not hmac.compare_digest(sig, _sign(payload)) or valid_until < time.time():
        return None
    if not hmac.compare_digest(mark, _password_mark()) or _is_revoked(token):
        return None
    return user.rsplit("|", 1)[-1]  # cookies from older versions have no random part


# --- Logged-out sessions ---------------------------------------------------------------------
# Session cookies are not stored on the server, so logging out records the cookie as revoked
# until it would have expired anyway. Only a hash is kept.

_revoked_lock = threading.Lock()


def _revoked_path():
    return settings.data_dir / "revoked_sessions.json"


def _load_revoked() -> dict[str, float]:
    try:
        data = json.loads(_revoked_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    # A broken entry is skipped; the others stay revoked.
    return {
        k: float(v)
        for k, v in data.items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    }


def _token_id(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _is_revoked(token: str) -> bool:
    with _revoked_lock:
        return _token_id(token) in _load_revoked()


def revoke_session(token: str | None) -> None:
    if not token or read_session(token) is None:
        return
    expires = float(_unb64(token.rsplit(".", 1)[0]).decode().rsplit("|", 2)[1])
    now = time.time()
    with _revoked_lock:
        revoked = {k: v for k, v in _load_revoked().items() if v > now}
        revoked[_token_id(token)] = expires
        path = _revoked_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(revoked), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)


# --- Brute-force protection: after 5 failures from one address, wait a minute. ---------------

_failures: dict[str, list[float]] = {}
_failures_lock = threading.Lock()
MAX_FAILURES, WINDOW = 5, 60.0


def _blocked(client: str) -> bool:
    now = time.monotonic()
    with _failures_lock:
        # Forget addresses whose failures are all older than the window.
        for key in [k for k, ts in _failures.items() if not ts or now - ts[-1] >= WINDOW]:
            del _failures[key]
        return len(_failures.get(client, [])) >= MAX_FAILURES and all(
            now - t < WINDOW for t in _failures[client][-MAX_FAILURES:]
        )


def _record_failure(client: str) -> None:
    with _failures_lock:
        times = _failures.setdefault(client, [])
        times.append(time.monotonic())
        del times[:-MAX_FAILURES]


def login_client(request: Request) -> str:
    """The address a login comes from. Behind a proxy listed in LABDEX_AUTH_TRUSTED_PROXIES
    that is the last address in X-Forwarded-For the proxy added, so one person's typos do not
    lock everyone out. The header is ignored from anyone else: it is easy to fake."""
    host = request.client.host if request.client else "?"
    if not settings.auth_trusted_proxies.strip() or not _is_trusted(host):
        return host
    hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    for hop in reversed(hops):
        if not _is_trusted(hop):
            return hop
    return host


# --- Proxy mode -----------------------------------------------------------------------------


def trusted_networks(raw: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """Parse LABDEX_AUTH_TRUSTED_PROXIES. Invalid entries are skipped with a warning."""
    networks = []
    for entry in (e.strip() for e in raw.split(",")):
        if not entry:
            continue
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            log.warning("Ignoring invalid entry in LABDEX_AUTH_TRUSTED_PROXIES: %r", entry)
    return networks


def _is_trusted(host: str) -> bool:
    # Fail closed: if every entry is invalid, no address is trusted.
    networks = trusted_networks(settings.auth_trusted_proxies)
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(address in net for net in networks)


def _from_trusted_proxy(request: Request) -> bool:
    if not settings.auth_trusted_proxies.strip():
        return True
    return _is_trusted(request.client.host if request.client else "")


def current_user(request: Request) -> str | None:
    mode = settings.auth
    if mode == "none":
        return "anonymous"
    if mode == "proxy":
        user = request.headers.get(settings.auth_proxy_header)
        return user if user and _from_trusted_proxy(request) else None
    return read_session(request.cookies.get(COOKIE))


# --- Request checks and security headers ----------------------------------------------------

# The UI is static files from this server; Svelte Flow and the theme script need inline code.
CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; "
    "form-action 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}
METRICS_PATH = "/metrics"
DOCS_PATH = "/api/docs"  # Swagger UI loads its scripts from a CDN, so it gets no CSP


def _host_allowed(request: Request) -> bool:
    """LABDEX_ALLOWED_HOSTS, plus localhost for the container's health check."""
    allowed = [h.strip().lower() for h in settings.allowed_hosts.split(",") if h.strip()]
    if not allowed:
        return True
    host = request.headers.get("host", "").lower()
    host = host[1:].split("]", 1)[0] if host.startswith("[") else host.rsplit(":", 1)[0]
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    return any(
        host == a or (a.startswith("*.") and host.endswith(a[1:]) and host != a[2:])
        for a in allowed
    )


def startup_warnings() -> None:
    if settings.auth == "proxy" and not settings.auth_trusted_proxies.strip():
        log.warning(
            "LABDEX_AUTH=proxy without LABDEX_AUTH_TRUSTED_PROXIES: anyone who reaches Labdex "
            "directly can log in by sending the %s header. List your proxy's address.",
            settings.auth_proxy_header,
        )


class AuthMiddleware(BaseHTTPMiddleware):
    """Checks the Host header, guards /api/* and /metrics, and adds security headers to every response.

    Write requests need the X-Labdex-CSRF header in every login mode: a foreign web page
    cannot set it without a CORS preflight, which Labdex never allows. The UI files stay
    public; the UI asks /api/auth/me and shows the login. /mcp checks its own token."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await self._check(request, call_next)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if request.url.path != DOCS_PATH:
            response.headers.setdefault("Content-Security-Policy", CSP)
        return response

    async def _check(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if not _host_allowed(request):
            return JSONResponse({"detail": "Host not allowed (LABDEX_ALLOWED_HOSTS)"}, 400)
        path = request.url.path
        if not path.startswith("/api/") and path != METRICS_PATH:
            return await call_next(request)
        if path == HOOK_PATH:
            return await call_next(request)
        if request.method not in SAFE_METHODS and request.headers.get(CSRF_HEADER) != "1":
            return JSONResponse({"detail": "Missing CSRF header"}, status_code=403)
        if settings.auth == "none" or path in PUBLIC_PATHS:
            return await call_next(request)
        if current_user(request) is None:
            token = tokens.bearer(request)
            if token and await run_in_threadpool(tokens.is_valid, token):
                if request.method in SAFE_METHODS and tokens.may_read(path):
                    request.state.api_token = True
                    return await call_next(request)
                return JSONResponse({"detail": "Not allowed with an API token"}, status_code=403)
            return JSONResponse({"detail": "Not logged in", "mode": settings.auth}, status_code=401)
        return await call_next(request)


# --- Routes ---------------------------------------------------------------------------------

router = APIRouter(prefix="/api/auth")


class LoginIn(BaseModel):
    password: str


@router.get("/me")
def me(request: Request) -> dict[str, str | None]:
    return {"mode": settings.auth, "user": current_user(request)}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response) -> dict[str, str]:
    if settings.auth != "password":
        raise HTTPException(400, "Password login is not enabled")
    if request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(403, "Missing CSRF header")
    stored = _password_hash()
    if stored is None:
        raise HTTPException(500, "Set LABDEX_PASSWORD_HASH (or LABDEX_PASSWORD)")
    client = login_client(request)
    if _blocked(client):
        raise HTTPException(429, "Too many failed logins, try again in a minute")
    if not verify_password(body.password, stored):
        _record_failure(client)
        raise HTTPException(401, "Wrong password")
    response.set_cookie(
        COOKIE,
        make_session(),
        max_age=SESSION_DAYS * 86400,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https" or settings.secure_cookies,
        path="/",
    )
    return {"user": "admin"}


@router.post("/logout")
def logout(request: Request, response: Response) -> dict[str, bool]:
    if request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(403, "Missing CSRF header")
    revoke_session(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


def _main() -> None:
    password = getpass.getpass("Password: ")
    if not password or password != getpass.getpass("Repeat: "):
        sys.exit("Passwords are empty or do not match.")
    print(hash_password(password))


if __name__ == "__main__":
    _main()
