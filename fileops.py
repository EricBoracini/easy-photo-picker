"""Copy, move, and recycle photo files."""

from dataclasses import replace
import os
from pathlib import Path
import shutil
import stat

from backend import Photo, Store


def _check_source(source: Path, original: os.stat_result) -> None:
    current = source.lstat()
    if (
        not os.path.samestat(original, current)
        or original.st_size != current.st_size
        or original.st_mtime_ns != current.st_mtime_ns
    ):
        raise OSError(f"Source changed during transfer: {source}")


def _check_target(target: Path, created: os.stat_result) -> None:
    if not os.path.samestat(created, target.lstat()):
        raise OSError(f"Destination changed during transfer: {target}")


def _remove_failed_copy(target: Path, created: os.stat_result) -> None:
    try:
        _check_target(target, created)
        try:
            target.unlink()
        except PermissionError:
            if os.name != "nt" or target.stat().st_mode & stat.S_IWRITE:
                raise
            # copystat may have copied the Windows read-only attribute.
            target.chmod(stat.S_IWRITE)
            target.unlink()
    except FileNotFoundError:
        pass


def transfer_photo(photo: Photo, destination: str, move: bool, store: Store) -> str:
    """Copy into an existing folder and persist the photo's annotations there.

    A move removes the source after the destination is synced and annotated.
    If source removal fails, the completed, annotated copy remains available.
    """
    source = Path(photo.path).absolute()
    folder = Path(destination).resolve(strict=True)
    if not folder.is_dir():
        raise NotADirectoryError(folder)
    if source.parent.samefile(folder):
        raise ValueError("Destination is the source folder")

    original = source.lstat()
    if not stat.S_ISREG(original.st_mode):
        raise ValueError(f"Source must be a regular file: {source}")

    target = folder / source.name
    created = None
    try:
        with source.open("rb") as input_file:
            if not os.path.samestat(original, os.fstat(input_file.fileno())):
                raise OSError(f"Source changed before transfer: {source}")
            with target.open("xb") as output_file:
                created = os.fstat(output_file.fileno())
                shutil.copyfileobj(input_file, output_file)
                output_file.flush()
                _check_source(source, original)
                _check_target(target, created)
                shutil.copystat(source, target, follow_symlinks=False)
                os.fsync(output_file.fileno())
        _check_target(target, created)
        store.save(replace(photo, path=str(target)))
        store.set_hidden(target, False)
    except BaseException as exc:
        if created is not None:
            try:
                _remove_failed_copy(target, created)
            except OSError as cleanup_error:
                exc.add_note(f"Could not clean up destination {target}: {cleanup_error}")
        raise

    if move:
        _check_source(source, original)
        _check_target(target, created)
        source.unlink()
    return str(target)


# pywin32 312 does not expose these Windows 8+ operation flags in shellcon.
_FOFX_RECYCLEONDELETE = 0x00080000
_FOFX_ADDUNDORECORD = 0x20000000


class _RecycleSink:
    # DeleteItem takes a per-item sink. Only delete callbacks are dispatched to it.
    _public_methods_ = ["PreDeleteItem", "PostDeleteItem"]

    def __init__(self, recycle_flag, com_exception):
        self.recycle_flag = recycle_flag
        self.com_exception = com_exception
        self.approved = False
        self.recycled = False
        self.failure = None

    def _reject(self, message, hresult=-2147467259):  # E_FAIL
        if self.failure is None:
            self.failure = message
        raise self.com_exception(desc=self.failure, scode=hresult)

    def PreDeleteItem(self, flags, item):
        if not flags & self.recycle_flag:
            self._reject("Windows cannot recycle this file")
        self.approved = True

    def PostDeleteItem(self, flags, item, hr_delete, newly_created):
        if hr_delete & 0x80000000:
            signed_hresult = (hr_delete & 0xFFFFFFFF) - 0x100000000
            self._reject(f"Windows recycle operation failed (0x{hr_delete & 0xFFFFFFFF:08X})",
                         signed_hresult)
        if not self.approved or newly_created is None:
            self._reject("Windows did not report a Recycle Bin item")
        self.recycled = True


def _recycle_windows(path, pythoncom, shell, shellcon, policy, com_exception):
    sink = _RecycleSink(shellcon.TSF_DELETE_RECYCLE_IF_POSSIBLE, com_exception)
    operation = pythoncom.CoCreateInstance(
        shell.CLSID_FileOperation, None, pythoncom.CLSCTX_INPROC_SERVER,
        shell.IID_IFileOperation,
    )
    operation.SetOperationFlags(
        _FOFX_RECYCLEONDELETE | _FOFX_ADDUNDORECORD | shellcon.FOFX_EARLYFAILURE
        | shellcon.FOF_SILENT | shellcon.FOF_NOERRORUI | shellcon.FOF_NOCONFIRMATION
    )
    item = shell.SHCreateItemFromParsingName(path, None, shell.IID_IShellItem)
    sink._com_interfaces_ = [shell.IID_IFileOperationProgressSink]
    wrapped_sink = pythoncom.WrapObject(policy(sink), shell.IID_IFileOperationProgressSink)
    try:
        operation.DeleteItem(item, wrapped_sink)
        result = operation.PerformOperations()
        aborted = operation.GetAnyOperationsAborted()
    except pythoncom.com_error as exc:
        raise OSError(f"{sink.failure or exc.strerror}: {path}") from exc
    if sink.failure or result or aborted or not sink.recycled:
        raise OSError(f"{sink.failure or 'Windows did not confirm recycling'}: {path}")


def send2trash(path: str) -> None:
    """Invoke Windows IFileOperation with a recycle-only progress sink."""
    if os.name != "nt":
        raise OSError("Windows Recycle Bin is unavailable")
    try:
        import pythoncom
        from win32com.server.exception import COMException
        from win32com.server.policy import DesignatedWrapPolicy
        from win32com.shell import shell, shellcon
    except ImportError as exc:
        raise OSError("Windows recycling requires pywin32") from exc

    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise ValueError(f"Only regular photo files can be recycled: {path}")
    try:
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
        try:
            _recycle_windows(path, pythoncom, shell, shellcon, DesignatedWrapPolicy, COMException)
        finally:
            pythoncom.CoUninitialize()
    except pythoncom.com_error as exc:
        raise OSError(f"Windows recycling failed for {path}: {exc.strerror}") from exc


def send_to_trash(path: str | Path) -> None:
    """Recycle a photo through Windows and propagate unconfirmed operations."""
    send2trash(os.path.abspath(path))
