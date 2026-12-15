# PLATFORM_MATRIX — rc.4
| Платформа | Исходники | Сборка | Статус |
|---|---|---|---|
| Windows 10/11 x64 (приоритет 1) | не запускались | не собиралась | IMPLEMENTED_NOT_VERIFIED (нет среды Windows) |
| Ubuntu/Linux x64 (приоритет 2) | 190 тестов OK | PyInstaller onedir, selftest OK, запуск под Xvfb | VERIFIED (в облачной среде) |
| macOS | — | — | не заявлялась |
Для запуска сборки Linux нужен libxcb-cursor0.
