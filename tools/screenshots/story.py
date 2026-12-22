"""Render an exact 90-second captioned walkthrough from the fixture browser run."""

import subprocess
import sys
from pathlib import Path

SCENES = [
    ("tour", "Run roslens demo. This is a recorded ROS 2 graph."),
    ("trace", "The topic exists. Why does the subscriber receive nothing?"),
    ("pair", "On /fixture_qos the publisher offers BEST_EFFORT."),
    ("pair", "The subscriber requires RELIABLE. The pair cannot connect."),
    ("compare", "QOS-001 ties the reliability mismatch to these endpoints."),
    ("findings", "Check whether your application can tolerate dropped samples."),
    ("copilot", "Local Copilot explains the finding from recorded evidence."),
    ("healthy", "Compare a separate healthy recording. No robot was changed."),
    ("tour", "For a live check, source ROS 2 and run roslens up --open."),
]


def main(frames: Path, output: Path):
    output.mkdir(exist_ok=True, parents=True)
    playlist = []
    cues = []
    for i, (scene, text) in enumerate(SCENES):
        src = frames / f"{scene}-dark.png"
        assert src.is_file(), src

        def stamp(n):
            return f"00:{n // 6:02}:{n % 6}0,000"

        cues.append(f"{i + 1}\n{stamp(i)} --> {stamp(i + 1)}\n{text}\n")
        playlist.append(f"file '{src.resolve()}'\nduration 10")
    playlist.append(f"file '{src.resolve()}'")
    (output / "signal.srt").write_text("\n".join(cues))
    (frames / "scenes.txt").write_text("\n".join(playlist) + "\n")
    command = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str((frames / "scenes.txt").resolve()),
    ]
    filters = "scale=1440:900:flags=lanczos,fps=4,pad=1440:990:0:0:color=0x10151b,subtitles=signal.srt:force_style='FontName=DejaVu Sans,FontSize=8,Outline=0,Shadow=0,MarginV=8'"
    subprocess.run(
        [
            *command,
            "-t",
            "90",
            "-vf",
            filters,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "16",
            "-threads",
            "2",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "signal.mp4",
        ],
        cwd=output,
        check=True,
    )
    gif = "fps=1/10,scale=864:540:flags=lanczos,settb=1/100,setpts=N*2/TB,split[a][b];[a]palettegen[p];[b][p]paletteuse=dither=bayer"
    subprocess.run(
        [
            *command,
            "-filter_complex",
            gif,
            "-fps_mode",
            "vfr",
            "-loop",
            "0",
            "-final_delay",
            "200",
            "signal.gif",
        ],
        cwd=output,
        check=True,
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
