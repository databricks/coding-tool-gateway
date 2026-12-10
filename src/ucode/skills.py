"""Install skills shipped with Unity Gateway."""

from __future__ import annotations

import hashlib
import re
import shutil
from importlib.metadata import distribution
from pathlib import Path

from ucode.constants import AGENT_CLAUDE, AGENT_CODEX, SMART_ROUTER_SKILL, UG_SKILL_PREFIX

_SKILL_ROOTS = {AGENT_CLAUDE: ".claude/skills", AGENT_CODEX: ".codex/skills"}
_LEGACY_SKILL_ROOTS = (".agents/skills",)
_SKILL_NAME_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_SMART_ROUTER_ALIASES = {
    AGENT_CLAUDE: Path(".claude/commands/ug/smart-router.md"),
    AGENT_CODEX: Path(".codex/skills/ug-smart-router/SKILL.md"),
}
_CODEX_ALIAS_MARKER = "\n<!-- Unity Gateway Smart Router alias -->\n"
_SMART_ROUTER_COMMAND_TEXT = (
    "---\ndescription: Control Unity Gateway Smart Router\n---\n"
    "Use the smart-router skill with these arguments: $ARGUMENTS.\n"
)
# Install the delegation workflow in the same eligible sessions as Smart Router.
SMART_ROUTER_ORCHESTRATOR_SKILL = "smart-router-orchestrator"


def _skills_source() -> Path:
    installed = Path(str(distribution("unity-gateway").locate_file("skills")))
    if installed.is_dir():
        return installed
    return Path(__file__).resolve().parents[2] / "skills"


def _validate_skill_name(skill_name: str) -> None:
    if _SKILL_NAME_PATTERN.fullmatch(skill_name) is None:
        raise ValueError(f"Invalid skill name: {skill_name!r}")


def skill_entrypoint(skill_dir: Path, agent: str) -> Path:
    entrypoint = skill_dir / f"SKILL.{agent}.md"
    return entrypoint if entrypoint.is_file() else skill_dir / "SKILL.md"


def _remove_skill_path(destination: Path) -> bool:
    """Remove an existing skill path so an install is an exact replacement."""
    if destination.is_symlink() or destination.is_file():
        destination.unlink()
        return True
    if destination.is_dir():
        shutil.rmtree(destination)
        return True
    return False


def _bundle_digest(skill_dir: Path, *, entrypoint: Path | None = None) -> str | None:
    """Digest a skill's paths and contents, or return None for an invalid bundle."""
    if skill_dir.is_symlink() or not skill_dir.is_dir():
        return None

    digest = hashlib.sha256()
    try:
        paths = {path.relative_to(skill_dir): path for path in skill_dir.rglob("*")}
        if entrypoint is not None:
            # Compare the bundle as installed, with the selected instructions at SKILL.md.
            paths[Path("SKILL.md")] = entrypoint
        for relative, path in sorted(paths.items()):
            if path.is_symlink():
                return None
            if path.is_file():
                kind = b"f"
                content = hashlib.sha256(path.read_bytes()).digest()
            elif path.is_dir():
                kind = b"d"
                content = b""
            else:
                return None
            digest.update(kind + b"\0" + relative.as_posix().encode() + b"\0" + content)
    except OSError:
        return None
    return digest.hexdigest()


def install_skill(skill_name: str, agent: str, home: Path | None = None) -> Path:
    """Install one skill for an agent, replacing only a changed bundle."""
    _validate_skill_name(skill_name)
    try:
        root = _SKILL_ROOTS[agent]
    except KeyError:
        raise ValueError(f"Unsupported skill agent: {agent!r}") from None
    source = _skills_source() / skill_name
    entrypoint = skill_entrypoint(source, agent)
    if not entrypoint.is_file():
        raise RuntimeError(f"Unity Gateway's `{skill_name}` skill resource is missing.")
    source_digest = _bundle_digest(source, entrypoint=entrypoint)
    if source_digest is None:
        raise RuntimeError(f"Unity Gateway's `{skill_name}` skill resource is invalid.")

    base = Path.home() if home is None else home
    destination = base / root / skill_name
    if _bundle_digest(destination) != source_digest:
        _remove_skill_path(destination)
        shutil.copytree(source, destination)
        shutil.copy2(entrypoint, destination / "SKILL.md")
    if skill_name == SMART_ROUTER_SKILL:
        alias = base / _SMART_ROUTER_ALIASES[agent]
        if (alias.exists() or alias.is_symlink()) and not _owned_smart_router_alias(alias, agent):
            raise RuntimeError(
                f"Cannot install Smart Router alias over an existing command: {alias}"
            )
        text = _SMART_ROUTER_COMMAND_TEXT
        if agent == AGENT_CODEX:
            text = (
                entrypoint.read_text(encoding="utf-8").replace(
                    f"name: {SMART_ROUTER_SKILL}\n",
                    f"name: {UG_SKILL_PREFIX}{SMART_ROUTER_SKILL}\n",
                    1,
                )
                + _CODEX_ALIAS_MARKER
            )
        alias.parent.mkdir(parents=True, exist_ok=True)
        alias.write_text(text, encoding="utf-8")
    return destination


def _owned_smart_router_alias(alias: Path, agent: str) -> bool:
    if alias.is_symlink() or not alias.is_file():
        return False
    text = alias.read_text(encoding="utf-8")
    return (
        text == _SMART_ROUTER_COMMAND_TEXT
        if agent == AGENT_CLAUDE
        else text.endswith(_CODEX_ALIAS_MARKER)
    )


def _remove_smart_router_alias(skill_name: str, agent: str, base: Path) -> Path | None:
    alias = base / _SMART_ROUTER_ALIASES[agent]
    if skill_name == SMART_ROUTER_SKILL and _owned_smart_router_alias(alias, agent):
        alias.unlink()
        return alias
    return None


def uninstall_agent_skill(skill_name: str, agent: str, home: Path | None = None) -> bool:
    """Remove one skill from a single agent's directory, leaving other agents alone."""
    _validate_skill_name(skill_name)
    try:
        root = _SKILL_ROOTS[agent]
    except KeyError:
        raise ValueError(f"Unsupported skill agent: {agent!r}") from None

    base = Path.home() if home is None else home
    removed = _remove_skill_path(base / root / skill_name)
    removed = _remove_smart_router_alias(skill_name, agent, base) is not None or removed
    return removed


def uninstall_skill(skill_name: str, home: Path | None = None) -> list[Path]:
    """Remove one skill from current and legacy global skill directories."""
    _validate_skill_name(skill_name)

    base = Path.home() if home is None else home
    roots = (*_SKILL_ROOTS.values(), *_LEGACY_SKILL_ROOTS)

    removed: list[Path] = []
    for root in roots:
        destination = base / root / skill_name
        if _remove_skill_path(destination):
            removed.append(destination)
    for agent in _SKILL_ROOTS:
        alias = _remove_smart_router_alias(skill_name, agent, base)
        if alias is not None:
            removed.append(alias)
    return removed
