"""The launcher's VS Code extension (issue #28, ADR-0017): find, install and remove it. Local files only.

The extension's source ships inside this package (vscode_ext/: package.json + extension.js, no build step, no
dependencies). Installing copies those files to `~/.vscode/extensions/moni-token.launcher-<version>/`, the folder VS Code
loads unpacked extensions from, and registers that folder in `~/.vscode/extensions/extensions.json`.

Why extensions.json too (read in VS Code 1.150's sharedProcessMain.js): user extensions are scanned from that file
(the default profile's extensions resource); the folder itself is scanned only when the file does not exist yet. A new
folder appearing while VS Code runs is picked up by a watcher and added to the file, but a folder copied while VS Code
is closed is never registered, and one invalid entry makes VS Code reject the whole file. So the file is edited
carefully: backed up first, only entries whose id is ours are removed or added, every other entry is kept as it was,
written through a temporary file. When the file does not exist it is not created (VS Code builds it from the folder).

Nothing is downloaded, no process is started (no `code --install-extension`, no npm, no vsce).
"""
import json
import os
import shutil
import time
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "vscode_ext"
FILES = ("package.json", "extension.js")   # exactly what is copied
BACKUP_SUFFIX = ".moni_token.bak"


class ExtError(Exception):
    """`code`: short reason (link, source, registry); `detail`: a path for the CLI message."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code, self.detail = code, detail


def manifest(src: Path = SRC_DIR) -> dict:
    m = json.loads((src / "package.json").read_text(encoding="utf-8"))
    if not all(isinstance(m.get(k), str) and m[k] for k in ("publisher", "name", "version")):
        raise ExtError("source", str(src))
    return m


def ext_id(m: dict | None = None) -> str:
    m = m or manifest()
    return f"{m['publisher']}.{m['name']}"


def extensions_dir() -> Path:
    """VS Code's user extensions folder (stable build, default profile)."""
    return Path.home() / ".vscode" / "extensions"


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or p.is_junction()
    except OSError:
        return True


def _ours(d: Path, eid: str) -> bool:
    """A real folder (not a link) named `<id>-*` whose package.json says it is our extension."""
    if not d.name.casefold().startswith(eid.casefold() + "-") or _is_link(d) or not d.is_dir():
        return False
    try:
        m = json.loads((d / "package.json").read_text(encoding="utf-8"))
        return f"{m.get('publisher')}.{m.get('name')}".casefold() == eid.casefold()
    except (OSError, ValueError, AttributeError):
        return False


def _registry(ext_dir: Path) -> list | None:
    """extensions.json as a list, None when it does not exist; ExtError("registry") when it is not a JSON list."""
    p = ext_dir / "extensions.json"
    if not p.exists():
        return None
    if _is_link(p):
        raise ExtError("link", str(p))
    try:
        data = json.loads(p.read_text(encoding="utf-8").strip() or "[]")
    except (OSError, ValueError):
        raise ExtError("registry", str(p)) from None
    if not isinstance(data, list):
        raise ExtError("registry", str(p))
    return data


def _entry_id(e) -> str:
    try:
        return str(e["identifier"]["id"]).casefold()
    except (TypeError, KeyError):
        return ""


def status(ext_dir: Path | None = None) -> dict:
    """installed: our folder exists and VS Code will load it (registered in extensions.json, or that file is absent).
    `folder` without `registered` means VS Code ignores the copy: run setup again."""
    ext_dir = ext_dir or extensions_dir()
    eid = ext_id()
    try:
        folders = sorted(d for d in ext_dir.iterdir() if _ours(d, eid)) if ext_dir.is_dir() else []
    except OSError:
        folders = []
    try:
        reg = _registry(ext_dir) if ext_dir.is_dir() else None
    except ExtError:
        reg = []
    names = {d.name.casefold() for d in folders}
    registered = reg is None or any(_entry_id(e) == eid.casefold()
                                    and str(e.get("relativeLocation", "")).casefold() in names for e in reg)
    ok = bool(folders) and registered
    return dict(id=eid, installed=ok, folder=str(folders[-1]) if folders else None, registered=bool(folders) and registered,
                version=folders[-1].name[len(eid) + 1:] if folders else None, dir=str(ext_dir))


def installed(ext_dir: Path | None = None) -> bool:
    return status(ext_dir)["installed"]


def _uri_path(p: Path) -> str:
    s = p.as_posix()
    return "/" + s[0].lower() + s[1:] if len(s) > 1 and s[1] == ":" else s


def _write_json(p: Path, data) -> None:
    tmp = p.with_name(p.name + ".moni_token.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _update_registry(ext_dir: Path, eid: str, add: dict | None) -> bool:
    """Drop our entries from extensions.json and append `add`. Returns whether the file was changed."""
    reg = _registry(ext_dir)
    if reg is None:
        return False
    keep = [e for e in reg if _entry_id(e) != eid.casefold()]
    new = keep + ([add] if add else [])
    if new == reg:
        return False
    p = ext_dir / "extensions.json"
    shutil.copyfile(p, p.with_name(p.name + BACKUP_SUFFIX))
    _write_json(p, new)
    return True


def _clear_obsolete(ext_dir: Path, eid: str) -> None:
    """VS Code lists extensions removed in its UI in `.obsolete` and deletes those folders at start; forget ours."""
    p = ext_dir / ".obsolete"
    if not p.is_file() or _is_link(p):
        return
    try:
        data = json.loads(p.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        return
    if isinstance(data, dict):
        keep = {k: v for k, v in data.items() if not str(k).casefold().startswith(eid.casefold() + "-")}
        if keep != data:
            _write_json(p, keep)


def _refuse_links(ext_dir: Path, eid: str) -> None:
    """A link named like our folder is never followed or replaced: someone else put it there."""
    for d in ext_dir.iterdir():
        if d.name.casefold().startswith(eid.casefold() + "-") and _is_link(d):
            raise ExtError("link", str(d))


def _remove_ours(ext_dir: Path, eid: str) -> list[str]:
    _refuse_links(ext_dir, eid)
    gone = []
    for d in ext_dir.iterdir():
        if _ours(d, eid):
            shutil.rmtree(d)
            gone.append(d.name)
    return gone


def install(ext_dir: Path | None = None, src: Path = SRC_DIR, now_ms: int | None = None) -> dict:
    """Copy the extension into `ext_dir` (replacing only our own older copies) and register it."""
    ext_dir = ext_dir or extensions_dir()
    if _is_link(ext_dir) or (ext_dir.exists() and not ext_dir.is_dir()):
        raise ExtError("link", str(ext_dir))
    m = manifest(src)
    eid, ver = ext_id(m), m["version"]
    folder = f"{eid}-{ver}"
    ext_dir.mkdir(parents=True, exist_ok=True)
    _registry(ext_dir)   # refuse early when extensions.json is not something we can edit
    _refuse_links(ext_dir, eid)
    target = ext_dir / folder
    if target.exists() and not _ours(target, eid):   # a folder of that name that is not our extension: leave it
        raise ExtError("foreign", str(target))
    # Copy into a dot-folder first (VS Code's watcher ignores names starting with "."), then rename into place, so
    # VS Code never sees a half-copied extension.
    tmp = ext_dir / f".{folder}.moni_token-{os.getpid()}"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir()
    for f in FILES:
        shutil.copyfile(src / f, tmp / f)
    removed = _remove_ours(ext_dir, eid)
    entry = {"identifier": {"id": eid}, "version": ver,
             "location": {"$mid": 1, "path": _uri_path(target), "scheme": "file"},
             "relativeLocation": folder, "metadata": {"installedTimestamp": now_ms or int(time.time() * 1000)}}
    try:
        tmp.replace(target)
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    registered = _update_registry(ext_dir, eid, entry)
    _clear_obsolete(ext_dir, eid)
    return dict(id=eid, version=ver, path=str(target), removed=[r for r in removed if r != folder],
                registered=registered)


def uninstall(ext_dir: Path | None = None) -> dict:
    """Remove our folders and our extensions.json entries; nothing else."""
    ext_dir = ext_dir or extensions_dir()
    eid = ext_id()
    if not ext_dir.is_dir() or _is_link(ext_dir):
        return dict(id=eid, removed=[], unregistered=False)
    unregistered = _update_registry(ext_dir, eid, None)
    return dict(id=eid, removed=_remove_ours(ext_dir, eid), unregistered=unregistered)


def main_setup(remove: bool = False, ext_dir: Path | None = None) -> int:
    """`moni-token setup vscode-ext [--remove] [--extensions-dir DIR]`."""
    ext_dir = ext_dir or extensions_dir()
    try:
        if remove:
            r = uninstall(ext_dir)
            print(f"{r['id']}: removed {', '.join(r['removed']) or 'nothing'} from {ext_dir.as_posix()}"
                  + ("; extensions.json entry removed (backup: extensions.json" + BACKUP_SUFFIX + ")"
                     if r["unregistered"] else ""))
            print("restart VS Code (or Developer: Reload Window) so it unloads the extension")
            return 0
        r = install(ext_dir)
    except ExtError as e:
        why = {"link": "a link or junction is in the way (never followed)", "foreign": "a folder with that name is not "
               "this extension", "registry": "extensions.json is not a JSON list; nothing changed",
               "source": "the extension source is incomplete"}.get(e.code, e.code)
        print(f"not installed: {why}: {Path(e.detail).as_posix() if e.detail else ''}")
        return 1
    print(f"installed {r['id']} {r['version']} -> {Path(r['path']).as_posix()}"
          + (f" (replaced {', '.join(r['removed'])})" if r["removed"] else ""))
    print("extensions.json: " + ("entry written (backup: extensions.json" + BACKUP_SUFFIX + ")" if r["registered"]
                                 else "unchanged (absent: VS Code registers the folder itself, or already current)"))
    print("restart VS Code (or Developer: Reload Window in every open window) to load it")
    return 0
