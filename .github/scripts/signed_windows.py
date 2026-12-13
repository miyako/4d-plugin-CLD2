"""Verify and install this run's centrally signed Windows plugin."""

import hashlib
import io
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import zipfile

import native
import release

REPOSITORY = "miyako/4d-plugin-CLD2"
WORKFLOW = "miyako/4d-windows-signing/.github/workflows/sign-windows.yml@64b109de5473650452815bffe045dc2006abfaf4"
MAX_ARCHIVE = 270532608
MAX_FILE = 134217728
MAX_RECEIPT = 1048576


def require(condition, message):
    if not condition:
        raise ValueError(message)


def positive(value):
    return isinstance(value, str) and re.fullmatch(r"[1-9][0-9]*", value) is not None


def digest(value):
    require(isinstance(value, str), "Missing artifact digest")
    value = value.removeprefix("sha256:")
    require(re.fullmatch(r"[0-9a-f]{64}", value) is not None, "Invalid artifact digest")
    return value


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def artifact(api, identifier, expected_digest, expected_name, context):
    require(positive(identifier), "Invalid artifact ID")
    info = api.api("GET", f"repos/{REPOSITORY}/actions/artifacts/{identifier}")
    require(isinstance(info, dict) and info.get("id") == int(identifier)
            and info.get("name") == expected_name and info.get("expired") is False
            and info.get("digest") == "sha256:" + expected_digest
            and type(info.get("size_in_bytes")) is int
            and 0 < info["size_in_bytes"] <= MAX_ARCHIVE,
            "Artifact metadata does not match expected ID, name, digest, or size")
    run = info.get("workflow_run")
    require(isinstance(run, dict) and run.get("id") == int(context["run_id"])
            and run.get("repository_id") == 1341110594
            and run.get("head_repository_id") == 1341110594
            and run.get("head_branch") == "main" and run.get("head_sha") == context["sha"],
            "Artifact does not belong to this repository, run, and source commit")
    with tempfile.TemporaryFile() as output:
        result = subprocess.run(
            ["gh", "api", f"repos/{REPOSITORY}/actions/artifacts/{identifier}/zip"],
            stdout=output, stderr=subprocess.PIPE, timeout=180, check=False)
        require(result.returncode == 0,
                "Artifact download failed: " + result.stderr.decode("utf-8", errors="replace").strip())
        require(output.tell() == info["size_in_bytes"], "Artifact download size differs from metadata")
        output.seek(0)
        data = output.read(MAX_ARCHIVE + 1)
    require(len(data) <= MAX_ARCHIVE and sha256(data) == expected_digest,
            "Artifact archive digest mismatch")
    return data


def entries(data, limits):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        require(len(infos) == len(limits) and {i.filename for i in infos} == set(limits),
                "Artifact archive has unexpected or duplicate entries")
        result = {}
        for info in infos:
            require(not info.is_dir() and not info.flag_bits & 1
                    and 0 < info.file_size <= limits[info.filename],
                    "Artifact entry has invalid type or size")
            result[info.filename] = archive.read(info)
        return result


def verify_pe_binding(original, signed):
    require(len(original) >= 64 and original[:2] == b"MZ", "Unsigned file is not a PE")
    pe = struct.unpack_from("<I", original, 60)[0]
    require(pe + 24 <= len(original) and original[pe:pe + 4] == b"PE\0\0",
            "Invalid unsigned PE header")
    machine, _, _, _, _, optional_size, flags = struct.unpack_from("<HHIIIHH", original, pe + 4)
    optional = pe + 24
    require(machine == 0x8664 and flags & 0x2000 and optional_size >= 152
            and optional + optional_size <= len(original)
            and struct.unpack_from("<H", original, optional)[0] == 0x20B
            and struct.unpack_from("<I", original, optional + 108)[0] >= 5,
            "Expected an x64 PE32+ DLL")
    checksum, security = optional + 64, optional + 144
    require(struct.unpack_from("<II", original, security) == (0, 0)
            and len(signed) >= len(original), "Original PE must be unsigned")
    offset, size = struct.unpack_from("<II", signed, security)
    require(offset == ((len(original) + 7) & ~7) and size >= 8 and size % 8 == 0
            and offset + size == len(signed)
            and signed[len(original):offset] == b"\0" * (offset - len(original)),
            "Unexpected signed PE certificate table")
    length, revision, kind = struct.unpack_from("<IHH", signed, offset)
    require(8 <= length <= size and revision == 0x200 and kind == 2,
            "Invalid signed PE certificate entry")
    prefix = bytearray(signed[:len(original)])
    prefix[checksum:checksum + 4] = original[checksum:checksum + 4]
    prefix[security:security + 8] = original[security:security + 8]
    require(prefix == original, "Signed PE differs from unsigned input outside the signature")


def verify(unsigned_zip, signed_zip, context):
    unsigned = entries(unsigned_zip, {"CLD2.4DX": MAX_FILE})["CLD2.4DX"]
    signed_entries = entries(signed_zip, {"evidence.json": MAX_RECEIPT,
                                         "original/CLD2.4DX": MAX_FILE,
                                         "signed/CLD2.4DX": MAX_FILE})
    receipt = release.strict_json(signed_entries["evidence.json"].decode("utf-8"))
    require(isinstance(receipt, dict) and receipt.get("schema_version") == 1,
            "Invalid signing receipt")
    source = receipt.get("source")
    require(isinstance(source, dict), "Missing signing receipt source")
    expected = {
        "repository": REPOSITORY, "repository_id": "1341110594", "owner_id": "1725068",
        "workflow_ref": context["workflow_ref"], "service_workflow_ref": WORKFLOW,
        "ref": "refs/heads/main", "event": "workflow_dispatch", "commit": context["sha"],
        "run_id": context["run_id"], "run_attempt": context["attempt"],
        "artifact_id": context["unsigned_id"], "artifact_sha256": context["unsigned_digest"],
        "policy_ref": "miyako/4d-windows-signing@refs/heads/main",
    }
    require(all(source.get(key) == value for key, value in expected.items())
            and isinstance(source.get("policy_sha"), str)
            and re.fullmatch(r"[0-9a-f]{40}", source["policy_sha"]) is not None,
            "Signing receipt does not match this workflow, run, and unsigned artifact")
    files = receipt.get("files")
    require(isinstance(files, list) and len(files) == 1 and isinstance(files[0], dict),
            "Signing receipt must contain exactly one file")
    item = files[0]
    original, signed = signed_entries["original/CLD2.4DX"], signed_entries["signed/CLD2.4DX"]
    signature = item.get("signature")
    require(item.get("path") == "CLD2.4DX" and original == unsigned
            and item.get("original_sha256") == sha256(original)
            and item.get("signed_sha256") == sha256(signed)
            and isinstance(signature, dict) and signature.get("path") == "CLD2.4DX"
            and signature.get("valid") is True and signature.get("timestamped") is True,
            "Signing receipt or original/signed file integrity mismatch")
    verify_pe_binding(original, signed)
    return signed


def main():
    env = os.environ
    require(env.get("GH_TOKEN", "").strip(), "Explicit GH_TOKEN is required")
    require(env.get("GITHUB_REPOSITORY") == REPOSITORY
            and env.get("GITHUB_REPOSITORY_ID") == "1341110594"
            and env.get("GITHUB_REPOSITORY_OWNER_ID") == "1725068"
            and env.get("GITHUB_REF") == "refs/heads/main"
            and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch",
            "Unexpected repository or workflow context")
    context = {
        "sha": env["GITHUB_SHA"], "run_id": env["GITHUB_RUN_ID"],
        "attempt": env["GITHUB_RUN_ATTEMPT"], "workflow_ref": env["GITHUB_WORKFLOW_REF"],
        "unsigned_id": env["UNSIGNED_ARTIFACT_ID"],
        "unsigned_digest": digest(env["UNSIGNED_ARTIFACT_DIGEST"]),
    }
    require(re.fullmatch(r"[0-9a-f]{40}", context["sha"]) is not None
            and positive(context["run_id"]) and positive(context["attempt"])
            and context["workflow_ref"] in {
                REPOSITORY + "/.github/workflows/release.yml@refs/heads/main",
                REPOSITORY + "/.github/workflows/windows-signing-canary.yml@refs/heads/main"},
            "Unexpected source, run, or workflow identity")
    signed_id = env["SIGNED_ARTIFACT_ID"]
    signed_digest = digest(env["SIGNED_ARTIFACT_DIGEST"])
    api = release.GitHub()
    suffix = context["run_id"] + "-" + context["attempt"]
    unsigned_zip = artifact(api, context["unsigned_id"], context["unsigned_digest"],
                            "windows-unsigned-" + suffix, context)
    signed_zip = artifact(api, signed_id, signed_digest, "windows-signed-" + suffix, context)
    signed = verify(unsigned_zip, signed_zip, context)
    output = native.regular(native.DOWNLOAD)
    require(not output.exists(), "Windows download destination already exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as destination:
        destination.write(signed)


if __name__ == "__main__":
    main()
