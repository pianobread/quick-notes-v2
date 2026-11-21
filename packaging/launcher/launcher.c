/* QuickNotes.exe: starts the Python that sits beside it and runs src\main.py.
 *
 * Layout (all under <install>\app): QuickNotes.exe, python3NN.dll, python3NN.zip, python3NN._pth, site-packages\, src\.
 * The Python DLL's name is given at compile time (-DPY_DLL=L"python312.dll"). Everything after the exe name on the
 * command line is passed on, so `QuickNotes.exe --diagnose out.json` reaches main.py unchanged.
 * Build: gcc -O2 -s -mwindows -municode -DPY_DLL=L\"python312.dll\" launcher.c -o QuickNotes.exe
 */
#define UNICODE
#define _UNICODE
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

typedef int (__cdecl *PyMainW)(int, wchar_t **);

static int fail(const wchar_t *what, const wchar_t *path)
{
    wchar_t msg[2 * MAX_PATH + 128];
    swprintf(msg, sizeof(msg) / sizeof(msg[0]), L"%ls\n\n%ls\n\nRun the Quick Notes updater to repair the installation.", what, path);
    MessageBoxW(NULL, msg, L"Quick Notes", MB_OK | MB_ICONERROR);
    return 3;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR cmd, int show)
{
    (void)inst; (void)prev; (void)cmd; (void)show;
    wchar_t exe[2 * MAX_PATH], dir[2 * MAX_PATH], dll[2 * MAX_PATH], script[2 * MAX_PATH];
    DWORD n = GetModuleFileNameW(NULL, exe, sizeof(exe) / sizeof(exe[0]));
    if (n == 0 || n >= sizeof(exe) / sizeof(exe[0])) return fail(L"Cannot find where Quick Notes is installed.", L"");
    wcscpy(dir, exe);
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (!slash) return fail(L"Cannot find where Quick Notes is installed.", exe);
    *slash = 0;

    SetDllDirectoryW(dir);
    swprintf(dll, sizeof(dll) / sizeof(dll[0]), L"%ls\\%ls", dir, PY_DLL);
    HMODULE py = LoadLibraryW(dll);
    if (!py) return fail(L"The Python runtime is missing or damaged:", dll);
    PyMainW py_main = (PyMainW)GetProcAddress(py, "Py_Main");
    if (!py_main) return fail(L"The Python runtime has no Py_Main:", dll);

    swprintf(script, sizeof(script) / sizeof(script[0]), L"%ls\\src\\main.py", dir);
    if (GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES) return fail(L"The program files are missing:", script);

    int argc = __argc;
    wchar_t **argv = __wargv;
    wchar_t **args = (wchar_t **)calloc((size_t)argc + 2, sizeof(wchar_t *));
    if (!args) return 3;
    args[0] = exe;
    args[1] = script;
    for (int i = 1; i < argc; i++) args[i + 1] = argv[i];
    return py_main(argc + 1, args);
}
