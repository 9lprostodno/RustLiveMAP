# Значки Fluent Emoji Flat

SVG из [Microsoft Fluent Emoji](https://github.com/microsoft/fluentui-emoji), стиль Flat, лицензия MIT (см. `LICENSE`).
Взяты из пакета npm `@iconify-json/fluent-emoji-flat` 1.2.6 (те же рисунки, в одном JSON), имена файлов — как там.

Какой эмодзи из кода каким файлом рисуется — словарь `EMOJI` в `rustlive/icons.py`. Новый значок: положить сюда
`<имя>.svg` и добавить строку в `EMOJI`. В exe папка попадает через `--add-data` (build_exe.bat и build.yml).

Изменено по сравнению с оригиналом: `busts-in-silhouette.svg` перекрашен в светлые тона (#a58bc9, #e6d8f7),
иначе тёмно-фиолетовые силуэты не видны на тёмной панели и тёмно-красной включённой кнопке «Игроки».

`newspaper.svg` (кнопка «Новости сервера») — не из Fluent: нарисован для программы в том же плоском стиле и
теми же цветами.
