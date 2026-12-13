"""Fail-closed checks for the same-run Windows signing handoff."""

import copy
import io
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import signed_windows as handoff


def archive(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as package:
        for name, content in files:
            package.writestr(name, content)
    return output.getvalue()


def plugin():
    unsigned = bytearray(512)
    unsigned[:2] = b"MZ"
    struct.pack_into("<I", unsigned, 60, 128)
    unsigned[128:132] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", unsigned, 132, 0x8664, 1, 0, 0, 0, 240, 0x2000)
    struct.pack_into("<H", unsigned, 152, 0x20B)
    struct.pack_into("<I", unsigned, 152 + 108, 16)
    signed = bytearray(unsigned)
    struct.pack_into("<I", signed, 152 + 64, 123)
    struct.pack_into("<II", signed, 152 + 144, len(unsigned), 16)
    signed.extend(struct.pack("<IHH", 16, 0x200, 2) + b"signhere")
    return bytes(unsigned), bytes(signed)


class SignedWindowsTests(unittest.TestCase):
    def setUp(self):
        self.original, self.signed = plugin()
        self.unsigned_zip = archive([("CLD2.4DX", self.original)])
        self.context = {
            "sha": "a" * 40, "run_id": "123", "attempt": "1",
            "workflow_ref": handoff.REPOSITORY + "/.github/workflows/release.yml@refs/heads/main",
            "unsigned_id": "456", "unsigned_digest": handoff.sha256(self.unsigned_zip)}
        self.receipt = {
            "schema_version": 1,
            "source": {
                "repository": handoff.REPOSITORY, "repository_id": "1341110594",
                "owner_id": "1725068", "workflow_ref": self.context["workflow_ref"],
                "service_workflow_ref": handoff.WORKFLOW, "ref": "refs/heads/main",
                "event": "workflow_dispatch", "commit": self.context["sha"],
                "run_id": "123", "run_attempt": "1", "artifact_id": "456",
                "artifact_sha256": self.context["unsigned_digest"],
                "policy_ref": "miyako/4d-windows-signing@refs/heads/main",
                "policy_sha": "b" * 40},
            "files": [{
                "path": "CLD2.4DX", "original_sha256": handoff.sha256(self.original),
                "signed_sha256": handoff.sha256(self.signed),
                "signature": {"path": "CLD2.4DX", "valid": True, "timestamped": True}}]}

    def signed_zip(self, receipt=None, original=None, signed=None, extra=()):
        return archive([
            ("evidence.json", json.dumps(self.receipt if receipt is None else receipt).encode()),
            ("original/CLD2.4DX", self.original if original is None else original),
            ("signed/CLD2.4DX", self.signed if signed is None else signed), *extra])

    def test_exact_same_run_receipt_and_original_are_required(self):
        self.assertEqual(handoff.verify(self.unsigned_zip, self.signed_zip(), self.context), self.signed)
        for key in ("repository_id", "owner_id", "workflow_ref", "service_workflow_ref",
                    "ref", "event", "commit", "run_id", "run_attempt", "artifact_id",
                    "artifact_sha256", "policy_ref", "policy_sha"):
            altered = copy.deepcopy(self.receipt)
            altered["source"][key] = "wrong"
            with self.subTest(field=key), self.assertRaises(ValueError):
                handoff.verify(self.unsigned_zip, self.signed_zip(altered), self.context)
        with self.assertRaises(ValueError):
            handoff.verify(self.unsigned_zip, self.signed_zip(original=b"different"), self.context)
        with self.assertRaises(ValueError):
            handoff.verify(self.unsigned_zip, self.signed_zip(signed=b"tampered"), self.context)

    def test_unverified_or_unexpected_archive_content_is_rejected(self):
        for key in ("valid", "timestamped"):
            altered = copy.deepcopy(self.receipt)
            altered["files"][0]["signature"][key] = False
            with self.subTest(field=key), self.assertRaises(ValueError):
                handoff.verify(self.unsigned_zip, self.signed_zip(altered), self.context)
        for name in ("extra", "../CLD2.4DX"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                handoff.verify(self.unsigned_zip, self.signed_zip(extra=((name, b"x"),)), self.context)

    def test_signed_pe_must_preserve_unsigned_bytes(self):
        altered = bytearray(self.signed)
        altered[400] ^= 1
        receipt = copy.deepcopy(self.receipt)
        receipt["files"][0]["signed_sha256"] = handoff.sha256(altered)
        with self.assertRaises(ValueError):
            handoff.verify(self.unsigned_zip, self.signed_zip(receipt, signed=bytes(altered)),
                           self.context)
        struct.pack_into("<II", altered, 152 + 144, len(self.original) + 8, 8)
        with self.assertRaises(ValueError):
            handoff.verify_pe_binding(self.original, bytes(altered))

    def test_artifact_metadata_and_download_digest_are_bound_to_this_run(self):
        data = self.unsigned_zip
        expected_digest = handoff.sha256(data)
        metadata = {
            "id": 456, "name": "windows-unsigned-123-1", "expired": False,
            "digest": "sha256:" + expected_digest, "size_in_bytes": len(data),
            "workflow_run": {"id": 123, "repository_id": 1341110594,
                             "head_repository_id": 1341110594,
                             "head_branch": "main", "head_sha": self.context["sha"]}}
        api = SimpleNamespace(api=lambda *args: metadata)

        def download(*args, stdout, **kwargs):
            stdout.write(data)
            return SimpleNamespace(returncode=0, stderr=b"")

        with patch.object(handoff.subprocess, "run", side_effect=download):
            self.assertEqual(handoff.artifact(api, "456", expected_digest,
                                              metadata["name"], self.context), data)
            for key, value in (("id", 457), ("expired", True), ("digest", "sha256:" + "0" * 64),
                               ("size_in_bytes", handoff.MAX_ARCHIVE + 1)):
                altered = {**metadata, key: value}
                with self.subTest(field=key), self.assertRaises(ValueError):
                    handoff.artifact(SimpleNamespace(api=lambda *args: altered),
                                     "456", expected_digest, metadata["name"], self.context)
            altered = {**metadata, "workflow_run": {**metadata["workflow_run"], "id": 124}}
            with self.assertRaises(ValueError):
                handoff.artifact(SimpleNamespace(api=lambda *args: altered),
                                 "456", expected_digest, metadata["name"], self.context)
            with self.assertRaises(ValueError):
                handoff.artifact(api, "456", "0" * 64, metadata["name"], self.context)
        def tampered_download(*args, stdout, **kwargs):
            stdout.write(bytes([data[0] ^ 1]) + data[1:])
            return SimpleNamespace(returncode=0, stderr=b"")
        with patch.object(handoff.subprocess, "run", side_effect=tampered_download):
            with self.assertRaises(ValueError):
                handoff.artifact(api, "456", expected_digest, metadata["name"], self.context)

    def test_only_verified_bytes_are_installed(self):
        signed_zip = self.signed_zip()
        env = {
            "GH_TOKEN": "fixture", "GITHUB_REPOSITORY": handoff.REPOSITORY,
            "GITHUB_REPOSITORY_ID": "1341110594", "GITHUB_REPOSITORY_OWNER_ID": "1725068",
            "GITHUB_REF": "refs/heads/main", "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_SHA": self.context["sha"], "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_WORKFLOW_REF": self.context["workflow_ref"], "UNSIGNED_ARTIFACT_ID": "456",
            "UNSIGNED_ARTIFACT_DIGEST": self.context["unsigned_digest"], "SIGNED_ARTIFACT_ID": "789",
            "SIGNED_ARTIFACT_DIGEST": handoff.sha256(signed_zip)}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "winbuild" / "CLD2.4DX"
            with patch.dict(handoff.os.environ, env, clear=True), \
                    patch.object(handoff.native, "regular", return_value=output), \
                    patch.object(handoff, "artifact", side_effect=[self.unsigned_zip, signed_zip]):
                handoff.main()
            self.assertEqual(output.read_bytes(), self.signed)
            output.unlink()
            with patch.dict(handoff.os.environ, env, clear=True), \
                    patch.object(handoff.native, "regular", return_value=output), \
                    patch.object(handoff, "artifact", side_effect=[self.unsigned_zip,
                                                                  self.signed_zip(signed=b"bad")]):
                with self.assertRaises(ValueError):
                    handoff.main()
            self.assertFalse(output.exists())
