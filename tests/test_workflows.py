"""Immutable intake comparisons constrain every native recipe and unrelated test."""

import os
import re
import subprocess
import unittest

import yaml
from helper_support import ROOT, original
import native


def load(name, intake=False):
    raw = original(".github/workflows/" + name) if intake else (
        ROOT / ".github/workflows" / name).read_bytes()
    return yaml.load(raw, Loader=yaml.BaseLoader)


class WorkflowTests(unittest.TestCase):
    def test_exact_manual_build_source_only_bump_and_no_linkage(self):
        build, bump = load("release.yml"), load("bump-version.yml")
        self.assertEqual(build["name"], "Build")
        self.assertEqual(build["on"], {"workflow_dispatch": ""})
        self.assertEqual(set(bump["on"]), {"workflow_dispatch"})
        inputs = bump["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(set(inputs), {"mode"})
        self.assertEqual(inputs["mode"], {
            "type": "choice", "description": "Semantic version bump",
            "options": ["patch", "minor", "major"], "default": "patch", "required": "true"})
        self.assertEqual(build["concurrency"],
                         {"group": "cld2-publication", "cancel-in-progress": "false"})
        for workflow in (build, bump):
            for job in workflow["jobs"].values():
                self.assertNotIn("if", job)
                for step in job.get("steps", []):
                    self.assertNotIn("if", step)
                    forbidden_commands = ("workflow run", "repository_dispatch")
                    if step.get("name") != "Require manual main release":
                        forbidden_commands += ("workflow_dispatch",)
                    for forbidden in forbidden_commands:
                        self.assertNotIn(forbidden, step.get("run", ""))
                    self.assertNotIn("${{", step.get("run", ""))
        raw = (ROOT / ".github/workflows/release.yml").read_text()
        for forbidden in ("inputs.", "github.ref", "softprops", "bump.py"):
            self.assertNotIn(forbidden, raw)

    def test_all_checkouts_sha_and_inherited_scoped_conversion_before_checkout(self):
        self.assertEqual(sorted(path.name for path in (ROOT / ".github/workflows").glob("*.yml")),
                         ["bump-version.yml", "release.yml", "test.yml",
                          "windows-signing-canary.yml", "windows-signing-subject-probe.yml"])
        for name in ("bump-version.yml", "release.yml", "test.yml"):
            path = ROOT / ".github/workflows" / name
            workflow = load(name)
            self.assertEqual(workflow["env"]["GIT_CONFIG_COUNT"], "1")
            self.assertEqual(workflow["env"]["GIT_CONFIG_KEY_0"], "core.autocrlf")
            self.assertEqual(workflow["env"]["GIT_CONFIG_VALUE_0"], "false")
            self.assertNotIn("git config --global", path.read_text())
            for job in workflow["jobs"].values():
                if "uses" in job:
                    continue
                checkouts = [step for step in job["steps"] if
                             step.get("uses", "").startswith("actions/checkout@")]
                self.assertEqual(len(checkouts), 1)
                self.assertEqual(checkouts[0]["with"], {
                    "ref": "${{ github.sha }}", "submodules": "recursive", "fetch-depth": "0"})

    def test_signing_canary_is_nonpublishing_and_passes_same_run_artifact(self):
        workflow = load("windows-signing-canary.yml")
        self.assertEqual(workflow["on"], {"workflow_dispatch": {"inputs": {"sign": {
            "description": "Invoke the shared signer after the unsigned build",
            "type": "boolean", "default": "false", "required": "true"}}}})
        self.assertEqual(workflow["permissions"], {})
        self.assertEqual(workflow["env"]["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual({key: workflow["env"][key] for key in
                          ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0")},
                         {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.autocrlf",
                          "GIT_CONFIG_VALUE_0": "false"})
        self.assertEqual(set(workflow["jobs"]), {"build", "sign", "macos-handoff"})
        build, sign = workflow["jobs"]["build"], workflow["jobs"]["sign"]
        self.assertEqual(build["if"], "${{ github.ref == 'refs/heads/main' && "
                         "github.event_name == 'workflow_dispatch' }}")
        self.assertEqual(build["permissions"], {"contents": "read"})
        self.assertEqual(build["outputs"], {
            "artifact-id": "${{ steps.unsigned.outputs.artifact-id }}",
            "artifact-digest": "${{ steps.unsigned.outputs.artifact-digest }}"})
        checkout, native_build, upload = build["steps"]
        self.assertEqual(checkout["uses"], "actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683")
        self.assertEqual(checkout["with"], {
            "ref": "${{ github.sha }}", "submodules": "recursive", "fetch-depth": "0",
            "persist-credentials": "false"})
        self.assertEqual(native_build["run"], "./.github/scripts/native.ps1")
        self.assertEqual(upload["id"], "unsigned")
        self.assertEqual(upload["uses"], "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02")
        self.assertEqual(upload["with"]["path"], str(native.WINDOWS))
        self.assertEqual(upload["with"]["if-no-files-found"], "error")
        self.assertEqual(sign["needs"], "build")
        self.assertEqual(sign["if"], "${{ inputs.sign }}")
        self.assertEqual(sign["permissions"],
                         {"contents": "read", "actions": "read", "id-token": "write"})
        self.assertEqual(sign["uses"], "miyako/4d-windows-signing/.github/workflows/"
                         "sign-windows.yml@64b109de5473650452815bffe045dc2006abfaf4")
        self.assertEqual(sign["with"], {
            "unsigned-artifact-id": "${{ needs.build.outputs.artifact-id }}",
            "unsigned-artifact-digest": "${{ needs.build.outputs.artifact-digest }}"})
        handoff = workflow["jobs"]["macos-handoff"]
        self.assertEqual(handoff["needs"], ["build", "sign"])
        self.assertEqual(handoff["if"], "${{ inputs.sign }}")
        self.assertEqual(handoff["permissions"], {"contents": "read", "actions": "read"})
        self.assertEqual(len(handoff["steps"]), 5)
        self.assertEqual([step.get("run") for step in handoff["steps"][-3:]], [
            "python3 .github/scripts/signed_windows.py", "bash .github/scripts/native.sh build",
            "bash .github/scripts/native.sh merge"])
        self.assertNotIn("secrets.", (ROOT / ".github/workflows/windows-signing-canary.yml").read_text())

    def test_release_requires_signed_main_artifact_before_macos_publication(self):
        release = load("release.yml")
        self.assertEqual(release["permissions"], {})
        jobs = release["jobs"]
        self.assertIn('GITHUB_REF', jobs["version"]["steps"][0]["run"])
        self.assertIn('refs/heads/main', jobs["version"]["steps"][0]["run"])
        build, sign, mac = jobs["build-windows"], jobs["sign-windows"], jobs["build-macos"]
        self.assertEqual(build["permissions"], {"contents": "read"})
        self.assertEqual(build["outputs"], {
            "artifact-id": "${{ steps.unsigned.outputs.artifact-id }}",
            "artifact-digest": "${{ steps.unsigned.outputs.artifact-digest }}"})
        self.assertEqual(sign["needs"], "build-windows")
        self.assertEqual(sign["permissions"],
                         {"contents": "read", "actions": "read", "id-token": "write"})
        self.assertEqual(sign["uses"], "miyako/4d-windows-signing/.github/workflows/"
                         "sign-windows.yml@64b109de5473650452815bffe045dc2006abfaf4")
        self.assertEqual(sign["with"], {
            "unsigned-artifact-id": "${{ needs.build-windows.outputs.artifact-id }}",
            "unsigned-artifact-digest": "${{ needs.build-windows.outputs.artifact-digest }}"})
        self.assertEqual(mac["needs"], ["version", "build-windows", "sign-windows"])
        handoff = next(step for step in mac["steps"]
                       if step.get("run") == "python3 .github/scripts/signed_windows.py")
        self.assertEqual(handoff["env"], {
            "GH_TOKEN": "${{ github.token }}",
            "UNSIGNED_ARTIFACT_ID": "${{ needs.build-windows.outputs.artifact-id }}",
            "UNSIGNED_ARTIFACT_DIGEST": "${{ needs.build-windows.outputs.artifact-digest }}",
            "SIGNED_ARTIFACT_ID": "${{ needs.sign-windows.outputs.signed-artifact-id }}",
            "SIGNED_ARTIFACT_DIGEST": "${{ needs.sign-windows.outputs.signed-artifact-digest }}"})
        self.assertLess(mac["steps"].index(handoff),
                        next(i for i, step in enumerate(mac["steps"])
                             if step.get("run") == "bash .github/scripts/native.sh merge"))

    def test_release_context_guard_rejects_nonmain_or_nonmanual(self):
        guard = load("release.yml")["jobs"]["version"]["steps"][0]["run"]
        for ref, event, expected in (("refs/heads/main", "workflow_dispatch", 0),
                                     ("refs/heads/feature", "workflow_dispatch", 1),
                                     ("refs/tags/v1.0.5", "workflow_dispatch", 1),
                                     ("refs/heads/main", "push", 1)):
            with self.subTest(ref=ref, event=event):
                result = subprocess.run(["bash", "-e", "-c", guard], capture_output=True,
                                        env={**os.environ, "GITHUB_REF": ref,
                                             "GITHUB_EVENT_NAME": event})
                self.assertEqual(result.returncode, expected)

    def test_original_test_trigger_topology_and_all_original_commands_exact(self):
        before, after = load("test.yml", True), load("test.yml")
        self.assertEqual(before["on"], after["on"])
        self.assertEqual(after["on"], {"push": {"tags": ["*"]}, "workflow_dispatch": ""})
        after.pop("env")
        steps = after["jobs"]["test"]["steps"]
        steps[0]["with"].pop("ref")
        for step in steps:
            if "run" in step:
                step["run"] = re.sub(r"^# shellcheck disable=SC[0-9]+\n", "", step["run"], flags=re.M)
        self.assertEqual(after, before)

    def test_intake_native_cmake_all_bytes_except_approved_single_cleanup_line(self):
        before = original("CLD2/CMakeLists.txt")
        after = (ROOT / "CLD2/CMakeLists.txt").read_bytes()
        self.assertEqual(after, before.replace(
            b'COMMAND ${CMAKE_COMMAND} -E remove_directory "${PLUGIN_OUTPUT}"',
            b'COMMAND python3 "${CMAKE_CURRENT_SOURCE_DIR}/../.github/scripts/native.py" clean-bundle'))
        for name in ("CLD2/Info.plist", "CLD2/manifest.json", ".gitmodules",
                     "CLD2/CLD2-test/Plugins/CLD2.bundle/Contents/Info.plist",
                     "CLD2/CLD2-test/Plugins/CLD2.bundle/Contents/MacOS/CLD2",
                     "CLD2/CLD2-test/Plugins/CLD2.bundle/Contents/Resources/manifest.json"):
            self.assertEqual((ROOT / name).read_bytes(), original(name), name)
        self.assertEqual(subprocess.check_output(["git", "ls-tree", "HEAD", "--",
                                                  "4D-Plugin-SDK", "cld2-src"], cwd=ROOT).decode(),
                         "160000 commit cd97d1876d4258b56d2516e8ad2816f4ee93e0b5\t4D-Plugin-SDK\n"
                         "160000 commit b56fa78a2fe44ac2851bae5bf4f4693a0644da7b\tcld2-src\n")

    def test_original_native_commands_and_outputs_are_not_reinvented(self):
        before, after = load("release.yml", True), load("release.yml")
        self.assertEqual(set(after["jobs"]), set(before["jobs"]) | {"sign-windows"})
        for name in before["jobs"]:
            job = after["jobs"][name]
            self.assertEqual(job["runs-on"], before["jobs"][name]["runs-on"])
            if name != "build-macos":
                self.assertEqual(job.get("needs"), before["jobs"][name].get("needs"))
        mac_before = before["jobs"]["build-macos"]["steps"]
        mac_after = after["jobs"]["build-macos"]["steps"]
        get = lambda steps, name: next(step for step in steps if step.get("name") == name)
        for name in ("import Developer ID certificate",):
            self.assertEqual(get(mac_after, name), get(mac_before, name))
        credentials = get(mac_before, "store notarytool credentials")["run"]
        self.assertEqual(get(mac_after, "store notarytool credentials")["run"],
                         "set -euo pipefail\n" + credentials)
        windows = (ROOT / ".github/scripts/native.ps1").read_text()
        self.assertIn("Set-Location cmake-build", windows)
        self.assertIn("cmake .. -A x64\n", windows)
        self.assertIn("cmake --build . --config Release\n", windows)
        self.assertIn("catch [System.Management.Automation.ItemNotFoundException]", windows)
        self.assertNotIn("SilentlyContinue", windows)
        self.assertNotRegex(windows, r"catch\s*\{")
        native_shell = (ROOT / ".github/scripts/native.sh").read_text()
        expected_build = get(mac_before, "build macOS plugin (universal)")["run"].replace(
            "${{ env.PRODUCT_NAME }}", "CLD2").replace(
            "${{ env.MACOS_DEPLOYMENT_TARGET }}", "${MACOS_DEPLOYMENT_TARGET:?}")
        normalized = "\n".join(line.strip() for line in native_shell.splitlines())
        self.assertIn("\n".join(line.strip() for line in expected_build.splitlines()), normalized)
        self.assertIn("codesign --verbose --deep --timestamp --force --options=runtime", native_shell)
        self.assertIn('ditto -c -k --keepParent "$BUNDLE_PATH" "$ZIP_PATH"', native_shell)
        self.assertIn('hdiutil create -format UDBZ -volname CLD2 -srcfolder "$BUNDLE_PATH" "$DMG_PATH"',
                      native_shell)
        self.assertIn("codesign --verify --deep --strict", native_shell)
        self.assertEqual(str(native.WINDOWS),
                         "CLD2/CLD2-test/Plugins/CLD2/Contents/Windows64/CLD2.4DX")
        self.assertEqual(get(after["jobs"]["build-windows"]["steps"],
                             "Upload unsigned Windows plugin")["with"],
                         {"name": "windows-unsigned-${{ github.run_id }}-${{ github.run_attempt }}",
                          "path": str(native.WINDOWS), "if-no-files-found": "error",
                          "retention-days": "1"})

    def test_generated_paths_closed_families_no_broad_exemption(self):
        for path in ("CLD2/cmake-build/CMakeCache.txt",
                     "CLD2/cmake-build/CMakeFiles/CMakeDirectoryInformation.cmake",
                     "CLD2/cmake-build/CMakeFiles/CLD2.dir/CLD2-4dplugin.cpp.o",
                     "CLD2/cmake-build/CLD2.bundle/Contents/MacOS/CLD2"):
            self.assertTrue(native.generated(path), path)
        for path in ("CLD2/cmake-build/anything.o",
                     "CLD2/cmake-build/CMakeFiles/Other.dir/CLD2-4dplugin.cpp.o",
                     "CLD2/cmake-build/CMakeFiles/CLD2.dir/arbitrary/CLD2-4dplugin.cpp.o",
                     "CLD2/cmake-build/CMakeFiles/CLD2.dir/unexpected.cpp.o",
                     "CLD2/cmake-build/XCBuildData/build.db",
                     "CLD2/cmake-build/libarchive/libarchive.a",
                     "CLD2/CLD2-test/Plugins/Default/CLD2.bundle/Contents/Info.plist",
                     "CLD2/CLD2-test/Plugins/CLD2.bundle/Contents/Resources/arbitrary"):
            self.assertFalse(native.generated(path), path)
