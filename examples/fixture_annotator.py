"""Deterministic transport fixture for production-chapter.txt, not an LLM."""

import json
import sys


request = json.load(sys.stdin)
annotations = []
for segment in request['segments']:
    speaker = 'narrator'
    if segment['text'].startswith('“雨停'):
        speaker = 'xiaoyu'
    elif segment['text'].startswith('“好，'):
        speaker = 'linzhou'
    annotations.append(dict(id=segment['id'], kind='narration' if speaker == 'narrator' else 'dialogue',
                            speaker_id=speaker, confidence=.95, emotion='neutral', reason='Original fixture text'))
json.dump({'annotations': annotations, 'characters': [
    {'id': 'xiaoyu', 'name': '小雨', 'aliases': []},
    {'id': 'linzhou', 'name': '林舟', 'aliases': []},
]}, sys.stdout, ensure_ascii=False)
