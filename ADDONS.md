# Addons in this fork

Three extra switches in the tray panel, under Show Notifications:

| Switch | Off means |
|---|---|
| **Trackpads** | Both trackpads are ignored: no cursor, scroll, pad directions, clicks or taps. Sticks, buttons and triggers still work. |
| **Haptic Vibration** | The controller doesn't vibrate at all: no trackpad clicks/ticks, no trigger clicks, no game rumble. |
| **Check for Updates** | No update check. When on, the app checks this fork's GitHub releases at launch and twice a day. If there's a newer build, it shows a notification that opens the download page. Turning it on also checks straight away. |

The settings are stored in `HKCU\Software\SteamlessController\Addons`, separately from upstream's settings.

## How the addons stay in every build

`.github/workflows/addons.yml` runs daily. It merges upstream `ddeverill/SteamlessController` into this fork, then builds the app and installer and publishes a release. The addon code is in `src/addons/`, and upstream files get only a few hook lines, so merges almost never conflict. If one does, the workflow opens an issue and doesn't build anything.

The installer is unsigned, so SmartScreen may ask you to confirm (More info → Run anyway).

## CachyOS / Linux

`linux/` holds a Linux version of the app with the same addon switches. The workflow builds it as an Arch package and attaches it to every release. See `linux/README.md`.
