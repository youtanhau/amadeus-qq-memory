"""Host-owned local character catalog and atomic name/persona persistence.

Built-in resources are loaded separately and always win their reserved identity.
Disk edits never mutate the character object pinned by the prompt module at boot.
"""
from __future__ import annotations

import json
import hashlib
import difflib
from pathlib import Path
import re
from threading import RLock
import time
from typing import Any
import tomllib
import uuid

from config.durable_io import write_text

BUILTIN_CHARACTER_ID = "kurisu"
CHARACTER_LOAD_EXIT_CODE = 78
_WRITE_LOCK = RLock()
VERSION_LIST_LIMIT = 100


class CharacterLoadError(Exception):
    """A selected role could not be loaded; its message contains no role payload."""


class CharacterNotFoundError(CharacterLoadError, FileNotFoundError):
    pass


class CharacterValidationError(CharacterLoadError, ValueError):
    pass


class CharacterReadError(CharacterLoadError, OSError):
    pass


class CharacterRevisionConflict(ValueError):
    pass


def user_character_directory() -> Path:
    from config import settings

    directory = Path(settings.CHARACTER_DIR).expanduser()
    if not directory.is_absolute():
        directory = Path(__file__).resolve().parents[1] / directory
    return directory


def read_character_document(path: Any) -> dict[str, Any]:
    """Read a Path or packaged resource, returning only sanitized load errors."""
    try:
        source = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise CharacterNotFoundError("character file not found") from exc
    except UnicodeError as exc:
        raise CharacterValidationError("character file is not valid UTF-8") from exc
    except OSError as exc:
        raise CharacterReadError("character file could not be read") from exc
    try:
        return tomllib.loads(source)
    except tomllib.TOMLDecodeError as exc:
        raise CharacterValidationError("invalid character TOML") from exc


def _editable(document: dict[str, Any]) -> bool:
    names = document.get("names")
    return (isinstance(names, dict)
        and names.keys() <= {"character_id", "name"}
        and document.keys() <= {"names", "persona"})


def _toml_string(value: str) -> str:
    # JSON and TOML basic strings share escapes; TOML also forbids raw DEL.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")


def _serialize(document: dict[str, Any]) -> str:
    lines = []
    if "persona" in document:
        lines.append("persona = " + _toml_string(document["persona"]))
    for table, values in document.items():
        if table == "persona":
            continue
        lines.extend(["", f"[{table}]"])
        lines.extend(f"{key} = {_toml_string(value)}"
            for key, value in values.items())
    return "\n".join(lines).lstrip("\n") + "\n"


def _atomic_write(path: Path, document: dict[str, Any]) -> None:
    """Only a fully validated document reaches this same-directory replace."""
    contents = _serialize(document)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text(path, contents)


def _revision(document: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(document, sort_keys=True,
        ensure_ascii=False).encode('utf-8')).hexdigest()


class CharacterStore:
    """Fresh catalog reads and bounded authoring; this store never selects a role."""

    def __init__(self, directory: Path | None = None) -> None:
        self._directory = Path(directory) if directory is not None else None

    @property
    def directory(self) -> Path:
        return self._directory if self._directory is not None else user_character_directory()

    def _path(self, character_id: str) -> Path:
        from llm.character_prompts import validate_character_id

        validate_character_id(character_id)
        return self.directory / f"{character_id}.toml"

    def _record(self, character_id: str, document: dict[str, Any] | None = None) -> dict[str, Any]:
        from llm.character_prompts import active_character, load_fresh, parse_character_document

        builtin = character_id == BUILTIN_CHARACTER_ID
        record: dict[str, Any] = {"character_id": character_id, "name": character_id,
            "persona": "", "builtin": builtin, "valid": False, "editable": False, "pending_restart": False,
            "revision": None}
        try:
            if not builtin:
                document = document if document is not None else read_character_document(self._path(character_id))
                names = document.get("names", {})
                name = names.get("name", names.get("short_name")) if isinstance(names, dict) else None
                if isinstance(name, str):
                    record["name"] = name
                if isinstance(document.get("persona", ""), str):
                    record["persona"] = document.get("persona", "").strip()
                record["editable"] = _editable(document)
            role = (load_fresh(character_id) if builtin else
                parse_character_document(character_id, document))
            active = active_character()
            record.update(name=role.name, persona=role.persona, valid=True,
                pending_restart=character_id == active.character_id and role != active)
            if not builtin:
                record['revision'] = _revision(document)
        except (CharacterLoadError, ValueError) as exc:
            record["error"] = str(exc)
        if not record["editable"]:
            record["edit_error"] = ("Built-in characters are read-only." if builtin else
                "This character uses advanced fields; edit its TOML file on disk.")
        return record

    def list(self) -> list[dict[str, Any]]:
        from llm.character_prompts import active_character_id

        records = [self._record(BUILTIN_CHARACTER_ID)]
        if self.directory.exists():
            records.extend(self._record(path.stem) for path in sorted(self.directory.glob("*.toml"))
                if path.is_file() and path.stem.casefold() != BUILTIN_CHARACTER_ID)
        active_id = active_character_id()
        if not any(record["character_id"] == active_id for record in records):
            records.append(self._record(active_id))
        return records

    def validate(self, character_id: str) -> dict[str, Any]:
        self._path(character_id)
        return self._record(character_id)

    @staticmethod
    def authoring_lock():
        """Snapshots and additive recovery share the normal card-write boundary."""
        return _WRITE_LOCK

    def _version_directory(self, character_id: str) -> Path:
        self._path(character_id)
        if character_id == BUILTIN_CHARACTER_ID:
            raise ValueError('内置人物卡只读，不提供修改历史')
        root = self.directory / '.versions'
        directory = root / character_id
        if (root.is_symlink() or directory.is_symlink()
                or root.resolve().parent != self.directory.resolve()
                or directory.resolve().parent != root.resolve()):
            raise ValueError('人物卡版本目录不能是链接')
        return directory

    def version_path(self, character_id: str, revision: str) -> Path:
        if not isinstance(revision, str) or not re.fullmatch(r'[a-f0-9]{64}', revision):
            raise ValueError('人物卡历史版本编号无效')
        return self._version_directory(character_id) / (revision + '.json')

    def version_files(self):
        """All archive files, including orphaned cards and versions beyond the UI limit."""
        root = self.directory / '.versions'
        if root.is_symlink() or root.resolve().parent != self.directory.resolve():
            raise ValueError('人物卡版本目录不能是链接')
        if not root.exists():
            return
        for directory in sorted(root.iterdir()):
            if not directory.is_dir() and not directory.is_symlink():
                continue
            self._version_directory(directory.name)
            for path in sorted(directory.glob('*.json')):
                yield directory.name, path.stem, self.version_path(directory.name, path.stem)

    @staticmethod
    def validate_version(character_id: str, revision: str, value: Any) -> dict[str, Any]:
        """One semantic validator for live archives and managed backup copies."""
        from llm.character_prompts import parse_character_document, validate_character_id

        validate_character_id(character_id)
        if character_id == BUILTIN_CHARACTER_ID or not isinstance(revision, str) or not re.fullmatch(r'[a-f0-9]{64}', revision):
            raise ValueError('人物卡历史版本编号无效')
        if (not isinstance(value, dict) or set(value) != {'format','character_id','revision','captured_at','reason','document'}
                or type(value['format']) is not int or value['format'] != 1 or value['character_id'] != character_id or value['revision'] != revision
                or type(value['captured_at']) not in (int, float) or not 0 < value['captured_at'] < 1e12
                or value['reason'] not in ('before_update','before_restore')
                or not isinstance(value['document'], dict) or not _editable(value['document'])
                or _revision(value['document']) != revision):
            raise ValueError('人物卡历史校验失败，请保留原文件并检查版本目录')
        parse_character_document(character_id, value['document'])
        return value

    def _read_version(self, character_id: str, revision: str) -> dict[str, Any]:
        path = self.version_path(character_id, revision)
        if path.is_symlink() or path.resolve().parent != path.parent.resolve() or path.stat().st_size > 65536:
            raise ValueError('人物卡历史文件无效')
        return self.validate_version(character_id, revision, json.loads(path.read_text(encoding='utf-8')))

    def _remember_version(self, character_id: str, document: dict[str, Any], reason: str) -> None:
        directory = self._version_directory(character_id)
        revision = _revision(document)
        path = directory / (revision + '.json')
        if path.exists():
            self._read_version(character_id, revision)
            return
        directory.mkdir(parents=True, exist_ok=True)
        write_text(path, json.dumps({'format':1, 'character_id':character_id, 'revision':revision,
            'captured_at':time.time(), 'reason':reason, 'document':document}, ensure_ascii=False, indent=2))

    def versions(self, character_id: str) -> dict[str, Any]:
        """Local metadata only; reading an untouched card creates no files."""
        with _WRITE_LOCK:
            directory = self._version_directory(character_id)
            current = self.validate(character_id)
            if not current['valid'] or not current['editable']:
                raise ValueError('仅有效的可编辑人物卡支持版本恢复')
            paths = [path for path in directory.glob('*.json') if re.fullmatch(r'[a-f0-9]{64}', path.stem)]
            entries = []; unreadable = 0
            for path in sorted(paths, key=lambda p:p.lstat().st_mtime, reverse=True):
                try:
                    value = self._read_version(character_id, path.stem)
                    record = self._record(character_id, value['document'])
                    entries.append({'revision':path.stem, 'captured_at':value['captured_at'],
                        'reason':value['reason'], 'name':record['name'], 'persona_chars':len(record['persona'])})
                except (ValueError, OSError, CharacterLoadError, TypeError, KeyError):
                    unreadable += 1
                if len(entries) >= VERSION_LIST_LIMIT:
                    break
            return {'character_id':character_id, 'current_revision':current['revision'],
                'entries':entries, 'total_files':len(paths), 'unreadable':unreadable, 'limit':VERSION_LIST_LIMIT}

    def compare_version(self, character_id: str, revision: str, *, expected_revision: str) -> dict[str, Any]:
        with _WRITE_LOCK:
            current = self.validate(character_id)
            if current['revision'] != expected_revision:
                raise CharacterRevisionConflict('人物卡已被其他窗口修改，请重新读取后再比较或恢复')
            if not current['valid'] or not current['editable']:
                raise ValueError('仅有效的可编辑人物卡支持版本恢复')
            value = self._read_version(character_id, revision)
            old = self._record(character_id, value['document'])
            before = ('名称：' + current['name'] + '\n\n' + current['persona'] + '\n').splitlines(keepends=True)
            after = ('名称：' + old['name'] + '\n\n' + old['persona'] + '\n').splitlines(keepends=True)
            return {'character_id':character_id, 'current_revision':current['revision'], 'version_revision':revision,
                'captured_at':value['captured_at'], 'name':old['name'], 'persona':old['persona'],
                'has_changes':(current['name'],current['persona']) != (old['name'],old['persona']),
                'diff':''.join(difflib.unified_diff(before, after, fromfile='当前保存版本', tofile='所选历史版本'))}

    def restore_version(self, character_id: str, revision: str, *, expected_revision: str) -> dict[str, Any]:
        with _WRITE_LOCK:
            preview = self.compare_version(character_id, revision, expected_revision=expected_revision)
            return self.update(character_id, name=preview['name'], persona=preview['persona'],
                expected_revision=expected_revision, _reason='before_restore')

    def create(self, *, name: object, persona: object = "") -> dict[str, Any]:
        from llm.character_prompts import parse_character_document

        with _WRITE_LOCK:
            character_id = "character-" + uuid.uuid4().hex
            path = self._path(character_id)
            if path.exists():
                raise ValueError("generated character identity already exists")
            document = {"persona": persona, "names": {"character_id": character_id, "name": name}}
            role = parse_character_document(character_id, document)
            document["persona"] = role.persona
            _atomic_write(path, document)
            return self._record(character_id)

    def update(self, character_id: str, *, name: object, persona: object = "",
               expected_revision: str | None = None, _reason: str = 'before_update') -> dict[str, Any]:
        from llm.character_prompts import parse_character_document

        if character_id == BUILTIN_CHARACTER_ID:
            raise ValueError("Built-in characters are read-only.")
        with _WRITE_LOCK:
            path = self._path(character_id)
            document = read_character_document(path)
            if expected_revision is not None and self._record(character_id, document)['revision'] != expected_revision:
                raise CharacterRevisionConflict('人物卡已被其他窗口修改，请重新读取后再保存')
            if not _editable(document):
                raise ValueError("This character uses advanced fields; edit its TOML file on disk.")
            replacement = {"persona": persona, "names": {"character_id": character_id, "name": name}}
            role = parse_character_document(character_id, replacement)
            replacement["persona"] = role.persona
            current = self._record(character_id, document)
            if (current['name'], current['persona']) == (role.name, role.persona):
                return current
            self._remember_version(character_id, document, _reason)
            _atomic_write(path, replacement)
            return self._record(character_id)
