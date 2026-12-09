# DRI Integration for RotorHazard

RotorHazard plugin that sends race heats to the **DRI** rating platform and shows
the current DRI category of the pilots in the current race.

The plugin creates or resolves pilots, creates the club event, adds heats to the
DRI draft and submits the event when the organizer asks. **Practice heats are
never sent.** DRI calculates ratings when the event is processed, not per heat.

The repository follows the
[RotorHazard/plugin-template](https://github.com/RotorHazard/plugin-template)
layout and community validation rules.

**Current version:** `0.3.1`. Requires RotorHazard **4.3+ / RHAPI 1.3+** and is
validated with **RHFest v4.0.0**.

## Features

- **Per-environment credentials** for `sandbox` and `production`, with an active
  environment selector. Only the selected environment is used. You can configure
  one environment now and the other later.
- Fixed DRI endpoints:
  - Production: `https://api.go-dri.com/v1`
  - Sandbox: `https://api.sandbox.go-dri.com/v1`
- Fixed sport: `drone-racing-fpv`.
- **Drone type** selector: `5inch (class.5inch)`, `Street league
  (class.streetleague)` or `Tinywhoop (class.tinywhoop)`.
- **Automatic heat sync**: every saved race heat is added to the DRI event draft
  (optional). Practice is never sent.
- **Pilot creation/resolution** in DRI before a heat is sent. A stable external
  pilot ID is stored in a RotorHazard pilot attribute and the callsign is the
  identity fallback.
- **Manual controls**: sync the current class or the full event, with optional
  submit.
- **Reference pilot list** with the DRI category, confirmed DRI level and rating
  of the current race pilots. It is read-only and does not modify DRI.
- **Live status** in the Format panel: active environment, sandbox/production
  configuration state, drone type and country. It updates when settings change.

## Requirements

- RotorHazard 4.3 or newer (RHAPI 1.3+).
- A DRI **account API key** for each environment you use. Each environment has its
  own key ID and secret.
- The DRI organization (ORG) ID used for pilots, events and heats.
- API key scopes: `pilots:write`, `pilots:read`, `events:write`, `events:read`,
  `rankings:read` and `catalogs:read`.
- Event ISO country (`DE`, `CO`, `ES`, …). DRI requires it to create new pilots
  and events.
- DRI class catalog containing the selected drone type.

## Installation

### Community plugin

The repository has the community layout (`custom_plugins/dri/`). Publish a release
and add the repository to the RotorHazard community plugin catalog, or install it
from the RotorHazard UI when available.

### Manual installation

Copy `custom_plugins/dri` into your RotorHazard data directory:

```text
<data-dir>/plugins/dri/
  __init__.py
  manifest.json
  ...
```

Restart the server. The log should show the plugin initialization and **Settings
→ Plugins** should list `dri`.

### macOS ZIP error

Do **not** create the ZIP with **Finder → Compress**. macOS adds
`__MACOSX/.../._manifest.json` entries; RotorHazard treats any entry ending in
`manifest.json` as the plugin manifest and fails with:

```text
Plugin install failed: 'utf-16-be' codec can't decode byte 0xe2 ...
```

Build a clean ZIP with:

```bash
./scripts/build_zip.sh
```

or copy `custom_plugins/dri` directly to `<data-dir>/plugins/dri` and restart
RotorHazard.

## Configuration

In **Settings → DRI**:

| Field | Description |
|---|---|
| Active DRI environment | `Sandbox` or `Production`. Only these credentials are used. |
| Sandbox/Production · API key ID | Account API key ID for that environment. |
| Sandbox/Production · Secret | Account API secret, stored in the RotorHazard server configuration. It is a password field on the admin Settings page; type a new value to replace it. |
| Sandbox/Production · Organization (ORG ID) | DRI organization UUID used for pilots, events and heats. |
| Drone type | DRI class sent with every event: `5inch`, `Street league` or `Tinywhoop`. It applies to all RotorHazard classes. |
| Event ISO country | Country used for new pilots and events. |
| Send each heat automatically | Adds every saved heat to the DRI event draft. Practice is never sent. |
| Create missing pilots in DRI | When disabled, heats are rejected if a pilot is not already in DRI. |
| HTTP timeout (seconds) | Maximum time per DRI request. |

Press **Test DRI connection** to validate the active environment, ORG, sport,
drone type and country. The result is shown in the panel and never includes the
secret.

The endpoint URLs are fixed and are not editable. Both environments are optional:
configure the one you need now and the other later.

### Drone type vs RotorHazard class

In RotorHazard, classes such as *Open* or *Whoop* group pilots for an event. The
**Drone type** option is the DRI class (`5inch`, `streetleague`, `tinywhoop`) that
will be attached to the DRI event. The plugin creates one DRI event per
RotorHazard class, all using the selected drone type. Set it before syncing the
event; changing it after an event was created requires **New DRI event (current
class)**.

## Usage

### Heat sync

With **Send each heat automatically** enabled, when a heat is saved the plugin:

1. resolves or creates the pilots in DRI;
2. resolves or creates the DRI event for the RotorHazard class;
3. adds the heat to the DRI event draft.

Ratings are not calculated until the event is submitted and published in DRI.
After a `submit`, DRI does not accept more heats for that event; submit when the
competition is finished.

Heats with fewer than two started pilots, practice races and heats without a
class are skipped and reported in the **Format → DRI** panel.

### Manual controls

In **Format → DRI** (the panel opens automatically):

- **Refresh DRI list**: reads the current race pilots and their DRI categories.
  It does not modify DRI.
- **Register pilots in DRI**: creates or resolves the current race pilots.
- **Sync current class**: sends all saved heats of the current class to the DRI
  event draft.
- **Sync and submit current class**: also submits the class event. Use it when the
  class is finished.
- **New DRI event (current class)**: forgets the local event mapping and heat IDs
  for the current class. The next sync creates a new DRI event. The previous DRI
  event is **not deleted**.

In **Settings → DRI**:

- **Sync full event**: sends every class with saved heats.
- **Submit full event to DRI**: syncs and submits every class event. Use it at the
  end of the competition.

### Pilot list

The **Format → DRI** panel lists the pilots of the active heat. If no heat has
assigned pilots, it lists every pilot registered in the event as an initial
reference. For each pilot it shows:

- **DRI category**: current/provisional category from the rating.
- **DRI level**: confirmed level (`rank`/`achieved_rank`), when available.
- **Rating**: current rating for the selected drone type.

Pilots not registered in DRI appear as `not registered`. The list is a reference
only and does not modify identities or results.

## Data mapping

- **Pilots**: the plugin stores a stable random `external_pilot_id` in a
  RotorHazard pilot attribute. DRI resolves the alias first and the normalized
  sport callsign second. A callsign change that conflicts with an existing alias
  returns `IDENTITY_REVIEW_REQUIRED`; the plugin shows it and stops.
- **Events**: one DRI event per RotorHazard class. The visible name is
  `<RH event name> · <RH class name>`. The DRI UUID and external event ID are
  stored in class attributes. Changing the RotorHazard event name starts a new DRI
  event; changing the drone type requires **New DRI event (current class)**.
- **Heats**: each saved race is one DRI heat. The external heat ID and sequence
  are stored in saved-race attributes, so retries and full syncs are idempotent.
- **Positions**: RotorHazard may tie positions or omit a time. DRI requires dense
  positions from 1, so the plugin keeps the RotorHazard order and assigns
  consecutive positions. Pilots that did not start are sent as `DNS` with a null
  position.
- **Corrections**: the plugin does not edit heats already sent. If results change
  after submission, use the DRI revision/correction flow.

## Security

- Secrets are stored in RotorHazard's persistent server configuration and loaded
  only into the admin-only Settings page as password fields. They are not exposed
  on public pages. Protect the server configuration file.
- Use dedicated API keys with the minimum scopes. Do not share keys between sandbox
  and production.
- The plugin never logs secrets or tokens and never exposes API keys to the
  browser.
- On RotorHazard versions that support quickbutton admin authentication, DRI
  buttons require admin login. Older versions (before that RHAPI feature) register
  the buttons without that check; keep the timer on a trusted network. Updating
  RotorHazard enables the admin check.

## Publishing and deployment

This repository is self-contained and can be published as its own plugin repository.
The version in `custom_plugins/dri/manifest.json` is the source of truth and must
match the release tag (`v0.3.1`).

The `.github/workflows/release.yaml` workflow runs on a `v*` tag:

1. checks that the tag is `v<version>`;
2. runs Ruff, pytest and RHFest v4.0.0;
3. builds `dri.zip` with `./scripts/build_zip.sh`;
4. creates the GitHub release with the ZIP attached.

Manual release:

```bash
./scripts/build_zip.sh
gh release create v0.3.1 dri.zip \
  --title "DRI Integration v0.3.1" \
  --notes-file CHANGELOG.md
```

The ZIP contains `dri/...`; the RotorHazard installer detects that path. If you
publish from another deployment repository, keep that path and the `dri.zip` name,
or set `zip_filename` in `manifest.json`.

## Development

RHFest v4 uses a native Python hook (no Docker). Python 3.12+ is recommended for
development:

```bash
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run prek run --all-files
```

Community validation uses
[RHFest](https://github.com/RotorHazard/rhfest-action) `v4.0.0`; the `RHFest`
workflow and `release.yaml` are included in `.github/workflows/`.

## Repository structure

```text
./
  custom_plugins/dri/   # plugin code and manifest
  scripts/build_zip.sh  # clean ZIP for the RotorHazard installer
  tests/                # tests without RotorHazard dependencies
  .github/workflows/    # lint, RHFest v4 and release
  pyproject.toml        # development and Ruff
  uv.lock
  CHANGELOG.md
```

## License

MIT. See `LICENSE`.
