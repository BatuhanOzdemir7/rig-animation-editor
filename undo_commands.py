"""Undo commands shared by the editor contexts."""
from __future__ import annotations
import copy
import time
from PyQt6.QtGui import QUndoCommand

class SnapshotCommand(QUndoCommand):
    """QUndoCommand adapter for immutable before/after state snapshots."""
    COMMAND_ID = 0x435554

    def __init__(self, owner: "MainWindow", text: str, apply, before, after,
                 merge_key: str = ""):
        super().__init__(text)
        self.owner = owner
        self.apply_state = apply
        self.before = copy.deepcopy(before)
        self.after = copy.deepcopy(after)
        self.merge_key = str(merge_key or "")
        self.created_at = time.monotonic()

    def id(self) -> int:
        return self.COMMAND_ID if self.merge_key else -1

    def mergeWith(self, other: QUndoCommand) -> bool:
        if not isinstance(other, SnapshotCommand) or not self.merge_key:
            return False
        now = time.monotonic()
        if (self.merge_key != other.merge_key or now-self.created_at > .6
                or now-other.created_at > .6):
            return False
        self.after = copy.deepcopy(other.after)
        self.created_at = now
        return True

    def _apply(self, state) -> None:
        self.owner._applying_undo = True
        try:
            self.apply_state(copy.deepcopy(state))
        finally:
            self.owner._applying_undo = False

    def undo(self) -> None:
        self._apply(self.before)

    def redo(self) -> None:
        self._apply(self.after)


class CharacterContextCommand(QUndoCommand):
    """Undoable workshop character switch; keeps object identity for earlier edits."""
    def __init__(self, workshop: "CharacterWorkshop", text: str, before, after):
        super().__init__(text)
        self.workshop = workshop
        self.before = before
        self.after = after

    def _apply(self, state) -> None:
        owner = self.workshop.main_window
        if owner: owner._applying_undo = True
        try:
            self.workshop._set_character_context(*state)
        finally:
            if owner: owner._applying_undo = False

    def undo(self) -> None:
        self._apply(self.before)

    def redo(self) -> None:
        self._apply(self.after)


class EpisodeSnapshotCommand(QUndoCommand):
    """Apply a before/after snapshot for one episode scene."""

    COMMAND_ID = 0x455053

    def __init__(self, text: str, apply, before, after, merge_key: str = ""):
        super().__init__(text)
        self.apply_state = apply
        self.before = copy.deepcopy(before)
        self.after = copy.deepcopy(after)
        self.merge_key = str(merge_key or "")
        self.created_at = time.monotonic()
        self.first_redo = True

    def id(self) -> int:
        return self.COMMAND_ID if self.merge_key else -1

    def mergeWith(self, other: QUndoCommand) -> bool:
        if not isinstance(other, EpisodeSnapshotCommand) or not self.merge_key:
            return False
        now = time.monotonic()
        if self.merge_key != other.merge_key or now - self.created_at > .6:
            return False
        self.after = copy.deepcopy(other.after)
        self.created_at = now
        return True

    def _apply(self, state) -> None:
        self.apply_state(copy.deepcopy(state))

    def undo(self) -> None:
        self._apply(self.before)

    def redo(self) -> None:
        if self.first_redo:
            self.first_redo = False
            return
        self._apply(self.after)


