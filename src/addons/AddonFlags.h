#pragma once
#include <atomic>

// Switches added by the "addons" fork. Header-only on purpose: the SteamController
// library and the probes read these without linking anything new, and keeping
// all of the fork's state in src/addons/ is what lets upstream changes merge in
// cleanly on every build.
//
// Read from the controller's read and rumble threads, written from the UI
// thread, hence atomics. Relaxed is enough: a frame or two of the old value
// after a toggle is not observable.
namespace AddonFlags {

// Off: every trackpad reads as untouched — no cursor, no scroll, no pad
// directions, no clicks, no taps. The sticks, buttons and triggers are untouched.
inline std::atomic<bool> trackpadsEnabled{true};

// Off: the controller does not vibrate at all — no trackpad click/tick feedback,
// no trigger clicks, and no game rumble.
inline std::atomic<bool> hapticsEnabled{true};

inline bool Trackpads() { return trackpadsEnabled.load(std::memory_order_relaxed); }
inline bool Haptics()   { return hapticsEnabled.load(std::memory_order_relaxed); }

}  // namespace AddonFlags
