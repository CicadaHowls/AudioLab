# Linux PipeWire Backend (Phase 2)

**Status:** backend, systemd user service and the Linux UI path are implemented and
covered by tests; waiting for real-headset validation before EasyEffects is retired.
**Engine:** PipeWire `libpipewire-module-filter-chain` (no EasyEffects dependency, no root daemon).
**Code:** [`src/audiolab/integrations/pipewire.py`](../src/audiolab/integrations/pipewire.py),
[`src/audiolab/services/audio_backend.py`](../src/audiolab/services/audio_backend.py)
**Tests:** [`tests/test_pipewire.py`](../tests/test_pipewire.py), [`tests/test_pipewire_ui.py`](../tests/test_pipewire_ui.py), [`tests/test_spotify_mpris.py`](../tests/test_spotify_mpris.py), [`tests/test_spotify_genres.py`](../tests/test_spotify_genres.py)

## What this backend does

- Converts an existing `EqualizerProfile` (10 graphic bands, enabled parametric
  peaking bands, preamp) into a validated `NativeEngineConfig`.
- Renders that config as a standalone PipeWire filter-chain configuration:
  - one `bq_peaking` built-in node per rendered band (graphic bands use Q 1.4,
    parametric bands use their own Q). All 10 graphic bands are always rendered,
    even at 0 dB, so the graph layout is stable: enabled parametric bands follow
    them and disabled ones are omitted;
  - a `bq_raw` gain node for preamp (`b0 = 10^(preamp_db/20)`), so the graph
    stays one-input/one-output per channel and PipeWire duplicates it for stereo;
  - an `Audio/Sink` input named `audiolab.eq_input` ("AudioLab Equalizer"), which
    applications play into;
  - a passive output stream named `audiolab.eq_output`, pinned to the sink that
    was default before applying (avoids a feedback loop when AudioLab's sink
    becomes default).
- `apply_profile()` starts/replaces the engine, waits for both nodes, and (by
  default) makes `audiolab.eq_input` the default sink so new audio goes through it.
- **In-place apply:** when the engine is already running with the same output
  target and band layout, `apply_profile()` does not restart it. It writes the
  new band gains to the live sink node with `pw-cli` (`band_N:Gain`), compensates
  any preamp difference with `audiolab.eq_output` volume (`10^(delta/20)`, max
  +20 dB), rewrites the config/unit/log header and state, and returns status with
  `in_place: True`. A different target, a different band layout (for example
  enabling a parametric band), a preamp change beyond the volume range, a state
  written by an older version, a broken/missing output link or failing `pw-cli`
  falls back to the full restarting apply.
- `list_output_devices()` returns the PipeWire `Audio/Sink` devices a profile
  can target (AudioLab's own sink excluded, hardware default first).
- `move_streams_to_audiolab()` moves playback streams that are still linked to
  another sink (for example an old Easy Effects sink or HDMI) onto
  `audiolab.eq_input`: pulse-compatible streams via `pactl move-sink-input`
  (matching `object.id` from `pactl list sink-inputs` to the PipeWire node),
  PipeWire-native streams by re-writing links with `pw-link`. It waits briefly
  and confirms each stream actually ended up linked only to AudioLab's sink, so
  an incomplete move is reported as a failure instead of a success.
- `bypass_engine()` stops the engine, disables the service, and restores the
  previous default sink, but only if AudioLab's sink is still the active default.
- On any apply failure (early process exit, node timeout, default switch
  failure) the engine is stopped/disabled, the default is restored if it was
  changed, state is cleared, and `PipeWireError` is raised with the engine log
  tail when useful.
- Does not write to `~/.config/pipewire` or `/etc`; no root is required.

### systemd user service mode

When a systemd user manager is reachable (the normal case on a Linux desktop
session), the engine is hosted by the user unit `audiolab-eq.service` instead of
a direct child process:

- `apply_profile()` writes the unit, runs `daemon-reload`, `enable` and
  `restart`, then records the unit's live `MainPID` in `state.json`.
- `ExecStart` runs `pipewire -c <generated config>`; a generated `ExecStartPost`
  hook (`python -m audiolab.integrations.pipewire poststart`) re-selects
  AudioLab's sink as the default after a start (e.g. at login), but only when
  the state says the profile should be default and the current default is still
  the previous device, the engine target, or AudioLab's sink — it never
  overrides a device the user picked later.
- The unit is `PartOf=pipewire.service`, so it restarts with PipeWire.
- `bypass_engine()` runs `disable --now`: a bypassed engine stays off after the
  next login until the user applies a profile again.
- `AUDIOLAB_PIPEWIRE_NO_SERVICE=1` (or `use_service=False`, or CLI `--no-service`)
  forces the direct child-process mode, which is also what tests use.

## Generated files

Engine files follow AudioLab's config root (on Linux `~/.config/AudioLab`); the
unit follows `$XDG_CONFIG_HOME` (default `~/.config`):

| File | Purpose |
|---|---|
| `pipewire/audiolab-eq.conf` | Complete generated config passed to `pipewire -c`. Overwritten on each apply. |
| `pipewire/state.json` | PID (unit `MainPID` in service mode), mode, profile name and full `profile_dict` (the profile actually applied), previous default sink, output target, make-default flag, apply time. Removed on bypass and on failed apply. |
| `pipewire/engine.log` | Engine output/errors (unit `StandardOutput`/`StandardError` append here in service mode). |
| `systemd/user/audiolab-eq.service` | Generated systemd user unit (service mode only). |

## Requirements

- Linux with PipeWire and WirePlumber (tested on PipeWire 1.6.12 / Fedora 45 KDE).
- `pipewire`, `pw-dump`, `wpctl` on `PATH` (`pw-cli`, `pw-link` are optional
  diagnostics). `systemctl` is used when available.
- Python 3.11+; the backend module itself uses only the standard library.
  Running the existing test suite needs `numpy`, `pytest` and (for UI tests)
  `PySide6` + `pytest-qt`.

## Backend selection

`audiolab.services.audio_backend.audio_backend()` returns `pipewire` on Linux
and `apo` elsewhere. Set `AUDIOLAB_BACKEND=apo|pipewire` to override (the test
suite pins `apo` so the Windows/Equalizer APO tests keep running on Linux, and
the PipeWire UI tests opt in to `pipewire`).

## CLI usage

From the AudioLab repository:

```bash
# One-time dev setup for the backend (no PySide6 required for these tests):
python3 -m venv .venv
.venv/bin/pip install numpy pytest

# Check tools, version and whether the engine is running:
PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire diagnose

# Inspect the generated config without touching audio:
PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire render my-profile.json

# Apply an exported profile JSON (single profile object, or profiles.json with
# --profile-name "Profile Name"). This makes AudioLab's sink the default sink:
PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire apply my-profile.json

# Safety/testing options:
#   --no-default              start the engine but do not switch the default sink
#   --target-sink SINK_NAME   pin processed audio to a specific sink
#   --wait SECONDS            node wait timeout (default 5)
#   --no-service              run a direct child process instead of the user service

# Show status:
PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire status

# Stop the engine, disable the service and restore the previous default sink:
PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire bypass

# systemd hook (run by the unit itself):
PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire poststart

# List output devices a profile can target, and move playing apps onto the EQ sink:
PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire devices
PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire move-streams
```

An exported AudioLab profile JSON looks like:

```json
{
  "name": "My Profile",
  "device_id": "arctis_nova_7",
  "graphic_gains": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
  "parametric_bands": [],
  "preamp_db": -3.0
}
```

Apply notes:

- When `apply` makes AudioLab's sink default, apps that are already playing and
  follow the default target should move to `audiolab.eq_input`. Apps pinned to a
  specific sink (for example, Spotify explicitly routed to an EasyEffects sink)
  stay on that sink until moved or restarted — move their output to
  **AudioLab Equalizer** if you want them equalized.
- The engine output is pinned to the sink that was default before AudioLab was
  applied. If you later change hardware sinks in KDE, re-apply so the engine
  picks up the new target.
- After the engine nodes appear, Apply verifies that `audiolab.eq_output` is
  linked (in the PipeWire graph) to the target sink and to nothing else. If
  WirePlumber routes the output to another sink — typically a "smart filter"
  such as **EasyEffects with "Process all outputs" enabled**, which intercepts
  streams aimed at the hardware sink — Apply fails, stops and disables the
  engine, restores the previous default sink, clears state and reports the
  interception. Stop EasyEffects (or disable its "Process all outputs" option)
  before applying AudioLab; with both running, EasyEffects' own output follows
  the new default sink back into AudioLab and audio loops.
- Applying a new profile restarts the engine (service `restart` or a replaced
  child process); expect a brief gap on AudioLab's virtual sink.
- In service mode, `systemctl --user status audiolab-eq.service` and
  `journalctl --user -u audiolab-eq.service` are the first troubleshooting stops;
  the engine log is at `pipewire/engine.log` (refreshed with a profile header on
  each Apply; pipewire's own warnings/errors are appended there, and a clean
  start logs nothing). If the engine crashes, systemd restarts it
  (`Restart=on-failure`) and `poststart` makes AudioLab's sink default again.

## Linux UI

`AudioLabWindow` uses the PipeWire backend when `uses_pipewire()` is true:

- **Apply to PipeWire** applies the current profile through the engine (service
  mode when available) and reports the target device and EQ sink. When the
  engine was updated in place the Status box says "Applied <profile> (no
  restart)" and the dialog explains that playback kept going.
- **Output device picker** (Troubleshooting > AudioLab PipeWire engine) lists
  the output devices PipeWire reports (description shown, sink name in the
  tooltip) plus a "Refresh devices" button. Choosing a device while the engine is
  running re-applies the current profile to that device immediately; while it is
  stopped the choice is used by the next Apply. While a running engine's target
  device is missing, the picker shows "(not connected) <sink>".
- **USB replug / device auto-recovery:** when the running engine's output device
  disappears (for example the Arctis dongle is unplugged), Status shows
  "output device is NOT connected - plug it back in; AudioLab will re-apply
  automatically" and nothing is re-applied while it is gone. When the device
  reappears on a later 5 s status check, AudioLab automatically re-applies the
  engine's running profile to that same device (in place when possible,
  otherwise a full apply) and reports "Output device reconnected - re-applied
  <profile>". If that attempt fails it retries on the next status check.
- **Move playing apps to AudioLab Equalizer** (engine box) calls
  `move_streams_to_audiolab()` and shows the result in the Status pill ("Moved
  through AudioLab Equalizer: Spotify, Firefox", partial failures, errors or
  "No playing apps needed moving"); the verdict stays until the next action.
- **Startup sync:** when AudioLab opens while the engine is running, the editor
  loads the profile the engine is actually running (from the engine state's
  `profile_dict`, or a saved profile with the same name) instead of showing a
  flat default. Opening the window never re-applies anything.
- **Bypass EQ / Restore EQ** stops the engine and returns audio to the real
  device; Restore re-applies the saved profile. A failed restore keeps the
  Restore button and the saved profile so it can be retried.
- **Status** (refreshed every 5 s) shows engine state, mode, profile, output
  target, whether AudioLab's sink is the default, and a service-not-enabled
  warning. A failed apply is shown in the error colour with the `PipeWireError`
  message.
- **Troubleshooting** lists the engine config/log/unit paths with an "Open
  engine folder" button, a PipeWire engine box, and diagnostics that report
  tool availability, engine state, default-sink state, missed service enable,
  a running EasyEffects sink (which can intercept the engine output), and
  recent engine log lines when the engine is down. "Export diagnostics
  report" writes `pipewire_status` instead of `apo_status`.
- **Check audio is affected** writes the full diagnostics to **Status details**
  (scrolled into view) and puts a one-line verdict in the always-visible Status
  pill ("Audio check PASS: ..." or "Audio check NEEDS ATTENTION: <first failing
  check> ..."). The verdict stays there until the next explicit action; the 5 s
  status refresh no longer overwrites it.
- **Measure effect (tone)** (main Status box and Troubleshooting) is the Linux
  measured check: it applies a quiet (-12 dB @ 1 kHz) and a loud (+12 dB @
  1 kHz) test profile through the running engine, plays a 1 kHz tone into
  `audiolab.eq_input`, captures the output device's monitor with `pw-cat`,
  measures the 1 kHz level with a Goertzel filter, and passes when loud − quiet
  is at least 8 dB. The profile that was running (from the engine state) is
  restored afterwards. The PASS/FAIL result appears in the Status pill, under
  Status details (scrolled into view) and in a result dialog; failures (engine
  stopped, EasyEffects conflict, missing device/tools, capture or restore
  error) are reported the same way. Each result is appended to the measurement
  history (`measurements.json`, shared with the Windows history UI: the
  "Measurement history" button is available on Linux too, and the Status line
  shows the last result for the current output device). CLI: `pipewire verify
  [fallback-profile.json]`.
- **A/B test sound (obvious)** plays four 3 s 1 kHz tones through the engine,
  alternating LOUD (+12 dB @ 1 kHz, preamp -3 dB) and QUIET (-12 dB @ 1 kHz)
  test profiles; the tone is played with `pw-play --target audiolab.eq_input`
  so it always goes through the engine. The test finishes and restores the
  engine's previous profile automatically, or immediately when **Stop A/B
  test** is clicked.
- **Live A/B (your music)** (Personalize tab) alternates the running engine
  between YOUR EQ and FLAT (no EQ) every 5 s while the user's music keeps
  playing (up to 24 switches), then restores; clicking Stop restores
  immediately. Switching is **in place, without restarting the engine**: PipeWire's
  filter-chain exposes every band's controls on the live sink node
  (`pw-cli enum-params <audiolab.eq_input> Props` → `band_N:Gain`), so
  `set_running_eq()` changes the band gains at runtime (the music keeps playing,
  no gap). The engine's built-in preamp (a `bq_raw` node) cannot be changed at
  runtime, so its effect is cancelled for FLAT by scaling the playback stream
  volume (`audiolab.eq_output` Props `volume` = `10^(preamp/20)`; e.g. 1.2589
  for a −2 dB preamp), which keeps YOUR EQ and FLAT at matched loudness. If
  `pw-cli` or the controls are unavailable, live A/B falls back to applying
  `[A/B YOUR EQ]` / `[A/B FLAT]` test profiles (which restarts the engine, with
  a short gap) and the banner drops the "(no restart)" note.
- Both A/B modes show their state in a **banner in the Status box** (visible on
  every tab) and in the Status pill: current phase (loud/quiet or YOUR EQ/FLAT),
  a live countdown for live mode, and the restore result. Clicking Apply or
  Bypass during a test replaces the test. A/B requires the engine to be running
  (it tells you to click Apply first otherwise) and restores the profile saved
  in the engine state, so it stays correct even if the editor shows a different
  profile.
- **Auto-apply changes** re-applies the profile to the engine (debounced);
  it pauses during bypass and A/B. **Auto-switch game EQ** matches saved game
  profiles against running process names (on Linux read from `/proc`, so
  `game.exe` and extensionless names both work) and applies/restores them
  through the engine.
- Windows-only controls are hidden on Linux: APO target pattern and files
  boxes, Start with Windows, native engine export, Export APO config.

## Spotify profile switching (MPRIS)

Linux only (`auto_switch_spotify` setting, "Auto-switch EQ for Spotify" in
Options). Spotify is read over the session D-Bus MPRIS interface
(`org.mpris.MediaPlayer2.spotify`, `PlaybackStatus` + `Metadata`) with
`busctl --user --json=short get-property ...`; no playerctl, Python D-Bus
module, network access or Spotify account is needed
(`src/audiolab/services/spotify_mpris.py`).

- **Profile tags:** each profile can carry a `spotify_profile: true` flag
  ("Use the current EQ profile while Spotify plays"), a `spotify_artists:
  ["..."]` list and/or a `spotify_genres: ["..."]` list (comma-separated
  boxes). All are set in Troubleshooting > AudioLab PipeWire engine > "Spotify
  auto-switch profile tags" for the current profile and are saved with it (so
  they are included in profile export/import and `profiles.json`).
- **Selection:** while Spotify is `Playing`, precedence is: artist mapping
  (`spotify_artists`, exact match on Spotify's `xesam:artist`, case/whitespace
  insensitive) > genre mapping (`spotify_genres`, whole-word match such as
  "rock" → "hard rock", "rap" not matching "trap"; needs the optional Web API
  lookup below) > the plain `spotify_profile` tag. Nothing is applied while
  Spotify is paused, stopped, not running, or when no profile on the current
  headset is tagged.
- **Optional genre layer (plan B):** `src/audiolab/services/spotify_genres.py`
  resolves the playing track's genres. Artist names come from Spotify's MPRIS
  metadata (`xesam:artist`), and - when the user's own free Spotify developer
  app credentials exist in `~/.config/AudioLab/spotify_web_api.json`
  (`{"client_id": "...", "client_secret": "..."}`, mode 600, client-credentials
  flow, no user login or redirect) - from `GET /v1/tracks/{id}` for the track
  id in MPRIS (`mpris:trackid` / `xesam:url`), which is more reliable for
  collaboration tracks. The secret is never logged, shown in the UI or put in
  the repo; the token is kept in memory only. That Spotify step is best effort:
  a failure falls back to the MPRIS artist names, and without credentials no
  Spotify network call is made at all.
  **Genres come from the iTunes Search API** (`itunes.apple.com/search`, no
  account or key), because Spotify has removed the `genres` field from artist,
  album and search responses for new Web API apps (verified live: the artist
  objects returned only `external_urls`, `href`, `id`, `images`, `name`, `type`,
  `uri`). The lookup searches `<artist> <title>` in the US store, keeps results
  whose `artistName` matches the requested artist (exact title matches first),
  and uses their `primaryGenreName` (e.g. "Rock", "Hip-Hop/Rap", "R&B/Soul",
  "Electronic", "Pop"). A second query without the title runs when nothing
  matched. Results are cached in `genre_cache.json` (mode 600; Spotify track
  artist names 7 days, iTunes genres per artist 30 days; pre-iTunes cache
  entries without a `source` field are ignored) so repeated plays need no
  network after the first lookup per artist. Lookup only runs while Spotify
  plays and at least one saved profile on the current headset has genre tags;
  the tag box status line says "Genre lookup: on - artist names from your
  Spotify developer app (...), genres from the iTunes Search API (...)" or
  "Genre lookup: on - artist/title from Spotify's MPRIS metadata ... Optional:
  a Spotify developer app (...)". CLI: `PYTHONPATH=src .venv/bin/python -m
  audiolab.services.spotify_genres [track-id-or-link]` prints the genres (or
  the error) for a track or for whatever Spotify is playing, never the secret.
  Lookups run in a background `_SpotifyGenreWorker`; while a lookup for the
  current track is in flight the watcher shows "Looking up genres..." and
  waits instead of first applying the plain-tag profile. A failed lookup
  (rate limit, network, service error) is noted in the Spotify status line
  ("| genre lookup failed: ..."), is not retried for that track, and
  selection falls back to artist mapping / plain tag. A result for a track
  that is no longer playing is ignored.
- **Watcher:** a 3 s timer polls `get_spotify_playback()` and
  `select_spotify_profile()`. When the match changes it switches through the
  same `_activate_profile()` → `_apply_pipewire()` path as game switching (in
  place when the engine allows it); when Spotify stops (or no longer matches)
  the profile that was active before is re-applied. Turning the option off
  restores that profile and stops the timer.
- **Priority:** game profile > Spotify profile > default. Spotify switching is
  paused while a game profile is active, during A/B, measurement, bypass or
  output-device recovery, and while the engine is off; `spotify_status` under
  the Options row says why. A failed apply is forgotten and retried on the
  next poll; MPRIS/`busctl` errors are shown in that line without touching
  the engine.
- Enabling the checkbox requires at least one saved profile on the current
  headset with a Spotify tag or artist mapping (otherwise an information
  dialog explains how to tag one).

## Python API

```python
from audiolab.integrations.pipewire import (
    PipeWireError,
    apply_profile,
    bypass_engine,
    diagnose_pipewire,
    get_pipewire_status,
    list_output_devices,
    make_flat_profile,
    move_streams_to_audiolab,
    render_filter_chain,
    set_running_eq,
    verify_pipewire_effect,
)

status = apply_profile(profile)            # service mode when systemd --user works
status = apply_profile(profile, use_service=False)  # direct child process
config = render_filter_chain(profile)      # pure rendering, no side effects
status = get_pipewire_status()             # includes mode/service_active/service_enabled/target_sink/profile_dict
bypass_engine()                            # disable service + stop + restore previous default
result = verify_pipewire_effect(profile)   # measured PASS/FAIL (plays quiet/loud 1 kHz tones; restores running profile)
set_running_eq(profile, flat=True)         # in-place flat (no restart); flat=False restores the profile's EQ
devices = list_output_devices()            # [{"id", "name", "description", "is_default"}, ...]
apply_profile(profile, target_sink=devices[0]["name"])  # explicit output device (in place if layout matches)
moved = move_streams_to_audiolab()         # {"ok", "moved": [...], "failed": [...], "count"}
```

For a flat profile while keeping the sink alive, pass
`make_flat_profile(profile)` to `apply_profile()`.

## Verification performed

- Unit tests: `tests/test_pipewire.py` (48 tests) covers rendering (all 10
  graphic bands always rendered, stable layout, enabled/disabled parametric
  bands), validation, preamp math, target pinning, default-sink parsing, output
  device listing, apply/reapply/bypass lifecycle, failure rollback, output-link
  verification (smart-filter interception and missing link), conflicting-filter
  diagnostics (EasyEffects), missing-tool behavior, the fake systemd service
  lifecycle (enable/restart/disable, MainPID tracking, poststart rules),
  persisting the applied `profile_dict` in engine state, in-place apply (same
  PID/no restart, `pw-cli` gains, preamp raised or lowered via stream volume,
  restoring AudioLab as default, fallback on layout change / too-large preamp
  delta / old state without layout / failing `pw-cli`), status target
  presence/link reporting, Goertzel level measurement, measurement-profile
  construction, `verify_pipewire_effect` (PASS result, quiet/loud/restore order,
  restore after capture failure, engine-stopped error), `set_running_eq`
  (pw-cli band-gain and stream-volume commands in place, flat vs EQ values,
  engine-stopped and missing-pw-cli errors), `move_streams_to_audiolab` (pactl
  moves, pw-link fallback, nothing to move, streams that refuse to move,
  engine-stopped error, pactl parsing) and the `devices` CLI command.
- UI tests: `tests/test_pipewire_ui.py` (29 tests) drives `AudioLabWindow` on
  the PipeWire backend with an in-memory engine: apply, apply failure, bypass +
  restore, restore failure, diagnostics (including the conflicting-filter
  warning), tone A/B alternation and auto-finish, live A/B in-place EQ/flat
  switching without restarting the engine, live A/B fallback to restarting
  apply, engine-profile restore, A/B requiring a running engine, Apply
  replacing a test, auto-apply paused during A/B, diagnostics verdict in the
  Status box, measured-check PASS/failure/engine-stopped flows, auto-apply,
  game auto-switch, output picker (selection used at next Apply, moving the
  running engine immediately), dongle unplug/replug auto-recovery (including
  retry after a failed re-apply), Move-streams result reporting, in-place apply
  message, startup sync with the running engine profile, Spotify auto-switch
  (checkbox needs a tagged profile, artist mapping wins over the plain tag and
  restores when paused, plain-tag fallback, paused/not-running no-ops, pause
  while a game profile is active or during A/B/bypass/engine-off, apply failure
  retried, MPRIS error shown, turning it off restores, tag controls edit the
  current profile and sync on profile change, Spotify switch goes through the
  in-place apply path, genre layer: waits for a pending lookup instead of
  applying the plain tag, applies the genre-mapped profile with "(genre: ...)",
  handles a result delivered synchronously, skips lookups when no profile has
  genre tags, runs without a Spotify developer app and without a track id, no
  lookup while paused, ignores a stale result after the track changes, falls
  back to the plain tag and shows "genre lookup failed" on error without
  retrying that track, genre tag controls + genre lookup status text, enabling
  with only a genre-tagged profile).
- Unit tests: `tests/test_spotify_mpris.py` (19 tests) covers `busctl` JSON
  parsing (playback status, metadata, missing fields, track id from
  `mpris:trackid` / `xesam:url` / `spotify:track:` URI), read-only MPRIS
  queries via a fake `busctl` (metadata only fetched while Playing, missing
  player → `None`, other errors raised, metadata failure still reports
  playing), `select_spotify_profile` (artist mapping beats genre mapping beats
  the plain tag, tag fallback, artist case/spacing, paused/none, per-device),
  genre matching (whole-word, punctuation/case normalization, multi-word,
  "rap" not matching "trap"), term-list cleaning and profile round-trip/
  defaults of the Spotify fields.
- Unit tests: `tests/test_spotify_genres.py` (30 tests) covers local
  credentials (missing file, malformed JSON, missing fields, secret hidden in
  `repr` and error text), Spotify track artist names (`_spotify_track` faked:
  names fetched, cached in `genre_cache.json` with mode 600, cached second
  call makes no request, stale and pre-iTunes cache entries ignored,
  `use_cache=False` neither reads nor writes the cache), iTunes genre picking
  (artist and title matching, case/whitespace normalization, partial artist
  names, unrelated results never guessed, remix titles still accepted),
  `lookup_artist_genres` (query term, caching and reuse across songs, retry
  without the title, empty results cached, stale/foreign cache entries
  ignored, no cache writes with `use_cache=False`), `lookup_genres` (MPRIS
  artists without Spotify credentials, Spotify track names preferred when
  credentials exist, Spotify failure falls back to MPRIS names, track id with
  no artist, iTunes errors raised, non-playing/empty metadata skipped),
  readable HTTP/network errors (bad credentials, 429, 5xx, unreachable,
  generic iTunes errors without credential wording), token request (POST
  `grant_type=client_credentials`, Basic auth header, cached until near
  expiry, refreshed after expiry, missing token error) and the CLI (`main`),
  including track-id parsing from links/URIs.
- Full suite on Linux (offscreen Qt, `AUDIOLAB_BACKEND=apo` for the Windows
  tests): 237 passed. `tests/conftest.py` isolates `APPDATA`/`XDG_CONFIG_HOME`
  and stubs informational message boxes so headless runs never block.
- Live smoke test on PipeWire 1.6.12 with a temporary null sink (default sink
  left untouched): profile preamp -6 dB + +6 dB peaking at 1 kHz, Q 1.
  - 1 kHz input amplitude 0.1 → measured output 0.1000 (≈ 0 dB net: -6 dB preamp + 6 dB band)
  - 100 Hz input amplitude 0.1 → measured output 0.0503 (≈ -6 dB preamp, band negligible)
  - `bypass` stopped the engine and removed both AudioLab nodes; default sink stayed unchanged.
- Live read-only smoke of the Linux UI on the real session: window builds on
  the PipeWire backend, status reports the real default sink, and diagnostics
  list available tools and the stopped engine.
- Live validation on the Arctis Nova 7 (EasyEffects stopped): `apply` in service
  mode linked `audiolab.eq_output → alsa_output.usb-SteelSeries_Arctis_Nova_7-00.analog-stereo`,
  made `audiolab.eq_input` default, and Spotify followed to it. With the
  `Music - Pop` preset (preamp -1.5 dB, 9 bands) and the hardware volume at
  0.51, a tone played into `audiolab.eq_input` and captured from the hardware
  sink monitor matched the analytic filter response: 1 kHz peak 0.0995
  (expected 0.0995) and 100 Hz peak 0.0944 (expected 0.0944).
- Crash recovery on the live service: `kill -9` on the engine's MainPID made
  systemd restart it (`NRestarts=1`); `poststart` set `audiolab.eq_input` back
  as default, `audiolab.eq_output` re-linked to the Arctis, and Spotify followed
  back to AudioLab's sink.
- Known conflict found during validation: with EasyEffects running ("Process all
  outputs"), WirePlumber rewrote the engine output's target to
  `easyeffects_sink`, producing a feedback loop once AudioLab's sink became
  default. With EasyEffects stopped the target pin works; the link check now
  detects and rolls back this case. EasyEffects must be stopped before applying
  (and retired afterwards).
- Measured check on the live service (Arctis Nova 7, "Personal listening
  profile"): `pipewire verify` measured quiet -38.94 dBFS and loud -14.94 dBFS
  at 1 kHz, a 24.0 dB difference (PASS, threshold 8 dB), and restored the
  running profile.
- A/B on the live service through the real UI code path: tone A/B ran rounds
  1-4 (LOUD, QUIET, LOUD, QUIET) with the tone played into
  `audiolab.eq_input`, restored "Personal listening profile" and kept AudioLab
  as default.
- In-place live switching on the live service: `set_running_eq(profile, flat=True)`
  set all nine `band_N:Gain` controls to 0 and `audiolab.eq_output` volume to
  1.258925 (cancelling the −2 dB preamp); `flat=False` restored the nine gains
  exactly and volume 1.0. Engine MainPID, `NRestarts=0`, engine config mtime and
  default sink were unchanged throughout — the engine was never restarted.
  Live A/B driven through the real UI path stayed in place for every switch
  (YOUR EQ ↔ FLAT) and on Stop, with no engine apply/restart.
- In-place profile Apply on the live service: the first apply after the stable
  10-band rendering change restarted the engine once (PID 122484, 10 band nodes
  in the config, state `bands_layout` length 10, `engine_preamp_db` -2.0). A
  tweaked copy of "Personal listening profile" then applied in place (`in_place:
  True`, same MainPID, `NRestarts=0`, service untouched, config rewritten), and
  applying the original profile back also stayed in place. Live controls after:
  `band_1..10` gains 2/2/1/0/-0.2/-0.5/-1/-1/-2/-2 and `audiolab.eq_output`
  volume 1.0 (preamp unchanged at -2 dB); the saved `profiles.json` was untouched.
- Move-streams on the live session: a test `paplay` stream pinned to the HDMI
  sink was moved by `pipewire move-streams` (`count: 1`, `moved:
  ["/tmp/opencode/quiet-tone.wav"]`) and was immediately linked to
  `audiolab.eq_input`; the running engine's own streams were left alone. With
  everything already on AudioLab's sink, `move-streams` reports `count: 0`.
- Live UI read-only check after restarting AudioLab: the picker lists the HDMI
  and Arctis Nova 7 devices with the Arctis selected, the editor opens on
  "Personal listening profile" with its slider values and -2.0 dB preamp, the
  Status line reports the engine running on the Arctis with AudioLab as default,
  and the "Move playing apps..." and "Measurement history" buttons are present.
- Spotify MPRIS read-only live check: `get_spotify_playback()` read the real
  Flatpak Spotify on the session bus (`status` Paused, no metadata fetched
  while paused); the one saved profile has no Spotify tags so selection
  returns nothing and nothing is applied. After restarting AudioLab, the new
  "Auto-switch EQ for Spotify" checkbox (off by default), the status line
  ("Automatic Spotify switching is off.") and the profile tag controls are
  present and the engine was untouched. A live Spotify *playing* switch was
  not triggered automatically during validation; the selection/watcher logic
  is covered by the fake-MPRIS unit and UI tests.
- Spotify genre layer on the reference machine (live): the user's Spotify
  developer app credentials were saved locally (`spotify_web_api.json`, mode
  600) and the real API was exercised from the CLI. The token request and
  `GET /v1/tracks/{id}` succeed (The Weeknd, Rick Astley), but Spotify's artist
  object has no `genres` field at all (also absent from album and search
  responses), so genres now come from iTunes Search. Live CLI results:
  `.../track/0VjIjW4GlUZAMYd2vXMi3b` → `Genres: electronic, r&b/soul` (track
  artists The Weeknd via Spotify, cached in `genre_cache.json` mode 600), and
  `.../track/4cOdK2wGLETKBW3PvgPWqT` → `Genres: pop`. MusicBrainz search was
  tried first and was returning 503 "currently busy" (search shedding), so it
  is not used. The old `spotify_web_cache.json` (empty-genre entries from the
  removed artist-genres code) was deleted. The restarted UI shows the Spotify
  tag box with `rock, metal, hard rock, alternative rock, punk` for "Spotify -
  Rock" and the status "Genre lookup: on - artist names from your Spotify
  developer app (...), genres from the iTunes Search API (Spotify no longer
  returns genres to new apps). Looked up only while Spotify plays and cached
  locally." The live watcher was verified by the user with plan A; a real
  playing track's genre-driven switch is exercised through the same code path
  as artist switching and covered by the fake-worker UI tests.

## Not in this milestone / next steps

- **Real-headset validation** on the Arctis Nova 7 (game/Discord/Spotify/browser,
  bypass, USB hotplug, profile change while playing, logout/login restart),
  then retiring EasyEffects.
- **Tone A/B and the measured check** still restart the engine between quiet
  and loud phases (`verify` also plays the tone once per phase with no
  crossfade); normal Apply/profile changes update in place when the band layout
  is unchanged.
- **Spotify genre lookup:** genres come from the iTunes Search API because
  Spotify no longer returns artist genres to new Web API apps; iTunes gives
  one coarse primary genre per song, and its results are keyed per artist
  (cached 30 days), so a track can occasionally get a slightly off genre or
  none at all (for example classical/soundtrack). Artist mappings and the
  plain Spotify tag remain the fallbacks.
- **Word/region-aware Spotify title matching** is not done; artist matching is
  exact (case/whitespace-insensitive) against Spotify's `xesam:artist` list.
- **Formats other than stereo** (currently fixed 2-channel `FL FR`).
