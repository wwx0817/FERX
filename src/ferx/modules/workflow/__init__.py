"""C workflow. Offline simulated claims; not a live connector or database."""

from ferx.modules.workflow.rules import binding_digest
from ferx.modules.workflow.service import WorkflowService

__all__ = ["WorkflowService", "binding_digest"]
