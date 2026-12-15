"""Локальный тестовый HTTP-сервер протоколов AI-провайдеров (только 127.0.0.1, без внешней сети).

Сценарий задаётся первым сегментом пути: ``http://127.0.0.1:PORT/<scenario>/v1``.
Сервер записывает полученные запросы (путь, заголовки, тело) в ``server.requests``.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _tool_round(body: dict) -> dict:
    """OpenAI-совместимый ответ: сначала вызов run_comparison, после результата — итог со ссылкой на result_id."""
    msgs = body.get('messages', [])
    last = msgs[-1] if msgs else {}
    if last.get('role') == 'tool':
        content = last.get('content', '')
        rid = ''
        try:
            inner = content.split('\n', 1)[1].rsplit('\n', 1)[0]
            rid = json.loads(inner).get('result_id', '')
        except (IndexError, ValueError):
            pass
        return {'choices': [{'message': {'role': 'assistant',
                                         'content': f'Сравнение выполнено, см. result_id={rid}.'}}]}
    return {'choices': [{'message': {'role': 'assistant', 'content': None, 'tool_calls': [
        {'id': 'call_cmp_1', 'type': 'function',
         'function': {'name': 'run_comparison', 'arguments': json.dumps({'method': 'baseline', 'threshold': 20})}}]}}]}


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_a):  # тишина в тестах
        pass

    def _record(self) -> dict:
        n = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(n) if n else b''
        try:
            body = json.loads(raw.decode('utf-8')) if raw else {}
        except ValueError:
            body = {}
        self.server.requests.append({'method': self.command, 'path': self.path,
                                     'headers': {k.lower(): v for k, v in self.headers.items()}, 'body': body})
        return body

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _raw(self, data: bytes, code=200, ctype='application/json'):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _stream(self, chunks: list[bytes], ctype='text/event-stream', delay=0.0, close_early=False):
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Connection', 'close')
        self.end_headers()
        for c in chunks:
            try:
                self.wfile.write(c)
                self.wfile.flush()
            except OSError:
                return
            if delay:
                time.sleep(delay)
        if close_early:
            self.close_connection = True
        self.close_connection = True

    def do_GET(self):
        self._record()
        sc = self.path.strip('/').split('/')[0]
        if sc.startswith('e') and sc[1:].isdigit():
            return self._json({'error': 'x'}, int(sc[1:]))
        if sc == 'ollama' and self.path.endswith('/api/tags'):
            return self._json({'models': [{'name': 'llama3.2:3b'}, {'name': 'qwen2.5:7b'}]})
        if sc == 'gemini':
            return self._json({'models': [{'name': 'models/gemini-test'}]})
        if sc == 'badjson':
            return self._raw(b'{not json')
        if sc == 'redirect':
            self.send_response(302)
            self.send_header('Location', f'http://127.0.0.1:{self.server.other_port}/ok/v1/models')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if self.path.endswith('/models'):
            return self._json({'data': [{'id': 'test-model'}, {'id': 'other'}]})
        return self._json({'error': 'not found'}, 404)

    def do_POST(self):
        body = self._record()
        sc = self.path.strip('/').split('/')[0]
        srv = self.server
        if sc.startswith('e') and sc[1:].isdigit():
            return self._json({'error': {'message': 'test'}}, int(sc[1:]))
        if sc == 'flaky429':
            srv.counter += 1
            if srv.counter <= 1:
                return self._json({'error': 'rate'}, 429)
            return self._json({'choices': [{'message': {'role': 'assistant', 'content': 'после повтора'}}]})
        if sc == 'slow':
            time.sleep(1.5)
            return self._json({'choices': [{'message': {'role': 'assistant', 'content': 'поздно'}}]})
        if sc == 'badjson':
            return self._raw(b'{"choices": [ broken')
        if sc == 'redirect':
            self.send_response(307)
            self.send_header('Location', f'http://127.0.0.1:{srv.other_port}/ok/v1/chat/completions')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if sc == 'tools':
            return self._json(_tool_round(body))
        if sc in ('ok', 'sse', 'sse_broken', 'sse_slow'):
            if body.get('stream'):
                pieces = ['Кар', 'та', 'лайз']
                chunks = [f'data: {json.dumps({"choices": [{"delta": {"content": p}}]})}\n\n'.encode() for p in pieces]
                if sc == 'sse_broken':
                    return self._stream(chunks[:2])
                if sc == 'sse_slow':
                    return self._stream(chunks * 40 + [b'data: [DONE]\n\n'], delay=0.05)
                return self._stream(chunks + [b': comment\n\n', b'data: [DONE]\n\n'])
            return self._json({'choices': [{'message': {'role': 'assistant', 'content': 'привет'}}]})
        if sc == 'ollama':
            if body.get('stream'):
                lines = [json.dumps({'message': {'content': p}, 'done': False}) + '\n' for p in ('Ол', 'лама')]
                lines.append(json.dumps({'message': {'content': ''}, 'done': True}) + '\n')
                return self._stream([x.encode() for x in lines], ctype='application/x-ndjson')
            if body.get('tools') and body['messages'][-1]['role'] == 'user':
                return self._json({'message': {'role': 'assistant', 'content': '', 'tool_calls': [
                    {'function': {'name': 'list_layers', 'arguments': {}}}]}, 'done': True})
            return self._json({'message': {'role': 'assistant', 'content': 'ответ ollama'}, 'done': True})
        if sc == 'anthropic':
            if body.get('stream'):
                ev = [('message_start', {'type': 'message_start'}),
                      ('content_block_delta', {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': 'Ан'}}),
                      ('content_block_delta', {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': 'тропик'}}),
                      ('message_stop', {'type': 'message_stop'})]
                return self._stream([f'event: {e}\ndata: {json.dumps(d)}\n\n'.encode() for e, d in ev])
            if body.get('tools'):
                return self._json({'content': [{'type': 'text', 'text': 'вызываю'},
                                               {'type': 'tool_use', 'id': 'tu_1', 'name': 'list_layers', 'input': {}}]})
            return self._json({'content': [{'type': 'text', 'text': 'ответ anthropic'}]})
        if sc == 'gemini':
            if 'streamGenerateContent' in self.path:
                c1 = {'candidates': [{'content': {'parts': [{'text': 'Джем'}]}}]}
                c2 = {'candidates': [{'content': {'parts': [{'text': 'ини'}]}, 'finishReason': 'STOP'}]}
                return self._stream([f'data: {json.dumps(c)}\n\n'.encode() for c in (c1, c2)])
            if body.get('tools'):
                return self._json({'candidates': [{'content': {'parts': [
                    {'functionCall': {'name': 'list_layers', 'args': {}}}]}}]})
            return self._json({'candidates': [{'content': {'parts': [{'text': 'ответ gemini'}]}}]})
        return self._json({'error': 'not found'}, 404)


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):  # обрыв соединения клиентом — ожидаемая часть тестов
        pass


class FakeServer:
    def __init__(self) -> None:
        self.httpd = _QuietServer(('127.0.0.1', 0), Handler)
        self.httpd.daemon_threads = True
        self.httpd.requests = []
        self.httpd.counter = 0
        self.httpd.other_port = 0
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return self.httpd.server_address[1]

    @property
    def requests(self) -> list[dict]:
        return self.httpd.requests

    def base(self, scenario: str, suffix: str = '/v1') -> str:
        return f'http://127.0.0.1:{self.port}/{scenario}{suffix}'

    def __enter__(self) -> FakeServer:
        self.thread.start()
        return self

    def __exit__(self, *_a) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
