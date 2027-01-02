import json
import re
import runpy
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]


def workflow(name):
    with (ROOT / ".github" / "workflows" / name).open(encoding="utf-8") as file:
        return yaml.safe_load(file)


def workflow_step(job, name):
    for step in job["steps"]:
        if step.get("name") == name:
            return step
    raise AssertionError(f"workflow step not found: {name}")


@pytest.mark.skipif(sys.platform == "win32", reason="Linux build job runs Bash scripts")
@pytest.mark.parametrize(
    "event,changed,platforms",
    [
        ("pull_request", "false", ["linux/amd64"]),
        ("pull_request", "true", ["linux/amd64", "linux/arm/v7"]),
        ("push", "true", ["linux/amd64", "linux/arm64", "linux/arm/v7"]),
    ],
)
def test_build_matrix(event, changed, platforms, tmp_path):
    jobs = workflow("build.yml")["jobs"]
    script = workflow_step(jobs["prepare"], "Set build matrix")["run"]
    script = script.replace("${{ github.event_name }}", event)
    script = script.replace("${{ needs.changes.outputs.cross_platform }}", changed)
    output = tmp_path / "output"
    subprocess.run(["bash", "-ec", script], env={"GITHUB_OUTPUT": str(output)}, check=True)
    assert json.loads(output.read_text().removeprefix("matrix="))["platform"] == platforms


@pytest.mark.skipif(sys.platform == "win32", reason="Linux build job runs Bash scripts")
@pytest.mark.parametrize("platform", ["linux/arm/v7", "linux/amd64", "linux/arm64"])
def test_armv7_only_exports_spa(platform, tmp_path):
    job = workflow("build.yml")["jobs"]["build"]
    assert "if" not in workflow_step(job, "Build SPA")
    assert workflow_step(job, "Build SSR")["if"] == "matrix.platform != 'linux/arm/v7'"
    script = workflow_step(job, "Export digests")["run"].replace("/tmp/digests", str(tmp_path))
    name = platform.replace("/", "-")
    ssr = platform != "linux/arm/v7"
    script = script.replace("${{ steps.pname.outputs.name }}", name).replace("${{ steps.spa.outputs.digest }}", "spa")
    script = script.replace("${{ steps.ssr.outcome }}", "success" if ssr else "skipped")
    script = script.replace("${{ steps.ssr.outputs.digest }}", "ssr" if ssr else "")
    subprocess.run(["bash", "-ec", script], check=True)
    assert (tmp_path / "spa" / name).read_text().strip() == "spa"
    assert (tmp_path / "ssr" / name).exists() == ssr


def test_build_workflow_only_publishes_the_validated_dev_image_from_master():
    build_workflow = workflow("build.yml")
    build_job = build_workflow["jobs"]["build"]
    step = workflow_step(build_job, "Build development image")

    assert step["if"] == (
        "matrix.platform == 'linux/amd64' && "
        "(github.event_name == 'pull_request' || github.ref == 'refs/heads/master')"
    )
    assert step["uses"] == "docker/build-push-action@v5"
    assert step["with"]["target"] == "dev"
    assert step["with"]["platforms"] == "linux/amd64"
    assert step["with"]["push"] == (
        "${{ github.event_name == 'push' && github.ref == 'refs/heads/master' }}"
    )
    assert step["with"]["tags"].splitlines() == [
        "${{ env.REGISTRY }}/${{ env.IMAGE_NAME }}:dev",
        "${{ env.GHCR_REGISTRY }}/${{ env.IMAGE_NAME }}:dev",
    ]
    assert step["with"]["labels"] == "org.opencontainers.image.revision=${{ github.sha }}"


def test_build_workflow_publishes_docker_hub_and_ghcr_from_the_same_build():
    build_workflow = workflow("build.yml")
    jobs = build_workflow["jobs"]
    build = jobs["build"]
    merge = jobs["merge"]

    assert build_workflow["env"] == {
        "REGISTRY": "docker.io",
        "GHCR_REGISTRY": "ghcr.io",
        "IMAGE_NAME": "${{ github.repository }}",
    }

    for job in (build, merge):
        login = workflow_step(job, "Log in to GitHub Container Registry")
        assert login["uses"] == "docker/login-action@v3"
        assert login["with"] == {
            "registry": "${{ env.GHCR_REGISTRY }}",
            "username": "${{ github.actor }}",
            "password": "${{ secrets.GITHUB_TOKEN }}",
        }

    outputs = workflow_step(build, "Set build outputs")
    assert "type=image,name=${REGISTRY}/${IMAGE_NAME}" in outputs["run"]
    assert "type=image,name=${GHCR_REGISTRY}/${IMAGE_NAME}" in outputs["run"]
    assert outputs["env"]["GHCR_REGISTRY"] == "${{ env.GHCR_REGISTRY }}"

    for name in ("Create SPA manifest", "Create SSR manifest"):
        manifest = workflow_step(merge, name)
        assert 'for TARGET_REGISTRY in "$REGISTRY" "$GHCR_REGISTRY"' in manifest["run"]
        assert 'SRCS+=("${IMAGE}@$(cat "$f")")' in manifest["run"]
        assert manifest["env"]["GHCR_REGISTRY"] == "${{ env.GHCR_REGISTRY }}"


def test_windows_image_publish_retries_transient_ghcr_unknown_blob():
    job = workflow("build.yml")["jobs"]["build-windows"]
    run = workflow_step(job, "Publish Windows image")["run"]

    assert "$maxAttempts = 6" in run
    assert "for ($attempt = 1; $attempt -le $maxAttempts; $attempt++)" in run
    assert "Select-String -SimpleMatch -Quiet 'unknown blob'" in run
    assert "Retrying the same image push" in run
    assert "Start-Sleep -Seconds $delay" in run
    assert "$retryDelays = @(5, 15, 30, 60, 60)" in run


def test_build_workflow_filters_docker_jobs_to_image_inputs():
    jobs = workflow("build.yml")["jobs"]
    changes = jobs["changes"]
    prepare = jobs["prepare"]

    assert changes["permissions"] == {"contents": "read", "pull-requests": "read"}
    assert changes["outputs"]["docker"] == "${{ steps.decide.outputs.docker }}"
    assert prepare["needs"] == "changes"
    assert prepare["if"] == "${{ needs.changes.outputs.docker == 'true' }}"

    filter_step = workflow_step(changes, "Filter Docker build inputs")
    assert filter_step["if"] == "github.ref_type != 'tag'"
    assert filter_step["uses"] == "dorny/paths-filter@v3"
    assert filter_step["with"]["base"] == "${{ github.event_name == 'push' && github.event.before || '' }}"

    filters = yaml.safe_load(filter_step["with"]["filters"])
    assert filters == {
        "cross_platform": ["Dockerfile", ".github/workflows/build.yml"],
        "docker": [
            "app/**",
            "webserver/**",
            "voicebook/**",
            "conf/nginx/**",
            "conf/supervisor/**",
            "docker/**",
            "Dockerfile",
            ".dockerignore",
            "Makefile",
            "server.py",
            "requirements.txt",
            "requirements-test.txt",
            "scripts/upgrade/**",
            "tests/windows/**",
            "docker-compose.yml",
            "docker-compose.dev.yml",
            ".github/workflows/build.yml",
        ]
    }

    decide = workflow_step(changes, "Decide Docker build")
    assert decide["env"] == {
        "REF_TYPE": "${{ github.ref_type }}",
        "DOCKER_CHANGED": "${{ steps.filter.outputs.docker }}",
    }
    assert '[[ "$REF_TYPE" == "tag" || "$DOCKER_CHANGED" == "true" ]]' in decide["run"]


def test_docker_hub_spa_version_waits_for_the_release_builds():
    jobs = workflow("build.yml")["jobs"]
    release = jobs["release-spa-index"]
    assert release["needs"] == ["build", "build-windows", "build-windows-17763"]
    assert "github.ref_type == 'tag'" in release["if"]
    assert "needs.build-windows-17763.result == 'skipped'" in release["if"]
    assert release["uses"] == "./.github/workflows/docker-spa-release.yml"
    assert release["with"]["version"] == "${{ github.ref_name }}"
    assert release["with"]["windows_17763"] == "${{ needs.build-windows-17763.result == 'success' }}"

    digest = workflow_step(jobs["build-windows"], "Upload the Windows SPA release digest")
    assert digest["if"] == "github.ref_type == 'tag' && matrix.frontend == 'spa'"
    assert digest["with"]["name"] == "windows-spa-release-digest"

    publish = workflow_step(jobs["merge"], "Create SPA manifest")["run"]
    assert re.search(
        r'if \[\[ "\$TARGET_REGISTRY" == "\$GHCR_REGISTRY" \]\]; then\s+'
        r'TAGS\+=\("-t" "\$\{IMAGE\}:\$\{GITHUB_REF_NAME\}"\)',
        publish,
    )
    pull = workflow("docker-spa-release.yml")["jobs"]["verify-windows-pull"]
    assert pull["runs-on"] == "windows-2022"
    assert pull["needs"] == "publish"
    assert ":$env:VERSION" in pull["steps"][-1]["run"]
    assert "library-smoke.ps1 -Image $ref -HostBuild 20348 -ImageBuild 20348" in pull["steps"][-1]["run"]
    assert "-Pull" in pull["steps"][-1]["run"]


def test_spa_release_index_rejects_digest_changes_and_wrong_windows_build():
    verify = runpy.run_path(str(ROOT / "docker" / "publish-spa-release.py"))["verify"]
    entries = [
        ("linux/amd64", {"os": "linux", "architecture": "amd64"}, "a"),
        ("linux/arm64", {"os": "linux", "architecture": "arm64"}, "b"),
        ("linux/arm/v7", {"os": "linux", "architecture": "arm", "variant": "v7"}, "c"),
        ("windows/amd64/20348", {"os": "windows", "architecture": "amd64", "os.version": "10.0.20348.5873"}, "d"),
        ("windows/amd64/17763", {"os": "windows", "architecture": "amd64", "os.version": "10.0.17763.8276"}, "e"),
    ]
    manifests = [{"platform": platform, "digest": f"sha256:{digit * 64}"} for _, platform, digit in entries]
    expected = {name: (f"sha256:{digit * 64}", platform.get("os.version")) for name, platform, digit in entries}
    verify({"manifests": manifests}, expected)

    manifests[0]["digest"] = f"sha256:{'f' * 64}"
    with pytest.raises(ValueError, match="Unexpected platforms"):
        verify({"manifests": manifests}, expected)
    manifests[0]["digest"] = expected["linux/amd64"][0]

    manifests[-1]["platform"]["os.version"] = "10.0.17763.1"
    with pytest.raises(ValueError, match="Unexpected platforms"):
        verify({"manifests": manifests}, expected)

    manifests[-1]["platform"]["os.version"] = "10.0.20348.1"
    with pytest.raises(ValueError, match="Duplicate platform"):
        verify({"manifests": manifests}, expected)


def test_windows_compatibility_jobs_use_native_hosts_and_isolation():
    native = workflow("build.yml")["jobs"]["build-windows-17763"]
    assert "github.ref_type == 'tag'" in native["if"]
    assert "TALEBOOK_WINDOWS_17763_ENABLED" in native["if"]
    assert native["runs-on"] == ["self-hosted", "Windows", "X64", "talebook-windows-17763"]
    build = workflow_step(native, "Build and verify SPA on Windows build 17763")["run"]
    assert "-WindowsBase $base" in build and "-HostBuild 17763 -ImageBuild 17763" in build
    jobs = workflow("windows-spa-compat.yml")["jobs"]
    matrix = workflow_step(jobs["prepare"], "Select native hosts")["run"]
    for build in ("19044", "19045"):
        assert f'"talebook-windows-{build}"],image:17763,isolation:"hyperv"' in matrix
    probe = jobs["verify"]["steps"][-1]["run"]
    assert "Isolation = $env:ISOLATION" in probe and "Pull = $true" in probe
    assert "windows-spa-ltsc2019-$env:VERSION" in probe and "throw $failure" in probe


def test_docker_root_context_is_a_runtime_input_allowlist():
    rules = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()

    assert rules[1] == "**"
    for path in (
        "!Dockerfile",
        "!requirements.txt",
        "!requirements-test.txt",
        "!server.py",
        "!app/**",
        "!conf/**",
        "!docker/**",
        "!webserver/**",
        "!tests/**",
    ):
        assert path in rules

    assert "!design/**" not in rules
    assert "!document/**" not in rules
    assert "app/test" in rules


def test_test_sources_are_available_to_test_and_dev_but_not_production():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    stage_parents = {
        stage.lower(): parent.lower()
        for parent, stage in re.findall(
            r"^FROM\s+(\S+)\s+AS\s+(\S+)\s*$",
            dockerfile,
            re.MULTILINE | re.IGNORECASE,
        )
    }

    assert stage_parents["test"] == "server"
    assert stage_parents["dev"] == "test"
    assert stage_parents["production"] == "server"
    assert stage_parents["production-ssr"] == "production"
    assert stage_parents["production-spa"] == "production"
    assert "COPY tests/ /var/www/talebook/tests/" in dockerfile
    assert "--build-context" not in makefile
