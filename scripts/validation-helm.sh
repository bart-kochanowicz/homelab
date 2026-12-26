#!/usr/bin/env bash
# Keep only charts and their integrity records in the CI cache.
set -euo pipefail

cache=.cache/helm
mkdir -p "$cache"
work=$(mktemp -d .cache/helm-work.XXXXXX)
trap 'rm -rf "$work"' EXIT
export HELM_REPOSITORY_CONFIG="$PWD/$work/repositories.yaml"
export HELM_REPOSITORY_CACHE="$PWD/$work/repository"
export HELM_CONTENT_CACHE="$PWD/$work/content"

retry() {
  local delay
  for delay in 2 4; do
    "$@" && return 0
    printf 'Retrying Helm download: %s\n' "$*" >&2
    sleep "$delay"
  done
  "$@"
}

digest() (
  [[ -d $1 && ! -L $1 ]] || return 1
  cd "$1" || return 1
  [[ -z $(find . ! -type f ! -type d -print -quit) ]] || return 1
  find . -type f ! -path './record' -print0 |
    LC_ALL=C sort -z | xargs -0 shasum -a 256 | shasum -a 256
)

cached() {
  local sum
  [[ -f $entry/record ]] && sum=$(digest "$entry" 2>/dev/null) &&
    [[ $(< "$entry/record") == "$version $sum" ]]
}

prepare() {
  local key=$1
  shift
  entry=$cache/$key
  version=$(printf '%s\n' "$@" | shasum -a 256)
}

store() {
  local source=$1 sum
  sum=$(digest "$source")
  printf '%s %s\n' "$version" "$sum" > "$source/record"
  if [[ -e $entry || -L $entry ]]; then mv "$entry" "$work/replaced-${entry##*/}"; fi
  mv "$source" "$entry"
}

check_dependencies() {
  local storage=$1 expected=$2 archive
  while IFS= read -r archive; do
    if [[ ! -s $storage/$archive ]]; then
      printf 'Missing Helm dependency: %s/%s\n' "$storage" "$archive" >&2
      return 1
    fi
  done <<< "$expected"
}

build_dependencies() {
  # Helm checks the lock against Chart.yaml, but can skip invalid packages.
  helm dependency build --skip-refresh "$1" && check_dependencies "$1/charts" "$2"
}

dependencies() {
  local dir=$1 staging=$work/${1##*/} repo repos expected
  expected=$(yq -er '.dependencies[] | .name + "-" + .version + ".tgz"' "$dir/Chart.lock")
  prepare "${dir##*/}" "$(shasum -a 256 "$dir/Chart.yaml" "$dir/Chart.lock")"
  if ! cached || ! check_dependencies "$entry" "$expected"; then
    echo "Fetching Helm dependencies for $dir"
    mkdir "$staging"
    cp "$dir/Chart.yaml" "$dir/Chart.lock" "$staging/"
    repos=$(yq -r '.dependencies[].repository | select(test("^https?://"))' "$staging/Chart.lock" | LC_ALL=C sort -u)
    while IFS= read -r repo; do
      [[ -n $repo ]] || continue
      retry helm repo add "$(printf '%s' "$repo" | shasum -a 256 | cut -d ' ' -f 1)" "$repo"
    done <<< "$repos"
    retry build_dependencies "$staging" "$expected"
    store "$staging/charts"
  fi
  mkdir -p "$dir/charts"
  # Helm would also remove outdated dependency archives on a rebuild.
  rm -f "$dir"/charts/*.tgz
  cp "$entry"/*.tgz "$dir/charts/"
}

download_chart() {
  local key=$1 repo=$2 name=$3 chart_version=$4 staging=$work/$1
  shift 4
  helm pull "$name" --repo "$repo" --version "$chart_version" --destination "$staging" "$@" || return 1
  if [[ $# -eq 0 ]]; then
    helm show chart "$staging/"*.tgz >/dev/null
  else
    [[ -f $staging/$name/Chart.yaml ]]
  fi
}

pull() {
  local key=$1 repo=$2 name=$3 chart_version=$4 staging=$work/$1
  shift 4
  prepare "$key" "$repo" "$name" "$chart_version" "$@"
  if ! cached; then
    echo "Fetching Helm chart $name $chart_version"
    mkdir "$staging"
    retry download_chart "$key" "$repo" "$name" "$chart_version" "$@"
    store "$staging"
  fi
}

case "$1" in
  dependencies)
    shift
    for dir in "$@"; do dependencies "$dir"; done
    ;;
  kustomize)
    dir=$2
    spec=$(yq -er '.helmCharts[] | [.repo, .name, .version] | join(" ")' "$dir/kustomization.yaml")
    while read -r repo name version; do
      # Kustomize looks for the unpacked chart in charts/<name>-<version>.
      destination=$dir/charts/$name-$version
      pull "${dir##*/}-$name" "$repo" "$name" "$version" --untar
      mkdir -p "$destination"
      if [[ -e $destination/$name ]]; then mv "$destination/$name" "$work/unpacked-$name"; fi
      cp -R "$entry/$name" "$destination/"
    done <<< "$spec"
    ;;
  argocd)
    repo=$(yq -er '.[0].vars.argocd_repo' system/bootstrap.yaml)
    name=$(yq -er '.[0].vars.argocd_chart' system/bootstrap.yaml)
    version=$(yq -er '.[0].vars.argocd_version' system/bootstrap.yaml)
    pull argocd "$repo" "$name" "$version" >&2
    printf '%s\n' "$entry/"*.tgz
    ;;
esac
