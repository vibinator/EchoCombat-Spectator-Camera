/*
 * EchoCombatSpectatorBot.dll - the Echo Combat Spectator Bot as a nEVR runtime plugin ("mod").
 *
 * What it does: when Echo VR starts as a spectator (-spectatorstream), it starts the bot's camera engine
 * (EchoCombatSpectatorBot.exe --engine) for this game, and stops it when the game ends. That is all: it reads
 * the game's command line and starts one program. It hooks nothing, reads and writes no game memory, and does
 * nothing at all in a game that is not a spectator. The engine sets the camera through the game's own HTTP API
 * (the same API Spark uses), from outside the game, so a fault in the camera cannot take the game down.
 *
 * It stays out when:
 *   - the game is not a spectator;
 *   - the game was started with -httpport: another tool started it and directs it (the ECRanked recorder gives
 *     each of its games a port of its own). The option any_port = true directs such a game too;
 *   - the environment variable ECSB_DISABLE is set (to anything).
 *
 * Where the engine is looked for, in this order:
 *   1. the environment variable ECSB_ENGINE (a full path; for tests)
 *   2. beside this DLL:  <plugins>\EchoCombatSpectatorBot.exe
 *   3. where the bot's installer puts it:  %LOCALAPPDATA%\Programs\EchoCombatSpectatorBot\EchoCombatSpectatorBot.exe
 * Not found: the plugin says so in nEVR's log and fails its init (the launcher's Mods page then shows "Failed").
 *
 * Build: an x64 DLL with the C runtime linked statically, nothing else needed (see build.py):
 *   zig cc -target x86_64-windows-gnu -O2 -s -shared -o EchoCombatSpectatorBot.dll plugin.c
 *   x86_64-w64-mingw32-gcc -O2 -s -shared -static -o EchoCombatSpectatorBot.dll plugin.c
 *   cl /nologo /O2 /MT /LD plugin.c /Fe:EchoCombatSpectatorBot.dll
 *
 * The plugin interface is nevr-runtime's sdk/include/nevr/plugin_interface.h (Apache-2.0); the few declarations
 * used are repeated here in C so that this file builds on its own. Both spellings of the exports are there
 * (NevrPlugin..., and NvrPlugin... for runtimes before the rename).
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#ifndef ECSB_VERSION
#define ECSB_VERSION "1.0.2"
#endif
#ifndef ECSB_VERSION_MAJOR
#define ECSB_VERSION_MAJOR 1
#define ECSB_VERSION_MINOR 0
#define ECSB_VERSION_PATCH 2
#endif
#ifndef ECSB_COMMIT
#define ECSB_COMMIT "0000000000000000000000000000000000000000"
#endif

#define PLUGIN_NAME "combat-spectator-bot"
#define ENGINE_EXE L"EchoCombatSpectatorBot.exe"
#define SETTINGS_FILE L"EchoCombatSpectatorBot.json"
#define DEFAULT_PORT 6721
#define EXPORT __declspec(dllexport)

/* ---- nevr/plugin_interface.h, the part used ---- */
typedef struct {
    const char* name;
    const char* description;
    uint32_t version_major, version_minor, version_patch;
} NevrPluginInfo;

typedef struct {
    const char* key;
    const char* value;
} NevrLogField;

typedef void (*NevrLogFn)(const char* plugin_id, uint32_t level, const char* message, const NevrLogField* fields,
                          uint32_t field_count);

typedef struct {               /* the head of NevrGameContext: what follows `log` is not used here */
    uintptr_t base_addr;
    void* net_game;
    uint32_t game_state;
    uint32_t flags;
    uint32_t ctx_size;         /* v5: sizeof the context as the host has it */
    int (*get_plugin_count)(void);
    const void* (*get_plugin_info)(int index);
    const char* plugin_id;     /* v6 */
    NevrLogFn log;             /* v6 */
} NevrGameContext;

enum { NEVR_LOG_INFO = 1, NEVR_LOG_WARNING = 2, NEVR_LOG_ERROR = 3 };
enum { NEVR_PLUGIN_CAP_COSMETIC = 0x02, NEVR_PLUGIN_CAP_NETWORK = 0x10 };

/* The build identity, as the mod template has it (release-signer compares it with a release's tag). */
static const char kBuildIdentity[] = "\0NEVR-PLUGIN-BUILD " ECSB_VERSION " " ECSB_COMMIT;

static HMODULE g_module = NULL;
static int g_tried = 0, g_result = 0;
static HANDLE g_engine = NULL;     /* the engine's process, while this plugin started one */
static int g_port = DEFAULT_PORT;
static NevrLogFn g_log = NULL;
static const char* g_id = PLUGIN_NAME;

static void say(uint32_t level, const char* text) {
    if (g_log) g_log(g_id, level, text, NULL, 0);
    OutputDebugStringA("[EchoCombatSpectatorBot] ");
    OutputDebugStringA(text);
    OutputDebugStringA("\n");
}

static void say_path(uint32_t level, const char* text, const wchar_t* path) {
    char line[1024], narrow[700];
    if (!WideCharToMultiByte(CP_UTF8, 0, path, -1, narrow, (int)sizeof(narrow), NULL, NULL)) narrow[0] = 0;
    _snprintf(line, sizeof(line) - 1, "%s%s", text, narrow);
    line[sizeof(line) - 1] = 0;
    say(level, line);
}

/* The game's own rule for an option's name: leading '-' and '+' are skipped and case does not count. */
static int option_is(const wchar_t* token, const wchar_t* name) {
    while (*token == L'-' || *token == L'+') token++;
    return _wcsicmp(token, name) == 0;
}

/* Reads the command line: is this a spectator, and which API port was it given (0: none)? */
static void read_command_line(int* spectator, int* port) {
    const wchar_t* p = GetCommandLineW();
    wchar_t token[512];
    int want_port = 0;
    *spectator = 0;
    *port = 0;
    while (p && *p) {
        size_t n = 0;
        int quoted = 0;
        while (*p == L' ' || *p == L'\t') p++;
        if (!*p) break;
        while (*p && (quoted || (*p != L' ' && *p != L'\t'))) {
            if (*p == L'"') {
                quoted = !quoted;
            } else if (n + 1 < sizeof(token) / sizeof(token[0])) {
                token[n++] = *p;
            }
            p++;
        }
        token[n] = 0;
        if (want_port) {
            int value = _wtoi(token);
            if (value > 0 && value < 65536) *port = value;
            want_port = 0;
        } else if (option_is(token, L"spectatorstream")) {
            *spectator = 1;
        } else if (option_is(token, L"httpport")) {
            want_port = 1;
        }
    }
}

/* args_json is a flat JSON object of strings: is `key` given as "true" (or "1")? */
static int arg_is_true(const char* args_json, const char* key) {
    char quoted[64];
    const char* p;
    if (!args_json) return 0;
    _snprintf(quoted, sizeof(quoted) - 1, "\"%s\"", key);
    quoted[sizeof(quoted) - 1] = 0;
    p = strstr(args_json, quoted);
    if (!p) return 0;
    p += strlen(quoted);
    while (*p == ' ' || *p == '\t' || *p == ':') p++;
    if (*p == '"') p++;
    return _strnicmp(p, "true", 4) == 0 || *p == '1';
}

static int exists(const wchar_t* path) {
    DWORD attributes = GetFileAttributesW(path);
    return attributes != INVALID_FILE_ATTRIBUTES && !(attributes & FILE_ATTRIBUTE_DIRECTORY);
}

/* The folder this DLL is in, with a trailing backslash. */
static int own_folder(wchar_t* out, DWORD size) {
    DWORD n = GetModuleFileNameW(g_module, out, size);
    wchar_t* slash;
    if (n == 0 || n >= size) return 0;
    slash = wcsrchr(out, L'\\');
    if (!slash) return 0;
    slash[1] = 0;
    return 1;
}

static int find_engine(wchar_t* out, DWORD size) {
    wchar_t folder[MAX_PATH * 2];
    DWORD n = GetEnvironmentVariableW(L"ECSB_ENGINE", out, size);
    if (n > 0 && n < size && exists(out)) return 1;
    if (own_folder(folder, sizeof(folder) / sizeof(folder[0]))) {
        _snwprintf(out, size - 1, L"%ls%ls", folder, ENGINE_EXE);
        out[size - 1] = 0;
        if (exists(out)) return 1;
    }
    n = GetEnvironmentVariableW(L"LOCALAPPDATA", folder, sizeof(folder) / sizeof(folder[0]));
    if (n > 0 && n < sizeof(folder) / sizeof(folder[0])) {
        _snwprintf(out, size - 1, L"%ls\\Programs\\EchoCombatSpectatorBot\\%ls", folder, ENGINE_EXE);
        out[size - 1] = 0;
        if (exists(out)) return 1;
    }
    out[0] = 0;
    return 0;
}

static int start_engine(const wchar_t* exe, int port) {
    wchar_t command[MAX_PATH * 4], folder[MAX_PATH * 2];
    STARTUPINFOW startup;
    PROCESS_INFORMATION process;
    char line[200];
    if (!own_folder(folder, sizeof(folder) / sizeof(folder[0]))) folder[0] = 0;
    _snwprintf(command, sizeof(command) / sizeof(command[0]) - 1,
               L"\"%ls\" --engine --port %d --game-pid %lu --owner nevr --settings \"%ls%ls\"", exe, port,
               (unsigned long)GetCurrentProcessId(), folder, SETTINGS_FILE);
    command[sizeof(command) / sizeof(command[0]) - 1] = 0;
    memset(&startup, 0, sizeof(startup));
    startup.cb = sizeof(startup);
    memset(&process, 0, sizeof(process));
    if (!CreateProcessW(exe, command, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, NULL, &startup, &process)) {
        _snprintf(line, sizeof(line) - 1, "the camera engine could not be started (Windows error %lu)",
                  (unsigned long)GetLastError());
        line[sizeof(line) - 1] = 0;
        say(NEVR_LOG_ERROR, line);
        return 0;
    }
    CloseHandle(process.hThread);
    g_engine = process.hProcess;
    g_port = port;
    _snprintf(line, sizeof(line) - 1, "camera engine started (process %lu) for this game's API on port %d",
              (unsigned long)process.dwProcessId, port);
    line[sizeof(line) - 1] = 0;
    say(NEVR_LOG_INFO, line);
    return 1;
}

static int plugin_init(const NevrGameContext* ctx, const char* args_json) {
    wchar_t exe[MAX_PATH * 2], disabled[8];
    int spectator = 0, port = 0;
    if (g_tried) return g_result;
    g_tried = 1;
    g_result = 0;
    if (ctx && ctx->ctx_size >= offsetof(NevrGameContext, log) + sizeof(NevrLogFn)) {
        if (ctx->plugin_id) g_id = ctx->plugin_id;
        g_log = ctx->log;
    }
    say(NEVR_LOG_INFO, "Echo Combat Spectator Bot " ECSB_VERSION);
    say(NEVR_LOG_INFO, kBuildIdentity + 1);

    read_command_line(&spectator, &port);
    if (!spectator) {
        say(NEVR_LOG_INFO, "this game is not a spectator (-spectatorstream): nothing to do");
        return 0;
    }
    SetLastError(0);
    if (GetEnvironmentVariableW(L"ECSB_DISABLE", disabled, sizeof(disabled) / sizeof(disabled[0])) > 0 ||
        GetLastError() != ERROR_ENVVAR_NOT_FOUND) {
        say(NEVR_LOG_INFO, "ECSB_DISABLE is set: the camera is left alone");
        return 0;
    }
    if (port && !arg_is_true(args_json, "any_port")) {
        say(NEVR_LOG_INFO, "this game was started with -httpport, so another tool is directing it: the camera is "
                           "left alone (the option any_port = true directs such a game too)");
        return 0;
    }
    if (!find_engine(exe, sizeof(exe) / sizeof(exe[0]))) {
        say(NEVR_LOG_ERROR, "EchoCombatSpectatorBot.exe was not found (beside this DLL, or in "
                            "%LOCALAPPDATA%\\Programs\\EchoCombatSpectatorBot): run the bot's installer");
        g_result = 1;
        return 1;
    }
    say_path(NEVR_LOG_INFO, "camera engine: ", exe);
    if (!start_engine(exe, port ? port : DEFAULT_PORT)) {
        g_result = 1;
        return 1;
    }
    return 0;
}

static void plugin_shutdown(void) {
    wchar_t name[96];
    HANDLE stop;
    if (!g_engine) return;
    /* ask the engine to stop (it hands the camera back first); it also ends by itself when this game has gone */
    _snwprintf(name, sizeof(name) / sizeof(name[0]) - 1, L"Local\\EchoCombatSpectatorBot-stop-%d", g_port);
    name[sizeof(name) / sizeof(name[0]) - 1] = 0;
    stop = OpenEventW(EVENT_MODIFY_STATE, FALSE, name);
    if (stop) {
        SetEvent(stop);
        CloseHandle(stop);
    }
    CloseHandle(g_engine);
    g_engine = NULL;
}

/* ---- the exports: each under its current name (Nevr...) and its earlier one (Nvr...) ---- */

static NevrPluginInfo plugin_info(void) {
    NevrPluginInfo i;
    i.name = PLUGIN_NAME;
    i.description = "Directs the spectator camera in Echo Combat matches: starts the bot's camera engine when "
                    "Echo VR runs as a spectator";
    i.version_major = ECSB_VERSION_MAJOR;
    i.version_minor = ECSB_VERSION_MINOR;
    i.version_patch = ECSB_VERSION_PATCH;
    return i;
}

EXPORT NevrPluginInfo NevrPluginGetInfo(void) { return plugin_info(); }
EXPORT NevrPluginInfo NvrPluginGetInfo(void) { return plugin_info(); }

/* 5: what every nEVR the launcher ships takes without a warning; ctx->log (v6) is used only where the host has it. */
EXPORT uint32_t NevrPluginGetApiVersion(void) { return 5; }
EXPORT uint32_t NvrPluginGetApiVersion(void) { return 5; }

/* Looks only (the camera of this spectator's own picture), and its engine talks to this game's local API. */
EXPORT uint32_t NevrPluginGetCapabilities(void) { return NEVR_PLUGIN_CAP_COSMETIC | NEVR_PLUGIN_CAP_NETWORK; }
EXPORT uint32_t NvrPluginGetCapabilities(void) { return NEVR_PLUGIN_CAP_COSMETIC | NEVR_PLUGIN_CAP_NETWORK; }

EXPORT int NevrPluginInitEx(const NevrGameContext* ctx, const char* args_json) { return plugin_init(ctx, args_json); }
EXPORT int NvrPluginInitEx(const NevrGameContext* ctx, const char* args_json) { return plugin_init(ctx, args_json); }
EXPORT int NevrPluginInit(const NevrGameContext* ctx) { return plugin_init(ctx, "{}"); }
EXPORT int NvrPluginInit(const NevrGameContext* ctx) { return plugin_init(ctx, "{}"); }

EXPORT void NevrPluginShutdown(void) { plugin_shutdown(); }
EXPORT void NvrPluginShutdown(void) { plugin_shutdown(); }

/* Nothing else belongs here: the loader lock is held. */
BOOL WINAPI DllMain(HINSTANCE module, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        g_module = module;
        DisableThreadLibraryCalls(module);
    }
    return TRUE;
}
