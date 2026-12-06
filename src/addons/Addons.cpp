#include "addons/Addons.h"
#include "app/EventLog.h"
#include <winhttp.h>
#include <atomic>
#include <string>
#include <thread>

// Set by CMake (see the addons block in CMakeLists.txt). The defaults are what a
// plain local build gets: it calls itself "dev" and looks at the fork the
// workflow publishes to, which the build passes in from GITHUB_REPOSITORY.
#ifndef ADDONS_BUILD_TAG
#define ADDONS_BUILD_TAG "dev"
#endif
#ifndef ADDONS_UPDATE_REPO
#define ADDONS_UPDATE_REPO "ddeverill/SteamlessController"
#endif

namespace Addons {
namespace {

constexpr wchar_t kKey[] = L"Software\\SteamlessController\\Addons";

std::atomic<bool> g_updateCheck{true};

DWORD ReadDw(HKEY key, const wchar_t* name, DWORD def) {
    DWORD val = 0, size = sizeof(val), type = 0;
    if (RegQueryValueExW(key, name, nullptr, &type, reinterpret_cast<BYTE*>(&val), &size) == ERROR_SUCCESS
            && type == REG_DWORD)
        return val;
    return def;
}

void WriteDw(HKEY key, const wchar_t* name, DWORD val) {
    RegSetValueExW(key, name, 0, REG_DWORD, reinterpret_cast<const BYTE*>(&val), sizeof(val));
}

std::wstring Widen(const std::string& s) {
    if (s.empty()) return {};
    const int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
    std::wstring w(static_cast<size_t>(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), w.data(), n);
    return w;
}

// The value of a top-level string field. GitHub's release JSON is flat enough
// at the top that the first occurrence of "tag_name" is the release's own.
std::string JsonString(const std::string& json, const char* field) {
    const std::string needle = std::string("\"") + field + "\"";
    size_t p = json.find(needle);
    if (p == std::string::npos) return {};
    p = json.find(':', p + needle.size());
    if (p == std::string::npos) return {};
    p = json.find('"', p);
    if (p == std::string::npos) return {};
    std::string out;
    for (size_t i = p + 1; i < json.size(); ++i) {
        const char c = json[i];
        if (c == '\\' && i + 1 < json.size()) { out.push_back(json[++i]); continue; }
        if (c == '"') return out;
        out.push_back(c);
    }
    return {};
}

// GET https://api.github.com/<path>. Returns the HTTP status, 0 on a transport
// failure (with `error` filled in).
DWORD HttpsGet(const std::wstring& path, std::string& body, std::wstring& error) {
    DWORD status = 0;
    HINTERNET session = WinHttpOpen(L"SteamlessController-UpdateCheck/1.0",
                                    WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
                                    WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    if (!session)  // Windows before 8.1 has no automatic proxy type
        session = WinHttpOpen(L"SteamlessController-UpdateCheck/1.0",
                              WINHTTP_ACCESS_TYPE_DEFAULT_PROXY,
                              WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    HINTERNET connect = session ? WinHttpConnect(session, L"api.github.com",
                                                 INTERNET_DEFAULT_HTTPS_PORT, 0) : nullptr;
    HINTERNET request = connect ? WinHttpOpenRequest(connect, L"GET", path.c_str(), nullptr,
                                                     WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES,
                                                     WINHTTP_FLAG_SECURE) : nullptr;
    if (request) {
        WinHttpSetTimeouts(request, 10000, 10000, 10000, 15000);
        const wchar_t* headers = L"Accept: application/vnd.github+json\r\n";
        if (WinHttpSendRequest(request, headers, static_cast<DWORD>(-1L),
                               WINHTTP_NO_REQUEST_DATA, 0, 0, 0)
                && WinHttpReceiveResponse(request, nullptr)) {
            DWORD size = sizeof(status);
            WinHttpQueryHeaders(request, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                                WINHTTP_HEADER_NAME_BY_INDEX, &status, &size, WINHTTP_NO_HEADER_INDEX);
            for (;;) {
                DWORD avail = 0;
                if (!WinHttpQueryDataAvailable(request, &avail) || avail == 0) break;
                std::string chunk(avail, '\0');
                DWORD read = 0;
                if (!WinHttpReadData(request, chunk.data(), avail, &read) || read == 0) break;
                body.append(chunk.data(), read);
                if (body.size() > 4 * 1024 * 1024) break;  // a release is a few KB
            }
        }
    }
    if (status == 0)
        error = L"network error " + std::to_wstring(GetLastError());
    if (request) WinHttpCloseHandle(request);
    if (connect) WinHttpCloseHandle(connect);
    if (session) WinHttpCloseHandle(session);
    return status;
}

}  // namespace

const wchar_t* BuildTag()   { return L"" ADDONS_BUILD_TAG; }
const wchar_t* UpdateRepo() { return L"" ADDONS_UPDATE_REPO; }

bool UpdateCheckEnabled()         { return g_updateCheck.load(); }
void SetUpdateCheckEnabled(bool on) { g_updateCheck.store(on); }

void Load() {
    HKEY key;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, kKey, 0, KEY_READ, &key) != ERROR_SUCCESS) {
        EventLog::Write("ADDONS: defaults (trackpads on, haptics on, update check on), build %ls, repo %ls",
                        BuildTag(), UpdateRepo());
        return;
    }
    AddonFlags::trackpadsEnabled = ReadDw(key, L"TrackpadsEnabled", 1) != 0;
    AddonFlags::hapticsEnabled   = ReadDw(key, L"HapticsEnabled",   1) != 0;
    g_updateCheck                = ReadDw(key, L"UpdateCheck",      1) != 0;
    RegCloseKey(key);
    EventLog::Write("ADDONS: trackpads %s, haptics %s, update check %s, build %ls, repo %ls",
                    AddonFlags::Trackpads() ? "on" : "off",
                    AddonFlags::Haptics()   ? "on" : "off",
                    UpdateCheckEnabled()    ? "on" : "off",
                    BuildTag(), UpdateRepo());
}

void Save() {
    HKEY key;
    if (RegCreateKeyExW(HKEY_CURRENT_USER, kKey, 0, nullptr, 0, KEY_SET_VALUE, nullptr,
                        &key, nullptr) != ERROR_SUCCESS)
        return;
    WriteDw(key, L"TrackpadsEnabled", AddonFlags::Trackpads() ? 1 : 0);
    WriteDw(key, L"HapticsEnabled",   AddonFlags::Haptics()   ? 1 : 0);
    WriteDw(key, L"UpdateCheck",      UpdateCheckEnabled()    ? 1 : 0);
    RegCloseKey(key);
}

void CheckForUpdateAsync(HWND hwnd, UINT msg, bool manual) {
    std::thread([hwnd, msg, manual] {
        auto* r   = new UpdateResult;
        r->manual = manual;
        const std::wstring repo = UpdateRepo();
        r->pageUrl = L"https://github.com/" + repo + L"/releases/latest";

        std::string body;
        const DWORD status = HttpsGet(L"/repos/" + repo + L"/releases/latest", body, r->error);
        if (status == 200) {
            r->latestTag = Widen(JsonString(body, "tag_name"));
            r->ok        = !r->latestTag.empty();
            r->newer     = r->ok && r->latestTag != BuildTag();
            if (!r->ok) r->error = L"no tag in the reply";
        } else if (status == 404) {
            r->error = L"no releases published yet";
        } else if (status != 0) {
            r->error = L"HTTP " + std::to_wstring(status);
        }

        EventLog::Write("UPDATE: %ls — latest %ls, this build %ls%s%ls",
                        repo.c_str(),
                        r->latestTag.empty() ? L"?" : r->latestTag.c_str(),
                        BuildTag(),
                        r->error.empty() ? "" : ", ",
                        r->error.c_str());
        if (!PostMessageW(hwnd, msg, 0, reinterpret_cast<LPARAM>(r)))
            delete r;
    }).detach();
}

}  // namespace Addons
