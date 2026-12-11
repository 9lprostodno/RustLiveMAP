# Значки Fluent Emoji Flat

SVG из [Microsoft Fluent Emoji](https://github.com/microsoft/fluentui-emoji), стиль Flat, лицензия MIT (см. `LICENSE`).
Взяты из пакета npm `@iconify-json/fluent-emoji-flat` 1.2.6 (те же рисунки, в одном JSON), имена файлов — как там.

Какой эмодзи из кода каким файлом рисуется — словарь `EMOJI` в `rustlive/icons.py`. Новый значок: положить сюда
`<имя>.svg` и добавить строку в `EMOJI`. В exe папка попадает через `--add-data` (build_exe.bat и build.yml).
