"""SteamlessController for Linux (CachyOS / Arch).

Uses the 2026 Steam Controller without Steam: takes the controller over from
the kernel's hid-steam driver (which steps aside while an app holds the
controller's hidraw node, the way it does for Steam), switches off lizard mode,
and presents it to games as an Xbox 360 pad, with the right trackpad as a mouse
and the left as a scroll wheel.

BUILD_TAG is replaced by the release build with the GitHub release tag this
package ships in; the update checker compares it with the latest release.
"""

APP_NAME = "SteamlessController"
BUILD_TAG = "dev"
UPDATE_REPO = "JC3901/SteamlessController"
