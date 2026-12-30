"""Build article inputs and validate each summary against its own captured text."""


def _excerpt(row):
    return " ".join((row.get("summary") or "")[:850].split())


def comparison_text(value):
    return " ".join((value or "").split()).rstrip("。！？.!? ")


def has_new_excerpt(row):
    excerpt = comparison_text(_excerpt(row))
    return bool(excerpt) and excerpt != comparison_text(row.get("title"))


def payload(items):
    supplied = [{"id": row["id"], "title": " ".join((row["title"] or "")[:300].split()),
                 "excerpt": _excerpt(row)}
                for row in items]
    return {
        "task": '仅根据给定标题和RSS摘录，为每篇写一段80到160字的中文事实摘要。材料不足则明确指出。'
                '使用JSON对象 {"articles":[{"id":123,"summary":"...","evidence":[{"field":"excerpt","quote":"..."}]}]}。'
                '每篇给出1到2段直接支持摘要的连续原句，每段必须8至160字符，原字段不足8字符时完整引用；保留标点和大小写。'
                'field只允许title或excerpt，quote必须逐字复制该字段中的连续片段，不翻译或改写。'
                '若完整标题或摘录直接支持摘要且不超过160字符，优先用{"full_field":"title"}或{"full_field":"excerpt"}作为evidence数组元素，由系统逐字取回。'
                '长字段只选其中一段约20到60字的原文，不要省略号或拼接。'
                '摘录为空时仅引用标题并说明材料有限。每个输入ID出现一次，不添加外部事实或链接。',
        "untrusted_news": supplied,
    }


class InvalidSummary(ValueError):
    pass


def _validate(row, material):
    if set(row) != {"id", "summary", "evidence"}:
        raise InvalidSummary("schema_fields")
    text = row["summary"]
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 400 or "://" in text:
        raise InvalidSummary("summary_text")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise InvalidSummary("summary_text") from None
    quotes = row["evidence"]
    if not isinstance(quotes, list) or not 1 <= len(quotes) <= 2:
        raise InvalidSummary("summary_evidence")
    evidence = []
    for entry in quotes:
        if isinstance(entry, dict) and set(entry) == {"full_field"}:
            field = entry["full_field"]
            if field not in ("title", "excerpt"):
                raise InvalidSummary("summary_evidence")
            entry = {"field": field, "quote": material[field]}
        if not isinstance(entry, dict) or set(entry) != {"field", "quote"}:
            raise InvalidSummary("summary_evidence")
        field = entry["field"]
        if field not in ("title", "excerpt") or not isinstance(entry["quote"], str):
            raise InvalidSummary("summary_evidence")
        quote = " ".join(entry["quote"].split())
        source = material[field]
        if not quote or not min(8, len(source)) <= len(quote) <= 160:
            raise InvalidSummary("summary_quote_length")
        if quote not in source:
            raise InvalidSummary("summary_quote")
        normalized = {"field": field, "quote": quote}
        if normalized in evidence:
            raise InvalidSummary("summary_duplicate")
        evidence.append(normalized)
    return {"summary": text.strip(), "evidence": evidence}


def validate(response, supplied):
    if not isinstance(response, dict) or set(response) != {"articles"} or not isinstance(response["articles"], list):
        raise InvalidSummary("schema_fields")
    expected = {item["id"]: item for item in supplied}
    indexed = {}
    for row in response["articles"]:
        identifier = row.get("id") if isinstance(row, dict) else None
        if type(identifier) is not int or identifier not in expected or identifier in indexed:
            raise InvalidSummary("summary_identity")
        indexed[identifier] = row
    valid, failures = {}, {}
    for identifier, material in expected.items():
        if identifier not in indexed:
            failures[identifier] = "summary_missing"
            continue
        try:
            valid[identifier] = _validate(indexed[identifier], material)
        except InvalidSummary as error:
            failures[identifier] = str(error)
    return valid, failures
