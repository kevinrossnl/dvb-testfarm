// SPDX-License-Identifier: GPL-2.0-or-later
// Pretend that every program in the container may set the clock.
//
// A container has the clock of the computer, and must never change it. Load this file
// before the C library, with /etc/ld.so.preload. Setting the clock then only changes a
// difference with the real one. All programs share it, so they agree about the time.
//
// What does not change: the time since the start (CLOCK_MONOTONIC), on which the timers
// of enigma2 run, and the times that the kernel gives to files.

#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

#ifndef STATE  // a test of this file has its own
#define STATE "/opt/dvb-testfarm/settable-clock/state"
#endif
#define SECOND 1000000000LL

static long long nothing;
static long long *difference = &nothing;  // in nanoseconds

__attribute__((constructor)) static void start(void)
{
	int fd = open(STATE, O_RDWR | O_CLOEXEC);
	void *found;

	if (fd < 0)
		return;
	found = mmap(NULL, sizeof(*difference), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	close(fd);
	if (found != MAP_FAILED)
		difference = found;
}

static int real_time(clockid_t clock, struct timespec *now)
{
	static typeof(&clock_gettime) real;

	if (!real)
		real = (typeof(real))dlsym(RTLD_NEXT, "clock_gettime");
	return real(clock, now);
}

static long long nanoseconds(clockid_t clock)
{
	struct timespec now;

	real_time(clock, &now);
	return now.tv_sec * SECOND + now.tv_nsec;
}

int clock_gettime(clockid_t clock, struct timespec *now)
{
	long long wanted;
	int error = real_time(clock, now);

	if (error || (clock != CLOCK_REALTIME && clock != CLOCK_REALTIME_COARSE))
		return error;
	wanted = now->tv_sec * SECOND + now->tv_nsec + __atomic_load_n(difference, __ATOMIC_SEQ_CST);
	now->tv_sec = wanted / SECOND;
	now->tv_nsec = wanted % SECOND;
	return 0;
}

int gettimeofday(struct timeval *restrict now, void *restrict zone)
{
	struct timespec found;

	(void)zone;
	clock_gettime(CLOCK_REALTIME, &found);
	now->tv_sec = found.tv_sec;
	now->tv_usec = found.tv_nsec / 1000;
	return 0;
}

time_t time(time_t *now)
{
	struct timespec found;

	clock_gettime(CLOCK_REALTIME, &found);
	if (now)
		*now = found.tv_sec;
	return found.tv_sec;
}

int timespec_get(struct timespec *now, int base)
{
	return base == TIME_UTC && !clock_gettime(CLOCK_REALTIME, now) ? base : 0;
}

int clock_settime(clockid_t clock, const struct timespec *wanted)
{
	long long moment = wanted->tv_sec * SECOND + wanted->tv_nsec;

	if (clock != CLOCK_REALTIME || wanted->tv_sec < 0) {
		errno = EINVAL;
		return -1;
	}
	__atomic_store_n(difference, moment - nanoseconds(clock), __ATOMIC_SEQ_CST);
	return 0;
}

int settimeofday(const struct timeval *wanted, const struct timezone *zone)
{
	struct timespec moment;

	(void)zone;
	if (!wanted)
		return 0;
	moment.tv_sec = wanted->tv_sec;
	moment.tv_nsec = wanted->tv_usec * 1000;
	return clock_settime(CLOCK_REALTIME, &moment);
}

// The kernel does this slowly. Here the clock is right at once. The C library refuses what
// is too much, and that matters: enigma2 leaves the microseconds to chance.
#define MOST 2145  // seconds, as in glibc

int adjtime(const struct timeval *change, struct timeval *left)
{
	long long seconds;

	if (left)
		left->tv_sec = left->tv_usec = 0;
	if (!change)
		return 0;
	seconds = change->tv_sec + change->tv_usec / 1000000;
	if (seconds > MOST || seconds < -MOST) {
		errno = EINVAL;
		return -1;
	}
	__atomic_add_fetch(difference,
			   seconds * SECOND + change->tv_usec % 1000000 * 1000, __ATOMIC_SEQ_CST);
	return 0;
}
