#include <stdio.h>
#include <string.h>

enum { MAX_STEPS = 8, MAX_CASES = 12, MAX_TEXT = 160 };
enum { TRIM = 1, LOWER, COLLAPSE, UNDERSCORES };

static int hex(unsigned char character)
{
    if (character >= '0' && character <= '9') {
        return character - '0';
    }
    if (character >= 'a' && character <= 'f') {
        return character - 'a' + 10;
    }
    return -1;
}

static int space(unsigned char character)
{
    return character == ' ' || character == '\t';
}

static size_t transform(unsigned char *text, size_t size, unsigned char step)
{
    if (step == TRIM) {
        size_t first = 0;
        while (first < size && space(text[first])) {
            ++first;
        }
        while (first < size && space(text[size - 1])) {
            --size;
        }
        memmove(text, text + first, size - first);
        return size - first;
    }
    size_t kept = 0;
    for (size_t i = 0; i < size; ++i) {
        unsigned char character = text[i];
        if (step == LOWER && character >= 'A' && character <= 'Z') {
            character += 'a' - 'A';
        }
        if (step == UNDERSCORES && character == '_') {
            character = ' ';
        }
        if (step == COLLAPSE && space(character)) {
            character = ' ';
            if (kept > 0 && text[kept - 1] == ' ') {
                continue;
            }
        }
        text[kept++] = character;
    }
    return kept;
}

int main(int argc, char **argv)
{
    static const char prefix[] = "{\"case_id\":\"capability-pilot-v1\",\"inputs\":{\"packet\":\"";
    static const char suffix[] = "\"},\"schema_version\":1}\n";
    const size_t leading = sizeof prefix - 1;
    const size_t trailing = sizeof suffix - 1;
    unsigned char input[4096];
    unsigned char packet[2 + MAX_STEPS + MAX_CASES * (1 + MAX_TEXT)];
    unsigned char output[1 + MAX_CASES * (1 + MAX_TEXT)];

    if (argc != 2 || strcmp(argv[1], "fixture-v1") != 0) {
        return 2;
    }
    size_t read = fread(input, 1, sizeof input, stdin);
    if (ferror(stdin) || read == sizeof input || read < leading + trailing + 2 ||
        memcmp(input, prefix, leading) != 0 || memcmp(input + read - trailing, suffix, trailing) != 0) {
        return 2;
    }
    size_t hex_size = read - leading - trailing;
    size_t length = hex_size / 2;
    if (hex_size % 2 != 0 || length > sizeof packet) {
        return 2;
    }
    for (size_t i = 0; i < length; ++i) {
        int high = hex(input[leading + 2 * i]);
        int low = hex(input[leading + 2 * i + 1]);
        if (high < 0 || low < 0) {
            return 2;
        }
        packet[i] = (unsigned char)(16 * high + low);
    }
    size_t steps = packet[0];
    if (steps < 1 || steps > MAX_STEPS || length < 2 + steps) {
        return 2;
    }
    for (size_t i = 1; i <= steps; ++i) {
        if (packet[i] < TRIM || packet[i] > UNDERSCORES) {
            return 2;
        }
    }
    size_t cases = packet[1 + steps];
    if (cases < 1 || cases > MAX_CASES) {
        return 2;
    }
    size_t offset = steps + 2;
    size_t used = 1;
    output[0] = (unsigned char)cases;
    for (size_t i = 0; i < cases; ++i) {
        if (offset >= length) {
            return 2;
        }
        size_t count = packet[offset++];
        if (count > MAX_TEXT || count > length - offset) {
            return 2;
        }
        unsigned char *text = packet + offset;
        offset += count;
        for (size_t j = 0; j < count; ++j) {
            if (text[j] != '\t' && (text[j] < 32 || text[j] > 126)) {
                return 2;
            }
        }
        for (size_t j = 1; j <= steps; ++j) {
            count = transform(text, count, packet[j]);
        }
        output[used++] = (unsigned char)count;
        memcpy(output + used, text, count);
        used += count;
    }
    if (offset != length) {
        return 2;
    }
    if (fwrite(output, 1, used, stdout) != used || fflush(stdout) == EOF) {
        return 3;
    }
    return 0;
}
