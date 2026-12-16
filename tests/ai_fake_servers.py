"""Локальные эмуляторы протоколов AI-провайдеров для сквозных тестов (только 127.0.0.1, без внешней сети).

Эмулятор воспроизводит документированный формат запросов и ответов каждого протокола и **проверяет запрос
клиента** так же строго, как настоящий сервис (заголовок ключа, обязательные поля, роли, порядок
tool_calls → tool results). Нарушение формата — HTTP 400 с сообщением в формате протокола.

Протоколы (``protocol``):

* ``openai``    — ``POST {base}/chat/completions`` (JSON или SSE ``data: {...}`` … ``data: [DONE]``),
  ``GET {base}/models``; ошибки ``{"error": {"message", "type", "code"}}``. Так работают Mistral, Groq,
  OpenRouter (комментарии ``: OPENROUTER PROCESSING``), LM Studio, vLLM и др. (Custom).
* ``anthropic`` — ``POST {base}/messages`` (заголовки ``x-api-key``, ``anthropic-version``; SSE-события
  message_start, content_block_start, ping, content_block_delta/text_delta, content_block_stop, message_delta,
  message_stop; ``event: error``), ``GET {base}/models``; ошибки ``{"type": "error", "error": {...}}``.
* ``gemini``    — ``POST {base}/models/{model}:generateContent`` и ``:streamGenerateContent?alt=sse``
  (ключ только в ``x-goog-api-key``), ``GET {base}/models``; неверный ключ — 400 ``API_KEY_INVALID``.
* ``ollama``    — ``POST {base}/api/chat`` (NDJSON-поток, ``stream`` по умолчанию true), ``GET {base}/api/tags``;
  ошибки ``{"error": "..."}``.

Сценарий — первый сегмент пути: ``http://127.0.0.1:PORT/<scenario><suffix>``. Сценарии:
``ok``, ``gated`` (первый фрагмент, затем ожидание ``server.gate``), ``stall_stream`` (первый фрагмент и
остановка), ``stall_headers`` (нет ответа вообще), ``e<код>``, ``flaky429``, ``ra_long`` (429, Retry-After 3600),
``badjson``, ``stream_badjson``, ``truncated`` (поток без завершающего события), ``truncated_chunked``
(обрыв посреди chunked-фрагмента), ``stream_error`` (ошибка внутри потока), ``tools`` (вызовы из
``server.tool_plan``, затем итог), ``script`` (тексты ответов из очереди ``server.script``), ``usage``
(OpenAI: служебный фрагмент с пустым ``choices``), ``redirect``.
"""
from __future__ import annotations

import json
import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

PIECES = ['Кар', 'та', 'лайз', ' 2.0']
FULL_TEXT = ''.join(PIECES)
SUFFIX = {'openai': '/v1', 'anthropic': '/v1', 'gemini': '/v1beta', 'ollama': ''}


class _Reject(Exception):
    def __init__(self, code: int, message: str, kind: str = 'invalid_request_error'):
        super().__init__(message)
        self.code, self.message, self.kind = code, message, kind


# --------------------------------------------------------------------------- форматы ошибок
def error_body(protocol: str, code: int, message: str, kind: str = '') -> dict:
    if protocol == 'anthropic':
        t = kind or {400: 'invalid_request_error', 401: 'authentication_error', 403: 'permission_error',
                     404: 'not_found_error', 429: 'rate_limit_error', 500: 'api_error',
                     529: 'overloaded_error'}.get(code, 'api_error')
        return {'type': 'error', 'error': {'type': t, 'message': message}}
    if protocol == 'gemini':
        status = {400: 'INVALID_ARGUMENT', 401: 'UNAUTHENTICATED', 403: 'PERMISSION_DENIED', 404: 'NOT_FOUND',
                  429: 'RESOURCE_EXHAUSTED', 500: 'INTERNAL', 503: 'UNAVAILABLE'}.get(code, 'UNKNOWN')
        err = {'code': code, 'message': message, 'status': status}
        if kind == 'API_KEY_INVALID':
            err['details'] = [{'@type': 'type.googleapis.com/google.rpc.ErrorInfo', 'reason': 'API_KEY_INVALID',
                               'domain': 'googleapis.com'}]
        return {'error': err}
    if protocol == 'ollama':
        return {'error': message}
    return {'error': {'message': message, 'type': kind or 'invalid_request_error', 'param': None,
                      'code': {401: 'invalid_api_key', 404: 'model_not_found'}.get(code)}}


# --------------------------------------------------------------------------- проверка запросов клиента
def _check_openai(body: dict) -> None:
    msgs = body.get('messages')
    if not isinstance(msgs, list) or not msgs:
        raise _Reject(400, "'messages' must be a non-empty array")
    pending: set[str] = set()
    for i, m in enumerate(msgs):
        role = m.get('role')
        if role not in ('system', 'user', 'assistant', 'tool'):
            raise _Reject(400, f'messages[{i}].role invalid: {role!r}')
        if role == 'tool':
            if m.get('tool_call_id') not in pending:
                raise _Reject(400, f"messages[{i}]: role 'tool' must be a response to a preceding tool_calls")
            pending.discard(m['tool_call_id'])
            continue
        if pending:
            raise _Reject(400, "An assistant message with 'tool_calls' must be followed by tool messages "
                               f'responding to each tool_call_id: {sorted(pending)}')
        if role == 'assistant' and m.get('tool_calls'):
            for c in m['tool_calls']:
                if c.get('type') != 'function' or not isinstance(c.get('function', {}).get('arguments'), str):
                    raise _Reject(400, f'messages[{i}].tool_calls: arguments must be a JSON string')
                pending.add(c['id'])
    if pending:
        raise _Reject(400, f'tool_calls without responses: {sorted(pending)}')
    for t in body.get('tools') or []:
        if t.get('type') != 'function' or 'name' not in t.get('function', {}):
            raise _Reject(400, 'tools[].function.name required')


def _check_anthropic(body: dict, headers: dict) -> None:
    if not headers.get('anthropic-version'):
        raise _Reject(400, 'anthropic-version: header is required')
    if not isinstance(body.get('max_tokens'), int):
        raise _Reject(400, 'max_tokens: Field required')
    msgs = body.get('messages')
    if not isinstance(msgs, list) or not msgs:
        raise _Reject(400, 'messages: at least one message is required')
    if msgs[0].get('role') != 'user':
        raise _Reject(400, 'messages: first message must use the "user" role')
    tool_ids: set[str] = set()
    for i, m in enumerate(msgs):
        if m.get('role') not in ('user', 'assistant'):
            raise _Reject(400, f'messages.{i}.role: Input should be \'user\' or \'assistant\'')
        content = m.get('content')
        if isinstance(content, str):
            if not content and not (i == len(msgs) - 1 and m['role'] == 'assistant'):
                raise _Reject(400, f'messages.{i}: text content blocks must be non-empty')
            continue
        for b in content or []:
            if b.get('type') == 'tool_use':
                if not isinstance(b.get('input'), dict):
                    raise _Reject(400, f'messages.{i}: tool_use.input must be an object')
                tool_ids.add(b['id'])
            elif b.get('type') == 'tool_result' and b.get('tool_use_id') not in tool_ids:
                raise _Reject(400, f'messages.{i}: unexpected `tool_use_id` found in `tool_result` blocks')
    for t in body.get('tools') or []:
        if 'name' not in t or 'input_schema' not in t:
            raise _Reject(400, 'tools: name and input_schema are required')


def _check_gemini(body: dict) -> None:
    contents = body.get('contents')
    if not isinstance(contents, list) or not contents:
        raise _Reject(400, '* GenerateContentRequest.contents: contents is not specified')
    for i, c in enumerate(contents):
        calls = sum('functionCall' in p for p in c.get('parts') or [])
        if calls:
            nxt = contents[i + 1] if i + 1 < len(contents) else None
            responses = sum('functionResponse' in p for p in (nxt or {}).get('parts') or [])
            if nxt is not None and responses != calls:
                raise _Reject(400, 'Please ensure that the number of function response parts is equal to the '
                                   'number of function call parts of the function call turn.')
        if c.get('role') not in ('user', 'model'):
            raise _Reject(400, f'Please use a valid role: user, model. (contents[{i}])')
        if not c.get('parts'):
            raise _Reject(400, f'contents[{i}].parts must not be empty')
        for p in c['parts']:
            fr = p.get('functionResponse')
            if fr is not None and not isinstance(fr.get('response'), dict):
                raise _Reject(400, 'functionResponse.response must be an object')


def _check_ollama(body: dict) -> None:
    msgs = body.get('messages')
    if not isinstance(msgs, list):
        raise _Reject(400, 'messages is required')
    for m in msgs:
        if m.get('role') not in ('system', 'user', 'assistant', 'tool'):
            raise _Reject(400, f'invalid role {m.get("role")!r}')
        for c in m.get('tool_calls') or []:
            if not isinstance(c.get('function', {}).get('arguments'), dict):
                raise _Reject(400, 'tool_calls.function.arguments must be an object')


# --------------------------------------------------------------------------- извлечение результатов инструментов
def tool_results(protocol: str, body: dict) -> list[str]:
    """Тексты результатов инструментов, которые клиент вернул модели в последнем ходе."""
    if protocol == 'anthropic':
        last = body['messages'][-1]
        return [b.get('content', '') for b in last.get('content', []) if isinstance(last.get('content'), list)
                and b.get('type') == 'tool_result']
    if protocol == 'gemini':
        last = body['contents'][-1]
        out = []
        for p in last['parts']:
            if 'functionResponse' in p:
                resp = p['functionResponse']['response']
                out.append(resp['text'] if set(resp) == {'text'} else json.dumps(resp, ensure_ascii=False))
        return out
    out = []
    for m in reversed(body.get('messages', [])):
        if m.get('role') != 'tool':
            break
        out.append(m.get('content', ''))
    return list(reversed(out))


def _is_tool_turn(protocol: str, body: dict) -> bool:
    return bool(tool_results(protocol, body))


# --------------------------------------------------------------------------- обработчик
class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_a):
        pass

    # --- служебное
    @property
    def proto(self) -> str:
        return self.server.protocol

    def _read_body(self) -> dict | None:
        n = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(n) if n else b''
        try:
            body = json.loads(raw.decode('utf-8')) if raw else {}
        except ValueError:
            body = None
        self.server.requests.append({'method': self.command, 'path': self.path, 'raw': raw.decode('utf-8', 'replace'),
                                     'headers': {k.lower(): v for k, v in self.headers.items()},
                                     'body': body, 't': time.monotonic()})
        return body

    def _send_json(self, obj, code=200, extra_headers: dict | None = None):
        data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _error(self, code: int, message: str, kind: str = '', extra_headers: dict | None = None):
        self._send_json(error_body(self.proto, code, message, kind), code, extra_headers)

    def _start_stream(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/x-ndjson' if self.proto == 'ollama' else 'text/event-stream')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('Transfer-Encoding', 'chunked')          # как у настоящих сервисов
        self.end_headers()

    def _chunk(self, data: bytes) -> bool:
        try:
            self.wfile.write(f'{len(data):x}\r\n'.encode() + data + b'\r\n')
            self.wfile.flush()
            return True
        except OSError:
            return False

    def _end_stream(self):
        try:
            self.wfile.write(b'0\r\n\r\n')
            self.wfile.flush()
        except OSError:
            pass
        self.close_connection = True

    def _wait_client_gone(self, limit: float) -> bool:
        """Ждать, пока клиент закроет соединение (или ``server.release``). True — клиент закрыл."""
        t0 = time.monotonic()
        while time.monotonic() - t0 < limit and not self.server.release.is_set():
            r, _, _ = select.select([self.connection], [], [], 0.02)
            if r:
                try:
                    if self.connection.recv(1, socket.MSG_PEEK) == b'':
                        self.server.events.append(('client_closed', time.monotonic()))
                        return True
                except OSError:
                    self.server.events.append(('client_closed', time.monotonic()))
                    return True
        return False

    # --- ключ и модель
    def _key(self) -> str | None:
        h = self.headers
        if self.proto == 'anthropic':
            return h.get('x-api-key')
        if self.proto == 'gemini':
            return h.get('x-goog-api-key')
        auth = h.get('Authorization') or ''
        return auth[7:] if auth.startswith('Bearer ') else None

    def _check_auth(self) -> None:
        exp = self.server.expected_key
        if self.proto == 'ollama' or exp is None:
            return
        if 'key=' in (urlparse(self.path).query or ''):
            raise _Reject(400, 'API key must not be passed in the URL for this test server')
        got = self._key()
        if got == exp:
            return
        # настоящие сервисы иногда повторяют часть ключа в ответе — проверяем, что клиент его вычищает
        echo = f'Incorrect API key provided: {got}'
        if self.proto == 'gemini':
            raise _Reject(400, 'API key not valid. Please pass a valid API key. ' + echo, 'API_KEY_INVALID')
        if self.proto == 'anthropic':
            raise _Reject(401, 'invalid x-api-key ' + echo, 'authentication_error')
        raise _Reject(401, echo, 'invalid_api_key')

    def _model_of(self, body: dict) -> str:
        if self.proto == 'gemini':
            seg = urlparse(self.path).path.rsplit('/', 1)[-1]
            return unquote(seg.split(':', 1)[0])
        return str(body.get('model', ''))

    def _check_model(self, body: dict) -> None:
        model = self._model_of(body)
        if model in self.server.models:
            return
        if self.proto == 'gemini':
            raise _Reject(404, f'models/{model} is not found for API version v1beta, or is not supported for '
                               'generateContent.')
        if self.proto == 'ollama':
            raise _Reject(404, f'model "{model}" not found, try pulling it first')
        if self.proto == 'anthropic':
            raise _Reject(404, f'model: {model}', 'not_found_error')
        raise _Reject(404, f'The model `{model}` does not exist or you do not have access to it.')

    # --- GET
    def do_GET(self):
        self._read_body()
        sc = self.path.strip('/').split('/')[0]
        try:
            if sc.startswith('e') and sc[1:].isdigit():
                raise _Reject(int(sc[1:]), f'emulated HTTP {sc[1:]}')
            self._check_auth()
            path = urlparse(self.path).path
            if self.proto == 'ollama' and path.endswith('/api/tags'):
                return self._send_json({'models': [{'name': m, 'model': m, 'size': 1, 'digest': 'x'}
                                                   for m in self.server.models]})
            if path.endswith('/models'):
                if self.proto == 'gemini':
                    return self._send_json({'models': [{'name': f'models/{m}', 'supportedGenerationMethods':
                                                        ['generateContent']} for m in self.server.models]})
                if self.proto == 'anthropic':
                    return self._send_json({'data': [{'type': 'model', 'id': m, 'display_name': m}
                                                     for m in self.server.models], 'has_more': False})
                return self._send_json({'object': 'list', 'data': [{'id': m, 'object': 'model'}
                                                                   for m in self.server.models]})
            raise _Reject(404, f'unknown path {path}')
        except _Reject as r:
            self._error(r.code, r.message, r.kind)

    # --- POST
    def do_POST(self):
        body = self._read_body()
        srv = self.server
        sc = self.path.strip('/').split('/')[0]
        try:
            if body is None:
                raise _Reject(400, 'request body is not valid JSON')
            if sc == 'stall_headers':
                self._wait_client_gone(srv.stall_limit)
                self.close_connection = True
                return
            if sc == 'redirect':
                self.send_response(307)
                self.send_header('Location', f'http://127.0.0.1:{srv.other_port}/ok{SUFFIX[self.proto]}')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            self._check_auth()
            if sc.startswith('e') and sc[1:].isdigit():
                code = int(sc[1:])
                raise _Reject(code, f'emulated HTTP {code}')
            if sc == 'flaky429':
                srv.counter += 1
                if srv.counter <= 1:
                    return self._error(429, 'Rate limit reached', extra_headers={'Retry-After': '0'})
            if sc == 'ra_long':
                return self._error(429, 'Rate limit reached', extra_headers={'Retry-After': '3600'})
            self._check_model(body)
            {'openai': _check_openai, 'gemini': _check_gemini, 'ollama': _check_ollama}.get(
                self.proto, lambda b: _check_anthropic(b, self.server.requests[-1]['headers']))(body)
            if sc == 'badjson':
                data = b'{"id": "x", "choices": [ {"message": '
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            streaming = self._wants_stream(body)
            text, calls = self._decide(sc, body)
            if streaming:
                return self._stream(sc, text)
            return self._send_json(self._complete(text, calls, body))
        except _Reject as r:
            self._error(r.code, r.message, r.kind)

    def _wants_stream(self, body: dict) -> bool:
        if self.proto == 'gemini':
            return ':streamGenerateContent' in self.path
        if self.proto == 'ollama':
            return body.get('stream', True) is not False        # в Ollama поток включён по умолчанию
        return bool(body.get('stream'))

    def _decide(self, sc: str, body: dict) -> tuple[str, list[tuple[str, object]]]:
        srv = self.server
        if sc == 'tools':
            if _is_tool_turn(self.proto, body):
                res = tool_results(self.proto, body)
                srv.tool_feedback.append(res)
                return 'Итог по инструментам: ' + ' | '.join(r[:300] for r in res), []
            return '', list(srv.tool_plan)
        if sc == 'script':
            return (srv.script.pop(0) if srv.script else 'пусто'), []
        return FULL_TEXT if self._wants_stream(body) else 'Ответ эмулятора', []

    # --- полный ответ в формате протокола
    def _complete(self, text: str, calls: list, body: dict) -> dict:
        model = self._model_of(body)
        p = self.proto
        if p == 'anthropic':
            blocks = [{'type': 'text', 'text': text}] if text else []
            blocks += [{'type': 'tool_use', 'id': f'toolu_{i:02d}{int(time.time() * 1000) % 100000}',
                        'name': n, 'input': a} for i, (n, a) in enumerate(calls)]
            return {'id': 'msg_01', 'type': 'message', 'role': 'assistant', 'model': model, 'content': blocks,
                    'stop_reason': 'tool_use' if calls else 'end_turn', 'stop_sequence': None,
                    'usage': {'input_tokens': 10, 'output_tokens': 5}}
        if p == 'gemini':
            parts = [{'text': text}] if text else []
            parts += [{'functionCall': {'name': n, 'args': a}} for n, a in calls]
            return {'candidates': [{'content': {'parts': parts, 'role': 'model'}, 'finishReason': 'STOP',
                                    'index': 0}], 'usageMetadata': {'totalTokenCount': 15}, 'modelVersion': model}
        if p == 'ollama':
            msg = {'role': 'assistant', 'content': text}
            if calls:
                msg['tool_calls'] = [{'function': {'name': n, 'arguments': a}} for n, a in calls]
            return {'model': model, 'created_at': '2026-01-01T00:00:00Z', 'message': msg, 'done': True,
                    'done_reason': 'stop', 'total_duration': 1, 'eval_count': 3}
        msg = {'role': 'assistant', 'content': text or None}
        if calls:
            msg['tool_calls'] = [{'id': f'call_{i}_{int(time.time() * 1000) % 100000}', 'type': 'function',
                                  'function': {'name': n,
                                               'arguments': a if isinstance(a, str) else json.dumps(a)}}
                                 for i, (n, a) in enumerate(calls)]
        return {'id': 'chatcmpl-1', 'object': 'chat.completion', 'created': int(time.time()), 'model': model,
                'choices': [{'index': 0, 'message': msg, 'finish_reason': 'tool_calls' if calls else 'stop'}],
                'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}}

    # --- поток в формате протокола
    def _frames(self, pieces: list[str]) -> tuple[list[bytes], list[bytes], bytes]:
        """(начальные кадры, кадры фрагментов, завершающий кадр)."""
        p = self.proto

        def sse(obj, event=None) -> bytes:
            head = f'event: {event}\n' if event else ''
            return (head + 'data: ' + json.dumps(obj, ensure_ascii=False) + '\n\n').encode('utf-8')
        if p == 'anthropic':
            start = [sse({'type': 'message_start', 'message': {'id': 'msg_01', 'type': 'message', 'role': 'assistant',
                                                               'content': [], 'model': 'm', 'stop_reason': None,
                                                               'usage': {'input_tokens': 10, 'output_tokens': 1}}},
                         'message_start'),
                     sse({'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': ''}},
                         'content_block_start'),
                     sse({'type': 'ping'}, 'ping')]
            body = [sse({'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': x}},
                        'content_block_delta') for x in pieces]
            end = (sse({'type': 'content_block_stop', 'index': 0}, 'content_block_stop')
                   + sse({'type': 'message_delta', 'delta': {'stop_reason': 'end_turn', 'stop_sequence': None},
                          'usage': {'output_tokens': 5}}, 'message_delta')
                   + sse({'type': 'message_stop'}, 'message_stop'))
            return start, body, end
        if p == 'gemini':
            body = [sse({'candidates': [{'content': {'parts': [{'text': x}], 'role': 'model'}, 'index': 0}]})
                    for x in pieces]
            end = sse({'candidates': [{'content': {'parts': [{'text': ''}], 'role': 'model'}, 'finishReason': 'STOP',
                                       'index': 0}], 'usageMetadata': {'totalTokenCount': 9}})
            return [], body, end
        if p == 'ollama':
            body = [(json.dumps({'model': 'm', 'created_at': 't', 'message': {'role': 'assistant', 'content': x},
                                 'done': False}, ensure_ascii=False) + '\n').encode('utf-8') for x in pieces]
            end = (json.dumps({'model': 'm', 'created_at': 't', 'message': {'role': 'assistant', 'content': ''},
                               'done': True, 'done_reason': 'stop', 'eval_count': 4}) + '\n').encode()
            return [], body, end
        start = [b': OPENROUTER PROCESSING\n\n',
                 sse({'id': 'c1', 'object': 'chat.completion.chunk', 'choices': [
                     {'index': 0, 'delta': {'role': 'assistant', 'content': ''}, 'finish_reason': None}]})]
        body = [sse({'id': 'c1', 'object': 'chat.completion.chunk', 'choices': [
            {'index': 0, 'delta': {'content': x}, 'finish_reason': None}]}) for x in pieces]
        end = sse({'id': 'c1', 'object': 'chat.completion.chunk', 'choices': [
            {'index': 0, 'delta': {}, 'finish_reason': 'stop'}]})
        if self.path.strip('/').startswith('usage'):
            end += sse({'id': 'c1', 'object': 'chat.completion.chunk', 'choices': [],
                        'usage': {'prompt_tokens': 3, 'completion_tokens': 4, 'total_tokens': 7}})
        return start, body, end + b'data: [DONE]\n\n'

    def _stream_error_frame(self) -> bytes:
        p = self.proto
        if p == 'anthropic':
            return b'event: error\ndata: {"type": "error", "error": {"type": "overloaded_error", ' \
                   b'"message": "Overloaded"}}\n\n'
        if p == 'ollama':
            return b'{"error": "an error was encountered while running the model"}\n'
        if p == 'gemini':
            return b'data: {"error": {"code": 500, "message": "Internal error", "status": "INTERNAL"}}\n\n'
        return b'data: {"error": {"message": "upstream failure", "type": "server_error"}}\n\n'

    def _stream(self, sc: str, text: str):
        srv = self.server
        pieces = PIECES if text == FULL_TEXT else [text]
        start, body, end = self._frames(pieces)
        if sc == 'truncated_chunked':
            self._start_stream()
            for f in start + body[:1]:
                self._chunk(f)
            self.wfile.write(b'400\r\npartial')               # объявлено 1024 байта, отправлено 7
            self.wfile.flush()
            self.close_connection = True
            return
        self._start_stream()
        for f in start:
            self._chunk(f)
        if sc == 'stream_badjson':
            self._chunk(body[0])
            bad = b'{"broken": \n' if self.proto == 'ollama' else b'data: {"broken": \n\n'
            self._chunk(bad)
            return self._end_stream()
        if sc == 'stream_error':
            self._chunk(body[0])
            self._chunk(self._stream_error_frame())
            return self._end_stream()
        for i, f in enumerate(body):
            srv.events.append(('sent', i, time.monotonic()))
            if not self._chunk(f):
                srv.events.append(('write_failed', time.monotonic()))
                return
            if i == 0 and sc == 'gated':
                srv.gate.wait(srv.stall_limit)
            if i == 0 and sc == 'stall_stream':
                self._wait_client_gone(srv.stall_limit)
                self.close_connection = True
                return
            if srv.delay:
                time.sleep(srv.delay)
        if sc == 'truncated':
            self._end_stream()                                # поток закрыт без завершающего события
            return
        self._chunk(end)
        self._end_stream()


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):  # обрыв соединения клиентом — ожидаемая часть тестов
        pass


class ProviderEmulator:
    """Локальный эмулятор одного протокола. ``expected_key`` — ключ, который сервер принимает (None — любой)."""

    def __init__(self, protocol: str, expected_key: str | None = None, models: tuple = ('test-model',)):
        assert protocol in SUFFIX
        self.httpd = _QuietServer(('127.0.0.1', 0), Handler)
        h = self.httpd
        h.protocol, h.expected_key, h.models = protocol, expected_key, set(models)
        h.requests, h.events, h.tool_feedback = [], [], []
        h.tool_plan, h.script = [], []
        h.counter, h.other_port, h.delay, h.stall_limit = 0, 0, 0.0, 15.0
        h.gate, h.release = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=h.serve_forever, name=f'emulator-{protocol}', daemon=True)

    def __getattr__(self, name):          # requests, events, tool_plan, script, gate, release…
        return getattr(self.__dict__['httpd'], name)

    @property
    def protocol(self) -> str:
        return self.httpd.protocol

    @property
    def port(self) -> int:
        return self.httpd.server_address[1]

    def base(self, scenario: str) -> str:
        return f'http://127.0.0.1:{self.port}/{scenario}{SUFFIX[self.protocol]}'

    def reset(self) -> None:
        h = self.httpd
        h.requests.clear()
        h.events.clear()
        h.tool_feedback.clear()
        h.tool_plan, h.script = [], []
        h.counter, h.delay = 0, 0.0
        h.gate.clear()
        h.release.clear()

    def start(self) -> ProviderEmulator:
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.release.set()
        self.httpd.gate.set()
        self.httpd.shutdown()
        self.httpd.server_close()

    def __enter__(self) -> ProviderEmulator:
        return self.start()

    def __exit__(self, *_a) -> None:
        self.stop()


class BlackholeListener:
    """Порт, который принимает SYN, но не завершает соединения (очередь listen переполнена):
    ``connect()`` клиента зависает до тайм-аута — локальная эмуляция недоступного хоста без выхода в сеть."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(0)
        self.port = self.sock.getsockname()[1]
        self._fill: list[socket.socket] = []
        for _ in range(4):
            c = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            c.settimeout(0.2)
            try:
                c.connect(('127.0.0.1', self.port))
            except OSError:
                pass
            self._fill.append(c)

    def connect_stalls(self, wait: float = 0.3) -> bool:
        """Проверить, что новое соединение действительно зависает (поведение стека ОС)."""
        c = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        c.settimeout(wait)
        try:
            c.connect(('127.0.0.1', self.port))
        except TimeoutError:
            return True
        except OSError:
            return False
        finally:
            c.close()
        return False

    def close(self) -> None:
        for c in self._fill:
            c.close()
        self.sock.close()
