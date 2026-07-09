import argparse
import json
import os
import subprocess
import wave
from pathlib import Path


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


def extract_wav(source: Path, audio_dir: Path, force: bool) -> Path:
    import imageio_ffmpeg

    audio_dir.mkdir(parents=True, exist_ok=True)
    wav_path = audio_dir / f"{safe_stem(source)}.16k-mono.wav"
    if wav_path.exists() and not force:
        print(f"Using existing WAV: {wav_path}")
        return wav_path

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [
        ffmpeg,
        "-y",
        "-i",
        str(source),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(wav_path),
    ]
    print(f"Extracting 16 kHz mono WAV: {source}")
    subprocess.run(command, check=True)
    return wav_path


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as wav_file:
        frames = wav_file.getnframes()
        rate = wav_file.getframerate()
    return frames / float(rate)


def split_wav(wav_path: Path, chunk_seconds: int, force: bool) -> list[tuple[Path, float]]:
    duration = wav_duration(wav_path)
    if duration <= chunk_seconds:
        return [(wav_path, 0.0)]

    chunk_dir = wav_path.with_suffix("")
    chunk_dir.mkdir(parents=True, exist_ok=True)
    chunks = []
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    for index, start in enumerate(range(0, int(duration), chunk_seconds), start=1):
        chunk_path = chunk_dir / f"chunk-{index:04d}.wav"
        if force or not chunk_path.exists():
            command = [
                ffmpeg,
                "-y",
                "-ss",
                str(start),
                "-t",
                str(chunk_seconds),
                "-i",
                str(wav_path),
                "-c",
                "copy",
                str(chunk_path),
            ]
            print(f"Creating chunk {index:04d} at {timestamp_vtt(start)}", flush=True)
            subprocess.run(command, check=True)
        chunks.append((chunk_path, float(start)))
    return chunks


def value_from(item, key: str, default=None):
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def serializable(item):
    if isinstance(item, dict):
        return {key: serializable(value) for key, value in item.items()}
    if isinstance(item, list):
        return [serializable(value) for value in item]
    if hasattr(item, "item"):
        return item.item()
    return item


def shifted_timestamp(item, offset: float):
    item = serializable(item)
    if not isinstance(item, dict):
        return item
    shifted = dict(item)
    for key in ("start", "end", "start_offset", "end_offset"):
        if key in shifted and isinstance(shifted[key], (int, float)):
            shifted[key] = float(shifted[key]) + offset
    return shifted


def write_srt(segments, path: Path) -> None:
    with path.open("w", encoding="utf-8") as file:
        for index, segment in enumerate(segments, start=1):
            start = value_from(segment, "start", 0)
            end = value_from(segment, "end", start)
            text = value_from(segment, "segment", value_from(segment, "text", "")).strip()
            file.write(f"{index}\n")
            file.write(f"{timestamp_srt(start)} --> {timestamp_srt(end)}\n")
            file.write(f"{text}\n\n")


def write_vtt(segments, path: Path) -> None:
    with path.open("w", encoding="utf-8") as file:
        file.write("WEBVTT\n\n")
        for segment in segments:
            start = value_from(segment, "start", 0)
            end = value_from(segment, "end", start)
            text = value_from(segment, "segment", value_from(segment, "text", "")).strip()
            file.write(f"{timestamp_vtt(start)} --> {timestamp_vtt(end)}\n")
            file.write(f"{text}\n\n")


def write_markdown(segments, transcript: str, path: Path) -> None:
    with path.open("w", encoding="utf-8") as file:
        file.write("# Transcript\n\n")
        for segment in segments:
            start = value_from(segment, "start", 0)
            text = value_from(segment, "segment", value_from(segment, "text", "")).strip()
            file.write(f"- [{timestamp_vtt(start)}] {text}\n")
        file.write("\n## Full Text\n\n")
        file.write(transcript.strip())
        file.write("\n")


def write_outputs(output_dir: Path, stem: str, transcript: str, segments, words, chars, chunk_results) -> None:
    (output_dir / f"{stem}.txt").write_text(transcript.strip() + "\n", encoding="utf-8")
    (output_dir / f"{stem}.segments.json").write_text(
        json.dumps(segments, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (output_dir / f"{stem}.words.json").write_text(
        json.dumps(words, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (output_dir / f"{stem}.chars.json").write_text(
        json.dumps(chars, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (output_dir / f"{stem}.chunks.json").write_text(
        json.dumps(chunk_results, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    write_srt(segments, output_dir / f"{stem}.srt")
    write_vtt(segments, output_dir / f"{stem}.vtt")
    write_markdown(segments, transcript, output_dir / f"{stem}.md")


def cache_path(output_dir: Path, stem: str, chunk_path: Path) -> Path:
    cache_dir = output_dir / f"{stem}.chunk-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{chunk_path.stem}.json"


def transcribe_chunk(model, chunk_path: Path, offset: float, model_name: str, cache_file: Path, force: bool):
    if cache_file.exists() and not force:
        print(f"Using cached chunk at {timestamp_vtt(offset)}: {chunk_path.name}", flush=True)
        return json.loads(cache_file.read_text(encoding="utf-8"))
    if model is None:
        raise FileNotFoundError(f"Missing cached chunk transcript: {cache_file}")

    print(f"Transcribing chunk at {timestamp_vtt(offset)}: {chunk_path.name}", flush=True)
    result = model.transcribe([str(chunk_path)], timestamps=True)[0]
    transcript = getattr(result, "text", str(result))
    timestamps = getattr(result, "timestamp", {}) or {}
    chunk_result = {
        "text": transcript,
        "segments": [shifted_timestamp(item, offset) for item in timestamps.get("segment", [])],
        "words": [shifted_timestamp(item, offset) for item in timestamps.get("word", [])],
        "chars": [shifted_timestamp(item, offset) for item in timestamps.get("char", [])],
        "model": model_name,
        "chunk": str(chunk_path),
        "offset": offset,
    }
    cache_file.write_text(json.dumps(chunk_result, ensure_ascii=False, indent=2), encoding="utf-8")
    return chunk_result


def transcribe_file(model, source: Path, args) -> None:
    import torch

    output_dir = Path(args.output_dir)
    audio_dir = Path(args.audio_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    wav_path = extract_wav(source, audio_dir, args.force_audio)
    chunks = split_wav(wav_path, args.chunk_seconds, args.force_chunks)
    print(f"Transcribing {len(chunks)} chunk(s) with {args.model}: {wav_path}", flush=True)

    stem = safe_stem(source)
    chunk_results = []
    for index, (chunk_path, offset) in enumerate(chunks, start=1):
        force_chunk = args.force_transcribe and (args.only_chunk is None or args.only_chunk == index)
        chunk_results.append(
            transcribe_chunk(
                model,
                chunk_path,
                offset,
                args.model,
                cache_path(output_dir, stem, chunk_path),
                force_chunk,
            )
        )
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    transcript = "\n".join(result["text"].strip() for result in chunk_results if result["text"].strip())
    segments = [item for result in chunk_results for item in result["segments"]]
    words = [item for result in chunk_results for item in result["words"]]
    chars = [item for result in chunk_results for item in result["chars"]]

    write_outputs(output_dir, stem, transcript, segments, words, chars, chunk_results)
    print(f"Wrote transcript files for {source.name} to {output_dir}", flush=True)


def parse_args():
    parser = argparse.ArgumentParser(description="Transcribe long recordings with NVIDIA Parakeet-TDT v3.")
    parser.add_argument("inputs", nargs="+", help="Audio/video files to transcribe.")
    parser.add_argument("--model", default="nvidia/parakeet-tdt-0.6b-v3", help="NeMo pretrained model name.")
    parser.add_argument("--audio-dir", default="audio", help="Where extracted WAV files are stored.")
    parser.add_argument("--output-dir", default="outputs", help="Where transcript files are written.")
    parser.add_argument("--chunk-seconds", type=int, default=300, help="Chunk size for long files.")
    parser.add_argument("--device", choices=["auto", "cuda", "cpu"], default="auto", help="Inference device.")
    parser.add_argument("--only-chunk", type=int, help="Transcribe only one chunk and load the rest from cache.")
    parser.add_argument("--force-audio", action="store_true", help="Re-extract WAV even if it already exists.")
    parser.add_argument("--force-chunks", action="store_true", help="Recreate chunk WAVs even if they already exist.")
    parser.add_argument("--force-transcribe", action="store_true", help="Ignore cached chunk transcripts.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    import torch
    import nemo.collections.asr as nemo_asr

    missing = [path for path in map(Path, args.inputs) if not path.exists()]
    if missing:
        raise FileNotFoundError("Missing input file(s): " + ", ".join(str(path) for path in missing))

    use_cuda = args.device == "cuda" or (args.device == "auto" and torch.cuda.is_available())
    if args.device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested, but torch.cuda.is_available() is False.")

    print(f"CUDA available: {torch.cuda.is_available()}", flush=True)
    print(f"Selected device: {'cuda' if use_cuda else 'cpu'}", flush=True)
    if use_cuda:
        print(f"CUDA device: {torch.cuda.get_device_name(0)}", flush=True)

    model = nemo_asr.models.ASRModel.from_pretrained(model_name=args.model)
    if use_cuda:
        model = model.to("cuda")
    model.eval()

    for source in map(Path, args.inputs):
        transcribe_file(model, source, args)

    os._exit(0)


if __name__ == "__main__":
    main()
