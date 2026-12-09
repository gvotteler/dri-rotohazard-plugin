# Changelog

## [0.3.1] - 2026-12-09

- Moved each environment Secret field directly below its API key ID.
- Secrets are now regular password fields on the admin Settings page (the masked
  function binding rendered them at the bottom of the panel). The value is stored
  in the RotorHazard server configuration and is not exposed on public pages.

## [0.3.0] - 2026-12-09

- Translated the plugin UI, panel text and messages to English.
- Fixed environment endpoints (not editable):
  - Production: `https://api.go-dri.com/v1`
  - Sandbox: `https://api.sandbox.go-dri.com/v1`
- Fixed the sport to `drone-racing-fpv` (no longer an input).
- Replaced the default-class/class-map pair with a single **Drone type** select:
  `5inch`, `Street league` and `Tinywhoop`.
- Environments are independent and optional; only the active environment is used.
- The Format panel status now reads the live configuration and refreshes when
  settings change, so it no longer says that a configured environment is empty.
- Fixed RotorHazard 4.3–4.5 compatibility: quickbuttons are registered without
  the unsupported `requires_auth` argument, so buttons appear and synchronization
  hooks load correctly.
- The DRI panel on the Format page opens by default.
- Added `scripts/build_zip.sh` for a clean macOS-safe plugin ZIP and documented the
  Finder `__MACOSX/.../._manifest.json` upload error.
- Raised the minimum RHAPI requirement to **1.3** (RotorHazard 4.3+).
- Release version `0.3.0`; RHFest v4.0.0 validation.

## [0.2.0] - 2026-12-09

- Updated community validation to **RHFest v4.0.0** (native GitHub Action and
  native pre-commit hook).
- Added a release workflow that validates the tag against `manifest.json`, runs
  lint and tests, builds `dri.zip` and publishes the GitHub release.
- Added deployment and release documentation, including the expected ZIP layout
  and the `v<version>` tag convention.
- Documented local DRI development compatibility (`development` accepted as
  sandbox, never as production).
- Ignored macOS `.DS_Store` files so RHFest sees exactly one plugin directory.

## [0.1.0] - 2026-12-08

- Initial RotorHazard plugin for DRI: per-environment credentials, active
  environment switch, automatic heat synchronization without practice, pilot
  creation, event/submit controls and a read-only current-race pilot listing
  with DRI categories.
