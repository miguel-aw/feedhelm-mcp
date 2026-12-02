"""Write-tool plumbing: the production builder and the shared result shape.

`build_write_specs` collects the real write tools (publishing, engagement,
scheduling and the comment inbox).
The registry then applies the capability gate and label rules to them because they enter through
the same `extra=` hook as everything else. Without a guard there are no write tools at all.
"""

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.publish.deps import PublishDeps
from feedhelm_mcp.publish.file_ports import FilePorts
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.tools.collaboration_writes import collaboration_write_specs
from feedhelm_mcp.tools.comment_inbox import InboxDeps, inbox_read_specs, inbox_write_specs
from feedhelm_mcp.tools.comment_writes import comment_write_specs
from feedhelm_mcp.tools.dm_writes import dm_write_specs
from feedhelm_mcp.tools.publish import publish_specs
from feedhelm_mcp.tools.publish_file import publish_file_specs
from feedhelm_mcp.tools.publish_image_file import publish_image_file_specs
from feedhelm_mcp.tools.publish_story import publish_story_file_specs, publish_story_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.schedule import schedule_specs
from feedhelm_mcp.tools.schedule_list import schedule_list_specs
from feedhelm_mcp.tools.schedule_manage import schedule_manage_specs
from feedhelm_mcp.tools.schedule_run import ScheduleDeps
from feedhelm_mcp.tools.spec import ToolSpec
from feedhelm_mcp.tools.undo import undo_specs
from feedhelm_mcp.tools.write_result import WriteResult, to_write_result

__all__ = ["WriteResult", "build_write_specs", "to_write_result"]


def build_write_specs(
    rt: ReadRuntime,
    guard: GuardPort | None,
    settings: Settings,
    *,
    publish_deps: PublishDeps | None = None,
    file_ports: FilePorts | None = None,
    schedule_deps: ScheduleDeps | None = None,
    autoreply_deps: InboxDeps | None = None,
) -> list[ToolSpec]:
    specs: list[ToolSpec] = []
    if schedule_deps is not None:
        specs.extend(schedule_list_specs(rt, settings, schedule_deps))  # local reads: no guard needed
    if autoreply_deps is not None:
        specs.extend(inbox_read_specs(rt, autoreply_deps))  # local reads: no guard needed
    if guard is not None:
        if autoreply_deps is not None:
            specs.extend(inbox_write_specs(rt, guard, autoreply_deps))
        specs.extend(undo_specs(rt, guard, settings))
        specs.extend(comment_write_specs(rt, guard, settings))
        specs.extend(dm_write_specs(rt, guard, settings))
        specs.extend(collaboration_write_specs(rt, guard, settings))
    if guard is not None and publish_deps is not None:
        specs.extend(publish_specs(rt, guard, settings, publish_deps))
        specs.extend(publish_story_specs(rt, guard, settings, publish_deps))
        if file_ports is not None:
            specs.extend(publish_file_specs(rt, guard, settings, publish_deps, file_ports))
            specs.extend(publish_image_file_specs(rt, guard, settings, publish_deps, file_ports))
            specs.extend(publish_story_file_specs(rt, guard, settings, publish_deps, file_ports))
        if schedule_deps is not None:
            specs.extend(schedule_specs(rt, guard, settings, publish_deps, schedule_deps, file_ports))
            specs.extend(schedule_manage_specs(rt, guard, settings, publish_deps, schedule_deps))
    return specs
