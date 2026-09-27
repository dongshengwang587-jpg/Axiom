import asyncio
from pathlib import Path

from app.utils.file_rd import FileRD


def test_empty_directory_supports_monitor_unpacking(tmp_path: Path) -> None:
    content, offset = asyncio.run(FileRD().read(tmp_path, 0, is_line=True))
    assert content == {}
    assert offset == 0


def test_directory_preserves_analysis_read_result(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "train.txt").write_text("loss=0.5\n", encoding="utf-8")
    reader = FileRD()
    expected = {str(Path("run") / "train.txt"): "loss=0.5\n"}
    assert asyncio.run(reader.read(tmp_path, 0)) == expected
    assert asyncio.run(reader.read(tmp_path, 0, is_line=True)) == (expected, 0)


def test_line_read_resumes_after_complete_lines(tmp_path: Path) -> None:
    log = tmp_path / "train.txt"
    log.write_bytes(b"first\npartial")
    reader = FileRD()
    lines, offset = asyncio.run(reader.read(log, 0, is_line=True))
    assert lines == ["first"]
    assert isinstance(offset, int)
    assert asyncio.run(reader.read(log, offset, is_line=True)) == ([], offset)

    with log.open("ab") as stream:
        stream.write(b" complete\n")
    lines, next_offset = asyncio.run(reader.read(log, offset, is_line=True))
    assert lines == ["partial complete"]
    assert next_offset > offset
    assert asyncio.run(reader.read(log, next_offset, is_line=True)) == ([], next_offset)
