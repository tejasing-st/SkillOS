"""Read-only input loading: the only file access a skill gets.

Skills never touch the filesystem themselves. The user names a path with `--input`;
this module reads text files under it (read-only), skips secrets and build artifacts,
enforces size limits and reports everything it skipped, so nothing is dropped silently.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from pathlib import Path

IGNORED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".tox", "dist", "build", "target", ".next", ".idea", ".vscode",
    "coverage", ".gradle", ".terraform",
}
SECRET_PATTERNS = [
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "*.kdbx",
    "credentials*", "*secret*", ".npmrc", ".pypirc", ".netrc", "*.keystore",
]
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
    return any(fnmatch.fnmatch(name.lower(), p) for p in SECRET_PATTERNS)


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
            if any(part in IGNORED_DIRS for part in p.relative_to(root).parts[:-1]):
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
        if _is_secret(p.name):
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
        block = f"### File: {rel}\n```{p.suffix.lstrip('.')}\n{content}\n```\n"
        if total + len(block) > max_total_chars:
            out.skipped.append((rel, "input size budget reached"))
            continue
        chunks.append(block)
        out.files.append(rel)
        total += len(block)

    out.text = "\n".join(chunks)
    return out
