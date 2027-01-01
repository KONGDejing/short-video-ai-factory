import asyncio, sys, os, traceback, tempfile
from pathlib import Path
import edge_tts
import dubs, timeline

os.umask(0o077)

async def ping():
    with tempfile.TemporaryDirectory() as td:
        mp3 = Path(td) / 'ping.mp3'
        ev = Path(td) / 'ping.events'
        comm = edge_tts.Communicate(
            '语音连通预检正常。',
            dubs.v['voice_name'],
            rate=dubs.v['voice_rate'],
            pitch=dubs.v['voice_pitch'],
            boundary='WordBoundary',
            connect_timeout=15,
            receive_timeout=30,
        )
        await comm.save(str(mp3), str(ev))
        assert mp3.stat().st_size > 1000 and ev.stat().st_size > 20
        print('speech ping ok', dubs.v['voice_name'], mp3.stat().st_size, flush=True)

def main():
    args = sys.argv[1:]
    assert args, 'usage: speech.py ping | 1 2 3 4 5'
    if args == ['ping']:
        asyncio.run(ping())
        return
    failed = []
    for i in args:
        assert i in ('1', '2', '3', '4', '5')
        try:
            asyncio.run(dubs.ep(i))
            timeline.prepare(int(i))
        except Exception as e:
            failed.append(i)
            print('error', i, type(e).__name__, str(e)[:160],
                  [(t.name, t.lineno) for t in traceback.extract_tb(e.__traceback__)][-5:],
                  flush=True)
    if failed:
        raise SystemExit(f'speech failed for: {failed}')

if __name__ == '__main__':
    main()
