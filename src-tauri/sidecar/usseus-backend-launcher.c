/*
 * UsSeus native backend sidecar launcher.
 *
 * SPDX-License-Identifier: AGPL-3.0-or-later
 *
 * The Tauri-managed sidecar execs the PyInstaller onedir executable from the
 * app's Resources directory. execv preserves the PID, so one app instance owns
 * exactly one backend process without invoking a shell or depending on PATH.
 */

#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int main(int argc, char *argv[]) {
    uint32_t executable_path_size = 0;
    if (_NSGetExecutablePath(NULL, &executable_path_size) != -1 ||
        executable_path_size == 0) {
        fputs("UsSeus backend launcher could not resolve its executable.\n", stderr);
        return 70;
    }

    char *executable_path = malloc(executable_path_size);
    if (executable_path == NULL ||
        _NSGetExecutablePath(executable_path, &executable_path_size) != 0) {
        free(executable_path);
        fputs("UsSeus backend launcher could not resolve its executable.\n", stderr);
        return 70;
    }

    char resolved_path[PATH_MAX];
    if (realpath(executable_path, resolved_path) == NULL) {
        free(executable_path);
        fputs("UsSeus backend launcher could not resolve its executable.\n", stderr);
        return 70;
    }
    free(executable_path);

    char *macos_dir = dirname(resolved_path);
    char backend_path[PATH_MAX];
    int written = snprintf(
        backend_path,
        sizeof(backend_path),
        "%s/../Resources/UsSeusBackendRuntime/UsSeusBackend",
        macos_dir
    );
    if (written < 0 || (size_t)written >= sizeof(backend_path)) {
        fputs("UsSeus backend launcher could not resolve the bundled backend.\n", stderr);
        return 70;
    }

    if (argc > 0) {
        argv[0] = backend_path;
    }
    execv(backend_path, argv);

    fputs("UsSeus bundled backend could not be started.\n", stderr);
    return 70;
}
