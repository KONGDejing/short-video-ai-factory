#!/usr/bin/env python3
"""Unified standalone runner for ai5_1231 single-episode production, cover rendering, TTS, linting, publishing, and material purge."""
import asyncio, importlib, inspect, json, os, runpy, sys
from pathlib import Path

os.umask(0o077)
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / 'backend'))


def main():
    assert len(sys.argv) >= 2, (
        'usage: driver.py <fetch|wan_cover|tts|lint|publish|purge|check_gpu|mod> [args...]'
    )
    op = sys.argv[1]
    args = sys.argv[2:]
    if op == 'fetch':
        import fetch_task
        fetch_task.run(*args)
    elif op == 'check_gpu':
        from services import factory_gpu_client as client
        gpu_dir = HERE / 'gpu-client' if (HERE / 'gpu-client/client.json').is_file() else ROOT / '.runtime/gpu-client'
        print(json.dumps(client.status(gpu_dir), ensure_ascii=False, indent=2))
    elif op == 'lint':
        import linter
        sys.argv = ['linter.py'] + args
        linter.main()
    elif op == 'wan_cover':
        import wan_cover
        wan_cover.run(*args)
    elif op == 'tts':
        import speech
        sys.argv = ['speech.py'] + args
        speech.main()
    elif op == 'publish':
        import deliver
        sys.argv = ['deliver.py', 'publish'] + args
        deliver.main()
    elif op == 'purge':
        import deliver
        sys.argv = ['deliver.py', 'purge'] + args
        deliver.main()
    elif op == 'mod':
        mod_name = args[0]
        sys.argv = [mod_name + '.py'] + args[1:]
        runpy.run_module(mod_name, run_name='__main__')
    else:
        raise SystemExit(f'Unknown op: {op}')


if __name__ == '__main__':
    main()
