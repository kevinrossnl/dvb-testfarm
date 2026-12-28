// SPDX-License-Identifier: GPL-2.0-or-later
// Pretend that a disk does not answer any more, for the files below one folder.
//
// Load this file before the C library, with /etc/ld.so.preload. As long as the disk is
// fine it does nothing. When it fails:
//
//   write, pwrite, aio_write, fsync    fail with an input/output error (EIO)
//   read, pread                        the same
//   a file that is mapped in memory    the kernel stops the program with SIGBUS when it
//                                      looks at a page, as it does for a real disk
//   fopen to write                     works, but nothing of what is written arrives
//
// Names of files are still known, and new ones can be made: the kernel keeps folders in
// its memory. Which folder, and whether it fails, is in a file that every program maps:
// one byte (1: it fails) and the path of the folder.

#define _GNU_SOURCE
#include <aio.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#ifndef STATE  // a test of this file has its own
#define STATE "/opt/dvb-testfarm/unreliable-storage/state"
#endif
#define SIZE 4096

#define REAL(name) ((typeof(&name))dlsym(RTLD_NEXT, #name))

static const volatile char *state;
static int full = -1;  // a device that refuses everything that is written

__attribute__((constructor)) static void start(void)
{
	int fd = open(STATE, O_RDONLY | O_CLOEXEC);
	void *found;

	if (fd < 0)
		return;
	found = REAL(mmap)(NULL, SIZE, PROT_READ, MAP_SHARED, fd, 0);
	close(fd);
	if (found == MAP_FAILED)
		return;
	full = open("/dev/full", O_WRONLY | O_CLOEXEC);
	state = found;
}

static int inside(const char *path)
{
	const char *folder = (const char *)state + 1;
	size_t length = strlen(folder);

	return length && !strncmp(path, folder, length) && (path[length] == '/' || !path[length]);
}

static int fails(int fd)
{
	char name[64], path[PATH_MAX];
	ssize_t length;
	int before = errno;

	if (!state || !state[0] || fd < 0)
		return 0;
	snprintf(name, sizeof(name), "/proc/self/fd/%d", fd);
	length = readlink(name, path, sizeof(path) - 1);
	errno = before;
	if (length < 0)
		return 0;
	path[length] = 0;
	return inside(path);
}

static int no_answer(void)
{
	errno = EIO;
	return -1;
}

ssize_t write(int fd, const void *data, size_t size)
{
	return fails(fd) ? no_answer() : REAL(write)(fd, data, size);
}

ssize_t read(int fd, void *data, size_t size)
{
	return fails(fd) ? no_answer() : REAL(read)(fd, data, size);
}

int fsync(int fd)
{
	return fails(fd) ? no_answer() : REAL(fsync)(fd);
}

#define AT(name, type, offset_type)                                              \
	ssize_t name(int fd, type data, size_t size, offset_type at)             \
	{                                                                        \
		return fails(fd) ? no_answer() : REAL(name)(fd, data, size, at); \
	}

AT(pwrite, const void *, off_t)
AT(pwrite64, const void *, off64_t)
AT(pread, void *, off_t)
AT(pread64, void *, off64_t)

// The C library does the work of aio in threads of its own, and those do not come here.
// So let it write to a device that refuses, and change the reason.
#define AIO(write_name, error_name, type)                          \
	int write_name(struct type *what)                          \
	{                                                          \
		if (fails(what->aio_fildes))                       \
			what->aio_fildes = full;                   \
		return REAL(write_name)(what);                     \
	}                                                          \
	int error_name(const struct type *what)                    \
	{                                                          \
		int error = REAL(error_name)(what);                \
		if (error == ENOSPC && what->aio_fildes == full)   \
			return EIO;                                \
		return error;                                      \
	}

AIO(aio_write, aio_error, aiocb)
AIO(aio_write64, aio_error64, aiocb64)

// Behind the end of an empty file there is no page, and the kernel says so with SIGBUS.
#define MAP(name, offset_type)                                                           \
	void *name(void *address, size_t size, int access, int flags, int fd,            \
		   offset_type at)                                                       \
	{                                                                                \
		void *found;                                                             \
		int empty;                                                               \
		if (flags & MAP_ANONYMOUS || !fails(fd))                                 \
			return REAL(name)(address, size, access, flags, fd, at);         \
		empty = memfd_create("no-answer", MFD_CLOEXEC);                          \
		found = REAL(name)(address, size, access, flags, empty, 0);              \
		REAL(close)(empty);                                                      \
		return found;                                                            \
	}

MAP(mmap, off_t)
MAP(mmap64, off64_t)

#define OPEN(name)                                                          \
	FILE *name(const char *path, const char *mode)                      \
	{                                                                   \
		FILE *file = REAL(name)(path, mode);                        \
		if (!file || !strpbrk(mode, "wa+") || !fails(fileno(file))) \
			return file;                                        \
		fclose(file);                                               \
		return REAL(name)("/dev/full", mode);                       \
	}

OPEN(fopen)
OPEN(fopen64)
