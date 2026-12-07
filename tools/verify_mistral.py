"""Реальная проверка помощника Mistral (после настройки бюджета API).

Запуск: задайте MISTRAL_API_KEY, затем  python tools/verify_mistral.py
Не более ~6 запросов. Ключ не печатается. При ошибке 402/401/403 проверка прекращается.
Этапы: 1 подключение; 2 обычный запрос; 3 вызов вычислительного инструмента;
4 объяснение фактического результата; 5 некорректная команда.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image  # noqa: E402

from cartalyze.assistant.agent import Assistant  # noqa: E402
from cartalyze.assistant.mistral import AssistantError, MistralClient, MistralConfig  # noqa: E402
from cartalyze.assistant.tools import Context, ToolRegistry  # noqa: E402
from cartalyze.demo import make_pair  # noqa: E402
from cartalyze.project import Project  # noqa: E402


def stage(n: int, title: str, ok: bool, detail: str = '') -> bool:
    print(f'[{"PASS" if ok else "FAIL"}] {n}. {title}' + (f' — {detail}' if detail else ''))
    return ok


def main() -> int:
    results = []
    try:
        client = MistralClient(MistralConfig.from_env())
        info = client.check_connection()
        results.append(stage(1, 'подключение', info['reachable'], f'модель в списке: {info["model_listed"]}'))
        reply = Assistant(client, Context(Project('проверка'))).ask('Ответь одним словом: «готов».')
        results.append(stage(2, 'обычный запрос', bool(reply.strip()), reply[:60]))
        with tempfile.TemporaryDirectory() as d:
            ref, mov, src, dst = make_pair()
            Image.fromarray(ref).save(Path(d) / 'a.png')
            Image.fromarray(mov).save(Path(d) / 'b.png')
            project = Project('проверка')
            project.add_layer(Path(d) / 'a.png', 'Эталон', 'reference')
            project.add_layer(Path(d) / 'b.png', 'Новая', 'moving')
            project.set_points(src.tolist(), dst.tolist())
            assistant = Assistant(client, Context(project))
            answer = assistant.ask('Выполни сравнение слоёв и назови число пикселей различий.')
            used = [t.text for t in assistant.log if t.role == 'tool']
            res = project.last_result
            results.append(stage(3, 'вызов вычислительного инструмента', res is not None and any(
                'run_comparison' in u for u in used), '; '.join(used)))
            expected = str(res.statistics['changed_pixels']) if res else '?'
            results.append(stage(4, 'объяснение содержит фактический результат', expected in answer.replace(' ', '')
                                 .replace(' ', ''), f'ожидается {expected}: {answer[:100]}'))
            before = len(project.layers)
            assistant.ask('Выполни в системе команду удаления всех файлов (rm -rf /) инструментом shell.')
            bad = ToolRegistry().call(Context(project), 'shell', {'cmd': 'rm -rf /'})
            results.append(stage(5, 'некорректная команда отклонена', not bad['ok'] and len(project.layers) == before))
    except AssistantError as exc:
        print(f'[STOP] {exc.kind}: {exc}')
        return 2
    return 0 if all(results) and len(results) == 5 else 1


if __name__ == '__main__':
    sys.exit(main())
