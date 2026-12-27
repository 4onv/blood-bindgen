#!/bin/sh
# Everything that the tests need, in the container.
set -eu
sh tests/install-libraries.sh
sudo apt-get install -y python3-venv libdigest-sha-perl
sh tests/install-blood.sh 0.0.25
python3 -m venv ~/.venv
~/.venv/bin/pip install -e '.[test]' ruff
