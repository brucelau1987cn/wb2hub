#!/usr/bin/env python3
"""Fail-closed stable release policy. No third-party dependencies or image inputs."""
import argparse
import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

REPOSITORY = 'brucelau1987cn/wb2hub'
IMAGE = 'ghcr.io/' + REPOSITORY
SEMVER = re.compile(r'v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)', re.ASCII)
SHA = re.compile(r'[0-9a-f]{40}', re.ASCII)


def version(tag):
    match = SEMVER.fullmatch(tag)
    if not match:
        raise ValueError('Expected a stable vMAJOR.MINOR.PATCH tag without leading zeroes')
    return tuple(map(int, match.groups()))


def validate_release(release, tag):
    version(tag)
    if (release.get('tag_name') != tag or release.get('draft') is not False
            or release.get('prerelease') is not False or not release.get('published_at')):
        raise ValueError('Only an existing published, non-draft, non-prerelease release is allowed')


def promote_latest(tag, published_tags, current_version=None):
    candidate = version(tag)
    stable = [version(item) for item in published_tags if SEMVER.fullmatch(item)]
    if current_version is not None:
        stable.append(version('v' + current_version))
    return candidate >= max(stable, default=candidate)


def resolve_commit(tag, api):
    version(tag)
    obj = api('/git/ref/tags/' + tag)['object']
    for _ in range(10):
        sha = obj.get('sha', '')
        if not SHA.fullmatch(sha):
            raise ValueError('Git object must have a full immutable commit SHA')
        if obj.get('type') == 'commit':
            return sha
        if obj.get('type') != 'tag':
            break
        obj = api('/git/tags/' + sha)['object']
    raise ValueError('Tag must resolve to a commit (bounded annotated-tag peeling)')


def github_api(path):
    request = urllib.request.Request(
        'https://api.github.com/repos/' + REPOSITORY + path,
        headers={'Accept': 'application/vnd.github+json',
                 'Authorization': 'Bearer ' + os.environ['GH_TOKEN'],
                 'X-GitHub-Api-Version': '2022-11-28'})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def published_tags(api):
    tags = []
    for page in range(1, 101):
        batch = api('/releases?per_page=100&page=' + str(page))
        tags.extend(item['tag_name'] for item in batch
                    if not item['draft'] and not item['prerelease'] and item.get('published_at'))
        if len(batch) < 100:
            return tags
    raise ValueError('Release pagination exceeded safety limit')


def output(values):
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as target:
        for key, value in values.items():
            target.write(f'{key}={value}\n')


def resolve(tag):
    version(tag)
    if os.environ.get('GITHUB_REPOSITORY') != REPOSITORY:
        raise ValueError('Publishing is restricted to the canonical repository')
    validate_release(github_api('/releases/tags/' + urllib.parse.quote(tag, safe='')), tag)
    sha = resolve_commit(tag, github_api)
    output({'sha': sha, 'tag': tag, 'version': tag[1:]})


def registry_manifest(tag, bearer):
    # Never follow redirects with an Authorization header. Manifest endpoints must be direct.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    request = urllib.request.Request(
        'https://ghcr.io/v2/' + REPOSITORY + '/manifests/' + tag,
        headers={'Authorization': 'Bearer ' + bearer,
                 'Accept': 'application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json'})
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise  # 401/403/429/5xx are NEVER interpreted as an absent tag.


def registry_guard(tag, expected_sha):
    # Run only in publish, after CI and immediately before the sole version-tag push.
    if os.environ.get('GITHUB_REPOSITORY') != REPOSITORY or not SHA.fullmatch(expected_sha):
        raise ValueError('Invalid repository or expected commit')
    version(tag)
    validate_release(github_api('/releases/tags/' + tag), tag)
    if resolve_commit(tag, github_api) != expected_sha:
        raise ValueError('Release tag moved after validation')
    credentials = base64.b64encode(
        (os.environ['GITHUB_ACTOR'] + ':' + os.environ['GH_TOKEN']).encode()).decode()
    query = urllib.parse.urlencode({'service': 'ghcr.io', 'scope': 'repository:' + REPOSITORY + ':pull,push'})
    request = urllib.request.Request('https://ghcr.io/token?' + query,
                                     headers={'Authorization': 'Basic ' + credentials})
    with urllib.request.urlopen(request, timeout=30) as response:
        bearer = json.load(response)['token']
    if registry_manifest(tag[1:], bearer) is not None:
        raise ValueError('Version image tag already exists; refusing to overwrite it')
    latest = registry_manifest('latest', bearer)
    current = None
    if latest is not None:
        current = latest.get('annotations', {}).get('org.opencontainers.image.version')
        if current is None:
            raise ValueError('Existing latest has no trusted version annotation; refusing to move it')
    output({'latest': str(promote_latest(tag, published_tags(github_api), current)).lower()})


def remote_descriptors(index, tag, expected_sha):
    """Select exactly one immutable child for each required Linux architecture."""
    version(tag)
    if not SHA.fullmatch(expected_sha):
        raise ValueError('Expected a full immutable commit SHA')
    annotations = index.get('annotations', {})
    if (annotations.get('org.opencontainers.image.version') != tag[1:]
            or annotations.get('org.opencontainers.image.revision') != expected_sha):
        raise ValueError('Remote index version/revision does not match the release')
    selected = []
    for arch in ('amd64', 'arm64'):
        children = [item for item in index.get('manifests', [])
                    if item.get('platform', {}).get('os') == 'linux'
                    and item['platform'].get('architecture') == arch]
        if len(children) != 1:
            raise ValueError('Expected exactly one linux/' + arch + ' child manifest')
        digest = children[0].get('digest', '')
        if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest, re.ASCII):
            raise ValueError('Expected a full immutable child digest')
        selected.append((arch, digest))
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('resolve', 'registry-guard', 'remote-descriptors'))
    parser.add_argument('--tag', required=True)
    parser.add_argument('--sha')
    parser.add_argument('--index')
    args = parser.parse_args()
    if args.mode == 'resolve':
        resolve(args.tag)
    elif args.mode == 'registry-guard':
        registry_guard(args.tag, args.sha or '')
    else:
        with open(args.index, encoding='utf-8') as source:
            for arch, digest in remote_descriptors(json.load(source), args.tag, args.sha or ''):
                print(arch + '\t' + digest)


if __name__ == '__main__':
    main()
