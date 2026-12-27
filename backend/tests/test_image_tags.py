"""Which tag of an image is newer (issue #75). The tags are shortened lists of real images."""

from datetime import date

import pytest

from app.core.scan.image_tags import newer_tags, parse_reference

YEAR = date.today().year


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("traefik", "docker.io/library/traefik:latest"),
        ("traefik:v3.2", "docker.io/library/traefik:v3.2"),
        ("vaultwarden/server:1.32.7", "docker.io/vaultwarden/server:1.32.7"),
        ("index.docker.io/library/nginx:1.27", "docker.io/library/nginx:1.27"),
        ("ghcr.io/immich-app/immich-server:v2", "ghcr.io/immich-app/immich-server:v2"),
        ("lscr.io/linuxserver/sonarr:4.0.11", "ghcr.io/linuxserver/sonarr:4.0.11"),
        ("registry.home.example:5000/app:1.0", "registry.home.example:5000/app:1.0"),
        ("localhost/app", "localhost/app:latest"),
        ("redis:7@sha256:abc", "docker.io/library/redis:7@sha256:abc"),
        ("redis@sha256:abc", "docker.io/library/redis@sha256:abc"),
        ("sha256:4a5c1e8f0d2b", None),  # an image without a name
        ("4a5c1e8f0d2b", None),
        ("Not/An/Image", None),
        ("app:1.0/../x", None),
        ("", None),
    ],
)
def test_references_are_read_like_docker_does(text, expected):
    image = parse_reference(text)
    assert (str(image) if image else None) == expected


@pytest.mark.parametrize(
    ("current", "tags", "same_major", "later_major"),
    [
        ("1.32.7", "1.32.6 1.32.7 1.33.2 1.34.3 latest alpine", "1.34.3", None),
        ("v1.122.3", "v1.121.0 v1.144.1 v2.0.0 v2.3.1 release", "v1.144.1", "v2.3.1"),
        ("1.34.3", "1.32.7 1.34.3 latest", None, None),
        ("1.9.9", "1.10.0 1.9.10", "1.10.0", None),  # numbers, not text
        # The same variant and the same precision as the current tag.
        ("16.4-alpine", "16.6 16.6-alpine 17.2 17.2-alpine", "16.6-alpine", "17.2-alpine"),
        ("16-alpine", "16.6-alpine 17-alpine 17.2-alpine", None, "17-alpine"),
        ("3.6", "3.6.1 3.7 3.7.0", "3.7", None),
        ("3.6", "3.6.1 3.7.0", "3.7.0", None),  # 3.7 does not exist
        ("v3.6.1", "3.7.0 v3.7.0", "v3.7.0", None),
        ("1.2-amd64", "1.3-arm64 1.3-amd64", "1.3-amd64", None),
        ("pg14-v0.2.0", "pg14-v0.3.0 pg16-v0.4.0", "pg14-v0.3.0", None),
        # No pre-release for someone who runs a release.
        ("2.0.0", "2.1.0-rc1 2.1.0-beta.2 3.0.0-alpha", None, None),
        ("2.1.0-rc1", "2.1.0-rc3 2.0.0-rc9", "2.1.0-rc3", None),
        # The release of Alpine and the number of the build only break a tie.
        ("1.27-alpine3.20", "1.27-alpine3.21 1.26-alpine3.22", "1.27-alpine3.21", None),
        ("4.0.11-ls250", "4.0.11-ls262 4.0.10-ls300", "4.0.11-ls262", None),
        # Commits are not numbers, not even those without a letter.
        ("1.2.0-835b698", "1.3.0-0a1b2c3 1.1.0-9999999", "1.3.0-0a1b2c3", None),
        ("sha-835b698", "sha-9999999", None, None),
        ("pr-12", "pr-13", None, None),
        # Nothing to compare.
        ("latest", "1.0 2.0", None, None),
        ("bookworm", "trixie 12.5", None, None),
        # Dates.
        ("bookworm-20241202", "bookworm-20241223 trixie-20250101", "bookworm-20241223", None),
        ("2024-11-07", "2024-12-18 3.0", "2024-12-18", None),
        (
            "RELEASE.2024-11-07T00-52-20Z",
            "RELEASE.2024-12-18T13-15-44Z RELEASE.2024-12-18T13-15-44Z-cpuv1 latest",
            "RELEASE.2024-12-18T13-15-44Z",
            None,
        ),
        # A single tag far out of line is a mistake, such as the version of the Ubuntu below.
        ("5.0.3", "5.1.0 20.04.1", "5.1.0", None),
        ("1.27.0", "1.27.1 28.0.0 28.0.1 28.1.0", "1.27.1", "28.1.0"),
        # Versions by year: one after another, but a given up attempt is no later version.
        (f"{YEAR - 1}.6.3", f"{YEAR - 1}.12.1 {YEAR}.1.0", f"{YEAR}.1.0", None),
        ("2.4", f"2.5 {YEAR}.1 {YEAR}.2 {YEAR}.3", "2.5", f"{YEAR}.3"),
        ("2.4", "2.5 2021.11.28 2021.11.29 2021.12.1", "2.5", None),
    ],
)
def test_newer_tags(current, tags, same_major, later_major):
    assert newer_tags(current, tags.split()) == (same_major, later_major)
