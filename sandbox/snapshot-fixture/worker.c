#include <stdio.h>
#include <string.h>

#include "fixture_bytes.h"

int main(int argc, char **argv)
{
    unsigned char input[sizeof fixture_request + 1];

    if (argc != 2 || strcmp(argv[1], "fixture-v1") != 0) {
        return 2;
    }
    size_t read = fread(input, 1, sizeof input, stdin);
    if (ferror(stdin) || read != sizeof fixture_request ||
        memcmp(input, fixture_request, sizeof fixture_request) != 0) {
        return 2;
    }
    if (fwrite(fixture_export, 1, sizeof fixture_export, stdout) != sizeof fixture_export ||
        fflush(stdout) == EOF) {
        return 3;
    }
    return 0;
}
