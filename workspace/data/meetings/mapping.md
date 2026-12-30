# Поля выдержки

Обязательные поля: excerpt_id, document_id, current_path, title, category, text, start_line, end_line, content_hash, indexed_at.

text — дословный фрагмент. start_line и end_line включительны и начинаются с 1. content_hash считается по байтам файла, а не по пути.

Связь с каталогом: excerpt.document_id указывает на catalog.document_id.
