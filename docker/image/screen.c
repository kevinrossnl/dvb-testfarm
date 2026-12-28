// SPDX-License-Identifier: GPL-2.0-or-later
// A screen for enigma2 where there is none. /dev/fb0 is an ordinary file here,
// so enigma2 can open and map it. Only the questions about its size fail; this
// library, loaded with LD_PRELOAD, answers those. picture.c shows what is in it.
//
// OpenViX does not start when no driver tells the name of the chip. That is the one
// file of the drivers that is here too; start.sh takes the name from the image.

#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/ioctl.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#include "screen.h"

#define MANUAL_BLIT _IOW('F', 0x21, __u8)
#define BLIT 0x22
#define CHIP "/proc/stb/info/chipset"
#define OUR_CHIP "/opt/dvb-testfarm/chipset"

static struct fb_var_screeninfo screen = {
    .xres = 1280, .yres = 720, .xres_virtual = 1280, .yres_virtual = 1440, .bits_per_pixel = 32,
};

static int is_screen(int fd)
{
    char name[32], path[sizeof(SCREEN)];
    snprintf(name, sizeof(name), "/proc/self/fd/%d", fd);
    return readlink(name, path, sizeof(path)) == sizeof(SCREEN) - 1
        && !memcmp(path, SCREEN, sizeof(SCREEN) - 1);
}

static __u32 stride(void)
{
    return screen.xres_virtual * screen.bits_per_pixel / 8;
}

static void show(int fd)
{
    struct shown shown = {
        screen.bits_per_pixel == 32 ? MAGIC : 0, screen.xres, screen.yres, stride(), screen.yoffset,
    };
    if (pwrite(fd, &shown, sizeof(shown), MEMORY) < 0)
        perror("dvb-testfarm: " SCREEN);
}

static int answer(int fd, unsigned long request, void *data)
{
    if (!is_screen(fd))
        return -1;
    switch (request) {
    case FBIOGET_VSCREENINFO:
        memcpy(data, &screen, sizeof(screen));
        return 0;
    case FBIOPUT_VSCREENINFO: {
        struct fb_var_screeninfo *wanted = data;
        if ((__u64)wanted->xres_virtual * wanted->yres_virtual * (wanted->bits_per_pixel / 8)
            > MEMORY)
            return -1;
        screen = *wanted;
        show(fd);
        return 0;
    }
    case FBIOPAN_DISPLAY: {
        struct fb_var_screeninfo *wanted = data;
        if (wanted->yoffset > screen.yres_virtual - screen.yres)
            return -1;
        screen.yoffset = wanted->yoffset;
        show(fd);
        return 0;
    }
    case FBIOGET_FSCREENINFO: {
        struct fb_fix_screeninfo *fixed = data;
        memset(fixed, 0, sizeof(*fixed));
        strcpy(fixed->id, "dvb-testfarm");
        fixed->smem_len = MEMORY;
        fixed->line_length = stride();
        return 0;
    }
    case FBIOPUTCMAP:
    case FBIO_WAITFORVSYNC:
    case MANUAL_BLIT:
    case BLIT:
        return 0;
    }
    return -1;
}

static int handle(const char *name, int fd, unsigned long request, void *data)
{
    // Not the kernel directly: the pretended tuner answers this too.
    int (*next)(int, unsigned long, ...) = dlsym(RTLD_NEXT, name);
    if (!next)  // an older C library
        next = dlsym(RTLD_NEXT, "ioctl");
    int result = next(fd, request, data);
    if (result < 0 && errno == ENOTTY && answer(fd, request, data) == 0)
        return 0;
    return result;
}

int ioctl(int fd, unsigned long request, ...)
{
    va_list more;
    va_start(more, request);
    void *data = va_arg(more, void *);
    va_end(more);
    return handle("ioctl", fd, request, data);
}

// What 32-bit programs with a 64-bit clock call instead.
int __ioctl_time64(int fd, unsigned long request, ...)
{
    va_list more;
    va_start(more, request);
    void *data = va_arg(more, void *);
    va_end(more);
    return handle("__ioctl_time64", fd, request, data);
}

#define OPEN(name)                                                          \
    int name(const char *path, int flags, ...)                              \
    {                                                                       \
        int (*next)(const char *, int, ...) = dlsym(RTLD_NEXT, #name);      \
        mode_t mode = 0;                                                    \
        if (__OPEN_NEEDS_MODE(flags)) {                                     \
            va_list more;                                                   \
            va_start(more, flags);                                          \
            mode = va_arg(more, mode_t);                                    \
            va_end(more);                                                   \
        }                                                                   \
        return next(strcmp(path, CHIP) ? path : OUR_CHIP, flags, mode);     \
    }

OPEN(open)
OPEN(open64)
