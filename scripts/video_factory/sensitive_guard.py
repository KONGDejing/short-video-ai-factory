#!/usr/bin/env python3
"""Reusable 4-layer sensitive-word guard for Douyin & Kuaishou anti-throttling."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
DEFAULT_RULES_PATH = HERE / 'sensitive_rules.json'

SKIP_JSON_KEYS = {
    'url', 'canonical', 'file', 'page', 'mp4', 'html', 'sha256', 'page_sha256',
    'id', 'vid', 'work_id', 'workId', 'photoId', 'path', 'src', 'audio', 'wav',
    'vtt', 'srt', 'srt_path', 'ass', 'ass_path', 'cover_path', 'video_path',
    'master', 'hash', 'md5', 'etag', 'receipt', 'archive_path', 'seed_path',
}

URL_OR_PATH_RE = re.compile(
    r'^(?:https?://|file://|/[A-Za-z0-9_./-]+|[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+|[0-9a-fA-F]{32,64})$'
)
ASS_TAG_RE = re.compile(r'\{[^}]*\}')
CPP_STR_RE = re.compile(r'R"\((.*?)\)"|"(?:\\.|[^"\\])*"', re.DOTALL)


class SensitiveGuard:
    def __init__(self, rules_path: Path = DEFAULT_RULES_PATH):
        self.rules_path = Path(rules_path)
        raw = json.loads(self.rules_path.read_text(encoding='utf-8'))
        self.version: str = raw['version']
        self.description: str = raw.get('description', '')
        # Sort allowlist longest-first so full phrases mask cleanly before substrings
        self.allowlist_exact: list[str] = sorted(
            raw.get('allowlist_exact', []), key=len, reverse=True
        )
        self.categories: list[dict[str, Any]] = []
        for cat_key, cat_val in raw['categories'].items():
            terms_sorted = sorted(
                cat_val.get('terms', {}).items(),
                key=lambda kv: len(kv[0]),
                reverse=True,
            )
            compiled_regex = [
                {
                    'regex': re.compile(item['pattern']),
                    'token': item['token'],
                    'suggest': item['suggest'],
                    'pattern': item['pattern'],
                }
                for item in cat_val.get('regex_terms', [])
            ]
            self.categories.append({
                'key': cat_key,
                'label': cat_val.get('label', cat_key),
                'terms': terms_sorted,
                'regex_terms': compiled_regex,
            })

    def _mask_allowlist(self, text: str) -> str:
        masked = text
        for allowed in self.allowlist_exact:
            if allowed and allowed in masked:
                masked = masked.replace(allowed, ' ' * len(allowed))
        return masked

    @staticmethod
    def _should_skip_string(text: str) -> bool:
        stripped = text.strip()
        if not stripped:
            return True
        if URL_OR_PATH_RE.match(stripped):
            return True
        return False

    def scan_text(
        self,
        text: str,
        *,
        layer: str,
        file: str,
        field: str,
    ) -> list[dict[str, Any]]:
        if not text or self._should_skip_string(text):
            return []
        masked = self._mask_allowlist(text)
        hits: list[dict[str, Any]] = []
        for cat in self.categories:
            occupied: list[tuple[int, int]] = []
            for term, suggest in cat['terms']:
                start = 0
                tlen = len(term)
                while True:
                    idx = masked.find(term, start)
                    if idx < 0:
                        break
                    end = idx + tlen
                    if not any(s <= idx and end <= e for s, e in occupied):
                        occupied.append((idx, end))
                        lo = max(0, idx - 14)
                        hi = min(len(text), end + 14)
                        hits.append({
                            'layer': layer,
                            'file': file,
                            'field': field,
                            'category': cat['key'],
                            'category_label': cat['label'],
                            'matched': text[idx:end],
                            'token': term,
                            'suggest': suggest,
                            'offset': idx,
                            'snippet': text[lo:hi].replace('\n', ' '),
                        })
                    start = idx + 1
            for rx in cat['regex_terms']:
                for m in rx['regex'].finditer(masked):
                    idx, end = m.span()
                    if any(s <= idx and end <= e for s, e in occupied):
                        continue
                    occupied.append((idx, end))
                    lo = max(0, idx - 14)
                    hi = min(len(text), end + 14)
                    hits.append({
                        'layer': layer,
                        'file': file,
                        'field': field,
                        'category': cat['key'],
                        'category_label': cat['label'],
                        'matched': text[idx:end],
                        'token': rx['token'],
                        'suggest': rx['suggest'],
                        'offset': idx,
                        'snippet': text[lo:hi].replace('\n', ' '),
                    })
        hits.sort(key=lambda h: (h['offset'], h['category']))
        return hits

    def scan_value(
        self,
        obj: Any,
        *,
        layer: str,
        file: str,
        field: str = 'root',
        skip_keys: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        skips = SKIP_JSON_KEYS if skip_keys is None else skip_keys
        hits: list[dict[str, Any]] = []
        if isinstance(obj, str):
            hits.extend(self.scan_text(obj, layer=layer, file=file, field=field))
        elif isinstance(obj, dict):
            for k, v in obj.items():
                ks = str(k)
                if ks in skips:
                    continue
                sub = f'{field}.{ks}' if field != 'root' else ks
                hits.extend(self.scan_value(v, layer=layer, file=file, field=sub, skip_keys=skips))
        elif isinstance(obj, (list, tuple)):
            for i, v in enumerate(obj):
                sub = f'{field}[{i}]'
                hits.extend(self.scan_value(v, layer=layer, file=file, field=sub, skip_keys=skips))
        return hits

    def scan_ass_text(self, content: str, *, layer: str, file: str) -> list[dict[str, Any]]:
        hits: list[dict[str, Any]] = []
        for lineno, line in enumerate(content.splitlines(), 1):
            if not line.startswith('Dialogue:'):
                continue
            parts = line.split(',', 9)
            raw_txt = parts[9] if len(parts) == 10 else line
            clean_txt = ASS_TAG_RE.sub('', raw_txt).replace('\\N', ' ').replace('\\n', ' ')
            hits.extend(self.scan_text(clean_txt, layer=layer, file=file, field=f'Dialogue:L{lineno}'))
        return hits

    def scan_python_file(self, path: Path, *, layer: str, rel_name: str | None = None) -> list[dict[str, Any]]:
        fname = rel_name or str(path)
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=fname)
        hits: list[dict[str, Any]] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                s = node.value
                if len(s) < 2 or s.startswith('#') or self._should_skip_string(s):
                    continue
                lineno = getattr(node, 'lineno', 0)
                hits.extend(self.scan_text(s, layer=layer, file=fname, field=f'py_str:L{lineno}'))
        return hits

    def scan_cpp_file(self, path: Path, *, layer: str, rel_name: str | None = None) -> list[dict[str, Any]]:
        fname = rel_name or str(path)
        src = path.read_text(encoding='utf-8')
        hits: list[dict[str, Any]] = []
        for m in CPP_STR_RE.finditer(src):
            raw = m.group(0)
            s = m.group(1) if m.group(1) is not None else raw[1:-1]
            lineno = src.count('\n', 0, m.start()) + 1
            hits.extend(self.scan_text(s, layer=layer, file=fname, field=f'cpp_str:L{lineno}'))
        return hits
