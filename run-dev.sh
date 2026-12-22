#!/bin/sh
cd "$(dirname "$0")/src" && exec /usr/bin/env python3 -c 'from batterylife import main; import sys; sys.exit(main.main("dev"))' "$@"
