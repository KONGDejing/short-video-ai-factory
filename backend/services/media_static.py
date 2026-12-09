"""Seekable media on deployments whose Starlette FileResponse lacks Range support."""

import re

import anyio
from starlette.datastructures import Headers
from starlette.responses import Response, StreamingResponse
from starlette.staticfiles import StaticFiles


class SeekableStaticFiles(StaticFiles):
    """Retain StaticFiles path validation and caching; support one byte range."""

    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(full_path, stat_result, scope, status_code)
        if response.status_code != 200:
            return response
        response.headers['accept-ranges'] = 'bytes'
        request = Headers(scope=scope)
        # Range applies to GET. Malformed or multipart ranges may be ignored.
        value = request.get('range', '')
        if scope['method'] != 'GET' or len(value) > 128:
            return response
        match = re.fullmatch(r'bytes=(\d*)-(\d*)', value.strip())
        if not match or not any(match.groups()):
            return response
        validator = request.get('if-range')
        if validator and (validator.startswith('W/') or validator not in (
            response.headers.get('etag'), response.headers.get('last-modified'),
        )):
            return response

        first, last = match.groups()
        size = stat_result.st_size
        start = int(first) if first else max(0, size - int(last))
        end = min(int(last), size - 1) if first and last else size - 1
        if first and last and int(last) < start:
            return response  # Invalid syntax, rather than an unsatisfiable range.
        if start >= size or end < start:
            return Response(status_code=416, headers={
                'content-range': f'bytes */{size}', 'accept-ranges': 'bytes',
            })
        headers = dict(response.headers)
        headers.update({
            'content-range': f'bytes {start}-{end}/{size}',
            'content-length': str(end - start + 1),
        })

        async def chunks():
            async with await anyio.open_file(full_path, 'rb') as source:
                await source.seek(start)
                remaining = end - start + 1
                while remaining:
                    chunk = await source.read(min(256 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        return StreamingResponse(chunks(), status_code=206, headers=headers)
