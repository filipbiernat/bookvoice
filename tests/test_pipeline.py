from __future__ import annotations

from pathlib import Path

import pytest

from bookvoice import cli, pipeline, tts
from bookvoice.audio import ffmetadata, write_concat_list
from bookvoice.epub import parse_epub


def test_ffmetadata_chapters_and_escaping() -> None:
    meta = ffmetadata("A=B; #1", "Doe", [("One", 1.5), ("Two\\Three", 2.25)])
    assert meta.startswith(";FFMETADATA1\ntitle=A\\=B\\; \\#1\n")
    assert "START=0\nEND=1500\ntitle=One\n" in meta
    assert "START=1500\nEND=3750\ntitle=Two\\\\Three\n" in meta


def test_write_concat_list_escapes_quotes(tmp_path: Path) -> None:
    lst = write_concat_list([tmp_path / "it's.mp3"], tmp_path / "list.txt")
    assert lst.read_text(encoding="utf-8").strip().endswith("it'\\''s.mp3'")


def test_default_voice() -> None:
    assert tts.default_voice("pl") == "pl-PL-MarekNeural"
    assert tts.default_voice("en-GB") == "en-US-AndrewNeural"
    assert tts.default_voice("xx") == tts.FALLBACK_VOICE


def test_output_names(sample_epub: Path) -> None:
    book = parse_epub(sample_epub)
    assert pipeline.default_output_dir(book) == Path("Jane Doe - Test Book")
    assert pipeline.chapter_filename(book, book.chapters[2]) == "03 - Chapter 1 - The Orphan.mp3"
    assert pipeline.m4b_filename(book, book.chapters) == "Jane Doe - Test Book.m4b"
    assert pipeline.m4b_filename(book, book.chapters[:1]) == "Jane Doe - Test Book (excerpt).m4b"


def test_build_audiobook_requires_chapter_files(sample_epub: Path, tmp_path: Path) -> None:
    book = parse_epub(sample_epub)
    with pytest.raises(pipeline.MissingChaptersError, match="3 chapter file"):
        pipeline.build_audiobook(book, book.chapters, tmp_path, bitrate="64k")


def test_cli_info(sample_epub: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["info", str(sample_epub)]) == 0
    out = capsys.readouterr().out
    assert "Title:    Test Book" in out
    assert "pl-PL-MarekNeural" in out
    assert "Chapter 1 - The Orphan" in out


def test_cli_reports_errors(tmp_path: Path) -> None:
    assert cli.main(["info", str(tmp_path / "missing.epub")]) == 1


def test_cli_rejects_bad_selection(sample_epub: Path) -> None:
    with pytest.raises(SystemExit):
        cli.main(["convert", str(sample_epub), "--only", "x"])


def test_cli_convert_background(
    sample_epub: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out_dir = tmp_path / "out"
    launched: list[tuple[list[str], dict[str, object]]] = []

    class FakePopen:
        pid = 4242

        def __init__(self, cmd: list[str], **kwargs: object) -> None:
            launched.append((cmd, kwargs))

    monkeypatch.setattr("bookvoice.audio.require_ffmpeg", lambda: None)
    monkeypatch.setattr("bookvoice.cli.subprocess.Popen", FakePopen)

    rc = cli.main(["convert", str(sample_epub), "-o", str(out_dir), "--background", "--only", "1"])
    assert rc == 0
    assert len(launched) == 1
    cmd, kwargs = launched[0]
    assert cmd[:3] == [cli.sys.executable, "-m", "bookvoice"]
    assert "--background" not in cmd
    assert "--only" in cmd
    assert kwargs["env"]["PYTHONIOENCODING"] == "utf-8"  # type: ignore[index]
    assert kwargs["env"]["PYTHONUNBUFFERED"] == "1"  # type: ignore[index]
    assert (out_dir / "bookvoice.log").exists()
    out = capsys.readouterr().out
    assert "PID 4242" in out
    assert "bookvoice.log" in out


def test_tts_synthesize_times_out_and_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    calls = 0

    class HangingOnce:
        def __init__(self, _text: str, _voice: str, rate: str = "+0%") -> None:
            pass

        async def save(self, path: str) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                await asyncio.Event().wait()
            Path(path).write_bytes(b"mp3data")

    async def fast_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr("bookvoice.tts.edge_tts.Communicate", HangingOnce)
    monkeypatch.setattr("bookvoice.tts.asyncio.sleep", fast_sleep)

    dst = tmp_path / "chunk.mp3"
    asyncio.run(tts.synthesize("hello", dst, voice="pl-PL-MarekNeural", attempts=2, timeout=0.05))
    assert calls == 2
    assert dst.read_bytes() == b"mp3data"


def test_render_chapter_skips_spoken_title_when_unannounced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from bookvoice.epub import Book, Chapter

    chapter = Chapter(
        index=1,
        title="Wprowadzenie",
        paragraphs=("Tom Clancy", "Dla Wandy"),
        announce_title=False,
    )
    book = Book(title="Czas patriotów", author="Tom Clancy", language="pl", chapters=(chapter,))
    synthesised: list[str] = []

    async def fake_synthesize_all(jobs, **_kwargs):
        for text, dst in jobs:
            synthesised.append(text)
            dst.write_bytes(b"mp3")

    def fake_make_silence(dst: Path, _seconds: float) -> Path:
        dst.write_bytes(b"silence")
        return dst

    def fake_concat_mp3(_files, dst: Path, **_kwargs) -> None:
        dst.write_bytes(b"final")

    monkeypatch.setattr("bookvoice.pipeline.synthesize_all", fake_synthesize_all)
    monkeypatch.setattr("bookvoice.pipeline.audio.make_silence", fake_make_silence)
    monkeypatch.setattr("bookvoice.pipeline.audio.concat_mp3", fake_concat_mp3)
    monkeypatch.setattr("bookvoice.pipeline.tag_mp3", lambda *_a, **_kw: None)

    out_dir = tmp_path / "out"
    work_dir = out_dir / ".work"
    work_dir.mkdir(parents=True)
    opts = pipeline.ConvertOptions(voice="pl-PL-MarekNeural")

    dst = asyncio.run(pipeline.render_chapter(book, chapter, out_dir, work_dir, opts))
    assert dst.name == "01 - Wprowadzenie.mp3"
    assert synthesised == ["Tom Clancy\nDla Wandy"]


def test_render_chapter_inserts_long_pause_at_scene_breaks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from bookvoice.epub import Book, Chapter
    from bookvoice.text import SCENE_BREAK

    chapter = Chapter(
        index=1,
        title="Rozdział 1",
        paragraphs=("Kraków, noc.", "Deszcz.", SCENE_BREAK, "Moskwa, rano."),
    )
    book = Book(title="T", author="A", language="pl", chapters=(chapter,))
    synthesised: list[str] = []
    sequence: list[str] = []
    silences: dict[str, float] = {}

    async def fake_synthesize_all(jobs, **_kwargs):
        for text, dst in jobs:
            synthesised.append(text)
            dst.write_bytes(b"mp3")

    def fake_make_silence(dst: Path, seconds: float) -> Path:
        silences[dst.name] = seconds
        return dst

    def fake_concat_mp3(files, dst: Path, **_kwargs) -> None:
        sequence.extend(f.name for f in files)
        dst.write_bytes(b"final")

    monkeypatch.setattr("bookvoice.pipeline.synthesize_all", fake_synthesize_all)
    monkeypatch.setattr("bookvoice.pipeline.audio.make_silence", fake_make_silence)
    monkeypatch.setattr("bookvoice.pipeline.audio.concat_mp3", fake_concat_mp3)
    monkeypatch.setattr("bookvoice.pipeline.tag_mp3", lambda *_a, **_kw: None)

    out_dir = tmp_path / "out"
    work_dir = out_dir / ".work"
    work_dir.mkdir(parents=True)
    opts = pipeline.ConvertOptions(voice="pl-PL-MarekNeural", pause_scene_break=2.5)

    asyncio.run(pipeline.render_chapter(book, chapter, out_dir, work_dir, opts))
    # Scenes never share a TTS chunk, even when they would fit together.
    assert synthesised == ["Rozdział pierwszy.", "Kraków, noc.\nDeszcz.", "Moskwa, rano."]
    assert sequence == [
        "0000.mp3",
        "pause_title.mp3",
        "0001.mp3",
        "pause_scene_2.5.mp3",
        "0002.mp3",
        "pause_end.mp3",
    ]
    assert silences["pause_scene_2.5.mp3"] == 2.5


def test_cli_scene_pause_validation(sample_epub: Path) -> None:
    with pytest.raises(SystemExit):
        cli.main(["convert", str(sample_epub), "--scene-pause", "-1"])
    args = cli.build_parser().parse_args(["convert", str(sample_epub), "--scene-pause", "3"])
    assert args.scene_pause == 3.0
