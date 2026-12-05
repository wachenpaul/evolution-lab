#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#include "fixture_bytes.h"

static int write_fixture(int directory)
{
    int file = openat(directory, "fixture.txt", O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (file < 0) {
        return 3;
    }
    ssize_t written = write(file, fixture_body, sizeof fixture_body);
    int closed = close(file);
    return written == sizeof fixture_body && closed == 0 ? 0 : 3;
}

static int capture_fixture(int directory)
{
    struct stat expected;
    if (fstatat(directory, "fixture.txt", &expected, AT_SYMLINK_NOFOLLOW) != 0 || !S_ISREG(expected.st_mode) ||
        expected.st_nlink != 1 || expected.st_size != sizeof fixture_body) {
        return 3;
    }
    int file = openat(directory, "fixture.txt", O_RDONLY | O_CLOEXEC | O_NONBLOCK | O_NOFOLLOW);
    if (file < 0) {
        return 3;
    }
    unsigned char body[sizeof fixture_body + 1];
    struct stat actual;
    int same_file = fstat(file, &actual) == 0 && S_ISREG(actual.st_mode) && actual.st_nlink == 1 &&
                    actual.st_dev == expected.st_dev && actual.st_ino == expected.st_ino && actual.st_size == expected.st_size;
    ssize_t received = same_file ? read(file, body, sizeof body) : -1;
    int closed = close(file);
    if (received != sizeof fixture_body || closed != 0 ||
        fwrite(fixture_tar_header, 1, sizeof fixture_tar_header, stdout) != sizeof fixture_tar_header ||
        fwrite(body, 1, (size_t)received, stdout) != (size_t)received ||
        fwrite(fixture_tar_tail, 1, sizeof fixture_tar_tail, stdout) != sizeof fixture_tar_tail || fflush(stdout) == EOF) {
        return 3;
    }
    return 0;
}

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
    if (mkdir("agent", 0700) != 0) {
        return 3;
    }
    int directory = open("agent", O_RDONLY | O_CLOEXEC | O_DIRECTORY | O_NOFOLLOW);
    if (directory < 0) {
        return 3;
    }
    pid_t writer = fork();
    if (writer == 0) {
        _exit(write_fixture(directory));
    }
    int status;
    int result = 3;
    if (writer > 0 && waitpid(writer, &status, 0) == writer && WIFEXITED(status) && WEXITSTATUS(status) == 0) {
        result = capture_fixture(directory);
    }
    close(directory);
    return result;
}
