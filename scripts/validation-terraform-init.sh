#!/usr/bin/env bash
set -euo pipefail

root=$1
init=(terraform "-chdir=$root" init -backend=false -input=false -lockfile=readonly)
if [[ -z ${VALIDATION_TERRAFORM_MIRROR:-} ]]; then
  exec "${init[@]}"
fi

mkdir -p "$VALIDATION_TERRAFORM_MIRROR"
cache=$(cd "$VALIDATION_TERRAFORM_MIRROR" && pwd -P)
mirror=$cache/${root##*/}
executable_packages() {
  local provider
  for provider in "$mirror"/*/*/*/*/*/terraform-provider-*; do
    [[ -f $provider && -x $provider ]] || return 1
  done
}

if executable_packages && "${init[@]}" "-plugin-dir=$mirror"; then
  exit 0
fi
echo "Installing locked providers for $root from the configured sources"

data_dir=${TF_DATA_DIR:-.terraform}
if [[ $data_dir != /* ]]; then data_dir=$root/$data_dir; fi
source=$data_dir/providers
# Terraform's direct installer will not overwrite symlinks left by a mirror
# init. Remove only links into this validation mirror.
for package in "$source"/*/*/*/*/*; do
  if [[ -L $package && $(readlink "$package") == "$mirror/"* ]]; then
    unlink "$package"
  fi
done
"${init[@]}"

# Copy only installed providers, dereferencing any CLI plugin cache links.
if [[ -d $source ]]; then
  work=$(mktemp -d "$cache/.update.XXXXXX")
  trap 'rm -rf "$work"' EXIT
  mkdir "$work/providers"
  cp -RL "$source/." "$work/providers/"
  if [[ -e $mirror || -L $mirror ]]; then mv "$mirror" "$work/replaced"; fi
  mv "$work/providers" "$mirror"
fi
