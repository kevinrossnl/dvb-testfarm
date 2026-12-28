// SPDX-License-Identifier: GPL-2.0-or-later
// Pretend that there is a tuner: /dev/dvb/adapter0.
//
// On a receiver those are devices of the kernel. Here every open device is a
// socket to tuner.py, which knows what is on air. Load this file before the C
// library, with LD_PRELOAD or /etc/ld.so.preload.
//
// A program gets one end of a pair of sockets, so that read() and poll() on it
// are the real ones: tuner.py puts a section, or a piece of the stream, in the
// other end. What is asked with ioctl goes over a second socket, `control`.
//
//   to tuner.py     the path, at open; then for every ioctl: struct question, data
//   from tuner.py   int error; then the data that the ioctl returns
//
// The data of an ioctl is the structure it points to. The properties of a frontend
// are a list behind a pointer; then the data is that list, as a 64-bit program has it.

#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <linux/dvb/dmx.h>
#include <linux/dvb/frontend.h>

#ifndef SOCKET  // a test of this file has its own
#define SOCKET "/opt/dvb-testfarm/pretend-tuner/socket"
#endif
#define DEVICES "/dev/dvb/adapter0/"
#define SYSTEM "/sys/class/dvb/dvb0."
#define LIST "/proc/bus/nim_sockets"
#define OUR_LIST "/opt/dvb-testfarm/pretend-tuner/nim_sockets"
#define FILES 4096
#define LARGEST 8192

struct question {
	uint32_t request;
	uint32_t size;
	uint64_t value;
};

// A property with the size it has in a 64-bit program: there is a pointer in it.
struct property {
	uint32_t cmd, reserved[3];
	uint8_t value[56];
	int32_t result;
} __attribute__((packed));

static int controls[FILES];  // the control socket of an open device; 0 is none
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;

#define REAL(name) ((typeof(&name))dlsym(RTLD_NEXT, #name))

static int starts(const char *text, const char *with)
{
	return !strncmp(text, with, strlen(with));
}

static int is_device(const char *path)
{
	return starts(path, DEVICES "frontend") || starts(path, DEVICES "demux");
}

// The first answer comes with the socket that the program will read from.
static int receive_file(int control, int *error)
{
	char room[CMSG_SPACE(sizeof(int))] = "";
	struct iovec data = {error, sizeof(*error)};
	struct msghdr message = {
		.msg_iov = &data, .msg_iovlen = 1,
		.msg_control = room, .msg_controllen = sizeof(room),
	};
	struct cmsghdr *header;
	int fd = -1;

	if (recvmsg(control, &message, MSG_CMSG_CLOEXEC) != sizeof(*error)) {
		*error = EIO;
		return -1;
	}
	header = CMSG_FIRSTHDR(&message);
	if (header && header->cmsg_type == SCM_RIGHTS)
		memcpy(&fd, CMSG_DATA(header), sizeof(fd));
	return fd;
}

static int open_device(const char *path, int flags)
{
	struct sockaddr_un address = {.sun_family = AF_UNIX, .sun_path = SOCKET};
	int control = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
	int error = EIO, fd = -1;

	if (control >= 0 && !connect(control, (struct sockaddr *)&address, sizeof(address)) &&
	    send(control, path, strlen(path), MSG_NOSIGNAL) > 0)
		fd = receive_file(control, &error);
	if (fd < 0 || fd >= FILES) {
		if (fd >= 0)
			REAL(close)(fd);
		if (control >= 0)
			REAL(close)(control);
		errno = error;
		return -1;
	}
	if (flags & O_NONBLOCK)
		fcntl(fd, F_SETFL, O_NONBLOCK);
	if (!(flags & O_CLOEXEC))
		fcntl(fd, F_SETFD, 0);
	pthread_mutex_lock(&lock);
	controls[fd] = control;
	pthread_mutex_unlock(&lock);
	return fd;
}

static const char *elsewhere(const char *path)
{
	return strcmp(path, LIST) ? path : OUR_LIST;
}

#define OPEN(name)                                              \
	int name(const char *path, int flags, ...)              \
	{                                                       \
		mode_t mode = 0;                                \
		if (__OPEN_NEEDS_MODE(flags)) {                 \
			va_list rest;                           \
			va_start(rest, flags);                  \
			mode = va_arg(rest, mode_t);            \
			va_end(rest);                           \
		}                                               \
		if (is_device(path))                            \
			return open_device(path, flags);        \
		return REAL(name)(elsewhere(path), flags, mode); \
	}

OPEN(open)
OPEN(open64)

// What a compiler makes of open() when it can check the arguments.
int __open_2(const char *path, int flags)
{
	return open(path, flags);
}

int __open64_2(const char *path, int flags)
{
	return open64(path, flags);
}

int access(const char *path, int mode)
{
	char device[256];

	if (starts(path, SYSTEM)) {
		snprintf(device, sizeof(device), DEVICES "%s", path + strlen(SYSTEM));
		return REAL(access)(device, F_OK);
	}
	return REAL(access)(elsewhere(path), mode);
}

int close(int fd)
{
	int control = 0;

	if (fd >= 0 && fd < FILES) {
		pthread_mutex_lock(&lock);
		control = controls[fd];
		controls[fd] = 0;
		pthread_mutex_unlock(&lock);
	}
	if (control)
		REAL(close)(control);
	return REAL(close)(fd);
}

static int ask(int control, uint32_t request, uint64_t value, void *data, size_t size, int back)
{
	char buffer[sizeof(struct question) + LARGEST];
	struct question question = {request, size, value};
	ssize_t got;
	int error;

	if (size > LARGEST) {
		errno = EINVAL;
		return -1;
	}
	memcpy(buffer, &question, sizeof(question));
	if (size)
		memcpy(buffer + sizeof(question), data, size);
	pthread_mutex_lock(&lock);
	got = send(control, buffer, sizeof(question) + size, MSG_NOSIGNAL);
	if (got > 0)
		got = recv(control, buffer, sizeof(buffer), 0);
	pthread_mutex_unlock(&lock);
	if (got < (ssize_t)sizeof(error)) {
		errno = ENODEV;
		return -1;
	}
	memcpy(&error, buffer, sizeof(error));
	if (error) {
		errno = error;
		return -1;
	}
	got -= sizeof(error);
	if (back && got)
		memcpy(data, buffer + sizeof(error), (size_t)got < size ? (size_t)got : size);
	return 0;
}

static int ask_properties(int control, uint32_t request, struct dtv_properties *list)
{
	struct property wide[DTV_IOCTL_MAX_MSGS] = {0};
	size_t size = sizeof(list->props->u);
	uint32_t at;
	int result;

	if (list->num > DTV_IOCTL_MAX_MSGS) {
		errno = EINVAL;
		return -1;
	}
	for (at = 0; at < list->num; at++) {
		wide[at].cmd = list->props[at].cmd;
		memcpy(wide[at].value, &list->props[at].u, size);
	}
	result = ask(control, request, list->num, wide, list->num * sizeof(*wide),
		     request == FE_GET_PROPERTY);
	for (at = 0; !result && request == FE_GET_PROPERTY && at < list->num; at++) {
		memcpy(&list->props[at].u, wide[at].value, size);
		list->props[at].result = wide[at].result;
	}
	return result;
}

// The kernel forgets what was not read yet when a filter stops.
static void forget(int fd)
{
	char byte;

	while (recv(fd, &byte, 1, MSG_DONTWAIT) > 0)
		;
}

static int handle(int fd, unsigned long request, void *argument)
{
	int control = 0;

	if (fd >= 0 && fd < FILES) {
		pthread_mutex_lock(&lock);
		control = controls[fd];
		pthread_mutex_unlock(&lock);
	}
	if (!control)
		return REAL(ioctl)(fd, request, argument);

	request = (uint32_t)request;  // some programs pass it as a negative int
	switch (request) {
	case FE_SET_PROPERTY:
	case FE_GET_PROPERTY:
		return ask_properties(control, request, argument);
	case FE_GET_EVENT:
		// An event makes the device readable, until it is fetched.
		if (recv(fd, argument, sizeof(struct dvb_frontend_event), MSG_DONTWAIT) <= 0) {
			errno = EAGAIN;
			return -1;
		}
		return 0;
	case DMX_STOP:
	case DMX_SET_FILTER:
	case DMX_SET_PES_FILTER:
		if (ask(control, DMX_STOP, 0, NULL, 0, 0))
			return -1;
		forget(fd);
		if (request == DMX_STOP)
			return 0;
	}
	if (_IOC_DIR(request) == _IOC_NONE)
		return ask(control, request, (uintptr_t)argument, NULL, 0, 0);
	return ask(control, request, 0, argument, _IOC_SIZE(request),
		   _IOC_DIR(request) & _IOC_READ);
}

int ioctl(int fd, unsigned long request, ...)
{
	va_list rest;
	void *argument;

	va_start(rest, request);
	argument = va_arg(rest, void *);
	va_end(rest);
	return handle(fd, request, argument);
}

// What 32-bit programs with a 64-bit clock call instead.
int __ioctl_time64(int fd, unsigned long request, ...)
{
	va_list rest;
	void *argument;

	va_start(rest, request);
	argument = va_arg(rest, void *);
	va_end(rest);
	return handle(fd, request, argument);
}
