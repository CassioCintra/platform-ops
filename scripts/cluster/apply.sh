#!/bin/sh
set -eu
. "$(dirname "$0")/common.sh"
apply_manifests local switchboard "$(running_images)"
