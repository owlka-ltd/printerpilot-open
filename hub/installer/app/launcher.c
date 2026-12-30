/* The app's main executable. A real Mach-O so macOS, signing and notarisation treat the bundle normally; all it does
 * is run Contents/Resources/install.sh. Kept this small on purpose: the logic lives in a script anyone can read. */
#include <mach-o/dyld.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    (void)argc; (void)argv;
    char raw[PATH_MAX], real[PATH_MAX], script[PATH_MAX];
    uint32_t n = sizeof raw;
    if (_NSGetExecutablePath(raw, &n) != 0 || !realpath(raw, real)) return 1;
    char *slash = strrchr(real, '/');                      /* .../Contents/MacOS/PrinterPilotHub */
    if (!slash) return 1;
    *slash = 0;
    snprintf(script, sizeof script, "%s/../Resources/install.sh", real);
    execl("/bin/bash", "bash", script, (char *)NULL);
    perror("PrinterPilot: cannot start installer");
    return 1;
}
