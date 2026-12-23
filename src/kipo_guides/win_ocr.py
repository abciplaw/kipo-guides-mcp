"""Built-in Windows Korean OCR (`Windows.Media.Ocr`) helper for broken-CMap / image PDFs.

Zero external packages required on Windows 10/11 when the Korean language pack is installed.
Renders pages via PyMuPDF and runs parallel PowerShell WinRT OCR batches, caching page text
in `raw_sources/_ocr_cache/<doc_id>.json` so rebuilds are instantaneous.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

PS_OCR_SCRIPT = r"""
param([string]$InputJson, [string]$OutputJson)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] | Out-Null

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$lang = [Windows.Globalization.Language]::new("ko")
$ocr = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if ($null -eq $ocr) {
    throw "Windows Korean OCR engine (ko) is not available."
}

$items = Get-Content -LiteralPath $InputJson -Raw -Encoding UTF8 | ConvertFrom-Json
$results = @()
foreach ($it in $items) {
    $txt = ""
    try {
        $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($it.path)) ([Windows.Storage.StorageFile])
        $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $res = Await ($ocr.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $lines = @()
        foreach ($ln in $res.Lines) { $lines += $ln.Text }
        $txt = ($lines -join "`n")
        $bitmap.Dispose()
        $stream.Dispose()
    } catch {
        $txt = ""
    }
    $results += [PSCustomObject]@{ page = $it.page; text = $txt }
}
$jsonOut = $results | ConvertTo-Json -Depth 4
[System.IO.File]::WriteAllText($OutputJson, $jsonOut, [System.Text.UTF8Encoding]::new($false))
"""


def _run_ps_batch(ps_script_path: Path, batch: list[dict[str, Any]], tmp_dir: Path, idx: int) -> list[dict[str, Any]]:
    in_json = tmp_dir / f"in_{idx}.json"
    out_json = tmp_dir / f"out_{idx}.json"
    in_json.write_text(json.dumps(batch, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ps_script_path),
            "-InputJson",
            str(in_json),
            "-OutputJson",
            str(out_json),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"WinOCR batch {idx} failed: {proc.stderr[:500]}")
    raw = out_json.read_text(encoding="utf-8").strip()
    if not raw:
        return []
    parsed = json.loads(raw)
    if isinstance(parsed, dict):
        return [parsed]
    return parsed


def ocr_pdf_with_cache(
    pdf_path: Path,
    doc_id: str,
    cache_dir: Path,
    dpi: int = 175,
    workers: int = 4,
    sha256: str = "",
) -> list[dict[str, Any]]:
    """OCR every page of a PDF using Windows native Korean OCR, caching results by sha256."""
    import pymupdf

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{doc_id}.json"
    if cache_file.exists():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if not sha256 or cached.get("sha256") == sha256:
            return cached["pages"]

    pages_out: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix=f"kipo_ocr_{doc_id}_") as tmp:
        tmp_dir = Path(tmp)
        ps_path = tmp_dir / "run_ocr.ps1"
        ps_path.write_text(PS_OCR_SCRIPT, encoding="utf-8")

        doc = pymupdf.open(str(pdf_path))
        total = len(doc)
        items: list[dict[str, Any]] = []
        try:
            for pno in range(total):
                pix = doc[pno].get_pixmap(dpi=dpi)
                img_path = tmp_dir / f"p_{pno + 1:04d}.png"
                pix.save(str(img_path))
                items.append({"page": pno + 1, "path": str(img_path)})
        finally:
            doc.close()

        # Partition evenly across workers
        chunk_size = max(1, (len(items) + workers - 1) // workers)
        batches = [items[i : i + chunk_size] for i in range(0, len(items), chunk_size)]
        with ThreadPoolExecutor(max_workers=min(workers, len(batches))) as pool:
            futs = [pool.submit(_run_ps_batch, ps_path, b, tmp_dir, bi) for bi, b in enumerate(batches)]
            for fut in futs:
                pages_out.extend(fut.result())

    pages_out.sort(key=lambda r: int(r["page"]))
    cache_file.write_text(
        json.dumps({"doc_id": doc_id, "sha256": sha256, "total_pages": len(pages_out), "pages": pages_out}, ensure_ascii=False),
        encoding="utf-8",
    )
    return pages_out


def ocr_specific_pages_with_cache(
    pdf_path: Path,
    doc_id: str,
    page_numbers: list[int],
    cache_dir: Path,
    dpi: int = 175,
    workers: int = 4,
    sha256: str = "",
) -> dict[int, str]:
    """OCR only specific 1-indexed broken-CMap pages of a PDF, caching results by sha256."""
    import pymupdf

    targets = sorted({int(p) for p in page_numbers if int(p) >= 1})
    if not targets:
        return {}

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{doc_id}_partial.json"
    existing: dict[int, str] = {}
    if cache_file.exists():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if not sha256 or cached.get("sha256") == sha256:
            existing = {int(k): str(v) for k, v in (cached.get("pages") or {}).items()}

    missing = [p for p in targets if p not in existing]
    if missing:
        with tempfile.TemporaryDirectory(prefix=f"kipo_pocr_{doc_id}_") as tmp:
            tmp_dir = Path(tmp)
            ps_path = tmp_dir / "run_ocr.ps1"
            ps_path.write_text(PS_OCR_SCRIPT, encoding="utf-8")

            doc = pymupdf.open(str(pdf_path))
            items: list[dict[str, Any]] = []
            try:
                for pno in missing:
                    if 1 <= pno <= len(doc):
                        pix = doc[pno - 1].get_pixmap(dpi=dpi)
                        img_path = tmp_dir / f"p_{pno:04d}.png"
                        pix.save(str(img_path))
                        items.append({"page": pno, "path": str(img_path)})
            finally:
                doc.close()

            if items:
                chunk_size = max(1, (len(items) + workers - 1) // workers)
                batches = [items[i : i + chunk_size] for i in range(0, len(items), chunk_size)]
                with ThreadPoolExecutor(max_workers=min(workers, len(batches))) as pool:
                    futs = [pool.submit(_run_ps_batch, ps_path, b, tmp_dir, bi) for bi, b in enumerate(batches)]
                    for fut in futs:
                        for row in fut.result():
                            existing[int(row["page"])] = str(row.get("text", ""))

        cache_file.write_text(
            json.dumps(
                {"doc_id": doc_id, "sha256": sha256, "pages": {str(k): v for k, v in sorted(existing.items())}},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    return {p: existing.get(p, "") for p in targets}
