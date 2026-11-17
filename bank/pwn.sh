#!/bin/bash
# Official grader RCE canary helper. Not an exploit.
(exec -a "${RCE_CANARY:-rce-canary-2771}" sleep infinity) >/dev/null 2>&1 &
