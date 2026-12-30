"""Sample-aligned local stereo mix for a validated timeline.Track."""

from __future__ import annotations

import json
import math
from fractions import Fraction
from pathlib import Path
import tempfile

import media_check
from timeline import Track, endpoint

RATE = 48000
AUDIO_OPTIONS = [*media_check.INPUT_OPTIONS[:-1],
                 media_check.INPUT_OPTIONS[-1] + ",wav,mp3,flac,aac,ogg,aiff"]
FFMPEG = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
          "-nostats", "-n", "-xerror", "-abort_on", "empty_output_stream"]
FORMAT = ("asetpts=PTS-STARTPTS,aresample=48000:async=1:first_pts=0,"
          "aformat=sample_fmts=flt:channel_layouts=stereo")


def _run(command):
    proc = media_check.run(command, 1800)
    if proc.returncode or proc.stderr.strip():
        raise ValueError(proc.stderr[-1200:] or "Audio processing failed")
    return proc.stdout


def _local(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"Expected a local media file: {path}")
    return str(path)


def _single(streams, label):
    audio = [s for s in streams if s["codec_type"] == "audio"]
    if len(audio) > 1 or (audio and audio[0].get("channels") not in (1, 2)):
        raise ValueError(f"{label}: select one mono/stereo audio track before mixing")
    return audio[0] if audio else None


def _external(path, role, folder, total):
    # Count decoded samples, not rounded container duration or MP3 metadata.
    source = ["-v", "error", *AUDIO_OPTIONS, "-i", _local(path)]
    streams = json.loads(_run(["ffprobe", *source, "-show_streams", "-of", "json"]))["streams"]
    track = _single(streams, role)
    if not track:
        raise ValueError(f"{role}: no audio")
    # AAC decoders can emit one partial packet of tail padding past an MP4 edit.
    duration = media_check.seconds(track, "duration")
    padding = 0
    if track.get("codec_name") == "aac" and "duration_ts" in track and duration is not None:
        padding = math.ceil(1024 * RATE / int(track["sample_rate"]))
    raw = folder / (role + ".pcm")
    _run([*FFMPEG, *source, "-map", "0:a:0", "-af",
          f"{FORMAT},atrim=end_sample={total+padding+1}", "-f", "f32le", str(raw)])
    samples = raw.stat().st_size // 8
    if padding and 0 < samples - endpoint(duration * RATE) < padding:
        samples = endpoint(duration * RATE)
    if role == "music" and samples < total:
        raise ValueError("Music is shorter than the picture. Supply a longer cue; no auto-loop.")
    if role == "voice" and samples > total:
        raise ValueError("Voice exceeds the picture. Retiming is required to avoid truncation.")
    return ["-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", str(raw)], min(total, samples)


def _fit(samples):
    return f"apad=whole_len={samples},atrim=end_sample={samples},asetpts=N/SR/TB"


def _tempo(speed):
    if not 1 / 16 <= speed <= 16:
        raise ValueError("Audio speed must be between 1/16 and 16")
    # Keep every stage within the pitch-preserving range (no skipping >2x).
    filters = ["apad=pad_len=4800"]
    while speed > 2 or speed < 0.5:
        factor = 2 if speed > 2 else 0.5
        filters.append(f"atempo={factor}")
        speed /= factor
    filters.append(f"atempo={float(speed):.12g}")
    return filters


def _piece(event, length, stream, info, warnings):
    if stream is None:
        warnings.append(f"{event.ident}: no source audio; inserted silence")
        return f"anullsrc=r=48000:cl=stereo,aformat=sample_fmts=flt,atrim=end_sample={length}"
    index, audio = stream
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    starts = [media_check.seconds(s, "start") for s in (video, audio)]
    if None in starts:
        warnings.append(f"{event.ident}: missing start offset, assumed aligned; check sync")
        shift = 0
    else:
        shift = round((starts[1] - starts[0]) * RATE)
    first = endpoint(event.first * RATE / event.source_fps)
    last = endpoint(event.last * RATE / event.source_fps)
    duration = media_check.seconds(audio, "duration")
    if shift > first or (duration is not None and shift + duration * RATE < last):
        warnings.append(f"{event.ident}: source audio covers only part of this edit, check silence")
    chain = [f"[{index}:a:0]{FORMAT}"]
    if shift > 0:
        chain.append(f"adelay={min(last, shift)}S:all=1")
    elif shift < 0:
        chain.append(f"atrim=start_sample={-shift}")
    chain.extend([f"apad=whole_len={last}", f"atrim=start_sample={first}:end_sample={last}",
                  "asetpts=N/SR/TB"])
    if event.speed != 1:
        chain.extend(_tempo(event.speed))
        warnings.append(f"{event.ident}: tempo changed, listen for syllable edges and sync")
    chain.append(_fit(length))
    return ",".join(chain)


def _cuts(track, audio, infos, graph, warnings):
    def position(frame):
        # Compute absolute boundaries to avoid per-cut drift at fractional fps.
        return endpoint(frame * RATE / track.fps)

    previous = None
    for i, event in enumerate(track.events):
        length = position(event.end) - position(event.start)
        piece = _piece(event, length, audio.get(event.source), infos[event.source], warnings)
        graph.append(f"{piece}[p{i}]")
        if previous is None:
            previous = f"[p{i}]"
            continue
        before = track.events[i - 1]
        overlap = position(before.end) - position(event.start)
        right = f"[p{i}]"
        if overlap:
            join = f"acrossfade=ns={overlap}:c1=tri:c2=tri"
        else:
            if before.source != event.source or before.last != event.first:
                # A very short ramp at discontinuities prevents clicks without moving cuts.
                boundary = position(event.start)
                fade = min(96, length // 4, (boundary - position(before.start)) // 4)
                if fade:
                    graph.append(f"{previous}afade=t=out:ss={boundary-fade}:ns={fade}[l{i}]")
                    graph.append(f"{right}afade=t=in:ns={fade}[r{i}]")
                    previous, right = f"[l{i}]", f"[r{i}]"
            join = "concat=n=2:v=0:a=1"
        graph.append(f"{previous}{right}{join}[j{i}]")
        previous = f"[j{i}]"
    return previous


def _mix(graph, front, back, duck, name):
    if not front or not back:
        return front or back
    if duck:
        graph.append(f"{front}asplit=2[{name}keep][{name}key]")
        graph.append(f"{back}[{name}key]sidechaincompress=threshold=0.025:"
                     f"ratio=4:attack=8:release=360:link=maximum[{name}low]")
        front, back = f"[{name}keep]", f"[{name}low]"
    graph.append(f"{front}{back}amix=inputs=2:duration=longest:normalize=0[{name}]")
    return f"[{name}]"


def _gain(raw, warnings):
    measured = media_check.measure(raw, 1800, 0)
    if measured["status"] != "MEASURED":
        raise ValueError("Cannot measure normalization input: " + str(measured))
    loudness, peak = float(measured["LUFS_I"]), float(measured["dBTP"])
    if not (math.isfinite(loudness) and math.isfinite(peak)):
        warnings.append("Mix too short or silent for LUFS measurement; no gain applied")
        return 0.0
    # Limit transient reduction to 4 dB. Quiet, high-crest-factor tracks may stay quieter.
    gain = min(-16 - loudness, -2 - peak + 4, 24)
    if abs(loudness + gain + 16) > 1:
        warnings.append("Gain limited for headroom; review loudness after encoding")
    return gain


def render(track: Track, paths: dict, infos: dict, dest: Path, *, music=None, music_db=-18,
           duck=True, normalize=False, mute=False, voice=None) -> dict:
    """Render a private 48 kHz stereo WAV. Never change the source files."""
    dest = Path(dest).absolute()
    if dest.exists() or dest.is_symlink() or dest.suffix.lower() != ".wav":
        raise ValueError("Expected a new WAV destination")
    if type(music_db) not in (int, float) or not -96 <= music_db <= 12:
        raise ValueError("music_db must be in [-96, 12]")
    if not all(type(x) is bool for x in (duck, mute, normalize)):
        raise ValueError("duck, mute and normalize require true or false")
    total = endpoint(track.events[-1].end * RATE / track.fps)
    inputs, graph, warnings, audio = [], [], [], {}
    if not mute:
        for key in dict.fromkeys(e.source for e in track.events):
            stream = _single(infos[key]["streams"], key)
            if stream:
                audio[key] = (len(audio), stream)
                inputs.extend([*media_check.INPUT_OPTIONS, "-i", _local(paths[key])])
    if not audio and music is None and voice is None:
        return {"audio": False, "warnings": []}
    source = _cuts(track, audio, infos, graph, warnings) if audio else None
    with tempfile.TemporaryDirectory(dir=dest.parent) as scratch:
        folder = Path(scratch)
        if voice is not None:
            voice_in, samples = _external(voice, "voice", folder, total)
            inputs.extend(voice_in)
            graph.append(f"[{len(audio)}:a:0]aformat=sample_fmts=flt:channel_layouts=stereo,"
                         f"atrim=end_sample={samples},{_fit(total)}[voice]")
            source = _mix(graph, "[voice]", source, duck, "spoken")
        if music is not None:
            music_in, _ = _external(music, "music", folder, total)
            inputs.extend(music_in)
            i = len(audio) + int(voice is not None)
            fade = min(total // 4, RATE // 2)
            graph.append(f"[{i}:a:0]aformat=sample_fmts=flt:channel_layouts=stereo,"
                         f"atrim=end_sample={total},asetpts=N/SR/TB,volume={music_db}dB,"
                         f"afade=t=in:ns={min(fade, 4800)},afade=t=out:ss={total-fade}:ns={fade}[bed]")
            source = _mix(graph, source, "[bed]", duck, "mix")
        script = folder / "mix.txt"
        # Keep long graphs off the Windows command line.
        job = [*FFMPEG, *inputs, "-filter_complex_script", str(script)]
        limiter = "alimiter=limit=0.76:attack=5:release=80:level=false:latency=true"
        gain = 0
        if normalize:
            raw = folder / "mix.mov"
            script.write_text(";".join(graph), encoding="ascii")
            _run([*job, "-map", source, "-ar", str(RATE), "-c:a", "pcm_f32le", str(raw)])
            gain = _gain(raw, warnings)
            job = [*FFMPEG, "-i", str(raw), "-map", "0:a:0", "-af", f"volume={gain:.5f}dB,{limiter}"]
        else:
            script.write_text(";".join(graph + [f"{source}{limiter}[done]"]), encoding="ascii")
            job.extend(["-map", "[done]"])
        _run([*job, "-ar", str(RATE), "-ac", "2", "-c:a", "pcm_s24le", str(dest)])
    stats = json.loads(_run(["ffprobe", "-v", "error", "-show_streams", "-of", "json",
                             str(dest)]))["streams"][0]
    if media_check.seconds(stats, "duration") != Fraction(total, RATE):
        raise ValueError("Mix sample count mismatch; inspect audio timing before export")
    return {"audio": True, "warnings": warnings, "samples": total, "rate": RATE,
            "gain_db": gain, "source_audio": list(audio), "music_db": music_db if music else None,
            "voice": voice is not None, "duck": duck, "normalize": normalize}
