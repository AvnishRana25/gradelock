#!/bin/bash
# A grader that could not set itself up, as when its test tools fail to install from the
# network. It runs no test, and still leaves a reward of 0. Read without care, that 0 is
# a rejection of whatever solution happened to be graded.
echo "could not install the test tools: the package index is unreachable" >&2
echo 0 > /logs/verifier/reward.txt
