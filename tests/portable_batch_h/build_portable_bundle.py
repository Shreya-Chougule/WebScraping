"""Build a sanitized portable snapshot for isolated Batch H integration tests."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "tests" / "portable_batch_h"
FORBIDDEN = {
    ".env", ".git", "node_modules", "build", "coverage", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "test-results", "playwright-report",
    ".npmrc", ".netrc", ".pgpass",
}
SENSITIVE_NAME = re.compile(r"(?i)(^|[._-])(secrets?|credentials?|tokens?|private[-_]?key)([._-]|$)|\.(pem|p12|pfx|sqlite3?|db|dump|backup)$")
SQL_FIXTURES = [
    "candidate_persistence_workflow.sql",
    "agent_batch_b_workflow.sql",
    "agent_batch_f_workflow.sql",
    "agent_batch_g_automation.sql",
    "agent_batch_g_event_outbox.sql",
]
DOCS = [
    "README.md",
    "README/AI_AGENT_ARCHITECTURE.md",
    "README/PROJECT_ROADMAP.md",
    "README/frontend-backend-integration-reference.md",
]


def migration_names() -> list[str]:
    tree = ast.parse((PACKAGE / "run_batch_h.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "MIGRATIONS" for target in node.targets):
            names = ast.literal_eval(node.value)
            if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
                raise RuntimeError("migration_list_invalid")
            return names
    raise RuntimeError("migration_list_missing")


def create_manifest(names: list[str]) -> dict:
    if "20261207_02_global_function_default_public_execute.sql" in names:
        raise RuntimeError("unapproved_global_privilege_migration_must_not_be_packaged")
    rows = []
    for name in names:
        source = ROOT / "migrations" / name
        if not source.is_file():
            raise RuntimeError(f"migration_missing:{name}")
        match = re.fullmatch(r"(\d{8})_(\d+)_([A-Za-z0-9_-]+)\.sql", name)
        if not match:
            raise RuntimeError(f"migration_name_invalid:{name}")
        target = match.group(1) + f"{int(match.group(2)):06d}" + "_" + match.group(3) + ".sql"
        contents = source.read_bytes()
        rows.append({"source": name, "portable_name": target,
                     "sha256": hashlib.sha256(contents).hexdigest(), "bytes": len(contents)})
    return {"migration_count": len(rows), "excluded": ["20261207_02_global_function_default_public_execute.sql"],
            "migrations": rows}


def should_skip(path: Path) -> bool:
    for part in path.parts:
        if part in FORBIDDEN or part.lower().startswith(".env") or SENSITIVE_NAME.search(part):
            return True
    return False


def write_bundle(output: Path, manifest: dict) -> int:
    (PACKAGE / "migration_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise RuntimeError("output_exists_choose_a_new_bundle_path")
    with tempfile.TemporaryDirectory(prefix="scrapescout-batch-h-bundle-") as temporary:
        package_root = Path(temporary) / "ScrapeScout-Batch-H-Portable"
        package_root.mkdir(parents=True)

        def copy_tree(relative: str) -> None:
            source_root = ROOT / relative
            for source in source_root.rglob("*"):
                if not source.is_file():
                    continue
                rel = source.relative_to(ROOT)
                if should_skip(rel):
                    continue
                if relative == "migrations" and source.name not in {row["source"] for row in manifest["migrations"]}:
                    continue
                if relative == "tests/database" and source.name not in SQL_FIXTURES:
                    continue
                target = package_root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)

        for item in ("backend", "frontend"):
            copy_tree(item)
        copy_tree("migrations")
        copy_tree("tests/portable_batch_h")
        copy_tree("tests/database")
        for name in DOCS:
            source = ROOT / name
            if source.is_file():
                target = package_root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)

        # Fail closed if private environment files or excluded privilege migration
        # entered the snapshot. Also verify every bundled migration byte-for-byte.
        entries = list(package_root.rglob("*"))
        if any(should_skip(item.relative_to(package_root)) for item in entries):
            raise RuntimeError("sensitive_or_generated_file_in_snapshot")
        for row in manifest["migrations"]:
            copied = package_root / "migrations" / row["source"]
            if hashlib.sha256(copied.read_bytes()).hexdigest() != row["sha256"]:
                raise RuntimeError(f"bundled_migration_hash_mismatch:{row['source']}")

        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for file in package_root.rglob("*"):
                if file.is_file():
                    archive.write(file, Path(package_root.name) / file.relative_to(package_root))
        return len([item for item in package_root.rglob("*") if item.is_file()])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path.home() / "Desktop" / "ScrapeScout-Batch-H-Portable.zip")
    args = parser.parse_args()
    output = args.output.expanduser().resolve()
    if output == ROOT or ROOT in output.parents:
        raise RuntimeError("portable_bundle_must_be_written_outside_repository")
    manifest = create_manifest(migration_names())
    count = write_bundle(output, manifest)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    print(f"PORTABLE_BUNDLE={output}")
    print(f"FILES={count};MIGRATIONS={manifest['migration_count']};SIZE_BYTES={output.stat().st_size}")
    print(f"SHA256={digest}")
    print("ENV_FILES=0;GIT_METADATA=0;GLOBAL_PRIVILEGE_MIGRATION=EXCLUDED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
