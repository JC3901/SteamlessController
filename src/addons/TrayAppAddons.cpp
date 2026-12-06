// TrayApp's addon hooks: the three tray switches and the update checker.
// Members of TrayApp so they can raise balloons, but kept in their own file so
// the upstream TrayApp.cpp carries only a few one-line calls into here.
#include "app/TrayApp.h"
#include "app/EventLog.h"
#include "addons/Addons.h"
#include <memory>

void TrayApp::AddonsInit() {
    // Twice a day for a tray app that stays up for weeks; the launch check is
    // the one most people will ever see.
    SetTimer(m_hwnd, IDT_ADDON_UPDATE, ADDON_UPDATE_MS, nullptr);
    if (Addons::UpdateCheckEnabled())
        Addons::CheckForUpdateAsync(m_hwnd, WM_ADDON_UPDATE, /*manual=*/false);
}

bool TrayApp::AddonsHandleMessage(UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_COMMAND) {
        switch (LOWORD(wp)) {
        case IDM_ADDON_TRACKPADS:
            AddonFlags::trackpadsEnabled = !AddonFlags::Trackpads();
            EventLog::Write("USER: trackpads %s", AddonFlags::Trackpads() ? "enabled" : "disabled");
            Addons::Save();
            return true;
        case IDM_ADDON_HAPTICS:
            AddonFlags::hapticsEnabled = !AddonFlags::Haptics();
            EventLog::Write("USER: haptic vibration %s", AddonFlags::Haptics() ? "enabled" : "disabled");
            Addons::Save();
            return true;
        case IDM_ADDON_UPDATECHECK:
            Addons::SetUpdateCheckEnabled(!Addons::UpdateCheckEnabled());
            EventLog::Write("USER: update check %s", Addons::UpdateCheckEnabled() ? "enabled" : "disabled");
            Addons::Save();
            // Turning it on is also the "check now" button: answer straight
            // away, including when there is nothing new.
            if (Addons::UpdateCheckEnabled())
                Addons::CheckForUpdateAsync(m_hwnd, WM_ADDON_UPDATE, /*manual=*/true);
            return true;
        default:
            return false;
        }
    }

    if (msg == WM_TIMER && wp == IDT_ADDON_UPDATE) {
        if (Addons::UpdateCheckEnabled())
            Addons::CheckForUpdateAsync(m_hwnd, WM_ADDON_UPDATE, /*manual=*/false);
        return true;
    }

    if (msg == WM_ADDON_UPDATE) {
        std::unique_ptr<Addons::UpdateResult> r(reinterpret_cast<Addons::UpdateResult*>(lp));
        if (!r) return true;
        if (r->ok && r->newer) {
            // Once per tag per session: the twice-daily timer must not nag.
            if (!r->manual && m_addonUpdateNotified == r->latestTag) return true;
            m_addonUpdateNotified = r->latestTag;
            m_addonUpdateUrl      = r->pageUrl;
            // Shown even with notifications off: this switch is its own opt-in.
            ShowAlertBalloon(L"Update available: " + r->latestTag,
                             std::wstring(L"You have ") + Addons::BuildTag()
                                 + L". Click here to open the download page.",
                             BalloonAction::OpenUpdate, NIIF_INFO);
        } else if (r->manual) {
            if (r->ok)
                ShowAlertBalloon(L"You're up to date",
                                 std::wstring(L"This is the latest build (") + r->latestTag + L").",
                                 BalloonAction::None, NIIF_INFO);
            else
                ShowAlertBalloon(L"Couldn't check for updates",
                                 r->error.empty() ? std::wstring(L"GitHub did not answer.") : r->error,
                                 BalloonAction::None, NIIF_WARNING);
        }
        return true;
    }

    return false;
}
