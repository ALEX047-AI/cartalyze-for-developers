"""Сборка MSI Cartalyze (установка для текущего пользователя) из каталога PyInstaller.

Требуется WiX Toolset 3.14 (каталог с heat/candle/light; https://github.com/wixtoolset/wix3/releases).
Пример (из корня репозитория):
    python packaging/windows/build_msi.py --wix C:/tools/wix314 --source dist/Cartalyze --version 2.0.0-rc.3 --out dist

Особенности MSI для текущего пользователя: файлы ставятся в %LOCALAPPDATA%\\Programs\\Cartalyze\\app; каждому каталогу
добавляется RemoveFolder (удаление пустых папок), ключи компонентов-ярлыков — в HKCU. Проверки ICE38/ICE64/ICE91
(требуют ключ HKCU у каждого файлового компонента; для установки в профиль это известное ограничение схемы ICE)
подавляются явно — остальные проверки ICE выполняются.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

WIX_NS = 'http://schemas.microsoft.com/wix/2006/wi'
HERE = Path(__file__).resolve().parent


def msi_version(display: str) -> str:
    """2.0.0-rc.3 → 2.0.0.3 (MSI допускает только числа; четвёртое поле — номер кандидата)."""
    m = re.match(r'^(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+))?', display)
    if not m:
        raise SystemExit(f'Неверная версия: {display}')
    return '.'.join([m.group(1), m.group(2), m.group(3), m.group(4) or '100'])


def add_remove_folders(wxs: Path) -> None:
    """В каждый Directory из heat добавить компонент с RemoveFolder и ключом HKCU (корректное удаление пустых папок)."""
    ET.register_namespace('', WIX_NS)
    tree = ET.parse(wxs)
    root = tree.getroot()
    q = lambda t: f'{{{WIX_NS}}}{t}'
    group = root.find(f'.//{q("ComponentGroup")}')
    dirs = [root.find(f'.//{q("DirectoryRef")}')] + list(root.iter(q('Directory')))
    for d in dirs:
        did = d.get('Id')
        cid = 'rf_' + did[-60:]
        comp = ET.SubElement(d, q('Component'), Id=cid, Guid=str(uuid.uuid5(uuid.NAMESPACE_URL, 'cartalyze-dir:' + did)).upper(),
                             Win64='yes')
        ET.SubElement(comp, q('RemoveFolder'), Id='rm_' + did[-60:], On='uninstall')
        ET.SubElement(comp, q('RegistryValue'), Root='HKCU', Key=r'Software\Cartalyze\Msi\Dirs', Name=did,
                      Type='integer', Value='1', KeyPath='yes')
        ET.SubElement(group, q('ComponentRef'), Id=cid)
    tree.write(wxs, encoding='utf-8', xml_declaration=True)


def run(cmd: list[str]) -> None:
    print('>', ' '.join(cmd[:3]), '…')
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace')
    out = (r.stdout or '') + (r.stderr or '')
    warn = [ln for ln in out.splitlines() if 'warning' in ln.lower()]
    if warn:
        print(f'  предупреждений: {len(warn)}; первое: {warn[0][:200]}')
    if r.returncode != 0:
        print(out[-4000:])
        raise SystemExit(f'Ошибка {r.returncode}: {cmd[0]}')


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--wix', required=True, help='каталог WiX 3.14 (heat.exe, candle.exe, light.exe)')
    ap.add_argument('--source', required=True, help='каталог PyInstaller dist/Cartalyze')
    ap.add_argument('--version', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--work', default=None, help='рабочий каталог (по умолчанию <out>/msi-work)')
    a = ap.parse_args()
    wix, src, out = Path(a.wix), Path(a.source).resolve(), Path(a.out).resolve()
    work = Path(a.work).resolve() if a.work else out / 'msi-work'
    work.mkdir(parents=True, exist_ok=True)
    if not (src / 'Cartalyze.exe').exists():
        raise SystemExit(f'Нет {src / "Cartalyze.exe"}')
    files_wxs = work / 'files.wxs'
    run([str(wix / 'heat.exe'), 'dir', str(src), '-nologo', '-cg', 'AppFiles', '-dr', 'APPDIR', '-srd', '-sreg', '-scom',
         '-gg', '-g1', '-var', 'var.SourceDir', '-out', str(files_wxs)])
    # heat с -gg генерирует GUID компонентов; Win64 для x64
    txt = files_wxs.read_text(encoding='utf-8').replace('<Component Id=', '<Component Win64="yes" Id=')
    files_wxs.write_text(txt, encoding='utf-8')
    add_remove_folders(files_wxs)
    ver = msi_version(a.version)
    defs = [f'-dSourceDir={src}', f'-dMsiVersion={ver}', f'-dDisplayVersion={a.version}',
            f'-dIconFile={HERE.parent / "cartalyze.ico"}']
    run([str(wix / 'candle.exe'), '-nologo', '-arch', 'x64', *defs, '-out', str(work) + '\\',
         str(HERE / 'msi' / 'cartalyze.wxs'), str(files_wxs)])
    msi = out / f'Cartalyze-{a.version}-x64.msi'
    run([str(wix / 'light.exe'), '-nologo', '-cultures:ru-RU', '-sice:ICE38', '-sice:ICE64', '-sice:ICE91',
         '-out', str(msi), str(work / 'cartalyze.wixobj'), str(work / 'files.wixobj')])
    print(f'{msi} {msi.stat().st_size} байт; ProductVersion {ver}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
