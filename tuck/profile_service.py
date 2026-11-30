from __future__ import annotations

import logging
import uuid
from dataclasses import replace
from pathlib import Path
from typing import cast

from .bridge_contract import BridgeResult
from .bridge_serialization import profile_ui_dict
from .bridge_validation import normalize_profile_ui_payload
from .desktop_platform import is_linux_desktop
from .models import (
    PROFILE_ID_DISCORD_FREE,
    PROFILE_SCHEMA_VERSION,
    SCALER_LANCZOS,
    NewerProfileFileError,
    Profile,
    default_motionade_profiles,
    export_profiles_json,
    find_profile_by_id,
    import_profiles_json,
    merge_imported_profiles,
    normalize_profile_id,
)
from .motionade.finder import MOST_FOUND
from .motionade.imports import read_settings_file
from .settings import ProfilesUnreadableError, SettingsManager
from .settings_code import read_code

# longer than any name a shortcut or file gives, short enough for the profile menu's rows
MOST_NAME = 200

logger = logging.getLogger(__name__)


class ProfileService:
    def __init__(self, settings: SettingsManager) -> None:
        self._settings = settings

    def _store(self, profiles: list[Profile]) -> BridgeResult | None:
        """saves the new list, or returns why it can't be saved; a refused list is undone"""
        with self._settings.lock:
            self._settings.set_profiles(profiles)
            try:
                self._settings.save()
            except ProfilesUnreadableError as exc:
                return {"ok": False, "error": str(exc)}
        return None

    def list_profiles(self) -> BridgeResult:
        return [
            profile_ui_dict(profile, include_explicit_bitrate=True)
            for profile in self._settings.get_profiles()
        ]

    def import_from_file(self, file_path: str) -> BridgeResult:
        """Adds a file's profiles. A profile that's already here unchanged isn't added again, so
        dropping one file twice gives one profile; `profile_ids` are the file's profiles as they
        are now listed, in the file's order. Errors name the file for someone who dropped it."""
        path = Path(file_path)
        if not path.is_file():
            return {"ok": False, "error": f"{path.name} wasn't found."}
        try:
            imported = import_profiles_json(path)
        except NewerProfileFileError:
            return {
                "ok": False,
                "error": f"{path.name} is from a newer Tuck. Update Tuck to import it.",
            }
        except Exception as exc:
            logger.info("Profile file %s refused: %s", path.name, exc)
            return {"ok": False, "error": f"{path.name} isn't a Tuck profile file."}

        existing = self._settings.get_profiles()
        merged = list(existing)
        profile_ids: list[str | None] = []
        added = 0
        for profile in imported:
            same = next(
                (
                    saved
                    for saved in merged
                    if replace(profile, profile_id=saved.profile_id) == saved
                ),
                None,
            )
            if same is not None:
                profile_ids.append(same.profile_id)
                continue
            merged = merge_imported_profiles(merged, [profile])
            profile_ids.append(profile.profile_id)
            added += 1
        if added and (refused := self._store(merged)):
            return refused
        return {
            "ok": True,
            "count": added,
            "profile_ids": profile_ids,
        }

    def export_to_file(self, file_path: str, profile_id: str) -> BridgeResult:
        profile = find_profile_by_id(self._settings.get_profiles(), profile_id)
        if profile is None:
            return {"ok": False, "error": f"Profile not found: {profile_id}"}

        try:
            export_profiles_json([profile], Path(file_path))
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def create(self, profile: object) -> BridgeResult:
        if not isinstance(profile, dict):
            return {"ok": False, "error": "Expected profile object"}
        try:
            data = normalize_profile_ui_payload(profile)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        data.pop("profile_id", None)
        data["profile_id"] = uuid.uuid4().hex[:12]
        # the editor sends today's fields, so none of the old-format migrations apply
        data["schema_version"] = PROFILE_SCHEMA_VERSION
        if "scaler" not in data:
            data["scaler"] = self._settings.get_setting("default_scaler", SCALER_LANCZOS)

        try:
            validated = Profile.from_dict(data)
        except (ValueError, TypeError) as exc:
            return {"ok": False, "error": str(exc)}

        profiles = self._settings.get_profiles()
        profiles.append(validated)
        if refused := self._store(profiles):
            return refused
        return {"ok": True, "profile_id": validated.profile_id}

    def add_motionade(self, items: object, base_profile_id: str) -> BridgeResult:
        """Motionade profiles made from smoothie recipes and blur configs found on this computer.

        Each keeps the export settings of the Motionade profile in use and takes the file's
        Motionade settings. Every file is read again here: the page only names them.
        """
        if (
            not isinstance(items, list)
            or not 0 < len(items) <= MOST_FOUND
            or not all(
                isinstance(item, dict)
                and set(item) == {"path", "name"}
                and isinstance(item["path"], str)
                and isinstance(item["name"], str)
                and 0 < len(item["name"].strip()) <= MOST_NAME
                for item in items
            )
        ):
            return {"ok": False, "error": "Expected files to import"}
        profiles = self._settings.get_profiles()
        base = find_profile_by_id(profiles, base_profile_id) if base_profile_id else None
        if base is None or not base.is_motionade:
            base = default_motionade_profiles()[0]
        added: list[Profile] = []
        for item in items:
            try:
                imported = read_settings_file(Path(item["path"]))
                data = {
                    **base.to_dict(),
                    "profile_id": uuid.uuid4().hex[:12],
                    "name": item["name"].strip(),
                    "schema_version": PROFILE_SCHEMA_VERSION,
                    "motionade": imported.settings.to_dict(),
                }
                added.append(Profile.from_dict(data))
            except (ValueError, TypeError) as exc:
                return {"ok": False, "error": str(exc)}
        if refused := self._store(profiles + added):
            return refused
        return {"ok": True, "profile_ids": [profile.profile_id for profile in added]}

    def add_from_code(self, text: str, base_profile_id: str) -> BridgeResult:
        """A pasted settings code as a profile of its own.

        A code whose settings equal a profile here selects that profile instead of adding a copy,
        and a name that's taken gets the next free number ("CS2 Montage 2"). A Motionade code
        carries only Motionade's stages, so it keeps the export settings of the Motionade profile
        in use, as found smoothie and blur settings do.
        """
        try:
            shared = read_code(text)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        profiles = self._settings.get_profiles()
        if shared.task == "motionade":
            base = find_profile_by_id(profiles, base_profile_id) if base_profile_id else None
            if base is None or not base.is_motionade:
                base = default_motionade_profiles()[0]
            data = {**base.to_dict(), "motionade": shared.settings}
        else:
            data = dict(shared.settings)
        name = shared.name or "Shared settings"
        data.update(profile_id="shared", name=name, schema_version=PROFILE_SCHEMA_VERSION)
        try:
            candidate = Profile.from_dict(data)
        except (ValueError, TypeError) as exc:
            logger.info("Settings code refused as a profile: %s", exc)
            return {"ok": False, "error": "These settings can't be added as a profile."}

        def settings_of(profile: Profile) -> dict[str, object]:
            found = profile.to_dict()
            for key in ("profile_id", "name", "schema_version"):
                found.pop(key, None)
            return found

        wanted = settings_of(candidate)
        same = next((p for p in profiles if settings_of(p) == wanted), None)
        if same is not None:
            return {
                "ok": True,
                "profile_id": same.profile_id,
                "name": same.name,
                "added": False,
                "task": shared.task,
                "changes": list(shared.changes),
            }
        taken = {p.name.casefold() for p in profiles}
        unique, number = name, 2
        while unique.casefold() in taken:
            unique = f"{name} {number}"
            number += 1
        data.update(profile_id=uuid.uuid4().hex[:12], name=unique)
        added = Profile.from_dict(data)
        if refused := self._store([*profiles, added]):
            return refused
        return {
            "ok": True,
            "profile_id": added.profile_id,
            "name": unique,
            "added": True,
            "task": shared.task,
            "changes": list(shared.changes),
        }

    def duplicate(self, profile_id: str) -> BridgeResult:
        profiles = self._settings.get_profiles()
        found = find_profile_by_id(profiles, profile_id)
        if found is None:
            return {"ok": False, "error": f"Profile not found: {profile_id}"}

        data = found.to_dict()
        data["profile_id"] = uuid.uuid4().hex[:12]
        data["name"] = f"{found.name} (copy)"
        try:
            validated = Profile.from_dict(data)
        except (ValueError, TypeError) as exc:
            return {"ok": False, "error": str(exc)}

        profiles.append(validated)
        if refused := self._store(profiles):
            return refused
        return {"ok": True, "profile_id": validated.profile_id}

    def delete(self, profile_id: str) -> BridgeResult:
        profile_id = normalize_profile_id(profile_id)
        profiles = self._settings.get_profiles()
        found = find_profile_by_id(profiles, profile_id)
        if found is None:
            return {"ok": False, "error": f"Profile not found: {profile_id}"}
        # every task needs a profile to start from; Motionade's are counted on their own
        others = [
            p
            for p in profiles
            if p.is_motionade == found.is_motionade and p.profile_id != profile_id
        ]
        if not others:
            return {"ok": False, "error": "Cannot delete the last profile"}

        remaining = [profile for profile in profiles if profile.profile_id != profile_id]
        with self._settings.lock:
            if self._settings.get_setting("default_profile_id", "") == profile_id:
                self._settings.set_setting("default_profile_id", pick_surviving_default(remaining))
            if refused := self._store(remaining):
                return refused

        try:
            from .sendto import uninstall_profile_shortcut

            uninstall_profile_shortcut(profile_id)
        except Exception as exc:
            logger.warning(
                "Could not remove Send To shortcut for deleted profile %s: %s",
                profile_id,
                exc,
            )
        return {"ok": True}

    def update(self, profile_id: str, profile: object) -> BridgeResult:
        profile_id = normalize_profile_id(profile_id)
        if not isinstance(profile, dict):
            return {"ok": False, "error": "Expected profile object"}

        profiles = self._settings.get_profiles()
        found = find_profile_by_id(profiles, profile_id)
        if found is None:
            return {"ok": False, "error": f"Profile not found: {profile_id}"}

        try:
            data = normalize_profile_ui_payload(profile)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        if "profile_id" in data and (
            not isinstance(data["profile_id"], str)
            or normalize_profile_id(data["profile_id"]) != found.profile_id
        ):
            return {"ok": False, "error": "profile_id cannot be changed"}
        if "schema_version" in data:
            return {"ok": False, "error": "schema_version cannot be changed"}

        data["profile_id"] = found.profile_id
        try:
            validated = Profile.from_dict({**found.to_dict(), **data})
        except (ValueError, TypeError) as exc:
            return {"ok": False, "error": str(exc)}

        for index, existing in enumerate(profiles):
            if existing.profile_id == profile_id:
                profiles[index] = validated
                break

        if refused := self._store(profiles):
            return refused
        if validated.name != found.name or validated.workflow != found.workflow:
            _rename_sendto_shortcut(profile_id, validated)
        return {"ok": True}


def _rename_sendto_shortcut(profile_id: str, profile: Profile) -> None:
    # the profile is already saved, so a shortcut problem is only logged
    if is_linux_desktop():
        return
    try:
        from .sendto import rename_profile_shortcut

        rename_profile_shortcut(profile_id, profile.name, workflow=profile.workflow)
    except Exception as exc:
        logger.warning("Could not rename Send To shortcut for profile %s: %s", profile_id, exc)


def pick_surviving_default(remaining: list[Profile]) -> str:
    desired_order = [PROFILE_ID_DISCORD_FREE, "discord-50mb", "discord-500mb"]
    remaining_ids = {profile.profile_id for profile in remaining}
    for profile_id in desired_order:
        if profile_id in remaining_ids:
            return profile_id
    if remaining:
        return cast(str, remaining[0].profile_id)
    return PROFILE_ID_DISCORD_FREE
