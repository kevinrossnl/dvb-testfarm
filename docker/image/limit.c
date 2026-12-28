// SPDX-License-Identifier: GPL-2.0-or-later
// Run a command and stop it, and what it started, after a number of seconds. As
// `timeout -s KILL`, which not every image has. A test must not find a program
// that the image does not have, so this one is not in its PATH.

#define _GNU_SOURCE
#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

int main(int count, char **words)
{
	sigset_t child, before;
	int status;

	if (count < 3) {
		fputs("usage: limit SECONDS COMMAND...\n", stderr);
		return 125;
	}
	double seconds = atof(words[1]);
	struct timespec wait = {(time_t)seconds, (long)((seconds - (time_t)seconds) * 1e9)};
	sigemptyset(&child);
	sigaddset(&child, SIGCHLD);
	sigprocmask(SIG_BLOCK, &child, &before);
	pid_t pid = fork();
	if (pid < 0) {
		perror("limit");
		return 125;
	}
	if (!pid) {
		setpgid(0, 0);
		sigprocmask(SIG_SETMASK, &before, NULL);
		execvp(words[2], words + 2);
		int code = errno == ENOENT ? 127 : 126;
		fprintf(stderr, "%s: %s\n", words[2], strerror(errno));
		return code;
	}
	setpgid(pid, pid);
	if (sigtimedwait(&child, NULL, &wait) < 0)
		kill(-pid, SIGKILL);
	while (waitpid(pid, &status, 0) < 0 && errno == EINTR)
		;
	return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
}
