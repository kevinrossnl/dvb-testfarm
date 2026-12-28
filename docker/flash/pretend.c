/* SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Stands between ofgwrite and the system (LD_PRELOAD).
 *
 * - Every path in /dev, /proc, /sys, /newroot and /oldroot_remount leads to the
 *   same path in /pretend. There a disk and a partition are ordinary files.
 * - A file in /pretend/dev answers the questions a disk or partition answers.
 * - Mounting makes a link to the folder /pretend/content/NAME.
 * - Restarting, changing the root, killing and starting other programs is only
 *   written down, and fails.
 *
 * This is for playing a receiver, not for safety. The container keeps the
 * computer safe; it has no disk, no rights and no network. See flash.py.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/fs.h>
#include <linux/hdreg.h>
#include <mntent.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <unistd.h>

#define ROOT "/pretend"
#define REMOUNT ROOT "/oldroot_remount"

#define REAL(name) ((__typeof__(&name))real(#name))

static void *real(const char *name)
{
	void *found = dlsym(RTLD_NEXT, name);
	if (!found)
		abort();
	return found;
}

static void note(const char *format, ...)
{
	char line[PATH_MAX + 200];
	va_list values;
	va_start(values, format);
	int length = vsnprintf(line, sizeof(line) - 1, format, values);
	va_end(values);
	if (length > (int)sizeof(line) - 2)
		length = sizeof(line) - 2;
	line[length++] = '\n';
	int fd = REAL(open)(ROOT "/calls", O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC, 0600);
	/* Without its notebook nothing here can be trusted. */
	if (fd < 0 || write(fd, line, length) != length)
		_exit(78);
	close(fd);
}

__attribute__((constructor)) static void start(void)
{
	note("pretending");
}

/* Return where a path really leads. The answer is valid for a few calls. */
static const char *place(const char *path)
{
	static const char *const folders[] = {"/dev", "/proc", "/sys", "/newroot", "/oldroot_remount"};
	static __thread char answers[4][PATH_MAX];
	static __thread int turn;
	if (!path)
		return path;
	for (size_t i = 0; i < sizeof(folders) / sizeof(*folders); i++) {
		size_t length = strlen(folders[i]);
		if (strncmp(path, folders[i], length) || (path[length] && path[length] != '/'))
			continue;
		char *answer = answers[turn++ % 4];
		int size = snprintf(answer, PATH_MAX, ROOT "%s", path);
		if (size >= PATH_MAX)
			_exit(78);
		return answer;
	}
	return path;
}

/* The same, without a slash at the end: a link cannot be made or removed with one. */
static const char *bare(const char *path)
{
	static __thread char answer[PATH_MAX];
	snprintf(answer, sizeof(answer), "%s", place(path));
	for (size_t end = strlen(answer); end > 1 && answer[end - 1] == '/'; end--)
		answer[end - 1] = 0;
	return answer;
}

static int is_device(const char *path)
{
	return path && !strncmp(path, "/dev/", 5);
}

/* Opening a disk neither makes it nor makes it empty. */
static int device_flags(int flags)
{
	return flags & ~(O_CREAT | O_TRUNC | O_EXCL);
}

int open(const char *path, int flags, ...)
{
	va_list values;
	va_start(values, flags);
	mode_t mode = flags & (O_CREAT | O_TMPFILE) ? va_arg(values, mode_t) : 0;
	va_end(values);
	return REAL(open)(place(path), is_device(path) ? device_flags(flags) : flags, mode);
}

int open64(const char *path, int flags, ...) __attribute__((alias("open")));

/* What a compiler makes of open() when it checks for mistakes. */
int __open_2(const char *path, int flags)
{
	return open(path, flags);
}

int __open64_2(const char *path, int flags) __attribute__((alias("__open_2")));

FILE *fopen(const char *path, const char *mode)
{
	if (!is_device(path) || *mode == 'r')
		return REAL(fopen)(place(path), mode);
	int fd = REAL(open)(place(path), strchr(mode, '+') ? O_RDWR : O_WRONLY);
	return fd < 0 ? NULL : fdopen(fd, mode);
}

FILE *fopen64(const char *path, const char *mode) __attribute__((alias("fopen")));

FILE *setmntent(const char *path, const char *mode)
{
	return REAL(setmntent)(place(path), mode);
}

DIR *opendir(const char *path)
{
	return REAL(opendir)(place(path));
}

#define ON_PATH(name, answer, parameters, ...) \
	answer name parameters { return REAL(name)(__VA_ARGS__); }

/* A folder on which something is mounted is a folder, not the link that it is here. */
static int is_mounted(const char *path)
{
	struct stat found;
	return !strcmp(bare(path), REMOUNT) && !REAL(lstat)(REMOUNT, &found) && S_ISLNK(found.st_mode);
}

int lstat(const char *path, struct stat *found)
{
	return is_mounted(path) ? REAL(stat)(REMOUNT, found) : REAL(lstat)(place(path), found);
}

int lstat64(const char *path, struct stat64 *found)
{
	return is_mounted(path) ? REAL(stat64)(REMOUNT, found) : REAL(lstat64)(place(path), found);
}

/* And it cannot be removed. */
#define REMOVE(name) \
	int name(const char *path) \
	{ \
		if (is_mounted(path)) { \
			errno = EBUSY; \
			return -1; \
		} \
		return REAL(name)(bare(path)); \
	}

REMOVE(rmdir)
REMOVE(unlink)
REMOVE(remove)

ON_PATH(stat, int, (const char *path, struct stat *found), place(path), found)
ON_PATH(stat64, int, (const char *path, struct stat64 *found), place(path), found)
ON_PATH(utimes, int, (const char *path, const struct timeval times[2]), place(path), times)
ON_PATH(access, int, (const char *path, int mode), place(path), mode)
ON_PATH(mkdir, int, (const char *path, mode_t mode), bare(path), mode)
ON_PATH(chdir, int, (const char *path), place(path))
ON_PATH(chmod, int, (const char *path, mode_t mode), place(path), mode)
ON_PATH(lchown, int, (const char *path, uid_t user, gid_t group), place(path), user, group)
ON_PATH(chown, int, (const char *path, uid_t user, gid_t group), place(path), user, group)
ON_PATH(symlink, int, (const char *target, const char *path), target, place(path))
ON_PATH(link, int, (const char *from, const char *to), place(from), place(to))
ON_PATH(rename, int, (const char *from, const char *to), place(from), place(to))

int mknod(const char *path, mode_t mode, dev_t device)
{
	(void)mode, (void)device;
	note("mknod %s", path);
	errno = EPERM;
	return -1;
}

int ioctl(int fd, unsigned long request, ...)
{
	va_list values;
	va_start(values, request);
	void *answer = va_arg(values, void *);
	va_end(values);

	char link[64], path[PATH_MAX];
	snprintf(link, sizeof(link), "/proc/self/fd/%d", fd);
	ssize_t length = readlink(link, path, sizeof(path) - 1);
	path[length < 0 ? 0 : length] = 0;
	if (strncmp(path, ROOT "/dev/", sizeof(ROOT "/dev/") - 1)) {
		errno = ENOTTY;
		return -1;
	}
	struct stat64 file;
	if (fstat64(fd, &file))
		return -1;
	switch (request) {
	case BLKGETSIZE64:
		*(uint64_t *)answer = file.st_size;
		return 0;
	case BLKGETSIZE:
		*(unsigned long *)answer = file.st_size / 512;
		return 0;
	case BLKSSZGET:
		*(int *)answer = 512;
		return 0;
	case HDIO_GETGEO: {
		/* Only the start matters here: 0 for a whole disk. */
		char whole[PATH_MAX + 20];
		snprintf(whole, sizeof(whole), ROOT "/whole/%s", strrchr(path, '/') + 1);
		*(struct hd_geometry *)answer = (struct hd_geometry){
			.heads = 16, .sectors = 63, .start = REAL(access)(whole, F_OK) ? 2048 : 0};
		return 0;
	}
	}
	errno = ENOTTY;
	return -1;
}

int mount(const char *device, const char *folder, const char *type, unsigned long flags,
	  const void *data)
{
	(void)flags, (void)data;
	char content[PATH_MAX];
	note("mount %s %s %s", device ? device : "", folder, type ? type : "");
	if (strcmp(bare(folder), REMOUNT) || !is_device(device)) {
		errno = EPERM;
		return -1;
	}
	snprintf(content, sizeof(content), ROOT "/content/%s", device + 5);
	if (REAL(access)(place(device), F_OK) || REAL(access)(content, F_OK)) {
		errno = ENOENT;
		return -1;
	}
	if (REAL(rmdir)(REMOUNT) || REAL(symlink)(content, REMOUNT))
		return -1;
	return 0;
}

int umount2(const char *folder, int flags)
{
	(void)flags;
	note("umount %s", folder);
	if (strcmp(bare(folder), REMOUNT) || REAL(unlink)(REMOUNT) || REAL(mkdir)(REMOUNT, 0755)) {
		errno = EINVAL;
		return -1;
	}
	return 0;
}

int umount(const char *folder)
{
	return umount2(folder, 0);
}

int reboot(int what)
{
	(void)what;
	note("reboot");
	fflush(NULL);
	_exit(77);
}

int pivot_root(const char *new, const char *old)
{
	note("pivot_root %s %s", new, old);
	errno = EPERM;
	return -1;
}

int kill(pid_t process, int signal)
{
	note("kill %d %d", (int)process, signal);
	errno = EPERM;
	return -1;
}

int system(const char *command)
{
	note("system %s", command ? command : "");
	return 127 << 8;
}

FILE *popen(const char *command, const char *mode)
{
	(void)mode;
	note("popen %s", command);
	errno = EPERM;
	return NULL;
}

/* ofgwrite waits for real disks and for people who read the screen. */
unsigned int sleep(unsigned int seconds)
{
	(void)seconds;
	return 0;
}

int usleep(useconds_t time)
{
	(void)time;
	return 0;
}

void sync(void)
{
}
