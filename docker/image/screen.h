// SPDX-License-Identifier: GPL-2.0-or-later
// /dev/fb0 is an ordinary file here: the memory of the screen, and after that
// which part of it is visible. screen.c or window.c writes that, picture.c reads it.

#include <stdint.h>

#ifndef SCREEN  // a test has its own
#define SCREEN "/dev/fb0"
#endif
#define MEMORY (32 << 20)  // start.sh makes the file 1 MB larger
#define MAGIC 0x44544653

struct shown {
	uint32_t magic, width, height;
	uint32_t stride;  // bytes from one row to the next
	uint32_t row;     // the first visible one
};
