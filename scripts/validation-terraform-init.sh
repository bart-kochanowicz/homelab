#!/usr/bin/env bash
set -euo pipefail

root=$1
init=(terraform "-chdir=$root" init -backend=false -input=false -lockfile=readonly)
if [[ -z ${VALIDATION_TERRAFORM_MIRROR:-} ]]; then
  exec "${init[@]}"
fi

mirror=$VALIDATION_TERRAFORM_MIRROR/${root##*/}
if [[ -d $mirror ]] && "${init[@]}" "-plugin-dir=$mirror"; then
  exit 0
fi
echo "Installing locked providers for $root from the configured sources"
"${init[@]}"
# Copy only provider packages, dereferencing Terraform's plugin cache links.
# The built-in terraform provider has no package.
source=$root/.terraform/providers
if [[ -d $source ]]; then
  mkdir -p "$mirror"
  cp -RL "$source/." "$mirror/"
fi
