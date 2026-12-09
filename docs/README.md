photon-replay-kit
Обрабатывает burst-архив, сохранённый приложением
PhotonCamera (<имя>.zip в
DCIM/Camera), на компьютере тем же нативным пайплайном, что и телефон:
Vulkan-мердж esd4d_burst + пост-обработка post_replay. На выходе —
слитый RAW <имя>_replay.dng и готовый <имя>_replay.jpg. Телефон для
обработки не нужен.

Готовые бинарники — во вкладке Actions репозитория: запуск
build-binaries → раздел Artifacts →
photon-replay-binaries-linux-x64 (основной) и
photon-replay-binaries-windows-x64 (экспериментальный). Если артефактов
нет или они просрочились — кнопка «Run workflow», через 10–20 минут будут
свежие.

Важно: бинарники сами по себе burst.zip не принимают (они работают с
промежуточными буферами), их запускает драйвер replay_burst.py. Поэтому
кроме бинарников нужен Python 3 и три пакета: numpy, tifffile, pillow.

Linux
bash
# один раз: поставить зависимости, уложить бинарники из артефакта в
# build/esd4d и прогнать тестовый бёрст (WSL-пути вида C:\... тоже понимаются):
./setup_quick.sh ~/Downloads/photon-replay-binaries-linux-x64.zip

# обработать свой бёрст:
.venv/bin/python replay_burst.py IMG_xxx.zip -o out

# или веб-панель вместо консоли: сама находит архивы, настройки
# переключателями, живой журнал, показывает готовый JPG:
.venv/bin/python replay_gui.py        # откроется http://localhost:8787
Собрать бинарники самому вместо скачивания: ./install_wsl.sh (~30 минут).

Windows
Нативные exe (экспериментально, без WSL). Нужны Python 3 с python.org
(галочка «Add to PATH») и видеокарта с Vulkan-драйвером (подойдёт любая
встроенная графика примерно с 2017 года). Распакуйте
photon-replay-binaries-windows-x64: внутри esd4d_burst.exe и
postpipeline\post_replay.exe, рядом с каждым лежит vulkan-1.dll
(vcredist не нужен). Пути держите ASCII — кириллица в путях может ломать
exe. В обычной консоли:

bat
python -m pip install numpy tifffile pillow
python replay_burst.py C:\Users\<имя>\Downloads\IMG_xxx.zip -o out --build C:\путь\к\папке\с\бинарниками
python replay_gui.py                  # та же панель: http://localhost:8787
Проверенная альтернатива — WSL2: wsl --install -d Ubuntu-24.04
(PowerShell от администратора, перезагрузка), дальше те же шаги, что в
разделе Linux, внутри Ubuntu.

Все опции, отличия от телефона, сборка из исходников и обновление при
апдейте PhotonCamera: docs/README_RU.md ·
docs/README_EN.md