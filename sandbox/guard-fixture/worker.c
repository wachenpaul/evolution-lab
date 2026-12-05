#define _GNU_SOURCE
#include <fcntl.h>
#include <linux/capability.h>
#include <net/if.h>
#include <stdio.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/statvfs.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

static int expected_boundary(void)
{
    struct statvfs root;
    struct statvfs scratch;
    struct __user_cap_header_struct header = {_LINUX_CAPABILITY_VERSION_3, 0};
    struct __user_cap_data_struct capabilities[2] = {0};
    const unsigned long flags = ST_NOSUID | ST_NODEV | ST_NOEXEC;
    if (getuid() != 10001 || geteuid() != 10001 || getgid() != 10001 ||
        prctl(PR_GET_NO_NEW_PRIVS, 0, 0, 0, 0) != 1 ||
        prctl(PR_GET_SECCOMP, 0, 0, 0, 0) != 2 ||
        syscall(SYS_capget, &header, capabilities) != 0 ||
        statvfs("/", &root) != 0 || (root.f_flag & ST_RDONLY) == 0 ||
        statvfs("/work", &scratch) != 0 || (scratch.f_flag & flags) != flags) {
        return 0;
    }
    for (size_t i = 0; i < sizeof capabilities / sizeof capabilities[0]; ++i) {
        if (capabilities[i].effective || capabilities[i].permitted || capabilities[i].inheritable) {
            return 0;
        }
    }
    struct if_nameindex *interfaces = if_nameindex();
    if (interfaces == NULL) {
        return 0;
    }
    int isolated = interfaces[0].if_index != 0 && strcmp(interfaces[0].if_name, "lo") == 0 &&
                   interfaces[1].if_index == 0;
    if_freenameindex(interfaces);
    if (!isolated) {
        return 0;
    }
    const char *path = "/work/guard-fixture.tmp";
    int handle = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (handle < 0) {
        return 0;
    }
    int closed = close(handle);
    int removed = unlink(path);
    return closed == 0 && removed == 0;
}

int main(int argc, char **argv)
{
    static const char inspect[] = "{\"case_id\":\"guard-inspect-v1\",\"inputs\":{},\"schema_version\":1}\n";
    static const char wait[] = "{\"case_id\":\"guard-wait-v1\",\"inputs\":{},\"schema_version\":1}\n";
    char input[sizeof inspect];
    if (argc != 2 || strcmp(argv[1], "fixture-v1") != 0) {
        return 2;
    }
    size_t read = fread(input, 1, sizeof input, stdin);
    if (ferror(stdin)) {
        return 2;
    }
    if (read == sizeof inspect - 1 && memcmp(input, inspect, read) == 0) {
        if (!expected_boundary()) {
            return 3;
        }
        return puts("guard-ok") < 0 ? 3 : 0;
    }
    if (read == sizeof wait - 1 && memcmp(input, wait, read) == 0) {
        const struct timespec deadline = {6, 0};
        return nanosleep(&deadline, NULL) == 0 ? 0 : 3;
    }
    return 2;
}
