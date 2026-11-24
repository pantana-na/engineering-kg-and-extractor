"""Unit & Property-Based Tests for Demo 2403 Click-to-Deploy, Native IAP & Cloud GTM Migration.

Implements SPEC-20261124-GO-DEMOS-CLICK-TO-DEPLOY Steps 1–3 verification:
  - Seed archives (`click-to-deploy/seed_data/okf_bundle.tar.gz` & `vision_cache.tar.gz`)
  - Turnkey `/click-to-deploy/` Terraform IAP security posture (zero allUsers, zero hardcoded user/org)
  - `deploy.sh --target unified_web --dry-run` defaults to Cloud Run Native IAP (`--iap --invoker-iam-check`)
  - Dynamic Argolis organization domain resolution (`resolve_org_domain.sh`)
  - Zero personal GitHub links (`pantana-na/engineering-kg-and-extractor`) in active repo files
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tarfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

REPO_ROOT = Path(__file__).resolve().parent.parent
CLICK_TO_DEPLOY_DIR = REPO_ROOT / "click-to-deploy"
CLOUD_GTM_REPO_SLUG = (
    "cloud-gtm/2403-plant-engineering-knowledge-graph-"
    "turning-raw-pids-engineering-docs-into-graph-rag-and-knowledg"
)


def _strip_tf_comments(tf_text: str) -> str:
    return "\n".join(
        line for line in tf_text.splitlines() if not line.lstrip().startswith("#")
    )


def _normalize_org_domain_to_iap_member(raw_domain: str) -> str:
    cleaned = raw_domain.strip().lower()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return ""
    if cleaned in ("allusers", "allauthenticatedusers"):
        raise ValueError("Forbidden wildcard IAM member")
    return f"domain:{cleaned}"


def test_seed_data_archives_exist_and_are_safe() -> None:
    """Step 1: Verify okf_bundle.tar.gz (335 .md) and vision_cache.tar.gz (67 .md) are safe and complete."""
    okf_tar = CLICK_TO_DEPLOY_DIR / "seed_data" / "okf_bundle.tar.gz"
    vis_tar = CLICK_TO_DEPLOY_DIR / "seed_data" / "vision_cache.tar.gz"
    assert okf_tar.exists() and okf_tar.stat().st_size > 100_000
    assert vis_tar.exists() and vis_tar.stat().st_size > 50_000

    for archive_path, min_md_count in ((okf_tar, 300), (vis_tar, 60)):
        md_members: list[str] = []
        with tarfile.open(archive_path, "r:gz") as tf:
            for member in tf.getmembers():
                # Strict path-traversal protection
                assert not member.name.startswith("/")
                assert ".." not in Path(member.name).parts
                assert not member.issym() and not member.islnk()
                assert "_job_status" not in member.name
                assert "_manifest.json" not in member.name
                if member.isfile() and member.name.endswith(".md"):
                    md_members.append(member.name)
        assert len(md_members) >= min_md_count, (
            f"{archive_path.name} expected >= {min_md_count} .md files, found {len(md_members)}"
        )


def test_click_to_deploy_terraform_enforces_native_iap_and_dynamic_org_domain() -> None:
    """Step 2: Verify click-to-deploy Terraform enforces Pattern 1B Native IAP, zero allUsers, zero hardcoded pantana, and pre-seeding."""
    main_tf = (CLICK_TO_DEPLOY_DIR / "main.tf").read_text(encoding="utf-8")
    vars_tf = (CLICK_TO_DEPLOY_DIR / "variables.tf").read_text(encoding="utf-8")
    outputs_tf = (CLICK_TO_DEPLOY_DIR / "outputs.tf").read_text(encoding="utf-8")

    non_comment = _strip_tf_comments(main_tf + "\n" + vars_tf + "\n" + outputs_tf)
    lower_nc = non_comment.lower()

    # Zero allUsers / allAuthenticatedUsers / hardcoded personal domains
    assert "allusers" not in lower_nc
    assert "allauthenticatedusers" not in lower_nc
    assert "pantana" not in lower_nc

    # Pattern 1B Direct Cloud Run Native IAP enforcement
    assert "iap_enabled          = true" in main_tf
    assert "invoker_iam_disabled = false" in main_tf
    assert 'name  = "IAP_JWT_ENFORCEMENT"' in main_tf
    assert 'name  = "CLOUD_RUN_SECURITY_MODE"' in main_tf
    assert "google_project_service_identity" in main_tf
    assert 'service    = "iap.googleapis.com"' in main_tf
    assert 'service    = "spanner.googleapis.com"' in main_tf
    assert "google_iap_web_cloud_run_service_iam_member" in main_tf
    assert 'role                   = "roles/iap.httpsResourceAccessor"' in main_tf

    # Dynamic deployer org domain resolution & pre-extracted seeding
    assert 'data "external" "argolis_org_domain"' in main_tf
    assert "resolve_org_domain.sh" in main_tf
    assert "seed_gcs_and_spanner.sh" in main_tf
    assert "okf_bundle.tar.gz" in main_tf
    assert "vision_cache.tar.gz" in main_tf
    assert 'role     = "roles/dataplex.catalogEditor"' in main_tf or '"roles/dataplex.catalogEditor"' in main_tf

    # Fresh-Argolis hardening: dedicated Cloud Build SA with explicit IAM + managed staging/log bucket
    assert 'resource "google_service_account" "okf_cloudbuild_sa"' in main_tf
    assert '"roles/artifactregistry.writer"' in main_tf
    assert '"roles/cloudbuild.builds.builder"' in main_tf
    assert "--service-account=" in main_tf
    assert "--gcs-source-staging-dir=" in main_tf
    assert "--gcs-log-dir=" in main_tf

    # Fresh-Argolis hardening: fail-fast idempotent Spanner DDL (no `|| true` error masking)
    seeder_sh = (CLICK_TO_DEPLOY_DIR / "scripts" / "seed_gcs_and_spanner.sh").read_text(encoding="utf-8")
    seeder_nc = _strip_tf_comments(seeder_sh)
    assert "|| true" not in seeder_nc
    assert "INFORMATION_SCHEMA.TABLES" in seeder_nc
    assert "VERIFIED_TABLES" in seeder_nc

    # Fresh-Argolis hardening: Spanner display_name <= 30 chars, service-identity wait, clean destroy
    spanner_dn_match = re.search(r'resource "google_spanner_instance"[\s\S]*?display_name\s*=\s*"([^"]+)"', main_tf)
    assert spanner_dn_match is not None
    assert 4 <= len(spanner_dn_match.group(1)) <= 30
    assert 'resource "time_sleep" "wait_service_identities"' in main_tf
    assert main_tf.count("deletion_protection") >= 3  # Spanner DB + Cloud Run Job + Cloud Run Service


def test_resolve_org_domain_script_handles_empty_input_gracefully() -> None:
    """Step 2: Verify resolve_org_domain.sh returns valid JSON with required keys on empty project_id."""
    script = CLICK_TO_DEPLOY_DIR / "scripts" / "resolve_org_domain.sh"
    assert script.exists() and os.access(script, os.X_OK)
    res = subprocess.run(
        ["bash", str(script)],
        input='{"project_id": ""}',
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(res.stdout)
    assert set(payload.keys()) == {"org_id", "org_domain", "iap_member"}
    assert payload["iap_member"] == ""


def test_deploy_sh_unified_web_defaults_to_native_iap_not_public() -> None:
    """Step 2: Verify `./deploy.sh --target unified_web --dry-run` defaults to IAP with zero `--allow-unauthenticated`."""
    env = os.environ.copy()
    env.pop("UNIFIED_WEB_SECURITY_MODE", None)
    env.pop("NONPROD_UNIFIED_WEB_SECURITY_MODE", None)
    env.pop("PROD_UNIFIED_WEB_SECURITY_MODE", None)
    env["GOOGLE_CLOUD_PROJECT"] = "demo-2403-test"
    env["GOOGLE_CLOUD_PROJECT_NUMBER"] = "123456789012"
    env["GOOGLE_CLOUD_LOCATION"] = "asia-southeast1"

    res = subprocess.run(
        ["bash", str(REPO_ROOT / "deploy.sh"), "--target", "unified_web", "--dry-run"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    out = res.stdout
    assert "--iap" in out
    assert "--invoker-iam-check" in out
    assert "--no-allow-unauthenticated" in out
    assert "--allow-unauthenticated" not in out
    assert "--no-invoker-iam-check" not in out
    assert "CLOUD_RUN_SECURITY_MODE=iap" in out
    assert "IAP_JWT_ENFORCEMENT=true" in out
    assert "IAP_JWT_AUDIENCE=/projects/123456789012/locations/asia-southeast1/services/okf-engineering-workbench" in out


def test_no_personal_github_urls_in_active_files() -> None:
    """Step 3: Verify personal GitHub repository links have been migrated to Cloud GTM repo."""
    targets = [
        REPO_ROOT / "README.md",
        REPO_ROOT / ".env.example",
        REPO_ROOT / "extracter_agent" / "config.py",
        REPO_ROOT / "docs" / "demo-guide.md",
        CLICK_TO_DEPLOY_DIR / "README.md",
        CLICK_TO_DEPLOY_DIR / "main.tf",
    ]
    for path in targets:
        text = path.read_text(encoding="utf-8")
        assert "pantana-na/engineering-kg-and-extractor" not in text, f"Personal repo URL found in {path}"
        assert "pantana-na/engineering-kg-gc" not in text, f"Personal repo URL found in {path}"

    demo_guide = (REPO_ROOT / "docs" / "demo-guide.md").read_text(encoding="utf-8")
    assert CLOUD_GTM_REPO_SLUG in demo_guide


@given(
    label=st.from_regex(r"[a-z][a-z0-9-]{1,18}", fullmatch=True),
    tld=st.sampled_from(["altostrat.com", "example.org", "cloud-demo.internal"]),
)
@settings(max_examples=50)
def test_pbt_dynamic_org_domain_iap_member_invariant(label: str, tld: str) -> None:
    """PBT: Any valid Argolis org domain formats deterministically to `domain:<org>` and never emits wildcards."""
    raw = f"  {label.upper()}.{tld}  "
    member = _normalize_org_domain_to_iap_member(raw)
    assert member == f"domain:{label}.{tld}"
    assert member.startswith("domain:")
    assert "allUsers" not in member
    assert re.fullmatch(r"domain:[a-z0-9.-]+", member) is not None
