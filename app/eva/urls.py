"""Формирование ссылок на документы EvaWiki."""
from __future__ import annotations

DEFAULT_DOC_URL_TEMPLATE = "{base}/docs/{id}/{code}"
LEGACY_DOC_URL_TEMPLATE = "{base}/project/Document/{code}"


def build_document_url(
    base_url: str,
    code: str,
    *,
    doc_id: str = "",
    template: str = "",
) -> str:
    """Собирает URL документа EvaWiki.

    Поддерживает шаблон из ``EVA_DOC_URL_TEMPLATE`` с плейсхолдерами
    ``{base}``, ``{id}`` (например ``CmfDocument:uuid``), ``{code}``.
    Если id нет (фейковая база), используется старый маршрут
    ``/project/Document/{code}``.
    """
    base = (base_url or "").rstrip("/")
    code = str(code or "")
    doc_id = str(doc_id or "")
    tpl = (template or "").strip() or DEFAULT_DOC_URL_TEMPLATE
    if "{id}" in tpl and not doc_id:
        tpl = LEGACY_DOC_URL_TEMPLATE
    try:
        return tpl.format(base=base, id=doc_id, code=code)
    except (KeyError, IndexError, ValueError):
        return f"{base}/project/Document/{code}"
