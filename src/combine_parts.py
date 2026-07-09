import argparse
import json
import wave
from pathlib import Path


VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}


def duration_seconds(wav_path: Path) -> float:
    with wave.open(str(wav_path), "rb") as wav_file:
        return wav_file.getnframes() / float(wav_file.getframerate())


def timestamp_srt(seconds: float) -> str:
    milliseconds = max(0, int(round(float(seconds) * 1000)))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"


def timestamp_vtt(seconds: float) -> str:
    return timestamp_srt(seconds).replace(",", ".")


def safe_stem(path: Path) -> str:
    return "".join(char if char.isalnum() or char in "._-" else "_" for char in path.stem)


def text_of(item: dict) -> str:
    return (item.get("segment") or item.get("word") or item.get("text") or "").strip()


def part_info(value: str) -> tuple[str, str | None]:
    path = Path(value)
    if path.suffix.lower() in VIDEO_SUFFIXES:
        return safe_stem(path), path.name
    return path.stem if path.suffix else value, None


def shifted_items(items: list[dict], offset: float, source: str) -> list[dict]:
    shifted = []
    for item in items:
        clean = {key: value for key, value in item.items() if key not in {"start_offset", "end_offset"}}
        if isinstance(clean.get("start"), (int, float)):
            clean["start"] = float(clean["start"]) + offset
        if isinstance(clean.get("end"), (int, float)):
            clean["end"] = float(clean["end"]) + offset
        clean["source"] = source
        shifted.append(clean)
    return shifted


def write_srt(segments: list[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8") as file:
        for index, segment in enumerate(segments, start=1):
            file.write(f"{index}\n")
            file.write(f"{timestamp_srt(segment['start'])} --> {timestamp_srt(segment['end'])}\n")
            file.write(f"{text_of(segment)}\n\n")


def write_vtt(segments: list[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8") as file:
        file.write("WEBVTT\n\n")
        for segment in segments:
            file.write(f"{timestamp_vtt(segment['start'])} --> {timestamp_vtt(segment['end'])}\n")
            file.write(f"{text_of(segment)}\n\n")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Combine per-file transcript outputs into one timeline.")
    parser.add_argument("parts", nargs="+", help="Input media paths or output stems, in timeline order.")
    parser.add_argument("--output-dir", default="outputs", help="Directory containing transcript outputs.")
    parser.add_argument("--audio-dir", default="audio", help="Directory containing extracted WAV files.")
    parser.add_argument("--output-stem", default="stream_combined", help="Stem for combined output files.")
    parser.add_argument("--title", default="Combined transcript", help="Title stored in the media map.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    outputs = Path(args.output_dir)
    audio = Path(args.audio_dir)
    outputs.mkdir(parents=True, exist_ok=True)

    combined_segments = []
    combined_words = []
    transcript_sections = []
    media_parts = []
    offset = 0.0

    for index, value in enumerate(args.parts, start=1):
        stem, filename = part_info(value)
        segments_path = outputs / f"{stem}.segments.json"
        words_path = outputs / f"{stem}.words.json"
        text_path = outputs / f"{stem}.txt"
        wav_path = audio / f"{stem}.16k-mono.wav"

        if not segments_path.is_file() or not words_path.is_file() or not text_path.is_file():
            raise FileNotFoundError(f"Missing transcript outputs for {stem} in {outputs}")
        if not wav_path.is_file():
            raise FileNotFoundError(f"Missing extracted WAV for {stem}: {wav_path}")

        duration = duration_seconds(wav_path)
        segments = json.loads(segments_path.read_text(encoding="utf-8"))
        words = json.loads(words_path.read_text(encoding="utf-8"))
        text = text_path.read_text(encoding="utf-8").strip()

        combined_segments.extend(shifted_items(segments, offset, stem))
        combined_words.extend(shifted_items(words, offset, stem))
        transcript_sections.append(f"## {stem}\n\n{text}")
        media_parts.append(
            {
                "id": stem,
                "label": f"Part {index}",
                "filename": filename or f"{stem}.mp4",
                "offset": offset,
                "duration": duration,
            }
        )
        offset += duration

    (outputs / f"{args.output_stem}.segments.json").write_text(
        json.dumps(combined_segments, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (outputs / f"{args.output_stem}.words.json").write_text(
        json.dumps(combined_words, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (outputs / f"{args.output_stem}.txt").write_text("\n\n".join(transcript_sections) + "\n", encoding="utf-8")
    (outputs / f"{args.output_stem}.media.json").write_text(
        json.dumps(
            {
                "id": args.output_stem,
                "title": args.title,
                "parts": media_parts,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    with (outputs / f"{args.output_stem}.md").open("w", encoding="utf-8") as file:
        file.write("# Combined Transcript\n\n")
        for segment in combined_segments:
            file.write(f"- [{timestamp_vtt(segment['start'])}] {text_of(segment)}\n")
        file.write("\n")
        file.write("\n\n".join(transcript_sections))
        file.write("\n")

    write_srt(combined_segments, outputs / f"{args.output_stem}.srt")
    write_vtt(combined_segments, outputs / f"{args.output_stem}.vtt")
    print(f"Wrote combined outputs to {outputs}")


if __name__ == "__main__":
    main()
