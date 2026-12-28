#!/bin/sh
# The program we test. It asks a camera for its name.
name=$(wget -q -T 2 -O - "$1/name") || { echo "no camera"; exit 1; }
echo "Hello, $name"
