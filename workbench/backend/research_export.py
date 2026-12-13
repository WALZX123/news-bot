"""Render an immutable research revision using only standard-library formats."""
import csv
from datetime import datetime, timedelta, timezone
from io import BytesIO, StringIO
import re
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED

ZONE = timezone(timedelta(hours=8))
MIME = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "csv": "text/csv; charset=utf-8"}


def stamp(article):
    value = article.get("published_at") or article.get("created_at")
    return datetime.fromisoformat(value).astimezone(ZONE).strftime("%Y-%m-%d %H:%M:%S") if value else ""


def cell(value):
    text = str(value or "")
    if text.lstrip().startswith(("=", "-", "+", "@", "＝", "＋", "－", "＠")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def csv_bytes(topic, version):
    stream = StringIO(newline="")
    writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
    writer.writerow(["选题","版本","进度","关键词","笔记","北京时间","媒体","标题","原文链接","材料类型",
                     "原始出处","事实","引文","核实状态","新闻编号","新闻版本"])
    meta = [topic["title"], version, topic["stage"], topic["keyword"], topic["notes"]]
    if not topic["items"]:
        writer.writerow([*map(cell, meta), *([""] * 11)])
    for entry in topic["items"]:
        a = entry["article"]
        writer.writerow(map(cell, [*meta, stamp(a), a["source"], a["title"], a["url"],
                                   entry.get("source_type"), entry.get("origin"), entry["claim"],
                                   entry["quote"], entry["verdict"], a["id"], a["revision"]]))
    return stream.getvalue().encode("utf-8-sig")


def paragraph(text, size=22, color="23354B", bold=False, keep=False):
    clean = re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\ufffe\uffff]", "", text)
    content = "</w:t><w:br/><w:t xml:space='preserve'>".join(escape(line) for line in clean.splitlines())
    return (f"<w:p><w:pPr>{'<w:keepNext/>' if keep else ''}<w:spacing w:after='120' w:line='340' w:lineRule='auto'/>"
            f"</w:pPr><w:r><w:rPr><w:rFonts w:ascii='Calibri' w:eastAsia='微软雅黑'/>"
            f"{'<w:b/>' if bold else ''}<w:color w:val='{color}'/><w:sz w:val='{size}'/>"
            f"</w:rPr><w:t xml:space='preserve'>{content}</w:t></w:r></w:p>")


def docx_bytes(topic, version):
    blue = "174F82"
    body = [paragraph(f"新闻研究   /   第 {version} 版   ·   {topic['stage']}", 20, blue, True, True),
            paragraph(topic["title"], 36, blue, True, True),
            paragraph("追踪关键词　" + (topic["keyword"] or "未填写")),
            paragraph("研究笔记", 26, blue, True, True), paragraph(topic["notes"] or "暂无笔记"),
            paragraph("报道时间线", 26, blue, True, True),
            paragraph("北京时间，缺少发布时间时使用入库时间。引文来自标题或 RSS 摘录，核实状态由编辑填写。", 19)]
    for index, item in enumerate(topic["items"], 1):
        a = item["article"]
        body.extend([paragraph(f"{index:02d}    {stamp(a)}    {a['source']}", 20, blue, True, True),
                     paragraph(a["title"], 25, blue, True, True),
                     paragraph(f"{item.get('source_type', '未知')}　原始出处　{item.get('origin') or '未确认'}"),
                     paragraph(f"【{item['verdict']}】{item['claim'] or '待整理'}"),
                     paragraph("引文　" + (item["quote"] or "未摘录"), 22, "11625C"),
                     paragraph(a["url"] or "无可用链接", 19, blue),
                     paragraph(f"新闻 #{a['id']}    {a['revision']}", 16, "586675")])
    data = BytesIO()
    with ZipFile(data, "w", ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        package.writestr("_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        package.writestr("word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            + "".join(body) + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1200" w:right="1280" w:bottom="1200" w:left="1280" w:header="600" w:footer="600" w:gutter="0"/>'
            '</w:sectPr></w:body></w:document>')
    return data.getvalue()
