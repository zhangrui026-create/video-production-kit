"""Choose picture-only montage windows from verified CFR sources in story order."""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from fractions import Fraction
from itertools import accumulate
from math import ceil
from pathlib import Path

from edit_analysis import ffmpeg
from media_check import INPUT_OPTIONS
from timeline import endpoint, ratio, require, validate

# Typical shot duration and preferred inter-frame change at 30 fps.
PROFILES = {"fast": (1.5, 10), "balanced": (3.0, 6), "calm": (5.0, 3)}
WIDTH, HEIGHT = 32, 18
MAX_FRAMES = 120_000


@dataclass
class Scan:
    spans: list[tuple[int, int]]
    minimum: int
    unit: Fraction  # timeline frames per source frame
    quality: list[float]  # prefix sum
    motion: list[float]
    static: list[int]  # prefix sum

    @property
    def capacity(self) -> int:
        return sum(b - a for a, b in self.spans)


def _read(path: Path, count: int) -> bytes:
    require(path.is_file(), f"需要本地普通文件：{path}")
    require(type(count) is int and 0 < count <= MAX_FRAMES,
            f"每条自动选段素材应为 1–{MAX_FRAMES} 帧，长素材请先选定范围")
    raw = ffmpeg(*INPUT_OPTIONS, "-i", path.resolve(), "-map", "0:V:0",
                 "-vf", f"scale={WIDTH}:{HEIGHT}:flags=area,format=gray", "-vsync", "0",
                 "-frames:v", str(count + 1), "-f", "rawvideo", "pipe:1", raw=True)
    require(len(raw) == count * WIDTH * HEIGHT,
            f"{path.name}: 实际解码帧数和预检不符，请复核素材版本和帧率")
    return raw


def _scan(raw: bytes, rate: Fraction, fps: Fraction, profile: str) -> Scan:
    size = WIDTH * HEIGHT
    count = len(raw) // size
    detail, motion, blank, luminance = [], [], [], []
    prev = raw[:size]
    for i in range(0, len(raw), size):
        pix = raw[i:i + size]
        lum = sum(pix) / size
        luminance.append(lum)
        blank.append((lum <= 9 or lum >= 246) and max(pix) - min(pix) < 48)
        edges = sum(abs(x - y) for x, y in zip(pix[1:], pix))
        edges += sum(abs(x - y) for x, y in zip(pix[WIDTH:], pix))
        detail.append(.45 * min(1, edges / (size * 26)) + .2 * min(1, lum / 54, (255 - lum) / 54))
        motion.append(sum(abs(x - y) for x, y in zip(pix, prev)) / size)
        prev = pix

    # Reject isolated exposure spikes even if there is still detail in the frame.
    for i in range(1, count - 1):
        left, current, right = luminance[i-1:i+2]
        if abs(left - right) < 20 and abs(current - (left + right)/2) > 64:
            blank[i] = True
    # A single large change can be a cut. Sustained changes may be camera movement.
    cuts = {i for i in range(1, count) if motion[i] > 32 and
            motion[i] > 2.5 * max(motion[i-1], motion[i+1] if i + 1 < count else 0)}
    minimum = ceil(rate / 2)
    spans = []
    start = 0
    for i in range(count + 1):
        if i == count or blank[i] or i in cuts:
            if i - start >= minimum:
                spans.append((start, i))
            start = i if i in cuts and not blank[i] else i + 1
    static = [0] * count
    for a, b in spans:
        motion[a] = 0
        last = a
        for i in range(a + 1, b + 1):
            if i == b or motion[i] >= .35:
                if i - last >= rate:
                    static[last:i] = [1] * (i - last)
                last = i
    goal = PROFILES[profile][1]
    quality = []
    for d, m, freeze in zip(detail, motion, static):
        delta = m * float(rate) / 30
        activity = min(delta / goal, goal / max(delta, .01))
        quality.append(100 * (d + .35 * activity) * (.35 if freeze else 1))
    return Scan(spans, minimum, fps / rate, list(accumulate(quality, initial=0.)),
                motion, list(accumulate(static, initial=0)))


def _nearest(beats: list[int], frame: int) -> int | None:
    if not beats:
        return None
    j = bisect_left(beats, frame)
    return min(beats[max(0, j-1):j+1], key=lambda x: abs(frame - x))


def _legal_lengths(scan: Scan) -> list[tuple[int, int]]:
    # k disjoint windows: all lengths between k minima and the k largest capacities.
    ranges: list[tuple[int, int]] = []
    cap = 0
    for k, length in enumerate(sorted((b - a for a, b in scan.spans), reverse=True), 1):
        cap += length
        low = k * scan.minimum
        if ranges and ranges[-1][1] + 1 >= low:
            low = ranges.pop()[0]
        ranges.append((low, cap))
    return ranges


def _allocate(scans: list[Scan], frames: int, fps: Fraction, beats: list[int],
              *, radius: int = 4) -> list[int]:
    """Bounded search over exact accumulated times, reserving space for all later sources."""
    lo = sum(s.minimum * s.unit for s in scans)
    hi = sum(s.capacity * s.unit for s in scans)
    require(endpoint(lo) <= frames <= endpoint(hi),
            f"保留每条素材的可选总时长范围为 {endpoint(lo)}–{endpoint(hi)} 帧，"
            "请调整目标或素材，不自动循环、变速或填黑")
    states = {Fraction(0): (0., [])}
    half = Fraction(1, 2)
    tolerance = max(1, int(fps / 4))
    for i, scan in enumerate(scans):
        lo -= scan.minimum * scan.unit
        hi -= scan.capacity * scan.unit
        ranges = _legal_lengths(scan)
        after = len(scans) - i - 1
        next_states = {}
        for elapsed, (cost, choices) in states.items():
            first = ceil((frames - half - elapsed - hi) / scan.unit)
            last = ceil((frames + half - elapsed - lo) / scan.unit) - 1
            ideal = elapsed + (frames - elapsed) / (after + 1)
            ideal = min(max(ideal, frames - hi), elapsed + scan.capacity * scan.unit)
            mark = _nearest(beats, endpoint(ideal)) if after else None
            snap = mark is not None and abs(mark - ideal) <= tolerance
            target = Fraction(mark) if snap else ideal
            preferred = endpoint((target - elapsed) / scan.unit)
            for lower, upper in ranges:
                low, high = max(first, lower), min(last, upper)
                if low > high:
                    continue
                center = min(high, max(low, preferred))
                for n in range(max(low, center-radius), min(high, center+radius)+1):
                    end = elapsed + n * scan.unit
                    loss = float(end - ideal)**2
                    if snap:
                        loss += tolerance**2 * min(2, abs(endpoint(end) - mark))
                    total = cost + loss
                    if end not in next_states or total < next_states[end][0]:
                        next_states[end] = (total, choices + [n])
        # Some mixed rates only reach the target far from the ideal cut.
        if not next_states and len(scans) > 1 and radius == 4:
            return _allocate(scans, frames, fps, beats, radius=24)
        require(bool(next_states), "可用区间与帧率无法可靠匹配目标，请调整时长或用显式剪辑表")
        best = sorted(next_states, key=lambda t: next_states[t][0])[:12*radius]
        states = {t: next_states[t] for t in best}
    return min(states.values())[1]


def _choose(scan: Scan, total: int, pace: float) -> list[tuple[int, int]]:
    """Prefer complete, clean shots; never splice arbitrary parts of one continuous take."""
    def merit(span: tuple[int, int]) -> float:
        a, b = span
        return (scan.quality[b] - scan.quality[a]) / (b - a)
    ranked = sorted(scan.spans, key=merit, reverse=True)
    largest = sorted(ranked, key=lambda p: p[1] - p[0], reverse=True)
    wanted = min(len(ranked), total // scan.minimum, max(1, round(total / pace)))
    while sum(b - a for a, b in largest[:wanted]) < total:
        wanted += 1
    chosen = ranked[:wanted]
    if sum(b - a for a, b in chosen) < total:
        # Use the shortest sufficient number of longer shots in place of weak short ones.
        chosen = largest[:wanted]
        if wanted == 1:
            chosen = [next(pair for pair in ranked if pair[1] - pair[0] >= total)]
    return sorted(chosen)


def _window(scan: Scan, a: int, b: int, length: int, opening: bool, closing: bool) -> tuple[int, float]:
    handle = min(length, max(1, scan.minimum // 2))

    def merit(start: int) -> float:
        end = start + length
        mean = (scan.quality[end] - scan.quality[start]) / length
        # Weight the first readable image and favor a settled final frame.
        if opening:
            mean = .7 * mean + .3 * (scan.quality[start + handle] - scan.quality[start]) / handle
        if closing:
            mean = .8 * mean + .2 * (scan.quality[end] - scan.quality[end - handle]) / handle
            mean -= min(8., scan.motion[end - 1] * .4)
        # Avoid cutting into a whip pan or cutting away midway through a large movement.
        edge = (scan.motion[start] if start > a else 0) + (scan.motion[end] if end < b else 0)
        return mean - min(12., edge * .25)
    pos = max(range(a, b - length + 1), key=merit)
    return pos, round(merit(pos), 2)


def plan(paths: dict[str, Path], sources: dict, fps: Fraction, frames: int, *,
         beats=None, profile="balanced") -> tuple[dict, dict]:
    """Make a reviewable EDL. Beats are optional soft targets in output frames."""
    require(profile in PROFILES, "请选择 balanced、fast 或 calm")
    fps = ratio(fps, "fps")
    require(type(frames) is int and frames > 0, "目标必须为正整数帧")
    require(bool(paths) and paths.keys() == sources.keys(), "素材路径与源清单不匹配")
    require(len({Path(p).resolve() for p in paths.values()}) == len(paths), "重复输入同一素材")
    marks = list(beats) if beats is not None else []
    require(all(type(t) is int and 0 <= t <= frames for t in marks), "重音应为片内整数帧")
    marks = sorted({t for t in marks if 0 < t < frames})
    warnings = []
    scans = {}
    report = {"profile": profile, "beats": marks, "sources": {}, "selections": [],
              "score_basis": "边缘细节45%，亮度20%，运动35%。低运动段降权，开头强调可读性，"
                             "结尾偏好平稳落幅，快速运动中切断扣分。分数只用于同镜头的候选比较。",
              "warnings": warnings, "scope": "32x18 luminance only; review story, speech and cuts"}
    for key, path in paths.items():
        item = sources[key]
        rate = ratio(item["fps"], key + ".fps")
        scan = _scan(_read(Path(path), item["frames"]), rate, fps, profile)
        require(scan.spans, f"{key}: 无至少半秒的连续可用画面，请检查黑白场和镜头长度")
        scans[key] = scan
        report["sources"][key] = {"usable_spans": scan.spans,
                                  "discarded_frames": item["frames"] - scan.capacity}
    lengths = _allocate(list(scans.values()), frames, fps, marks)
    exact = Fraction(0)
    events = []
    for (key, scan), n in zip(scans.items(), lengths):
        spans = _choose(scan, n, float(PROFILES[profile][0] * fps / scan.unit))
        capacity = sum(b - a for a, b in spans)
        for j, (a, b) in enumerate(spans):
            after = len(spans) - j - 1
            capacity -= b - a
            low, high = max(scan.minimum, n - capacity), min(b - a, n - after * scan.minimum)
            length = min(high, max(low, endpoint(Fraction(n, after + 1))))
            ideal = exact + length * scan.unit
            mark = _nearest(marks, endpoint(ideal)) if after else None
            if mark is not None and abs(mark - ideal) <= fps / 4:
                length = min(high, max(low, endpoint((mark - exact) / scan.unit)))
            start = endpoint(exact)
            exact += length * scan.unit
            end = endpoint(exact)
            pos, score = _window(scan, a, b, length, start == 0, end == frames)
            n -= length
            name = f"S{len(events)+1:02d}"
            events.append({"source": key, "id": name, "in": pos, "out": pos + length,
                           "start": start, "end": end})
            closest = _nearest(marks, end) if end < frames else None
            frozen = scan.static[pos+length] - scan.static[pos]
            if frozen:
                warnings.append(f"{name}: {frozen} 帧位于持续至少一秒的低运动区，复查停顿或静物展示")
            report["selections"].append({"id": name, "source": key, "span": [a, b],
                                         "in": pos, "out": pos + length, "score": score,
                                         "static_frames": frozen, "end": end,
                                         "beat_delta_frames": end - closest if closest is not None else None})
    edl = {"fps": str(fps), "target_frames": frames, "sources": sources, "events": events}
    warnings.extend(validate(edl).warnings)
    return edl, report
