/* SPDX-License-Identifier: GPL-2.0-or-later
 *
 * ofgwrite stops when it was built for a pc, so that nobody overwrites the disk
 * of a computer. Here it runs in a container without any disk. This file is read
 * before ofgwrite.c: first every system header, which need to know the
 * processor, and then the names are taken away that ofgwrite.c looks at.
 */
#include <sys/types.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <getopt.h>
#include <linux/reboot.h>
#include <mntent.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <syslog.h>
#include <unistd.h>
#include <openssl/evp.h>
#include <busybox/include/libbb.h>

#undef __i386
#undef __x86_64__
