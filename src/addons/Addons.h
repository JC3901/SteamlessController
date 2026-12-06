#pragma once
#include <Windows.h>
#include <string>
#include "addons/AddonFlags.h"

// The fork's own settings and its update checker. Kept out of TrayApp so the
// upstream files carry only a handful of hook lines.
namespace Addons {

// Stored under HKCU\Software\SteamlessController\Addons, apart from the
// upstream settings so neither side's migrations can touch the other's.
void Load();
void Save();

bool UpdateCheckEnabled();
void SetUpdateCheckEnabled(bool on);

// What this build calls itself (the release tag it was built for, or "dev"
// for a local build) and which GitHub repository it looks for releases in.
const wchar_t* BuildTag();
const wchar_t* UpdateRepo();

struct UpdateResult {
    bool         ok        = false;  // the request worked and a tag came back
    bool         newer     = false;  // that tag is not the one we were built as
    bool         manual    = false;  // asked for by the user, so say "up to date" too
    std::wstring latestTag;
    std::wstring pageUrl;            // the release page to open
    std::wstring error;
};

// Asks GitHub for the latest release on a background thread, then posts `msg`
// to `hwnd` with LPARAM = UpdateResult* (the receiver deletes it).
void CheckForUpdateAsync(HWND hwnd, UINT msg, bool manual);

}  // namespace Addons
