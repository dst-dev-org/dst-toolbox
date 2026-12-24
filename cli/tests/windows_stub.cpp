// Native Windows test double. Built only in a build directory; never shipped.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <string>

namespace fs = std::filesystem;

static std::wstring quote(const std::wstring& text) {
    std::wstring out = L"\"";
    size_t slashes = 0;
    for (wchar_t c : text) {
        if (c == L'\\') { ++slashes; continue; }
        if (c == L'"') { out.append(slashes * 2 + 1, L'\\'); out.push_back(c); slashes = 0; continue; }
        out.append(slashes, L'\\'); slashes = 0; out.push_back(c);
    }
    out.append(slashes * 2, L'\\'); out.push_back(L'"'); return out;
}

static std::wstring self_path() {
    wchar_t buffer[32768];
    DWORD n = GetModuleFileNameW(nullptr, buffer, 32768);
    return std::wstring(buffer, n);
}

static std::wstring env(const wchar_t* name) {
    const wchar_t* value = _wgetenv(name);
    return value ? value : L"";
}

static void write_pid(const wchar_t* env_name) {
    std::wstring path = env(env_name);
    if (path.empty()) return;
    HANDLE h = CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS,
                           FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return;
    char text[32]; int n = std::snprintf(text, sizeof(text), "%lu\n", GetCurrentProcessId());
    DWORD written = 0; WriteFile(h, text, static_cast<DWORD>(n), &written, nullptr);
    CloseHandle(h);
}

static DWORD run_tool(const wchar_t* env_name, int argc, wchar_t** argv) {
    std::wstring exe = env(env_name);
    if (exe.empty()) { std::wcerr << L"missing " << env_name << L"\n"; return 87; }
    std::wstring command = quote(exe);
    for (int i = 1; i < argc; ++i) command += L" " + quote(argv[i]);
    STARTUPINFOW si{}; si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    std::wstring mutable_command = command;
    if (!CreateProcessW(nullptr, mutable_command.data(), nullptr, nullptr, FALSE,
                        CREATE_NO_WINDOW, nullptr, nullptr, &si, &pi)) return 86;
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD status = 0; GetExitCodeProcess(pi.hProcess, &status);
    CloseHandle(pi.hThread); CloseHandle(pi.hProcess);
    return status;
}

static bool run_test_tool(const wchar_t* mode, int argc, wchar_t** argv) {
    if (std::wstring(mode) == L"noise_exit0") {
        std::cout << "noise\n"; std::cerr << "noise\n"; return true;
    }
    if (std::wstring(mode) == L"exit9") { std::exit(9); }
    if (std::wstring(mode) == L"sleep5") { Sleep(5000); return true; }
    if (std::wstring(mode) == L"krane_zero") return true;
    if (std::wstring(mode) == L"krane_unexpected") {
        DWORD status = run_tool(L"DST_REAL_KRANE", argc, argv);
        if (status) return status == 0;
        std::error_code ec;
        fs::create_directories(L"project", ec);
        std::ofstream(L"project/unexpected.png", std::ios::binary) << "x";
        return true;
    }
    if (std::wstring(mode) == L"krane_short_length") {
        DWORD status = run_tool(L"DST_REAL_KRANE", argc, argv);
        if (status) return status == 0;
        fs::path output = fs::path(argv[argc - 1]);
        std::error_code ec;
        for (const auto& entry : fs::directory_iterator(output, ec)) {
            if (entry.path().extension() != L".scml") continue;
            std::ifstream input(entry.path(), std::ios::binary);
            std::string text((std::istreambuf_iterator<char>(input)), {});
            for (size_t pos = 0; (pos = text.find("length=\"", pos)) != std::string::npos;) {
                size_t start = pos + 8, end = text.find('"', start);
                if (end == std::string::npos) break;
                bool digits = start < end;
                for (size_t i = start; i < end; ++i) digits = digits && text[i] >= '0' && text[i] <= '9';
                if (digits) { text.replace(start, end - start, "20"); pos = start + 2; }
                else pos = start;
            }
            std::ofstream(entry.path(), std::ios::binary) << text;
        }
        return true;
    }
    if (std::wstring(mode) == L"stage_drop_elements") {
        DWORD status = run_tool(L"DST_REAL_STAGE", argc, argv);
        if (status) return status == 0;
        std::wstring stage;
        for (int i = 1; i + 1 < argc; ++i) if (std::wstring(argv[i]) == L"--stage") stage = argv[i + 1];
        fs::path animation = fs::path(stage) / L"animation.xml";
        std::ifstream input(animation, std::ios::binary);
        std::string text((std::istreambuf_iterator<char>(input)), {});
        std::string kept;
        size_t start = 0;
        while (start < text.size()) {
            size_t end = text.find('\n', start);
            if (end == std::string::npos) end = text.size();
            std::string line = text.substr(start, end - start + (end < text.size()));
            if (line.find("<element ") == std::string::npos) kept += line;
            start = end + 1;
        }
        std::ofstream(animation, std::ios::binary) << kept;
        return true;
    }
    if (std::wstring(mode) == L"hardlink_alias") {
        if (!CopyFileW(L"..\\data.png", L"result.png", FALSE)) return false;
        if (!CreateHardLinkW(L"image.png", L"..\\keep", nullptr)) return false;
        return true;
    }
    if (std::wstring(mode) == L"spawn_child_sleep" || std::wstring(mode) == L"spawn_child_exit") {
        write_pid(L"DST_FAKE_PARENT_PID");
        std::wstring command = quote(self_path()) + L" --child-sleep";
        STARTUPINFOW si{}; si.cb = sizeof(si);
        PROCESS_INFORMATION pi{};
        if (!CreateProcessW(nullptr, command.data(), nullptr, nullptr, FALSE,
                            CREATE_NO_WINDOW, nullptr, nullptr, &si, &pi)) return false;
        CloseHandle(pi.hThread); CloseHandle(pi.hProcess);
        std::wstring child_file = env(L"DST_FAKE_CHILD_PID");
        for (int i = 0; i < 100; ++i) {
            if (GetFileAttributesW(child_file.c_str()) != INVALID_FILE_ATTRIBUTES) break;
            Sleep(50);
        }
        if (std::wstring(mode) == L"spawn_child_sleep") Sleep(60000);
        return true;
    }
    std::wcerr << L"unknown DST_FAKE_MODE\n";
    return false;
}

int main() {
    int argc = 0;
    wchar_t** args = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!args) return 64;
    if (argc > 1 && std::wstring(args[1]) == L"--child-sleep") {
        write_pid(L"DST_FAKE_CHILD_PID");
        Sleep(60000);
        LocalFree(args);
        return 0;
    }
    std::wstring mode = env(L"DST_FAKE_MODE");
    int status = run_test_tool(mode.c_str(), argc, args) ? 0 : 65;
    LocalFree(args);
    return status;
}
