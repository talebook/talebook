"""Publish and verify the Docker Hub SPA version tag."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path


LINUX = {
    "linux/amd64": "linux-amd64",
    "linux/arm64": "linux-arm64",
    "linux/arm/v7": "linux-arm-v7",
}
WINDOWS = "windows/amd64"
WINDOWS_VARIANTS = {20348: "ltsc2022", 17763: "ltsc2019"}
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


def read_digest(value):
    if not DIGEST.fullmatch(value):
        raise ValueError(f"Invalid image digest: {value!r}")
    return value


def output(*command, env=None):
    return subprocess.check_output(command, env=env, text=True).strip()


def crane_json(operation, ref, env=None):
    return json.loads(output("crane", operation, ref, env=env))


def windows_key(os_version):
    version = re.fullmatch(r"10\.0\.(17763|20348)\.\d+", os_version or "")
    if not version:
        raise ValueError(f"Unexpected Windows os.version: {os_version!r}")
    return f"{WINDOWS}/{version[1]}"


def platforms(index):
    result = {}
    for descriptor in index["manifests"]:
        platform = descriptor["platform"]
        name = f"{platform['os']}/{platform['architecture']}"
        variant = platform.get("variant")
        if name == WINDOWS:
            name = windows_key(platform.get("os.version"))
        elif variant and (name, variant) != ("linux/arm64", "v8"):
            name += f"/{variant}"
        if name in result:
            raise ValueError(f"Duplicate platform: {name}")
        result[name] = (read_digest(descriptor["digest"]), platform.get("os.version"))
    return result


def verify(index, expected):
    actual = platforms(index)
    if actual != expected:
        raise ValueError(f"Unexpected platforms: {actual}; expected {expected}")


def publish_windows(repo, version, build, digest):
    digest = read_digest(digest)
    source = f"ghcr.io/{repo}@{digest}"
    raw = output("crane", "manifest", source).encode()
    if f"sha256:{hashlib.sha256(raw).hexdigest()}" != digest:
        raise ValueError("The Windows source manifest does not match the requested digest")
    config_digest = read_digest(json.loads(raw)["config"]["digest"])
    config = crane_json("config", source)
    os_version = config.get("os.version")
    if (config.get("os"), config.get("architecture")) != ("windows", "amd64") or windows_key(
        os_version
    ) != f"{WINDOWS}/{build}":
        raise ValueError(f"The Windows source must be amd64 build {build}")
    alias = f"docker.io/{repo}:windows-spa-{WINDOWS_VARIANTS[build]}-{version}"
    subprocess.run(["crane", "copy", source, alias], check=True)
    if output("crane", "digest", alias) != digest:
        raise ValueError(f"Copied Windows manifest differs from the source for {build}")
    descriptor = {
        "digest": digest,
        "size": len(raw),
        "platform": {"os": "windows", "architecture": "amd64", "os.version": os_version},
    }
    return descriptor, config_digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--linux-digests", type=Path)
    parser.add_argument("--original-index", default="")
    parser.add_argument("--windows-digest", required=True)
    parser.add_argument("--windows-17763-digest", default="")
    args = parser.parse_args()
    if not re.fullmatch(r"v[0-9][a-zA-Z0-9_.-]{0,94}", args.version):
        parser.error("Expected a version tag beginning with v and a digit")
    if bool(args.original_index) == bool(args.linux_digests):
        parser.error("Pass exactly one existing index or Linux digest directory")

    repo = args.repository.lower()
    hub = f"docker.io/{repo}"
    tag = f"{hub}:{args.version}"
    if args.original_index:
        original = read_digest(args.original_index)
        original_ref = f"{hub}@{original}"
        expected = platforms(crane_json("manifest", original_ref))
        if set(expected) != set(LINUX):
            raise ValueError("The original index does not contain exactly the three Linux platforms")
        linux_sources = [original_ref]
    else:
        expected = {
            platform: (read_digest((args.linux_digests / name).read_text().strip()), None) for platform, name in LINUX.items()
        }
        linux_sources = [f"{hub}@{digest}" for digest, _ in expected.values()]
    builds = {20348: args.windows_digest}
    if args.windows_17763_digest:
        builds[17763] = args.windows_17763_digest
    result = {"image": tag}
    # Buildx infers OS and architecture from a single image, but its generated
    # descriptor may omit os.version. Supply the value from the verified config.
    # Omit mediaType so Buildx resolves the intended digest in the destination repository.
    with tempfile.TemporaryDirectory() as temp_dir:
        create = ["docker", "buildx", "imagetools", "create", "--tag", tag]
        for build, digest in builds.items():
            descriptor, config_digest = publish_windows(repo, args.version, build, digest)
            os_version = descriptor["platform"]["os.version"]
            expected[windows_key(os_version)] = (digest, os_version)
            path = Path(temp_dir) / f"windows-{build}.json"
            path.write_text(json.dumps(descriptor), encoding="utf-8")
            create.extend(("--file", str(path)))
            suffix = "_17763" if build == 17763 else ""
            result[f"windows_digest{suffix}"] = digest
            result[f"windows_config_digest{suffix}"] = config_digest
            result[f"windows_os_version{suffix}"] = os_version
        verify(json.loads(output(*create, "--dry-run", *linux_sources)), expected)
        if args.original_index and output("crane", "digest", tag) != original:
            # A previous successful run may already have published this exact index.
            verify(crane_json("manifest", tag), expected)
        else:
            subprocess.run([*create, *linux_sources], check=True)

    # Read back as an anonymous client to verify the public tag, not just a
    # locally assembled index or a response scoped to the publisher's credentials.
    with tempfile.TemporaryDirectory() as empty_config:
        anonymous = {**os.environ, "DOCKER_CONFIG": empty_config}
        verify(crane_json("manifest", tag, env=anonymous), expected)
        index_digest = read_digest(output("crane", "digest", tag, env=anonymous))

    result["index_digest"] = index_digest
    print(json.dumps({**result, "platforms": expected}, indent=2))
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
            for key, value in result.items():
                print(f"{key}={value}", file=stream)


if __name__ == "__main__":
    main()
