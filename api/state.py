from __future__ import annotations

import threading
from dataclasses import dataclass

from orchestrator.orchestrator import ApprovalGate


@dataclass
class CurrentRun:
    status: str = "idle"
    session_id: str | None = None
    project_root: str | None = None
    cancel_event: threading.Event | None = None
    approval_gate: ApprovalGate | None = None
    pending_permission: dict | None = None

    def is_running(self) -> bool:
        return self.status == "running"

    def reset(self) -> None:
        self.status = "idle"
        self.session_id = None
        self.project_root = None
        self.cancel_event = None
        self.approval_gate = None
        self.pending_permission = None

    def begin(
        self,
        session_id: str,
        project_root: str,
        cancel_event: threading.Event,
        approval_gate: ApprovalGate,
    ) -> None:
        self.status = "running"
        self.session_id = session_id
        self.project_root = project_root
        self.cancel_event = cancel_event
        self.approval_gate = approval_gate
        self.pending_permission = None

    def finish(self, status: str) -> None:
        self.status = status
        self.cancel_event = None
        self.approval_gate = None
        self.pending_permission = None

    def to_status_dict(self) -> dict:
        return {
            "status": self.status,
            "session_id": self.session_id,
            "project_root": self.project_root,
        }
