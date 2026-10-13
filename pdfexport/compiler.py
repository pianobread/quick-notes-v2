"""Run Typst to turn the generated project into PDF bytes.

Two back ends, tried in order:

1. The ``typst`` Python package (``pip install typst``) -- the Typst compiler
   as a library, with its own fonts embedded. Nothing to install on the
   user's PATH, which is what makes it suitable for a packaged desktop app.
2. A ``typst`` command-line executable, as proven by the original prototype
   (``QUICK_NOTES_TYPST`` overrides where it is looked for).
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional, Sequence

logger = logging.getLogger(__name__)

_CLI_ENV_OVERRIDE = "QUICK_NOTES_TYPST"
_CLI_TIMEOUT_SECONDS = 120


class PdfExportError(RuntimeError):
    """The PDF could not be produced (message is safe to show the user)."""


class TypstUnavailableError(PdfExportError):
    """Neither the ``typst`` package nor a ``typst`` executable was found."""


def _import_typst():
    try:
        import typst  # type: ignore

        return typst
    except ImportError:
        return None


def _find_cli() -> Optional[str]:
    override = os.environ.get(_CLI_ENV_OVERRIDE)
    if override and Path(override).is_file():
        return override
    return shutil.which("typst")


def is_available() -> bool:
    """Whether some Typst back end can be used right now."""
    return _import_typst() is not None or _find_cli() is not None


def bundled_font_dirs() -> list[str]:
    """Extra font folders shipped with the app (``resources/fonts``), if any,
    so exported PDFs can look the same on machines without those fonts."""
    root = Path(__file__).resolve().parent.parent / "resources" / "fonts"
    return [str(root)] if root.is_dir() else []


def compile_to_pdf(
    project_dir: Path,
    main_file: str = "main.typ",
    *,
    font_paths: Sequence[str] = (),
) -> bytes:
    """Compile ``project_dir/main_file`` and return the PDF bytes.

    ``project_dir`` is also Typst's root, so the document can only read the
    files that were written into it.
    """
    project_dir = Path(project_dir)
    main_path = project_dir / main_file
    fonts = [*bundled_font_dirs(), *font_paths]

    typst = _import_typst()
    if typst is not None:
        try:
            result = typst.compile(
                str(main_path),
                root=str(project_dir),
                font_paths=fonts,
                format="pdf",
            )
        except Exception as exc:  # typst.TypstError and anything else it raises
            logger.exception("Typst failed to compile the note")
            raise PdfExportError(f"Typst could not build the PDF:\n{exc}") from exc
        if not isinstance(result, (bytes, bytearray)) or not result.startswith(b"%PDF"):
            raise PdfExportError("Typst did not produce a PDF.")
        return bytes(result)

    cli = _find_cli()
    if cli is None:
        raise TypstUnavailableError(
            "PDF export needs the Typst compiler. Install it with:\n\n"
            "    pip install typst\n\n"
            "(or put the typst command-line tool on your PATH), then try again."
        )

    output_path = project_dir / "output.pdf"
    command = [cli, "compile", "--root", str(project_dir)]
    for font in fonts:
        command += ["--font-path", font]
    command += [str(main_path), str(output_path)]

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=_CLI_TIMEOUT_SECONDS,
            creationflags=creationflags,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PdfExportError(f"Could not run Typst: {exc}") from exc
    if proc.returncode != 0:
        logger.error("typst CLI failed: %s", proc.stderr)
        raise PdfExportError(f"Typst could not build the PDF:\n{proc.stderr.strip()}")
    try:
        return output_path.read_bytes()
    except OSError as exc:
        raise PdfExportError(f"Typst did not produce a PDF: {exc}") from exc
