// SPDX-License-Identifier: GPL-2.0-or-later
// Pretend that there is a virtual tuner: /dev/misc/vtuner0.
//
// On a receiver that is a device of the kernel. satip-client asks it with ioctl
// what enigma2 wants, and writes the stream to it. Here the device is a socket to
// driver.py. Load this file with LD_PRELOAD. Every message on the socket starts
// with a letter: M a message for the client, R its response, D the number of bytes
// it wrote.

#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdarg.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#define DEVICE "/dev/misc/vtuner0"
#define SOCKET "/opt/dvb-testfarm/vtuner"
#define MESSAGE 80  // sizeof(struct vtuner_message)
enum { GET_MESSAGE = 11, SET_RESPONSE = 12, SET_NAME = 13, SET_DELSYS = 17 };

static int device = -1;

#define REAL(name) ((typeof(&name))dlsym(RTLD_NEXT, #name))

static int open_device(void)
{
	struct sockaddr_un address = {.sun_family = AF_UNIX, .sun_path = SOCKET};
	int fd;

	if (device >= 0) {
		errno = EBUSY;
		return -1;
	}
	fd = socket(AF_UNIX, SOCK_SEQPACKET, 0);
	if (fd < 0 || connect(fd, (struct sockaddr *)&address, sizeof(address)) < 0)
		return -1;
	return device = fd;
}

int access(const char *path, int mode)
{
	if (!strcmp(path, DEVICE))
		return 0;
	return REAL(access)(path, mode);
}

static int open_any(const char *path, int flags, mode_t mode)
{
	return strcmp(path, DEVICE) ? REAL(open)(path, flags, mode) : open_device();
}

int open(const char *path, int flags, ...)
{
	va_list rest;
	va_start(rest, flags);
	mode_t mode = flags & O_CREAT ? va_arg(rest, mode_t) : 0;
	va_end(rest);
	return open_any(path, flags, mode);
}

int open64(const char *path, int flags, ...)
{
	va_list rest;
	va_start(rest, flags);
	mode_t mode = flags & O_CREAT ? va_arg(rest, mode_t) : 0;
	va_end(rest);
	return open_any(path, flags, mode);
}

int ioctl(int fd, unsigned long request, ...)
{
	va_list rest;
	va_start(rest, request);
	void *argument = va_arg(rest, void *);
	va_end(rest);
	char buffer[1 + MESSAGE];

	if (fd < 0 || fd != device)
		return REAL(ioctl)(fd, request, argument);
	switch (request) {
	case GET_MESSAGE:
		if (recv(fd, buffer, sizeof(buffer), 0) != sizeof(buffer)) {
			errno = EIO;
			return -1;
		}
		memcpy(argument, buffer + 1, MESSAGE);
		return 0;
	case SET_RESPONSE:
		buffer[0] = 'R';
		memcpy(buffer + 1, argument, MESSAGE);
		return send(fd, buffer, sizeof(buffer), MSG_NOSIGNAL) < 0 ? -1 : 0;
	case SET_NAME ... SET_DELSYS:
		return 0;
	}
	errno = EINVAL;
	return -1;
}

// The real device says with POLLPRI that there is a message; a socket cannot.
int poll(struct pollfd *fds, nfds_t count, int timeout)
{
	int found;

	for (nfds_t i = 0; i < count; i++)
		if (fds[i].fd >= 0 && fds[i].fd == device && fds[i].events & POLLPRI)
			fds[i].events = POLLIN;
	found = REAL(poll)(fds, count, timeout);
	for (nfds_t i = 0; i < count; i++)
		if (fds[i].fd >= 0 && fds[i].fd == device && fds[i].events == POLLIN) {
			fds[i].events = POLLPRI;
			if (fds[i].revents & POLLIN)
				fds[i].revents ^= POLLIN | POLLPRI;
		}
	return found;
}

ssize_t write(int fd, const void *data, size_t size)
{
	char buffer[1 + sizeof(size)] = "D";

	if (fd < 0 || fd != device)
		return REAL(write)(fd, data, size);
	memcpy(buffer + 1, &size, sizeof(size));
	return send(fd, buffer, sizeof(buffer), MSG_NOSIGNAL) < 0 ? -1 : (ssize_t)size;
}
