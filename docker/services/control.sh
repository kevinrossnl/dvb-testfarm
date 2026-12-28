#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
# The main process in the container of a service of the user. It does what
# docker/services/run.py does, but needs only a shell, `cat`, `rm`, `sleep`, `tail` and `tr`.
#
# Usage: control.sh PORT COMMAND...
#
# It reads commands from standard input (down, up, freeze, thaw, check) and answers
# each with a line: `done` or `failed: why`.
if [ "$0" != /opt/dvb-testfarm/control.sh ] || [ ! -e /.dockerenv ]; then
  echo "control.sh belongs in a container" # `down` ends every process it can see
  exit 1
fi
port=$(printf ':%04X' "$1")
shift
log=/tmp/service.log
code=/tmp/service.code # not from `wait`: some shells have forgotten it by then
child=

# Without a new process, because that would be one more to look at.
look() { # PROCESS: set parent and state
  parent='' state=''
  while read -r key value _; do
    case $key in PPid:) parent=$value ;; State:) state=$value ;; esac
  done 2>/dev/null <"/proc/$1/status"
  test -n "$parent"
}

# Set `mine` to the processes of the service. What came in through `docker exec` has
# a parent outside the container, and is left alone.
find_mine() {
  mine=
  for folder in /proc/[0-9]*; do
    process=${folder#/proc/}
    look "$process" && [ "$state" != Z ] || continue
    found=$state top=$process
    while [ "$top" != 0 ] && [ "$top" != 1 ] && [ "$top" != $$ ]; do
      look "$top" || break
      top=$parent
    done
    case $process in 1 | "$$") continue ;; esac
    [ "$top" = 0 ] || mine="$mine $process:$found"
  done
}

nap() { sleep 0.05 2>/dev/null || sleep 1; }

signal_all() { # SIGNAL, and the states that are good
  tries=0
  while [ $tries -lt 400 ]; do
    left=
    find_mine
    for one in $mine; do
      case $2 in *"${one#*:}"*) ;; *) left=yes && kill "-$1" "${one%:*}" 2>/dev/null ;; esac
    done
    test -n "$left" || return 0
    tries=$((tries + 1))
    nap
  done
  problem="waited for the processes of the service"
  return 1
}

ended() {
  look "$child" || return 0
  test "$state" = Z
}

check() {
  ended || return 0
  problem="the service ended with code $(cat $code 2>/dev/null): $(tail -n 8 $log 2>/dev/null | tr '\n' ' ')"
  return 1
}

listens() {
  for table in /proc/net/tcp /proc/net/tcp6; do
    while read -r _ address _ state _; do
      case $state$address in 0A*"$port") return 0 ;; esac
    done 2>/dev/null <$table
  done
  return 1
}

up() {
  if listens; then
    problem="its port is in use already"
    return 1
  fi
  rm -f $code
  (
    "$@" </dev/null >>$log 2>&1
    echo $? >$code
  ) &
  child=$!
  tries=0
  until listens; do
    check || return 1
    tries=$((tries + 1))
    if [ $tries -gt 600 ]; then
      problem="it does not listen on its port"
      return 1
    fi
    nap
  done
}

down() {
  signal_all KILL - || return 1
  wait "$child" 2>/dev/null
  return 0
}

while read -r word; do
  problem=
  case $word in
    up) up "$@" ;;
    down) down ;;
    freeze) check && signal_all STOP Tt ;;
    thaw) signal_all CONT RSDI ;;
    check) check ;;
  esac && echo "done" || echo "failed: $problem"
done
