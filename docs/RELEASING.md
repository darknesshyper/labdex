# Releasing

1. Set the version in `backend/pyproject.toml` (for example `0.1.0`, or `0.2.0rc1` for a
   release candidate). It is the only place the version lives: the UI and
   `GET /api/health` read it from there.
2. In `CHANGELOG.md`, rename `## [Unreleased]` to `## [0.1.0] - YYYY-MM-DD`, start a new
   empty `## [Unreleased]` above it, and update the links at the bottom.
3. For a new minor or major version, raise the version that `compose.example.yaml` pins
   (`labdex:0.3`) and the README names under "Upgrading". Otherwise new users install the
   old one.
4. Merge that change into `main`.
5. Tag the merge commit and push the tag:

   ```sh
   git tag -s v0.1.0 -m "Labdex 0.1.0"
   git push origin v0.1.0
   ```

   A release candidate is tagged `v0.2.0-rc.1`.

The tag starts two workflows:

- **Release** checks that the tag matches the version in `pyproject.toml` and creates a
  GitHub release with the tag's section of `CHANGELOG.md` as notes. Tags with a `-`
  (release candidates) become pre-releases. It attaches `proxmox.sh` and
  `labdex.tar.gz` for the install on Proxmox VE and for `labdex update`.
- **Image** publishes `ghcr.io/darknesshyper/labdex` as `X.Y.Z`, `X.Y` and `latest`.
  Release candidates only get their full version tag. `main` stays the moving
  development tag.
