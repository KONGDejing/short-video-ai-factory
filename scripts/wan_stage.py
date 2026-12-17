#!/usr/bin/env python3
"""Private GPU worker subprocess. The engine and its weights are installed locally."""
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace


def main(stage, engine, work):
    # Use the installed low-VRAM adapter. Its initialization changes cwd to
    # its own directory; all reads of conditioning and all writes must use
    # the per-request directory, never the original film's enc/ or work/.
    sys.path[:0] = [str(engine), str(engine / "lib")]
    import envs

    os.chdir(work)
    spec = json.loads(Path("shot.json").read_text())
    w, h = spec["width"], spec["height"]
    if stage == "prompt":
        import word

        word.prompts = {"shot": spec["prompt"]}
        word.prep(["shot"])
    elif stage in {"encode", "decode"}:
        import codec

        envs.initialise(2100)
        vae = codec.make()
        if stage == "encode":
            from PIL import Image

            Image.frombytes("RGB", (w, h), Path("source.rgb").read_bytes()).save("first.png")
            codec.encode(
                *vae, "first.png", w, h, spec["frames"], Path("camera.safetensors"), tile=352, overlap=112
            )
        else:
            codec.decode(*vae, "work/shot.safetensors", "frames.npy", tile=352, overlap=112)
    elif stage == "denoise":
        import theater

        options = SimpleNamespace(
            camera="camera.safetensors",
            text="enc/shot.safetensors",
            out="work/shot",
            seed=spec["seed"],
            sigmas="1,.9375,.83333333333,.625,0",
            switch=2,
            chunk=2048,
            split=False,
            host=False,
            first=False,
            resume=False,
        )
        theater.Theater(options).play()
    else:
        raise ValueError("Unknown stage")


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve())
