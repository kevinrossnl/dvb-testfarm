# SPDX-License-Identifier: GPL-2.0-or-later
"""Make the test files in this folder. Everything in them is generated.

Usage: python media/make.py [FOLDER]        needs ffmpeg with libx264

Another version of ffmpeg makes other bytes. After making them again, run
`sha256sum test.*` and put the result in README.md.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

# 9.6 seconds is a whole number of pictures and of MP2 and AAC frames at 48 kHz
# (240, 400 and 450), so that a stream can repeat the file without a gap.
SECONDS = 9.6
LANGUAGES = {"eng": 440, "deu": 880}  # the tone of each sound track, in Hz

SUBTITLES = """\
1
00:00:01,000 --> 00:00:03,000
First line

2
00:00:04,000 --> 00:00:06,000
Second line: ä ß é ł Ж

3
00:00:07,000 --> 00:00:09,000
Third line, in two parts
and this is the second part
"""

CHAPTERS = ";FFMETADATA1\ntitle=dvb-testfarm\n" + "".join(
    f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={start}\nEND={end}\ntitle=Chapter {number}\n"
    for number, (start, end) in enumerate([(0, 3200), (3200, 6400), (6400, 9600)], 1)
)


def ffmpeg(*words):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *words], check=True)


def inputs():
    words = ["-f", "lavfi", "-i", f"testsrc=size=640x360:rate=25:duration={SECONDS}"]
    for tone in LANGUAGES.values():
        words += ["-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000:d={SECONDS}"]
    return words


def tracks():
    words = ["-map", "0:v", "-map", "1:a", "-map", "2:a"]
    for index, language in enumerate(LANGUAGES):
        words += [f"-metadata:s:a:{index}", f"language={language}"]
    return [*words, "-pix_fmt", "yuv420p", "-g", "25", "-threads", "1"]


def main(folder):
    exact = ["-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact"]
    (folder / "test.srt").write_text(SUBTITLES, encoding="utf-8")
    ffmpeg(
        *inputs(), *tracks(), *exact,
        "-c:v", "mpeg2video", "-b:v", "500k", "-maxrate", "800k", "-bufsize", "800k", "-bf", "2",
        "-c:a", "mp2", "-b:a", "64k",
        "-metadata", "service_name=Test service", "-metadata", "service_provider=dvb-testfarm",
        "-mpegts_service_id", "1001", "-mpegts_transport_stream_id", "1",
        "-mpegts_original_network_id", "65281", "-mpegts_start_pid", "256",
        "-muxrate", "1000k", str(folder / "test.ts"),
    )  # fmt: skip
    with tempfile.TemporaryDirectory() as extra:
        chapters = Path(extra, "chapters.txt")
        chapters.write_text(CHAPTERS)
        ffmpeg(
            *inputs(), "-i", str(folder / "test.srt"), "-i", str(chapters),
            *tracks(), "-map", "3:s", "-map_metadata", "4", "-map_chapters", "4", *exact,
            "-c:v", "libx264", "-preset", "veryslow", "-crf", "30",
            "-c:a", "aac", "-b:a", "64k",
            "-c:s", "srt", "-metadata:s:s:0", "language=eng",
            str(folder / "test.mkv"),
        )  # fmt: skip


if __name__ == "__main__":
    main(Path(sys.argv[1]) if sys.argv[1:] else Path(__file__).resolve().parent)
