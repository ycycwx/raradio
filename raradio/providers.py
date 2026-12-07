"""Transport adapters for the shared, source-preserving annotation protocol."""

import json
import os
import selectors
import signal
import subprocess
import tempfile
import time

from .analysis import OllamaAnalyzer, _json_object


_COMMAND_OUTPUT_LIMIT = 10_000_000
_PIPE_CHUNK = 64 * 1024


def validate_provider(config):
    if not isinstance(config, dict):
        raise ValueError('Provider must be an object')
    kind = config.get('type')
    allowed = {'type', 'timeout'}
    if kind == 'command':
        allowed |= {'argv', 'version'}
        argv = config.get('argv')
        if not isinstance(argv, list) or not argv or any(not isinstance(s, str) or not s or '\0' in s for s in argv):
            raise ValueError('Command provider requires a nonempty argv array; no shell is used')
        if not isinstance(config.get('version'), str) or not config['version'].strip():
            raise ValueError('Command provider requires an explicit version')
    elif kind == 'ollama':
        allowed |= {'model', 'base_url', 'think'}
        OllamaAnalyzer(model=config.get('model', 'qwen3:14b'), base_url=config.get('base_url', 'http://localhost:11434'),
                       think=config.get('think', False), timeout=config.get('timeout', 180))
    else:
        raise ValueError('Provider type must be ollama or command')
    if set(config) - allowed:
        raise ValueError('Unknown provider fields')
    timeout = config.get('timeout', 180)
    import math
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('Provider timeout must be positive and finite')


def _read_command_output(process, request, timeout):
    deadline = time.monotonic() + timeout
    pending = memoryview(request)
    stdout = bytearray()
    received = {'stdout': 0, 'stderr': 0}
    # Drain both output pipes while writing the request so neither side can stall the other.
    with selectors.DefaultSelector() as selector:
        for name, events in (('stdin', selectors.EVENT_WRITE),
                             ('stdout', selectors.EVENT_READ), ('stderr', selectors.EVENT_READ)):
            pipe = getattr(process, name)
            os.set_blocking(pipe.fileno(), False)
            selector.register(pipe, events, name)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(process.args, timeout)
            for key, _ in selector.select(remaining):
                name = key.data
                try:
                    if name == 'stdin':
                        pending = pending[os.write(key.fd, pending[:_PIPE_CHUNK]):]
                        if pending:
                            continue
                    else:
                        budget = _COMMAND_OUTPUT_LIMIT - received[name]
                        chunk = os.read(key.fd, min(_PIPE_CHUNK, budget + 1))
                        if len(chunk) > budget:
                            raise RuntimeError(
                                f'Annotation command {name} exceeded {_COMMAND_OUTPUT_LIMIT:,} bytes. Progress is saved.')
                        if chunk:
                            received[name] += len(chunk)
                            if name == 'stdout':
                                stdout.extend(chunk)
                            continue
                except BlockingIOError:
                    continue
                except BrokenPipeError:
                    pass  # The command closed stdin early.
                selector.unregister(key.fd)
                key.fileobj.close()
    process.wait(timeout=max(0, deadline - time.monotonic()))
    return stdout


def request_annotations(config, request):
    validate_provider(config)
    if config['type'] == 'ollama':
        analyzer = OllamaAnalyzer(model=config.get('model', 'qwen3:14b'),
                                 base_url=config.get('base_url', 'http://localhost:11434'),
                                 think=config.get('think', False), timeout=config.get('timeout', 180))
        payload = {'model': analyzer.model, 'stream': False, 'format': request['schema'],
                   'keep_alive': 0, 'options': {'temperature': 0},
                   'messages': [{'role': 'system', 'content': request['instructions']},
                                {'role': 'user', 'content': json.dumps(request, ensure_ascii=False)}]}
        if analyzer.think is not None:
            payload['think'] = analyzer.think
        envelope = analyzer._request(payload, request.get('stage', 'primary'))
        try:
            output = envelope['message']['content']
        except (KeyError, TypeError) as exc:
            raise ValueError('Provider did not return message.content') from exc
    else:
        # A private working directory prevents accidental relative output files
        # from landing in the book. This is not an OS security sandbox.
        with tempfile.TemporaryDirectory(prefix='raradio-provider-') as cwd:
            with subprocess.Popen(config['argv'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, bufsize=0, cwd=cwd, start_new_session=True) as process:
                try:
                    raw = _read_command_output(process, json.dumps(request, ensure_ascii=False).encode('utf-8'),
                                               config.get('timeout', 180))
                except BaseException as exc:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()
                    if isinstance(exc, subprocess.TimeoutExpired):
                        raise RuntimeError('Annotation command timed out; progress is saved') from exc
                    raise
                if process.returncode:
                    raise RuntimeError(f'Annotation command exited with status {process.returncode}')
                output = raw.decode('utf-8')
    if not isinstance(output, str) or len(output) > 10_000_000:
        raise ValueError('Provider output must be bounded JSON text')
    try:
        return json.loads(output, object_pairs_hook=_json_object)
    except ValueError as exc:
        raise ValueError('Provider returned invalid JSON annotations') from exc
