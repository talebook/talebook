"""Publish and verify the four-platform Docker Hub SPA version tag."""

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
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


def read_digest(value):
    if not DIGEST.fullmatch(value):
        raise ValueError(f"Invalid image digest: {value!r}")
    return value


def output(*command, env=None):
    return subprocess.check_output(command, env=env, text=True).strip()


def crane_json(operation, ref, env=None):
    return json.loads(output("crane", operation, ref, env=env))


def platforms(index):
    result = {}
    for descriptor in index["manifests"]:
        platform = descriptor["platform"]
        name = f"{platform['os']}/{platform['architecture']}"
        variant = platform.get("variant")
        if variant and (name, variant) != ("linux/arm64", "v8"):
            name += f"/{variant}"
        if name in result:
            raise ValueError(f"Duplicate platform: {name}")
        result[name] = (read_digest(descriptor["digest"]), platform.get("os.version"))
    return result


def verify(index, expected):
    actual = platforms(index)
    if actual != expected:
        raise ValueError(f"Unexpected platforms: {actual}; expected {expected}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--linux-digests", type=Path)
    parser.add_argument("--original-index", default="")
    parser.add_argument("--windows-digest", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"v[0-9][a-zA-Z0-9_.-]{0,94}", args.version):
        parser.error("Expected a version tag beginning with v and a digit")
    if bool(args.original_index) == bool(args.linux_digests):
        parser.error("Pass exactly one existing index or Linux digest directory")

    repo = args.repository.lower()
    hub = f"docker.io/{repo}"
    tag = f"{hub}:{args.version}"
    windows_digest = read_digest(args.windows_digest)
    source = f"ghcr.io/{repo}@{windows_digest}"
    raw_manifest = output("crane", "manifest", source).encode()
    if f"sha256:{hashlib.sha256(raw_manifest).hexdigest()}" != windows_digest:
        raise ValueError("The source manifest bytes do not match the requested Windows digest")
    source_manifest = json.loads(raw_manifest)
    config_digest = read_digest(source_manifest["config"]["digest"])
    config = crane_json("config", source)
    os_version = config.get("os.version", "")
    if (config.get("os"), config.get("architecture")) != ("windows", "amd64") or not re.fullmatch(
        r"10\.0\.20348\.\d+", os_version
    ):
        raise ValueError("The Windows source is not a Windows Server 2022 amd64 image")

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
    expected[WINDOWS] = (windows_digest, os_version)

    # Copy all layers before creating the public index. The immutable GHCR manifest
    # is preserved, including its image config and Windows build metadata.
    windows_tag = f"{hub}:windows-spa-ltsc2022-{args.version}"
    subprocess.run(["crane", "copy", source, windows_tag], check=True)
    if output("crane", "digest", windows_tag) != windows_digest:
        raise ValueError("Docker Hub Windows manifest differs from the GHCR source")
    # Buildx infers OS and architecture from a single image, but its generated
    # descriptor may omit os.version. Supply the value from the verified config.
    # Omit mediaType so Buildx resolves the intended digest in the destination repository.
    with tempfile.TemporaryDirectory() as temp_dir:
        descriptor = Path(temp_dir) / "windows.json"
        descriptor.write_text(
            json.dumps(
                {
                    "digest": windows_digest,
                    "size": len(raw_manifest),
                    "platform": {"os": "windows", "architecture": "amd64", "os.version": os_version},
                }
            ),
            encoding="utf-8",
        )
        create = ["docker", "buildx", "imagetools", "create", "--tag", tag, "--file", str(descriptor)]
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

    result = {
        "image": tag,
        "index_digest": index_digest,
        "windows_digest": windows_digest,
        "windows_config_digest": config_digest,
        "windows_os_version": os_version,
    }
    print(json.dumps({**result, "platforms": expected}, indent=2))
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
            for key, value in result.items():
                print(f"{key}={value}", file=stream)


if __name__ == "__main__":
    main()
