# Компоненты Docami

В сборке для Windows x64 используются неизменённые библиотеки из пакетов PyPI. При запуске PyInstaller извлекает динамические библиотеки Qt во временную папку.

Для загрузки обновлений с GitHub Releases используются модули urllib и ssl из стандартной библиотеки Python. Подпись пакетов Ed25519 проверяется с помощью cryptography. Встроенный в программу ключ открытый. Инструменты издателя используют DPAPI Windows для локальной защиты закрытого ключа и поддерживают зашифрованные резервные копии PKCS#8.

Для чтения контейнеров Word 97–2003 используется [olefile 0.47](https://pypi.org/project/olefile/0.47/) (BSD, лицензия в licenses/olefile). Текстовые фрагменты разбираются по [спецификации MS-DOC](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/a30a9a42-cf78-4974-b99f-d559639ee383). Для ярлыков используется системный [IShellLinkW](https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nn-shobjidl_core-ishelllinkw) и общий [AppUserModelID](https://learn.microsoft.com/en-us/windows/win32/shell/appids) Windows.

Для сравнения XML используется xml.parsers.expat из стандартной библиотеки Python. Логотип Docami в SVG и ICO подготовлен по предоставленному владельцем варианту «03 Оригинал».

Значки форматов и скелетоны экранов загрузки рисует Docami средствами Qt (QPainter, QLinearGradient и QTimer). Внешние наборы значков и дополнительные библиотеки для анимации не используются.

Иллюстрации главной страницы и значки солнца и луны входят в ресурсы Docami. Шрифты и пакеты значков сторонних разработчиков не требуются.

Снег и гирлянда рисуются средствами Qt. Для экспорта сравнения в PDF применяются QPdfWriter, QTextLayout и QSvgRenderer. Для HTML и XLSX достаточно стандартной библиотеки Python. HTML содержит встроенный логотип Docami, внешние ресурсы и JavaScript не требуются.

Для экспорта DOCX и XLSX в PDF опционально используются Windows PowerShell и COM установленного Microsoft Word или Excel (метод ExportAsFixedFormat). Эти приложения не входят в пакет. Для автономной обработки используются Qt, PDFium и стандартная библиотека Python. Установка дополнительных пакетов не нужна.

Редактор PDF импортирует страницы через pypdfium2 и PDFium. Вызовы PDFium в процессе выполняются последовательно. Для размещения фотографий на страницах используются QImageReader, QPainter и QPdfWriter. Предпросмотр и фоновые задания используют PySide6, очередь и временные папки — стандартную библиотеку Python. Дополнительных зависимостей для этих сервисов нет. Точные версии пакетов проекта зафиксированы в requirements.txt.

При переносе страниц PDF в DOCX PDFium рисует каждую страницу отдельно, Qt кодирует её в PNG. Для импорта CSV и чтения связей колонтитулов в DOCX используются модули csv, zipfile и xml.etree.ElementTree из стандартной библиотеки Python. Форматы чисел и дат Excel обрабатываются внутри Docami.

Для регистрации в списке приложений используется стандартный модуль Python winreg и [поля записи удаления Windows](https://learn.microsoft.com/windows/win32/msi/uninstall-registry-key). Установщик работает в профиле текущего пользователя. При удалении Windows PowerShell запускает временную копию программы и убирает её после выхода. Закрытие основного окна выполняется через локальный канал Qt Network.

Для создания черновика выпуска издатель использует [GitHub CLI](https://github.com/cli/cli) (MIT). Утилита устанавливается отдельно и не входит в EXE.

- Python 3.13, Python Software Foundation, PSF License. https://docs.python.org/3/license.html
- cryptography 51.0.1 (Apache-2.0 или BSD-3-Clause), OpenSSL, cffi 2.1.1 и pycparser 3.12. Лицензии Python-пакетов в licenses внутри сборки.
- Qt 6.12.1, PySide6 Essentials и Shiboken6 6.12.1, The Qt Company и участники проекта. LGPL v3. https://www.gnu.org/licenses/lgpl-3.0.html и https://www.gnu.org/licenses/gpl-3.0.html
- Исходные тексты Qt и Qt for Python доступны на https://download.qt.io/official_releases/qt/ и https://code.qt.io/cgit/pyside/pyside-setup.git/
- PyInstaller 6.22.3, PyInstaller Development Team, GPL с исключением для загрузчика. https://pyinstaller.org/en/stable/license.html
- pypdfium2 5.16.1, BSD-3-Clause или Apache-2.0, и PDFium 161.0.8216.0. Тексты лицензий поставляются в каталоге licenses/pypdfium2 внутри сборки.
