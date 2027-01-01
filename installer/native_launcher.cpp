// A119 Windows x64 launchers. Build once from the generated host_seal.h, /MT.
// Only the three stable filenames select a mode; no arbitrary module or shell.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <shobjidl.h>
#include <bcrypt.h>
#include <cstdint>
#include <string>
#include <vector>
#include <array>
#include <algorithm>
#include <iterator>
#include "host_seal.h"

#pragma comment(lib, "bcrypt.lib")
#pragma comment(lib, "shell32.lib")
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "uuid.lib")
#pragma comment(lib, "user32.lib")

static std::wstring quote(const std::wstring& v) {
    std::wstring out = L"\"";
    unsigned slashes = 0;
    for (wchar_t ch : v) {
        if (ch == L'\\') { ++slashes; continue; }
        if (ch == L'"') {
            out.append(2 * slashes + 1, L'\\');
            out.push_back(ch);
        } else {
            out.append(slashes, L'\\');
            out.push_back(ch);
        }
        slashes = 0;
    }
    out.append(2 * slashes, L'\\');
    out += L"\"";
    return out;
}

static bool ordinary_dir(const std::wstring& dir) {
    if (dir.size() < 3 || dir[1] != L':' || dir[2] != L'\\') return false;
    size_t at = 3;
    while (true) {
        size_t next = dir.find(L'\\', at);
        std::wstring p = next == std::wstring::npos ? dir : dir.substr(0, next);
        DWORD a = GetFileAttributesW(p.c_str());
        if (a == INVALID_FILE_ATTRIBUTES || !(a & FILE_ATTRIBUTE_DIRECTORY) ||
            (a & FILE_ATTRIBUTE_REPARSE_POINT)) return false;
        if (next == std::wstring::npos) return true;
        at = next + 1;
    }
}

static bool same_info(const BY_HANDLE_FILE_INFORMATION& a, const BY_HANDLE_FILE_INFORMATION& b) {
    return a.dwVolumeSerialNumber == b.dwVolumeSerialNumber &&
        a.nFileIndexHigh == b.nFileIndexHigh && a.nFileIndexLow == b.nFileIndexLow &&
        a.nFileSizeHigh == b.nFileSizeHigh && a.nFileSizeLow == b.nFileSizeLow &&
        CompareFileTime(&a.ftLastWriteTime, &b.ftLastWriteTime) == 0;
}

static bool verify_one(const std::wstring& path, const A119HostEntry& expected) {
    // Deny write/delete sharing while hashing; do not follow a leaf reparse.
    HANDLE f = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                           FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_SEQUENTIAL_SCAN, nullptr);
    if (f == INVALID_HANDLE_VALUE) return false;
    BCRYPT_ALG_HANDLE alg = nullptr;
    BCRYPT_HASH_HANDLE hash = nullptr;
    BY_HANDLE_FILE_INFORMATION before{}, after{};
    LARGE_INTEGER size{};
    bool ok = GetFileInformationByHandle(f, &before) && GetFileSizeEx(f, &size) &&
        !(before.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY)) &&
        before.nNumberOfLinks == 1 && size.QuadPart >= 0 &&
        static_cast<unsigned long long>(size.QuadPart) == expected.bytes;
    std::vector<unsigned char> object;
    std::array<unsigned char, 32> digest{};
    DWORD objectSize = 0, used = 0;
    if (ok) ok = BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, nullptr, 0) >= 0;
    if (ok) ok = BCryptGetProperty(alg, BCRYPT_OBJECT_LENGTH, reinterpret_cast<PUCHAR>(&objectSize),
                                    sizeof(objectSize), &used, 0) >= 0 && objectSize > 0 && objectSize < 65536;
    if (ok) {
        object.resize(objectSize);
        ok = BCryptCreateHash(alg, &hash, object.data(), objectSize, nullptr, 0, 0) >= 0;
    }
    std::array<unsigned char, 64 * 1024> buf{};
    unsigned long long total = 0;
    while (ok) {
        DWORD read = 0;
        if (!ReadFile(f, buf.data(), static_cast<DWORD>(buf.size()), &read, nullptr)) { ok = false; break; }
        if (!read) break;
        total += read;
        if (total > expected.bytes ||
            BCryptHashData(hash, buf.data(), read, 0) < 0) { ok = false; break; }
    }
    if (ok) ok = total == expected.bytes && BCryptFinishHash(hash, digest.data(),
        static_cast<ULONG>(digest.size()), 0) >= 0 &&
        GetFileInformationByHandle(f, &after) && same_info(before, after);
    if (ok) {
        const char hex[] = "0123456789abcdef";
        std::string actual;
        for (auto b : digest) { actual.push_back(hex[b >> 4]); actual.push_back(hex[b & 15]); }
        ok = actual == expected.sha;
    }
    if (hash) BCryptDestroyHash(hash);
    if (alg) BCryptCloseAlgorithmProvider(alg, 0);
    CloseHandle(f);
    return ok;
}

static bool verify_host(const std::wstring& bin) {
    if (!ordinary_dir(bin)) return false;
    for (const auto& entry : kHostEntries)
        if (!verify_one(bin + L"\\" + entry.name, entry)) return false;
    WIN32_FIND_DATAW info{};
    HANDLE find = FindFirstFileW((bin + L"\\*").c_str(), &info);
    if (find == INVALID_HANDLE_VALUE) return false;
    bool valid = true;
    size_t seen = 0;
    do {
        std::wstring name(info.cFileName);
        if (name == L"." || name == L"..") continue;
        bool allowed = name == L"EngravingWorkbench.exe" || name == L"EngravingMCP.exe" || name == L"Uninstall.exe";
        for (const auto& entry : kHostEntries) allowed = allowed || name == entry.name;
        if (!allowed || (info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT))) {
            valid = false; break;
        }
        ++seen;
    } while (FindNextFileW(find, &info));
    if (valid && GetLastError() != ERROR_NO_MORE_FILES) valid = false;
    FindClose(find);
    return valid && seen == std::size(kHostEntries) + 3;
}

static int shortcut(const std::wstring& target, const std::wstring& work, const std::wstring& file) {
    if (GetFileAttributesW(file.c_str()) != INVALID_FILE_ATTRIBUTES) return 2;
    HRESULT hr = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    if (FAILED(hr)) return 2;
    IShellLinkW* link = nullptr;
    IPersistFile* persist = nullptr;
    hr = CoCreateInstance(CLSID_ShellLink, nullptr, CLSCTX_INPROC_SERVER,
                          IID_PPV_ARGS(&link));
    if (SUCCEEDED(hr)) hr = link->SetPath(target.c_str());
    if (SUCCEEDED(hr)) hr = link->SetArguments((L"--workspace " + quote(work)).c_str());
    if (SUCCEEDED(hr)) hr = link->SetIconLocation(target.c_str(), 0);
    if (SUCCEEDED(hr)) hr = link->SetDescription(L"森鑫墨琢 SenxinCraft");
    if (SUCCEEDED(hr)) hr = link->QueryInterface(IID_PPV_ARGS(&persist));
    if (SUCCEEDED(hr)) hr = persist->Save(file.c_str(), TRUE);
    if (persist) persist->Release();
    if (link) link->Release();
    CoUninitialize();
    return SUCCEEDED(hr) ? 0 : 2;
}

static std::vector<wchar_t> environment(const std::wstring& bin) {
    const wchar_t* allowed[] = { L"SYSTEMROOT", L"WINDIR", L"USERPROFILE", L"LOCALAPPDATA", L"APPDATA",
        L"HOMEDRIVE", L"HOMEPATH", L"TEMP", L"TMP", L"USERNAME", L"COMPUTERNAME", L"OS", L"SYSTEMDRIVE",
        L"PROCESSOR_ARCHITECTURE", L"PROCESSOR_IDENTIFIER", L"NUMBER_OF_PROCESSORS" };
    std::vector<std::wstring> values;
    wchar_t system[MAX_PATH] = {};
    UINT len = GetSystemDirectoryW(system, MAX_PATH);
    if (len == 0 || len >= MAX_PATH) return {};
    for (auto key : allowed) {
        DWORD needed = GetEnvironmentVariableW(key, nullptr, 0);
        if (!needed || needed >= 32768) continue;
        std::vector<wchar_t> item(needed);
        DWORD count = GetEnvironmentVariableW(key, item.data(), needed);
        if (count && count < needed)
            values.push_back(std::wstring(key) + L"=" + item.data());
    }
    std::wstring nativeRoot(system);
    nativeRoot = nativeRoot.substr(0, nativeRoot.find_last_of(L'\\'));
    values.erase(std::remove_if(values.begin(), values.end(), [](const std::wstring& v) {
        return v.rfind(L"SYSTEMROOT=", 0) == 0 || v.rfind(L"WINDIR=", 0) == 0;
    }), values.end());
    values.push_back(L"SYSTEMROOT=" + nativeRoot);
    values.push_back(L"WINDIR=" + nativeRoot);
    values.push_back(L"PATH=" + bin + L";" + system);
    std::sort(values.begin(), values.end());
    std::vector<wchar_t> block;
    for (const auto& value : values) {
        block.insert(block.end(), value.begin(), value.end());
        block.push_back(0);
    }
    block.push_back(0);
    return block;
}

static int execute(const std::wstring& bin, const std::vector<std::wstring>& args, bool stdio) {
    std::wstring exe = bin + L"\\python.exe";
    std::wstring cmd = quote(exe);
    for (const auto& item : args) cmd += L" " + quote(item);
    std::vector<wchar_t> buffer(cmd.begin(), cmd.end());
    buffer.push_back(0);
    auto env = environment(bin);
    if (env.empty()) return 2;
    STARTUPINFOEXW info{};
    info.StartupInfo.cb = sizeof(STARTUPINFOW);
    SIZE_T attrBytes = 0;
    std::vector<unsigned char> attributes;
    HANDLE handles[3] = {};
    if (stdio) {
        DWORD stdIds[] = {STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE};
        for (int i = 0; i < 3; ++i) {
            HANDLE original = GetStdHandle(stdIds[i]);
            if (!original || original == INVALID_HANDLE_VALUE ||
                !DuplicateHandle(GetCurrentProcess(), original, GetCurrentProcess(), &handles[i],
                                 0, TRUE, DUPLICATE_SAME_ACCESS)) {
                for (auto h : handles) if (h) CloseHandle(h);
                return 2;
            }
        }
        info.StartupInfo.cb = sizeof(STARTUPINFOEXW);
        info.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
        info.StartupInfo.hStdInput = handles[0]; info.StartupInfo.hStdOutput = handles[1]; info.StartupInfo.hStdError = handles[2];
        InitializeProcThreadAttributeList(nullptr, 1, 0, &attrBytes);
        if (!attrBytes) { for (auto h : handles) CloseHandle(h); return 2; }
        attributes.resize(attrBytes);
        info.lpAttributeList = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(attributes.data());
        if (!InitializeProcThreadAttributeList(info.lpAttributeList, 1, 0, &attrBytes)) {
            for (auto h : handles) CloseHandle(h); return 2;
        }
        if (!UpdateProcThreadAttribute(info.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                       handles, sizeof(handles), nullptr, nullptr)) {
            DeleteProcThreadAttributeList(info.lpAttributeList);
            for (auto h : handles) CloseHandle(h); return 2;
        }
    }
    PROCESS_INFORMATION proc{};
    BOOL started = CreateProcessW(exe.c_str(), buffer.data(), nullptr, nullptr, stdio ? TRUE : FALSE,
        CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW | (stdio ? EXTENDED_STARTUPINFO_PRESENT : 0),
        env.data(), bin.c_str(), &info.StartupInfo, &proc);
    if (stdio) DeleteProcThreadAttributeList(info.lpAttributeList);
    for (auto h : handles) if (h) CloseHandle(h);
    if (!started) return 2;
    CloseHandle(proc.hThread);
    WaitForSingleObject(proc.hProcess, INFINITE);
    DWORD code = 2;
    GetExitCodeProcess(proc.hProcess, &code);
    CloseHandle(proc.hProcess);
    return static_cast<int>(code);
}

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int) {
    std::vector<wchar_t> filename(32768);
    DWORD n = GetModuleFileNameW(nullptr, filename.data(), static_cast<DWORD>(filename.size()));
    if (!n || n >= filename.size()) return 2;
    std::wstring full(filename.data(), n);
    size_t slash = full.find_last_of(L'\\');
    if (slash == std::wstring::npos) return 2;
    std::wstring bin = full.substr(0, slash), name = full.substr(slash + 1);
    size_t parent = bin.find_last_of(L'\\');
    if (parent == std::wstring::npos) return 2;
    std::wstring root = bin.substr(0, parent);
    bool mcp = _wcsicmp(name.c_str(), L"EngravingMCP.exe") == 0;
    bool uninstall = _wcsicmp(name.c_str(), L"Uninstall.exe") == 0;
    bool desktop = _wcsicmp(name.c_str(), L"EngravingWorkbench.exe") == 0;
    auto fail = [&]() -> int {
        if (!mcp) MessageBoxW(nullptr, L"无法核实安装管理程序或启动条件。请核对安装完整性与当前工作区。",
                             L"森鑫墨琢 SenxinCraft", MB_ICONERROR | MB_OK);
        return 2;
    };
    if ((!mcp && !uninstall && !desktop) || !verify_host(bin)) return fail();
    int argc = 0;
    LPWSTR* data = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!data) return fail();
    std::vector<std::wstring> supplied;
    for (int i = 1; i < argc; ++i) supplied.push_back(data[i]);
    LocalFree(data);
    if (desktop && supplied.size() == 4 && supplied[0] == L"--make-shortcut")
        return shortcut(supplied[1], supplied[2], supplied[3]);
    std::vector<std::wstring> args = { L"-I", L"-S", L"-B", L"-X", L"utf8", bin + L"\\a119_candidate.py" };
    if (uninstall) {
        if (!supplied.empty()) return fail();
        if (MessageBoxW(nullptr, L"卸载登记的程序和已建立的快捷方式？用户工程及恢复资料将保留。",
                        L"卸载森鑫墨琢 SenxinCraft", MB_ICONQUESTION | MB_YESNO | MB_DEFBUTTON2) != IDYES) return 0;
        args.insert(args.end(), {L"uninstall-request", L"--root", root,
                    L"--launcher-pid", std::to_wstring(GetCurrentProcessId())});
    } else if (desktop && supplied.size() == 2 && supplied[0] == L"--rollback") {
        if (MessageBoxW(nullptr, L"明确回退到所指定的已登记程序版本？不会回退或覆盖用户工程。",
                        L"森鑫墨琢 SenxinCraft", MB_ICONQUESTION | MB_YESNO | MB_DEFBUTTON2) != IDYES) return 0;
        args.insert(args.end(), {L"rollback", L"--root", root, L"--version", supplied[1], L"--confirmed"});
    } else if (mcp && supplied.size() == 3 && supplied[0] == L"--print-config" &&
               supplied[1] == L"--workspace") {
        args.insert(args.end(), {L"mcp-config", L"--root", root, L"--workspace", supplied[2]});
    } else {
        if (!(supplied.empty() && !mcp) && !(supplied.size() == 2 && supplied[0] == L"--workspace"))
            return fail();
        args.insert(args.end(), {mcp ? L"mcp" : L"desktop", L"--root", root});
        args.insert(args.end(), supplied.begin(), supplied.end());
    }
    int code = execute(bin, args, mcp);
    if (code && !mcp)
        MessageBoxW(nullptr, L"程序未正常完成操作。先核对同一工作区、当前运行版本和安装状态；不会自动重复执行。",
                    L"森鑫墨琢 SenxinCraft", MB_ICONERROR | MB_OK);
    return code;
}
