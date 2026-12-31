"""Read-only input loading: the only file access a skill gets.

Skills never touch the filesystem themselves. The user names a path with `--input`;
this module reads text files under it (read-only), skips secrets and build artifacts,
enforces size limits and reports everything it skipped, so nothing is dropped silently.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path

IGNORED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".tox", "dist", "build", "target", ".next", ".idea", ".vscode",
    "coverage", ".gradle", ".terraform",
}
# File names that hold credentials. Matched case-insensitively against the name.
SECRET_PATTERNS = [
    ".env", ".env.*", "*.env", ".envrc", ".flaskenv", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks",
    "*.keystore", "*.kdbx", "*.ppk", "*.asc", "*.gpg", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*",
    "service-account*", "*-sa.json", "*service_account*.json", "*.tfvars", "*.tfvars.json", "*.tfstate",
    "*.tfstate.*", "kubeconfig*", "*.kubeconfig", ".npmrc", ".pypirc", ".netrc", ".git-credentials",
    ".htpasswd", ".dockercfg",
]
# Broader name hints, applied only to data/config files. Source files such as `tokenizer.py`
# or `password_reset.py` are code a review needs; real keys inside them are caught by content.
BROAD_SECRET_PATTERNS = ["*credential*", "*secret*", "*token*", "*password*", "*passwd*"]
CODE_EXT = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".java", ".kt", ".scala", ".rb", ".rs",
    ".cs", ".php", ".c", ".h", ".cc", ".cpp", ".hpp", ".swift", ".m", ".dart", ".vue", ".svelte", ".sql",
}
# Folders whose contents are treated as secrets wholesale.
SECRET_DIRS = {"secrets", ".secrets", ".ssh", ".aws", ".gnupg", ".kube", ".docker", ".azure", ".gcloud"}
# Content that is almost always a live credential, whatever the file is called.
SECRET_CONTENT = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bAKIA[0-9A-Z]{16}\b"                       # AWS access key id
    r"|\bgh[pousr]_[A-Za-z0-9]{36,}\b"             # GitHub token
    r"|\bxox[abposr]-[A-Za-z0-9-]{10,}\b"          # Slack token
    r"|\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b"   # Anthropic / OpenAI key
    r"|\bAIza[0-9A-Za-z_-]{35}\b"                  # Google API key
    r'|"type"\s*:\s*"service_account"'             # GCP service-account JSON
)
BINARY_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz", ".tar", ".whl", ".jar",
    ".so", ".dylib", ".dll", ".exe", ".bin", ".pyc", ".class", ".o", ".a", ".db", ".sqlite", ".mp4",
    ".mp3", ".woff", ".woff2", ".ttf", ".lock",
}


@dataclass
class LoadedInput:
    text: str
    files: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (path, reason)

    @property
    def chars(self) -> int:
        return len(self.text)


def _is_secret(name: str) -> bool:
    n = name.lower()
    if any(fnmatch.fnmatch(n, p) for p in SECRET_PATTERNS):
        return True
    return Path(n).suffix not in CODE_EXT and any(fnmatch.fnmatch(n, p) for p in BROAD_SECRET_PATTERNS)


def load_path(path: str | Path, max_file_bytes: int = 200_000, max_total_chars: int = 400_000) -> LoadedInput:
    root = Path(path).expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"input path not found: {path}")

    candidates: list[Path]
    if root.is_file():
        candidates = [root]
        base = root.parent
    else:
        base = root
        candidates = []
        for p in sorted(root.rglob("*")):
            parts = [x.lower() for x in p.relative_to(root).parts[:-1]]
            if any(part in IGNORED_DIRS for part in parts):
                continue
            if any(part in SECRET_DIRS for part in parts):
                if p.is_file():
                    candidates.append(p)  # reported as skipped below, never read
                continue
            if p.is_file():
                candidates.append(p)

    out = LoadedInput(text="")
    chunks: list[str] = []
    total = 0
    for p in candidates:
        rel = str(p.relative_to(base))
        if p.is_symlink():
            out.skipped.append((rel, "symlink"))
            continue
        if _is_secret(p.name) or any(part.lower() in SECRET_DIRS for part in Path(rel).parts[:-1]):
            out.skipped.append((rel, "possible secret"))
            continue
        if p.suffix.lower() in BINARY_EXT:
            continue  # binary / generated: not worth reporting individually
        size = p.stat().st_size
        if size > max_file_bytes:
            out.skipped.append((rel, f"larger than {max_file_bytes // 1000} KB"))
            continue
        raw = p.read_bytes()
        if b"\x00" in raw[:4096]:
            continue
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError:
            out.skipped.append((rel, "not UTF-8 text"))
            continue
        if SECRET_CONTENT.search(content):
            out.skipped.append((rel, "contains a likely credential"))
            continue
        block = f"### File: {rel}\n```{p.suffix.lstrip('.')}\n{content}\n```\n"
        if total + len(block) > max_total_chars:
            out.skipped.append((rel, "input size budget reached"))
            continue
        chunks.append(block)
        out.files.append(rel)
        total += len(block)

    omitted = [path for path, reason in out.skipped if reason == "input size budget reached"]
    if omitted:
        # Tell the model what it is NOT seeing, so it doesn't present a partial view as complete.
        chunks.append(
            f"### Note: {len(omitted)} file(s) omitted because the input size limit was reached\n"
            + "\n".join(f"- {path}" for path in omitted)
            + "\nDo not assume their contents; say that the analysis does not cover them.\n"
        )
    out.text = "\n".join(chunks)
    return out
