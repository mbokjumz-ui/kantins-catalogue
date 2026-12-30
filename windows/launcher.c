#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>

#define PATH_CAPACITY 32768

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR arguments, int show)
{
    (void)instance;
    (void)previous;
    (void)arguments;
    (void)show;

    wchar_t directory[PATH_CAPACITY];
    wchar_t interpreter[PATH_CAPACITY];
    wchar_t command[PATH_CAPACITY];
    const wchar_t runtime[] = L"runtime\\pythonw.exe";
    const DWORD length = GetModuleFileNameW(NULL, directory, PATH_CAPACITY);
    if (!length || length == PATH_CAPACITY) {
        goto failed;
    }
    wchar_t *separator = wcsrchr(directory, L'\\');
    if (!separator) {
        goto failed;
    }
    *separator = L'\0';

    int written = swprintf(interpreter, PATH_CAPACITY, L"%ls\\%ls", directory, runtime);
    if (written < 0 || written >= PATH_CAPACITY) {
        goto failed;
    }
    written = swprintf(command, PATH_CAPACITY, L"\"%ls\" \"app\\startup.py\"", interpreter);
    if (written < 0 || written >= PATH_CAPACITY) {
        goto failed;
    }

    STARTUPINFOW startup = {0};
    PROCESS_INFORMATION process = {0};
    startup.cb = sizeof(startup);
    if (!CreateProcessW(interpreter, command, NULL, NULL, FALSE, 0, NULL, directory, &startup, &process)) {
        goto failed;
    }
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    return 0;

failed:
    MessageBoxW(NULL, L"Ekstrak seluruh paket ke folder lokal. Jika tetap gagal, periksa prasyarat runtime Windows.",
                L"Kantin's Catalogue", MB_OK | MB_ICONERROR);
    return 1;
}
