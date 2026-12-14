from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def list_skills(skills_dir: Path) -> list[dict[str, Any]]:
    skills_dir.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    for f in sorted(skills_dir.glob("*.md")):
        content = f.read_text(encoding="utf-8", errors="replace")
        items.append(
            {
                "name": f.stem,
                "filename": f.name,
                "path": str(f.resolve()),
                "size_bytes": f.stat().st_size,
                "preview": content[:240].strip(),
            }
        )
    return items


def read_skill(skills_dir: Path, name: str) -> str:
    safe_name = Path(name).stem
    target = skills_dir / f"{safe_name}.md"
    if not target.exists():
        raise FileNotFoundError(f"Skill not found: {safe_name}")
    return target.read_text(encoding="utf-8", errors="replace")


def load_context_skills(skills_dir: Path, primary_stack: str = "generic") -> str:
    """Loads compact, relevant shared skills from the main CRaSS repo for any project."""
    names = ["core-rules", "workspace-context", primary_stack, "debugging-db-sync", "learned-patterns"]
    sections: list[str] = []
    seen: set[str] = set()
    for name in names:
        if not name or name in seen:
            continue
        seen.add(name)
        fp = skills_dir / f"{name}.md"
        if fp.exists():
            text = fp.read_text(encoding="utf-8", errors="replace").strip()
            if text:
                sections.append(text[:2500])
    return "\n\n---\n\n".join(sections)


def append_learned_skill(
    skills_dir: Path,
    title: str,
    lesson: str,
    project_name: str = "general",
    stack: str = "generic",
    skill_file: str = "learned-patterns",
) -> dict[str, Any]:
    """Appends a concise learned pattern into the main CRaSS repo skills folder."""
    skills_dir.mkdir(parents=True, exist_ok=True)
    safe_file = Path(skill_file).stem
    target = skills_dir / f"{safe_file}.md"
    if not target.exists():
        target.write_text(f"# {safe_file}\n\n", encoding="utf-8")

    # Enforce strict no em-dash rule
    clean_title = title.replace("\u2014", "-").strip()
    clean_lesson = lesson.replace("\u2014", "-").strip()
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    entry = f"- [{stamp}] ({project_name} / {stack}) **{clean_title}**: {clean_lesson}\n"

    existing = target.read_text(encoding="utf-8", errors="replace")
    if not existing.endswith("\n"):
        existing += "\n"
    target.write_text(existing + entry, encoding="utf-8")
    return {
        "skill_file": target.name,
        "path": str(target.resolve()),
        "entry": entry.strip(),
    }
