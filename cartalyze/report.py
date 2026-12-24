"""Понятный отчёт о сравнении двух карт (2.1): сводка простым языком и самодостаточный HTML.

``plain_summary`` — те же формулировки, что на шаге «Изменения» простого интерфейса; ``build_report`` —
HTML с картинками в base64 (открывается в любом браузере, печатается в PDF). Числа берутся только из результата
анализа; ничего не дорисовывается и не округляется до «красивых» значений.
"""
from __future__ import annotations

import base64
import html
import io
import time
from pathlib import Path

import numpy as np
from PIL import Image

from . import __version__

REGISTRATION_TITLES = {'manual': 'по опорным точкам', 'orb': 'автоматически (ORB)', 'sift': 'автоматически (SIFT)',
                       'saved': 'сохранённым преобразованием', 'georef': 'по координатам (геопривязке)'}
METHOD_TITLES = {'baseline': 'простое сравнение цвета', 'refined': 'сравнение с подавлением мелкого шума',
                 'matched': 'сравнение с учётом интерполяции', 'adaptive': 'сравнение с адаптивным порогом',
                 'robust': 'устойчивое сравнение (не реагирует на яркость и цвет печати)'}
PHOTOMETRIC_TITLES = {'none': 'нет', 'robust': 'яркость и контраст', 'histogram': 'выравнивание гистограмм'}


def fmt_area(m2: float | None) -> str:
    """Площадь: м² до 1 га, гектары до 1 км², далее км² (запятая — десятичный разделитель)."""
    if m2 is None:
        return '—'
    if m2 < 10_000:
        s = f'{m2:,.0f} м²'
    elif m2 < 1_000_000:
        s = f'{m2 / 10_000:,.2f} га'
    else:
        s = f'{m2 / 1_000_000:,.2f} км²'
    return s.replace(',', ' ').replace('.', ',')


def fmt_pct(fraction: float | None) -> str:
    if fraction is None:
        return '—'
    v = fraction * 100
    return (f'{v:.1f} %' if v >= 1 or v == 0 else f'{v:.2f} %').replace('.', ',')


def alignment_quality(result) -> tuple[str, str]:
    """(уровень 'good'|'fair'|'poor'|'unknown', фраза) — качество совмещения по RMSE и способу регистрации."""
    reg = result.params.registration
    if reg == 'georef':
        return 'unknown', 'Карты совмещены по их координатам; точность зависит от точности привязки карт.'
    rmse = result.validation_rmse_px if result.validation_rmse_px is not None else result.fit_rmse_px
    defined = (result.metadata or {}).get('fit_rmse_defined', True)
    if reg == 'saved' and not defined:
        return 'unknown', 'Применено сохранённое преобразование; ошибку совмещения оценить не по чему.'
    if rmse is None or not np.isfinite(rmse):
        return 'unknown', 'Ошибка совмещения не определена.'
    px = result.georef.pixel_size[0] if result.georef is not None else None
    meters = f' (≈ {rmse * px:.1f} м)'.replace('.', ',') if px else ''
    basis = 'на контрольных точках' if result.validation_rmse_px is not None else 'по точкам подгонки'
    text = f'Средняя ошибка совмещения {basis} — {rmse:.2f}'.replace('.', ',') + f' пикс{meters}.'
    if rmse <= 1.5:
        return 'good', text + ' Это хорошо: мелкие различия по краям объектов почти не возникнут.'
    if rmse <= 4:
        return 'fair', text + ' Это приемлемо, но вдоль линий (дороги, берега) возможны ложные полоски.'
    return 'poor', text + ' Это много: проверьте совмещение — часть «изменений» может быть ошибкой наложения.'


def plain_summary(result) -> dict:
    """Сводка для человека: доля и площадь изменений, число областей, качество совмещения, советы."""
    s = result.statistics
    frac = s.get('changed_fraction_of_overlap')
    level, quality = alignment_quality(result)
    tips: list[str] = []
    if frac is not None and frac > 0.2:
        tips.append('Изменилась больше пятой части карты. Так обычно бывает, когда у карт разное оформление '
                    '(условные знаки, цвета, шрифты). Попробуйте тип карт «Разные издания или сканы».')
    if level == 'poor':
        tips.append('Совмещение неточное: добавьте опорные точки или выберите другой способ совмещения.')
    if frac is not None and frac < 0.0005:
        tips.append('Изменений почти нет. Если вы их ожидали — увеличьте чувствительность.')
    regions, small, min_px = counted_regions(result)
    if small:
        tips.append(f'Ещё {small} {_plural(small, "мелкое пятно", "мелких пятна", "мелких пятен")} меньше {min_px} '
                    'пикс. не считаются областями (как в режиме эксперта): обычно это шум.')
    return {'fraction': frac, 'fraction_text': fmt_pct(frac), 'area_text': fmt_area(s.get('changed_area_m2')),
            'compared_area_text': fmt_area(s.get('compared_area_m2')), 'regions': regions,
            'quality_level': level, 'quality_text': quality, 'tips': tips,
            'headline': _headline(frac, regions)}


def counted_regions(result) -> tuple[int, int, int]:
    """(областей, мелких пятен, порог в пикселях): области не меньше ``params.min_area`` — так же, как список
    областей в режиме эксперта; если список областей усечён, считаются все связные области."""
    s = result.statistics
    total = int(s.get('regions') or 0)
    min_px = max(1, int(getattr(result.params, 'min_area', 1) or 1))
    listed = list(getattr(result, 'regions', None) or [])
    if not listed or s.get('regions_truncated') or len(listed) < total:
        return total, 0, min_px
    n = sum(1 for r in listed if int(r.get('pixels', 0)) >= min_px)
    return n, total - n, min_px


def _headline(frac, regions: int) -> str:
    if frac is None:
        return 'Области сравнения нет: карты не перекрываются.'
    if regions == 0:
        return 'Изменений не найдено.'
    return f'Найдено {regions} {_plural(regions, "область", "области", "областей")} изменений — {fmt_pct(frac)} ' \
           'сравниваемой площади.'


def _plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(n) % 100
    if 11 <= n <= 14:
        return many
    return {1: one, 2: few, 3: few, 4: few}.get(n % 10, many)


def _png64(rgb: np.ndarray, max_side: int = 900) -> str:
    img = Image.fromarray(np.asarray(rgb, np.uint8))
    if max(img.size) > max_side:
        k = max_side / max(img.size)
        img = img.resize((max(1, round(img.width * k)), max(1, round(img.height * k))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format='PNG', optimize=True)
    return base64.b64encode(buf.getvalue()).decode('ascii')


def report_images(result, reference_rgb: np.ndarray) -> dict[str, np.ndarray]:
    """Изображения отчёта: A, совмещённая B, наложение изменений, тепловая карта."""
    from .export import heatmap_image, overlay_image
    ref = np.asarray(reference_rgb, np.uint8)
    return {'a': ref, 'b': np.asarray(result.registered, np.uint8),
            'overlay': overlay_image(ref, result.changes), 'heatmap': heatmap_image(result, ref)[0]}


def build_report(result, reference_rgb: np.ndarray, title: str = 'Сравнение карт', names: tuple[str, str] = ('', ''),
                 years: tuple[str, str] = ('', ''), project_name: str = '', max_regions: int = 20,
                 print_mode: bool = False) -> str:
    """Самодостаточный HTML-отчёт (картинки внутри файла).

    ``print_mode`` — вариант для QTextDocument (PDF): без flex-вёрстки, изображения по адресам ``cz:a``, ``cz:b``,
    ``cz:overlay``, ``cz:heatmap`` (их добавляет вызывающий через ``report_images``).
    """
    esc = html.escape
    summ = plain_summary(result)
    if print_mode:
        imgs = {k: '' for k in ('a', 'b', 'overlay', 'heatmap')}
    else:
        imgs = {k: _png64(v) for k, v in report_images(result, reference_rgb).items()}

    def src(key: str) -> str:
        return f'cz:{key}' if print_mode else f'data:image/png;base64,{imgs[key]}'

    def fig(key: str, alt: str, cap: str) -> str:
        if print_mode:
            return f'<img src="{src(key)}" width="330" alt="{alt}"><br>{cap}'
        return f'<figure><img alt="{alt}" src="{src(key)}"><figcaption>{cap}</figcaption></figure>'

    def pair(left: str, right: str) -> str:
        if print_mode:
            return f'<table width="100%"><tr><td width="50%">{left}</td><td width="50%">{right}</td></tr></table>'
        return f'<div class="pair">{left}{right}</div>'
    s = result.statistics
    p = result.params
    a_cap = f'Карта A{(" · " + years[0]) if years[0] else ""}{(" — " + names[0]) if names[0] else ""}'
    b_cap = f'Карта B{(" · " + years[1]) if years[1] else ""}{(" — " + names[1]) if names[1] else ""} (совмещена с A)'
    rows = []
    min_px = max(1, int(getattr(p, 'min_area', 1) or 1))
    for r in [r for r in result.regions if int(r.get('pixels', 0)) >= min_px][:max_regions]:
        x, y, w, h = r['bbox_px']
        pixels = f'{r["pixels"]:,}'.replace(',', ' ')
        rows.append(f'<tr><td>{r["id"]}</td><td>{fmt_area(r.get("area_m2"))}</td><td>{pixels}</td>'
                    f'<td>{x}, {y} · {w}×{h}</td></tr>')
    more = ''
    total = summ['regions']
    if total > len(rows):
        more = f'<p class="muted">Показаны {len(rows)} крупнейших из {total} областей.</p>'
    tips = ''.join(f'<li>{esc(t)}</li>' for t in summ['tips'])
    warns = ''.join(f'<li>{esc(w)}</li>' for w in result.warnings)
    params = [('Совмещение', REGISTRATION_TITLES.get(p.registration, p.registration)),
              ('Сравнение', METHOD_TITLES.get(p.method, p.method)),
              ('Выравнивание яркости', PHOTOMETRIC_TITLES.get(p.photometric, p.photometric)),
              ('Порог', f'{p.threshold:g}'),
              ('Сравниваемая площадь', summ['compared_area_text']),
              ('Время расчёта', f'{s.get("wall_seconds", 0):.1f} с'.replace('.', ',')),
              ('Версия Cartalyze', __version__),
              ('Контрольная сумма маски (SHA-256)', (result.metadata or {}).get('changes_sha256', '—'))]
    prow = ''.join(f'<tr><th>{esc(k)}</th><td>{esc(str(v))}</td></tr>' for k, v in params)
    when = time.strftime('%d.%m.%Y %H:%M')
    big = [(summ['fraction_text'], 'площади изменилось'), (summ['area_text'], 'площадь изменений'),
           (str(total), 'областей изменений')]
    if print_mode:
        cards = ('<table><tr>' + ''.join(f'<td><b style="font-size:20px;color:#0b7f6c">{esc(v)}</b><br>{esc(t)}</td>'
                                         for v, t in big) + '</tr></table>')
    else:
        cards = ('<div class="cards">' + ''.join(f'<div class="card"><b>{esc(v)}</b>{esc(t)}</div>' for v, t in big)
                 + '</div>')
    return f'''<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>{esc(title)}</title>
<style>
body{{font:15px/1.5 "Segoe UI",Arial,sans-serif;color:#1d2329;max-width:1000px;margin:24px auto;padding:0 20px}}
h1{{font-size:26px;margin:0 0 4px}} h2{{font-size:19px;margin:28px 0 8px;border-bottom:2px solid #0b7f6c;padding-bottom:4px}}
.muted{{color:#5d6873}} .cards{{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}}
.card{{flex:1 1 200px;border:1px solid #d8dee4;border-radius:10px;padding:12px 16px}}
.card b{{display:block;font-size:26px;color:#0b7f6c}} .pair{{display:flex;gap:12px;flex-wrap:wrap}}
figure{{flex:1 1 300px;margin:0}} img{{width:100%;border:1px solid #d8dee4;border-radius:6px}}
figcaption{{font-size:13px;color:#5d6873}} table{{border-collapse:collapse;width:100%}}
td,th{{text-align:left;padding:5px 10px;border-bottom:1px solid #e3e7eb;vertical-align:top}} th{{width:38%;font-weight:600}}
.note{{background:#fff7e0;border-left:4px solid #c98a00;padding:8px 12px;border-radius:4px}}
.q-good{{color:#127f4b}} .q-fair{{color:#956300}} .q-poor{{color:#c9283d}}
</style></head><body>
<h1>{esc(title)}</h1>
<p class="muted">{esc(project_name)}{" · " if project_name else ""}{when} · Cartalyze {esc(__version__)}</p>
<p><b>{esc(summ["headline"])}</b></p>
{cards}
<p class="q-{summ["quality_level"]}">{esc(summ["quality_text"])}</p>
{f"<ul>{tips}</ul>" if tips else ""}
<h2>Карты</h2>
{pair(fig("a", "A", esc(a_cap)), fig("b", "B", esc(b_cap)))}
<h2>Где изменилось</h2>
{pair(fig("overlay", "Изменения", "Изменения отмечены красным поверх карты A"),
      fig("heatmap", "Плотность", "Плотность изменений: чем краснее, тем больше изменённых пикселей рядом "
                                 "(это не вероятность)"))}
<h2>Крупнейшие области</h2>
<table><tr><th style="width:8%">№</th><th style="width:22%">Площадь</th><th style="width:20%">Пикселей</th>
<th>Положение на карте A (x, y · ширина×высота, пикс.)</th></tr>{"".join(rows) or "<tr><td colspan=4>Областей нет</td></tr>"}</table>
{more}
<h2>Как получен результат</h2><table>{prow}</table>
{f"<h2>Замечания программы</h2><ul>{warns}</ul>" if warns else ""}
<p class="note">Различие пикселей — ещё не изменение местности: его могут дать условные знаки, цвет печати и дефекты
скана. Проверьте крупные области глазами по картам A и B.</p>
</body></html>'''


def save_report(path: str | Path, result, reference_rgb: np.ndarray, **kw) -> Path:
    """Записать HTML-отчёт и проверить чтением (наличие заголовка и всех четырёх изображений)."""
    p = Path(path)
    text = build_report(result, reference_rgb, **kw)
    p.write_text(text, encoding='utf-8')
    back = p.read_text(encoding='utf-8')
    if back.count('data:image/png;base64,') != 4 or '<h1>' not in back:
        raise OSError('Проверка чтения отчёта не пройдена')
    return p
