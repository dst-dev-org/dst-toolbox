"""Wiki content and sibling navigation addresses, shared by the CLI tools."""
from pathlib import Path


TYPE_DIRECTORIES = {
    "component": ("reference", "components"),
    "prefab": ("reference", "prefabs"),
    "stategraph": ("reference", "stategraphs"),
    "api": ("reference", "api"),
    "mechanism": ("reference", "mechanisms"),
    "cookbook": ("cookbook",),
}


def category_path(name):
    """Directory layout shared by content, retained indexes and moved indexes."""
    path = Path(name)
    return path.relative_to("index") if path.parts[:1] == ("index",) else path


def wiki_category(name):
    """Return the semantic category, rather than the shared reference container."""
    parts = category_path(name).parts
    return next((prefix for prefix in TYPE_DIRECTORIES.values()
                 if parts[:len(prefix)] == prefix), None)


def page_name(path, wiki_root):
    """Canonical Wiki address, including the index/ prefix for sibling navigation."""
    path, wiki_root = path.resolve(), wiki_root.resolve()
    if path.is_relative_to(wiki_root):
        return path.relative_to(wiki_root).as_posix()
    if path.is_relative_to(wiki_root.parent / "index"):
        return path.relative_to(wiki_root.parent).as_posix()
    raise ValueError(f"unsafe Wiki path: {path}")


def _contained(path, root):
    dest = path.resolve()
    if not dest.is_relative_to(root):
        raise ValueError(f"unsafe Wiki path: {path}")
    return dest


def resolve_page(name, wiki_root):
    """Resolve an explicit address or a legacy address whose index has moved."""
    name = name.as_posix() if isinstance(name, Path) else name
    if (not name.endswith(".md") or ":" in name or "\\" in name
            or any(part in ("", ".", "..") for part in name.split("/"))):
        raise ValueError(f"unsafe Wiki path: {name}")
    wiki_root = wiki_root.resolve()
    index_root = wiki_root.parent / "index"
    inner = category_path(name)
    if name.startswith("index/"):
        return _contained(index_root / inner, index_root)
    dest = _contained(wiki_root / inner, wiki_root)
    if not dest.exists():
        moved = _contained(index_root / inner, index_root)
        if moved.is_file():
            return moved
    return dest


def selected_page(path, wiki_root):
    """CLI input may be a logical address or the exact physical path of a draft."""
    path = Path(path)
    if not path.is_absolute():
        return resolve_page(path, wiki_root)
    path = path.resolve()
    page_name(path, wiki_root)
    return path


def source_check_files(wiki_root):
    """Source evidence checks historically cover all of reference and cookbook."""
    wiki_root = wiki_root.resolve()
    index_root = wiki_root.parent / "index"
    root_page = _contained(wiki_root / "index.md", wiki_root)
    files = {root_page} if root_page.is_file() else set()
    for base, root in ((wiki_root / "reference", wiki_root), (wiki_root / "cookbook", wiki_root),
                       (index_root, index_root)):
        for path in _contained(base, root).rglob("*.md"):
            files.add(_contained(path, root))
    return sorted(files)


def wiki_files(wiki_root):
    """Task/reference categories and their navigation; exclude unrelated material."""
    excluded = {"sessions", "decisions", "templates", "patterns", "pitfalls"}
    wiki_root = wiki_root.resolve()
    files = []
    for path in source_check_files(wiki_root):
        if not path.is_relative_to(wiki_root):
            files.append(path)
            continue
        rel = path.relative_to(wiki_root)
        if (rel.as_posix() in {"index.md", "reference/index.md"}
                or (wiki_category(rel) and path.name != "log.md"
                    and not excluded.intersection(rel.parts[:-1]))):
            files.append(path)
    return files
