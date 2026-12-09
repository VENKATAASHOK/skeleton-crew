#!/usr/bin/env python3
"""Scan a repository and propose a Skeleton Crew roster with evidence.

Static analysis only, standard library only. The model never guesses what is in
the repo: every proposed role, path, command and rule carries the files that
justified it.

Usage:
  scan_repo.py [--project DIR] [--json] [--verify] [--apply] [--force] [--roles a,b]

Without --apply nothing is written. With --apply the proposal is written to
.crew/roster.json, .crew/repo-map.json, .crew/team.html and .claude/agents/crew-*.md.
An existing roster is never overwritten unless --force is given.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crewlib  # noqa: E402

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IGNORED_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "target",
                ".next", ".nuxt", "coverage", ".tox", ".mypy_cache", ".pytest_cache", "vendor",
                ".terraform", ".pulumi", ".idea", ".vscode", "graphify-out", ".crew"}
MAX_FILES = 60000
MAX_READ = 200_000  # bytes read from any one file

# Manifest file -> stack ids and how to refine them from file content.
MANIFESTS = {
    "package.json": "node",
    "pyproject.toml": "python",
    "setup.py": "python",
    "requirements.txt": "python",
    "go.mod": "go",
    "Cargo.toml": "rust",
    "CMakeLists.txt": "cmake-cpp",
    "pom.xml": "jvm",
    "build.gradle": "jvm",
    "build.gradle.kts": "jvm",
    "Gemfile": "ruby",
    "composer.json": "php",
    "mix.exs": "elixir",
    "Pulumi.yaml": "pulumi",
    "Chart.yaml": "helm",
    "dbt_project.yml": "dbt",
    "alembic.ini": "sql-migrations",
    "serverless.yml": "serverless",
    "cdk.json": "cdk",
    "Dockerfile": "docker",
}

# Stack id -> role it belongs to.
ROLE_OF_STACK = {
    "ui-web": "ui",
    "node-api": "backend", "python-api": "backend", "go": "backend", "rust": "backend",
    "jvm": "backend", "ruby": "backend", "php": "backend", "elixir": "backend",
    "node": "backend", "python": "backend",
    "pulumi": "infra", "terraform": "infra", "helm": "infra", "kubernetes": "infra",
    "cdk": "infra", "serverless": "infra",
    "data": "data", "dbt": "data", "sql-migrations": "data", "notebooks": "data",
    "cmake-cpp": "native",
}
ROLE_TITLES = {"ui": "UI", "backend": "Backend", "infra": "Infrastructure", "data": "Data", "native": "Native"}

# Stack id -> stack skill shipped by the plugin (skills/stack-<name>/SKILL.md).
STACK_SKILL = {
    "ui-web": "react-typescript",
    "python-api": "fastapi",
    "pulumi": "pulumi",
    "terraform": "terraform",
    "tofu": "terraform",
    "go": "go",
    "cmake-cpp": "cmake-cpp",
    "sql-migrations": "sql-migrations",
    "dbt": "sql-migrations",
}

# Risky operations found in scripts and CI. (regex, label)
RISK_PATTERNS = [
    (r"\bpulumi\s+(up|destroy|refresh|import|cancel|state)\b", "pulumi"),
    (r"\bterraform\s+(apply|destroy|import|state)\b", "terraform"),
    (r"\btofu\s+(apply|destroy)\b", "tofu"),
    (r"\bkubectl\s+(apply|delete|patch|rollout|drain|scale)\b", "kubectl"),
    (r"\bhelm\s+(install|upgrade|uninstall|rollback)\b", "helm"),
    (r"\bdocker\s+push\b", "docker push"),
    (r"\baws\s+(cloudformation|s3\s+(rm|sync)|ec2\s+terminate|rds\s+delete|lambda\s+update)\b", "aws"),
    (r"\bgcloud\s+\S+\s+(deploy|delete)\b", "gcloud"),
    (r"\baz\s+\S+\s+(create|delete)\b", "az"),
    (r"\bflyway\s+(migrate|clean|repair|undo)\b", "flyway"),
    (r"\balembic\s+(upgrade|downgrade)\b", "alembic"),
    (r"\bnpm\s+publish\b", "npm publish"),
    (r"\bcargo\s+publish\b", "cargo publish"),
    (r"\btwine\s+upload\b", "twine"),
    (r"\bgh\s+release\s+create\b", "gh release"),
    (r"\b(cdk|serverless|sls|fly|vercel|netlify|wrangler)\s+deploy\b", "deploy cli"),
    (r"\bvercel\s+--prod\b", "vercel"),
]
# Map a risk label to the blocked_commands regex proposed for the roster.
RISK_BLOCK = {
    "pulumi": r"\bpulumi\s+(up|destroy|refresh|import|cancel|state|config\s+set|stack\s+rm)\b",
    "terraform": r"\bterraform\s+(apply|destroy|import|state|taint)\b",
    "tofu": r"\btofu\s+(apply|destroy|import|state)\b",
    "kubectl": r"\bkubectl\s+(apply|delete|patch|edit|rollout|drain|cordon|scale|exec)\b",
    "helm": r"\bhelm\s+(install|upgrade|uninstall|rollback)\b",
    "docker push": r"\bdocker\s+push\b",
    "aws": r"\baws\s+\S+\s+(create|delete|put|update|modify|terminate|run-instances|deploy)\S*\b",
    "gcloud": r"\bgcloud\s+\S+\s+(deploy|delete|create)\b",
    "az": r"\baz\s+\S+\s+(create|delete|update)\b",
    "flyway": r"\bflyway\s+(migrate|clean|repair|undo|baseline)\b",
    "alembic": r"\balembic\s+(upgrade|downgrade)\b",
    "npm publish": r"\bnpm\s+publish\b",
    "cargo publish": r"\bcargo\s+publish\b",
    "twine": r"\btwine\s+upload\b",
    "gh release": r"\bgh\s+release\s+create\b",
    "deploy cli": r"\b(cdk|serverless|sls|fly|vercel|netlify|wrangler)\s+deploy\b",
    "vercel": r"\bvercel\s+--prod\b",
}
ALWAYS_BLOCKED = [
    (r"(^|\s)rm\s+-[a-zA-Z]*r[a-zA-Z]*f?\s+(/|~|\$HOME)(\s|$)", "recursive delete of / or home"),
    (r"\bgit\s+push\b.*\s(-f|--force)(\s|$)", "force push"),
]
SECRET_GLOBS = ["**/.env", "**/.env.*", "**/*.pem", "**/*.key", "**/*.p12", "**/*.pfx", "**/id_rsa*",
                "**/id_ed25519*", "**/*secret*", "**/*credential*", "**/*.tfvars", "**/.aws/credentials",
                "**/.npmrc", "**/.pypirc", "**/.netrc"]
SECRET_SAFE_SUFFIXES = (".example", ".sample", ".template", ".dist")
TEST_GLOBS = ["**/tests/**", "**/test/**", "**/__tests__/**", "**/test_*.py", "**/*_test.py",
              "**/*.test.*", "**/*.spec.*", "**/*_test.go", "**/conftest.py", "**/spec/**"]
DEPLOY_WORDS = re.compile(r"\b(deploy|deploys|deployment|release|publish|prod|production)\b", re.I)


# ------------------------------------------------------------------ file walk

def list_files(project: str) -> List[str]:
    files: List[str] = []
    if os.path.isdir(os.path.join(project, ".git")) or os.path.isfile(os.path.join(project, ".git")):
        try:
            out = subprocess.run(["git", "-C", project, "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                                 capture_output=True, timeout=30)
            if out.returncode == 0:
                files = [f for f in out.stdout.decode("utf-8", "replace").split("\0") if f]
        except (OSError, subprocess.SubprocessError):
            files = []
    if not files:
        for root, dirs, names in os.walk(project):
            dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
            for n in names:
                rel = os.path.relpath(os.path.join(root, n), project).replace(os.sep, "/")
                files.append(rel)
                if len(files) >= MAX_FILES:
                    return files
    files = [f for f in files if not any(part in IGNORED_DIRS for part in f.split("/")[:-1])]
    return files[:MAX_FILES]


def read_text(project: str, rel: str) -> str:
    try:
        with open(os.path.join(project, rel), "r", encoding="utf-8", errors="replace") as fh:
            return fh.read(MAX_READ)
    except OSError:
        return ""


# ------------------------------------------------------------- stack detection

def detect_components(project: str, files: List[str]) -> List[Dict[str, Any]]:
    by_dir: Dict[str, Dict[str, Any]] = {}
    file_set = set(files)

    def comp(d: str) -> Dict[str, Any]:
        return by_dir.setdefault(d, {"dir": d, "stacks": [], "manifests": [], "commands": [], "evidence": []})

    for rel in files:
        base = os.path.basename(rel)
        d = os.path.dirname(rel)
        if base in MANIFESTS:
            stack = MANIFESTS[base]
            c = comp(d)
            c["manifests"].append(rel)
            text = read_text(project, rel)
            for s in refine_stack(base, stack, text, d, file_set):
                if s not in c["stacks"]:
                    c["stacks"].append(s)
                    c["evidence"].append(rel)
        elif base.endswith(".tf"):
            c = comp(d)
            if "terraform" not in c["stacks"]:
                c["stacks"].append("terraform")
                c["evidence"].append(rel)
        elif base.endswith(".ipynb"):
            c = comp(d)
            if "notebooks" not in c["stacks"]:
                c["stacks"].append("notebooks")
                c["evidence"].append(rel)
        elif base.endswith((".yaml", ".yml")) and re.search(r"(^|/)(k8s|kubernetes|manifests)/", rel + "/"):
            text = read_text(project, rel)
            if re.search(r"^kind:\s*(Deployment|Service|Ingress|StatefulSet|DaemonSet|Job|CronJob)", text, re.M):
                top = rel.split("/")[0] if "/" in rel else ""
                c = comp(top if top in ("k8s", "kubernetes", "manifests") else d)
                if "kubernetes" not in c["stacks"]:
                    c["stacks"].append("kubernetes")
                    c["evidence"].append(rel)
        elif base.endswith(".sql") and re.search(r"(^|/)(migrations?|flyway|sql|schema)/", rel):
            c = comp(d)
            if "sql-migrations" not in c["stacks"]:
                c["stacks"].append("sql-migrations")
                c["evidence"].append(rel)
    # requirements.txt alone inside a pyproject dir is not a separate component
    comps = []
    for d, c in sorted(by_dir.items()):
        if c["stacks"] == ["docker"] and d != "":
            parent = os.path.dirname(d)
            if parent in by_dir:
                continue
        if not c["stacks"]:
            continue
        prefix = d + "/" if d else ""
        only_requirements = bool(c["manifests"]) and all(os.path.basename(m) == "requirements.txt" for m in c["manifests"])
        code_here = any(f.startswith(prefix) and "/" not in f[len(prefix):] and f.endswith((".py", ".ts", ".js", ".go", ".rs"))
                        for f in files)
        c["thin"] = only_requirements and not code_here
        comps.append(c)
    if any(not c["thin"] for c in comps):
        comps = [c for c in comps if not c["thin"]]
    return comps


def refine_stack(manifest: str, stack: str, text: str, d: str, file_set: Set[str]) -> List[str]:
    out = [stack]
    low = text.lower()
    if manifest == "package.json":
        try:
            pkg = json.loads(text)
        except ValueError:
            pkg = {}
        deps = {}
        for k in ("dependencies", "devDependencies", "peerDependencies"):
            v = pkg.get(k)
            if isinstance(v, dict):
                deps.update(v)
        if any(k in deps for k in ("react", "next", "vue", "nuxt", "svelte", "@sveltejs/kit", "@angular/core", "solid-js", "astro", "vite")):
            out = ["ui-web"]
        elif any(k in deps for k in ("express", "fastify", "@nestjs/core", "koa", "hono", "@hapi/hapi")):
            out = ["node-api"]
        elif "pulumi" in low or "@pulumi/pulumi" in deps:
            out = ["pulumi"]
        elif "aws-cdk-lib" in deps:
            out = ["cdk"]
        if "typescript" in deps or (os.path.join(d, "tsconfig.json").replace(os.sep, "/").lstrip("/") in file_set):
            out.append("typescript")
    elif manifest in ("pyproject.toml", "setup.py", "requirements.txt"):
        if re.search(r"\b(fastapi|flask|django|starlette|litestar|sanic|aiohttp)\b", low):
            out = ["python-api"]
        elif re.search(r"\bpulumi\b", low):
            out = ["pulumi"]
        elif re.search(r"\b(dbt|airflow|dagster|prefect|pyspark|databricks|pandas|polars|duckdb|sqlalchemy)\b", low):
            out = ["data"]
    elif manifest == "Cargo.toml":
        if re.search(r"\b(axum|actix-web|rocket|warp|tide)\b", low):
            out = ["rust"]
    elif manifest == "go.mod":
        out = ["go"]
    return out


# ------------------------------------------------------------------- commands

def detect_commands(project: str, comp: Dict[str, Any], files: List[str]) -> List[Dict[str, Any]]:
    d = comp["dir"]
    prefix = f"cd {d} && " if d else ""
    cmds: List[Dict[str, Any]] = []
    manifests = comp["manifests"]

    def add(kind: str, command: str, evidence: str) -> None:
        if not any(c["command"] == command for c in cmds):
            cmds.append({"kind": kind, "command": command, "evidence": evidence, "verified": None})

    for m in manifests:
        base = os.path.basename(m)
        text = read_text(project, m)
        if base == "package.json":
            try:
                scripts = json.loads(text).get("scripts", {}) or {}
            except ValueError:
                scripts = {}
            runner = "npm run"
            if os.path.join(d, "pnpm-lock.yaml").replace(os.sep, "/").lstrip("/") in files:
                runner = "pnpm run"
            elif os.path.join(d, "yarn.lock").replace(os.sep, "/").lstrip("/") in files:
                runner = "yarn"
            for kind in ("test", "lint", "typecheck", "build"):
                if kind in scripts:
                    add(kind, f"{prefix}{runner} {kind}", m)
        elif base == "pyproject.toml":
            has_tests = any(f.startswith((d + "/" if d else "") + "tests/") for f in files)
            if "[tool.pytest" in text or has_tests:
                add("test", f"{prefix}python -m pytest -q", m)
            if "[tool.ruff" in text:
                add("lint", f"{prefix}ruff check .", m)
            if "[tool.mypy" in text:
                add("typecheck", f"{prefix}mypy .", m)
        elif base == "go.mod":
            add("test", f"{prefix}go test ./...", m)
            add("build", f"{prefix}go build ./...", m)
        elif base == "Cargo.toml":
            add("test", f"{prefix}cargo test", m)
        elif base == "CMakeLists.txt":
            add("build", f"{prefix}cmake -S . -B build && cmake --build build", m)
            add("test", f"{prefix}ctest --test-dir build --output-on-failure", m)
        elif base in ("pom.xml",):
            add("test", f"{prefix}mvn -q test", m)
        elif base in ("build.gradle", "build.gradle.kts"):
            add("test", f"{prefix}./gradlew test", m)
        elif base == "Gemfile":
            add("test", f"{prefix}bundle exec rspec", m)
        elif base == "mix.exs":
            add("test", f"{prefix}mix test", m)
        elif base == "dbt_project.yml":
            add("test", f"{prefix}dbt test", m)
    mk = os.path.join(d, "Makefile").replace(os.sep, "/").lstrip("/")
    if mk in files:
        text = read_text(project, mk)
        for kind in ("test", "lint", "build", "check"):
            if re.search(rf"^{kind}:", text, re.M):
                add(kind if kind != "check" else "lint", f"{prefix}make {kind}", mk)
    return cmds


def verify_commands(project: str, comps: List[Dict[str, Any]]) -> None:
    for comp in comps:
        for cmd in comp["commands"]:
            try:
                out = subprocess.run(cmd["command"], shell=True, cwd=project, capture_output=True, timeout=180)
                cmd["verified"] = out.returncode == 0
                cmd["exit_code"] = out.returncode
            except (OSError, subprocess.SubprocessError):
                cmd["verified"] = False
                cmd["exit_code"] = None


# ---------------------------------------------------------------- risk surface

def detect_risk(project: str, files: List[str]) -> Dict[str, Any]:
    blocked: Dict[str, Dict[str, Any]] = {}
    protected: Dict[str, List[str]] = {}
    ci_files: List[str] = []
    script_like = [f for f in files if f.endswith((".sh", ".bash", ".zsh", "Makefile", "Justfile", ".yml", ".yaml", "Jenkinsfile", ".ps1"))
                   or os.path.basename(f) in ("Makefile", "Jenkinsfile", "Taskfile.yml")]
    for rel in script_like:
        text = read_text(project, rel)
        if not text:
            continue
        for pattern, label in RISK_PATTERNS:
            if re.search(pattern, text):
                entry = blocked.setdefault(label, {"pattern": RISK_BLOCK[label], "evidence": []})
                if rel not in entry["evidence"]:
                    entry["evidence"].append(rel)
        if rel.startswith(".github/workflows/") or rel in ("bitbucket-pipelines.yml", ".gitlab-ci.yml", "Jenkinsfile", ".circleci/config.yml"):
            ci_files.append(rel)
            for branch in deploy_branches(rel, text):
                protected.setdefault(branch, []).append(rel)
    default = default_branch(project)
    if default:
        protected.setdefault(default, []).append(".git (default branch)")
    for b in ("main", "master"):
        if b not in protected and any(f"refs/heads/{b}" in x or x.endswith(b) for x in [default or ""]):
            protected.setdefault(b, [])
    return {"blocked": blocked, "protected": protected, "ci": ci_files, "default_branch": default}


def deploy_branches(rel: str, text: str) -> List[str]:
    """Branches whose push triggers something deploy-like, from CI config text."""
    found: List[str] = []
    if not DEPLOY_WORDS.search(text) and not any(re.search(p, text) for p, _ in RISK_PATTERNS):
        return found
    if rel.startswith(".github/workflows/"):
        m = re.search(r"^\s*push:\s*\n(?:\s+.*\n)*?\s*branches:\s*\[?([^\]\n]+)\]?", text, re.M)
        if m:
            for b in re.split(r"[,\s]+", m.group(1)):
                b = b.strip("'\" ")
                if b and b != "-":
                    found.append(b)
        for b in re.findall(r"^\s*-\s*['\"]?([A-Za-z0-9_./*-]+)['\"]?\s*$", text, re.M):
            if b in ("main", "master", "production", "prod", "release") and b not in found and "branches:" in text:
                found.append(b)
    elif rel == "bitbucket-pipelines.yml":
        lines = text.splitlines()
        in_branches = False
        name = None
        section: List[str] = []

        def flush() -> None:
            body = "\n".join(section)
            if name and (DEPLOY_WORDS.search(body) or any(re.search(p, body) for p, _ in RISK_PATTERNS)):
                if name not in found:
                    found.append(name)

        for line in lines:
            stripped = line.strip()
            indent = len(line) - len(line.lstrip(" "))
            if re.match(r"^\s{0,2}branches:\s*$", line):
                in_branches = True
                continue
            if not in_branches:
                continue
            if stripped and indent <= 2 and not stripped.startswith("#"):
                flush()
                break
            m = re.match(r"^\s{4}['\"]?([A-Za-z0-9_./*-]+)['\"]?:\s*$", line)
            if m:
                flush()
                name = m.group(1)
                section = []
            elif name:
                section.append(line)
        else:
            flush()
    elif rel == ".gitlab-ci.yml":
        if re.search(r"^\s*-\s*(main|master)\s*$", text, re.M):
            found.append("main" if "main" in text else "master")
    return found


def default_branch(project: str) -> Optional[str]:
    head = os.path.join(project, ".git", "refs", "remotes", "origin", "HEAD")
    try:
        with open(head, "r", encoding="utf-8") as fh:
            ref = fh.read().strip()
        if ref.startswith("ref: refs/remotes/origin/"):
            return ref.split("refs/remotes/origin/", 1)[1]
    except OSError:
        pass
    try:
        out = subprocess.run(["git", "-C", project, "symbolic-ref", "--short", "HEAD"], capture_output=True, timeout=5)
        if out.returncode == 0:
            b = out.stdout.decode().strip()
            if b in ("main", "master", "develop", "trunk"):
                return b
    except (OSError, subprocess.SubprocessError):
        pass
    return None


CODE_EXTS = (".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".java", ".kt", ".rb", ".php", ".sql", ".md",
             ".c", ".cc", ".cpp", ".h", ".hpp", ".cs", ".swift", ".ex", ".exs", ".sh", ".html", ".css", ".scss")
EXACT_GLOBS = {"**/.env", "**/.env.*", "**/*.pem", "**/*.key", "**/*.p12", "**/*.pfx", "**/id_rsa*", "**/id_ed25519*",
               "**/*.tfvars", "**/.aws/credentials", "**/.npmrc", "**/.pypirc", "**/.netrc"}


def detect_secrets(project: str, files: List[str]) -> Dict[str, Any]:
    """Secret-like files. Generic globs are proposed as globs; fuzzy or content-based
    matches are proposed as exact paths so a builder is not locked out of code that
    merely has 'secret' in its name."""
    hits: Dict[str, List[str]] = {}
    exact: List[str] = []
    for rel in files:
        if rel.endswith(SECRET_SAFE_SUFFIXES):
            continue
        base = os.path.basename(rel)
        matched = None
        for g in SECRET_GLOBS:
            if crewlib.glob_match(g, rel):
                matched = g
                break
        if matched:
            if matched in EXACT_GLOBS:
                hits.setdefault(matched, []).append(rel)
            elif not base.lower().endswith(CODE_EXTS):
                hits.setdefault(matched, []).append(rel)
                exact.append(rel)
        if re.match(r"Pulumi\.[^/]+\.ya?ml$", base) and "secure:" in read_text(project, rel):
            hits.setdefault("Pulumi.*.yaml with secure values", []).append(rel)
            exact.append(rel)
    globs = ["**/.env", "**/.env.*", "**/*.pem", "**/*.key"]
    for g in hits:
        if g in EXACT_GLOBS and g not in globs:
            globs.append(g)
    globs.extend(p for p in exact if p not in globs)
    return {"globs": globs, "found": hits}


def detect_test_paths(files: List[str]) -> List[str]:
    present = []
    for g in TEST_GLOBS:
        if any(crewlib.glob_match(g, f) for f in files):
            present.append(g)
    return present or ["**/tests/**", "**/test_*.py", "**/*.test.*", "**/*.spec.*", "**/__tests__/**"]


# ------------------------------------------------------------------ contracts

IMPORT_RES = {
    "py": re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", re.M),
    "ts": re.compile(r"""(?:from\s+|import\s*\(?\s*|require\s*\(\s*)['"](\.{1,2}/[^'"]+)['"]""", re.M),
}


def detect_contracts(project: str, files: List[str], comps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Files imported from more than one component: the shared contracts."""
    comp_dirs = sorted([c["dir"] for c in comps], key=len, reverse=True)

    def comp_of(rel: str) -> str:
        for d in comp_dirs:
            if d == "" or rel.startswith(d + "/"):
                return d
        return ""

    file_set = set(files)
    py_modules = {f[:-3].replace("/", "."): f for f in files if f.endswith(".py")}
    py_modules.update({f[:-12].replace("/", "."): f for f in files if f.endswith("/__init__.py")})
    inbound: Dict[str, Set[str]] = {}
    code = [f for f in files if f.endswith((".py", ".ts", ".tsx", ".js", ".jsx", ".mjs"))][:8000]
    for rel in code:
        text = read_text(project, rel)
        src_comp = comp_of(rel)
        if rel.endswith(".py"):
            for a, b in IMPORT_RES["py"].findall(text):
                mod = a or b
                target = py_modules.get(mod)
                if not target:
                    for cand in (mod, ".".join(mod.split(".")[:-1])):
                        if cand in py_modules:
                            target = py_modules[cand]
                            break
                if target and target != rel:
                    inbound.setdefault(target, set()).add(src_comp)
        else:
            for spec in IMPORT_RES["ts"].findall(text):
                base = os.path.normpath(os.path.join(os.path.dirname(rel), spec)).replace(os.sep, "/")
                for cand in (base, base + ".ts", base + ".tsx", base + ".js", base + "/index.ts", base + "/index.js"):
                    if cand in file_set:
                        if cand != rel:
                            inbound.setdefault(cand, set()).add(src_comp)
                        break
    contracts = []
    for target, sources in inbound.items():
        others = {s for s in sources if s != comp_of(target)}
        if others:
            contracts.append({"path": target, "imported_from": sorted(others), "evidence": "import graph"})
    contracts.sort(key=lambda c: (-len(c["imported_from"]), c["path"]))
    return contracts[:12]


# ---------------------------------------------------------------------- roles

def available_stack_skills() -> Set[str]:
    skills_dir = os.path.join(PLUGIN_ROOT, "skills")
    if not os.path.isdir(skills_dir):
        return set()
    return {n for n in os.listdir(skills_dir) if n.startswith("stack-") and os.path.isfile(os.path.join(skills_dir, n, "SKILL.md"))}


def owns_for(comp_dir: str, other_dirs: List[str], files: List[str]) -> List[str]:
    """Patterns that own comp_dir without touching components nested inside it."""
    nested = [d for d in other_dirs if d != comp_dir and (comp_dir == "" or d.startswith(comp_dir + "/"))]
    if not nested:
        return [f"{comp_dir}/**" if comp_dir else "**"]
    prefix = comp_dir + "/" if comp_dir else ""
    patterns = [f"{prefix}*"]  # files directly in the directory
    children = sorted({f[len(prefix):].split("/")[0] for f in files if f.startswith(prefix) and "/" in f[len(prefix):]})
    for child in children:
        child_dir = prefix + child
        if child_dir in nested:
            continue
        if any(d.startswith(child_dir + "/") for d in nested):
            patterns.extend(owns_for(child_dir, nested, files))
        else:
            patterns.append(f"{child_dir}/**")
    return patterns


def propose_roles(comps: List[Dict[str, Any]], files: List[str], forced: Optional[List[str]]) -> Dict[str, Dict[str, Any]]:
    roles: Dict[str, Dict[str, Any]] = {}
    skills = available_stack_skills()
    order = ["ui", "data", "infra", "native", "backend"]
    role_of_comp: Dict[str, str] = {}
    for comp in comps:
        role_names = {ROLE_OF_STACK[s] for s in comp["stacks"] if s in ROLE_OF_STACK}
        if role_names:
            role_of_comp[comp["dir"]] = next(r for r in order if r in role_names)
    for comp in comps:
        role_name = role_of_comp.get(comp["dir"])
        if not role_name:
            continue
        role = roles.setdefault(role_name, {"agent": f"crew-{role_name}", "owns": [], "checks": [], "skills": [], "stacks": [], "evidence": []})
        # Components of another role nested inside this one carve out their own paths.
        others = [d for d, r in role_of_comp.items() if r != role_name]
        for pattern in owns_for(comp["dir"], others, files):
            if pattern not in role["owns"]:
                role["owns"].append(pattern)
        for c in comp["commands"]:
            if c["command"] not in role["checks"]:
                role["checks"].append(c["command"])
        for s in comp["stacks"]:
            if s not in role["stacks"]:
                role["stacks"].append(s)
            skill = "stack-" + STACK_SKILL.get(s, s)
            if skill in skills and f"skeleton-crew:{skill}" not in role["skills"]:
                role["skills"].append(f"skeleton-crew:{skill}")
        role["evidence"].extend(e for e in comp["evidence"] if e not in role["evidence"])
    # Drop patterns already covered by a broader pattern of the same role.
    for role in roles.values():
        kept = []
        for pat in role["owns"]:
            covered = any(other != pat and other.endswith("/**") and pat.startswith(other[:-2]) for other in role["owns"])
            if not covered:
                kept.append(pat)
        role["owns"] = kept
    if forced:
        for name in forced:
            roles.setdefault(name, {"agent": f"crew-{name}", "owns": ["**"] if len(forced) == 1 else [], "checks": [], "skills": [], "stacks": [], "evidence": ["requested by the lead"]})
    # Infra also owns CI config and root infra files when present.
    ci = [f for f in files if f.startswith(".github/workflows/") or f in ("bitbucket-pipelines.yml", ".gitlab-ci.yml", "Jenkinsfile")]
    if ci and "infra" in roles:
        for pat in (".github/workflows/**", "bitbucket-pipelines.yml", ".gitlab-ci.yml", "Jenkinsfile"):
            if any(crewlib.glob_match(pat, f) for f in ci) and pat not in roles["infra"]["owns"]:
                roles["infra"]["owns"].append(pat)
    if not roles:
        roles["builder"] = {"agent": "crew-builder", "owns": ["**"], "checks": [], "skills": [], "stacks": [], "evidence": ["no manifests found; one builder owns everything"]}
    roles["tester"] = {"agent": "crew-tester", "evidence": ["always present: separation of duties"]}
    roles["reviewer"] = {"agent": "crew-reviewer", "evidence": ["always present: separation of duties"]}
    return roles


# ------------------------------------------------------------------- assemble

def scan(project: str, verify: bool = False, forced_roles: Optional[List[str]] = None) -> Dict[str, Any]:
    files = list_files(project)
    comps = detect_components(project, files)
    for comp in comps:
        comp["commands"] = detect_commands(project, comp, files)
    if verify:
        verify_commands(project, comps)
    risk = detect_risk(project, files)
    secrets = detect_secrets(project, files)
    test_paths = detect_test_paths(files)
    contracts = detect_contracts(project, files, comps)
    roles = propose_roles(comps, files, forced_roles)
    protected = sorted(set(list(risk["protected"].keys()) + ["main", "master"]))
    blocked = [{"pattern": p, "reason": r, "evidence": ["always"]} for p, r in ALWAYS_BLOCKED]
    for label, entry in sorted(risk["blocked"].items()):
        blocked.append({"pattern": entry["pattern"], "reason": label, "evidence": entry["evidence"]})
    return {
        "version": 1,
        "project": os.path.abspath(project),
        "file_count": len(files),
        "components": comps,
        "roles": roles,
        "protected_branches": protected,
        "protected_evidence": risk["protected"],
        "default_branch": risk["default_branch"],
        "ci_files": risk["ci"],
        "blocked_commands": blocked,
        "deny_read": secrets["globs"],
        "secrets_found": secrets["found"],
        "test_paths": test_paths,
        "contracts": contracts,
    }


def roster_from_map(repo_map: Dict[str, Any]) -> Dict[str, Any]:
    roles = {}
    for name, role in repo_map["roles"].items():
        entry = {k: v for k, v in role.items() if k != "stacks"}
        roles[name] = entry
    return {
        "version": 1,
        "protected_branches": repo_map["protected_branches"],
        "pr_base": repo_map.get("default_branch") or "main",
        "agents_may_commit": True,
        "agents_may_push": True,
        "builders_may_edit_tests": False,
        "blocked_commands": [b["pattern"] for b in repo_map["blocked_commands"]],
        "deny_read": repo_map["deny_read"],
        "test_paths": repo_map["test_paths"],
        "roles": roles,
        "cross_review": [c["path"] for c in repo_map["contracts"]],
    }


def deny_rules_from_map(repo_map: Dict[str, Any]) -> Dict[str, Any]:
    """Permission deny rules for the adopting repo's settings file: the second layer."""
    deny = ["Bash(git push --force *)", "Bash(git push -f *)"]
    keyword_rules = {
        "pulumi": ["Bash(pulumi up *)", "Bash(pulumi destroy *)", "Bash(pulumi refresh *)", "Bash(pulumi import *)"],
        "terraform": ["Bash(terraform apply *)", "Bash(terraform destroy *)"],
        "kubectl": ["Bash(kubectl apply *)", "Bash(kubectl delete *)", "Bash(kubectl get secret *)"],
        "helm": ["Bash(helm install *)", "Bash(helm upgrade *)", "Bash(helm uninstall *)"],
        "docker push": ["Bash(docker push *)"],
        "flyway": ["Bash(flyway migrate *)", "Bash(flyway clean *)"],
        "alembic": ["Bash(alembic upgrade *)", "Bash(alembic downgrade *)"],
        "npm publish": ["Bash(npm publish *)"],
        "cargo publish": ["Bash(cargo publish *)"],
        "twine": ["Bash(twine upload *)"],
    }
    for b in repo_map["blocked_commands"]:
        for rule in keyword_rules.get(b["reason"], []):
            if rule not in deny:
                deny.append(rule)
    for g in repo_map["deny_read"]:
        rule = f"Read({'./' + g if not g.startswith('**') else './' + g})"
        if rule not in deny:
            deny.append(rule)
    return {"permissions": {"deny": deny}}


# ------------------------------------------------------------------- outputs

def render_markdown(repo_map: Dict[str, Any]) -> str:
    lines = [f"# Skeleton Crew proposal for {os.path.basename(repo_map['project']) or repo_map['project']}", ""]
    lines.append(f"Scanned {repo_map['file_count']} files. Nothing has been written.")
    lines.append("")
    lines.append("## Components")
    if not repo_map["components"]:
        lines.append("- No manifests found. This looks like an empty or unusual repository; one builder will own everything unless you name roles.")
    for c in repo_map["components"]:
        lines.append(f"- `{c['dir'] or '.'}`: {', '.join(c['stacks'])}  (evidence: {', '.join(c['evidence'][:3])})")
        for cmd in c["commands"]:
            status = "" if cmd["verified"] is None else ("  verified" if cmd["verified"] else f"  FAILED exit {cmd.get('exit_code')}")
            lines.append(f"    - {cmd['kind']}: `{cmd['command']}`{status}")
    lines.append("")
    lines.append("## Proposed roles")
    for name, role in repo_map["roles"].items():
        if name in ("tester", "reviewer"):
            continue
        lines.append(f"- **{name}** (agent `{role['agent']}`) owns {', '.join('`%s`' % o for o in role['owns'])}")
        if role.get("checks"):
            lines.append(f"    - checks: {'; '.join('`%s`' % c for c in role['checks'])}")
        if role.get("skills"):
            lines.append(f"    - skills: {', '.join(role['skills'])}")
        lines.append(f"    - evidence: {', '.join(role['evidence'][:4])}")
    lines.append("- **tester** (agent `crew-tester`) edits only " + ", ".join("`%s`" % t for t in repo_map["test_paths"]))
    lines.append("- **reviewer** (agent `crew-reviewer`) edits nothing")
    lines.append("")
    lines.append("## Gates")
    lines.append(f"- Protected branches: {', '.join('`%s`' % b for b in repo_map['protected_branches'])}")
    for b, ev in repo_map["protected_evidence"].items():
        lines.append(f"    - `{b}`: {', '.join(ev)}")
    lines.append("- Blocked commands:")
    for b in repo_map["blocked_commands"]:
        lines.append(f"    - {b['reason']}: `{b['pattern']}`  ({', '.join(b['evidence'][:3])})")
    lines.append(f"- Deny read: {', '.join('`%s`' % g for g in repo_map['deny_read'])}")
    for g, found in repo_map["secrets_found"].items():
        lines.append(f"    - {g}: {', '.join(found[:3])}{' ...' if len(found) > 3 else ''}")
    if repo_map["contracts"]:
        lines.append("- Contracts (imported across components, flagged for cross review):")
        for c in repo_map["contracts"][:8]:
            lines.append(f"    - `{c['path']}` used by {', '.join(x or '.' for x in c['imported_from'])}")
    lines.append("")
    lines.append("Accept with `--apply`, or name roles with `--roles backend,ui`.")
    return "\n".join(lines)


def render_html(repo_map: Dict[str, Any]) -> str:
    import html as h
    name = h.escape(os.path.basename(repo_map["project"]) or repo_map["project"])
    css = """
    :root{--bg:#f6f7f9;--fg:#141a26;--fg2:#4a5265;--line:#d6dae2;--card:#fff;--accent:#1f4fd6;--gate:#b86a00;--mono:ui-monospace,Menlo,monospace}
    @media(prefers-color-scheme:dark){:root{--bg:#11151d;--fg:#e8ebf1;--fg2:#aeb5c4;--line:#2d3443;--card:#181d27;--accent:#7aa0ff;--gate:#f0a84a}}
    body{margin:0;padding:32px 16px 64px;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}
    .wrap{max-width:960px;margin:0 auto}h1{font-size:2rem;margin:0 0 4px}h2{font-size:1.1rem;margin:28px 0 10px;text-transform:uppercase;letter-spacing:.06em;color:var(--fg2)}
    .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:10px}
    .card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 16px;min-width:0}
    .card .n{font-family:var(--mono);font-weight:600}.card .never{color:var(--gate);font-size:.85rem;margin-top:8px}
    code{font-family:var(--mono);font-size:.85em;background:var(--line);padding:1px 5px;border-radius:3px;word-break:break-all}
    ul{margin:4px 0 0;padding-left:18px}li{margin:2px 0}.muted{color:var(--fg2)}.gate{border-color:var(--gate)}
    """
    parts = [f"<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>{name} crew</title><style>{css}</style><div class='wrap'>"]
    parts.append(f"<h1>{name}</h1><p class='muted'>Team proposed by Skeleton Crew from {repo_map['file_count']} files. Every item lists the evidence behind it.</p>")
    parts.append("<h2>Team</h2><div class='grid'>")
    for rname, role in repo_map["roles"].items():
        if rname in ("tester", "reviewer"):
            continue
        owns = "".join(f"<li><code>{h.escape(o)}</code></li>" for o in role["owns"])
        checks = "".join(f"<li><code>{h.escape(c)}</code></li>" for c in role.get("checks", []))
        parts.append(f"<div class='card'><div class='n'>{h.escape(role['agent'])}</div><div>{ROLE_TITLES.get(rname, rname)} builder · {h.escape(', '.join(role.get('stacks', [])))}</div><div class='muted'>owns</div><ul>{owns}</ul>" + (f"<div class='muted'>checks</div><ul>{checks}</ul>" if checks else "") + "<div class='never'>never edits outside its paths or changes an existing test</div></div>")
    tests = "".join(f"<li><code>{h.escape(t)}</code></li>" for t in repo_map["test_paths"])
    parts.append(f"<div class='card'><div class='n'>crew-tester</div><div>Tester</div><div class='muted'>edits only</div><ul>{tests}</ul><div class='never'>never edits code it is testing</div></div>")
    parts.append("<div class='card'><div class='n'>crew-reviewer</div><div>Reviewer</div><div class='muted'>reads the diff with fresh context</div><div class='never'>never edits, never merges</div></div></div>")
    parts.append("<h2>Gates</h2><div class='grid'>")
    pb = "".join(f"<li><code>{h.escape(b)}</code> <span class='muted'>{h.escape(', '.join(repo_map['protected_evidence'].get(b, [])))}</span></li>" for b in repo_map["protected_branches"])
    parts.append(f"<div class='card gate'><div class='n'>protected branches</div><ul>{pb}</ul></div>")
    bc = "".join(f"<li>{h.escape(b['reason'])} <span class='muted'>{h.escape(', '.join(b['evidence'][:2]))}</span></li>" for b in repo_map["blocked_commands"])
    parts.append(f"<div class='card gate'><div class='n'>blocked commands</div><ul>{bc}</ul></div>")
    dr = "".join(f"<li><code>{h.escape(g)}</code></li>" for g in repo_map["deny_read"])
    parts.append(f"<div class='card gate'><div class='n'>deny read</div><ul>{dr}</ul></div></div>")
    if repo_map["contracts"]:
        parts.append("<h2>Contracts</h2><div class='card'><ul>" + "".join(f"<li><code>{h.escape(c['path'])}</code> <span class='muted'>used by {h.escape(', '.join(x or '.' for x in c['imported_from']))}</span></li>" for c in repo_map["contracts"]) + "</ul></div>")
    parts.append("</div>")
    return "".join(parts)


MANAGED_BEGIN = "<!-- crew:managed:begin -->"
MANAGED_END = "<!-- crew:managed:end -->"


def render_agent(kind: str, role_name: str, role: Dict[str, Any], roster: Dict[str, Any], repo_map: Dict[str, Any]) -> str:
    template_path = os.path.join(PLUGIN_ROOT, "templates", "agents", f"{kind}.md")
    with open(template_path, "r", encoding="utf-8") as fh:
        template = fh.read()
    title = ROLE_TITLES.get(role_name, role_name.capitalize())
    owns = role.get("owns", [])
    managed = []
    if kind == "builder":
        managed.append(f"Paths you own: {', '.join('`%s`' % o for o in owns)}.")
        if role.get("checks"):
            managed.append("Checks to run before you report done, in this order:")
            managed.extend(f"- `{c}`" for c in role["checks"])
        else:
            managed.append("No check commands were detected for your paths. Say so in your report and ask the lead which command proves the change.")
        if role.get("stacks"):
            managed.append(f"Stacks detected in your paths: {', '.join(role['stacks'])}.")
    if kind == "tester":
        managed.append(f"Test paths you may edit: {', '.join('`%s`' % t for t in roster['test_paths'])}.")
        checks = sorted({c for r in roster["roles"].values() for c in r.get("checks", [])})
        if checks:
            managed.append("Check commands found in this repository:")
            managed.extend(f"- `{c}`" for c in checks)
    if roster.get("cross_review"):
        managed.append("Shared contracts (a change here needs a second look from the other owner):")
        managed.extend(f"- `{c}`" for c in roster["cross_review"])
    managed.append(f"Protected branches: {', '.join('`%s`' % b for b in roster['protected_branches'])}. Never push to them or merge into them.")
    body = template.replace("{{ROLE}}", role_name).replace("{{TITLE}}", title).replace("{{AGENT}}", role["agent"])
    skills = role.get("skills", [])
    body = body.replace("{{SKILLS_LINE}}", ("skills:\n" + "".join(f"  - {s}\n" for s in skills)) if skills else "")
    body = body.replace("{{OWNS_SHORT}}", ", ".join(o.replace("/**", "") for o in owns) or "the whole repository")
    block = MANAGED_BEGIN + "\n" + "\n".join(managed) + "\n" + MANAGED_END
    return body.replace("{{MANAGED}}", block)


def merge_managed(existing: str, fresh: str) -> str:
    """Keep the user's edits outside the managed block, replace the block."""
    if MANAGED_BEGIN in existing and MANAGED_END in existing and MANAGED_BEGIN in fresh:
        new_block = fresh.split(MANAGED_BEGIN, 1)[1].split(MANAGED_END, 1)[0]
        head, rest = existing.split(MANAGED_BEGIN, 1)
        _, tail = rest.split(MANAGED_END, 1)
        return head + MANAGED_BEGIN + new_block + MANAGED_END + tail
    return fresh


def apply(project: str, repo_map: Dict[str, Any], force: bool) -> List[str]:
    written: List[str] = []
    crew_dir = os.path.join(project, ".crew")
    agents_dir = os.path.join(project, ".claude", "agents")
    os.makedirs(crew_dir, exist_ok=True)
    os.makedirs(agents_dir, exist_ok=True)
    roster_path = os.path.join(project, crewlib.ROSTER_REL)
    roster = roster_from_map(repo_map)
    if os.path.exists(roster_path) and not force:
        raise SystemExit("A roster already exists at .crew/roster.json. Re-run with --force to replace it, or edit it by hand. Nothing was written.")
    problems = crewlib.validate_roster(roster)
    if problems:
        raise SystemExit("The proposed roster is not valid: " + "; ".join(problems))
    with open(roster_path, "w", encoding="utf-8") as fh:
        json.dump(roster, fh, indent=2)
        fh.write("\n")
    written.append(os.path.relpath(roster_path, project))
    map_path = os.path.join(project, crewlib.MAP_REL)
    with open(map_path, "w", encoding="utf-8") as fh:
        json.dump(repo_map, fh, indent=2)
        fh.write("\n")
    written.append(os.path.relpath(map_path, project))
    html_path = os.path.join(crew_dir, "team.html")
    with open(html_path, "w", encoding="utf-8") as fh:
        fh.write(render_html(repo_map))
    written.append(os.path.relpath(html_path, project))
    for name, role in roster["roles"].items():
        kind = name if name in ("tester", "reviewer") else "builder"
        fresh = render_agent(kind, name, role, roster, repo_map)
        path = os.path.join(agents_dir, f"{role['agent']}.md")
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                fresh = merge_managed(fh.read(), fresh)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(fresh)
        written.append(os.path.relpath(path, project))
    deny_path = os.path.join(crew_dir, "deny-rules.json")
    with open(deny_path, "w", encoding="utf-8") as fh:
        json.dump(deny_rules_from_map(repo_map), fh, indent=2)
        fh.write("\n")
    written.append(os.path.relpath(deny_path, project))
    return written


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", default=os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    ap.add_argument("--json", action="store_true", help="print the repo map as JSON instead of markdown")
    ap.add_argument("--verify", action="store_true", help="run each detected check command and record whether it passes")
    ap.add_argument("--apply", action="store_true", help="write the roster, repo map, team chart and agent files")
    ap.add_argument("--force", action="store_true", help="with --apply, replace an existing roster")
    ap.add_argument("--roles", default="", help="comma-separated roles to create regardless of detection, e.g. backend,ui")
    args = ap.parse_args(argv)
    project = os.path.abspath(args.project)
    forced = [r.strip() for r in args.roles.split(",") if r.strip()] or None
    repo_map = scan(project, verify=args.verify, forced_roles=forced)
    if args.apply:
        written = apply(project, repo_map, args.force)
        print("Written:")
        for w in written:
            print("  " + w)
        print("\nSecond layer (permission deny rules) is in .crew/deny-rules.json; merge it into .claude/settings.json or settings.local.json after reading it.")
        return 0
    if args.json:
        print(json.dumps(repo_map, indent=2))
    else:
        print(render_markdown(repo_map))
    return 0


if __name__ == "__main__":
    sys.exit(main())
