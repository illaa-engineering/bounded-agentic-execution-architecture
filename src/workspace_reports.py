import os
import re
import stat
from functools import partial
from secrets import token_hex

from src.bounded_agent import PreparedInvocation, ToolRegistry


class WorkspaceReports:
    """Create reports once in a trusted, dedicated Linux workspace directory."""

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self._root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        metadata = os.fstat(self._root_fd)
        self._identity = f"{metadata.st_dev}:{metadata.st_ino}"

    def __enter__(self) -> "WorkspaceReports":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def close(self) -> None:
        if self._root_fd is not None:
            os.close(self._root_fd)
            self._root_fd = None

    def register(self, tools: ToolRegistry, name: str = "write_workspace_report") -> None:
        tools.register_approval_tool(name, self.prepare, validate_result=self._receipt_verified)

    @staticmethod
    def _receipt_verified(output: object) -> bool:
        return (
            isinstance(output, dict)
            and isinstance(output.get("report"), str)
            and bool(output["report"])
            and output.get("outcome") in ("created", "reconciled")
        )

    def prepare(self, report_id: str, content: str) -> PreparedInvocation:
        if not isinstance(report_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", report_id):
            raise ValueError("Report ID must be a single workspace identifier.")
        if not isinstance(content, str):
            raise ValueError("Report content must be text.")
        name = f"{report_id}.txt"
        data = content.encode("utf-8")
        return PreparedInvocation(f"{self._identity}/{name}", partial(self._publish, name, data))

    @staticmethod
    def _reconcile(directory: int, name: str, data: bytes) -> bool:
        try:
            descriptor = os.open(
                name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=directory,
            )
        except FileNotFoundError:
            return False

        with os.fdopen(descriptor, "rb") as report:
            if not stat.S_ISREG(os.fstat(report.fileno()).st_mode):
                raise ValueError("The receiving record is not a regular report.")
            if report.read(len(data) + 1) != data:
                raise ValueError("This report ID already has different content.")
            os.fsync(report.fileno())
        os.fsync(directory)
        return True

    def _publish(self, name: str, data: bytes) -> dict[str, str]:
        directory = self._root_fd
        if directory is None:
            raise ValueError("Report workspace is closed.")
        if self._reconcile(directory, name, data):
            return {"report": name, "outcome": "reconciled"}

        temporary = f".report-{token_hex(16)}"
        descriptor = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory,
        )
        try:
            with os.fdopen(descriptor, "wb") as report:
                report.write(data)
                report.flush()
                os.fsync(report.fileno())

            try:
                os.link(
                    temporary,
                    name,
                    src_dir_fd=directory,
                    dst_dir_fd=directory,
                    follow_symlinks=False,
                )
            except FileExistsError:
                if self._reconcile(directory, name, data):
                    return {"report": name, "outcome": "reconciled"}
                raise ValueError("The receiving record changed during publication.")
        finally:
            os.unlink(temporary, dir_fd=directory)

        os.fsync(directory)
        return {"report": name, "outcome": "created"}
