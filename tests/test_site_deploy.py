import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "deploy" / "mac" / "site-deploy.sh"
pytestmark = [pytest.mark.slow, pytest.mark.skipif(shutil.which("zsh") is None, reason="site-deploy.sh is a zsh script")]
FAKE = """#!/bin/sh
case "$1" in
  build)
    [ "$2" = "--yes" ] && [ "$3" = "--target" ] && [ "$4" = "production" ] || exit 8
    echo build >> "$FAKE_BUILD_LOG"
    [ -f "$SIGMA_DATA_ROOT/site.json" ] && grep -q 'Sigma fixture' "$SIGMA_DATA_ROOT/site.json" || exit 12
    if [ "${FAKE_REQUIRE_FROZEN:-0}" = "1" ]; then
      [ "$SIGMA_DATA_ROOT" != "$FAKE_ORIGINAL_DATA_ROOT" ] && [ ! -e "$SIGMA_DATA_ROOT/private-input" ] && \
        [ "$SIGMA_SITE_CONFIG" = "$SIGMA_DATA_ROOT/site.json" ] && [ "$SIGMA_X_DIR" = "$SIGMA_DATA_ROOT/x" ] || exit 12
    fi
    for path in .env.local .private-words PLAN.md docs/migration/private.md data/site.json followlists.yaml; do
      [ ! -e "$path" ] || { echo "private source path reached Vercel build" >&2; exit 11; }
    done
    mkdir -p .vercel/output/static .vercel/output/diagnostics
    printf '{"local":"build trace"}\n' > .vercel/output/builds.json
    printf '{"local":"CLI trace"}\n' > .vercel/output/diagnostics/cli_traces.json
    printf '{}\n' > .vercel/output/config.json
    printf '%s\n' "${FAKE_CONTENT:-site}" > .vercel/output/static/index.html
    if [ "${FAKE_PRIVATE_OUTPUT:-0}" = "1" ]; then
      printf 'fixture-secret\n' > .vercel/output/static/.env.local
      printf 'fixture-private-words\n' > .vercel/output/static/.private-words
      printf 'fixture-plan\n' > .vercel/output/static/PLAN.md
      printf 'fixture-followlist\n' > .vercel/output/static/followlists.json
    fi
    echo "Built production output"
    exit 0
    ;;
  deploy)
    [ "$2" = "--prebuilt" ] && [ "$3" = "--prod" ] && [ "$4" = "--yes" ] || exit 9
    [ -f .vercel/output/config.json ] || exit 10
    echo "upload attempted" > "$FAKE_UPLOAD_LOG"
    echo "https://sigma-test.vercel.app"
    ;;
esac
"""


def build_template(root):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    repo = Path(__file__).parent.parent
    clone, bin_, data_root = root / "clone", root / "bin", root / "private-data"
    clone.mkdir()
    run = lambda *args: subprocess.run(["git", *args], cwd=clone, check=True, capture_output=True, env=env)
    run("init", "-q", "-b", "main")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "t")
    (clone / "deploy/mac").mkdir(parents=True)
    shutil.copy(SCRIPT, clone / "deploy/mac/site-deploy.sh")
    (clone / "scripts").mkdir()
    for name in ("scripts/private_words.py", ".private-words.sha256"):
        shutil.copy(repo / name, clone / name)
    for name in ("sigma", "schema"):
        shutil.copytree(repo / name, clone / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (clone / "index.txt").write_text("site")
    (clone / ".vercel").mkdir()
    (clone / ".vercel/project.json").write_text("{}")
    run("add", "-A")
    run("commit", "-qm", "fixture")
    bin_.mkdir()
    (bin_ / "vercel").write_text(FAKE)
    (bin_ / "vercel").chmod(0o755)
    data_root.mkdir()
    (data_root / "site.json").write_text('{"site_name":"Sigma fixture","base_url":"https://sigma.example"}\n')
    (data_root / "private-input").write_text("must not reach the build snapshot")
    from sigma import published
    from tests.test_links import make_run

    published.export(make_run(data_root), root=data_root / "published", resolver=False)


@pytest.fixture(scope="module")
def site_template(tmp_path_factory):
    """The clone, fake vercel and private data every test starts from: built once per module, copied per test."""
    root = tmp_path_factory.mktemp("site-template")
    build_template(root)
    return root


class Site:
    def __init__(self, tmp_path, template):
        shutil.copytree(template, tmp_path, dirs_exist_ok=True, symlinks=True)
        self.clone, bin_, self.data_root = tmp_path / "clone", tmp_path / "bin", tmp_path / "private-data"
        self.upload_log = tmp_path / "uploads.txt"
        self.build_log = tmp_path / "builds.txt"
        self.env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "FAKE_CONTENT": "site",
                    "SIGMA_BASE_URL": "https://sigma.example",
                    "SIGMA_DATA_ROOT": str(self.data_root), "SIGMA_PYTHON": sys.executable,
                    "SIGMA_DEPLOY_STATE_DIR": str(self.clone / ".vercel"),
                    "FAKE_ORIGINAL_DATA_ROOT": str(self.data_root),
                    "SIGMA_PUBLICATION_DATA_SNAPSHOT_ROOT": str(tmp_path / "snapshots"),
                    "FAKE_UPLOAD_LOG": str(self.upload_log), "FAKE_BUILD_LOG": str(self.build_log)}

    def run(self, *args):
        return subprocess.run(["zsh", str(self.clone / "deploy/mac/site-deploy.sh"), *args], cwd=self.clone,
                              env=self.env, capture_output=True, text=True)


@pytest.fixture
def site(tmp_path, site_template):
    return Site(tmp_path, site_template)


def test_private_source_and_generated_paths_are_refused_before_upload(site):
    for name in (".env.local", ".private-words", "PLAN.md", "docs/migration/private.md", "data/site.json", "followlists.yaml"):
        path = site.clone / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture-secret")
    site.env["FAKE_PRIVATE_OUTPUT"] = "1"
    site.env["FAKE_REQUIRE_FROZEN"] = "1"
    refused = site.run("--preflight")
    assert refused.returncode == 1 and "source-grounded publication inputs accepted" in refused.stdout
    assert "generated publication contains a private path" in refused.stderr
    assert not site.upload_log.exists()
    assert not (site.clone / ".vercel/deployed-hash").exists()
    before = site.build_log.read_text()
    from sigma import published

    episodes = site.data_root / "published" / "weekly" / "episodes.json"
    episodes_before = episodes.read_bytes()
    episode_rows = json.loads(episodes.read_text())
    episode_rows[0]["API_KEY"] = "sk_test_0123456789abcdef"
    episodes.write_text(json.dumps(episode_rows) + "\n")
    with pytest.raises(ValueError, match="public file looks private"):
        published.validate_publication_privacy(site.data_root / "published")
    episodes.write_bytes(episodes_before)
    episode_rows = json.loads(episodes_before)
    episode_rows[0]["url"] = "https://example.com/replaced"
    episodes.write_text(json.dumps(episode_rows) + "\n")
    with pytest.raises(ValueError, match="episodes.json differs from source run"):
        published.validate_publication_inputs(site.data_root / "published", site.data_root / "runs")
    episodes.write_bytes(episodes_before)
    claims = site.data_root / "published" / "weekly" / "claims.jsonl"
    rows = [json.loads(line) for line in claims.read_text().splitlines()]
    rows[0]["text"] += " changed"
    claims.write_text("".join(json.dumps(row) + "\n" for row in rows))
    site.env.pop("FAKE_PRIVATE_OUTPUT")
    tampered = site.run("--preflight")
    assert tampered.returncode != 0 and "claims.jsonl differs from validated source" in tampered.stderr
    assert site.build_log.read_text() == before
    assert not site.upload_log.exists()


def test_contact_details_in_the_built_site_are_refused_before_upload(site):
    at = "@"  # built at run time so this file holds no address
    site.env["FAKE_CONTENT"] = f"write to someone{at}corp.org or call (212) 867-" + "5309"
    refused = site.run("--preflight")
    assert refused.returncode == 1 and "contains a private path" in refused.stderr
    assert "(email address)" in refused.stderr and "(phone number)" in refused.stderr
    assert "corp.org" not in refused.stderr and "5309" not in refused.stderr  # the kind is named, never the value
    assert not site.upload_log.exists()


def test_a_clean_build_is_staged_without_the_vendor_traces(site):
    at = "@"
    site.env["FAKE_CONTENT"] = f"write to someone{at}example.com or call 212-555-0142"
    result = site.run("--preflight")
    assert result.returncode == 0, result.stdout + result.stderr
    outputs = list((site.clone / ".vercel/publication").glob("*/.vercel/output"))
    assert len(outputs) == 1
    assert not (outputs[0] / "builds.json").exists()
    assert not (outputs[0] / "diagnostics/cli_traces.json").exists()
    assert (outputs[0] / "static/index.html").read_text().strip() == site.env["FAKE_CONTENT"]
