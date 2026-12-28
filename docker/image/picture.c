// SPDX-License-Identifier: GPL-2.0-or-later
// Write what is on the pretended screen: the width, the height, and then red,
// green and blue for every pixel. The colours are those on a black television:
// where the screen is transparent there would be video, and there is none.

#include <dirent.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#include "screen.h"

#define LOOK 50000  // microseconds between two looks at enigma2
#define QUIET 6     // looks without work before the picture is finished
#define LOOKS 300

// Return a file or a folder below `parent` in one line, or an empty text.
static const char *line(const char *parent, const char *name, const char *file)
{
	static char text[512];
	char path[600];
	FILE *from;

	snprintf(path, sizeof(path), "%s/%s/%s", parent, name, file);
	from = fopen(path, "r");
	if (!from || !fgets(text, sizeof(text), from))
		text[0] = 0;
	if (from)
		fclose(from);
	text[strcspn(text, "\n")] = 0;
	return text;
}

// Whether a thread of this program wants a processor.
static int works(const char *tasks)
{
	DIR *folder = opendir(tasks);
	struct dirent *each;
	int found = 0;

	while (folder && !found && (each = readdir(folder))) {
		// The state comes after the name, and that can hold anything.
		const char *state = strrchr(line(tasks, each->d_name, "stat"), ')');
		found = state && (state[2] == 'R' || state[2] == 'D');
	}
	if (folder)
		closedir(folder);
	return found;
}

// Drawing goes on after enigma2 has answered, for seconds on a busy computer.
static void wait_for_enigma2(void)
{
	char tasks[300] = "";
	DIR *folder = opendir("/proc");
	struct dirent *each;

	while (folder && !tasks[0] && (each = readdir(folder)))
		if (!strcmp(line("/proc", each->d_name, "comm"), "enigma2"))
			snprintf(tasks, sizeof(tasks), "/proc/%s/task", each->d_name);
	if (folder)
		closedir(folder);
	for (int look = 0, quiet = 0; tasks[0] && look < LOOKS && quiet < QUIET; look++) {
		quiet = works(tasks) ? 0 : quiet + 1;
		usleep(LOOK);
	}
}

int main(void)
{
	struct shown shown;
	int fd = open(SCREEN, O_RDONLY);

	wait_for_enigma2();

	if (fd < 0 || pread(fd, &shown, sizeof(shown), MEMORY) != sizeof(shown) ||
	    shown.magic != MAGIC || !shown.width || !shown.height ||
	    shown.stride < (uint64_t)shown.width * 4 ||
	    ((uint64_t)shown.row + shown.height) * shown.stride > MEMORY) {
		fputs("enigma2 has not used the screen yet\n", stderr);
		return 1;
	}
	const uint8_t *memory = mmap(NULL, MEMORY, PROT_READ, MAP_SHARED, fd, 0);
	size_t size = (size_t)shown.width * shown.height * 3;
	uint8_t *result = malloc(size), *to = result;
	if (memory == MAP_FAILED || !result) {
		perror(SCREEN);
		return 1;
	}
	for (uint32_t y = 0; y < shown.height; y++) {
		const uint8_t *from = memory + (size_t)(shown.row + y) * shown.stride;
		for (uint32_t x = 0; x < shown.width; x++, from += 4, to += 3) {
			unsigned alpha = from[3];
			to[0] = (from[2] * alpha + 127) / 255;
			to[1] = (from[1] * alpha + 127) / 255;
			to[2] = (from[0] * alpha + 127) / 255;
		}
	}
	printf("%u %u\n", (unsigned)shown.width, (unsigned)shown.height);
	return fwrite(result, 1, size, stdout) != size || fflush(stdout);
}
