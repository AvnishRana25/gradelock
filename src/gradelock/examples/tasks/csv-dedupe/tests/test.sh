#!/bin/bash
# Needs nothing from the network: the checks use the Python that is already in the image.
python3 "$(dirname "$0")/runner.py"
