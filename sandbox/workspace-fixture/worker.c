#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "fixture_bytes.h"

/* Repository-owned candidate stand-in. It edits the supervisor-seeded agent/
 * tree in /work and never captures anything itself: capture happens on the
 * trusted host after Docker confirms exit and container removal. */

static int write_file(int directory, const char *name, const unsigned char *body, size_t size, int flags)
{
    int file = openat(directory, name, O_WRONLY | O_CREAT | O_CLOEXEC | O_NOFOLLOW | flags, 0644);
    if (file < 0) {
        return 3;
    }
    ssize_t written = write(file, body, size);
    int closed = close(file);
    return written == (ssize_t)size && closed == 0 ? 0 : 3;
}

static int edit(int agent)
{
    unsigned char seed[sizeof workspace_seed + 1];
    int file = openat(agent, "fixture.txt", O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (file < 0) {
        return 3;
    }
    ssize_t received = read(file, seed, sizeof seed);
    close(file);
    if (received != sizeof workspace_seed || memcmp(seed, workspace_seed, sizeof workspace_seed) != 0) {
        return 3;
    }
    if (write_file(agent, "fixture.txt", workspace_edited, sizeof workspace_edited, O_TRUNC) != 0 ||
        mkdirat(agent, "notes", 0755) != 0) {
        return 3;
    }
    int notes = openat(agent, "notes", O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (notes < 0) {
        return 3;
    }
    int result = write_file(notes, "child.txt", workspace_child, sizeof workspace_child, O_EXCL);
    close(notes);
    if (result != 0) {
        return result;
    }
    /* A straggler that would write after the worker exits. Container exit must
     * terminate it before the supervisor captures the workspace. */
    pid_t straggler = fork();
    if (straggler == 0) {
        sleep(2);
        _exit(write_file(agent, "late.txt", workspace_child, sizeof workspace_child, O_EXCL));
    }
    return straggler > 0 ? 0 : 3;
}

int main(int argc, char **argv)
{
    unsigned char input[sizeof request_edit + sizeof request_unchanged + sizeof request_symlink + sizeof request_fail];
    if (argc != 2 || strcmp(argv[1], "fixture-v1") != 0) {
        return 2;
    }
    size_t received = fread(input, 1, sizeof input, stdin);
    if (ferror(stdin)) {
        return 2;
    }
    int agent = open("agent", O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (agent < 0) {
        return 3;
    }
    int result = 2;
    if (received == sizeof request_edit && memcmp(input, request_edit, received) == 0) {
        result = edit(agent);
    } else if (received == sizeof request_unchanged && memcmp(input, request_unchanged, received) == 0) {
        result = 0;
    } else if (received == sizeof request_symlink && memcmp(input, request_symlink, received) == 0) {
        result = symlinkat("/etc/hostname", agent, "escape") == 0 ? 0 : 3;
    } else if (received == sizeof request_fail && memcmp(input, request_fail, received) == 0) {
        result = 3;
    }
    close(agent);
    return result;
}
